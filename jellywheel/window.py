# SPDX-FileCopyrightText: 2026 Techthropic
# SPDX-License-Identifier: GPL-3.0-or-later
"""Ventana de Jellywheel: qué va a cada reproductor (listas de Jellyfin, o carpetas y listas .m3u de este computador),
cómo se sincroniza, la conexión con Jellyfin y la carpeta de la música, y agregar reproductores.

Los cambios se guardan al instante en la configuración (core.CONF) y se copian al reproductor justo antes de su
siguiente sincronización. python3 -m jellywheel.window. Ver README.md.
"""
import collections
import contextlib
import json
import os
import sys
import threading
import time

if sys.platform == "darwin":
    # En un Mac, GTK dibuja con el OpenGL viejo de Apple. Donde no hay tarjeta gráfica (una máquina virtual), la primera
    # ventana tardaba 28 s y luego se congelaba; con cairo, 0,4 s. Es también la única forma probada en macOS.
    os.environ.setdefault("GSK_RENDERER", "cairo")
    # Con cairo, las letras del sistema de Apple salen cortadas por arriba; con las de FreeType, completas.
    os.environ.setdefault("PANGOCAIRO_BACKEND", "fc")
    os.environ.setdefault("FONTCONFIG_FILE", os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                                          "data", "macos", "fonts.conf"))

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gsk", "4.0")
gi.require_version("Graphene", "1.0")
from gi.repository import Adw, Gdk, Gio, GLib, GObject, Graphene, Gsk, Gtk, Pango  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from jellywheel import carpetas, core, fuentes, hablado, plataforma, sincro, videos  # noqa: E402
from jellywheel.core import _, ngettext  # noqa: E402
from jellywheel.plataforma import comun  # noqa: E402


FASES = {"preparando": _("preparing…"), "scanning": _("checking the library…"), "syncing": _("copying…"),
         "finishing": _("saving the database…"), "stopping": _("stopping…"),
         "hablado": _("copying podcasts and audiobooks…"), "videos": _("converting and copying videos…")}


# La tarjeta del reproductor y su barra de espacio. Solo variables de libadwaita 1.5 (siguen el acento y el modo
# oscuro): la música del color de acento, lo que no cabe en rojo, lo que no es música en amarillo, la reserva gris y
# lo libre es el fondo de la barra.
CSS = """
.tarjeta-reproductor { padding: 18px; }
.barra-capacidad { min-height: 12px; border-radius: 6px; background-color: alpha(currentColor, .1); }
.punto { min-width: 10px; min-height: 10px; border-radius: 5px; }
.segmento.musica, .punto.musica { background-color: @accent_bg_color; }
.segmento.hablado, .punto.hablado { background-color: @green_4; }
.segmento.videos, .punto.videos { background-color: @purple_3; }
.segmento.no-cabe, .punto.no-cabe { background-color: @error_bg_color; }
.segmento.otros, .punto.otros { background-color: @warning_bg_color; }
.segmento.reserva, .punto.reserva { background-color: alpha(currentColor, .35); }
.punto.libre { background-color: alpha(currentColor, .1); box-shadow: inset 0 0 0 1px @borders; }
"""
CASI = 0.90


