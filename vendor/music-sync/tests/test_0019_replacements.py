# SPDX-FileCopyrightText: 2026 Techthropic
# SPDX-License-Identifier: GPL-3.0-or-later
"""Change 0019: a song that moves in the library doesn't leave the player until
its new file is on it; and an .mp3 or .flac that's something else inside is
converted.

    PYTHONPATH=<checkout> python3 -m unittest -v test_0019_replacements

Same harness as test_0013_folders. "a" and "b" are on the player from
A/Alb1, and "a" is also in the list "Mix"."""

import os
import shutil
import subprocess
import unittest
from unittest import mock

import test_0013_folders as T
from musicsync import engine, media, replaced, room, runner, system
from musicsync.context import C, STOP

OLD, NEW = "A/Alb1/01 - a.mp3", "A/Best of/47 a.mp3"
OLD2, NEW2 = "A/Alb1/02 - b.mp3", "A/Best of/48 b.mp3"


def sound(name, *args):
    path = os.path.join(T.TMP, name)
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=1", *args,
                    path], check=True)
    return path


MP2 = sound("mp2", "-c:a", "mp2", "-f", "mp2")
AAC = sound("aac", "-c:a", "aac", "-f", "ipod")


def harness(case):
    """test_0013's player, without its tests."""
    return type("Player", (case,), {name: None for name in dir(case) if name.startswith("test_")})


class Cases:
    def move(self, old, new, data=None):
        os.remove(os.path.join(self.lib, *old.split("/")))
        T.put(self.lib, new, data)
        with open(os.path.join(self.lib, "Lists", "Mix.m3u8"), encoding="utf-8") as f:
            text = f.read()
        T.put(self.lib, "Lists/Mix.m3u8", text.replace(old, new).encode())

    def there(self, *gone, plus=()):
        self.assertEqual(self.on_player(), sorted((set(T.FOLDER_A + T.MIX) - set(gone)) | set(plus)))
        self.sound_files()

    def failing(self, **opts):
        code, events = self.run_sync(**opts)
        self.assertEqual(code, 1)
        s = next(e for e in events if e["event"] == "summary")
        return s, " ".join(n["text"] for n in s["notes"])

    def test_replaced_when_it_arrives(self):
        self.move(OLD, NEW)
        s = self.sync()
        self.assertEqual(s["removed"], 1)
        self.there(OLD, plus=[NEW])
        self.assertEqual(self.playlist("Mix"), [T.MIX[0], NEW])
        self.assertEqual([n for n in s["notes"] if "stay on" in n["text"]], [])

    def test_stays_while_the_new_one_fails(self):
        self.move(OLD, NEW, b"this isn't music")
        self.move(OLD2, NEW2)
        for removed in (1, 0):                        # (and the next sync, the same)
            s, notes = self.failing()
            self.assertEqual((len(s["failed"]), s["removed"]), (1, removed))
            self.assertIn("1 old track(s) stay on", notes)
            self.there(OLD2, plus=[NEW2])
            self.assertEqual(self.playlist("Mix"), [T.MIX[0], OLD])      # (it stands in for the new one)
        T.put(self.lib, NEW)
        s = self.sync()
        self.assertEqual(s["removed"], 1)
        self.there(OLD, OLD2, plus=[NEW, NEW2])
        self.assertEqual(self.playlist("Mix"), [T.MIX[0], NEW])

    def test_what_isnt_replaced_goes(self):
        os.remove(os.path.join(self.lib, *OLD2.split("/")))
        self.move(OLD, NEW, b"this isn't music")
        s, _notes = self.failing()
        self.assertEqual(s["removed"], 1)
        self.there(OLD2)

    def test_stopped_before_writing(self):
        self.move(OLD, NEW)
        self.move(OLD2, NEW2)
        real = engine.apply_changes

        def stop(p):
            real(p)
            STOP.set()
        with mock.patch.object(engine, "apply_changes", stop):
            try:
                code, _events = self.run_sync()
            finally:
                STOP.clear()
        self.assertEqual(code, 1)
        self.there()
        self.sync()
        self.there(OLD, OLD2, plus=[NEW, NEW2])

    def test_only_what_fits_is_replaced(self):
        self.move(OLD, NEW)
        self.move("A/Alb2/01 - c.mp3", "A/Last/03 c.mp3")

        def check(p, **_k):
            p.room = room.Room(p.todo, 1 << 40, 0, 0, 0, 0, C.ipod)
            p.room.sizes = [1 if "Last" not in album[0].rel else 1 << 41 for album in p.room.albums]
        with mock.patch.object(room, "check", check):
            self.run_sync(when_full="fit")
        self.there(OLD, plus=[NEW])

    def test_a_changed_file_that_fails_keeps_the_old_copy(self):
        path = T.put(self.lib, OLD, b"this isn't music")
        os.utime(path, (4_000_000_000, 4_000_000_000))
        s, _notes = self.failing()
        self.assertEqual(len(s["failed"]), 1)
        self.there()
        self.assertEqual(self.playlist("Mix"), T.MIX)

    def test_something_else_inside(self):
        for source, rel in ((MP2, "A/Alb1/03 - mp2.mp3"), (AAC, "A/Alb1/04 - aac.mp3")):
            shutil.copy2(source, os.path.join(self.lib, *rel.split("/")))
        s = self.sync()
        self.assertEqual((s["written"], s["failed"]), (2, []))
        self.there(plus=["A/Alb1/03 - mp2.mp3", "A/Alb1/04 - aac.mp3"])

    def sound_files(self):
        """Every track on the player is a whole MP3."""
        for root, _d, files in os.walk(self.dest):
            for name in files:
                if name.lower().endswith(".mp3"):
                    self.assertEqual(media.audio_info(os.path.join(root, name))[0], "mp3", name)


