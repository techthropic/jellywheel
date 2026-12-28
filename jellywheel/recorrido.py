# SPDX-FileCopyrightText: 2026 Techthropic
# SPDX-License-Identifier: GPL-3.0-or-later
"""«jellywheel tour CARPETA»: abre la ventana de verdad con datos inventados, pasa por sus pantallas y comprueba que se
ven. En CARPETA (nueva o vacía) deja un PNG de cada una y report.json; sale con 1 si algo no se dibuja, la ventana se
congela o falta el ícono. No lee la configuración de quien lo corre ni sus discos, y no toca su ícono de la barra.

El PNG normal lo dibuja GTK otra vez: no prueba lo que llegó a la pantalla. En macOS se guardan además la ventana como la
tiene el sistema (-system) y la pantalla entera (-screen): un programa puede capturar sus propias ventanas sin permiso.
La usa packaging/smoke.py con cada versión empaquetada. Escribe en inglés, como el registro."""
import contextlib
import faulthandler
import json
import os
import shutil
import sys
import time

CONGELADA = 3.0       # segundos sin atender a nadie, una vez abierta
COLGADA = 120         # y con esto se corta (con OpenGL, la primera ventana de un Mac sin tarjeta gráfica tarda 28)
CONTRASTE = 60        # de 255, entre lo más claro y lo más oscuro donde va un texto


def _aislar(base):
    for var, sub in (("HOME", "home"), ("USERPROFILE", "home"), ("APPDATA", "roaming"), ("LOCALAPPDATA", "local"),
                     ("XDG_CONFIG_HOME", "config"), ("XDG_DATA_HOME", "data"), ("XDG_STATE_HOME", "state"),
                     ("XDG_CACHE_HOME", "cache"), ("XDG_RUNTIME_DIR", "run")):
        os.environ[var] = os.path.join(base, "settings", sub)
        os.makedirs(os.environ[var], mode=0o700, exist_ok=True)
    os.environ.pop("MUSIC_SYNC_DIR", None)
    os.environ.update(LANGUAGE="en", GSETTINGS_BACKEND="memory", ADW_DISABLE_PORTAL="1", GDK_DEBUG="no-portals",
                      DBUS_SESSION_BUS_ADDRESS="disabled:")


def _contraste(datos, paso, ancho, alto, x0, y0, x1, y1):
    """Entre el punto más claro y el más oscuro de un rectángulo (en uno de los canales: basta)."""
    v = [datos[y * paso + x * 4 + 1] for y in range(max(0, int(y0)), min(alto, int(y1)))
         for x in range(max(0, int(x0)), min(ancho, int(x1)))]
    return max(v) - min(v) if v else 0