def duracion(seg):
    h, m = divmod(seg // 60, 60)
    return _("{h} h {m} min").format(h=h, m=m) if h else _("{m} min").format(m=m)


def de_core(nombre, r):
    """core.imagen_de, core.icono_de o core.nombre_modelo, si existen (la ventana no se cae si fallan)."""
    funcion = getattr(core, nombre, None)
    try:
        return funcion(r) if funcion else None
    except Exception as e:  # noqa: BLE001
        core.registrar(f"window: {nombre}: {e}")
        return None


def etiqueta_recortable(texto):
    return Gtk.Label(label=texto, ellipsize=Pango.EllipsizeMode.END, width_chars=6, max_width_chars=24)


def icono_reproductor(r):
    """El dibujo del modelo (un SVG: con Gio.FileIcon el tema lo dibuja al tamaño pedido y se ve nítido) o, si no
    hay, un ícono del tema. Devuelve (Gio.Icon, es_imagen)."""
    ruta = de_core("imagen_de", r)
    if ruta and os.path.isfile(ruta):
        return Gio.FileIcon.new(Gio.File.new_for_path(ruta)), True
    nombre = de_core("icono_de", r) or ("multimedia-player-symbolic" if r.get("ipod")
                                         else "drive-removable-media-symbolic")
    return Gio.ThemedIcon.new(nombre), False


class BarraCapacidad(Gtk.Box):
    """Barra segmentada, como la de iTunes: un Gtk.Box por segmento, coloreado por CSS (sigue el acento y el modo
    oscuro), con el ancho proporcional repartido en do_size_allocate. Lo que no ocupa ningún segmento es lo libre."""
    CLASES = ("musica", "hablado", "videos", "no-cabe", "otros", "reserva")

    def __init__(self):
        super().__init__(hexpand=True, valign=Gtk.Align.CENTER, overflow=Gtk.Overflow.HIDDEN,
                         css_classes=["barra-capacidad"])
        # (Gtk.Box y no Gtk.Widget: PyGObject no llama a un do_dispose escrito en Python, y el de Gtk.Box sí suelta a
        # los hijos. Sin su BoxLayout, GTK llama a do_measure y do_size_allocate de aquí)
        self.set_layout_manager(None)
        self.update_property([Gtk.AccessibleProperty.LABEL], [_("Space the selection takes on the player")])
        self.partes = []
        for clase in self.CLASES:
            b = Gtk.Box(css_classes=["segmento", clase])
            self.append(b)
            self.partes.append([0.0, b])

    def poner(self, fracciones):
        """fracciones: {clase: fracción del total de la barra}."""
        for parte, clase in zip(self.partes, self.CLASES):
            parte[0] = max(0.0, fracciones.get(clase, 0.0))
        self.queue_allocate()

    def do_measure(self, orientacion, _para):
        return (12, 12, -1, -1) if orientacion == Gtk.Orientation.VERTICAL else (48, 200, -1, -1)

    def do_size_allocate(self, ancho, alto, _base):
        # (los bordes se redondean sobre la suma acumulada: así no quedan huecos de un píxel entre segmentos)
        suma, x = 0.0, 0
        for frac, b in self.partes:
            suma += frac
            fin = min(round(ancho * suma), ancho)
            b.set_child_visible(fin > x)
            b.allocate(max(fin - x, 0), alto, -1, Gsk.Transform().translate(Graphene.Point().init(x, 0)))
            x = max(fin, x)


def item_leyenda(clase, titulo, valor):
    caja = Gtk.Box(spacing=6)
    caja.append(Gtk.Box(css_classes=["punto", clase], valign=Gtk.Align.CENTER))
    textos = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
    textos.append(Gtk.Label(label=titulo, xalign=0, css_classes=["caption-heading"]))
    textos.append(Gtk.Label(label=valor, xalign=0, css_classes=["caption", "dim-label", "numeric"]))
    caja.append(textos)
    return caja


def boton_pill(etiqueta, clase, al_oprimir):
    boton = Gtk.Button(label=etiqueta, halign=Gtk.Align.CENTER, css_classes=["pill"] + ([clase] if clase else []))
    boton.connect("clicked", lambda *_a: al_oprimir())
    return boton


CADA_CUANTO = 3     # segundos entre una mirada y otra a lo que está conectado


def conectados(reps):
    return {(r["id"], r["conectado"], bool(r["montaje"])) for r in reps}


class Ventana(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="Jellywheel", default_width=620, default_height=700)
        self.reproductores, self.listas, self.actual = [], None, None
        self.datos_videos = None    # (videos.datos_jellyfin: las listas de video, las bibliotecas y sus favoritos)
        # Podcasts y audiolibros, por lectura (lectura_hablada): lo que hay, por qué no se pudo leer, el hilo que lee
        self.programas, self.error_hablado, self.leyendo_hablado = {}, {}, {}
        self.tanda, self.por_armar = 0, collections.deque()    # las filas de programas que faltan (armar_filas)
        self.grupo_hablado = self.forma_hablado = None
        self.biblioteca = None      # (carpetas.Biblioteca: lo que hay en la carpeta de la música; en modo carpetas)
        self.leyendo, self.error_biblioteca = None, None   # (el hilo que la lee; por qué no se pudo)
        self.vuelta = 0             # (cambia al recargar: lo que lea un hilo de antes se descarta)
        self.elegir = None          # (la ventana ElegirMusica abierta)
        self.faltan = []          # ids elegidos que ya no existen en Jellyfin
        self.cargando = False

        self.selector = Gtk.DropDown(tooltip_text=_("Player"))
        self.selector.update_property([Gtk.AccessibleProperty.LABEL], [_("Player")])
        self.selector.connect("notify::selected", lambda *_: self.mostrar())
        fabrica = Gtk.SignalListItemFactory()
        fabrica.connect("setup", self.selector_setup)
        fabrica.connect("bind", self.selector_bind)
        self.selector.set_factory(fabrica)
        recargar = self.boton_recargar = Gtk.Button(icon_name="view-refresh-symbolic",
                                                    tooltip_text=_("Reload players and music"))
        recargar.connect("clicked", lambda *_: self.cargar())
        for nombre, funcion in (("agregar", self.agregar_reproductor), ("preferencias", self.abrir_preferencias),
                                ("registro", self.ver_registro), ("acerca", self.acerca)):
            accion = Gio.SimpleAction.new(nombre, None)
            accion.connect("activate", lambda *_a, f=funcion: f())
            self.add_action(accion)
        menu = Gio.Menu()
        menu.append(_("Add Player…"), "win.agregar")
        menu.append(_("Preferences"), "win.preferencias")
        menu.append(_("Log"), "win.registro")
        menu.append(_("About Jellywheel"), "win.acerca")
        boton_menu = Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu, tooltip_text=_("Main Menu"))
        barra = Adw.HeaderBar()
        barra.pack_start(self.selector)
        barra.pack_end(boton_menu)
        barra.pack_end(recargar)

        # Avisos que duran mientras dura su causa, bajo la cabecera
        self.aviso_sync = Adw.Banner(use_markup=False)
        self.barra_avance = Gtk.ProgressBar(pulse_step=0.1, visible=False)
        self.barra_avance.update_property([Gtk.AccessibleProperty.LABEL], [_("Syncing")])
        self.aviso_jellyfin = Adw.Banner(title=_("Couldn't read Jellyfin"), button_label=_("Try Again"),
                                         use_markup=False)
        self.aviso_jellyfin.connect("button-clicked", lambda *_: self.cargar())
        self.aviso_desconectado = Adw.Banner(
            title=_("Not plugged in: changes apply the next time you plug it in"), use_markup=False)
        self.aviso_sin_jellyfin = Adw.Banner(title=_("Set up Jellyfin to see your playlists"),
                                             button_label=_("Preferences…"), use_markup=False)
        self.aviso_sin_jellyfin.connect("button-clicked", lambda *_: self.abrir_preferencias())
        self.aviso_carpeta = Adw.Banner(title=_("Choose the music folder: until then, nothing can sync"),
                                        button_label=_("Preferences…"), use_markup=False)
        self.aviso_carpeta.connect("button-clicked", lambda *_: self.abrir_preferencias())

        # El contenido: la página del reproductor, o una StatusPage (cargando, vacío o bloqueado)
        self.pagina = Adw.PreferencesPage()
        self.contenido = Gtk.Stack()
        self.contenido.add_child(self.pagina)
        self.estado = None
        self.toasts = Adw.ToastOverlay(child=self.contenido)

        # Las acciones, fijas abajo (antes estaban al final del scroll)
        self.boton_ver = Gtk.Button(child=etiqueta_recortable(_("Preview Changes")), css_classes=["pill"],
                                    tooltip_text=_("Preview Changes"))
        self.boton_ver.connect("clicked", self.ver)
        self.boton_sinc = Gtk.Button(child=etiqueta_recortable(_("Sync Now")), css_classes=["pill", "suggested-action"],
                                     tooltip_text=_("Sync Now"))
        self.boton_sinc.connect("clicked", self.sincronizar)
        self.detener_modo = False     # (mientras sincroniza, el mismo botón dice «Detener»)
        # (homogéneos y con el texto recortable: en español los dos piden ~180 px y no cabían en 360)
        acciones = Gtk.Box(spacing=12, halign=Gtk.Align.END, homogeneous=True, margin_top=6, margin_bottom=6,
                           margin_start=12, margin_end=12)
        acciones.append(self.boton_ver)
        acciones.append(self.boton_sinc)

        self.vista = Adw.ToolbarView(content=self.toasts, bottom_bar_style=Adw.ToolbarStyle.RAISED,
                                     reveal_bottom_bars=False)
        for w in (barra, self.aviso_sync, self.barra_avance, self.aviso_sin_jellyfin, self.aviso_jellyfin,
                  self.aviso_desconectado, self.aviso_carpeta):
            self.vista.add_top_bar(w)
        self.vista.add_bottom_bar(acciones)
        self.set_content(self.vista)
        # (angosta: el título «Jellywheel» le cede el lugar al selector; un breakpoint pide el tamaño mínimo)
        self.set_size_request(360, 294)
        angosta = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 450sp"))
        angosta.add_setter(barra, "show-title", False)
        self.add_breakpoint(angosta)
        self.pulsos, self.mirando = 0, False
        self.antes_de_agregar = None
        self.barra = None            # la barra de avance mientras se ve una sincronización; si no, None
        self.cargar()
        GLib.timeout_add(1000, self._tic)

    def selector_setup(self, _f, item):
        caja = Gtk.Box(spacing=8)
        caja.append(Gtk.Image())
        caja.append(Gtk.Label(xalign=0, max_width_chars=24, ellipsize=Pango.EllipsizeMode.END))
        item.set_child(caja)

    def selector_bind(self, _f, item):
        imagen = item.get_child().get_first_child()
        imagen.get_next_sibling().set_label(item.get_item().get_string())
        pos = item.get_position()
        if pos < len(self.reproductores):
            icono, es_imagen = icono_reproductor(self.reproductores[pos])
            imagen.set_from_gicon(icono)
            imagen.set_pixel_size(24 if es_imagen else 16)
        imagen.set_visible(pos < len(self.reproductores))

    # -------------------------------------------------------------- avance (lo escribe sincro.py)

    def progreso(self):
        """El avance de la sincronización de este reproductor, si el ícono que la escribió sigue corriendo (si se
        cayó a mitad, la entrada vieja no debe dejar la ventana en «Sincronizando» para siempre)."""
        try:
            e = json.loads(comun.leer_texto(core.PROGRESO)).get(self.actual["id"]) if self.actual else None
        except (OSError, ValueError, AttributeError):
            return None
        if not e or not isinstance(e.get("bandeja"), int) or not core.pid_vivo(e["bandeja"]):
            return None
        return e

    def _tic(self):
        e = self.progreso()
        if e and self.barra is None:
            self.mostrar()                  # empezó una sincronización: aparece el aviso con la barra
        elif e and self.barra is not None:
            self.poner_avance(e)
        elif not e and self.barra is not None:
            self.barra = None               # terminó: vuelve a leer el estado del reproductor
            self.aviso_sync.set_revealed(False)
            self.barra_avance.set_visible(False)
            self.recargar_reproductores(sincronizado=True)
        elif not e:
            self.mirar_conectados()
        return True

    def mirar_conectados(self):
        """Cada CADA_CUANTO segundos, en un hilo: si conectaron o desconectaron un reproductor, la página lo muestra."""
        self.pulsos += 1
        if self.pulsos % CADA_CUANTO or self.mirando or self.cargando or not self.reproductores \
                or not self.is_visible():
            return
        self.mirando = True

        def trabajar():
            try:
                hay = conectados(core.reproductores())
            except Exception:  # noqa: BLE001 — sin saber, la página se queda como está
                hay = None
            GLib.idle_add(listo, hay)

        def listo(hay):
            self.mirando = False
            if hay is not None and hay != conectados(self.reproductores) and not self.cargando:
                self.recargar_reproductores()
            return False
        threading.Thread(target=trabajar, daemon=True).start()

    def poner_avance(self, e):
        if self.actual is not None:
            self.poner_boton_sinc(self.actual, e)
        if deteniendo(e):
            self.barra.pulse()
            titulo = _("Stopping safely… what was copied stays on it")
        elif e.get("total"):
            f = e["hecho"] / e["total"]
            self.barra.set_fraction(f)
            titulo = _("Syncing… {done} of {total} ({percent})").format(done=e["hecho"], total=e["total"],
                                                                        percent=core.porcentaje(f))
        else:
            self.barra.pulse()
            titulo = _("Syncing… {phase}").format(phase=FASES.get(e.get("fase"), e.get("fase", "")))
        self.aviso_sync.set_title(titulo)
        archivo = e.get("archivo") or ""
        self.archivo_avance.set_label(archivo)
        self.archivo_avance.set_tooltip_text(archivo or None)
        self.archivo_avance.set_visible(bool(archivo))

    def recargar_reproductores(self, sincronizado=False):
        """sincronizado: acaba de terminar una sincronización; también se leen otra vez los podcasts y audiolibros (lo que
        se terminó ya salió), sin quitar de la vista los que hay."""
        vuelta = self.vuelta

        def listo(reps):
            if vuelta == self.vuelta and not self.cargando:
                self.cargado(reps, self.listas, None, self.datos_videos)
                if sincronizado:
                    for lectura in list(self.programas):
                        self.leer_hablado(lectura)
            return False

        def trabajar():
            try:
                reps = core.reproductores()
            except Exception:  # noqa: BLE001
                return
            medir(reps)
            GLib.idle_add(listo, reps)
        threading.Thread(target=trabajar, daemon=True).start()

    # -------------------------------------------------------------- datos

    def cargar(self):
        self.vuelta += 1
        self.biblioteca = self.leyendo = self.error_biblioteca = None
        self.programas, self.error_hablado, self.leyendo_hablado = {}, {}, {}
        vuelta = self.vuelta
        self.boton_recargar.set_sensitive(False)      # (hasta que termine: oprimirlo varias veces no suma lecturas)
        self.vaciar()
        self.aviso_jellyfin.set_revealed(False)
        self.aviso_desconectado.set_revealed(False)
        spinner = Gtk.Spinner(spinning=True, width_request=32, height_request=32, halign=Gtk.Align.CENTER)
        self.poner_estado(_("Reading players and Jellyfin playlists…") if core.settings.jellyfin() else
                          _("Reading players…"), hijo=spinner)

        def trabajar():
            if core.problema_music_sync():
                GLib.idle_add(self.cargado, [], None, None, None, vuelta)
                return
            try:
                reps = core.reproductores()
            except Exception as e:  # noqa: BLE001
                reps, err = [], str(e)
            else:
                err = None
            medir(reps)
            if not core.settings.jellyfin():
                GLib.idle_add(self.cargado, reps, None, err, None, vuelta)     # (es opcional: con carpetas no hace falta)
                return
            try:
                listas = core.listas_jellyfin()
            except Exception as e:  # noqa: BLE001
                listas, err = None, _("Couldn't read Jellyfin: {error}").format(error=e)
            datos_videos = None
            if listas is not None:
                try:
                    datos_videos = videos.datos_jellyfin()
                except Exception as e:  # noqa: BLE001 — sin videos se sigue viendo la música
                    core.registrar(f"couldn't read the videos in Jellyfin: {e}")
            GLib.idle_add(self.cargado, reps, listas, err, datos_videos, vuelta)
        threading.Thread(target=trabajar, daemon=True).start()

    def cargado(self, reps, listas, err, datos_videos=None, vuelta=None):
        """vuelta: la de cuando se empezó a leer; si después se recargó, esto ya es viejo."""
        if vuelta is not None and vuelta != self.vuelta:
            return False
        self.boton_recargar.set_sensitive(True)
        self.reproductores, self.listas, self.datos_videos = reps, listas, datos_videos
        anterior = self.actual["id"] if self.actual else getattr(self, "ultimo_id", None)
        self.cargando = True
        self.selector.set_model(Gtk.StringList.new([r["nombre"] for r in reps]))
        self.selector.set_visible(bool(reps))
        antes, self.antes_de_agregar = self.antes_de_agregar, None
        if antes is not None:
            anterior = next((r["id"] for r in reps if r["id"] not in antes), anterior)
        idx = next((i for i, r in enumerate(reps) if r["id"] == anterior), 0)
        if reps:
            self.selector.set_selected(idx)
        self.cargando = False
        self.mostrar()
        if err:
            self.toasts.add_toast(Adw.Toast(title=plano(err), timeout=8))
        return False

    def vaciar(self):
        self.tanda += 1           # (las filas que falten por armar eran de esta página)
        hijo = self.pagina.get_first_child()
        grupos = []
        while hijo is not None:      # (PreferencesPage guarda los grupos dentro de un scroll)
            grupos += buscar_grupos(hijo)
            hijo = hijo.get_next_sibling()
        for g in grupos:
            self.pagina.remove(g)

    def poner_estado(self, titulo, descripcion="", icono=None, hijo=None):
        """Muestra una StatusPage en lugar de la página del reproductor (sin la barra de acciones)."""
        estado = Adw.StatusPage(title=titulo, description=GLib.markup_escape_text(descripcion or ""),
                                icon_name=icono, child=hijo)
        if self.estado is not None:
            self.contenido.remove(self.estado)
        self.estado = estado
        self.contenido.add_child(estado)
        self.contenido.set_visible_child(estado)
        self.vista.set_reveal_bottom_bars(False)

    # -------------------------------------------------------------- vista

    def mostrar(self):
        if self.cargando:
            return
        # (lo que medía la sección de podcasts: mientras se arma otra vez, la página no se encoge ni salta)
        alto = (self.actual["id"], self.grupo_hablado.get_height()) if self.actual and self.grupo_hablado else None
        self.grupo_hablado = None
        self.vaciar()
        self.barra = None
        for aviso in (self.aviso_sync, self.aviso_sin_jellyfin, self.aviso_jellyfin, self.aviso_desconectado,
                      self.aviso_carpeta):
            aviso.set_revealed(False)
        self.barra_avance.set_visible(False)
        problema = core.problema_music_sync()
        if problema:
            self.actual = None
            self.poner_estado(_("Jellywheel can't work yet"), problema, "dialog-warning-symbolic")
            return
        con_jellyfin, con_carpeta = bool(core.settings.jellyfin()), bool(core.settings.load().source)
        if not con_jellyfin and not con_carpeta and not self.reproductores:
            # (primera vez: los dos caminos. Con reproductores se siguen viendo: sus opciones y «Stop Managing» no
            # necesitan ninguno de los dos)
            self.actual = None
            botones = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
            botones.append(boton_pill(_("Folders on This Computer…"), "suggested-action", self.elegir_carpeta))
            botones.append(boton_pill(_("Jellyfin Playlists…"), "", self.abrir_preferencias))
            self.poner_estado(_("Where Is Your Music?"),
                              _("Pick artists, albums and .m3u playlists from a folder on this computer, or use the "
                                "playlists of your Jellyfin server. You can change it later, for each player."),
                              core.APP_ID, botones)
            return
        self.aviso_carpeta.set_revealed(not con_carpeta)
        if not self.reproductores:
            self.actual = None
            self.poner_estado(_("Connect Your Player"),
                              _("Plug yours in and add it. Adding it only writes its settings; nothing is deleted."),
                              "multimedia-player-symbolic",
                              boton_pill(_("Add Player…"), "suggested-action", self.agregar_reproductor))
            return
        r = self.actual = self.reproductores[self.selector.get_selected()]
        self.ultimo_id = r["id"]     # (los estados vacíos ponen actual en None: al volver, se sigue viendo este)
        try:
            c = core.conf_de(core.cargar_conf(estricto=True), r["id"])
        except core.ConfDanada as err:
            self.poner_estado(_("The settings are damaged"),
                              _("{error}. Nothing syncs in the meantime. “Start Over” sets them aside and you choose "
                                "the playlists again.").format(error=err),
                              "dialog-warning-symbolic",
                              boton_pill(_("Start Over…"), "destructive-action", self.confirmar_empezar))
            return
        self.modo = self.modo_de(c)
        en_carpetas = self.modo == core.CARPETAS
        self.aviso_sin_jellyfin.set_revealed(not en_carpetas and not con_jellyfin)
        self.aviso_jellyfin.set_revealed(not en_carpetas and con_jellyfin and self.listas is None)
        self.hay_datos = (self.biblioteca if en_carpetas else self.listas) is not None
        self.faltan = core.listas_faltantes(c, self.listas) if self.listas is not None else []
        self.recordar_nombres()
        self.contenido.set_visible_child(self.pagina)
        self.vista.set_reveal_bottom_bars(True)
        self.aviso_desconectado.set_revealed(not r["conectado"])
        e = self.progreso()
        self.medida = core.medida_de(r)

        # El reproductor: imagen, nombre, estado y, si se leyó Jellyfin (o la carpeta), el espacio
        g = Adw.PreferencesGroup()
        g.add(self.tarjeta(r, e))
        self.pagina.add(g)
        if e:
            self.barra = self.barra_avance
            self.barra.set_visible(True)
            self.aviso_sync.set_revealed(True)
            self.poner_avance(e)
        if self.hay_datos:
            g = Adw.PreferencesGroup()
            self.detalle = Adw.ExpanderRow(title=_("How It's Calculated"))
            self.filas_detalle = {}
            for clave, titulo in (("musica", _("Music")), ("extra", _("Menu Artwork and Database")),
                                  ("hablado", _("Podcasts and Audiobooks")), ("videos", _("Videos")),
                                  ("necesita", _("= Selection Size")), ("capacidad", _("Disk")),
                                  ("reserva", _("− Reserve music-sync Keeps Free")),
                                  ("otros", _("− Rockbox and Other Non-Music Files")),
                                  ("disponible", _("= Space for Music")), ("perfil", _("Format"))):
                f = Adw.ActionRow(title=titulo)
                if clave in ("musica", "perfil"):
                    f.add_css_class("property")      # (lo importante es el valor: las canciones, el formato)
                num = Gtk.Label(css_classes=["numeric"], selectable=True)
                f.add_suffix(num)
                self.detalle.add_row(f)
                self.filas_detalle[clave] = (f, num)
            g.add(self.detalle)
            self.pagina.add(g)

        if not c["configurado"]:
            g = Adw.PreferencesGroup(title=_("Jellywheel doesn't manage this player yet"),
                                     description=_("Choose below the music that goes on it. Until then, it isn't "
                                                   "synced and nothing on it is changed."))
            self.pagina.add(g)

        self.seccion_modo()
        if en_carpetas:
            self.seccion_carpetas(c)
        else:
            self.seccion_listas(c)
        self.seccion_hablado(c, alto[1] if alto and alto[0] == r["id"] else 0)
        if self.hay_datos:
            self.actualizar_total()

        if not en_carpetas and videos.admite_video(r, c):
            self.seccion_videos(r, c)

        # Opciones
        g = Adw.PreferencesGroup(title=_("Options"))
        for clave, titulo, sub in (
                ("auto", _("Sync When Plugged In"), _("Syncs on its own when you plug it in")),
                ("expulsar", _("Eject When Done"), _("Ready to unplug, and it keeps charging"))):
            s = Adw.SwitchRow(title=titulo, subtitle=sub, active=bool(c[clave]))
            s.connect("notify::active", self.cambio, clave)
            g.add(s)
        if r["conectado"] and (self.medida or {}).get("pide_modelo"):
            f = Adw.EntryRow(title=_("iPod Model Number (in the iPod's Settings → About, for example MC297)"),
                             text=self.medida.get("numero_modelo", ""), show_apply_button=True)
            f.connect("apply", self.poner_modelo, r)
            g.add(f)
        if c["configurado"]:
            soltar = Adw.ActionRow(title=_("Stop Managing It"),
                                   subtitle=_("Gives it back its settings from before Jellywheel (if it isn't plugged "
                                              "in, the next time you plug it in). No music is deleted."))
            boton = Gtk.Button(label=_("Stop Managing…"), valign=Gtk.Align.CENTER)
            boton.connect("clicked", self.confirmar_soltar)
            soltar.add_suffix(boton)
            g.add(soltar)
        self.pagina.add(g)

        # Acciones (en la barra de abajo)
        self.boton_ver.set_sensitive(r["conectado"])
        self.poner_boton_sinc(r, e)

    def seccion_listas(self, c):
        """Las listas de Jellyfin, con su casilla y lo que agregan o liberan."""
        g = Adw.PreferencesGroup(title=_("Jellyfin Playlists"),
                                 description=_("Songs from the checked playlists go on this player. Playlists are "
                                               "created and edited in Jellyfin. On the right: how much space "
                                               "unchecking a playlist frees, or how much checking one adds (a song "
                                               "in two playlists counts once)."))
        self.pagina.add(g)
        if self.listas is None:
            g.add(fila(_("Couldn't Read Jellyfin"), _("Check the connection and reload")))
        else:
            todas = Gtk.Switch(active=c["listas"] is None, valign=Gtk.Align.CENTER)
            todas.update_property([Gtk.AccessibleProperty.LABEL], [_("All Playlists")])
            sufijo_grupo = Gtk.Box(spacing=8, valign=Gtk.Align.CENTER,
                                   tooltip_text=_("Including ones you create later, and favorites"))
            sufijo_grupo.append(Gtk.Label(label=_("All Playlists")))
            sufijo_grupo.append(todas)
            g.set_header_suffix(sufijo_grupo)
            self.casillas, self.sufijos = {}, {}
            elegidas = core.elegidas_de(c, self.listas)
            perfil = self.medida["perfil"]
            for lid in self.faltan:
                g.add(self.fila_faltante(c, lid, self.listas, video=False))
            for l in self.listas:
                if l["id"] == core.FAVORITOS and not l["canciones"] and l["id"] not in elegidas:
                    continue        # (sin favoritos en Jellyfin, la fila no aporta nada)
                subtitulo = ngettext("{n} song · {duration} · ≈ {size} on the player",
                                     "{n} songs · {duration} · ≈ {size} on the player", l["canciones"]).format(
                    n=l["canciones"], duration=duracion(l["segundos"]),
                    size=core.tamano_legible(core.tamano_lista(l, perfil)))
                favoritos = l["id"] == core.FAVORITOS
                # (el ícono de la estrella ya dice que son los favoritos: el «♥» del nombre sobra)
                nombre = l["nombre"].lstrip("♥").strip() if favoritos else l["nombre"]
                fila_l = Adw.ActionRow(title=plano(nombre), subtitle=subtitulo)
                chk = Gtk.CheckButton(valign=Gtk.Align.CENTER)
                chk.set_active(l["id"] in elegidas)
                chk.set_sensitive(c["listas"] is not None)
                chk.connect("toggled", self.cambio_listas)
                # (add_prefix agrega a la izquierda: queda la casilla, el ícono y el nombre)
                fila_l.add_prefix(Gtk.Image(icon_name="starred-symbolic" if favoritos else "view-list-symbolic"))
                fila_l.add_prefix(chk)
                fila_l.set_activatable_widget(chk)
                sufijo = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.CENTER)
                tipo = Gtk.Label(xalign=1, css_classes=["caption", "dim-label"])
                num = Gtk.Label(xalign=1, css_classes=["numeric"])
                sufijo.append(tipo)
                sufijo.append(num)
                fila_l.add_suffix(sufijo)
                self.casillas[l["id"]] = chk
                self.sufijos[l["id"]] = (tipo, num)
                g.add(fila_l)
            if len(self.listas) == 1:
                g.add(fila(_("No Playlists in Jellyfin"),
                           _("Create them in Jellyfin: ⋮ → Add to playlist → New playlist")))
            todas.connect("notify::active", self.cambio_todas)

    # -------------------------------------------------------------- de dónde sale la música

    def modo_de(self, c):
        """El modo del reproductor; uno que todavía no se configuró empieza en carpetas si no hay Jellyfin."""
        if "modo" not in c and not c["configurado"] and not core.settings.jellyfin():
            return core.CARPETAS
        return core.modo(c)

    def seccion_modo(self):
        g = Adw.PreferencesGroup(title=_("Music From"))
        primero = None
        for modo, titulo, sub in (
                (core.JELLYFIN, _("Jellyfin Playlists"), _("The playlists and favorites of your Jellyfin server")),
                (core.CARPETAS, _("Folders on This Computer"),
                 _("Artists, albums and .m3u playlists in the music folder"))):
            f = Adw.ActionRow(title=titulo, subtitle=sub)
            radio = Gtk.CheckButton(valign=Gtk.Align.CENTER, active=modo == self.modo)
            if primero is None:
                primero = radio
            else:
                radio.set_group(primero)
            radio.connect("toggled", self.cambio_modo, modo)
            f.add_prefix(radio)
            f.set_activatable_widget(radio)
            g.add(f)
        self.pagina.add(g)

    def cambio_modo(self, radio, modo):
        if not radio.get_active() or modo == self.modo:
            return
        r = self.actual
        c = core.conf_de(core.cargar_conf(), r["id"])

        def cambiar():
            if self.actual and self.actual["id"] == r["id"]:
                self.guardar(modo=modo)
            self.mostrar()
        if not c["configurado"]:
            GLib.idle_add(lambda: cambiar() and False)
            return
        if core.seleccion_vacia({**c, "modo": modo}):
            cuerpo = _("Nothing changes on it until you choose music there. From then on, its next sync leaves only "
                       "that on the player, and takes off the rest of what was synced to it.")
        else:
            cuerpo = _("Its next sync leaves on the player only the music already chosen there, and takes off the "
                       "rest of what was synced to it.")
        cuerpo += " " + _("What's chosen now is kept, in case you come back.")
        titulo = _("Use Folders on This Computer?") if modo == core.CARPETAS else _("Use Jellyfin Playlists?")
        self.confirmar(titulo, cuerpo, _("Change"), cambiar, si_no=self.mostrar)

    def elegir_carpeta(self):
        """La carpeta de la música, sin pasar por Preferencias (en el primer uso, o en modo carpetas)."""
        def guardar(ruta):
            try:
                guardar_carpeta(ruta)
            except (OSError, ValueError) as e:
                self.toasts.add_toast(Adw.Toast(title=plano(_("Couldn't save: {error}").format(error=e))))
                return
            self.cargar()
        pedir_carpeta(self, guardar)

    def leer_biblioteca(self):
        """Lee la carpeta de la música en un hilo; después, en el mismo hilo, la duración de las canciones que haya que
        convertir (la primera vez tarda; luego se recuerda), y entonces ajusta las cuentas."""
        vuelta = self.vuelta

        def trabajar():
            try:
                b, error = carpetas.escanear(), None
            except Exception as e:  # noqa: BLE001
                core.registrar(f"window: couldn't read the music folder: {e}")
                b, error = None, str(e)
            GLib.idle_add(self.biblioteca_leida, vuelta, b, error)
            if b is not None and carpetas.detalles(b, parar=lambda: vuelta != self.vuelta):
                GLib.idle_add(self.detalles_leidos, vuelta)
        self.leyendo = threading.Thread(target=trabajar, daemon=True)
        self.leyendo.start()

    def biblioteca_leida(self, vuelta, b, error):
        if vuelta == self.vuelta:
            self.biblioteca, self.error_biblioteca = b, error
            if self.actual is not None and self.modo == core.CARPETAS:
                self.mostrar()
        return False

    def detalles_leidos(self, vuelta):
        if vuelta == self.vuelta and self.actual is not None and self.modo == core.CARPETAS and self.hay_datos:
            self.actualizar_total()
            if self.elegir is not None:
                self.elegir.recalcular()
        return False

    def seccion_carpetas(self, c):
        """Lo elegido de la carpeta de la música, en resumen: se marca en otra ventana (ElegirMusica), que puede tener
        miles de filas."""
        s = core.settings.load()
        g = Adw.PreferencesGroup(title=_("Music on This Computer"),
                                 description=_("What's checked goes on this player, with whatever you add to those "
                                               "folders later. What you uncheck comes off it."))
        self.pagina.add(g)
        f = Adw.ActionRow(title=_("Music Folder"), subtitle=plano(s.source_text() if s.source else _("Not chosen")))
        f.add_prefix(Gtk.Image(icon_name="folder-music-symbolic"))
        boton = Gtk.Button(label=_("Choose…"), valign=Gtk.Align.CENTER)
        boton.connect("clicked", lambda *_a: self.elegir_carpeta())
        f.add_suffix(boton)
        g.add(f)
        if not s.source:
            return
        b = self.biblioteca
        if b is None:
            if self.error_biblioteca:
                g.add(fila(_("Couldn't Read the Music Folder"), self.error_biblioteca))
                return
            f = Adw.ActionRow(title=_("Reading the music folder…"))
            f.add_prefix(Gtk.Spinner(spinning=True))
            g.add(f)
            if self.leyendo is None:
                self.leer_biblioteca()
            return
        sel = carpetas.Seleccion(b, c)
        faltan = sel.faltan()
        for entrada in faltan[:20]:
            f = Adw.ActionRow(title=plano(_("“{name}” Isn't There").format(name=carpetas.nombre(entrada))),
                              subtitle=_("It was chosen, and it's no longer in the music folder or has no music that "
                                         "can be found. While it's here, nothing syncs."),
                              tooltip_text=entrada)
            f.add_css_class("error")
            f.add_prefix(Gtk.Image(icon_name="dialog-warning-symbolic"))
            quitar = Gtk.Button(label=_("Remove"), valign=Gtk.Align.CENTER)
            quitar.connect("clicked", self.quitar_entrada, entrada)
            f.add_suffix(quitar)
            g.add(f)
        if len(faltan) > 20:
            n = len(faltan) - 20
            g.add(fila(ngettext("And {n} More", "And {n} More", n).format(n=n), ""))
        enteros = sum(1 for a in b.carpetas if sel.estado(a) is True)
        en_parte = sum(1 for a in b.carpetas if sel.estado(a) is None)
        partes = [ngettext("{n} artist", "{n} artists", enteros).format(n=enteros)] if enteros else []
        if en_parte:
            partes.append(ngettext("some albums of {n} artist", "some albums of {n} artists", en_parte).format(
                n=en_parte))
        for pagina, titulo, sub, icono, hay in (
                ("carpetas", _("Artists and Albums"), " · ".join(partes) or _("None chosen"),
                 "avatar-default-symbolic", b.carpetas),
                ("listas", _("Playlists"), _("{n} of {total} chosen").format(
                    n=sum(1 for li in b.listas if li.entrada in sel.listas), total=len(b.listas)) if b.listas
                 else _("No .m3u or .m3u8 files in the music folder"), "view-list-symbolic", b.listas)):
            f = Adw.ActionRow(title=titulo, subtitle=sub, activatable=bool(hay))
            f.add_prefix(Gtk.Image(icon_name=icono))
            if hay:
                f.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))
                f.connect("activated", self.abrir_elegir, pagina)
            g.add(f)
        if not b.canciones:
            g.add(fila(_("No Music in This Folder"), _("Is it the right one, and is its disk connected?")))

    def abrir_elegir(self, _f, pagina):
        self.elegir = ElegirMusica(self, self.biblioteca, pagina)
        self.elegir.present()

    def quitar_entrada(self, _b, entrada):
        sel = carpetas.Seleccion(self.biblioteca, core.conf_de(core.cargar_conf(), self.actual["id"]))
        sel.quitar(entrada)
        self.guardar(**sel.valores())
        GLib.idle_add(self.mostrar)

    def tarjeta(self, r, e):
        """La tarjeta del reproductor: imagen, nombre, estado, modelo · disco · última sincronización y, con las
        listas (o la carpeta) leídas, la barra de espacio (la llena actualizar_total)."""
        tarjeta = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                          css_classes=["card", "tarjeta-reproductor"])
        arriba = Gtk.Box(spacing=18)
        icono, es_imagen = icono_reproductor(r)
        imagen = Gtk.Image(gicon=icono, pixel_size=96, valign=Gtk.Align.CENTER)
        if es_imagen:
            imagen.add_css_class("icon-dropshadow")
        arriba.append(imagen)
        textos = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, hexpand=True, valign=Gtk.Align.CENTER)
        textos.append(Gtk.Label(label=r["nombre"], xalign=0, ellipsize=Pango.EllipsizeMode.END,
                                css_classes=["title-2"]))
        if e:
            estado, clase = "● " + _("Syncing"), "accent"
        elif r["conectado"]:
            estado, clase = "● " + _("Connected"), "success"
        else:
            estado, clase = "○ " + _("Disconnected"), "dim-label"
        textos.append(Gtk.Label(label=estado, xalign=0, css_classes=["caption-heading", clase]))
        capacidad = self.medida["capacidad"]
        detalle = " · ".join(x for x in (
            de_core("nombre_modelo", r) or "", core.tamano_legible(capacidad) if capacidad else "",
            _("Last sync: {when}").format(when=core.ultima_sync(r))) if x)
        textos.append(Gtk.Label(label=detalle, xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR,
                                selectable=True, css_classes=["dim-label"]))
        self.archivo_avance = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.MIDDLE, visible=False,
                                        css_classes=["caption", "dim-label"])
        textos.append(self.archivo_avance)
        arriba.append(textos)
        tarjeta.append(arriba)
        if not self.hay_datos:
            return tarjeta

        fila_barra = Gtk.Box(spacing=12)
        self.barra_espacio = BarraCapacidad()
        self.porcentaje = Gtk.Label(css_classes=["numeric", "heading"])
        fila_barra.append(self.barra_espacio)
        fila_barra.append(self.porcentaje)
        self.leyenda = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, column_spacing=14, row_spacing=6,
                                   min_children_per_line=2, max_children_per_line=5, homogeneous=False)
        self.resumen = Gtk.Label(xalign=0, wrap=True, selectable=True)
        self.aviso = Gtk.Label(xalign=0, wrap=True, css_classes=["dim-label", "caption"])
        for w in (fila_barra, self.leyenda, self.resumen, self.aviso):
            tarjeta.append(w)
        return tarjeta

    def poner_barra(self, o, rep):
        """Los segmentos y la leyenda de la barra de espacio (rep: core.reparto). Si algo no cabe, la barra se estira
        hasta abarcarlo y lo que sobra va en rojo."""
        legible = core.tamano_legible
        self.leyenda.remove_all()
        items = [("musica", _("Music"), "≈ " + legible(o["necesita"]))]
        if o["hablado"]:
            items.append(("hablado", _("Podcasts and Audiobooks"), "≈ " + legible(o["hablado"])))
        if o["videos"]:
            items.append(("videos", _("Videos"), "≈ " + legible(o["videos"])))
        if not o["capacidad"]:
            self.barra_espacio.poner({})
        else:
            sobra = rep["musica_sobra"] + rep["hablado_sobra"] + rep["videos_sobra"]
            total = rep["total"]
            self.barra_espacio.poner({"musica": rep["musica"] / total, "hablado": rep["hablado"] / total,
                                      "videos": rep["videos"] / total,
                                      "no-cabe": sobra / total, "otros": o["otros"] / total,
                                      "reserva": o["reserva"] / total})
            libre = rep["libre"]
            if sobra:
                items.append(("no-cabe", _("Doesn't Fit"), "≈ " + legible(sobra)))
            if o["otros"]:
                items.append(("otros", _("Other Files"), legible(o["otros"])))
            items.append(("reserva", _("Reserve"), legible(o["reserva"])))
            items.append(("libre", _("Free"), "≈ " + legible(libre)))
        for clase, titulo, valor in items:
            self.leyenda.append(item_leyenda(clase, titulo, valor))
        hijo = self.leyenda.get_first_child()
        while hijo is not None:       # (la leyenda solo se lee: que el teclado no se detenga en ella)
            hijo.set_focusable(False)
            hijo = hijo.get_next_sibling()

    def videos_elegidos(self, r, c):
        """(cuántos, bytes estimados) de los videos elegidos para r, o (0, 0) si no copia videos o no se pudieron
        leer. Lo que ocupan si ya están convertidos; si no, una cota por la duración (videos.estimado)."""
        d = self.datos_videos
        if not d or not videos.activo(c) or not videos.admite_video(r, c):
            return 0, 0
        sel = videos.seleccion(c, d)
        return len(sel), sum(videos.estimado(v) for v in sel.values())

    def actualizar_total(self):
        r = self.actual
        c = core.conf_de(core.cargar_conf(), r["id"])
        if self.modo == core.CARPETAS:
            elegidas = None
            o = core.ocupacion_de(r, carpetas.Seleccion(self.biblioteca, c).canciones(), videos_fijos=True,
                                  hablado_fijo=not hablado.activo(c))
        else:
            elegidas = core.elegidas_de(c, self.listas)
            o = core.ocupacion(r, self.listas, elegidas, hablado_fijo=not hablado.activo(c))
        o["n_videos"], o["videos"] = self.videos_elegidos(r, c)
        o["episodios"], o["libros"], o["hablado"] = self.hablado_elegido(r, c)
        elegido = o["necesita"] + o["hablado"] + o["videos"]
        legible = core.tamano_legible
        if not o["capacidad"]:       # (nunca se conectó aquí y music-sync no guardó su tamaño)
            o["disponible"] = 0
        rep = core.reparto(o, o["videos"], o["hablado"])
        fraccion = rep["fraccion"]
        sobran = o["necesita"] - o["disponible"] if o["disponible"] else 0

        self.poner_barra(o, rep)
        self.porcentaje.set_label(core.porcentaje(fraccion))
        self.porcentaje.set_css_classes(["numeric", "heading"] + (["error"] if sobran > 0 else
                                                                  ["warning"] if fraccion > CASI else []))
        n = o["canciones"]
        texto = ngettext("≈ {needed} of {available} · {n} song", "≈ {needed} of {available} · {n} songs", n).format(
            needed=legible(o["necesita"]), available=legible(o["disponible"]), n=n)
        if not o["disponible"]:
            texto = ngettext("≈ {needed} · {n} song · capacity unknown: plug in the player to measure it",
                             "≈ {needed} · {n} songs · capacity unknown: plug in the player to measure it", n).format(
                needed=legible(o["necesita"]), n=n)
            self.resumen.set_css_classes([])
            self.porcentaje.set_label("")
        elif sobran > 0:
            if o["perfil"].get("when_full") == "fit":
                aviso = _("⚠ Over by ≈ {size}: music-sync will copy what fits and leave the rest out.")
            else:
                aviso = _("⚠ Over by ≈ {size}: uncheck some music. It won't sync like this.")
            texto = aviso.format(size=legible(sobran)) + "\n" + texto
            self.resumen.set_css_classes(["error"])
        elif o["hablado"] or o["videos"]:
            demas = self.textos_hablado(o)
            if o["videos"]:
                demas.append(ngettext("{n} video", "{n} videos", o["n_videos"]).format(n=o["n_videos"]))
            # TRANSLATORS: {songs} is "2,982 songs" and {videos} is "312 videos" or "12 episodes · 3 audiobooks"
            texto = _("≈ {needed} of {available} · {songs} · {videos} · ≈ {left} left").format(
                needed=legible(elegido), available=legible(o["disponible"]),
                songs=ngettext("{n} song", "{n} songs", n).format(n=n),
                videos=" · ".join(demas),
                left=legible(rep["libre"]))
            if rep["videos_sobra"]:
                texto = _("⚠ The videos go over by ≈ {size}: the ones that fit are copied, in order, and the rest "
                          "are left out.").format(size=legible(rep["videos_sobra"])) + "\n" + texto
            if rep["hablado_sobra"]:
                texto = _("⚠ The podcasts and audiobooks go over by ≈ {size}: the ones that fit are copied, and the "
                          "rest are left out.").format(size=legible(rep["hablado_sobra"])) + "\n" + texto
            self.resumen.set_css_classes(["warning"] if fraccion > CASI else [])
        else:
            texto = ngettext("≈ {needed} of {available} · {n} song · ≈ {left} left",
                             "≈ {needed} of {available} · {n} songs · ≈ {left} left", n).format(
                needed=legible(o["necesita"]), available=legible(o["disponible"]), n=n, left=legible(-sobran))
            self.resumen.set_css_classes(["warning"] if fraccion > CASI else [])
        self.resumen.set_label(texto)
        self.barra_espacio.update_property([Gtk.AccessibleProperty.DESCRIPTION], [texto])
        if o["medida"]:
            aviso = _("Format and disk as measured on {date}.").format(date=o["medida"])
        else:
            aviso = _("Format and disk are assumed: plug in the player to measure them.")
        if elegidas is None and carpetas.pendientes(self.biblioteca):
            aviso += " " + _("Reading how long the songs are: the size gets more exact in a moment.")
        if elegidas is not None and (o["perfil"]["whole_albums"] or o["perfil"]["keep_listed"]):
            aviso += " " + _("⚠ The profile copies whole albums or keeps songs that left the playlists: the estimate "
                             "leaves that out and falls short.")
        if fraccion > CASI:
            aviso += " " + _("When you change the music on a nearly full player, music-sync writes the new songs "
                             "before deleting the old ones: if they don't fit, first sync with some music removed, "
                             "then add the new.")
        self.aviso.set_label(aviso)

        p = o["perfil"]
        musica = ngettext("{n} song", "{n} songs", o["canciones"]).format(n=o["canciones"])
        if o["convertidas"]:
            musica += "; " + ngettext("{n} converted to MP3 {quality}", "{n} converted to MP3 {quality}",
                                      o["convertidas"]).format(n=o["convertidas"], quality=p["quality"])
        if o["ignoradas"]:
            musica += "; " + ngettext("{n} that music-sync doesn't copy (WMA or another format)",
                                      "{n} that music-sync doesn't copy (WMA or another format)",
                                      o["ignoradas"]).format(n=o["ignoradas"])
        formato = _("MP3 as is")
        formato += ", " + (_("AAC as is") if p["keep_lossy"] else _("AAC to MP3"))
        formato += ", " + (_("FLAC to ALAC") if p["allow_lossless"] and p["ipod"] else (
            _("FLAC as is") if p["allow_lossless"] else _("FLAC to MP3 {quality}").format(quality=p["quality"])))
        valores = {"musica": (musica, "≈ " + legible(o["musica"])),
                   "extra": (None, "≈ " + legible(o["extra"])),
                   "videos": (ngettext("{n} video, converted for the player: what the converted ones take, and at "
                                       "most {rate} for the rest", "{n} videos, converted for the player: what the "
                                       "converted ones take, and at most {rate} for the rest", o["n_videos"]).format(
                                  n=o["n_videos"], rate=_("{size}/min").format(
                                      size=legible(videos.BYTES_POR_SEGUNDO * 60))) if o["videos"] else None,
                              "≈ " + legible(o["videos"])),
                   "hablado": (" · ".join(self.textos_hablado(o)) or None, "≈ " + legible(o["hablado"])),
                   "necesita": (None, "≈ " + legible(elegido)),
                   "capacidad": (None, legible(o["capacidad"])),
                   "reserva": (None, legible(o["reserva"])),
                   "otros": (None if o["medida"] else _("not measured: plug in the player"), legible(o["otros"])),
                   "disponible": (None, legible(o["disponible"])),
                   "perfil": (formato, "")}
        for clave, (sub, num) in valores.items():
            f, lbl = self.filas_detalle[clave]
            f.set_subtitle(sub or "")
            lbl.set_label(num)
        self.detalle.set_subtitle(_("{music} · {size} disk").format(music=musica, size=legible(o["capacidad"])))

        for lid, v in (core.aportes(self.listas, elegidas, p) if elegidas is not None else {}).items():
            if lid not in self.sufijos:
                continue
            tipo, num = self.sufijos[lid]
            if lid in elegidas:
                tipo.set_label(_("frees"))
                num.set_label(f"≈ {legible(v)}")
                num.set_css_classes(["numeric"])
            elif o["disponible"] and o["necesita"] + v > o["disponible"]:
                tipo.set_label(_("doesn't fit"))
                num.set_label(_("+{size} (over by {over})").format(
                    size=legible(v), over=legible(o["necesita"] + v - o["disponible"])))
                num.set_css_classes(["numeric", "error"])
            else:
                tipo.set_label(_("adds"))
                num.set_label(f"+{legible(v)}")
                num.set_css_classes(["numeric"])

        # (para el ícono de la barra: «selección 83 %»)
        self.guardar(seleccion={"necesita": elegido, "disponible": o["disponible"],
                                "fecha": time.strftime("%Y-%m-%d %H:%M")})

    # -------------------------------------------------------------- cambios

    def recordar_nombres(self):
        """Guarda el nombre de hoy de las listas elegidas del reproductor que se ve (core.recordar_nombres), para
        poder nombrarlas si un día se borran en Jellyfin."""
        d = self.datos_videos
        with contextlib.suppress(OSError, core.ConfDanada):
            core.recordar_nombres(self.actual["id"], self.listas, d["listas"] if d else None)

    def guardar(self, **valores):
        """core.cambiar para el reproductor que se está viendo; si la configuración se dañó, avisa y vuelve a
        mostrar (con el botón para empezar de nuevo)."""
        try:
            c = core.cambiar(self.actual["id"], **valores)
            if "listas" in valores or "video_listas" in valores:
                self.recordar_nombres()
            return c
        except core.ConfDanada:
            self.toasts.add_toast(Adw.Toast(title=_("The settings are damaged: the change wasn't saved."), timeout=8))
            GLib.idle_add(self.mostrar)
            return None

    def confirmar(self, titulo, cuerpo, boton, al_aceptar, si_no=lambda: None):
        """Pregunta antes de algo que no se deshace con un clic; la respuesta destructiva no es la por defecto."""
        dialogo = Adw.AlertDialog(heading=titulo, body=cuerpo)
        dialogo.add_response("cancelar", _("Cancel"))
        dialogo.add_response("aceptar", boton)
        dialogo.set_response_appearance("aceptar", Adw.ResponseAppearance.DESTRUCTIVE)
        dialogo.set_default_response("cancelar")
        dialogo.set_close_response("cancelar")
        dialogo.connect("response", lambda _d, respuesta: al_aceptar() if respuesta == "aceptar" else si_no())
        dialogo.present(self)

    def confirmar_empezar(self):
        self.confirmar(_("Start Over?"),
                       _("The damaged settings are moved aside, not deleted. Then you choose the playlists of each "
                         "player again."),
                       _("Start Over"), lambda: self.empezar_de_nuevo(None))

    def empezar_de_nuevo(self, _b):
        destino = core.apartar_conf_danada()
        aviso = _("The damaged settings were moved to {path}").format(path=destino)
        self.toasts.add_toast(Adw.Toast(title=plano(aviso), timeout=10))
        self.mostrar()

    def fila_faltante(self, c, lid, listas, video):
        """El aviso de una lista elegida que ya no existe en Jellyfin: con su nombre si Jellywheel lo recuerda
        (core.NOMBRES), y con «Elegir la nueva» si hay una lista con su mismo nombre (borrada y vuelta a crear)."""
        nombre, nueva = core.nombre_guardado(c, lid), core.reemplazo(c, lid, listas)
        if not nombre:          # (configuración de antes de recordar los nombres: solo queda el id)
            titulo = _("Video Playlist Deleted in Jellyfin") if video else _("Playlist Deleted in Jellyfin")
            sub = (_("It was chosen (id {id}) and no longer exists: while it's here, no videos sync. Remove it.")
                   if video else
                   _("It was chosen (id {id}) and no longer exists: while it's here, nothing syncs. Remove it, or "
                     "choose the new one if you created it again.")).format(id=lid)
        else:
            titulo = (_("Video Playlist “{name}” Deleted in Jellyfin") if video else
                      _("Playlist “{name}” Deleted in Jellyfin")).format(name=nombre)
            if nueva and video:
                sub = _("It was chosen and no longer exists, but there's a new video playlist with the same name. "
                        "While this one is here, no videos sync.")
            elif nueva:
                sub = _("It was chosen and no longer exists, but there's a new playlist with the same name. While "
                        "this one is here, nothing syncs.")
            elif video:
                sub = _("It was chosen and no longer exists: while it's here, no videos sync. Remove it.")
            else:
                sub = _("It was chosen and no longer exists: while it's here, nothing syncs. Remove it, or check "
                        "another one.")
        f = Adw.ActionRow(title=plano(titulo), subtitle=plano(sub), tooltip_text=f"id {lid}")
        f.add_css_class("error")
        f.add_prefix(Gtk.Image(icon_name="dialog-warning-symbolic"))
        clave = "video_listas" if video else "listas"
        if nueva:
            elegir = Gtk.Button(label=_("Choose the New One"), valign=Gtk.Align.CENTER,
                                css_classes=["suggested-action"])
            elegir.connect("clicked", self.elegir_nueva, clave, lid, nueva)
            f.add_suffix(elegir)
        quitar = Gtk.Button(label=_("Remove"), valign=Gtk.Align.CENTER)
        quitar.connect("clicked", self.elegir_nueva, clave, lid, None)
        f.add_suffix(quitar)
        return f

    def elegir_nueva(self, _b, clave, lid, nueva):
        """Cambia la lista borrada lid por la nueva en su mismo lugar, o la quita (nueva None)."""
        c = core.conf_de(core.cargar_conf(), self.actual["id"])
        ids = c.get(clave) or []
        self.guardar(**{clave: core.reemplazar_id(ids, lid, nueva) if nueva else [i for i in ids if i != lid]})
        GLib.idle_add(self.mostrar)

    def confirmar_soltar(self, _b):
        r = self.actual
        if r["conectado"]:
            cuerpo = _("It gets back its settings from before Jellywheel, and Jellywheel stops syncing it. No music is "
                       "deleted.")
        else:
            cuerpo = _("It isn't plugged in: the next time you plug it in, it gets back its settings from before "
                       "Jellywheel instead of syncing. No music is deleted.")
        self.confirmar(_("Stop Managing {player}?").format(player=r["nombre"]), cuerpo, _("Stop Managing"),
                       lambda: self.actual and self.actual["id"] == r["id"] and self.soltar(None))

    def soltar(self, _b):
        r = self.actual

        def trabajar():
            try:
                _ok, msg = core.soltar(fresco(r))
            except (OSError, core.ConfDanada) as e:
                msg = _("couldn't do it: {error}").format(error=e)
            GLib.idle_add(lambda: (self.toasts.add_toast(Adw.Toast(title=plano(msg), timeout=8)), self.mostrar()))
        threading.Thread(target=trabajar, daemon=True).start()

    def poner_modelo(self, fila_e, r):
        texto = fila_e.get_text()

        def trabajar():
            try:
                core.poner_modelo(r, texto)
                aviso = _("Model number saved.")
            except (OSError, ValueError, core.ConfDanada) as e:
                aviso = str(e)
            GLib.idle_add(lambda: self.toasts.add_toast(Adw.Toast(title=plano(aviso), timeout=8)) and False)
            GLib.idle_add(lambda: self.mostrar() and False)
        threading.Thread(target=trabajar, daemon=True).start()

    def cambio(self, fila_sw, _p, clave):
        self.guardar(**{clave: fila_sw.get_active()})

    def cambio_todas(self, fila_sw, _p):
        todas = fila_sw.get_active()
        for chk in self.casillas.values():
            chk.set_sensitive(not todas)
        if todas:
            for chk in self.casillas.values():
                chk.handler_block_by_func(self.cambio_listas)
                chk.set_active(True)
                chk.handler_unblock_by_func(self.cambio_listas)
            self.guardar(listas=None, configurado=True)
        else:
            self.cambio_listas()
        self.actualizar_total()

    def cambio_listas(self, *_):
        """Guarda lo marcado. Elegir listas es lo que hace que Jellywheel empiece a administrar el reproductor
        (configurado). Las listas borradas en Jellyfin se conservan hasta que se quitan con su botón: si no,
        desaparecerían sin que se note."""
        elegidas = [lid for lid, chk in self.casillas.items() if chk.get_active()]
        favoritos = core.FAVORITOS in elegidas
        listas = [lid for lid in elegidas if lid != core.FAVORITOS] + list(self.faltan)
        antes = core.conf_de(core.cargar_conf(), self.actual["id"])["configurado"]
        self.guardar(listas=listas, favoritos=favoritos, configurado=antes or bool(elegidas))
        if not antes and elegidas:
            self.mostrar()          # (desaparece el aviso de «todavía no lo administra»)
        else:
            self.actualizar_total()

    # -------------------------------------------------------------- podcasts y audiolibros

    def seccion_hablado(self, c, alto=0):
        """Podcasts y audiolibros (fuentes.py, hablado.py): apagado por defecto. Su contenido se cambia en su lugar
        (llenar_hablado), sin volver a armar la página: así el desplazamiento no se mueve."""
        g = self.grupo_hablado = Adw.PreferencesGroup(
            title=_("Podcasts and Audiobooks"),
            description=_("From Audiobookshelf or from a folder on this computer. They're copied after the music. "
                          "Jellywheel only removes the ones it copied."))
        self.pagina.add(g)
        self.partes_hablado, self.filas_hablado = [], {}
        sw = Adw.SwitchRow(title=_("Copy Podcasts and Audiobooks"), active=bool(hablado.conf_hablado(c)["hablado"]))
        if self.medida.get("hablado"):
            sw.set_subtitle(_("Turning it off leaves on the player what was already copied. To take something off, "
                              "uncheck it and sync."))
        sw.connect("notify::active", self.cambio_hablado)
        g.add(sw)
        self.llenar_hablado(c, alto)

    def fuente_hablada(self, c):
        """El origen elegido; mientras no se haya elegido ninguno, el que esté configurado."""
        if "hablado_fuente" not in c and not fuentes.conf_abs() and any(fuentes.carpetas().values()):
            return fuentes.CARPETA
        return hablado.conf_hablado(c)["hablado_fuente"]

    def parte_hablado(self, w):
        self.grupo_hablado.add(w)
        self.partes_hablado.append(w)

    def llenar_hablado(self, c=None, alto=0):
        """Lo que va debajo del interruptor: el origen y sus programas, o por qué no se ven. alto: lo que medía."""
        c = c or core.conf_de(core.cargar_conf(), self.actual["id"])
        for w in self.partes_hablado:
            self.grupo_hablado.remove(w)
        self.partes_hablado, self.filas_hablado, self.forma_hablado = [], {}, None
        self.tanda += 1
        self.por_armar.clear()
        self.grupo_hablado.set_size_request(-1, -1)
        if not hablado.conf_hablado(c)["hablado"]:
            return
        self.origen_hablado(c)
        if self.por_armar:
            self.grupo_hablado.set_size_request(-1, alto or -1)
            if self.armar_filas(self.tanda):
                GLib.idle_add(self.armar_filas, self.tanda)

    def armar_filas(self, tanda):
        """Arma filas de programas por un momento y sigue cuando la ventana esté libre: con cientos se congelaba."""
        if tanda != self.tanda:
            return False
        hasta = time.monotonic() + 0.015
        while self.por_armar and time.monotonic() < hasta:
            grupo, f, args = self.por_armar.popleft()
            grupo.add(f(*args))
        if not self.por_armar:
            self.grupo_hablado.set_size_request(-1, -1)
        return bool(self.por_armar)

    def origen_hablado(self, c):
        con_abs, con_carpeta = bool(fuentes.conf_abs()), any(fuentes.carpetas().values())
        if not con_abs and not con_carpeta:
            self.parte_hablado(self.fila_preferencias(
                _("Nothing Set Up Yet"), _("Add your Audiobookshelf server or choose a folder on this computer")))
            return
        fuente, primero = self.fuente_hablada(c), None
        for cual, titulo, sub in (
                (fuentes.ABS, "Audiobookshelf", _("Knows what you've finished: it comes off the player by itself")),
                (fuentes.CARPETA, _("Folder on This Computer"), _("You manage it by hand"))):
            f = Adw.ActionRow(title=titulo, subtitle=sub)
            radio = Gtk.CheckButton(valign=Gtk.Align.CENTER, active=cual == fuente)
            if primero is None:
                primero = radio
            else:
                radio.set_group(primero)
            radio.connect("toggled", self.cambio_fuente_hablada, cual)
            f.add_prefix(radio)
            f.set_activatable_widget(radio)
            self.parte_hablado(f)
        if fuente == fuentes.ABS and not con_abs:
            self.parte_hablado(self.fila_preferencias(_("Audiobookshelf Isn't Set Up"), _("Add its address and API key")))
        elif fuente == fuentes.CARPETA and not con_carpeta:
            self.parte_hablado(self.fila_preferencias(_("No Folder Chosen"),
                                                      _("Choose the folder of your podcasts or audiobooks")))
        else:
            if fuente == fuentes.ABS and self.actual["conectado"] and self.medida.get("sin_registro"):
                self.parte_hablado(self.fila_sin_registro())
            self.programas_hablados(c, fuente)

    def fila_sin_registro(self):
        """ProkBox5g y Rockbox solo anotan lo que se escucha si su registro está encendido (core.sin_registro)."""
        sub = _("Until its play log is on, what you finish in that firmware doesn't count. Add the line “play log: on” to "
                ".rockbox/config.cfg on the player and restart it.")
        if self.actual["ipod"]:
            sub += " " + _("What you finish in Apple's firmware does count.")
        f = fila(_("ProkBox5g or Rockbox Isn't Noting What You Hear"), sub)
        f.add_prefix(Gtk.Image(icon_name="dialog-information-symbolic"))
        return f

    def fila_preferencias(self, titulo, sub):
        f = fila(titulo, sub)
        boton = Gtk.Button(label=_("Preferences…"), valign=Gtk.Align.CENTER)
        boton.connect("clicked", lambda *_a: self.abrir_preferencias())
        f.add_suffix(boton)
        return f

    def fila_error_hablado(self, lectura):
        fuente, _tipos = lectura
        f = fila(_("Couldn't Read Audiobookshelf") if fuente == fuentes.ABS else _("Couldn't Read the Folder"),
                 con_punto(self.error_hablado[lectura]) + " " +
                 _("Until it can be read, nothing changes in the podcasts and audiobooks on the player."))
        f.add_prefix(Gtk.Image(icon_name="dialog-warning-symbolic"))
        otra = Gtk.Button(label=_("Try Again"), valign=Gtk.Align.CENTER)
        otra.connect("clicked", lambda *_a: self.releer_hablado(lectura))
        f.add_suffix(otra)
        return f

    def leer_hablado(self, lectura):
        """Lee en un hilo. Lo que llegue después de recargar se descarta (vuelta)."""
        if lectura in self.leyendo_hablado:
            return
        vuelta = self.vuelta

        def trabajar():
            try:
                programas, error = fuentes.leer(*lectura, detener=lambda: vuelta != self.vuelta), None
            except Exception as e:  # noqa: BLE001 — se dice en la sección; la música se sigue viendo
                if vuelta != self.vuelta:
                    return           # (se recargó: esto ya no interesa)
                core.registrar(f"window: couldn't read the podcasts and audiobooks: {e}")
                programas, error = None, str(e)
            GLib.idle_add(self.hablado_leido, vuelta, lectura, programas, error)
        self.leyendo_hablado[lectura] = threading.Thread(target=trabajar, daemon=True)
        self.leyendo_hablado[lectura].start()

    def releer_hablado(self, lectura):
        self.error_hablado.pop(lectura, None)
        GLib.idle_add(self.refrescar_hablado)      # (el botón oprimido está en lo que se cambia)

    def hablado_leido(self, vuelta, lectura, programas, error):
        if vuelta != self.vuelta:
            return False
        self.leyendo_hablado.pop(lectura, None)
        if error is None:
            self.programas[lectura] = programas
            self.error_hablado.pop(lectura, None)
        else:
            self.programas.pop(lectura, None)
            self.error_hablado[lectura] = error
        if self.actual is None or self.grupo_hablado is None or not self.partes_hablado:
            return False
        c = core.conf_de(core.cargar_conf(), self.actual["id"])
        if self.por_armar or self.forma_hablado is None or self.forma_hablado != self.forma_de(c):
            return self.refrescar_hablado()
        fuente = self.fuente_hablada(c)           # (los mismos programas: solo cambian sus cuentas)
        for p in (p for ps in self.programas.values() for p in ps):
            if p["id"] in self.filas_hablado:
                self.poner_texto_programa(c, p, fuente)
        if self.hay_datos:
            self.actualizar_total()
        return False

    def forma_de(self, c):
        """Qué filas tiene la sección, para saber si hay que armarlas otra vez."""
        fuente, forma = self.fuente_hablada(c), []
        for tipo in ("podcast", "libro"):
            lectura = lectura_hablada(fuente, tipo)
            de_aqui = [p for p in self.programas.get(lectura) or () if p["tipo"] == tipo]
            forma.append((lectura, self.error_hablado.get(lectura), lectura in self.programas,
                          faltan_hablados(c, fuente, tipo, de_aqui), [(p["id"], p["titulo"]) for p in de_aqui]))
        return forma

    def refrescar_hablado(self):
        """Rehace la sección y las cuentas de la tarjeta; nada más de la página cambia."""
        if self.actual is None or self.grupo_hablado is None:
            return False
        self.llenar_hablado(alto=self.grupo_hablado.get_height())
        if self.hay_datos:
            self.actualizar_total()
        return False

    def programas_hablados(self, c, fuente):
        """Los dos grupos, Podcasts y Audiobooks, con una fila por programa. Con carpetas se lee cada una aparte: si
        falla la de audiolibros, los podcasts se ven igual."""
        con_abs = fuente == fuentes.ABS
        if con_abs:            # (una sola lectura: lo que le pase vale para los dos)
            lectura = lectura_hablada(fuente, "podcast")
            if lectura in self.error_hablado:
                self.parte_hablado(self.fila_error_hablado(lectura))
                return
            if lectura not in self.programas:
                self.parte_hablado(fila_leyendo())
                self.leer_hablado(lectura)
                return
        self.recordar_hablado()
        conf = hablado.conf_hablado(c)
        textos = {
            ("podcast", True): _("Each one keeps its newest unfinished episodes on the player. What you finish, there "
                                 "or in Audiobookshelf, comes off by itself and gets marked as finished in "
                                 "Audiobookshelf."),
            ("libro", True): _("Each one goes whole, and comes off once you finish it."),
            ("podcast", False): _("Every episode in the folder goes on the player, and one you delete from the folder comes "
                                  "off. To take off a whole podcast, uncheck it before you delete it."),
            ("libro", False): _("Each one goes whole. To take one off, uncheck it before you delete it from the "
                                "folder.")}
        for tipo, titulo in (("podcast", _("Podcasts")), ("libro", _("Audiobooks"))):
            elegidos, lectura = conf[clave_hablada(fuente, tipo)], lectura_hablada(fuente, tipo)
            if lectura is None and not elegidos:
                continue               # (sin carpeta para esto)
            g = Adw.PreferencesGroup(title=titulo, description=textos[tipo, con_abs], margin_top=18)
            self.parte_hablado(g)
            if lectura in self.error_hablado:
                g.add(self.fila_error_hablado(lectura))
                continue
            if lectura and lectura not in self.programas:
                g.add(fila_leyendo())
                self.leer_hablado(lectura)
                continue
            de_aqui = [p for p in self.programas.get(lectura) or () if p["tipo"] == tipo]
            for i in faltan_hablados(c, fuente, tipo, de_aqui):
                g.add(self.fila_hablado_faltante(c, i, clave_hablada(fuente, tipo), con_abs))
            for p in de_aqui:
                self.por_armar.append((g, self.fila_programa, (c, p, fuente, p["id"] in elegidos)))
            if not de_aqui and lectura:
                g.add(fila(_("No Podcasts Here Yet") if tipo == "podcast" else _("No Audiobooks Here Yet"),
                           _("Add them in Audiobookshelf and reload") if con_abs else
                           _("Put them in the folder and reload")))
        self.forma_hablado = self.forma_de(c)

    def fila_programa(self, c, p, fuente, elegido):
        f = Adw.ActionRow(title=plano(p["titulo"]))
        chk = Gtk.CheckButton(valign=Gtk.Align.CENTER, active=elegido)
        chk.connect("toggled", self.cambio_programa, p, fuente)
        f.add_prefix(chk)
        f.set_activatable_widget(chk)
        self.filas_hablado[p["id"]] = [f, None]
        self.poner_texto_programa(c, p, fuente)
        if elegido:
            self.poner_numero(c, p, fuente)
        return f

    def poner_numero(self, c, p, fuente):
        """Cuántos episodios van, en un podcast marcado de Audiobookshelf. Se arma al marcarlo la primera vez."""
        f, num = self.filas_hablado[p["id"]]
        if num is not None or fuente != fuentes.ABS or p["tipo"] != "podcast":
            return
        num = Gtk.SpinButton.new_with_range(1, MAX_EPISODIOS, 1)
        num.set_value(hablado.conf_hablado(c)["episodios"].get(p["id"], hablado.EPISODIOS))
        num.set_width_chars(2)
        num.set_valign(Gtk.Align.CENTER)
        num.set_tooltip_text(_("Episodes to keep on the player"))
        num.update_property([Gtk.AccessibleProperty.LABEL], [_("Episodes to keep on the player")])
        sin_rueda(num)
        num.connect("value-changed", self.cambio_episodios, p, fuente)
        f.add_suffix(num)
        self.filas_hablado[p["id"]][1] = num

    def poner_texto_programa(self, c, p, fuente):
        self.filas_hablado[p["id"]][0].set_subtitle(plano(self.texto_programa(c, p, fuente)))

    def texto_programa(self, c, p, fuente):
        """Autor · cuántos episodios · lo que ocupa en el reproductor lo que va de él o, sin marcar, lo que agregaría."""
        clave = clave_hablada(fuente, p["tipo"])
        solo = {**c, "hablado": True, "hablado_fuente": fuente, "podcasts_abs": [], "libros_abs": [],
                "podcasts_carpeta": [], "libros_carpeta": [], clave: [p["id"]]}
        van = hablado.seleccion(solo, [p])
        n = len(p["piezas"])
        partes = [p["autor"]] if p.get("autor") and p["autor"] != p["titulo"] else []
        if p["tipo"] == "podcast":
            partes.append(ngettext("{n} episode", "{n} episodes", n).format(n=n))
        elif n > 1:
            partes.append(ngettext("{n} file", "{n} files", n).format(n=n))
        seg = int(sum(x["seg"] or 0 for x in p["piezas"])) if p["tipo"] == "libro" else 0
        if seg:
            partes.append(duracion(seg))
        tamano = core.tamano_legible(sum(hablado.estimado(x) for x in van.values()))
        marcado, k = p["id"] in hablado.conf_hablado(c)[clave], len(van)
        if not van:
            if n:
                partes.append(_("finished: nothing to copy"))
        elif k == n:
            partes.append((_("≈ {size} on the player") if marcado else _("would add ≈ {size}")).format(size=tamano))
        else:
            partes.append((ngettext("{n} goes on the player: ≈ {size}", "{n} go on the player: ≈ {size}", k) if marcado
                           else ngettext("would add {n}: ≈ {size}", "would add {n}: ≈ {size}", k)).format(
                n=k, size=tamano))
        return " · ".join(partes)

    def fila_hablado_faltante(self, c, pid, clave, con_abs):
        """El aviso de un programa elegido que ya no está en el origen, como fila_faltante."""
        nombre = (c.get(core.NOMBRES_HABLADO) or {}).get(pid) or ("" if con_abs else os.path.basename(pid.split(":", 2)[-1]))
        titulo = _("“{name}” Isn't There").format(name=nombre) if nombre else _("A Chosen Program Isn't There")
        sub = (_("It was chosen and is no longer in Audiobookshelf: while it's here, no podcasts or audiobooks sync. "
                 "Remove it.") if con_abs else
               _("It was chosen and is no longer in the folder: while it's here, no podcasts or audiobooks sync. "
                 "Remove it."))
        f = Adw.ActionRow(title=plano(titulo), subtitle=sub, tooltip_text=pid)
        f.add_css_class("error")
        f.add_prefix(Gtk.Image(icon_name="dialog-warning-symbolic"))
        quitar = Gtk.Button(label=_("Remove"), valign=Gtk.Align.CENTER)
        quitar.connect("clicked", self.quitar_hablado, f, clave, pid)
        f.add_suffix(quitar)
        return f

    def recordar_hablado(self):
        """Guarda el título de los programas elegidos, para poder nombrar uno que después falte."""
        with contextlib.suppress(OSError, core.ConfDanada):
            core.recordar_hablado(self.actual["id"], CLAVES_HABLADAS.values(),
                                  [p for programas in self.programas.values() for p in programas])

    def hablado_elegido(self, r, c):
        """(episodios, audiolibros, bytes estimados) de lo que iría a r. Si algo de lo elegido no se ha leído o falta, la
        sincronización deja lo que haya: cuenta lo medido en el reproductor."""
        if not hablado.activo(c):
            return 0, 0, 0
        conf, programas = hablado.conf_hablado(c), []
        fuente = conf["hablado_fuente"]
        for tipo in ("podcast", "libro"):
            if conf[clave_hablada(fuente, tipo)]:
                de_aqui = [p for p in self.programas.get(lectura_hablada(fuente, tipo)) or () if p["tipo"] == tipo]
                if faltan_hablados(c, fuente, tipo, de_aqui):
                    return 0, 0, int(self.medida.get("hablado") or 0)
                programas += de_aqui
        piezas = hablado.seleccion(c, programas).values()
        return (sum(1 for p in piezas if p["tipo"] == "podcast"),
                len({p["programa"] for p in piezas if p["tipo"] == "libro"}), sum(hablado.estimado(p) for p in piezas))

    def textos_hablado(self, o):
        """[«12 episodios», «3 audiolibros»], solo lo que haya."""
        return ([ngettext("{n} episode", "{n} episodes", o["episodios"]).format(n=o["episodios"])]
                if o["episodios"] else []) + (
            [ngettext("{n} audiobook", "{n} audiobooks", o["libros"]).format(n=o["libros"])] if o["libros"] else [])

    def cambio_hablado(self, sw, _p):
        valores = {"hablado": sw.get_active()}
        if sw.get_active():
            c = core.conf_de(core.cargar_conf(), self.actual["id"])
            if fuentes.conf_abs() or any(fuentes.carpetas().values()):
                valores["hablado_fuente"] = self.fuente_hablada(c)
        if self.guardar(**valores) is not None:
            self.refrescar_hablado()

    def cambio_fuente_hablada(self, radio, fuente):
        """Pasar al otro origen: si hay algo copiado o elegido, se pregunta, como en cambio_modo."""
        if not radio.get_active():
            return
        r = self.actual
        c = core.conf_de(core.cargar_conf(), r["id"])
        conf, antes = hablado.conf_hablado(c), self.fuente_hablada(c)
        if fuente == antes:
            return

        def cambiar():
            if self.actual and self.actual["id"] == r["id"]:
                self.guardar(hablado_fuente=fuente)
            self.refrescar_hablado()
        if not self.medida.get("hablado") and not any(conf[clave_hablada(antes, t)] for t in ("podcast", "libro")):
            GLib.idle_add(lambda: cambiar() and False)      # (el radio oprimido está en lo que se cambia)
            return
        if any(conf[clave_hablada(fuente, t)] for t in ("podcast", "libro")):
            cuerpo = _("Its next sync leaves on the player only the podcasts and audiobooks already chosen there, and takes "
                       "off the ones that came from the other source.")
        else:
            cuerpo = _("Nothing comes off the player until you choose something there. From then on, its next sync takes off "
                       "the podcasts and audiobooks that came from the other source.")
        cuerpo += " " + _("What's chosen now is kept, in case you come back.")
        self.confirmar(_("Use Audiobookshelf?") if fuente == fuentes.ABS else _("Use a Folder on This Computer?"), cuerpo,
                       _("Change"), cambiar, si_no=self.refrescar_hablado)

    def cambio_programa(self, chk, p, fuente):
        """Marcar o desmarcar uno: solo cambian su fila y las cuentas."""
        clave, si = clave_hablada(fuente, p["tipo"]), chk.get_active()
        c = core.conf_de(core.cargar_conf(), self.actual["id"])
        ids = [i for i in hablado.conf_hablado(c)[clave] if i != p["id"]] + ([p["id"]] if si else [])
        c = self.guardar(hablado_fuente=fuente, **{clave: ids})
        if c is None:
            return
        self.recordar_hablado()
        if si:
            self.poner_numero(c, p, fuente)
        num = self.filas_hablado[p["id"]][1]
        if num is not None:
            num.set_visible(si)
        self.poner_texto_programa(c, self.programa_leido(p), fuente)
        if self.hay_datos:
            self.actualizar_total()

    def programa_leido(self, p):
        """p como está en la última lectura (la fila puede ser de una anterior)."""
        return next((x for ps in self.programas.values() for x in ps if x["id"] == p["id"]), p)

    def cambio_episodios(self, num, p, fuente):
        c = core.conf_de(core.cargar_conf(), self.actual["id"])
        c = self.guardar(episodios={**hablado.conf_hablado(c)["episodios"], p["id"]: num.get_value_as_int()})
        if c is None:
            return
        self.poner_texto_programa(c, self.programa_leido(p), fuente)
        if self.hay_datos:
            self.actualizar_total()

    def quitar_hablado(self, _b, f, clave, pid):
        """Quita uno que falta. Solo se va su fila, y el foco del teclado pasa a la de al lado."""
        c = core.conf_de(core.cargar_conf(), self.actual["id"])
        c = self.guardar(**{clave: [i for i in hablado.conf_hablado(c)[clave] if i != pid]})
        if c is None:
            return
        vecina = f.get_next_sibling() or f.get_prev_sibling()
        if vecina is None:
            GLib.idle_add(self.refrescar_hablado)
            return

        def quitar():
            if f.get_root() is None:       # (la sección ya se armó otra vez)
                return False
            vecina.child_focus(Gtk.DirectionType.TAB_FORWARD)
            grupo = f.get_ancestor(Adw.PreferencesGroup)
            grupo.remove(f)
            self.forma_hablado = self.forma_de(c)
            if self.hay_datos:
                self.actualizar_total()
            return False
        GLib.idle_add(quitar)

    # -------------------------------------------------------------- videos

    def seccion_videos(self, r, c):
        """Videoclips de Jellyfin (videos.py): apagado por defecto. Las listas de video de Jellyfin y los favoritos de
        las bibliotecas elegidas van a la carpeta «Music Videos» del reproductor, convertidos para el iPod."""
        v = videos.conf_videos(c)
        g = Adw.PreferencesGroup(
            title=_("Videos"),
            description=_("Music videos from Jellyfin, converted for the iPod (320×240) and copied to its “{folder}” "
                          "folder after the music, for a firmware that plays videos from folders, such as ProkBox5g. "
                          "Apple's firmware doesn't see them. Jellywheel only removes the videos it copied.")
            .format(folder=videos.CARPETA))
        self.pagina.add(g)
        sw = Adw.SwitchRow(title=_("Copy Videos"), active=bool(v["videos"]))
        sw.connect("notify::active", self.cambio_video_activo)
        g.add(sw)
        d = self.datos_videos
        if not v["videos"]:
            return
        if r.get("ipod"):
            apple = Adw.SwitchRow(
                title=_("Also in Apple's Firmware"),
                subtitle=_("In Videos → Music Videos. They go in Apple's database instead of the “{folder}” folder: "
                           "one copy, which ProkBox5g also finds.").format(folder=videos.CARPETA),
                active=bool(v["video_apple"]))
            apple.connect("notify::active", self.cambio, "video_apple")
            g.add(apple)
        if d is None:
            g.add(fila(_("Couldn't Read the Videos in Jellyfin"), _("Check the connection and reload")))
            return
        elegidas = set(v["video_listas"])
        for lid in videos.listas_faltantes(c, d):
            g.add(self.fila_faltante(c, lid, d["listas"], video=True))
        for l in d["listas"]:
            n = len(l["videos"])
            seg = int(sum(x["seg"] for x in l["videos"]))
            fila_l = Adw.ActionRow(title=plano(l["nombre"]), subtitle=ngettext(
                "{n} video · {duration} · ≈ {size} on the player", "{n} videos · {duration} · ≈ {size} on the player",
                n).format(n=n, duration=duracion(seg), size=core.tamano_legible(
                    sum(videos.estimado(x) for x in l["videos"]))))
            chk = Gtk.CheckButton(valign=Gtk.Align.CENTER, active=l["id"] in elegidas)
            chk.connect("toggled", self.cambio_video_lista, l["id"])
            fila_l.add_prefix(Gtk.Image(icon_name="video-x-generic-symbolic"))
            fila_l.add_prefix(chk)
            fila_l.set_activatable_widget(chk)
            g.add(fila_l)
        if not d["listas"]:
            g.add(fila(_("No Video Playlists in Jellyfin"),
                       _("Create one in Jellyfin with music videos: ⋮ → Add to playlist → New playlist")))
        fav = Adw.ExpanderRow(title=_("Favorite Videos"), show_enable_switch=True,
                              enable_expansion=bool(v["video_favoritos"]),
                              subtitle=_("The videos marked as favorite in the checked libraries"))
        fav.add_prefix(Gtk.Image(icon_name="starred-symbolic"))
        fav.connect("notify::enable-expansion", self.cambio_video_favoritos)
        bibs = videos.bibliotecas_elegidas(c, d["bibliotecas"])
        self.casillas_bibs = {}
        for b in d["bibliotecas"]:
            n = len(d["favoritos"].get(b["id"], []))
            fb = Adw.ActionRow(title=plano(b["nombre"]),
                               subtitle=ngettext("{n} favorite", "{n} favorites", n).format(n=n))
            chk = Gtk.CheckButton(valign=Gtk.Align.CENTER, active=b["id"] in bibs)
            chk.connect("toggled", self.cambio_video_bibliotecas)
            fb.add_prefix(chk)
            fb.set_activatable_widget(chk)
            fav.add_row(fb)
            self.casillas_bibs[b["id"]] = chk
        g.add(fav)
        sel = videos.seleccion(c, d)
        total = sum(videos.estimado(x) for x in sel.values())
        g.add(fila(ngettext("{n} Video Chosen", "{n} Videos Chosen", len(sel)).format(n=len(sel)),
                   _("≈ {size} on the player. Converted videos are kept on this computer (up to {cache}) so they "
                     "aren't converted again.").format(size=core.tamano_legible(total),
                                                       cache=core.tamano_legible(videos.limite_cache()))))

    def cambio_video_activo(self, sw, _p):
        self.guardar(videos=sw.get_active())
        GLib.idle_add(self.mostrar)

    def cambio_video_lista(self, chk, lid):
        c = core.conf_de(core.cargar_conf(), self.actual["id"])
        listas = [i for i in videos.conf_videos(c)["video_listas"] if i != lid] + ([lid] if chk.get_active() else [])
        self.guardar(video_listas=listas)
        GLib.idle_add(self.mostrar)

    def cambio_video_favoritos(self, fila_e, _p):
        self.guardar(video_favoritos=fila_e.get_enable_expansion())
        GLib.idle_add(self.mostrar)

    def cambio_video_bibliotecas(self, *_):
        self.guardar(video_bibliotecas=[b for b, chk in self.casillas_bibs.items() if chk.get_active()])
        GLib.idle_add(self.mostrar)

    # -------------------------------------------------------------- acciones

    def ver(self, _b, primera=False):
        """La vista previa. primera: la de la primera sincronización fuera de Linux, que se confirma ahí mismo."""
        r = self.actual
        self.toasts.add_toast(Adw.Toast(title=_("Working out what would change…")))

        def trabajar():
            try:
                c = core.conf_de(core.cargar_conf(estricto=True), r["id"])
                actual = fresco(r)
                if not actual["conectado"]:
                    raise OSError(_("{player} isn't connected").format(player=r["nombre"]))
                if plataforma.NOMBRE == "mac" and not actual["montaje"]:
                    actual = {**actual, "montaje": core.montar(actual, a_pedido=True)}
                if c["configurado"] and not core.seleccion_vacia(c):
                    if core.modo(c) == core.CARPETAS:
                        carpetas.revisar(c)
                    core.aplicar_seleccion(actual, c)
                elif primera:
                    raise core.SinSeleccion(_("Choose what to sync first."))
                vista = core.huella(c) if primera else None
                codigo, salida = core.correr("preview", r["id"], "--details")
                if not codigo:
                    # (se vuelve a leer: music-sync pudo montar el reproductor)
                    texto, se_sabe = sincro.vista_hablado(fresco(r), c)
                    salida += texto
            except Exception as e:  # noqa: BLE001
                codigo, salida, vista = 1, str(e), None
            titulo = _("What would change on {player}").format(player=r["nombre"])
            if primera and vista and codigo == 0:
                GLib.idle_add(self.dialogo_texto, titulo, salida,
                              lambda: self.primera_confirmada(r, vista, not se_sabe))
            else:
                GLib.idle_add(self.dialogo_texto, titulo, salida)
        threading.Thread(target=trabajar, daemon=True).start()

    def primera_confirmada(self, r, vista, sin_hablado=False):
        """El usuario vio la vista previa de la primera sincronización y la aceptó (core.falta_confirmar). sin_hablado:
        no se le pudo mostrar qué cambiaría en los podcasts y audiolibros."""
        try:
            core.confirmar_primera(r["id"], vista, sin_hablado)
        except (OSError, core.ConfDanada):
            self.toasts.add_toast(Adw.Toast(title=_("The settings are damaged: the change wasn't saved."), timeout=8))
            return
        self.pedir_sincronizar(r)

    def poner_boton_sinc(self, r, e):
        """«Sincronizar ahora», o «Detener» mientras este reproductor se sincroniza (gris mientras para)."""
        self.detener_modo = bool(e)
        texto = _("Stop") if e else _("Sync Now")
        self.boton_sinc.get_child().set_label(texto)
        self.boton_sinc.set_tooltip_text(_("Stop safely: what was copied stays, the rest is copied next time")
                                         if e else texto)
        self.boton_sinc.set_css_classes(["pill", "destructive-action" if e else "suggested-action"])
        self.boton_sinc.set_sensitive(not deteniendo(e) if e else r["conectado"])

    def sincronizar(self, _b):
        if self.detener_modo:
            core.pedir_detener(self.actual["id"])
            self.boton_sinc.set_sensitive(False)
            self.toasts.add_toast(Adw.Toast(title=_("Stopping safely…")))
            return
        try:
            c = core.conf_de(core.cargar_conf(estricto=True), self.actual["id"])
        except core.ConfDanada:
            c = {}
        if core.falta_confirmar(c):
            self.ver(None, primera=True)
            return
        self.pedir_sincronizar(self.actual)

    def pedir_sincronizar(self, r):
        core.pedir_sincronizar(r["id"])
        if core.bandeja_viva():
            self.toasts.add_toast(Adw.Toast(title=_("Sent to the tray icon: watch its notifications.")))
            return
        aviso = Adw.Toast(title=_("The tray icon isn't running, and it's the one that syncs."), timeout=0,
                          button_label=_("Start It"))
        aviso.connect("button-clicked",
                      lambda *_: threading.Thread(target=plataforma.arrancar_bandeja, daemon=True).start())
        self.toasts.add_toast(aviso)

    def abrir_preferencias(self):
        Preferencias(self, self.cargar).present()

    def agregar_reproductor(self):
        if core.problema_music_sync():
            return
        antes = {r["id"] for r in self.reproductores}

        def al_agregar():
            self.antes_de_agregar = antes       # (al terminar de cargar, se muestra el nuevo)
            self.cargar()
        Agregar(self, al_agregar).present()

    def acerca(self):
        from jellywheel import __version__
        dialogo = Adw.AboutDialog(application_name="Jellywheel", application_icon=core.APP_ID, version=__version__,
                                  license_type=Gtk.License.GPL_3_0,
                                  website=core.WEB, issue_url=core.WEB + "/issues",
                                  debug_info=core.diagnostico(), debug_info_filename="jellywheel.txt",
                                  comments=_("Puts your music on an iPod or a music player, from Jellyfin playlists or "
                                             "from folders, and keeps it in sync when you plug it in. Podcasts and "
                                             "audiobooks too."))
        # TRANSLATORS: credit for the program that does the syncing
        dialogo.add_credit_section(_("Syncing by"), ["music-sync, Ballycon https://github.com/harry42203/music-sync"])
        dialogo.present(self)

    def ver_registro(self):
        try:
            with open(core.REGISTRO, encoding="utf-8") as f:
                texto = "".join(f.readlines()[-400:])
        except OSError:
            texto = _("No log yet.")
        self.dialogo_texto(_("Log"), texto)

    def dialogo_texto(self, titulo, texto, al_aceptar=None):
        """Un texto para leer. al_aceptar: abajo se pregunta si se sincroniza así (la primera vez, fuera de Linux)."""
        vista = Gtk.TextView(editable=False, monospace=True, wrap_mode=Gtk.WrapMode.WORD_CHAR)
        vista.get_buffer().set_text(texto or _("(empty)"))
        scroll = Gtk.ScrolledWindow(child=vista, vexpand=True)
        barra = Adw.HeaderBar(title_widget=Gtk.Label(label=titulo))
        caja = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        caja.append(barra)
        caja.append(scroll)
        w = Adw.Window(transient_for=self, modal=True, default_width=760, default_height=560, content=caja)
        if al_aceptar:
            pregunta = Gtk.Label(label=_("This is the first sync of this player from here. Songs listed as removed are "
                                         "deleted from it. Continue only if this is what you want."),
                                 wrap=True, xalign=0, hexpand=True)
            cancelar = Gtk.Button(label=_("Cancel"), valign=Gtk.Align.CENTER)
            cancelar.connect("clicked", lambda *_a: w.close())
            aceptar = Gtk.Button(label=_("Sync Now"), css_classes=["suggested-action"], valign=Gtk.Align.CENTER)
            aceptar.connect("clicked", lambda *_a: (w.close(), al_aceptar()))
            pie = Gtk.Box(spacing=12, margin_top=12, margin_bottom=12, margin_start=12, margin_end=12)
            for x in (pregunta, cancelar, aceptar):
                pie.append(x)
            caja.append(pie)
        cerrar_con_escape(w)
        w.present()
        return False


