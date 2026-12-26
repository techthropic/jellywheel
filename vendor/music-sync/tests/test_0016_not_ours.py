# SPDX-FileCopyrightText: 2026 Techthropic
# SPDX-License-Identifier: GPL-3.0-or-later
"""0016: nothing on a player that a sync didn't put there is replaced or
removed, an iPod that lost its list of music isn't emptied, and a sync whose
list couldn't be saved doesn't count as finished.

    PYTHONPATH=.. python3 -m unittest -v test_0016_not_ours"""

import os
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

TMP = tempfile.mkdtemp(prefix="ms0016-")
for var, sub in (("HOME", "home"), ("APPDATA", "roaming"), ("LOCALAPPDATA", "local"),
                 ("XDG_CONFIG_HOME", "config"), ("XDG_CACHE_HOME", "cache"),
                 ("XDG_DATA_HOME", "data"), ("XDG_STATE_HOME", "state"), ("XDG_RUNTIME_DIR", "run")):
    os.environ[var] = os.path.join(TMP, sub)
    os.makedirs(os.environ[var], exist_ok=True)

from musicsync import engine, gpod, library, profile as profiles, run   # noqa: E402
from musicsync.gpod import SPL                                           # noqa: E402

LIB = os.path.join(TMP, "library")
OLD = 1.5e9     # (the library is older than anything put on a player here)


def setUpModule():
    for n, rel in enumerate(("A/X/01 - One.mp3", "B/Y/01 - Two.mp3", "C/Z/01 - Three.mp3")):
        path = os.path.join(LIB, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                        f"sine=frequency={440 + 50 * n}:duration=1", "-metadata", f"title={rel[-9:-4]}",
                        "-metadata", f"artist={rel[0]}", path], check=True)
        os.utime(path, (OLD, OLD))
    with open(os.path.join(LIB, "Rock.m3u"), "w", encoding="utf-8") as f:
        f.write("A/X/01 - One.mp3\n")


def tearDownModule():
    shutil.rmtree(TMP, ignore_errors=True)


