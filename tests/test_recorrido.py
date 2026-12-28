# SPDX-FileCopyrightText: 2026 Techthropic
# SPDX-License-Identifier: GPL-3.0-or-later
"""«jellywheel tour» (recorrido.py): passes with the window as it is, and fails when it's empty, invisible or frozen."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor

import entorno

try:
    import gi
    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Adw, Gdk, Gtk  # noqa: F401
    HAY_PANTALLA = Gdk.Display.get_default() is not None
except (ImportError, ValueError):
    HAY_PANTALLA = False

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@unittest.skipUnless(HAY_PANTALLA, "without GTK 4, libadwaita or a screen")
class Recorrido(unittest.TestCase):
    CASOS = {"good": "None", "empty": "lambda v: v.vista.set_visible(False)",
             "invisible": "lambda v: v.vista.set_opacity(0)", "frozen": "lambda v: time.sleep(4)"}

    @classmethod
    def setUpClass(cls):
        with ThreadPoolExecutor(len(cls.CASOS)) as p:
            cls.salidas = dict(zip(cls.CASOS, p.map(cls.correr, cls.CASOS.values()), strict=True))

    @staticmethod
    def correr(romper):
        d = tempfile.mkdtemp(dir=entorno.TMP)
        codigo = ("import sys, time\nfrom gi.repository import GLib\nfrom jellywheel import recorrido\n"
                  f"sys.exit(recorrido.main([{d!r}], romper={romper}))")
        # (cairo: a Mac without a graphics card takes 25 s with OpenGL)
        env = {**os.environ, "GSK_RENDERER": "cairo", "PYTHONPATH": RAIZ}
        r = subprocess.run([sys.executable, "-c", codigo], env=env, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", stdin=subprocess.DEVNULL, timeout=150, check=False)
        try:
            with open(os.path.join(d, "report.json"), encoding="utf-8") as f:
                return r.returncode, json.load(f), d
        except OSError:
            raise AssertionError(f"no report, exit {r.returncode}: {r.stdout}{r.stderr}") from None

    def test_the_window_as_it_is(self):
        codigo, informe, d = self.salidas["good"]
        self.assertEqual((codigo, informe["failed"]), (0, []))
        self.assertEqual(len(informe["screens"]), 7)
        for nombre in informe["screens"]:
            self.assertGreater(os.path.getsize(os.path.join(d, nombre + ".png")), 1000)

    def test_an_empty_window(self):
        codigo, informe, _d = self.salidas["empty"]
        self.assertEqual(codigo, 1)
        self.assertTrue(any("isn't there" in f for f in informe["failed"]), informe["failed"])

    def test_a_window_that_isnt_drawn(self):
        codigo, informe, _d = self.salidas["invisible"]
        self.assertEqual(codigo, 1)
        self.assertTrue(any("isn't drawn" in f for f in informe["failed"]), informe["failed"])

    def test_a_frozen_window(self):
        codigo, informe, _d = self.salidas["frozen"]
        self.assertEqual(codigo, 1)
        self.assertTrue(any("froze" in f for f in informe["failed"]), informe["failed"])


if __name__ == "__main__":
    unittest.main()