def probar_jellyfin(cfg):
    """El resultado de probar la conexión, en palabras del usuario (el detalle técnico va al registro)."""
    try:
        conexion = core.jf.connect(cfg)
    except Exception as e:  # noqa: BLE001
        core.registrar(f"Jellyfin test: {e}")
        return _("Couldn't reach Jellyfin at {address}. Check the address and that the server is running.").format(
            address=" / ".join(cfg["urls"]))
    try:
        uid = core.jf.user_id(conexion)
        n = len(core.jf.items(conexion, uid, IncludeItemTypes="Playlist", Recursive="true"))
    except core.jf.JellyfinError as e:
        core.registrar(f"Jellyfin test: {e}")
        if "API key" in str(e):
            return _("Jellyfin rejected the API key.")
        if "no Jellyfin user" in str(e):
            return _("There's no Jellyfin user called {user}.").format(user=cfg["user"])
        return _("Jellyfin answered with an error (details in the log).")
    except Exception as e:  # noqa: BLE001
        core.registrar(f"Jellyfin test: {e}")
        return _("Jellyfin answered with an error (details in the log).")
    return ngettext("Connected to {address} · {n} playlist", "Connected to {address} · {n} playlists", n).format(
        address=conexion["url"], n=n)


def probar_audiobookshelf(url, token):
    """El resultado de probar la conexión, en palabras del usuario. fuentes.ErrorFuente ya lo dice así, sin la llave."""
    try:
        d = fuentes.probar_abs(url, token)
    except Exception as e:  # noqa: BLE001
        core.registrar(f"Audiobookshelf test: {e}")
        return con_punto(str(e)) if isinstance(e, fuentes.ErrorFuente) else _(
            "Audiobookshelf answered with an error (details in the log).")
    return " · ".join((
        _("Connected as {user}").format(user=d["usuario"]),
        ngettext("{n} podcast", "{n} podcasts", d["podcasts"]).format(n=d["podcasts"]),
        ngettext("{n} audiobook", "{n} audiobooks", d["libros"]).format(n=d["libros"])))


