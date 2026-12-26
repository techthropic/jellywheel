# SPDX-FileCopyrightText: 2026 Techthropic
# SPDX-License-Identifier: GPL-3.0-or-later
"""The tray icon's menu (jellywheel/sincro.py): while a player syncs, its line keeps the same width, so the menu doesn't
change size with every song. Measured here by characters; in the menu, in pixels with the desktop's font."""
import unittest

from entorno import core  # noqa: F401
from jellywheel import sincro

NOMBRES = ["Alicia Keys – 07 A Womans Worth.mp3", "U2 – 01 One.mp3", "", "x" * 200,
           "The Alan Parsons Project – 03 Eye in the Sky (Remastered 2007).flac"]


class AnchoFijo(unittest.TestCase):
    def setUp(self):
        self.copia = [sincro.texto_avance({"total": 2982, "hecho": hecho, "archivo": n}, medir=len)
                      for hecho in (0, 5, 80, 950, 2982) for n in NOMBRES]

    def test_same_width_for_any_song_and_count(self):
        self.assertEqual(len({len(t) for t in self.copia}), 1, self.copia)

    def test_long_names_are_cut_with_an_ellipsis(self):
        t = self.copia[NOMBRES.index("x" * 200)]
        self.assertIn("x…", t)
        self.assertNotIn("x" * 60, t)

    def test_short_names_are_kept_whole(self):
        self.assertIn("· U2 – 01 One.mp3" + sincro.ESPACIO_FINO, self.copia[NOMBRES.index("U2 – 01 One.mp3")])

    def test_phase_without_count_is_left_alone(self):
        self.assertEqual(sincro.texto_avance({"fase": "scanning"}, medir=len), sincro.FASES["scanning"])

    def test_without_measuring_it_is_only_cut(self):
        """Windows and macOS: the menu isn't redrawn while it's open, so nothing is padded."""
        for n in NOMBRES:
            t = sincro.texto_avance({"total": 10, "hecho": 5, "archivo": n})
            self.assertNotIn(sincro.ESPACIO_FINO, t)
            self.assertLess(len(t), 80)


if __name__ == "__main__":
    unittest.main()
