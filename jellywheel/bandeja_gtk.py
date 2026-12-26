# SPDX-FileCopyrightText: 2026 Techthropic
# SPDX-License-Identifier: GPL-3.0-or-later
"""El ícono de la barra en Linux: AppIndicator, GTK 3 y libnotify. Va en otro proceso que la ventana: GTK 3 y GTK 4 no se
cargan juntos. La lógica está en sincro.py.

Si el escritorio no puede mostrar íconos de bandeja (GNOME sin la extensión AppIndicator), sigue sincronizando sin
ícono y lo avisa."""
import importlib
import signal
import warnings

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Notify", "0.7")
from gi.repository import Gio, GLib, Gtk, Notify  # noqa: E402

from . import core, sincro  # noqa: E402
from .core import _  # noqa: E402

# Íconos de la barra: los de Jellywheel (data/icons, que install.sh instala en hicolor) y, si no están instalados, los
# del tema que se usaban antes.
ICONOS = {"reposo": (core.APP_ID + "-symbolic", "multimedia-player-symbolic"),
          "sincronizando": (core.APP_ID + "-syncing-symbolic", "emblem-synchronizing-symbolic"),
          "error": (core.APP_ID + "-error-symbolic", "dialog-warning-symbolic")}


def icono(clave):
    propio, del_tema = ICONOS[clave]
    try:
        return propio if Gtk.IconTheme.get_default().has_icon(propio) else del_tema
    except Exception:  # noqa: BLE001
        return del_tema


def icono_app():
    try:
        return core.APP_ID if Gtk.IconTheme.get_default().has_icon(core.APP_ID) else "multimedia-player"
    except Exception:  # noqa: BLE001
        return "multimedia-player"


def cargar_indicador():
    """El módulo de AppIndicator que haya (Ayatana en Debian y Ubuntu, AppIndicator3 en otras), o None. Además,
    None si nadie en la sesión muestra íconos de bandeja (StatusNotifierWatcher): un ícono que no se ve no sirve."""
    for nombre in ("AyatanaAppIndicator3", "AppIndicator3"):
        try:
            gi.require_version(nombre, "0.1")
            modulo = importlib.import_module(f"gi.repository.{nombre}")
            break
        except (ValueError, ImportError):
            continue
    else:
        return None
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        hay = bus.call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "NameHasOwner",
                            GLib.Variant("(s)", ("org.kde.StatusNotifierWatcher",)), GLib.VariantType("(b)"),
                            Gio.DBusCallFlags.NONE, -1, None).unpack()[0]
    except GLib.Error:
        hay = True       # (si no se puede preguntar, se intenta igual)
    return modulo if hay else None


AppIndicator = cargar_indicador()


class Bandeja(sincro.Interfaz):
    def __init__(self):
        Notify.init("Jellywheel")
        self.ind = None
        self.lineas = {}          # id del reproductor -> su línea de estado en el menú
        self.monitor = None
        if AppIndicator is not None:
            self.ind = AppIndicator.Indicator.new(core.APP, icono("reposo"),
                                                  AppIndicator.IndicatorCategory.APPLICATION_STATUS)
            self.ind.set_status(AppIndicator.IndicatorStatus.ACTIVE)
            self.ind.set_title("Jellywheel")
        else:
            core.registrar("this desktop shows no tray icons: Jellywheel syncs without one")
            avisar(_("Jellywheel is running without an icon"),
                   _("This desktop doesn't show tray icons (on GNOME, install the AppIndicator extension). Players "
                     "still sync when plugged in; open Jellywheel from the applications menu."))
        self.sinc = sincro.Sincronizador(self)
        self.sinc.empezar()
        for senal in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            GLib.unix_signal_add(GLib.PRIORITY_HIGH, senal, self._senal, senal)

    def _senal(self, senal):
        self.sinc.senal(senal)
        return GLib.SOURCE_CONTINUE

    def en_principal(self, f, *args):
        GLib.idle_add(lambda: f(*args) and False)

    def cada(self, segundos, f):
        if segundos == int(segundos):
            GLib.timeout_add_seconds(int(segundos), f)
        else:
            GLib.timeout_add(int(segundos * 1000), f)

    def vigilar_pedidos(self, f):
        self.monitor = Gio.File.new_for_path(core.PEDIDOS).monitor_directory(Gio.FileMonitorFlags.NONE, None)
        self.monitor.connect("changed", lambda *_a: self.en_principal(f))

    def avisar(self, titulo, texto, r=None):
        avisar(titulo, texto, r)

    def mostrar_texto(self, titulo, texto):
        mostrar_texto(titulo, texto)

    def medir(self, texto):
        return ancho_texto(texto)

    def poner_menu(self, items, estado):
        if self.ind is None:
            return
        menu, self.lineas = Gtk.Menu(), {}
        for i in items:
            if i is sincro.SEPARADOR:
                menu.append(Gtk.SeparatorMenuItem())
            elif i.marcado is not None:
                casilla = Gtk.CheckMenuItem(label=i.texto)
                casilla.set_active(i.marcado)
                casilla.connect("toggled", lambda w, accion=i.accion: accion(w.get_active()))
                menu.append(casilla)
            else:
                w = agregar(menu, i.texto, i.accion and (lambda *_a, accion=i.accion: accion()), i.activo, i.icono)
                if i.pid:
                    self.lineas[i.pid] = w
        menu.show_all()
        self.ind.set_menu(menu)
        self.ind.set_icon_full(icono(estado), sincro.DESCRIPCION_ICONO[estado])

    def poner_linea(self, pid, texto):
        if pid in self.lineas:
            self.lineas[pid].set_label(texto)

    def confirmar_salida(self, titulo, texto, al_aceptar):
        dialogo = Gtk.MessageDialog(message_type=Gtk.MessageType.QUESTION, buttons=Gtk.ButtonsType.YES_NO, text=titulo)
        dialogo.format_secondary_text(texto)
        respuesta = dialogo.run()
        dialogo.destroy()
        if respuesta == Gtk.ResponseType.YES:
            al_aceptar()

    def terminar(self):
        Gtk.main_quit()


