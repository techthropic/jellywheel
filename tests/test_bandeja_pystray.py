# SPDX-FileCopyrightText: 2026 Techthropic
# SPDX-License-Identifier: GPL-3.0-or-later
"""The Windows and macOS tray icon (jellywheel/bandeja_pystray.py), with a stand-in for pystray. With pystray installed,
on those systems, the real icon is built too."""
import importlib.util
import os
import sys
import threading
import time
import types
import unittest
from unittest import mock

from entorno import core

from jellywheel import bandeja_pystray as bp, plataforma, sincro

HAY_PIL = importlib.util.find_spec("PIL") is not None


class Entrada:
    def __init__(self, texto, accion, checked=None, default=False, enabled=True):
        self.texto, self.accion, self.checked, self.default, self.enabled = texto, accion, checked, default, enabled


PYSTRAY = types.SimpleNamespace(Menu=types.SimpleNamespace(SEPARATOR="-"), MenuItem=Entrada)


class Icono:
    """The part of pystray.Icon that's used."""
    def __init__(self):
        self.avisos, self.menus, self.icon, self.title, self.visible = [], 0, None, "", False
        self.fin, self.falla = threading.Event(), None

    def notify(self, texto, titulo):
        self.avisos.append((titulo, texto))

    def update_menu(self):
        self.menus += 1

    def run(self, setup):
        if self.falla:
            raise self.falla
        threading.Thread(target=setup, args=(self,)).start()
        self.fin.wait(20)

    def cerrar(self):
        self.fin.set()


class Bucle(unittest.TestCase):
    def test_in_order_in_one_thread_and_survives_errors(self):
        b, hechos = bp.Bucle(), []
        b.cada(0.01, lambda: hechos.append(("reloj", threading.get_ident())) or len(hechos) < 6)
        b.mandar(lambda: 1 / 0)
        for i in range(3):
            b.mandar(lambda i=i: hechos.append((i, threading.get_ident())))
        h = threading.Thread(target=b.correr)
        h.start()
        fin = time.monotonic() + 10
        while len(hechos) < 6 and time.monotonic() < fin:
            time.sleep(0.01)
        time.sleep(0.05)
        b.parar()
        h.join(5)
        self.assertFalse(h.is_alive())
        self.assertEqual([x for x, _h in hechos if x != "reloj"], [0, 1, 2])
        self.assertEqual({t for _x, t in hechos}, {h.ident})
        self.assertEqual(len(hechos), 6)               # (a clock that says no stops)


class ConIcono(unittest.TestCase):
    def setUp(self):
        self.icono = Icono()
        for p in (mock.patch.object(bp, "WINDOWS", True),
                  mock.patch.object(bp, "icono_windows", lambda b: self.icono, create=True),
                  mock.patch.object(bp, "imagen", lambda e, color=None: e),
                  mock.patch.object(bp, "color_de_la_barra", lambda: None),
                  mock.patch.dict(sys.modules, pystray=PYSTRAY),
                  mock.patch.object(core, "reproductores", lambda: []),
                  mock.patch.object(core.system, "watch_drives", lambda f: True)):
            p.start()
            self.addCleanup(p.stop)
        self.b = bp.Bandeja()

    def test_starts_shows_and_quits(self):
        os.makedirs(core.PEDIDOS, exist_ok=True)
        h = threading.Thread(target=self.b.correr)
        h.start()
        fin = time.monotonic() + 10
        while not (self.icono.visible and self.icono.icon) and time.monotonic() < fin:
            time.sleep(0.01)
        self.assertEqual(self.icono.icon, "reposo")
        core.pedir_salir()                             # (as an installer does)
        h.join(20)
        self.assertFalse(h.is_alive())

    def test_without_an_icon_it_still_syncs(self):
        self.icono.falla = OSError("no taskbar")
        h = threading.Thread(target=self.b.correr)
        h.start()
        fin = time.monotonic() + 10
        while not self.b.empezado and time.monotonic() < fin:
            time.sleep(0.01)
        self.b.en_principal(self.b.sinc.terminar_todo)
        h.join(20)
        self.assertFalse(h.is_alive())

    def test_menu(self):
        hechos = []
        self.b.poner_menu([sincro.Item("Soul & Jazz: x", pid="1"), sincro.SEPARADOR,
                           sincro.Item("Manage", lambda: hechos.append("m"), principal=True),
                           sincro.Item("Auto", hechos.append, marcado=True)], "reposo")
        linea, sep, manage, auto = list(self.b.entradas())
        self.assertEqual((linea.texto, linea.enabled, sep), ("Soul && Jazz: x", False, "-"))
        self.assertTrue(manage.default and manage.enabled and auto.checked(None))
        manage.accion(None, None)
        auto.accion(None, None)
        self.assertEqual(hechos, [])                   # (the actions run in the logic's thread)
        while not self.b.bucle.cola.empty():
            f, args = self.b.bucle.cola.get()
            f(*args)
        self.assertEqual(hechos, ["m", False])
        self.b.poner_linea("1", "new")
        self.assertEqual(next(iter(self.b.entradas())).texto, "new")

    def test_notifications_fit(self):
        self.b.avisar("t" * 100, "🎵" * 200)
        titulo, texto = self.icono.avisos[0]
        self.assertLessEqual(len(titulo), 63)
        self.assertLessEqual(len(texto.encode("utf-16-le")) // 2, 255)
        self.icono.notify = mock.Mock(side_effect=OSError)
        self.b.avisar("a", "")                         # (no icon to show it on: nothing breaks)

    def test_text_opens_as_a_file(self):
        with mock.patch.object(plataforma, "abrir") as abrir:
            self.b.mostrar_texto("Log", "ñ")
        with open(abrir.call_args[0][0], encoding="utf-8") as f:
            self.assertEqual(f.read(), "Log\n\nñ\n")


@unittest.skipUnless(HAY_PIL, "Pillow not available")
class Imagenes(unittest.TestCase):
    def test_images(self):
        for e in sincro.DESCRIPCION_ICONO:
            i = bp.imagen(e, (255, 255, 255))
            self.assertEqual(i.size, (64, 64))
            self.assertEqual(i.getextrema()[0], (255, 255))
            self.assertEqual(i.getextrema()[3], (0, 255))


@unittest.skipUnless(HAY_PIL and plataforma.NOMBRE != "linux" and importlib.util.find_spec("pystray"),
                     "Windows and macOS with pystray only")
class DeVerdad(unittest.TestCase):
    def test_built(self):
        b = bp.Bandeja()
        b.items = [sincro.Item("a", lambda: None, principal=True), sincro.SEPARADOR, sincro.Item("b", pid="x")]
        self.assertEqual(len(list(b.icono.menu.items)), 3)
        if plataforma.NOMBRE == "windows":
            self.assertEqual(b.icono._preguntan_si_apagar(0, 0), 1)
        else:
            b.icono._update_menu()
            b.icono._update_menu()
            self.assertEqual(len(b.icono._acciones), 6)


if __name__ == "__main__":
    unittest.main()
