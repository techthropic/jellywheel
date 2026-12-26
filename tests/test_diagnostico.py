# SPDX-FileCopyrightText: 2026 Techthropic
# SPDX-License-Identifier: GPL-3.0-or-later
"""The report for a bug (nothing in it says whose it is), an iPod's model number, and the system's language."""
import os
import tempfile
import time
import unittest
from unittest import mock

from entorno import TMP, core
from jellywheel import sincro

REP = {"id": "abcd1234", "nombre": "Zutano's iPod", "ipod": True, "conectado": True, "montaje": "/media/zutano/IPOD",
       "volumen": None, "perfil": None}
REGISTRO = """2026-01-02 10:00:00 Zutano's iPod: ── sync (by hand) ──
2026-01-02 10:00:01 Zutano's iPod: chosen: «Private List», «Other»
2026-01-02 10:00:02 Zutano's iPod: plan: 12 songs to write (2 albums), 3 up to date
2026-01-02 10:00:03 Zutano's iPod:   writing: Secret Band / Secret Album / 01 - Secret Song.mp3
2026-01-02 10:00:04 Zutano's iPod: couldn't check the playlists in Jellyfin: http://music.example.org:8096/Users timed out
2026-01-02 10:00:05 Zutano's iPod:   music-sync said: OSError: [Errno 5] Input/output error: '/srv/zutano/Music/Secret Band/x.mp3'
2026-01-02 10:00:06 Zutano's iPod:   music-sync said: can't reach 203.0.113.9:8096
2026-01-02 10:00:07 Zutano's iPod:   music-sync said: can't open C:\\Users\\zutano\\Music\\a.mp3
"""


class Diagnostico(unittest.TestCase):
    def test_nothing_personal(self):
        os.makedirs(core.ESTADO_DIR, exist_ok=True)
        with open(core.REGISTRO, "w", encoding="utf-8") as f:
            f.write(REGISTRO)
        self.addCleanup(os.remove, core.REGISTRO)
        with mock.patch.object(core, "reproductores", return_value=[REP]):
            texto = core.diagnostico()
        for dato in ("utano", "Private", "Other", "Secret", "example.org", "203.0.113.9", "abcd1234", "8096"):
            self.assertNotIn(dato, texto)
        for util in ("plan: 12 songs", "Input/output error", "timed out", "player 1: iPod", "Jellywheel "):
            self.assertIn(util, texto)

    def test_works_without_anything(self):
        with mock.patch.object(core, "reproductores", side_effect=OSError("no /srv/zutano")):
            texto = core.diagnostico()
        self.assertIn("couldn't list the players", texto)
        self.assertNotIn("zutano", texto)


class Silencio(unittest.TestCase):
    """After ejecting, a player that shows up again isn't synced on its own for a while, unless the choice changed."""

    def test_a_new_choice_ends_it(self):
        s = sincro.Sincronizador.__new__(sincro.Sincronizador)
        s.silencio, s.elegido = {}, {}
        core.cambiar("quiet1", carpetas=["A"])
        s.callar("quiet1")
        t = time.monotonic()
        core.cambiar("quiet1", medida={"otros": 1}, primera_ok=True)      # (Jellywheel's own notes)
        self.assertTrue(s.callado("quiet1", t))
        self.assertFalse(s.callado("quiet1", t + sincro.SILENCIO + 1))
        core.cambiar("quiet1", carpetas=["B"])
        self.assertFalse(s.callado("quiet1", t))


class Modelo(unittest.TestCase):
    def ipod(self, numero=""):
        base = tempfile.mkdtemp(dir=TMP)
        os.makedirs(os.path.join(base, "iPod_Control", "Device"))
        if numero:
            with open(os.path.join(base, "iPod_Control", "Device", "SysInfo"), "w") as f:
                f.write(f"ModelNumStr: {numero}\n")
        return base

    def test_asked_only_when_the_ipod_doesnt_say(self):
        prof = core.profiles.new_profile("X", "ipod")
        mudo, sabido = self.ipod(), self.ipod("xA146")
        self.assertTrue(core.pide_modelo(mudo, prof, core.modelo_ipod(mudo)))
        self.assertFalse(core.pide_modelo(sabido, prof, core.modelo_ipod(sabido)))
        self.assertFalse(core.pide_modelo(mudo, core.profiles.new_profile("X", "plain"), None))
        prof.ipod_model = "MA146"       # (already written: it can be corrected)
        self.assertTrue(core.pide_modelo(mudo, prof, core.modelo_ipod(mudo, "MA146")))

    def test_only_real_numbers_are_saved(self):
        r = {**REP, "montaje": self.ipod()}
        with mock.patch.object(core, "correr", return_value=(0, "")) as correr, mock.patch.object(core, "medir"):
            for malo in ("hello", "MZ999", "ipod_model=1"):
                with self.assertRaises(ValueError):
                    core.poner_modelo(r, malo)
            correr.assert_not_called()
            core.poner_modelo(r, " MC297LL/A ")
            correr.assert_called_once_with("set", r["id"], "ipod_model=MC297LL/A")
        with mock.patch.object(core, "correr", return_value=(1, "not plugged in")):
            with self.assertRaises(OSError):
                core.poner_modelo(r, "MC297")


class IdiomaDelSistema(unittest.TestCase):
    def test_environment_first_then_the_system(self):
        limpio = {k: v for k, v in os.environ.items() if k not in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG")}
        with mock.patch.object(core.plataforma, "idiomas", return_value=["es_CO"]):
            with mock.patch.dict(os.environ, limpio, clear=True):
                self.assertEqual(core.idiomas_del_sistema(), ["es_CO"])
            with mock.patch.dict(os.environ, {**limpio, "LANG": "en_US.UTF-8"}, clear=True):
                self.assertIsNone(core.idiomas_del_sistema())

    def test_this_system_answers(self):
        self.assertIsInstance(core.plataforma.idiomas(), list)
        if core.plataforma.NOMBRE != "linux":
            self.assertTrue(core.plataforma.idiomas())


if __name__ == "__main__":
    unittest.main()