CLAVES_HABLADAS = {(fuentes.ABS, "podcast"): "podcasts_abs", (fuentes.ABS, "libro"): "libros_abs",
                   (fuentes.CARPETA, "podcast"): "podcasts_carpeta", (fuentes.CARPETA, "libro"): "libros_carpeta"}
MAX_EPISODIOS = 99


def clave_hablada(fuente, tipo):
    """Dónde se guarda lo elegido de ese origen: cada uno conserva lo suyo al pasar al otro."""
    return CLAVES_HABLADAS[fuente, tipo]


def lectura_hablada(fuente, tipo):
    """Los argumentos de fuentes.leer con que se lee ese tipo; None si no tiene carpeta. Audiobookshelf se lee de una vez
    (no tener audiolibros allá no es un error); las carpetas, cada una aparte (un disco desconectado sí lo es)."""
    if fuente == fuentes.ABS:
        return fuente, ("podcast", "libro")
    return (fuente, (tipo,)) if fuentes.carpetas().get(tipo) else None


def faltan_hablados(c, fuente, tipo, programas):
    """Los elegidos de ese tipo que no están en programas."""
    elegidos = hablado.conf_hablado(c)[clave_hablada(fuente, tipo)]
    faltan = set(hablado.faltantes(c, programas))
    return [i for i in elegidos if i in faltan]


