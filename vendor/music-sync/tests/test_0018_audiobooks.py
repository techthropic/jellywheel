# SPDX-FileCopyrightText: 2026 Techthropic
# SPDX-License-Identifier: GPL-3.0-or-later
"""0018: IpodDB.add_audiobook puts a file in the iPod's database as an
audiobook, the same with libgpod and with gpod_py, and a later sync of the
music leaves audiobooks and episodes it didn't put there as they are: their
files, where they were left, their plays and their place in the menus.

    PYTHONPATH=.. python3 -m unittest -v test_0018_audiobooks"""

import os
import shutil
import struct
import subprocess
import types
import unittest

import ipod_backends as ib   # (first: it sets the folders)
from ipod_backends import NOW, SPL, Compare, both, gpod, needs_both, new_ipod, put, read, song
from musicsync import engine, library, podcasts, profile as profiles, run

MUSIC = (SPL.MEDIA_KIND, SPL.HAS, SPL.MUSIC, 0)
BOOK = "iPod_Control/Music/F01/BOOK.m4b"
PARTS = [f"iPod_Control/Music/F0{n}/PAR{n}.mp3" for n in range(1, 4)]
EPISODE = "iPod_Control/Music/F02/EPIS.mp3"
LIB = os.path.join(ib.TMP, "library")


def fill(db, mount):
    db.add(put(mount, "iPod_Control/Music/F00/SONG.mp3"), song(0))
    db.add_audiobook(put(mount, BOOK), song(1, title="One file", album="One file", genre="Audiobook", kind="aac",
                                            gapless=None, gain=None, track=1, tracks=1))
    for n, path in enumerate(PARTS, 1):
        db.add_audiobook(put(mount, path), song(0, title=f"Part {n}", album="In parts", genre="Audiobook",
                                                gapless=None, gain=None, track=n, tracks=len(PARTS)))
    db.add_podcast(put(mount, EPISODE), song(0, title="Episode", album="Show", gapless=None, gain=None),
                   types.SimpleNamespace(date=NOW, url="", feed="jellywheel:show", description=""))


@needs_both
class SameAsLibgpod(Compare):
    def test_the_same_with_both(self):
        for model, sysinfo in (("MA146", None), ("MB029", {"FirewireGuid": "0x" + ib.GUID})):
            with self.subTest(model):
                one, _two = self.assert_same(both(self, fill, model, sysinfo=sysinfo), model)
                tracks = {t["ipod_path"].strip(":").replace(":", "/"): t for t in one.tracks}
                for path in [BOOK, *PARTS]:
                    t = tracks[path]
                    self.assertEqual((8, 1, 1, 2, 0), (t["mediatype"], t["skip_when_shuffling"],
                                                       t["remember_playback_position"], t["mark_unplayed"],
                                                       t["movie_flag"]))
                self.assertEqual(("AAC audio book file", int.from_bytes(b"M4B ", "big"), 1, 0x29),
                                 tuple(tracks[BOOK][k] for k in ("filetype", "filetype_marker", "unk126", "unk144")))
                self.assertEqual(["In parts 1", "In parts 2", "In parts 3"], [tracks[p]["sort_title"] for p in PARTS])
                master = next(pl for pl in one.playlists if pl["type"] == 1)
                self.assertEqual({"iPod_Control/Music/F00/SONG.mp3", BOOK, *PARTS}, set(master["tracks"]))

    def test_smart_playlists_of_music(self):
        def do(db, mount):
            fill(db, mount)
            db.set_smart_playlists([("Never", [MUSIC, (SPL.PLAYCOUNT, SPL.IS, 0, 0)], (100, SPL.RANDOM))], [])
        for name, mount in both(self, do, "MA146").items():
            with self.subTest(name):
                pl = next(pl for pl in read(mount, "MA146").playlists if pl["smart"])
                self.assertEqual(["iPod_Control/Music/F00/SONG.mp3"], pl["tracks"])


