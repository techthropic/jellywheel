# SPDX-FileCopyrightText: 2026 Techthropic
# SPDX-License-Identifier: GPL-3.0-or-later
"""La lógica del ícono de la barra: qué se sincroniza y cuándo, el menú (como datos) y los avisos, sin dibujar nada. La
usan los dos íconos: bandeja_gtk.py (Linux) y bandeja_pystray.py (Windows y macOS). Aquí no se importa GTK.

Sincronizador habla con su interfaz (Interfaz, abajo). Todo lo que toca su estado corre en un solo hilo, el de la
interfaz (en_principal); lo que tarda va en hilos aparte.
"""
import collections
import contextlib
import json
import os
import signal
import subprocess
import threading
import time

from . import carpetas, core, fuentes, hablado, plataforma, videos
from .core import _, ngettext
from .plataforma import comun

AUSENCIA_MINIMA = 3          # segundos sin verlo para contar una conexión nueva
SILENCIO = 120               # segundos sin sincronizar solo después de sincronizar o expulsar
DESCRIPCION_ICONO = {"reposo": _("Jellywheel"), "sincronizando": _("Jellywheel: syncing"),
                     "error": _("Jellywheel: something went wrong")}   # (la lee un lector de pantalla)


class Item:
    """Una entrada del menú. accion None: solo texto. marcado (True o False): casilla, y accion recibe el valor nuevo.
    pid: es la línea de estado de ese reproductor (Interfaz.poner_linea la cambia sin rehacer el menú)."""
    def __init__(self, texto, accion=None, activo=True, icono=None, marcado=None, pid=None, principal=False):
        self.texto, self.accion, self.activo, self.icono = texto, accion, activo, icono
        self.marcado, self.pid, self.principal = marcado, pid, principal


SEPARADOR = None


class Interfaz:
    """Lo que Sincronizador necesita de quien dibuja el ícono."""

    def en_principal(self, f, *args):
        """Corre f(*args) en el hilo del Sincronizador. Se puede llamar desde cualquiera."""
        raise NotImplementedError

    def cada(self, segundos, f):
        """Llama a f() cada tantos segundos mientras devuelva verdadero."""
        raise NotImplementedError

    def vigilar_pedidos(self, f):
        """Llama a f() cuando cambie la carpeta core.PEDIDOS."""
        raise NotImplementedError

    def avisar(self, titulo, texto, r=None):
        raise NotImplementedError

    def mostrar_texto(self, titulo, texto):
        raise NotImplementedError

    def poner_menu(self, items, estado):
        """items: Item o SEPARADOR; estado: una clave de DESCRIPCION_ICONO."""
        raise NotImplementedError

    def poner_linea(self, pid, texto):
        raise NotImplementedError

    medir = None        # medir(texto) -> ancho, si el menú abierto se actualiza en vivo (texto_avance); si no, None

    def confirmar_salida(self, titulo, texto, al_aceptar):
        """Pregunta; si la respuesta es sí, llama a al_aceptar() en el hilo del Sincronizador."""
        raise NotImplementedError

    def terminar(self):
        """No queda nada corriendo: cerrar el ícono."""
        raise NotImplementedError