def fila_leyendo():
    f = Adw.ActionRow(title=_("Reading podcasts and audiobooks…"))
    f.add_prefix(Gtk.Spinner(spinning=True))
    return f


def con_punto(texto):
    """Un error (van en minúscula, para ir después de dos puntos) como una frase."""
    texto = texto.strip()[:1].upper() + texto.strip()[1:]
    return sincro.con_punto(texto)


def sin_rueda(num):
    """La rueda del ratón sobre un número lo cambiaría sin querer al recorrer la página."""
    for x in list(num.observe_controllers()):
        if isinstance(x, Gtk.EventControllerScroll):
            num.remove_controller(x)


def pedir_carpeta(ventana, al_elegir, titulo=None):
    """El diálogo del sistema para elegir una carpeta (la de la música, si no se dice otra); al_elegir(ruta) si se
    eligió una."""
    dialogo = Gtk.FileDialog(title=titulo or _("Music Folder"))

    def elegida(d, resultado):
        try:
            carpeta = d.select_folder_finish(resultado)
        except GLib.Error:
            return
        if carpeta and carpeta.get_path():
            al_elegir(carpeta.get_path())
    dialogo.select_folder(ventana, None, elegida)


def guardar_carpeta(ruta):
    s = core.settings.load()
    s.source, s.local_path = "local", ruta
    core.settings.save(s)


