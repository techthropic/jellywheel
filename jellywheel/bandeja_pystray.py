# SPDX-FileCopyrightText: 2026 Techthropic
# SPDX-License-Identifier: GPL-3.0-or-later
"""El ícono de la barra en Windows y macOS, con pystray (la 0.19.5: se cambian partes internas suyas). La lógica está en
sincro.py y corre en un hilo propio (Bucle); el hilo principal es del sistema (mensajes de Windows, NSApplication).

De pystray se cambia: en Windows, el menú se arma al abrirlo y no desde otros hilos (destruía el que estaba en
pantalla), y se atiende el aviso de que la sesión se cierra (sin eso respondía «no» a apagar); en macOS, el ícono es una
plantilla que sigue el tema, y una entrada de un menú viejo sigue haciendo lo que dice."""
import hashlib
import heapq
import itertools
import os
import queue
import subprocess
import sys
import threading
import time

from . import core, plataforma, sincro
from .core import _

IMAGENES = {"reposo": "tray-idle.png", "sincronizando": "tray-syncing.png", "error": "tray-error.png"}
WINDOWS = plataforma.NOMBRE == "windows"


class Bucle:
    """Un hilo que corre, una por una, las funciones que le mandan otros hilos y las que se repiten cada tanto."""

    def __init__(self):
        self.cola, self.relojes, self.orden = queue.Queue(), [], itertools.count()
        self.vivo = True

    def mandar(self, f, *args):
        self.cola.put((f, args))

    def cada(self, segundos, f):
        # (se puede llamar desde cualquier hilo: el reloj se anota en el del bucle)
        self.mandar(lambda: self._anotar(segundos, f))

    def _anotar(self, segundos, f):
        heapq.heappush(self.relojes, (time.monotonic() + segundos, next(self.orden), segundos, f))

    def parar(self):
        self.vivo = False
        self.cola.put((lambda: None, ()))

    def correr(self):
        while self.vivo:
            espera = max(self.relojes[0][0] - time.monotonic(), 0) if self.relojes else None
            try:
                f, args = self.cola.get(timeout=espera)
                self._hacer(f, *args)
            except queue.Empty:
                _cuando, _n, segundos, f = heapq.heappop(self.relojes)
                if self._hacer(f):
                    self._anotar(segundos, f)

    def _hacer(self, f, *args):
        """Un error en una función queda en el registro y no tumba el ícono (GLib hace lo mismo en Linux). Un reloj
        que falla se repite: si no, un error pasajero lo apagaría para siempre."""
        try:
            return f(*args)
        except Exception as e:  # noqa: BLE001
            core.registrar(f"tray icon: {type(e).__name__}: {e}")
            return True


def recortar(texto, maximo):
    """El texto en maximo unidades de UTF-16 (los campos de Windows cuentan así: un emoji son dos), con «…» si no
    cabe."""
    if len(texto.encode("utf-16-le")) // 2 <= maximo:
        return texto
    while len(texto.encode("utf-16-le")) // 2 > maximo - 1:
        texto = texto[:-1]
    return texto + "…"


def imagen(estado, color=None):
    """El dibujo del ícono (negro sobre transparente), pintado de color si se pide."""
    from PIL import Image
    with Image.open(os.path.join(core.RAIZ, "data", "icons", "tray", IMAGENES[estado])) as f:
        dibujo = f.convert("RGBA")
    if color is None:
        return dibujo
    pintado = Image.new("RGBA", dibujo.size, color + (0,))
    pintado.putalpha(dibujo.getchannel("A"))
    return pintado


def color_de_la_barra():
    """Blanco o negro, según la barra de tareas de Windows sea oscura o clara."""
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as k:
            clara = winreg.QueryValueEx(k, "SystemUsesLightTheme")[0]
    except OSError:
        clara = 0
    return (32, 32, 32) if clara else (255, 255, 255)