class Sincronizador:
    def __init__(self, ui):
        self.ui = ui
        self.ocupados = {}        # id del reproductor -> {nombre, fase, hecho, total, archivo, inicio, bandeja}
        self.procesos = {}        # id -> el proceso de music-sync que lo está sincronizando
        self.con_error = set()    # ids cuya última sincronización falló (el ícono se pone en aviso)
        self.montando = set()     # ids con un montaje en curso (uno solo a la vez por reproductor)
        self.vistos = None        # ids conectados en la revisión anterior (None = primera vez: no sincroniza)
        self.ausente_desde = {}   # id -> cuándo se lo vio desaparecer
        self.elegido = {}         # id -> lo elegido al empezar ese silencio (si cambia, sí se sincroniza)
        self.silencio = {}        # id -> hasta cuándo no se sincroniza solo (después de sincronizar o expulsar)
        self.esperando_montaje = set()
        self.pendientes = {}      # id -> origen: los que se pidieron sincronizar mientras se montaban
        self.colgados = set()     # ids desconectados a mitad de una sincronización (ya se le dijo a music-sync)
        self.expulsando = set()   # ids que Jellywheel expulsa al terminar: que desaparezcan no es una desconexión
        self.detenidos = set()    # ids cuya sincronización se pidió detener (menú o ventana): sin videos ni expulsar
        self.saliendo = False     # cerrando: no se empieza ninguna sincronización
        self.inhibido = None      # la función que suelta el bloqueo contra suspender (plataforma.impedir_suspension)
        self.reproductores = []

    def empezar(self):
        """La primera revisión y lo que vigila. Va aparte de __init__: la interfaz ya tiene que poder responder."""
        guardar_progreso({})      # (lo que haya quedado de una sincronización cortada ya no corre)
        with contextlib.suppress(OSError):    # (un «salir» que nadie atendió era para el ícono anterior)
            os.remove(os.path.join(core.PEDIDOS, core.PEDIDO_SALIR))
        self.refrescar()
        if not core.system.watch_drives(lambda: self.ui.en_principal(self.refrescar)):
            core.registrar("couldn't listen to UDisks: checking every 30 s")
        self.ui.cada(30, self._cada_rato)
        os.makedirs(core.PEDIDOS, exist_ok=True)
        self.ui.vigilar_pedidos(self._pedidos)
        self.ui.en_principal(self._pedidos)          # (los que quedaron de cuando el ícono no corría)

    def senal(self, senal):
        """systemd para el servicio (actualizar, desinstalar, cerrar la sesión): se detiene igual que «Salir»."""
        core.registrar(f"got {signal.Signals(senal).name}: stopping")
        self.terminar_todo()

    def _pedidos(self):
        """La ventana pide sincronizar dejando un archivo por reproductor en PEDIDOS (core.pedir_sincronizar). Uno
        viejo (de cuando el ícono no corría) se descarta; uno que no se puede atender se avisa."""
        try:
            nombres = os.listdir(core.PEDIDOS)
        except OSError:
            return False
        pedidos, detener = [], []
        for n in nombres:
            ruta = os.path.join(core.PEDIDOS, n)
            if n == core.PEDIDO_SALIR:
                with contextlib.suppress(OSError):
                    viejo = time.time() - os.path.getmtime(ruta) > core.PEDIDO_VIEJO
                    os.remove(ruta)
                    if not viejo:
                        core.registrar("asked to quit: stopping")
                        self.terminar_todo()
                continue
            if n.startswith(".") or n.endswith(".tmp"):
                continue
            try:
                pid = comun.leer_texto(ruta).strip()
                edad = time.time() - os.path.getmtime(ruta)
                os.remove(ruta)
            except OSError:
                continue
            if not pid:
                continue
            if n.endswith(core.SUFIJO_DETENER):
                detener.append(pid)          # (detener no caduca: si ya no sincroniza, no hace nada)
                continue
            if edad > core.PEDIDO_VIEJO:
                core.registrar(f"sync request for {pid} dropped: it was made {edad / 60:.0f} min ago")
                continue
            pedidos.append(pid)
        for pid in detener:
            self.detener(pid)
        if not pedidos:
            return False
        self.refrescar()
        for pid in pedidos:
            r = next((x for x in self.reproductores if x["id"] == pid), None)
            if r is None or not r["conectado"]:
                nombre = r["nombre"] if r else pid
                self.ui.avisar(_("{player}: not syncing").format(player=nombre), _("It isn't connected."), r=r)
            elif pid in self.ocupados:
                self.ui.avisar(_("{player}: already syncing").format(player=r["nombre"]), _("Wait for it to finish."), r=r)
            else:
                self.sincronizar(r)
        return False

    # -------------------------------------------------------------- estado

    def _cada_rato(self):
        self.refrescar()
        return True

    def refrescar(self):
        try:
            self.reproductores = core.reproductores()
        except Exception as e:  # noqa: BLE001 — un fallo al listar no debe tumbar el ícono
            core.registrar(f"couldn't list the players: {e}")
            return False
        t = time.monotonic()
        ahora = {r["id"] for r in self.reproductores if r["conectado"]}
        for pid in core.desconectados_a_mitad(list(self.procesos), ahora, self.colgados | self.expulsando):
            # (desconectado a mitad de una sincronización: que music-sync pare sin escribir más; si en la misma ruta
            # se monta otro reproductor, no debe tocarlo)
            self.colgados.add(pid)
            core.registrar(f"{self.ocupados.get(pid, {}).get('nombre', pid)}: unplugged in the middle of the sync: "
                           "telling music-sync to stop")
            mandar(self.procesos.get(pid), "hangup")
        nuevos = detectar_nuevos(self.vistos, self.ausente_desde, ahora, t, {r["id"] for r in self.reproductores})
        self.vistos = ahora
        self.esperando_montaje &= ahora
        for r in self.reproductores:
            if r["id"] in nuevos:
                if r["id"] in self.ocupados or self.callado(r["id"], t):
                    core.registrar(f"{r['nombre']}: showed up again right after syncing or ejecting: not "
                                    "syncing it again on its own")
                    continue
                core.registrar(f"{r['nombre']}: plugged in")
                self.esperando_montaje.add(r["id"])
            if r["id"] in self.esperando_montaje:
                if r["montaje"]:
                    self.esperando_montaje.discard(r["id"])
                    self.al_conectar(r)
                elif r["id"] not in self.montando:
                    self.montando.add(r["id"])
                    threading.Thread(target=self._montar, args=(r,), daemon=True).start()
        self.armar_menu()
        return False

    def _inhibicion(self):
        """Bloqueo contra apagar y suspender mientras haya algo sincronizándose."""
        if self.ocupados and self.inhibido is None:
            try:
                self.inhibido = plataforma.impedir_suspension(_("Syncing a music player"))
                core.registrar("holding off shutdown and sleep while syncing")
            except OSError as e:
                core.registrar(f"couldn't hold off shutdown and sleep while syncing: {e}")
        elif not self.ocupados and self.inhibido is not None:
            self.inhibido()
            self.inhibido = None

    def _montar(self, r):
        try:
            core.montar(r)
        except Exception as e:  # noqa: BLE001 — sea cual sea el error, el reproductor no puede quedar «montando»
            core.registrar(f"{r['nombre']}: couldn't mount it: {e}")
            self.ui.en_principal(self._no_monto, r)
        finally:
            self.ui.en_principal(self._montado, r["id"])

    def _montado(self, pid):
        self.montando.discard(pid)
        self.refrescar()
        origen = self.pendientes.pop(pid, None)
        if origen is not None:
            for r in self.reproductores:
                if r["id"] == pid and r["conectado"]:
                    self.sincronizar(r, origen)
        return False

    def _no_monto(self, r):
        self.esperando_montaje.discard(r["id"])   # (no se reintenta cada 30 s: el aviso ya quedó en el registro)
        self.ui.avisar(_("{player}: couldn't mount it").format(player=r["nombre"]), _("Check the log."), r=r)
        return False

    def callar(self, pid):
        """No sincronizarlo solo por un rato: al expulsarlo, puede desaparecer y volver sin que nadie lo conecte."""
        self.silencio[pid] = time.monotonic() + SILENCIO
        self.elegido[pid] = eleccion(pid)

    def callado(self, pid, t):
        """Si todavía no se debe sincronizar solo. Lo que se eligió después de sincronizar sí se aplica: la ventana dice
        «los cambios se aplican la próxima vez que lo conectes»."""
        return t < self.silencio.get(pid, 0) and self.elegido.get(pid) == eleccion(pid)

    def al_conectar(self, r):
        c = core.conf_de(core.cargar_conf(), r["id"])
        if c.get("soltar_pendiente"):
            self.devolver(r)
        elif not c["configurado"]:
            self.ui.avisar(_("New player: {player}").format(player=r["nombre"]),
                   _("Choose its music in Manage… to start syncing it. Until then, nothing on it is changed."), r=r)
            core.registrar(f"{r['nombre']}: plugged in, not set up: left alone")
        elif c["auto"] and core.falta_confirmar(c):
            core.registrar(f"{r['nombre']}: plugged in: its first sync has to be reviewed in the window")
            self.ui.avisar(_("{player}: review its first sync").format(player=r["nombre"]),
                           _("Open Manage… and press Sync Now: you see what would change before anything is touched. "
                             "After that, it syncs when plugged in."), r=r)
        elif c["auto"]:
            self.sincronizar(r, "when plugged in")
        else:
            self.ui.avisar(_("{player} connected").format(player=r["nombre"]), _("Sync when plugged in is off."), r=r)

    def devolver(self, r):
        """«Dejar de administrarlo» se pidió con el reproductor desconectado: ahora que está, se le devuelve su
        configuración, en vez de sincronizarlo."""
        try:
            ok, msg = core.soltar(r)
        except (OSError, core.ConfDanada) as e:
            ok, msg = False, str(e)
        core.registrar(f"{r['nombre']}: giving it back its settings: {msg}")
        self.ui.avisar(_("{player}: no longer managed").format(player=r["nombre"]) if ok else
               _("{player}: couldn't give it back its settings").format(player=r["nombre"]), msg, r=r)

    # -------------------------------------------------------------- menú

    def armar_menu(self):
        conf = core.cargar_conf()
        conectados = [r for r in self.reproductores if r["conectado"]]
        libres = [r for r in conectados if r["id"] not in self.ocupados]
        menu = []
        if not self.reproductores:
            menu.append(Item(_("No players set up in music-sync")))
        for r in self.reproductores:
            if r["id"] in self.ocupados:
                estado = texto_avance(self.ocupados[r["id"]], self.ui.medir)
            elif r["conectado"]:
                # TRANSLATORS: {space} is empty or " · selection ≈ 83%" / " · 1.2 GB free"; {last} is the date of
                # the last sync and how many songs, or "never"
                estado = _("connected{space} · last sync: {last}").format(space=texto_ocupacion(conf, r),
                                                                         last=core.ultima_sync(r))
            else:
                estado = _("disconnected · last sync: {last}").format(last=core.ultima_sync(r))
            menu.append(Item(f"{r['nombre']}: {estado}", icono=core.icono_de(r), pid=r["id"]))
        menu.append(SEPARADOR)
        menu.append(Item(_("Sync Now"), lambda: [self.sincronizar(r) for r in libres], bool(libres),
                         "emblem-synchronizing-symbolic"))
        for r in self.reproductores:
            if r["id"] in self.ocupados:     # (uno por reproductor que sincroniza: con uno solo, sin su nombre)
                titulo = _("Stop Syncing")
                if len(self.ocupados) > 1:
                    titulo = _("Stop Syncing: {player}").format(player=r["nombre"])
                menu.append(Item(titulo, lambda pid=r["id"]: self.detener(pid), r["id"] not in self.detenidos,
                                 "process-stop-symbolic"))
        menu.append(Item(_("Preview Changes"), lambda: [self.ver("preview", r) for r in libres], bool(libres),
                         "view-reveal-symbolic"))
        menu.append(Item(_("Eject"), lambda: [self.expulsar(r) for r in libres], bool(libres),
                         "media-eject-symbolic"))
        menu.append(SEPARADOR)
        for r in self.reproductores:     # (uno por reproductor: con uno solo, sin su nombre)
            titulo = _("Sync When Plugged In")
            if len(self.reproductores) > 1:
                titulo = _("Sync When Plugged In: {player}").format(player=r["nombre"])
            menu.append(Item(titulo, lambda valor, pid=r["id"]: self.cambiar_auto(pid, valor),
                             marcado=bool(core.conf_de(conf, r["id"])["auto"])))
        menu.append(SEPARADOR)
        menu.append(Item(_("Manage…"), abrir_ventana, icono="emblem-system-symbolic", principal=True))
        menu.append(Item(_("Open Playlists in Jellyfin"),
                         lambda: plataforma.abrir(core.url_jellyfin() + "/web/#/music.html"),
                         bool(core.url_jellyfin()), icono="web-browser-symbolic"))
        ipods = [r for r in libres if r["ipod"]]
        menu.append(Item(_("Check the iPod"), lambda: [self.ver("ipod-check", r) for r in ipods], bool(ipods),
                         "emblem-ok-symbolic"))
        menu.append(Item(_("Show Log"), lambda: self.ui.mostrar_texto(_("Jellywheel Log"), leer(core.REGISTRO)),
                         icono="text-x-generic-symbolic"))
        menu.append(SEPARADOR)
        menu.append(Item(_("Quit"), self.salir, icono="application-exit-symbolic"))
        self.ui.poner_menu(menu, "sincronizando" if self.ocupados else "error" if self.con_error else "reposo")

    def cambiar_auto(self, pid, valor):
        core.cambiar(pid, auto=bool(valor))

    # -------------------------------------------------------------- acciones

    def detener(self, pid):
        """Detiene la sincronización de un reproductor (menú «Detener» o la ventana): «stop» a music-sync, que para de
        forma segura (termina la canción, guarda la base de datos del iPod); sin videos ni expulsar después. Si ya
        está en los videos, paran después del que se está copiando."""
        estado = self.ocupados.get(pid)
        if estado is None or pid in self.detenidos:
            return False
        self.detenidos.add(pid)
        core.registrar(f"{estado.get('nombre', pid)}: stop requested")
        self._avance(pid, fase="stopping", detenido=True)   # (detenido sigue aunque music-sync cambie de fase)
        mandar(self.procesos.get(pid), "stop")
        self.armar_menu()        # («Detener» queda gris mientras para)
        return False

    def sincronizar(self, r, origen="by hand"):
        if r["id"] in self.ocupados or self.saliendo:
            return
        if r["id"] in self.montando:      # (lo está montando otro hilo: se sincroniza cuando termine)
            self.pendientes[r["id"]] = origen
            return
        try:
            c = core.conf_de(core.cargar_conf(estricto=True), r["id"])
        except core.ConfDanada as e:
            self.ui.avisar(_("{player}: not syncing").format(player=r["nombre"]),
                   _("The settings are damaged; open Manage… to fix them. Nothing was changed."), r=r)
            core.registrar(f"{r['nombre']}: not syncing: {e}")
            return
        if c.get("soltar_pendiente"):
            if r["montaje"]:
                self.devolver(r)
            return
        if not c["configurado"] or core.seleccion_vacia(c):
            self.ui.avisar(_("{player}: not syncing").format(player=r["nombre"]),
                   _("No music is chosen: syncing would empty the player. Choose it in Manage…."), r=r)
            core.registrar(f"{r['nombre']}: no music chosen, not syncing")
            return
        if core.falta_confirmar(c):
            # (la única puerta: por aquí pasa todo lo que sincroniza, venga del menú, de la ventana o de conectarlo)
            try:
                permitido = core.gastar_confirmacion(r["id"])
            except (OSError, core.ConfDanada) as e:
                core.registrar(f"{r['nombre']}: {e}")
                permitido = False
            if not permitido:
                core.registrar(f"{r['nombre']}: not syncing: the first sync hasn't been reviewed in the window")
                self.ui.avisar(_("{player}: review its first sync").format(player=r["nombre"]),
                               _("Press Sync Now in the window to see what would change and confirm it."), r=r)
                if origen == "by hand":
                    abrir_ventana()
                return
        self.ocupados[r["id"]] = {"nombre": r["nombre"], "fase": "preparando", "hecho": 0, "total": 0,
                                  "archivo": "", "inicio": time.time(), "bandeja": os.getpid()}
        guardar_progreso(self.ocupados)   # (ya: install.sh y el cambio de idioma esperan a que esto se vacíe)
        self._inhibicion()
        self.con_error.discard(r["id"])
        self.colgados.discard(r["id"])
        self.armar_menu()
        threading.Thread(target=self._sincronizar, args=(r, c, origen), daemon=True).start()

    def _sincronizar(self, r, c, origen):
        nombre, pid = r["nombre"], r["id"]
        resumen, errores, avisos, expulsado, ultimo, proc = None, [], [], None, None, None
        log = lambda texto: core.registrar(f"{nombre}: {texto}")  # noqa: E731
        stderr = collections.deque(maxlen=40)
        try:
            if not r["montaje"]:
                r = {**r, "montaje": core.montar(r, a_pedido=origen == "by hand")}
            log(f"── sync ({origen}) ──")
            existen = None
            try:
                if core.modo(c) == core.CARPETAS:
                    carpetas.revisar(c)
                else:
                    existen = core.listas_jellyfin(con_tamano=False)
            except core.SinSeleccion:
                raise
            except Exception as e:  # noqa: BLE001 — sin Jellyfin, music-sync se niega solo (scope=playlists)
                log(f"couldn't check the playlists in Jellyfin: {e}")
            log("chosen: " + describir_seleccion(c, existen))
            faltan = core.listas_faltantes(c, existen) if existen is not None else []
            if existen is not None:
                with contextlib.suppress(OSError, core.ConfDanada):
                    core.recordar_nombres(pid, existen)     # (para poder nombrarlas si un día se borran)
            if faltan:
                raise core.SinSeleccion(ngettext(
                    "{n} of the chosen playlists no longer exists in Jellyfin (deleted or created again): {names}. "
                    "Remove it or choose the new one in Manage….",
                    "{n} of the chosen playlists no longer exist in Jellyfin (deleted or created again): {names}. "
                    "Remove them or choose the new ones in Manage….", len(faltan)).format(
                        n=len(faltan), names=core.nombrar_faltantes(c, faltan)))
            if core.aplicar_seleccion(r, c):
                log("choice written to the player's settings")
            try:
                hablado.anotar_escuchado(r, log)    # (antes de la música: music-sync vacía el registro de Rockbox)
            except core.OtroReproductor:
                raise
            except Exception as e:  # noqa: BLE001 — la música no depende de esto
                log(f"spoken: couldn't note what was listened to: {e}")
            args = ["sync", pid, "--events"]   # (por id: dos reproductores pueden llamarse igual)
            if self.saliendo:
                raise RuntimeError(_("Jellywheel is quitting: nothing was changed"))
            self.ui.en_principal(self.ui.avisar, _("Syncing {player}").format(player=nombre), _("Don't unplug it until it's done."), r)
            proc = subprocess.Popen(plataforma.fuera_del_servicio(core.comando(*args)),
                                    cwd=core.carpeta_music_sync(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, **plataforma.opciones_proceso())
            self.procesos[pid] = proc
            if self.saliendo:          # (empezó a cerrar mientras arrancaba)
                mandar(proc, "stop")
            lector = threading.Thread(target=lambda: stderr.extend(proc.stderr), daemon=True)
            lector.start()     # (si nadie lee stderr y se llena, music-sync se queda trabado)
            for linea in proc.stdout:
                try:
                    ev = json.loads(linea)
                except ValueError:
                    continue
                tipo = ev.get("event")
                if tipo == "phase":
                    fase = ev.get("phase", "")
                    self._avance(pid, fase=fase)
                    if fase in ("scanning", "syncing", "finishing", "stopped"):
                        log("phase: " + fase)
                elif tipo == "scan":
                    n = ev.get("tracks", 0)
                    self._avance(pid, archivo=ngettext("{n} song checked", "{n} songs checked", n).format(n=n))
                elif tipo == "plan":
                    log(f"plan: {ev.get('tracks', 0)} songs to write ({ev.get('albums', 0)} albums), "
                        f"{ev.get('uptodate', 0)} up to date, {ev.get('removed', 0)} to remove, "
                        f"{ev.get('renamed', 0)} to rename, {ev.get('not_listed', 0)} in the library outside the "
                        f"playlists, {ev.get('playlists') or 0} playlists")
                    for n in ev.get("notes", []):
                        log(f"  note: {n.get('text')}")
                elif tipo == "progress":
                    ahora = ev.get("now") or {}
                    archivo = " – ".join(x for x in (ahora.get("artist"), ahora.get("file")) if x)
                    if archivo and archivo != ultimo:
                        ultimo = archivo
                        log(f"  writing: {ahora.get('artist', '')} / {ahora.get('album', '')} / "
                            f"{ahora.get('file', '')}")
                    for f in ev.get("log", []):
                        log(f"  {f.get('kind')}: {f.get('text')}")
                    self._avance(pid, hecho=ev.get("done", 0), total=ev.get("total", 0), archivo=archivo)
                elif tipo == "finishing":
                    self._avance(pid, fase="finishing", archivo=_("saving the database and the artwork"))
                elif tipo == "wontfit":
                    proc.stdin.write("nofit\n")
                    proc.stdin.flush()
                    errores.append(_("The chosen music doesn't fit: nothing was changed. Remove some in "
                                     "Manage…."))
                elif tipo == "error":
                    errores.append(ev.get("message", _("error")))
                elif tipo == "summary":
                    resumen = ev
                    registrar_resumen(log, ev)
                elif tipo == "ejected":
                    expulsado = ev.get("ok")
                    log("eject: " + (ev.get("message") or ("done" if expulsado else "failed")))
            proc.wait()
            lector.join(timeout=5)
            err = [l.strip() for l in stderr if l.strip()]
            for l in err[-10:]:
                log(f"  music-sync said: {l}")
            # music-sync termina con código 1 si un archivo falló aunque el resto se haya copiado bien: eso no es
            # una sincronización fallida (no se expulsaría y el ícono quedaría en aviso por un archivo dañado).
            fallidos = (resumen or {}).get("failed") or []
            solo_fallidos = (proc.returncode == 1 and resumen is not None and resumen.get("phase") == "finished"
                             and fallidos and not resumen.get("halted"))
            if solo_fallidos:
                avisos.append(ngettext("{n} song couldn't be copied (details in the log)",
                                       "{n} songs couldn't be copied (details in the log)",
                                       len(fallidos)).format(n=len(fallidos)))
            elif proc.returncode and not errores:
                errores.append(err[-1] if err else _("music-sync exited with code {code}").format(
                    code=proc.returncode))
            if not errores and not self.saliendo and pid not in self.detenidos:
                # (la selección de videos se lee otra vez: la música tarda, y pudo cambiar mientras se copiaba)
                try:
                    cv = core.conf_de(core.cargar_conf(estricto=True), pid)
                except core.ConfDanada:
                    cv = c
                if hablado.activo(cv):
                    if (c.get("confirmada") or {}).get("sin_hablado"):
                        # (la primera sincronización se confirmó sin haber podido ver qué cambiaría en ellos)
                        log("spoken: not synced: what would change couldn't be shown in the preview")
                        avisos.append(_("the podcasts and audiobooks wait for the next sync: they couldn't be read for "
                                        "the preview"))
                    else:
                        avisos += self._hablado(r, cv, log)
                if videos.activo(cv) and not self.saliendo and pid not in self.detenidos:
                    avisos += self._videos(r, cv, log)
            if not errores:
                with contextlib.suppress(OSError):
                    core.limpiar_appledouble(r)
                try:
                    core.medir(r)      # (para que la ventana calcule el espacio con el reproductor desconectado)
                except (OSError, core.ConfDanada) as e:
                    log(f"couldn't measure the space: {e}")
            if c["expulsar"] and not errores and pid not in self.detenidos:
                self.expulsando.add(pid)   # (que desaparezca ahora no es una desconexión a mitad)
                try:      # (un fallo de UDisks aquí no convierte en fallida una sincronización que salió bien)
                    frescos = [x for x in core.reproductores() if x["id"] == pid]
                    expulsado, msg = core.expulsar(frescos[0]) if frescos else (False, _("it's no longer plugged in"))
                except Exception as e:  # noqa: BLE001
                    expulsado, msg = False, str(e)
                log("eject: " + msg)
        except Exception as e:  # noqa: BLE001
            errores.append(str(e))
        finally:
            self.procesos.pop(pid, None)
            detener(proc, log)
        self.ui.en_principal(self._terminar, r, resumen, errores, expulsado, avisos)

    def _hablado(self, r, c, log):
        """Los podcasts y audiolibros, después de la música y antes de los videos (hablado.py). Como en los videos, un
        fallo aquí no hace fallida la sincronización: se avisa. Devuelve los avisos."""
        pid = r["id"]
        self._avance(pid, fase="hablado", hecho=0, total=0, archivo="")

        def avance(n, total, titulo, fr):
            self._avance(pid, fase="hablado", hecho=n, total=total, archivo=f"{titulo} {core.porcentaje(fr)}")
        try:
            _plan, hecho = hablado.sincronizar(r, c, avance=avance, log=log,
                                               detener=lambda: self.saliendo or pid in self.detenidos)
        except core.OtroReproductor:
            raise
        except Exception as e:  # noqa: BLE001
            log(f"spoken: not synced: {e}")
            detener = lambda: self.saliendo or pid in self.detenidos  # noqa: E731
            return [_("the podcasts and audiobooks weren't synced: {error}").format(error=e) +
                    pista_faltantes(c, e, detener)]
        avisos = []
        if hecho["copiados"] or hecho["quitados"]:
            avisos.append(texto_hablado(hecho["copiados"], hecho["quitados"]))
        if hecho["terminados"]:
            n = cuantos(hecho["terminados"])
            avisos.append(ngettext("{n} marked as finished in Audiobookshelf", "{n} marked as finished in Audiobookshelf",
                                   n).format(n=n))
        if hecho["fallidos"]:
            n = len(hecho["fallidos"])
            avisos.append(ngettext("{n} episode or audiobook file couldn't be copied (details in the log)",
                                   "{n} episodes or audiobook files couldn't be copied (details in the log)",
                                   n).format(n=n))
        if hecho["no_caben"]:
            n = cuantos(hecho["no_caben"])
            avisos.append(ngettext("{n} episode or audiobook file doesn't fit",
                                   "{n} episodes or audiobook files don't fit", n).format(n=n))
        return avisos

    def _videos(self, r, c, log):
        """Los videoclips, después de la música (videos.py). Un fallo aquí no hace fallida la sincronización: la música
        ya quedó bien y el reproductor se expulsa igual; se avisa. Devuelve los avisos."""
        pid = r["id"]
        self._avance(pid, fase="videos", hecho=0, total=0, archivo="")

        def avance(n, total, titulo, fr):
            self._avance(pid, fase="videos", hecho=n, total=total, archivo=f"{titulo} {core.porcentaje(fr)}")
        try:
            _plan, hecho = videos.sincronizar(r, c, avance=avance, log=log,
                                              detener=lambda: self.saliendo or pid in self.detenidos)
        except core.OtroReproductor:
            raise
        except Exception as e:  # noqa: BLE001
            log(f"videos: not synced: {e}")
            return [_("the videos weren't synced: {error}").format(error=e)]
        avisos = []
        if hecho["copiados"] or hecho["quitados"]:
            avisos.append(_("videos: {copied} new, {removed} removed").format(copied=hecho["copiados"],
                                                                          removed=hecho["quitados"]))
        if hecho["fallidos"]:
            n = len(hecho["fallidos"])
            avisos.append(ngettext("{n} video couldn't be converted (details in the log)",
                                   "{n} videos couldn't be converted (details in the log)", n).format(n=n))
        if hecho["no_caben"]:
            n = hecho["no_caben"]
            avisos.append(ngettext("{n} video doesn't fit", "{n} videos don't fit", n).format(n=n))
        return avisos

    def _avance(self, pid, **cambios):
        def poner():
            estado = self.ocupados.get(pid)
            if estado is None:
                return False
            estado.update(cambios)
            guardar_progreso(self.ocupados)
            self.ui.poner_linea(pid, f"{estado['nombre']}: {texto_avance(estado, self.ui.medir)}")
            return False
        self.ui.en_principal(poner)

    def _terminar(self, r, resumen, errores, expulsado, avisos=()):
        estado = self.ocupados.pop(r["id"], None) or {}
        guardar_progreso(self.ocupados)
        self._inhibicion()
        # (desconectado a mitad: aunque music-sync haya salido con 0, p. ej. mientras guardaba la base del iPod)
        interrumpida = r["id"] in self.colgados
        detenida = r["id"] in self.detenidos
        self.detenidos.discard(r["id"])
        self.expulsando.discard(r["id"])
        if not (errores or interrumpida):
            # (solo después de terminar bien: si se desconectó o falló, conectarlo otra vez sí lo sincroniza)
            self.callar(r["id"])
        nombre = r["nombre"]
        dur = time.time() - estado.get("inicio", time.time())
        if (errores or interrumpida) and self.saliendo:
            # (la paró Jellywheel al cerrarse: no es un fallo; lo que falte se copia la próxima vez)
            core.registrar(f"{nombre}: stopped because Jellywheel is quitting: " + " | ".join(errores))
        elif detenida and not interrumpida:
            # (la detuvo el usuario: no es un fallo. music-sync guardó lo que ya había copiado)
            core.registrar(f"{nombre}: stopped by hand" + (": " + " | ".join(errores) if errores else ""))
            self.ui.avisar(_("{player}: sync stopped").format(player=nombre),
                   _("What was copied stays on it; the rest is copied the next time it syncs."), r=r)
        elif interrumpida:
            self.con_error.add(r["id"])
            core.registrar(f"{nombre}: unplugged during the sync" + (": " + " | ".join(errores) if errores else ""))
            self.ui.avisar(_("{player}: unplugged during the sync").format(player=nombre),
                   _("Plug it in again: the next sync copies what is missing."), r=r)
        elif errores:
            self.con_error.add(r["id"])
            core.registrar(f"{nombre}: ERROR: " + " | ".join(errores))
            self.ui.avisar(_("{player}: sync failed").format(player=nombre), errores[0], r=r)
        else:
            if resumen and plataforma.BETA:
                with contextlib.suppress(OSError, core.ConfDanada):
                    core.cambiar(r["id"], primera_ok=True)       # (desde ahora puede sincronizar solo)
            partes = []
            if resumen:
                # TRANSLATORS: the parts of the "synced" notification, joined with ", " (songs)
                if resumen.get("written"):
                    n = resumen["written"]
                    partes.append(ngettext("{n} new", "{n} new", n).format(n=n))
                if resumen.get("removed"):
                    n = resumen["removed"]
                    partes.append(ngettext("{n} removed", "{n} removed", n).format(n=n))
                n = resumen.get("on_player", 0)
                partes.append(ngettext("{n} on the player", "{n} on the player", n).format(n=n))
                partes.append(_("{size} free").format(size=core.tamano_legible(resumen.get("space_free", 0))))
            partes += list(avisos)
            if expulsado:
                partes.append(_("you can unplug it now"))
            elif expulsado is False:
                partes.append(_("couldn't eject it: do it from the menu"))
            texto = ", ".join(partes) or _("done")
            self.ui.avisar(_("{player} synced").format(player=nombre), con_punto(texto[:1].upper() + texto[1:]), r=r)
        core.registrar(f"{nombre}: ── done in {dur:.0f} s ──")
        self.refrescar()
        return False

    def salir(self):
        """Salir con una sincronización en curso la detiene de forma segura (music-sync guarda la base de datos del
        iPod antes de parar); si no, se cortaría sin guardarla."""
        if not self.ocupados:
            self.terminar_todo()
            return
        self.ui.confirmar_salida(_("A sync is in progress"),
                                 _("If you quit, it stops safely (saving an iPod's database can take a few "
                                   "minutes) and whatever is left is copied next time. Quit?"), self.terminar_todo)

    def terminar_todo(self):
        """Para todo de forma segura y sale cuando no queda ninguna sincronización: les manda «stop» a todas a la
        vez y espera, sin matar a music-sync (si se mata mientras guarda la base de datos de un iPod, queda dañada).
        Si systemd se cansa de esperar (TimeoutStopSec), es él quien corta."""
        if not self.saliendo:
            self.saliendo = True
            self.pendientes.clear()
            for proc in list(self.procesos.values()):
                mandar(proc, "stop")
            if self.ocupados:
                self.ui.avisar(_("Jellywheel is stopping"), _("Waiting for the sync to stop safely."))
            self.ui.cada(0.5, self._salir_si_libre)
        return False

    def _salir_si_libre(self):
        if self.ocupados:
            return True
        guardar_progreso({})
        self.ui.terminar()
        return False

    def ver(self, que, r):
        """Vista previa (copia la selección al perfil del reproductor, sin tocar la música) o revisión del iPod (no
        cambia nada)."""
        def trabajar():
            try:
                if que == "preview":
                    c = core.conf_de(core.cargar_conf(estricto=True), r["id"])
                    if c["configurado"] and not core.seleccion_vacia(c):
                        if core.modo(c) == core.CARPETAS:
                            carpetas.revisar(c)
                        core.aplicar_seleccion(r, c)
                args = ["preview", r["id"], "--details"] if que == "preview" else ["ipod-check", r["id"]]
                codigo, salida = core.correr(*args)
                if que == "preview" and not codigo:
                    salida += vista_hablado(r, c)[0]
            except Exception as e:  # noqa: BLE001
                salida = str(e)
            if que == "preview":
                titulo = _("What would change: {player}").format(player=r["nombre"])
            else:
                titulo = _("iPod check: {player}").format(player=r["nombre"])
            self.ui.en_principal(self.ui.mostrar_texto, titulo, salida)
        threading.Thread(target=trabajar, daemon=True).start()

    def expulsar(self, r):
        self.callar(r["id"])

        def trabajar():
            ok, msg = core.expulsar(r)
            core.registrar(f"{r['nombre']}: eject: {msg}")
            self.ui.en_principal(self.ui.avisar, r["nombre"], _("You can unplug it now.") if ok else msg, r)
            self.ui.en_principal(self.refrescar)
        threading.Thread(target=trabajar, daemon=True).start()


# ------------------------------------------------------------------ ayudas

def eleccion(pid):
    """Lo que el usuario eligió para un reproductor (sin lo que Jellywheel anota solo: medidas, nombres…)."""
    c = core.conf_de(core.cargar_conf(), pid)
    return json.dumps({k: c.get(k) for k in ("modo", "listas", "favoritos", "carpetas", "listas_m3u", "videos",
                                             "video_listas", "video_favoritos", *hablado.POR_DEFECTO)},
                      sort_keys=True, default=str)


def detectar_nuevos(vistos, ausente_desde, ahora, t, conocidos=()):
    """Los reproductores que cuentan como recién conectados. Nuevo = vuelve después de haber faltado al menos
    AUSENCIA_MINIMA segundos. Al desmontar, el reproductor desaparece una fracción de segundo de la lista de UDisks:
    eso no es una conexión (si lo fuera: desmontar -> "conectado" -> montar -> sincronizar… en ciclo).
    vistos None = primera revisión: nada es nuevo. conocidos: todos los reproductores de music-sync; los que faltan
    cuentan como ausentes aunque nunca se hayan visto (si no, uno desconectado al arrancar nunca contaba como
    conectado). Actualiza ausente_desde."""
    for pid in ((vistos or set()) | set(conocidos)) - ahora:
        ausente_desde.setdefault(pid, t)
    nuevos = {pid for pid in ahora if pid in ausente_desde and t - ausente_desde[pid] >= AUSENCIA_MINIMA}
    for pid in ahora:
        ausente_desde.pop(pid, None)
    return nuevos


FASES = {"preparando": _("preparing…"), "scanning": _("checking the library…"), "syncing": _("copying…"),
         "finishing": _("saving the database…"), "stopping": _("stopping…"), "stopped": _("stopped"),
         "finished": _("finished"), "hablado": _("copying podcasts and audiobooks…"), "videos": _("converting and copying videos…")}


def barra(fraccion, ancho=12):
    llenos = round(fraccion * ancho)
    return "█" * llenos + "░" * (ancho - llenos)


# El archivo en curso ocupa en el menú lo mismo que este texto: cortado con «…» si es más largo, rellenado con
# espacios finos si es más corto. Así el menú no cambia de ancho con cada canción.
REFERENCIA_ARCHIVO = "n" * 40
ESPACIO_FINO = "\u200a"


def ancho_fijo(base, archivo, meta, medir):
    """«base · archivo» (o solo base, sin archivo) con el ancho meta (medido con medir): el archivo se corta con
    «…» y lo que falte se rellena con espacios finos. Si el espacio fino no se puede medir, queda como esté."""
    texto = f"{base} · {archivo}" if archivo else base
    if archivo and medir(texto) > meta:
        while archivo and medir(f"{base} · {archivo}…") > meta:
            archivo = archivo[:-1]
        texto = f"{base} · {archivo.rstrip()}…"
    fino = medir(ESPACIO_FINO)
    if fino > 0:
        texto += ESPACIO_FINO * max(0, (meta - medir(texto)) // fino)
    return texto


def texto_avance(e, medir=None):
    """El avance para el menú del ícono, de ancho fijo mientras dura la copia: la cuenta se mide como si ya
    estuviera completa, y el archivo ocupa siempre lo mismo (ancho_fijo). Sin medir (el menú no cambia estando abierto),
    solo se corta el archivo si es largo."""
    if e.get("total"):
        f = e["hecho"] / e["total"]
        texto = f"{barra(f)} {core.porcentaje(f)} · {e['hecho']}/{e['total']}"
        mas_ancho = f"{barra(1)} {core.porcentaje(1)} · {e['total']}/{e['total']}"
    else:
        texto = mas_ancho = FASES.get(e.get("fase"), e.get("fase", ""))
    if not e.get("archivo") and not e.get("total"):
        return texto        # (las fases sin cuenta duran poco: no hace falta fijarlas)
    if medir is None:
        archivo = e.get("archivo") or ""
        if len(archivo) > len(REFERENCIA_ARCHIVO):
            archivo = archivo[:len(REFERENCIA_ARCHIVO) - 1].rstrip() + "…"
        return f"{texto} · {archivo}" if archivo else texto
    return ancho_fijo(texto, e.get("archivo") or "", max(medir(f"{mas_ancho} · {REFERENCIA_ARCHIVO}"),
                                             medir(f"{texto} · …")), medir)


def mandar(proc, orden):
    """Una orden a music-sync por su entrada («stop»: para de forma segura y guarda; «hangup»: el reproductor ya no
    está, para sin escribir más)."""
    if proc is None or proc.poll() is not None:
        return
    try:
        proc.stdin.write(orden + "\n")
        proc.stdin.flush()
    except (OSError, ValueError):
        pass


def detener(proc, log):
    """Red de seguridad al terminar _sincronizar (una excepción a mitad de camino): si music-sync sigue corriendo, le
    dice «stop» y espera a que pare. Solo si en 15 minutos no paró, lo termina (nunca a los pocos segundos: puede
    estar guardando la base de datos de un iPod)."""
    if proc is None or proc.poll() is not None:
        return
    mandar(proc, "stop")
    try:
        proc.wait(timeout=900)
    except subprocess.TimeoutExpired:
        proc.terminate()
        try:
            proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            proc.kill()
    log("music-sync stopped")


def guardar_progreso(ocupados):
    """Para la ventana de administración: el avance de cada sincronización en curso."""
    try:
        os.makedirs(core.ESTADO_DIR, exist_ok=True)
        tmp = core.PROGRESO + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(ocupados, f, ensure_ascii=False)
        comun.reemplazar(tmp, core.PROGRESO)
    except OSError:
        pass


def texto_ocupacion(conf, r):
    """« · selección ≈ 83 %» con la última cuenta de la ventana de administración; si no la hay, el espacio libre."""
    sel = core.conf_de(conf, r["id"]).get("seleccion") or {}
    if sel.get("disponible"):
        return " · " + _("selection ≈ {percent}").format(percent=core.porcentaje(sel["necesita"] / sel["disponible"]))
    esp = core.espacio(r)
    return " · " + _("{size} free").format(size=core.tamano_legible(esp[1])) if esp else ""


def con_punto(texto):
    """El texto terminado en punto, sin agregarlo a uno que ya termina en «?», «…» o punto."""
    texto = texto.rstrip()
    return texto if texto.endswith((".", "!", "?", "…")) else texto + "."


def texto_hablado(copiados, quitados):
    """«podcasts y audiolibros: 1 copiado, 2 quitados»; solo lo que haya."""
    partes = []
    if copiados:
        # TRANSLATORS: podcast episodes and audiobook files, after "podcasts and audiobooks: "
        partes.append(ngettext("{n} copied", "{n} copied", copiados).format(n=copiados))
    if quitados:
        # TRANSLATORS: podcast episodes and audiobook files, after "podcasts and audiobooks: "
        partes.append(ngettext("{n} taken off", "{n} taken off", quitados).format(n=quitados))
    return _("podcasts and audiobooks: {what}").format(what=", ".join(partes))


def pista_faltantes(c, error, detener=None):
    """Qué hacer cuando lo hablado no se sincronizó porque falta un programa elegido; "" si fue por otra cosa. Eso lo dice
    solo el texto del error, así que se mira otra vez en la fuente."""
    if not isinstance(error, hablado.ErrorHablado):
        return ""
    conf = hablado.conf_hablado(c)
    fuente = conf["hablado_fuente"]
    tipos = tuple(t for t, clave in (("podcast", "podcasts_"), ("libro", "libros_")) if conf[clave + fuente])
    try:
        falta = tipos and hablado.faltantes(c, fuentes.leer(fuente, tipos, detener or (lambda: False)))
    except Exception:  # noqa: BLE001 — sin poder mirar, queda el error solo
        return ""
    return ". " + _("In Jellywheel's window, press Remove next to what's missing") if falta else ""


def cuantos(x):
    """Un número, o cuántos hay en una lista."""
    return x if isinstance(x, int) else len(x)


def _titulo_hablado(programa, titulo):
    """«Programa: episodio», o solo el título si es lo mismo (un libro de un archivo)."""
    return f"{programa}: {titulo}" if programa and programa != titulo else titulo or programa or "?"


def vista_hablado(r, c):
    """(texto, ok): lo que cambiaría en los podcasts y audiolibros, con sus títulos, para agregarlo a la vista previa de
    music-sync. "" si están apagados o no hay nada que decir; ok False si no se pudo saber (lo dice el texto)."""
    if not hablado.activo(c):
        return "", True
    titulo = "\n\n" + _("Podcasts and audiobooks") + "\n"
    try:
        plan, _hecho = hablado.sincronizar(r, c, solo_plan=True)
    except Exception as e:  # noqa: BLE001 — sin la fuente no se cambia nada de esto; la vista previa de la música sirve igual
        core.registrar(f"{r['nombre']}: spoken: no preview: {e}")
        return titulo + "  " + _("Can't tell what would change: {error}").format(error=e) + pista_faltantes(c, e) + "\n", False
    if not any(plan[k] for k in ("agregar", "reemplazar", "quitar", "no_caben", "iguales")):
        return "", True
    lineas = ["  " + hablado.texto_plan(plan)]
    for etiqueta, piezas in ((_("To copy:"), plan["agregar"]), (_("To update:"), plan["reemplazar"]),
                             (_("Doesn't fit:"), plan["no_caben"])):
        if piezas:
            lineas += ["", "  " + etiqueta] + [
                "    + " + _titulo_hablado(p.get("programa_titulo"), p.get("titulo")) for p in piezas]
    if plan["quitar"]:
        lineas += ["", "  " + _("To remove from the player:")] + [
            "    - " + _titulo_hablado(e.get("programa"), e.get("titulo")) for _i, e in plan["quitar"]]
    return titulo + "\n".join(lineas) + "\n", True


def describir_seleccion(c, listas=None):
    """Los nombres de las listas elegidas; las que ya no existen en Jellyfin, marcadas."""
    if core.modo(c) == core.CARPETAS:
        return carpetas.describir(c)
    if c["listas"] is None:
        return "all playlists, with favourites"
    nombres = {l["id"]: l["nombre"] for l in (listas or [])}

    def una(i):
        if i in nombres:
            return f"«{nombres[i]}»"
        antes = core.nombre_guardado(c, i)
        return (f"«{antes}» " if antes else "") + (f"{i} (no longer in Jellyfin)" if listas else i)
    texto = ", ".join(una(i) for i in c["listas"]) or "none"
    return texto + (" + favourites" if c["favoritos"] else "")


def registrar_resumen(log, ev):
    log(f"summary: {ev.get('written', 0)} written ({ev.get('bytes', 0):,} bytes), "
        f"{ev.get('removed', 0)} removed, {ev.get('renamed', 0)} renamed, {ev.get('on_player', 0)} on the "
        f"player, {ev.get('playlists') or 0} playlists ({ev.get('playlists_changed') or 0} changed), "
        f"{ev.get('space_used', 0):,} bytes used, {ev.get('space_free', 0):,} free, {ev.get('elapsed', 0):.0f} s")
    for f in ev.get("failed", []):
        log(f"  failed: {f.get('file')}: {f.get('error')}")
    for n in ev.get("notes", []):
        log(f"  note: {n.get('text')}")
    if ev.get("hint"):
        log(f"  hint: {ev['hint']}")
    pod = ev.get("podcasts")
    if pod:
        log(f"  podcasts: {pod.get('written', 0)} new, {pod.get('removed', 0)} removed")


def abrir_ventana():
    subprocess.Popen(comun.comando_propio("window"), env=comun.entorno(independiente=True))


def leer(ruta):
    try:
        with open(ruta, encoding="utf-8") as f:
            return "".join(f.readlines()[-300:])
    except OSError:
        return _("No log yet.")