@unittest.skipUnless(shutil.which("ffmpeg"), "needs ffmpeg")
class LaterSyncs(unittest.TestCase):
    """Real syncs of folders of music, with the backend in use."""

    @classmethod
    def setUpClass(cls):
        for rel in ("A/X/01 - One.mp3", "B/Y/01 - Two.mp3"):
            path = os.path.join(LIB, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "sine=duration=1",
                            "-metadata", f"title={rel[-7:-4]}", "-metadata", f"artist={rel[0]}", path], check=True)

    def setUp(self):
        self.dest = new_ipod("later")
        self.sync("AB")
        db = gpod.IpodDB(self.dest, "MA146")
        fill(db, self.dest)
        db.write()
        db.close()

    def sync(self, folders):
        prof = profiles.load(self.dest) or profiles.new_profile("Test", "ipod")
        prof.reserve_mb, prof.scope, prof.folders, prof.ipod_model = 0, "folders", list(folders), "MA146"
        prof.plays = prof.smart_playlists = True
        profiles.save(self.dest, prof)
        engine.configure(profiles.load(self.dest), self.dest, library.Folder(LIB), None, jobs=1)
        events = []
        self.assertEqual(0, run.sync("sync", events.append), [e for e in events if e["event"] == "error"])
        return next(e for e in events if e["event"] == "summary")

    def spoken(self):
        db = gpod.IpodDB(self.dest, "MA146", create=False)
        try:
            return {tr.path: (tr.t.mediatype, tr.plays, tr.bookmark, tr.marked_played, tr.genre, tr.title, tr.album,
                              tr.t.track_nr, tr.t.dbid, db.in_library(tr)) for tr in db.tracks()
                    if tr.t.mediatype in (4, 8)}
        finally:
            db.close()

    def play_counts(self, **left):
        """What Apple's firmware leaves: where each of these was left (ms)."""
        db = gpod.IpodDB(self.dest, "MA146", create=False)
        order = [tr.path for tr in db.tracks()]
        db.close()
        body = b"".join(struct.pack("<7I", 0, 0, left.get(os.path.basename(p).split(".")[0], 0), 0, 0, 0, 0)
                        for p in order)
        head = b"mhdp" + struct.pack("<3I", 0x60, 0x1C, len(order))
        with open(os.path.join(self.dest, "iPod_Control", "iTunes", "Play Counts"), "wb") as f:
            f.write(head.ljust(0x60, b"\0") + body)

    def test_left_alone(self):
        self.play_counts(BOOK=61_000, EPIS=5_000)
        before = self.spoken()
        self.assertEqual(5, len(before))
        self.assertEqual((61_000, 5_000), (before[BOOK][2], before[EPISODE][2]))
        for folders, gone in (("AB", 0), ("A", 1), ("AB", 0)):   # (nothing to do; a song leaves; it comes back)
            summary = self.sync(folders)
            self.assertEqual(gone, summary["removed"])
            self.assertEqual(before, self.spoken())
            for path in before:
                self.assertEqual(5000, os.path.getsize(os.path.join(self.dest, *path.split("/"))))

    def test_half_a_book_in_rockbox_isnt_a_play(self):
        os.makedirs(os.path.join(self.dest, ".rockbox"))
        with open(os.path.join(self.dest, ".rockbox", "playback.log"), "w", encoding="utf-8") as f:
            f.write("".join(f"1700000000:600000:1000000:/<HDD0>/{p}\n" for p in (BOOK, PARTS[0], EPISODE)))
        before = self.spoken()
        self.sync("AB")
        self.assertEqual(before, self.spoken())

    def test_not_in_the_playlists(self):
        self.sync("AB")
        if gpod.BACKEND != "libgpod":
            try:
                gpod.gpod()
            except gpod.GpodError:
                self.skipTest("libgpod reads the playlists")
        smart = [pl for pl in read(self.dest, "MA146").playlists if pl["smart"]]
        self.assertTrue(smart)
        for pl in smart:
            self.assertFalse(set(pl["tracks"]) & set(self.spoken()), pl["name"])


class RockboxsLog(unittest.TestCase):
    def heard(self, **logs):
        dest = new_ipod("log")
        os.makedirs(os.path.join(dest, ".rockbox"))
        for name, lines in logs.items():
            with open(os.path.join(dest, ".rockbox", name + ".log"), "w", encoding="utf-8") as f:
                f.write("# Started Ver. x\n" + "".join(f"1700000000:{ms}:{length}:/<HDD0>/{p}\n" for p, ms, length in lines))
        return podcasts._rockbox_heard({p: p for p in "abcdef"}, dest)

    def test_played_and_started(self):
        self.assertEqual(({"a", "c"}, {"b", "e"}), self.heard(playback=[
            ("a", 540_000, 600_000), ("b", 65_000, 120_000), ("c", 3_541_000, 3_600_000), ("d", 59_000, 3_600_000),
            ("e", 60_000, 3_600_000), ("f", 1_000, 45_000)]))

    def test_a_long_book_at_90_percent_isnt_finished(self):
        hour = 3_600_000
        self.assertEqual(({"b", "c"}, {"a"}), self.heard(playback=[
            ("a", 18 * hour, 20 * hour), ("b", 20 * hour - 60_000, 20 * hour), ("c", 54 * 60_000, hour)]))

    def test_the_logs_set_aside(self):
        self.assertEqual(({"a", "b"}, {"c"}), self.heard(
            playback=[("a", 1000, 1000)], playback_0001=[("b", 1000, 1000)], playback_0002=[("c", 500, 1000)],
            playback_old=[("d", 1000, 1000)]))
        self.assertEqual(({"b"}, set()), self.heard(playback_0001=[("b", 1000, 1000)]))


if __name__ == "__main__":
    unittest.main()
