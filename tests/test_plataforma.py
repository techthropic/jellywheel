# SPDX-FileCopyrightText: 2026 Techthropic
# SPDX-License-Identifier: GPL-3.0-or-later
"""What changes from one system to another (jellywheel/plataforma). Windows' and macOS' modules are tried on any system
with stand-ins; the last classes run the real one of the system they're on."""
import ctypes
import os
import plistlib
import subprocess
import sys
import tempfile
import threading
import types
import unittest
from unittest import mock

from entorno import TMP, core

from jellywheel import __main__ as principal, plataforma
from jellywheel.plataforma import comun, linux, mac, windows

RAIZ = comun.RAIZ


class Interfaz(unittest.TestCase):
    def test_every_system_has_everything(self):
        for m in (linux, windows, mac):
            self.assertEqual(sorted(m.__all__), sorted(plataforma.INTERFAZ), m.__name__)
            for n in plataforma.INTERFAZ:
                self.assertTrue(hasattr(m, n), f"{m.__name__}.{n}")

    def test_first_sync_is_reviewed_outside_linux(self):
        self.assertEqual((linux.BETA, windows.BETA, mac.BETA), (False, True, True))


class Comun(unittest.TestCase):
    def test_commands(self):
        self.assertEqual(comun.comando_propio("musicsync", "sync", "x"),
                         [sys.executable, "-m", "musicsync", "sync", "x"])
        with mock.patch.object(comun, "EMPAQUETADO", True):
            self.assertEqual(comun.comando_propio("musicsync", "sync"), [sys.executable, "musicsync", "sync"])
            self.assertEqual(comun.comando_propio("tray"), [sys.executable, "tray"])
            self.assertEqual(comun.entorno(independiente=True)["PYINSTALLER_RESET_ENVIRONMENT"], "1")
            self.assertNotIn("PYINSTALLER_RESET_ENVIRONMENT", comun.entorno())

    def test_file_in_use(self):
        """Windows: refused for a moment while another process has the file; a real refusal still comes out."""
        a, b = os.path.join(TMP, "a"), os.path.join(TMP, "b")
        real, faltan = os.replace, [3]

        def replace(x, y):
            if faltan[0]:
                faltan[0] -= 1
                raise PermissionError("in use")
            return real(x, y)
        with open(a, "w", encoding="utf-8") as f:
            f.write("ñ")
        with mock.patch.object(comun, "WINDOWS", True), mock.patch.object(os, "replace", replace):
            comun.reemplazar(a, b)
            self.assertEqual(comun.leer_texto(b), "ñ")
            faltan[0] = 10**9
            with mock.patch.object(comun, "INSISTIR", 0.05):
                self.assertRaises(PermissionError, comun.reemplazar, b, a)

    def test_inside_a_folder(self):
        base = tempfile.mkdtemp(dir=TMP)
        self.assertTrue(core.esta_en(base, os.path.join(base, "x")))
        self.assertTrue(core.esta_en(base, base))
        self.assertFalse(core.esta_en(base, base + "x"))
        self.assertTrue(core.esta_en(os.path.abspath(os.sep), base) or os.name == "nt")
        self.assertIsNone(core.dentro(base, "../x"))
        import ntpath
        with mock.patch.object(core.os, "path", ntpath):        # (the top of a Windows drive ends in "\\")
            self.assertTrue(core.esta_en("E:\\", "E:\\Music\\a.mp3"))
            self.assertTrue(core.esta_en("E:/Music", "e:\\music\\a.mp3"))
            self.assertFalse(core.esta_en("E:\\", "D:\\a.mp3"))