class Plain(Cases, harness(T.FolderPlayer)):
    def test_without_room_for_both_the_old_goes_first(self):
        self.move(OLD, NEW, b"this isn't music")
        free = system.free_space(self.dest)

        def check(p, **_k):
            p.room = room.Room(p.todo, free, 0, 0, 0, 0, False)
            p.room.sizes = [free - 100]
        with mock.patch.object(room, "check", check):
            _s, notes = self.failing()
        self.assertIn("no room for the old and the new", notes)
        self.there(OLD)


class Ipod(Cases, harness(T.Ipod)):
    def test_the_same_song_by_its_tags(self):
        """The folder's name changed too: the tags say it's the same song."""
        tagged = sound("t.mp3", "-metadata", "artist=Café Ñ", "-metadata", "title=La canción")
        put = os.path.join(self.lib, *OLD.split("/"))
        shutil.copy2(tagged, put)
        os.utime(put, (4_000_000_000, 4_000_000_000))
        self.sync()
        new = "A/Otra carpeta/12 otro nombre.mp3"
        with open(tagged, "rb") as f:
            self.move(OLD, new, f.read())
        with mock.patch.object(runner.Runner, "_ffmpeg", side_effect=RuntimeError("no")):
            self.failing()
        self.there()


class Keys(unittest.TestCase):
    def test_names(self):
        k = replaced.path_key
        self.assertEqual(k("José Ñu/X/06 Nada.mp3"), k("Jose Nu/Y Z/02 - Nada.flac"))
        self.assertEqual(k("The Band/Hits/47 Another day.mp3"), k("Band/B/03 - Another Day.mp3"))
        self.assertNotEqual(k("A/X/01 - a.mp3"), k("B/X/01 - a.mp3"))
        for nothing in ("a.mp3", "A/X/07.mp3", "A/X/01 - ¿?.mp3"):
            self.assertIsNone(k(nothing), nothing)

    def test_one_old_track_for_each_new_one(self):
        jobs = [runner.Job("mp3-copy", f"/l/A/N/{n} - a.mp3", "/p/x.mp3", "x", "A") for n in (1, 2)]
        with mock.patch.object(replaced, "library_path", lambda j: j.src[3:]):
            got = replaced.stand_ins(jobs, {"old": (("a", "a"),)}, tags=False)
        self.assertEqual(got, {"A/N/1 - a.mp3": "old"})


if __name__ == "__main__":
    unittest.main()