class Bandeja(sincro.Interfaz):
    def __init__(self):
        self.bucle, self.items, self.estado = Bucle(), [], None
        self.empezado = False
        self.icono = (icono_windows if WINDOWS else icono_mac)(self)
        self.sinc = sincro.Sincronizador(self)

    # -------------------------------------------------------------- lo que pide Sincronizador

    def en_principal(self, f, *args):
        self.bucle.mandar(f, *args)

    def cada(self, segundos, f):
        self.bucle.cada(segundos, f)

    def vigilar_pedidos(self, f):
        """(mirar una carpeta casi siempre vacía cada segundo no cuesta nada y no pide otra dependencia)"""
        def mirar():
            try:
                hay = any(not n.startswith(".") for n in os.listdir(core.PEDIDOS))
            except OSError:
                hay = False
            if hay:
                f()
            return True
        self.cada(1, mirar)

    def avisar(self, titulo, texto, r=None):
        if not WINDOWS:
            plataforma.avisar(titulo, texto)
            return
        try:
            self.icono.notify(recortar(texto or " ", 255), recortar(titulo, 63))
        except OSError as e:       # (sin ícono a la vista no hay dónde: que no corte lo que se estaba haciendo)
            core.registrar(f"couldn't show a notification ({e}): {titulo}")

    def mostrar_texto(self, titulo, texto):
        """GTK no se puede usar en este proceso: se guarda y lo abre el programa del sistema para textos."""
        nombre = "text-" + hashlib.sha1(titulo.encode()).hexdigest()[:8] + ".txt"
        ruta = os.path.join(core.CACHE, nombre)
        core.escribir_atomico(ruta, f"{titulo}\n\n{texto or _('(empty)')}\n")
        plataforma.abrir(ruta)

    def poner_menu(self, items, estado):
        self.items = items
        self.en_sistema(self.icono.update_menu)
        if estado != self.estado:
            self.estado = estado
            self.en_sistema(self._poner_estado, estado)

    def _poner_estado(self, estado):
        try:
            self.icono.icon = imagen(estado, color_de_la_barra() if WINDOWS else None)
            self.icono.title = recortar(sincro.DESCRIPCION_ICONO[estado], 127)
        except OSError as e:
            core.registrar(f"couldn't change the tray icon: {e}")

    def poner_linea(self, pid, texto):
        for i in self.items:
            if i is not sincro.SEPARADOR and i.pid == pid:
                i.texto = texto
        self.en_sistema(self.icono.update_menu)

    def confirmar_salida(self, titulo, texto, al_aceptar):
        def preguntar():
            if si_o_no(titulo, texto):
                self.en_principal(al_aceptar)
        threading.Thread(target=preguntar, daemon=True).start()

    def terminar(self):
        self.bucle.parar()
        self.en_sistema(self.icono.cerrar)

    # -------------------------------------------------------------- el ícono

    def en_sistema(self, f, *args):
        """macOS solo deja tocar el ícono y el menú desde el hilo principal; en Windows da igual."""
        if WINDOWS:
            f(*args)
        else:
            from PyObjCTools import AppHelper
            AppHelper.callAfter(f, *args)

    def entradas(self):
        """El menú para pystray. Las acciones pasan al hilo del Sincronizador."""
        import pystray
        for i in self.items:
            if i is sincro.SEPARADOR:
                yield pystray.Menu.SEPARATOR
                continue
            # (en Windows, «&» subraya la letra que sigue: Soul & Jazz)
            texto = i.texto.replace("&", "&&") if WINDOWS else i.texto
            if i.marcado is not None:
                yield pystray.MenuItem(texto, self._al_marcar(i), checked=lambda _m, i=i: i.marcado)
            else:
                yield pystray.MenuItem(texto, self._al_oprimir(i), default=i.principal,
                                       enabled=bool(i.accion and i.activo))

    def _al_oprimir(self, i):
        def accion(_icono, _item):
            if i.accion:
                self.en_principal(i.accion)
        return accion

    def _al_marcar(self, i):
        def accion(_icono, _item):
            i.marcado = not i.marcado
            self.en_principal(i.accion, i.marcado)
        return accion

    def empezar(self):
        self.empezado = True
        threading.Thread(target=self.bucle.correr, name="sincronizador").start()
        self.en_principal(self.sinc.empezar)

    def arrancar(self, icono):
        """En un hilo de pystray, cuando el ícono ya puede mostrarse. Recién iniciada la sesión, la barra puede no estar
        todavía: se insiste un minuto y, si no, se sigue sin ícono (sincronizar no depende de él)."""
        self.empezar()
        if not WINDOWS:
            self.en_sistema(setattr, icono, "visible", True)
            return
        for _i in range(30):
            try:
                icono.visible = True
                return
            except OSError as e:
                error = e
                time.sleep(2)
        core.registrar(f"couldn't show the tray icon: {error}")

    def correr(self):
        try:
            self.icono.run(setup=self.arrancar)
            if self.bucle.vivo:        # (el sistema cerró el ícono: lo que esté sincronizando para de forma segura)
                self.en_principal(self.sinc.terminar_todo)
        except Exception as e:  # noqa: BLE001
            core.registrar(f"the tray icon failed ({type(e).__name__}: {e}): syncing without one")
            if not self.empezado:
                self.empezar()
        while self.bucle.vivo:
            time.sleep(0.2)


def si_o_no(titulo, texto):
    if WINDOWS:
        import ctypes
        # MB_YESNO | MB_ICONQUESTION | MB_DEFBUTTON2 | MB_SETFOREGROUND; 6 = IDYES
        return ctypes.WinDLL("user32").MessageBoxW(None, ctypes.c_wchar_p(texto), ctypes.c_wchar_p(titulo),
                                                   0x4 | 0x20 | 0x100 | 0x10000) == 6
    r = subprocess.run(["/usr/bin/osascript", "-e", "on run argv", "-e",
                        "display dialog (item 2 of argv) with title (item 1 of argv) buttons {item 3 of argv, "
                        "item 4 of argv} default button 1 cancel button 1", "-e", "end run",
                        titulo, texto, _("Cancel"), _("Quit")], capture_output=True, check=False)
    return r.returncode == 0