class Fila(GObject.Object):
    """Un artista, un álbum o una lista .m3u, como lo pide Gio.ListStore."""

    def __init__(self, nodo):
        super().__init__()
        self.nodo = nodo


MAX_ABIERTOS = 300     # al buscar, los artistas que se abren solos para mostrar el álbum encontrado


class ElegirMusica(Adw.Window):
    """Los artistas (que se abren en sus álbumes) y las listas .m3u de la carpeta de la música, con su casilla, lo que
    ocupan y un buscador. Cada cambio se guarda al instante, como en la ventana.

    Son Gtk.ListView: solo existen las filas que se ven, así que da igual que haya mil artistas. Al marcar algo se
    ponen al día solo esas (enlazadas)."""

    def __init__(self, padre, biblioteca, pagina):
        super().__init__(transient_for=padre, modal=True, title=_("Choose Music"), default_width=620,
                         default_height=700)
        self.padre, self.b = padre, biblioteca
        c = core.conf_de(core.cargar_conf(), padre.actual["id"])
        self.sel, self.antes = carpetas.Seleccion(biblioteca, c), c["configurado"]
        self.enlazadas, self.poniendo, self.tamanos, self.coincide = {}, False, {}, None

        self.paginas = Adw.ViewStack(vexpand=True)
        self.filtros = []
        for clave, titulo, icono, nodos in (
                ("carpetas", _("Artists and Albums"), "avatar-default-symbolic", biblioteca.carpetas),
                ("listas", _("Playlists"), "view-list-symbolic", biblioteca.listas)):
            if nodos:
                self.paginas.add_titled_with_icon(self.lista(nodos), clave, titulo, icono)
        if self.paginas.get_child_by_name(pagina):
            self.paginas.set_visible_child_name(pagina)
        buscar = Gtk.SearchEntry(placeholder_text=_("Search artists, albums and playlists"), hexpand=True,
                                 margin_start=12, margin_end=12, margin_top=6, margin_bottom=6)
        buscar.connect("search-changed", self.buscar)
        buscar.connect("stop-search", lambda *_a: self.close())
        buscar.set_key_capture_widget(self)
        self.total = Gtk.Label(wrap=True, css_classes=["numeric"], margin_top=9, margin_bottom=9, margin_start=12,
                               margin_end=12)
        vista = Adw.ToolbarView(content=self.paginas, bottom_bar_style=Adw.ToolbarStyle.RAISED)
        vista.add_top_bar(Adw.HeaderBar(title_widget=Adw.ViewSwitcher(stack=self.paginas,
                                                                      policy=Adw.ViewSwitcherPolicy.WIDE)))
        vista.add_top_bar(buscar)
        vista.add_bottom_bar(self.total)
        self.set_content(vista)
        cerrar_con_escape(self)
        self.connect("close-request", self.al_cerrar)
        self.poner_total()

    def al_cerrar(self, *_a):
        self.padre.elegir = None
        GLib.idle_add(self.padre.mostrar)
        return False

    # -------------------------------------------------------------- las filas

    def lista(self, nodos):
        tienda = Gio.ListStore(item_type=Fila)
        tienda.splice(0, 0, [Fila(n) for n in nodos])
        filtro = Gtk.CustomFilter.new(lambda f: self.coincide is None or self.coincide_nodo(f.nodo))
        filtrada = Gtk.FilterListModel(model=tienda, filter=filtro)

        def hijos(f):
            de = getattr(f.nodo, "hijos", None)
            if not de:
                return None
            t = Gio.ListStore(item_type=Fila)
            t.splice(0, 0, [Fila(h) for h in de])
            return t
        arbol = Gtk.TreeListModel.new(filtrada, False, False, hijos)
        fabrica = Gtk.SignalListItemFactory()
        fabrica.connect("setup", self.fila_nueva)
        fabrica.connect("bind", self.fila_enlazar)
        fabrica.connect("unbind", lambda _f, item: self.enlazadas.pop(item, None))
        visible = Gtk.NoSelection(model=arbol)
        self.filtros.append((filtro, arbol, visible))
        vista = Gtk.ListView(model=visible, factory=fabrica, single_click_activate=True)
        vista.connect("activate", lambda _v, pos: self.alternar(arbol.get_item(pos).get_item().nodo))
        return Gtk.ScrolledWindow(child=vista, hscrollbar_policy=Gtk.PolicyType.NEVER)

    def fila_nueva(self, _f, item):
        chk = Gtk.CheckButton(valign=Gtk.Align.CENTER)
        titulo = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END)
        sub = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END, css_classes=["caption", "dim-label"])
        textos = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True, valign=Gtk.Align.CENTER)
        textos.append(titulo)
        textos.append(sub)
        tamano = Gtk.Label(xalign=1, css_classes=["numeric", "dim-label"], margin_end=12)
        caja = Gtk.Box(spacing=12, margin_top=6, margin_bottom=6)
        for w in (chk, textos, tamano):
            caja.append(w)
        expansor = Gtk.TreeExpander(child=caja)
        expansor.partes = (chk, titulo, sub, tamano)
        item.set_child(expansor)
        chk.connect("toggled", lambda *_a: self.poniendo or self.alternar(item.get_item().get_item().nodo))

    def fila_enlazar(self, _f, item):
        expansor, renglon = item.get_child(), item.get_item()
        nodo = renglon.get_item().nodo
        expansor.set_list_row(renglon)
        chk, titulo, sub, _tamano = expansor.partes
        titulo.set_label(nodo.nombre)
        n = len(nodo.canciones)
        texto = ngettext("{n} song", "{n} songs", n).format(n=n)
        if isinstance(nodo, carpetas.Lista):
            if nodo.error:
                texto = _("Can't be read")
            elif nodo.fuera:
                texto += " · " + ngettext("{n} more isn't in the music folder", "{n} more aren't in the music folder",
                                          nodo.fuera).format(n=nodo.fuera)
        elif nodo.hijos:
            albumes = sum(1 for h in nodo.hijos if not h.entrada.endswith("/."))
            if albumes:
                texto = ngettext("{n} album", "{n} albums", albumes).format(n=albumes) + " · " + texto
        sub.set_label(texto)
        titulo.set_tooltip_text(nodo.error if getattr(nodo, "error", None) else nodo.entrada)
        chk.update_property([Gtk.AccessibleProperty.LABEL], [nodo.nombre])
        self.enlazadas[item] = nodo
        self.poner_fila(item, nodo)

    def poner_fila(self, item, nodo):
        chk, _titulo, _sub, tamano = item.get_child().partes
        es_lista = isinstance(nodo, carpetas.Lista)
        estado = nodo.entrada in self.sel.listas if es_lista else self.sel.estado(nodo)
        self.poniendo = True
        chk.set_inconsistent(estado is None)
        chk.set_active(estado is True)
        self.poniendo = False
        # (una lista sin nada que copiar no se puede marcar: music-sync se negaría; marcada sí se puede desmarcar)
        chk.set_sensitive(bool(nodo.canciones) or bool(estado))
        tamano.set_label("≈ " + core.tamano_legible(self.tamano(nodo)))

    def tamano(self, nodo):
        """Lo que ocupa en el reproductor (una suma por nodo, la primera vez que se ve)."""
        if nodo.entrada not in self.tamanos:
            perfil = self.padre.medida["perfil"]
            self.tamanos[nodo.entrada] = sum(core.costo(self.b.canciones[rel], perfil)[0]
                                             for rel in set(nodo.canciones))
        return self.tamanos[nodo.entrada]

    # -------------------------------------------------------------- cambios

    def alternar(self, nodo):
        if isinstance(nodo, carpetas.Lista):
            if nodo.canciones or nodo.entrada in self.sel.listas:
                self.sel.alternar_lista(nodo)
        else:
            self.sel.alternar(nodo)
        valores = self.sel.valores()
        self.antes = self.antes or bool(valores["carpetas"] or valores["listas_m3u"])
        if self.padre.guardar(modo=core.CARPETAS, configurado=self.antes, **valores) is None:
            self.close()          # (la configuración está dañada: la ventana lo dice)
            return
        self.poner_filas()
        self.poner_total()

    def poner_filas(self):
        for item, nodo in list(self.enlazadas.items()):
            self.poner_fila(item, nodo)

    def recalcular(self):
        """Se terminó de leer cuánto duran las canciones: los tamaños cambian un poco."""
        self.tamanos.clear()
        self.poner_filas()
        self.poner_total()

    def poner_total(self):
        self.padre.actualizar_total()
        self.total.set_label(self.padre.resumen.get_label())
        self.total.set_css_classes(["numeric", *self.padre.resumen.get_css_classes()])

    # -------------------------------------------------------------- buscar

    def coincide_nodo(self, nodo):
        return self.coincide(nodo.nombre) or any(self.coincide(h.nombre) for h in getattr(nodo, "hijos", ()))

    def buscar(self, entrada):
        texto = entrada.get_text().strip()
        self.coincide = carpetas.filtro(texto) if texto else None
        for filtro, arbol, visible in self.filtros:
            visible.set_model(None)      # (que la vista se entere una vez, no por cada artista que se abre)
            filtro.changed(Gtk.FilterChange.DIFFERENT)
            n = arbol.get_n_items() if self.coincide is not None else 0
            for pos in reversed(range(n if n <= MAX_ABIERTOS else 0)):   # (se encontró por un álbum: que se vea cuál)
                renglon = arbol.get_item(pos)
                if renglon.is_expandable() and not self.coincide(renglon.get_item().nodo.nombre):
                    renglon.set_expanded(True)
            visible.set_model(arbol)