class _Mac:
    """Lo que macOS tiene en pantalla de este programa."""

    def __init__(self, base):
        import AppKit
        import Quartz
        self.k, self.q, self.base = AppKit, Quartz, base

    def ventana(self, sup):
        """La NSWindow de una superficie de GTK: la visible de su tamaño; si hay varias, la última que se abrió."""
        def dif(n):
            f = n.frame().size
            return abs(f.width - sup.get_width()) + abs(f.height - sup.get_height())
        todas = sorted((n for n in self.k.NSApp.windows() if n.isVisible()), key=lambda n: (dif(n), -n.windowNumber()))
        return todas[0] if todas and dif(todas[0]) <= 80 else None      # (con lugar para una sombra)

    def guardar(self, imagen, nombre):
        rep = self.k.NSBitmapImageRep.alloc().initWithCGImage_(imagen)
        datos = rep.representationUsingType_properties_(self.k.NSBitmapImageFileTypePNG, {})
        datos.writeToFile_atomically_(os.path.join(self.base, nombre + ".png"), True)

    def capturar(self, sup, nombre, d):
        """(datos, paso, ancho, alto, escala) de la ventana como la compuso el sistema, o None."""
        q, n = self.q, self.ventana(sup)
        if n is None:
            d["system"] = {"windows": [[w.windowNumber(), bool(w.isVisible()), str(w.frame())]
                                       for w in self.k.NSApp.windows()]}
            return None
        num = n.windowNumber()
        lista = [w for w in q.CGWindowListCopyWindowInfo(q.kCGWindowListOptionAll, q.kCGNullWindowID) or ()
                 if w.get("kCGWindowNumber") == num]
        d["system"] = {"on_screen": bool(lista and lista[0].get("kCGWindowIsOnscreen")), "key": bool(n.isKeyWindow()),
                       "not_covered": bool(n.occlusionState() & self.k.NSWindowOcclusionStateVisible),
                       "bounds": {k: float(v) for k, v in lista[0]["kCGWindowBounds"].items()} if lista else None}
        pantalla = q.CGWindowListCreateImage(q.CGRectInfinite, q.kCGWindowListOptionOnScreenOnly, q.kCGNullWindowID,
                                             q.kCGWindowImageDefault)
        if pantalla is not None:
            self.guardar(pantalla, nombre + "-screen")
        i = q.CGWindowListCreateImage(q.CGRectNull, q.kCGWindowListOptionIncludingWindow, num,
                                      q.kCGWindowImageBoundsIgnoreFraming)
        if i is None or not q.CGImageGetWidth(i):
            return None
        self.guardar(i, nombre + "-system")
        ancho, alto = q.CGImageGetWidth(i), q.CGImageGetHeight(i)
        return (bytes(q.CGDataProviderCopyData(q.CGImageGetDataProvider(i))), q.CGImageGetBytesPerRow(i), ancho, alto,
                ancho / n.frame().size.width)

    def clic(self, sup, x, y):
        """Lleva el mouse hasta ahí y hace clic, por el camino de siempre: la cola de eventos de la aplicación. (GTK solo
        acepta un clic donde antes vio llegar el mouse.) Da una pausa entre cada paso."""
        n = self.ventana(sup)
        for tipo, presion in ((self.k.NSEventTypeMouseMoved, 0.0), (self.k.NSEventTypeMouseMoved, 0.0),
                              (self.k.NSEventTypeLeftMouseDown, 1.0), (self.k.NSEventTypeLeftMouseUp, 0.0)):
            f = self.k.NSEvent.mouseEventWithType_location_modifierFlags_timestamp_windowNumber_context_eventNumber_clickCount_pressure_  # noqa: E501
            self.k.NSApp.postEvent_atStart_(f(tipo, (x, n.frame().size.height - y), 0,
                                              self.k.NSProcessInfo.processInfo().systemUptime(), n.windowNumber(), None,
                                              0, 0 if tipo == self.k.NSEventTypeMouseMoved else 1, presion), False)
            yield