# ------------------------------------------------------------------ ayudas

def agregar(menu, texto, accion, activo=True, icono=None):
    """Un ítem del menú. icono: nombre de ícono del tema. Por dbusmenu solo llega con Gtk.ImageMenuItem y
    always-show-image (medido 2026-12-11; obsoleto en GTK3, que ya no cambia); la extensión de GNOME lo dibuja a ~16 px,
    a la derecha del texto."""
    if icono:
        item = Gtk.ImageMenuItem(label=texto)
        with warnings.catch_warnings():     # (obsoleto, pero es lo único que dbusmenu manda: ver arriba)
            warnings.simplefilter("ignore", DeprecationWarning)
            item.set_image(Gtk.Image.new_from_icon_name(icono, Gtk.IconSize.MENU))
            item.set_always_show_image(True)
    else:
        item = Gtk.MenuItem(label=texto)
    if accion is None:
        item.set_sensitive(False)
    else:
        item.connect("activate", accion)
        item.set_sensitive(activo)
    menu.append(item)
    return item


_etiqueta = None


def ancho_texto(texto):
    """El ancho en píxeles de texto con la letra del escritorio (la del menú del ícono), o len(texto) si no se
    puede medir."""
    global _etiqueta
    try:
        if _etiqueta is None:
            _etiqueta = Gtk.Label()
        return _etiqueta.create_pango_layout(texto).get_pixel_size()[0]
    except Exception:  # noqa: BLE001 — (sin pantalla: medir por caracteres)
        return len(texto)


def avisar(titulo, texto, r=None):
    """Una notificación. Con r, lleva la imagen de ese reproductor (core.imagen_de) en vez del ícono de Jellywheel; el
    hint desktop-entry hace que GNOME la muestre con el nombre y el ícono de la aplicación, y las agrupe."""
    imagen = None
    if r is not None:
        try:
            imagen = core.imagen_de(r)
        except Exception:  # noqa: BLE001 — sin imagen, la notificación igual sirve
            imagen = None
    try:
        n = Notify.Notification.new(titulo, texto, imagen or icono_app())
        n.set_hint("desktop-entry", GLib.Variant("s", core.APP_ID))
        n.show()
    except GLib.Error:
        pass
    return False


def mostrar_texto(titulo, texto):
    """Una ventana de solo lectura con texto (registro, vista previa, revisión del iPod)."""
    ventana = Gtk.Window(title=titulo, default_width=760, default_height=560)
    vista = Gtk.TextView(editable=False, monospace=True, wrap_mode=Gtk.WrapMode.WORD_CHAR, cursor_visible=False)
    vista.get_buffer().set_text(texto or _("(empty)"))
    scroll = Gtk.ScrolledWindow()
    scroll.add(vista)
    ventana.add(scroll)
    ventana.show_all()
    return False


def avisar_sin_icono(titulo, texto):
    Notify.init("Jellywheel")
    avisar(titulo, texto)


def correr():
    Bandeja()
    Gtk.main()