def cerrar_con_escape(ventana):
    teclas = Gtk.ShortcutController()
    teclas.add_shortcut(Gtk.Shortcut(trigger=Gtk.ShortcutTrigger.parse_string("Escape"),
                                     action=Gtk.CallbackAction.new(lambda *_a: ventana.close() or True)))
    ventana.add_controller(teclas)


class Preferencias(Adw.Window):
    """La conexión con Jellyfin y la carpeta de la música. Lo guarda music-sync, en su configuración: la llave queda
    en un archivo que solo lee el usuario (settings.set_jellyfin). La de Audiobookshelf, igual (fuentes.guardar_abs); las
    carpetas de podcasts y audiolibros, en core.PREFERENCIAS."""

    def __init__(self, padre, al_guardar):
        super().__init__(transient_for=padre, modal=True, title=_("Preferences"), default_width=560,
                         default_height=620)
        self.al_guardar, self.carpeta = al_guardar, None
        local, remota, usuario, self.tiene_llave = core.settings.jellyfin_fields()
        s = core.settings.load()

        pagina = Adw.PreferencesPage()
        g = Adw.PreferencesGroup(title="Jellyfin",
                                 description=_("Only for players that take Jellyfin playlists; leave it empty if you "
                                               "choose the music from folders. Create the API key in Jellyfin: "
                                               "Dashboard → API Keys. It's saved only for your user."))
        self.local = Adw.EntryRow(title=_("Home Address (e.g. http://jellyfin.local:8096)"), text=local)
        self.remota = Adw.EntryRow(title=_("Remote Address (optional)"), text=remota)
        self.usuario = Adw.EntryRow(title=_("Jellyfin User"), text=usuario)
        self.llave = Adw.PasswordEntryRow(title=_("API Key (saved: leave it empty to keep it)")
                                          if self.tiene_llave else _("API Key"))
        for w in (self.local, self.remota, self.usuario, self.llave):
            g.add(w)
        self.prueba = Adw.ActionRow(title=_("Test Connection"), subtitle=_("Not tested"))
        probar = self.boton_probar = Gtk.Button(label=_("Test"), valign=Gtk.Align.CENTER)
        probar.connect("clicked", self.probar)
        self.prueba.add_suffix(probar)
        g.add(self.prueba)
        pagina.add(g)

        g = Adw.PreferencesGroup(title=_("Music"),
                                 description=_("The folder with your library, on this computer or a network mount. "
                                               "With Jellyfin, the same one Jellyfin reads. Jellywheel only reads it."))
        self.fila_carpeta = Adw.ActionRow(title=_("Music Folder"),
                                          subtitle=plano(s.source_text() if s.source else _("Not chosen")))
        self.fila_carpeta.set_subtitle_selectable(True)
        elegir = Gtk.Button(label=_("Choose…"), valign=Gtk.Align.CENTER)
        elegir.connect("clicked", self.elegir_carpeta)
        self.fila_carpeta.add_suffix(elegir)
        g.add(self.fila_carpeta)
        pagina.add(g)

        abs_ = fuentes.conf_abs() or {}
        self.tiene_llave_abs = bool(abs_.get("token"))
        g = Adw.PreferencesGroup(title=_("Audiobookshelf (optional)"),
                                 description=_("For podcasts and audiobooks. Create the API key in Audiobookshelf: "
                                               "Settings → API Keys. It's saved only for your user. Jellywheel only "
                                               "reads your library and marks what you finish."))
        self.abs_url = Adw.EntryRow(title=_("Address (e.g. http://audiobookshelf.local:13378)"),
                                    text=abs_.get("url") or "")
        self.abs_llave = Adw.PasswordEntryRow(title=_("API Key (saved: leave it empty to keep it)")
                                              if self.tiene_llave_abs else _("API Key"))
        self.prueba_abs = Adw.ActionRow(title=_("Test Connection"), subtitle=_("Not tested"))
        probar = self.boton_probar_abs = Gtk.Button(label=_("Test"), valign=Gtk.Align.CENTER)
        probar.connect("clicked", self.probar_abs)
        self.prueba_abs.add_suffix(probar)
        for w in (self.abs_url, self.abs_llave, self.prueba_abs):
            g.add(w)
        pagina.add(g)

        g = Adw.PreferencesGroup(title=_("Podcast and Audiobook Folders (optional)"),
                                 description=_("If you don't use Audiobookshelf. Inside, each folder is a podcast or an "
                                               "audiobook. Jellywheel only reads them."))
        self.habladas = {**{"podcast": "", "libro": ""}, **fuentes.carpetas()}
        self.filas_habladas = {}
        for tipo, titulo in (("podcast", _("Podcast Folder")), ("libro", _("Audiobook Folder"))):
            f = Adw.ActionRow(title=titulo)
            f.set_subtitle_selectable(True)
            quitar = Gtk.Button(icon_name="edit-clear-symbolic", valign=Gtk.Align.CENTER, css_classes=["flat"],
                                tooltip_text=_("Don't Use a Folder"))
            quitar.connect("clicked", lambda _b, t=tipo: self.poner_hablada(t, ""))
            elegir = Gtk.Button(label=_("Choose…"), valign=Gtk.Align.CENTER)
            elegir.connect("clicked", lambda _b, t=tipo, n=titulo: pedir_carpeta(
                self, lambda ruta: self.poner_hablada(t, ruta), n))
            f.add_suffix(quitar)
            f.add_suffix(elegir)
            self.filas_habladas[tipo] = (f, quitar)
            self.poner_hablada(tipo, self.habladas[tipo])
            g.add(f)
        pagina.add(g)

        g = Adw.PreferencesGroup(title=_("Language"))
        # (los nombres de los idiomas van en su propio idioma, para que se encuentren aunque no se entienda el resto)
        nombres = {"auto": _("Automatic (system)"), "en": "English", "es": "Español"}
        self.idiomas = [i for i in core.IDIOMAS if core.idioma_instalado(i)]
        self.fila_idioma = Adw.ComboRow(title=_("Interface Language"),
                                        model=Gtk.StringList.new([nombres[i] for i in self.idiomas]))
        self.fila_idioma.set_selected(self.idiomas.index(core.idioma()) if core.idioma() in self.idiomas else 0)
        g.add(self.fila_idioma)
        pagina.add(g)

        self.fila_inicio = None
        if plataforma.ELIGE_INICIO:          # (en Linux lo deja puesto install.sh)
            g = Adw.PreferencesGroup(title=_("Startup"))
            self.fila_inicio = Adw.SwitchRow(title=_("Start When You Log In"),
                                             subtitle=_("Needed to sync players when you plug them in"),
                                             active=plataforma.inicio_con_sesion())
            g.add(self.fila_inicio)
            pagina.add(g)

        self.toasts = Adw.ToastOverlay(child=pagina)
        cancelar = Gtk.Button(label=_("Cancel"))
        cancelar.connect("clicked", lambda *_: self.close())
        guardar = Gtk.Button(label=_("Save"), css_classes=["suggested-action"])
        guardar.connect("clicked", self.guardar)
        barra = Adw.HeaderBar(show_end_title_buttons=False, show_start_title_buttons=False)
        barra.pack_start(cancelar)
        barra.pack_end(guardar)
        caja = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        caja.append(barra)
        caja.append(self.toasts)
        self.toasts.set_vexpand(True)
        self.set_content(caja)
        cerrar_con_escape(self)

    def valores(self):
        llave = self.llave.get_text().strip()
        if not llave and self.tiene_llave:
            llave = (core.settings.jellyfin() or {}).get("api_key", "")
        return (self.local.get_text().strip(), self.remota.get_text().strip(), self.usuario.get_text().strip(),
                llave)

    def probado(self, f, boton, resultado):
        f.set_subtitle(resultado)
        boton.set_sensitive(True)
        return False

    def probar(self, _b):
        local, remota, usuario, llave = self.valores()
        if not (local or remota) or not usuario or not llave:
            self.prueba.set_subtitle(_("The address, the user or the API key is missing"))
            return
        self.prueba.set_subtitle(_("Testing…"))
        self.boton_probar.set_sensitive(False)         # (uno a la vez)
        cfg = {"urls": [u for u in (local, remota) if u], "user": usuario, "api_key": llave}

        def trabajar():
            GLib.idle_add(self.probado, self.prueba, self.boton_probar, probar_jellyfin(cfg))
        threading.Thread(target=trabajar, daemon=True).start()

    def poner_hablada(self, tipo, ruta):
        self.habladas[tipo] = ruta
        f, quitar = self.filas_habladas[tipo]
        f.set_subtitle(plano(ruta or _("Not chosen")))
        quitar.set_visible(bool(ruta))

    def valores_abs(self):
        """(dirección, llave): la que se escribió o, si se dejó vacía, la guardada."""
        return (self.abs_url.get_text().strip(),
                self.abs_llave.get_text().strip() or (fuentes.conf_abs() or {}).get("token", ""))

    def probar_abs(self, _b):
        url, token = self.valores_abs()
        if not url or not token:
            self.prueba_abs.set_subtitle(_("The address or the API key is missing"))
            return
        self.prueba_abs.set_subtitle(_("Testing…"))
        self.boton_probar_abs.set_sensitive(False)

        def trabajar():
            GLib.idle_add(self.probado, self.prueba_abs, self.boton_probar_abs, plano(probar_audiobookshelf(url, token)))
        threading.Thread(target=trabajar, daemon=True).start()

    def elegir_carpeta(self, _b):
        def elegida(ruta):
            self.carpeta = ruta
            self.fila_carpeta.set_subtitle(plano(ruta))
        pedir_carpeta(self, elegida)

    def guardar(self, _b):
        local, remota, usuario, llave = self.valores()
        sin_jellyfin = not (local or remota or usuario or self.llave.get_text().strip())
        if not sin_jellyfin and (not (local or remota) or not usuario or not llave):
            self.toasts.add_toast(Adw.Toast(title=_("Jellyfin needs an address, the user and the API key (or leave it "
                                                    "all empty).")))
            return
        abs_url, abs_token = self.valores_abs()
        if bool(abs_url) != bool(abs_token) and (abs_url or self.abs_llave.get_text().strip()):
            self.toasts.add_toast(Adw.Toast(title=_("Audiobookshelf needs an address and the API key (or leave both "
                                                    "empty).")))
            return
        if not self.carpeta and not core.settings.load().source:
            self.toasts.add_toast(Adw.Toast(title=_("Choose the music folder: without it nothing can be copied.")))
            return
        try:
            if not sin_jellyfin:
                core.settings.set_jellyfin(local, remota, usuario, llave)
            elif any(core.settings.jellyfin_fields()):
                core.settings.set_jellyfin("", "", "", "")      # (se vació a propósito: se olvida, con su llave)
            if (abs_url, abs_token) != tuple((fuentes.conf_abs() or {}).get(k, "") for k in ("url", "token")):
                fuentes.guardar_abs(abs_url, abs_token)         # (sin dirección: se olvida, con su llave)
            nuevas = {"carpeta_podcasts": self.habladas["podcast"], "carpeta_audiolibros": self.habladas["libro"]}
            if nuevas != {"carpeta_podcasts": "", "carpeta_audiolibros": "",
                          **{k: v for k, v in core.preferencias().items() if k in nuevas}}:
                core.guardar_preferencias(**nuevas)
            if self.carpeta:
                guardar_carpeta(self.carpeta)
            if self.fila_inicio and self.fila_inicio.get_active() != plataforma.inicio_con_sesion():
                plataforma.poner_inicio_con_sesion(self.fila_inicio.get_active())
        except (OSError, ValueError, fuentes.ErrorFuente) as e:
            self.toasts.add_toast(Adw.Toast(title=plano(_("Couldn't save: {error}").format(error=e))))
            return
        nuevo = self.idiomas[self.fila_idioma.get_selected()]
        if nuevo != core.idioma():
            core.guardar_preferencias(idioma=nuevo)
            cambiar_idioma()
            return
        self.close()
        self.al_guardar()