class Windows(unittest.TestCase):
    def test_names_that_are_devices(self):
        for n in ("NUL", "con", "Aux.live", "COM1", "lpt9.x", "nul "):
            self.assertEqual(windows.nombre_de_archivo(n), "_" + n)
        for n in ("Nullify", "Conga", "COM", "COM10", "Auxilio"):
            self.assertEqual(windows.nombre_de_archivo(n), n)

    def test_sleep_is_held_and_released_by_one_thread(self):
        llamadas = []

        def estado(valor):
            llamadas.append((valor, threading.get_ident()))
            return 1
        with mock.patch.object(windows, "_k32", lambda: types.SimpleNamespace(SetThreadExecutionState=estado)):
            soltar = windows.impedir_suspension("x")
            self.assertEqual([v for v, _h in llamadas], [0x80000001])
            soltar()
            for h in threading.enumerate():
                if h.ident == llamadas[0][1]:
                    h.join(5)
        self.assertEqual([v for v, _h in llamadas], [0x80000001, 0x80000000])
        self.assertEqual(len({h for _v, h in llamadas}), 1)

    def test_sleep_refused(self):
        with mock.patch.object(windows, "_k32",
                               lambda: types.SimpleNamespace(SetThreadExecutionState=lambda v: 0)):
            self.assertRaises(OSError, windows.impedir_suspension, "x")

    def test_process_alive(self):
        for h, espera, error, vivo in ((7, 0x102, 0, True), (7, 0, 0, False), (None, 0, 87, False),
                                       (None, 0, 5, True)):
            k = types.SimpleNamespace(OpenProcess=lambda *a, h=h: h, WaitForSingleObject=lambda *a, e=espera: e,
                                      CloseHandle=lambda h: None)
            with mock.patch.object(windows, "_k32", lambda k=k: k), \
                    mock.patch.object(ctypes, "get_last_error", lambda e=error: e, create=True):
                self.assertEqual(windows.pid_vivo(1), vivo)

    def test_start_at_login(self):
        """With a registry made of a dict."""
        reg = {windows.CLAVE_RUN: {}, windows.CLAVE_APROBADOS: {}}

        class Clave:
            def __init__(self, d):
                self.d = d

            def __enter__(self):
                return self.d

            def __exit__(self, *_a):
                return False

        def consultar(d, n):
            if n not in d:
                raise FileNotFoundError(n)
            return d[n], 0

        def borrar(d, n):
            if n not in d:
                raise FileNotFoundError(n)
            del d[n]
        winreg = types.SimpleNamespace(
            HKEY_CURRENT_USER=0, KEY_SET_VALUE=0, REG_SZ=1, OpenKey=lambda _r, k, *_a: Clave(reg[k]),
            CreateKeyEx=lambda _r, k, *_a: Clave(reg[k]), QueryValueEx=consultar, DeleteValue=borrar,
            SetValueEx=lambda d, n, _x, _t, v: d.__setitem__(n, v))
        with mock.patch.dict(sys.modules, winreg=winreg):
            self.assertFalse(windows.inicio_con_sesion())
            windows.poner_inicio_con_sesion(True)
            self.assertTrue(windows.inicio_con_sesion())
            reg[windows.CLAVE_APROBADOS]["Jellywheel"] = b"\x03" + b"\0" * 11      # (turned off in the Task Manager)
            self.assertFalse(windows.inicio_con_sesion())
            windows.poner_inicio_con_sesion(True)
            self.assertTrue(windows.inicio_con_sesion())
            with mock.patch.object(comun, "EMPAQUETADO", True), \
                    mock.patch.object(sys, "executable", "C:/Program Files/Jellywheel/jellywheel.exe"):
                windows.poner_inicio_con_sesion(True)
            self.assertEqual(reg[windows.CLAVE_RUN]["Jellywheel"],
                             '"C:\\Program Files\\Jellywheel\\jellywheel.exe" tray')
            windows.poner_inicio_con_sesion(False)
            windows.poner_inicio_con_sesion(False)
            self.assertFalse(windows.inicio_con_sesion())


class Mac(unittest.TestCase):
    def test_start_at_login(self):
        self.assertFalse(mac.inicio_con_sesion())
        mac.poner_inicio_con_sesion(True)
        self.assertTrue(mac.inicio_con_sesion())
        with open(mac._agente(), "rb") as f:
            d = plistlib.load(f)
        self.assertEqual(d["ProgramArguments"], comun.comando_propio("tray"))
        self.assertTrue(d["RunAtLoad"])
        self.assertNotIn("KeepAlive", d)              # («Quit» has to stay quit)
        mac.poner_inicio_con_sesion(False)
        mac.poner_inicio_con_sesion(False)
        self.assertFalse(mac.inicio_con_sesion())

    def test_text_is_never_part_of_the_script(self):
        with mock.patch.object(subprocess, "Popen") as p:
            mac.avisar('a" & (do shell script "x")', "b")
        args = p.call_args[0][0]
        self.assertEqual(args[-2:], ['a" & (do shell script "x")', "b"])
        self.assertFalse(any("do shell" in x for x in args[:-2]))

    def test_appledouble_files(self):
        """Only the "._" files that macOS left beside the songs music-sync copied."""
        base = tempfile.mkdtemp(dir=TMP)
        os.makedirs(os.path.join(base, "Music"))
        os.makedirs(core.paths.device_dir(base))
        firma = b"\0\x05\x16\x07"
        for n, datos in (("a.mp3", b"x"), ("._a.mp3", firma + b"y"), ("b.mp3", b"x"), ("._b.mp3", b"mine"),
                         ("ajeno.mp3", b"x"), ("._ajeno.mp3", firma), ("._gone.mp3", firma)):
            with open(os.path.join(base, "Music", n), "wb") as f:
                f.write(datos)
        with open(os.path.join(core.paths.device_dir(base), core.paths.FILES_FILE), "w", encoding="utf-8") as f:
            f.write("Music/a.mp3\nMusic/b.mp3\nMusic/gone.mp3\n")
        r = {"montaje": base, "ipod": False}
        with mock.patch.object(plataforma, "NOMBRE", "linux"):
            self.assertEqual(core.limpiar_appledouble(r), 0)
        with mock.patch.object(plataforma, "NOMBRE", "mac"):
            self.assertEqual(core.limpiar_appledouble(r), 1)
        self.assertEqual(sorted(os.listdir(os.path.join(base, "Music"))),
                         ["._ajeno.mp3", "._b.mp3", "._gone.mp3", "a.mp3", "ajeno.mp3", "b.mp3"])