def main(args, romper=None):
    """romper: para las pruebas; recibe la ventana recién abierta y la daña."""
    if len(args) != 1 or (os.path.isdir(args[0]) and os.listdir(args[0])) or "jellywheel.core" in sys.modules:
        print("usage: jellywheel tour NEW_FOLDER")
        return 2
    base = os.path.realpath(args[0])
    os.makedirs(base, exist_ok=True)
    _aislar(base)
    traza = open(os.path.join(base, "hang.txt"), "w", encoding="utf-8")  # noqa: SIM115
    faulthandler.dump_traceback_later(COLGADA, exit=True, file=traza)
    inicio = time.monotonic()
    from . import autoprueba, core, window
    if not (core.esta_en(base, core.CONF) and core.esta_en(base, core.ESTADO_DIR)):
        print("FAILED: the settings aren't the throwaway ones:", core.CONF)
        return 1
    from gi.repository import Adw, Gdk, Gio, GLib, Graphene, Gtk
    fallas, pantallas, informe = [], {}, {}
    mac = _Mac(base) if sys.platform == "darwin" else None
    pulso = {"antes": time.monotonic(), "max": 0.0}

    def tic():
        ahora = time.monotonic()
        pulso.update(max=max(pulso["max"], ahora - pulso["antes"]), antes=ahora)
        return True

    def espera(cond, que, t=30):
        fin = time.monotonic() + t
        while not cond():
            if time.monotonic() > fin:
                raise TimeoutError(que)
            GLib.MainContext.default().iteration(True)

    def pausa(t):
        fin = time.monotonic() + t
        espera(lambda: time.monotonic() > fin, "the main loop", t + COLGADA)

    def hijos(w):
        yield w
        h = w.get_first_child()
        while h:
            yield from hijos(h)
            h = h.get_next_sibling()

    def foto(w, nombre, *textos):
        """Guarda la ventana (o el menú) y comprueba que esos textos se ven, dibujados."""
        d = pantallas[nombre] = {"longest_freeze_s": round(pulso["max"], 2), "contrast": {}}
        if pulso["max"] > CONGELADA:
            fallas.append(f"{nombre}: the window froze for {pulso['max']:.1f} s")
        faulthandler.dump_traceback_later(COLGADA, exit=True, file=traza)
        def nodo_de(w):
            s = Gtk.Snapshot()
            Gtk.WidgetPaintable.new(w).snapshot(s, w.get_width(), w.get_height())
            return s.to_node()

        # (en un computador ocupado, un menú recién abierto tarda en tener qué dibujar)
        with contextlib.suppress(TimeoutError):
            espera(lambda: nodo_de(w) is not None and all(
                any(isinstance(e, Gtk.Label) and e.get_mapped() and e.get_text() == t for e in hijos(w)) for t in textos),
                nombre, 10)
            pausa(.4)
        nodo, r, ancho, alto = nodo_de(w), w.get_native().get_renderer(), w.get_width(), w.get_height()
        if nodo is None:
            fallas.append(f"{nombre}: it draws nothing")
            return
        t = r.render_texture(nodo, Graphene.Rect().init(0, 0, ancho, alto))
        t.save_to_png(os.path.join(base, nombre + ".png"))
        d["size"], d["renderer"] = [t.get_width(), t.get_height()], type(r).__name__
        b = Gdk.TextureDownloader.new(t)
        b.set_format(Gdk.MemoryFormat.R8G8B8A8)
        datos, paso = b.download_bytes()
        vistas = {"": (datos.get_data(), paso, t.get_width(), t.get_height(), 1, 0, 0)}
        if mac:
            sistema = None
            try:
                sistema = mac.capturar(w.get_native().get_surface(), nombre, d)
            except Exception as e:  # noqa: BLE001 (que no impida ver las demás pantallas)
                fallas.append(f"{nombre}: {type(e).__name__}: {e}")
            if sistema is None:
                fallas.append(f"{nombre}: macOS has no picture of the window")
            else:
                vistas["system: "] = (*sistema, *w.get_native().get_surface_transform())
            if not d.get("system", {}).get("on_screen"):
                fallas.append(f"{nombre}: macOS says the window isn't on the screen")
        for texto in textos:
            donde = [e.compute_bounds(w)[1] for e in hijos(w)
                     if isinstance(e, Gtk.Label) and e.get_mapped() and e.get_text() == texto]
            for cual, (px, paso, an, al, k, dx, dy) in vistas.items():
                c = max((_contraste(px, paso, an, al, (o.get_x() + dx) * k, (o.get_y() + dy) * k,
                                    (o.get_x() + dx + o.get_width()) * k, (o.get_y() + dy + o.get_height()) * k)
                         for o in donde), default=None)
                d["contrast"][cual + texto] = c
                if (c or 0) < CONTRASTE:
                    fallas.append(f"{nombre}: {cual}{texto!r} " + ("isn't there" if c is None else f"isn't drawn ({c})"))
        pulso.update(antes=time.monotonic(), max=0.0)

    def abierta(clase):
        return next(w for w in Gtk.Window.list_toplevels() if type(w) is clase and w.is_visible())

    # la música, un podcast y un iPod de mentira
    ipod, podcasts = os.path.join(base, "ipod"), os.path.join(base, "podcasts")
    biblioteca = autoprueba._biblioteca(base)
    autoprueba._sincronizar(biblioteca, ipod, "ipod")
    os.makedirs(os.path.join(podcasts, "Slow Trains"))
    shutil.copy(os.path.join(biblioteca, "Artist A", "First", "01 - One.mp3"),
                os.path.join(podcasts, "Slow Trains", "2026-01-02 - Pilot.mp3"))
    discos = []
    disco = core.system.Volume(device="/dev/none", label="IPOD", uuid="1234-ABCD", fstype="vfat", size=29_900_000_000,
                               mountpoint=ipod, vendor="Apple", model="iPod")
    core.system.drives = core.system.list_volumes = lambda: list(discos)
    core.system.space = lambda _ruta: (disco.size, 5_000_000, disco.size - 5_000_000)
    core.system.free_space = lambda ruta: core.system.space(ruta)[2]
    window.encender_bandeja = lambda _v: None
    core.bandeja_viva = lambda: None

    def guion(app):
        v = app.get_active_window()
        v.toasts.add_toast = lambda _t: None
        pintada = []
        v.get_frame_clock().connect("after-paint", lambda _c: pintada.append(1))
        v.queue_draw()
        espera(lambda: pintada, "the first picture of the window", COLGADA)
        informe["first_picture_s"] = round(time.monotonic() - abrio[0], 2)
        pulso["antes"] = time.monotonic()
        GLib.timeout_add(20, tic)
        if not Gtk.IconTheme.get_for_display(Gdk.Display.get_default()).has_icon(core.APP_ID):
            fallas.append("the program's icon isn't there")
        pc = v.get_pango_context()
        informe["letters"] = [type(pc.get_font_map()).__name__,
                              pc.load_font(pc.get_font_description()).describe().to_string()]
        if mac and not (informe["letters"][0].endswith("FcFontMap") and informe["letters"][1].startswith("Helvetica")):
            fallas.append(f"the letters aren't the ones in data/macos/fonts.conf: {informe['letters']}")
        pausa(1)
        if romper:
            romper(v)
            pausa(.2)
        foto(v, "1-welcome", "Where Is Your Music?", "Folders on This Computer…")
        Gio.ActionGroup.activate_action(v, "preferencias")
        pausa(.8)
        p = abierta(window.Preferencias)
        foto(p, "2-preferences", "Preferences")
        p.close()
        window.guardar_carpeta(biblioteca)
        core.guardar_preferencias(carpeta_podcasts=podcasts)
        discos.append(disco)
        v.cargar()
        espera(lambda: v.actual is not None, "the player")
        v.guardar(modo=core.CARPETAS, carpetas=["Artist A"], configurado=True, hablado=True, hablado_fuente="carpeta",
                  podcasts_carpeta=["dir:podcast:Slow Trains"])
        v.mostrar()
        espera(lambda: v.biblioteca is not None and v.filas_hablado and not v.leyendo_hablado and not v.por_armar,
               "the music and the podcasts")
        pausa(.8)
        foto(v, "3-player", "Self-test", "Sync Now")
        a = v.grupo_hablado
        while not isinstance(a, Gtk.ScrolledWindow):
            a = a.get_parent()
        a.get_vadjustment().set_value(v.grupo_hablado.compute_bounds(a.get_child())[1].get_y() - 18)
        pausa(.6)
        foto(v, "4-podcasts", "Slow Trains")
        v.abrir_elegir(None, "carpetas")
        pausa(.8)
        foto(v.elegir, "5-choose", "Artist A", "Artist B")
        v.elegir.close()
        Gio.ActionGroup.activate_action(v, "acerca")
        pausa(1)
        foto(v, "6-about", "Jellywheel")
        with contextlib.suppress(AttributeError):       # (libadwaita anterior a la 1.6)
            v.get_visible_dialog().close()
        pausa(.6)
        menu = next(w for w in hijos(v) if isinstance(w, Gtk.MenuButton) and w.get_icon_name() == "open-menu-symbolic")
        if mac:
            o, (dx, dy) = menu.compute_bounds(v)[1], v.get_surface_transform()
            try:
                for _paso in mac.clic(v.get_surface(), o.get_x() + dx + o.get_width() / 2,
                                      o.get_y() + dy + o.get_height() / 2):
                    pausa(.3)
                pausa(.7)
                informe["menu_opens_with_a_click"] = bool(menu.get_active())
            except Exception as e:  # noqa: BLE001
                informe["menu_opens_with_a_click"] = f"{type(e).__name__}: {e}"
            if informe["menu_opens_with_a_click"] is not True:
                fallas.append("a click doesn't open the menu")
        if not menu.get_popover().get_mapped():
            menu.get_popover().set_autohide(False)      # (otra ventana que tome el foco lo cerraría antes de la foto)
            menu.popup()
        pausa(.6)
        foto(menu.get_popover(), "7-menu", "Preferences", "Log")
        menu.popdown()

    def seguro(app):
        try:
            guion(app)
        except Exception as e:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            fallas.append(f"{type(e).__name__}: {e}")
        app.quit()
        return False

    abrio = [time.monotonic()]
    app = window.App()
    app.set_flags(Gio.ApplicationFlags.NON_UNIQUE)      # (no despierta a uno que ya esté abierto)
    if core.plataforma.NOMBRE == "linux":               # (install.sh pone los íconos; desde el código no están)
        Gtk.init()
        Gtk.IconTheme.get_for_display(Gdk.Display.get_default()).add_search_path(os.path.join(core.RAIZ, "data", "icons"))
    app.connect_after("activate", lambda a: GLib.idle_add(seguro, a))
    app.run(None)
    faulthandler.cancel_dump_traceback_later()
    traza.close()
    os.remove(traza.name)
    if len(pantallas) != 7 and not fallas:
        fallas.append("the window never opened")
    informe.update(failed=fallas, seconds=round(time.monotonic() - inicio, 1), adwaita=Adw.VERSION_S,
                   gtk=f"{Gtk.get_major_version()}.{Gtk.get_minor_version()}.{Gtk.get_micro_version()}", screens=pantallas)
    texto = json.dumps(informe, indent=1, ensure_ascii=False)
    with open(os.path.join(base, "report.json"), "w", encoding="utf-8") as f:
        f.write(texto)
    print(texto)
    return 1 if fallas else 0