# ------------------------------------------------------------------ Windows

WM_QUERYENDSESSION, WM_ENDSESSION = 0x0011, 0x0016


def icono_windows(bandeja):
    import ctypes

    import pystray
    from pystray._util import win32

    user32 = ctypes.WinDLL("user32")
    user32.ShutdownBlockReasonCreate.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p]

    class Icono(pystray.Icon):
        def __init__(self):
            super().__init__("Jellywheel", imagen("reposo", color_de_la_barra()), "Jellywheel",
                             pystray.Menu(bandeja.entradas))
            self._menu_handle, self._abierto = None, False
            self._message_handlers[WM_QUERYENDSESSION] = self._preguntan_si_apagar
            self._message_handlers[WM_ENDSESSION] = self._apagan

        def _update_menu(self):
            pass       # (se arma al abrirlo, en _on_notify)

        def _on_notify(self, wparam, lparam):
            if self._abierto:
                return
            self._abierto = True
            try:
                if lparam == win32.WM_RBUTTONUP:
                    super()._update_menu()
                super()._on_notify(wparam, lparam)
            finally:
                self._abierto = False

        def _preguntan_si_apagar(self, _w, _l):
            """Apagar o cerrar la sesión. Sincronizando: que music-sync pare y Windows muestre por qué se espera. (A un
            programa sin ventana a la vista Windows no lo espera más que unos segundos: es lo que se puede pedir.)"""
            if not bandeja.sinc.ocupados:
                return 1
            user32.ShutdownBlockReasonCreate(self._hwnd, _("Finishing the sync of a music player"))
            bandeja.en_principal(bandeja.sinc.terminar_todo)
            return 0

        def _apagan(self, w, _l):
            if w:
                bandeja.en_principal(bandeja.sinc.terminar_todo)
                fin = time.monotonic() + 30
                while bandeja.bucle.vivo and time.monotonic() < fin:
                    time.sleep(0.1)

        cerrar = pystray.Icon.stop
    return Icono()


# ------------------------------------------------------------------ macOS

def icono_mac(bandeja):
    import io
    import signal

    import AppKit
    import Foundation
    import pystray
    from PyObjCTools import MachSignals

    app = AppKit.NSApplication.sharedApplication()
    app.setActivationPolicy_(1)        # NSApplicationActivationPolicyAccessory: sin ícono en el Dock

    class DelegadoJellywheel(Foundation.NSObject):
        def applicationShouldTerminate_(self, _app):
            """Cerrar la sesión o apagar: NSTerminateNow (1), o NSTerminateLater (2) si hay que parar algo antes."""
            if not bandeja.bucle.vivo or not bandeja.sinc.ocupados:
                return 1
            bandeja.icono.responder = True
            bandeja.en_principal(bandeja.sinc.terminar_todo)
            return 2

    delegado = DelegadoJellywheel.alloc().init()
    app.setDelegate_(delegado)

    class Icono(pystray.Icon):
        LADO = 18            # puntos (Apple recomienda hasta 22 de alto)

        def __init__(self):
            super().__init__("Jellywheel", imagen("reposo"), "Jellywheel", pystray.Menu(bandeja.entradas))
            self.responder, self._delegado = False, delegado
            self._acciones, self._viejas = [], 0

        def _assert_image(self):
            b = io.BytesIO()
            self._icon.save(b, "png")
            datos = b.getvalue()
            img = AppKit.NSImage.alloc().initWithData_(Foundation.NSData.dataWithBytes_length_(datos, len(datos)))
            img.setSize_((self.LADO, self.LADO))
            img.setTemplate_(True)          # (macOS la pinta según el tema)
            self._icon_image = img
            self._status_item.button().setImage_(img)

        def _update_menu(self):
            """pystray busca la acción por su número en el último menú armado; si se rehízo con el anterior abierto, el
            número era de otra entrada. Aquí los números no se repiten: la lista solo crece (y suelta las viejas)."""
            for n in range(self._viejas, len(self._acciones) - 2000):
                self._acciones[n] = lambda *_a: None
                self._viejas = n + 1
            menu = self._create_menu(self.menu, self._acciones)
            self._status_item.setMenu_(menu)
            self._menu_handle = (menu, self._acciones)

        def cerrar(self):
            if self.responder:
                app.replyToApplicationShouldTerminate_(True)
            self.stop()

    icono = Icono()
    for s in (signal.SIGTERM, signal.SIGHUP):
        MachSignals.signal(s, lambda n: bandeja.en_principal(bandeja.sinc.senal, n))
    return icono


# ------------------------------------------------------------------

def avisar_sin_icono(titulo, texto):
    plataforma.avisar(titulo, texto)


def correr():
    try:
        import pystray  # noqa: F401
    except ImportError as e:
        core.registrar(f"no tray icon: {e}")
        plataforma.avisar(_("Jellywheel can't sync"), _("A part of Jellywheel is missing ({error}): {fix}").format(
            error=e, fix=_("install Jellywheel again")))
        sys.exit(3)
    Bandeja().correr()