def cambiar_idioma():
    """El idioma se lee al arrancar: se reinicia el ícono (si no está sincronizando; si lo está, lo toma la próxima
    vez que arranque) y se vuelve a abrir la ventana."""
    try:
        sincronizando = bool(json.loads(comun.leer_texto(core.PROGRESO)))
    except (OSError, ValueError):
        sincronizando = False
    if not sincronizando and core.bandeja_viva():
        plataforma.reiniciar_bandeja(core.PID_BANDEJA, core.pedir_salir)
    soltar_ventana()
    plataforma.reemplazar_proceso(comun.comando_propio("window"), comun.entorno(independiente=True))


PRESETS = (("ipod-video", _("iPod Video (5th generation)")), ("ipod-classic", _("iPod classic")),
           ("ipod", _("Other iPod with Apple's firmware")), ("rockbox", _("Player with Rockbox (folders)")),
           ("plain", _("Folder-based player")))


class Agregar(Adw.Window):
    """Registra en music-sync un disco conectado como reproductor (music-sync add): escribe su perfil en el disco y
    nada más. Después se le eligen las listas en la ventana."""

    def __init__(self, padre, al_agregar):
        super().__init__(transient_for=padre, modal=True, title=_("Add Player"), default_width=600,
                         default_height=560)
        self.al_agregar, self.volumenes, self.elegido = al_agregar, [], None
        pagina = Adw.PreferencesPage()
        self.grupo_discos = Adw.PreferencesGroup(title=_("Disk"), description=_(
            "Connected disks that aren't players yet. If yours isn't listed, plug it in and wait a few seconds."))
        pagina.add(self.grupo_discos)
        g = Adw.PreferencesGroup(title=_("Player"))
        self.nombre = Adw.EntryRow(title=_("Name"), text="iPod")
        self.tipo = Adw.ComboRow(title=_("Type"), model=Gtk.StringList.new([t for _p, t in PRESETS]))
        g.add(self.nombre)
        g.add(self.tipo)
        pagina.add(g)
        g = Adw.PreferencesGroup(description=_("A settings file is written to it (.musicsync/). No music is deleted "
                                               "or copied until you choose its music and sync it."))
        pagina.add(g)
        self.toasts = Adw.ToastOverlay(child=pagina)
        cancelar = Gtk.Button(label=_("Cancel"))
        cancelar.connect("clicked", lambda *_: self.close())
        self.boton = Gtk.Button(label=_("Add"), css_classes=["suggested-action"], sensitive=False)
        self.boton.connect("clicked", self.agregar)
        barra = Adw.HeaderBar(show_end_title_buttons=False, show_start_title_buttons=False)
        barra.pack_start(cancelar)
        barra.pack_end(self.boton)
        caja = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        caja.append(barra)
        caja.append(self.toasts)
        self.toasts.set_vexpand(True)
        self.set_content(caja)
        cerrar_con_escape(self)
        self.filas_discos, self.vistos, self.cerrada = [], None, False
        # (lo que el usuario cambió a mano no se pisa al elegir disco; mientras corre «add», la lista no se rehace)
        self.tocado, self.poniendo, self.agregando = set(), False, False
        self.nombre.connect("changed", lambda *_a: self.poniendo or self.tocado.add("nombre"))
        self.tipo.connect("notify::selected", lambda *_a: self.poniendo or self.tocado.add("tipo"))
        self.connect("close-request", lambda *_a: setattr(self, "cerrada", True) or False)
        self.buscar_en_hilo()
        GLib.timeout_add_seconds(3, self.buscar_en_hilo)   # (si lo conectan con la ventana abierta)

    def buscar_en_hilo(self):
        if self.cerrada:
            return False
        threading.Thread(target=self.buscar, daemon=True).start()
        return True

    def buscar(self):
        try:
            vols, error = core.devices.unconfigured_volumes(), None
        except Exception as e:  # noqa: BLE001
            vols, error = [], str(e)
            core.registrar(f"Add player: couldn't list the disks: {e}")
        GLib.idle_add(self.mostrar_discos, vols, error)

    def mostrar_discos(self, vols, error=None):
        clave = (tuple((v.device, v.label, v.mountpoint) for v in vols), error)
        if clave == self.vistos or self.agregando:   # (cada 3 s: solo se rehace si cambió algo)
            return False
        antes = self.elegido.device if self.elegido else None    # (el disco elegido sigue elegido)
        self.vistos, self.volumenes = clave, vols
        for f in self.filas_discos:
            self.grupo_discos.remove(f)
        self.filas_discos = []
        self.elegido = None
        self.boton.set_sensitive(False)
        if not vols:
            f = Adw.ActionRow(title=_("Couldn't list the disks") if error else _("No new disks connected"),
                              subtitle=error or _("Plug it in: it shows up here in a few seconds."))
            self.grupo_discos.add(f)
            self.filas_discos.append(f)
            return False
        primero = elegir = None
        for v in vols:
            f = Adw.ActionRow(title=plano(v.title()), subtitle=plano(" · ".join(x for x in (
                v.label, core.tamano_legible(v.size) if v.size else "", v.device) if x)))
            radio = Gtk.CheckButton(valign=Gtk.Align.CENTER)
            if primero is None:
                primero = radio
            else:
                radio.set_group(primero)
            radio.connect("toggled", self.disco_elegido, v)
            if v.device == antes:
                elegir = radio
            f.add_prefix(Gtk.Image(icon_name="drive-removable-media-symbolic"))
            f.add_prefix(radio)
            f.set_activatable_widget(radio)
            self.grupo_discos.add(f)
            self.filas_discos.append(f)
        (elegir or primero).set_active(True)
        return False

    def disco_elegido(self, radio, v):
        if not radio.get_active():
            return
        self.elegido = v
        self.boton.set_sensitive(not self.agregando)
        self.poniendo = True
        try:
            if v.label and "nombre" not in self.tocado:
                self.nombre.set_text(v.label.title())
            if "tipo" not in self.tocado:
                es_ipod = bool(v.mountpoint) and core.profiles.looks_like_ipod(v.mountpoint)
                self.tipo.set_selected(0 if es_ipod else len(PRESETS) - 1)
        finally:
            self.poniendo = False

    def agregar(self, _b):
        v, nombre = self.elegido, self.nombre.get_text().strip()
        if v is None or not nombre:
            return
        preset = PRESETS[self.tipo.get_selected()][0]
        self.boton.set_sensitive(False)
        self.agregando = True

        def trabajar():
            try:
                if plataforma.NOMBRE == "mac" and not v.mountpoint:
                    core.montar({"montaje": "", "volumen": v, "nombre": nombre}, a_pedido=True)
                codigo, salida = core.correr("add", v.device, nombre, "--preset", preset, "--set", "scope=playlists",
                                             "--set", "keep_lossy=yes", "--set", "on_plug=nothing")
            except Exception as e:  # noqa: BLE001
                codigo, salida = 1, str(e)
            GLib.idle_add(self.terminado, codigo, salida)
        threading.Thread(target=trabajar, daemon=True).start()

    def terminado(self, codigo, salida):
        self.agregando = False
        if codigo:
            self.toasts.add_toast(Adw.Toast(title=(salida.splitlines() or [_("error")])[-1], timeout=10))
            self.boton.set_sensitive(self.elegido is not None)
            return False
        self.close()
        self.al_agregar()
        return False


def sincronizando():
    """Los ids que el ícono está sincronizando ahora (si el ícono sigue vivo)."""
    try:
        progreso = json.loads(comun.leer_texto(core.PROGRESO))
    except (OSError, ValueError):
        return set()
    return {pid for pid, e in progreso.items()
            if isinstance(e, dict) and isinstance(e.get("bandeja"), int) and core.pid_vivo(e["bandeja"])}


def fresco(r):
    """r vuelto a leer: la ventana no escucha a UDisks, y el reproductor pudo cambiarse por otro en la misma ruta."""
    return next((x for x in core.reproductores() if x["id"] == r["id"]), {**r, "conectado": False, "montaje": ""})


def medir(reps):
    """Mide los reproductores conectados (perfil y lo que no es música): así el cálculo sirve desconectado. No mide
    uno que se está sincronizando: lo recién copiado todavía no figura como de music-sync y contaría como otros."""
    ocupados = sincronizando()
    for r in reps:
        if r["conectado"] and r["id"] not in ocupados:
            try:
                core.medir(r)
            except (OSError, core.ConfDanada):
                pass


def deteniendo(e):
    """¿Se pidió detener esta sincronización? (el ícono marca «detenido»; la fase puede cambiar mientras para)"""
    return bool(e.get("detenido")) or e.get("fase") == "stopping"


def plano(texto):
    """El texto tal cual en un título de libadwaita (filas y avisos leen markup: «Soul, R&B y reggae» salía vacío)."""
    return GLib.markup_escape_text(texto or "")


def fila(titulo, subtitulo):
    f = Adw.ActionRow(title=plano(titulo), subtitle=plano(subtitulo))
    f.set_subtitle_selectable(True)
    return f


def buscar_grupos(w):
    if isinstance(w, Adw.PreferencesGroup):
        return [w]
    out, hijo = [], w.get_first_child()
    while hijo is not None:
        out += buscar_grupos(hijo)
        hijo = hijo.get_next_sibling()
    return out


class App(Adw.Application):
    def __init__(self):
        # (fuera de Linux no hay D-Bus de sesión con el que GApplication sepa que ya hay otra: ver ventana_unica)
        super().__init__(application_id=core.APP_ID, **(
            {} if plataforma.NOMBRE == "linux" else {"flags": Gio.ApplicationFlags.NON_UNIQUE}))

    def do_activate(self):
        estilo = Gtk.CssProvider()
        if hasattr(estilo, "load_from_string"):     # (GTK 4.12+; load_from_data quedó obsoleta)
            estilo.load_from_string(CSS)
        else:
            estilo.load_from_data(CSS.encode())
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), estilo,
                                                  Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        if plataforma.NOMBRE != "linux":     # (en Linux, install.sh pone los íconos en hicolor)
            Gtk.IconTheme.get_for_display(Gdk.Display.get_default()).add_search_path(
                os.path.join(core.RAIZ, "data", "icons"))
        ventana = self.get_active_window() or Ventana(self)
        ventana.present()
        encender_bandeja(ventana)
        if plataforma.NOMBRE != "linux":
            GLib.timeout_add_seconds(1, self.mirar_mostrar, ventana)

    def mirar_mostrar(self, ventana):
        """Abrir Jellywheel con la ventana ya abierta la trae al frente (ventana_unica)."""
        if os.path.exists(MOSTRAR):
            with contextlib.suppress(OSError):
                os.remove(MOSTRAR)
            ventana.present()
        return True


MOSTRAR = os.path.join(core.ESTADO_DIR, "show-window")
_candado = None


def ventana_unica():
    """Fuera de Linux: si ya hay una ventana, le pide que se muestre y devuelve False."""
    global _candado
    os.makedirs(core.ESTADO_DIR, exist_ok=True)
    _candado = open(os.path.join(core.ESTADO_DIR, "window.lock"), "a")  # noqa: SIM115
    try:
        plataforma.bloquear(_candado, esperar=False)
    except BlockingIOError:
        core.escribir_atomico(MOSTRAR, "")
        return False
    with contextlib.suppress(OSError):
        os.remove(MOSTRAR)
    return True


def soltar_ventana():
    """Antes de volver a abrirse en otro proceso (cambiar_idioma)."""
    global _candado
    if _candado is not None:
        _candado.close()
        _candado = None


def encender_bandeja(ventana):
    """El acceso del menú abre solo la ventana; el ícono de la barra es otro proceso (en Linux, jellywheel.service), que
    «Salir» apaga. Sin él no se sincroniza nada: si está apagado, se enciende (al arrancar no sincroniza solo)."""
    if core.bandeja_viva():
        return

    def trabajar():
        try:
            ok = plataforma.arrancar_bandeja()
        except OSError:
            ok = False
        core.registrar("window: the tray icon was off: " + ("started it" if ok else "couldn't start it"))
        titulo = (_("The tray icon was off: it's on again.") if ok else
                  _("Couldn't start the tray icon, and it's the one that syncs."))
        GLib.idle_add(lambda: ventana.toasts.add_toast(Adw.Toast(title=titulo, timeout=6)) and False)
    threading.Thread(target=trabajar, daemon=True).start()


def main():
    if plataforma.NOMBRE != "linux" and not ventana_unica():
        return
    App().run(None)


if __name__ == "__main__":
    main()