class Entrada(unittest.TestCase):
    """python3 -m jellywheel, and the packaged program's only entry point."""

    def correr(self, *args):
        return subprocess.run([sys.executable, "-m", "jellywheel", *args], capture_output=True, text=True,
                              encoding="utf-8", env={**os.environ, "PYTHONPATH": RAIZ}, check=False, timeout=120)

    def test_engine(self):
        r = self.correr("musicsync", "players")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_unknown(self):
        self.assertEqual(self.correr("nothing").returncode, 2)
        self.assertEqual(self.correr("autostart").returncode, 2)

    def test_streams_of_a_program_without_console(self):
        """PyInstaller leaves sys.stdout as None though there's a pipe: the tray icon reads the engine through it."""
        codigo = ("import sys; from jellywheel import __main__ as m\n"
                  "sys.stdin = sys.stdout = sys.stderr = None\nm.reponer_flujos()\n"
                  "print(sys.stdin.readline().strip().upper()); sys.stderr.write('é')")
        r = subprocess.run([sys.executable, "-c", codigo], input="stop ñ\n", capture_output=True, encoding="utf-8",
                           env={**os.environ, "PYTHONPATH": RAIZ}, check=True)
        self.assertEqual((r.stdout.strip(), r.stderr), ("STOP Ñ", "é"))


class DeVerdad(unittest.TestCase):
    """The module of the system the tests run on, for real."""

    def test_lock(self):
        ruta = os.path.join(TMP, "candado")
        codigo = ("import sys; from jellywheel import plataforma\nf = open(sys.argv[1], 'a')\n"
                  "try:\n    plataforma.bloquear(f, esperar=False); print('mine')\n"
                  "except BlockingIOError:\n    print('taken')")

        def otro():
            return subprocess.run([sys.executable, "-c", codigo, ruta], capture_output=True, text=True, check=True,
                                  env={**os.environ, "PYTHONPATH": RAIZ}).stdout.strip()
        with open(ruta, "a", encoding="utf-8") as f:
            plataforma.bloquear(f)
            self.assertEqual(otro(), "taken")
            plataforma.desbloquear(f)
            self.assertEqual(otro(), "mine")

    def test_process_alive(self):
        p = subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE)
        self.assertTrue(plataforma.pid_vivo(p.pid))
        p.communicate(b"\n")
        self.assertFalse(plataforma.pid_vivo(p.pid))
        self.assertTrue(plataforma.pid_vivo(os.getpid()))

    def test_child_through_pipes(self):
        p = subprocess.Popen([sys.executable, "-c", "print(input())"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             env={**os.environ, "PYTHONIOENCODING": "utf-8"}, **plataforma.opciones_proceso())
        self.assertEqual(p.communicate("Beyoncé – ñ\n")[0].strip(), "Beyoncé – ñ")

    @unittest.skipIf(plataforma.NOMBRE == "linux", "it's systemd's there")
    def test_sleep(self):
        plataforma.impedir_suspension("test")()

    @unittest.skipIf(plataforma.NOMBRE == "linux", "/proc there")
    def test_tray_icon_alive(self):
        ruta = os.path.join(TMP, "x.pid")
        core.escribir_atomico(ruta, "123")
        self.assertIsNone(plataforma.bandeja_viva(ruta))
        with open(ruta + ".lock", "a", encoding="utf-8") as f:
            plataforma.bloquear(f)
            if plataforma.NOMBRE == "windows":        # (same process, another handle: it's refused all the same)
                self.assertEqual(plataforma.bandeja_viva(ruta), 123)

    @unittest.skipUnless(plataforma.NOMBRE == "windows", "Windows only")
    def test_start_at_login_registry(self):
        antes = plataforma.inicio_con_sesion()
        if antes:
            self.skipTest("Jellywheel is installed here")
        plataforma.poner_inicio_con_sesion(True)
        try:
            self.assertTrue(plataforma.inicio_con_sesion())
        finally:
            plataforma.poner_inicio_con_sesion(False)
        self.assertFalse(plataforma.inicio_con_sesion())


if __name__ == "__main__":
    unittest.main()