def put(path, text="mine"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def text(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


class Case(unittest.TestCase):
    preset = "plain"

    def setUp(self):
        self.dest = tempfile.mkdtemp(dir=TMP)

    def at(self, rel):
        return os.path.join(self.dest, *rel.split("/"))

    def sync(self, folders, m3u=(), mode="sync"):
        prof = profiles.load(self.dest) or profiles.new_profile("Test", self.preset)
        prof.reserve_mb, prof.scope, prof.folders, prof.m3u_files = 0, "folders", list(folders), list(m3u)
        if prof.ipod:
            prof.ipod_model = "MA146"
        profiles.save(self.dest, prof)
        engine.configure(profiles.load(self.dest), self.dest, library.Folder(LIB), None, jobs=1)
        self.events = []
        return run.sync(mode, self.events.append)

    def event(self, kind):
        return next((e for e in self.events if e["event"] == kind), None)


class Folder(Case):
    def test_somebody_elses_files_stay(self):
        put(self.at("B/Y/01 - Two.mp3"))
        put(self.at("Playlists/Rock.m3u8"), "my own list")
        self.assertEqual(self.sync("AB", ["Rock.m3u"], "preview"), 0)
        self.assertTrue(any("not put there by it" in n["text"] for n in self.event("preview")["notes"]))
        self.assertEqual(self.sync("AB", ["Rock.m3u"]), 0)
        self.assertEqual(self.sync("A"), 0)
        self.assertEqual(text(self.at("B/Y/01 - Two.mp3")), "mine")
        self.assertEqual(text(self.at("Playlists/Rock.m3u8")), "my own list")

    def test_even_older_than_the_library(self):
        put(self.at("B/Y/01 - Two.mp3"))
        os.utime(self.at("B/Y/01 - Two.mp3"), (OLD - 1e6, OLD - 1e6))
        self.assertEqual(self.sync("AB"), 0)
        self.assertEqual(text(self.at("B/Y/01 - Two.mp3")), "mine")

    def test_put_there_after_the_first_sync(self):
        self.assertEqual(self.sync("A"), 0)
        put(self.at("C/Z/01 - Three.mp3"))
        self.assertEqual(self.sync("AC"), 0)
        self.assertEqual(self.sync("A"), 0)
        self.assertEqual(text(self.at("C/Z/01 - Three.mp3")), "mine")

    def test_its_own_files_still_go(self):
        self.assertEqual(self.sync("AB", ["Rock.m3u"]), 0)
        self.assertTrue(os.path.exists(self.at("B/Y/01 - Two.mp3")))
        self.assertTrue(os.path.exists(self.at("Playlists/Rock.m3u8")))
        self.assertEqual(self.sync("A"), 0)
        self.assertFalse(os.path.exists(self.at("B/Y/01 - Two.mp3")))
        self.assertFalse(os.path.exists(self.at("Playlists/Rock.m3u8")))

    def test_playlists_that_cant_be_written(self):
        with mock.patch.object(engine, "write_playlists", side_effect=OSError(28, "No space left on device")):
            self.assertEqual(self.sync("A", ["Rock.m3u"]), 1)
        self.assertEqual(self.event("summary")["phase"], "stopped")
        self.assertIn("No space left", self.event("error")["message"])


class IPod(Case):
    preset = "ipod"

    def songs(self):
        return sorted(f for _r, _d, fs in os.walk(self.at("iPod_Control/Music")) for f in fs)

    def database(self):
        db = gpod.IpodDB(self.dest, "MA146", create=False)
        self.addCleanup(db.close)
        return db

    def lost(self):
        for n in range(4):
            put(self.at(f"iPod_Control/Music/F0{n}/ABC{n}.mp3"))

    def refused(self):
        for mode in ("preview", "sync"):
            self.assertEqual(self.sync("A", mode=mode), 2)
            self.assertIn("4 file(s)", self.event("error")["message"])
        self.assertEqual(self.songs(), [f"ABC{n}.mp3" for n in range(4)])

    def test_without_its_database(self):
        self.lost()
        self.refused()
        self.assertFalse(os.path.exists(self.at("iPod_Control/iTunes/iTunesDB")))

    def test_with_an_empty_database(self):
        gpod.IpodDB(self.dest, "MA146", create=True).close()
        self.lost()
        self.refused()

    def test_a_first_sync_cut_off_goes_on(self):
        gpod.IpodDB(self.dest, "MA146", create=True).close()
        engine.configure(profiles.new_profile("Test", "ipod"), self.dest, library.Folder(LIB), None, jobs=1)
        engine.save_manifest(set())     # (what a sync does before it copies anything)
        self.lost()
        self.assertEqual(self.sync("A"), 0)
        self.assertEqual(len(self.songs()), 1)

    def test_a_database_that_cant_be_saved(self):
        self.assertEqual(self.sync("A"), 0)
        with mock.patch.object(gpod.IpodDB, "write", side_effect=gpod.GpodError("Couldn't save it")):
            self.assertEqual(self.sync("AB"), 1)
        self.assertEqual(self.event("summary")["phase"], "stopped")
        self.assertIn("Couldn't save it", self.event("error")["message"])
        self.assertEqual(self.sync("AB"), 0)        # (and the next one finishes it)
        self.assertEqual(len(self.database().by_path), 2)
        self.assertEqual(len(self.songs()), 2)

    def test_a_smart_playlist_of_ones_own(self):
        mine = ("Recently Added", [(SPL.PLAYCOUNT, SPL.IS, 0, 0)], (7, SPL.MOST_PLAYED))
        db = gpod.IpodDB(self.dest, "MA146", create=True)
        db.set_smart_playlists([mine], [])
        db.write()
        db.close()
        for _ in range(2):
            self.assertEqual(self.sync("A"), 0)
        db = self.database()
        if gpod.BACKEND == "libgpod":
            found = [pl.contents.splpref.limitvalue for pl in db._playlists() if db._name(pl) == mine[0]]
            names = [db._name(pl) for pl in db._playlists()]
            self.assertEqual(found, [7])
        else:
            names = [pl.name for pl in db.db.playlists]
        self.assertEqual(names.count("Recently Added"), 1)
        self.assertEqual(names.count("Most Played"), 1)


if __name__ == "__main__":
    unittest.main()
