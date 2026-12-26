# SPDX-FileCopyrightText: 2026 Techthropic
# SPDX-License-Identifier: GPL-3.0-or-later
"""0014: gpod_py's cover art against libgpod's: the same pictures for the same
tracks, in the same sizes and places, with nearly the same pixels (ffmpeg
makes them instead of GdkPixbuf), in files as long; made, changed and removed.

Run with music-sync on PYTHONPATH:
    PYTHONPATH=.. python3 -m unittest -v test_0014_covers"""

import os
import shutil
import unittest
from unittest import mock

import ipod_backends as ib
from ipod_backends import GUID, NOW, Compare, both, gpod, gpod_py, image, needs_both, new_ipod, put, read, rel, song

MODELS = {"MA146": {}, "MA446": {}, "MB029": {"FirewireGuid": "0x" + GUID}, "MB754": {"FirewireGuid": "0x" + GUID},
          "MA107": {}}   # (5G, 5.5G, classic, nano 4G, nano 1G)


def covers():
    return [image("square.jpg", "500x500"), image("wide.jpg", "640x360"), image("tall.jpg", "199x300"),
            image("small.jpg", "120x90"), image("odd.jpg", "301x299", "smptebars")]


def fill(db, mount):
    made = covers()
    for n in range(14):
        tr = db.add(put(mount, rel(n)), song(n))
        if n != 6:
            db.set_cover(tr, made[n % 7 % 5])   # (by album: the classic shares them)


@needs_both
class Covers(Compare):
    def started(self, model):
        mount = new_ipod("start", MODELS[model])
        with mock.patch("time.time", return_value=float(NOW)):
            db = gpod.LibgpodDB(mount, model)
            fill(db, mount)
            db.write()
            db.close()
        return mount

    def test_new(self):
        for model in MODELS:
            with self.subTest(model=model):
                one, two = self.assert_same(both(self, fill, model, sysinfo=MODELS[model]), model)
                self.assertTrue(two.artwork)
                shared = model in ("MB029", "MB754")
                self.assertEqual([list(p[2]) for p in one.pictures.values()], [list(p[2]) for p in two.pictures.values()])
                self.assertEqual(len(one.pictures), 7 if shared else 13)

    def test_changed(self):
        def change(db, mount):
            made = covers()
            for n in (0, 8, 13):
                db.remove(db.get(rel(n)))
            db.set_cover(db.get(rel(1)), made[4])
            db.set_cover(db.get(rel(2)), None)
            db.set_cover(db.get(rel(6)), made[1])
            db.set_cover(db.add(put(mount, rel(20)), song(20)), made[0])
        for model in MODELS:
            with self.subTest(model=model):
                self.assert_same(both(self, change, model, start=self.started(model)), model)

    def test_fewer_and_none(self):
        """The picture files get shorter, and go when there are no pictures."""
        def fewer(db, mount):
            for n in range(9):
                db.remove(db.get(rel(n)))

        def none(db, mount):
            for tr in db.tracks():
                db.set_cover(tr, None)
        for model in ("MA146", "MB029"):
            with self.subTest(model=model):
                start = self.started(model)
                self.assert_same(both(self, fewer, model, start=start), model)
                mounts = both(self, none, model, start=start)
                self.assert_same(mounts, model)
                self.assertEqual(ib.ithmb_sizes(mounts["pygpod"]), {})

    def test_all_again(self):
        """Every picture made again (Redo Cover Art)."""
        def again(db, mount):
            for tr in db.tracks():
                db.set_cover(tr, covers()[1])
        for model in ("MA146", "MB029"):
            with self.subTest(model=model):
                mounts = both(self, again, model, start=self.started(model))
                one, two = read(mounts["libgpod"], model), read(mounts["pygpod"], model)
                self.assert_same_pictures(one, two)
                self.assertEqual(sum(ib.ithmb_sizes(mounts["libgpod"]).values()),
                                 sum(ib.ithmb_sizes(mounts["pygpod"]).values()))

    def test_no_room_for_both(self):
        """On a full iPod the new pictures go over the old ones."""
        def again(db, mount):
            for tr in db.tracks():
                db.set_cover(tr, covers()[2])
        with mock.patch.object(gpod_py.shutil, "disk_usage", return_value=shutil._ntuple_diskusage(1, 1, 0)):
            mounts = both(self, again, "MA146", start=self.started("MA146"))
        self.assert_same(mounts, "MA146")

    def test_many_files(self):
        """A picture file that's full: the next pictures go in another."""
        with mock.patch.object(gpod_py, "ITHMB_MAX", 5 * 200 * 200 * 2 - 100):
            mount = new_ipod()
            db = gpod_py.IpodDB(mount, "MA146")
            fill(db, mount)
            db.write()
            names = list(ib.ithmb_sizes(mount))
            self.assertIn("F1029_3.ithmb", names)
            for n in range(8):
                db.remove(db.get(rel(n)))
            db.write()
            self.assertNotIn("F1029_3.ithmb", ib.ithmb_sizes(mount))
            again = both(self, fill, "MA146")["libgpod"]
            wanted = {t["ipod_path"]: read(again, "MA146").pictures[t["mhii_link"]][2]
                      for t in read(again, "MA146").tracks if t["mhii_link"]}
            found = read(mount, "MA146")
            for t in found.tracks:
                if t["mhii_link"]:
                    for fmt, (place, pixels) in found.pictures[t["mhii_link"]][2].items():
                        self.assertEqual(place, wanted[t["ipod_path"]][fmt][0])
                        self.assertLess(ib.difference(pixels, wanted[t["ipod_path"]][fmt][1]), 4)

    def test_image_nothing_can_read(self):
        """No picture (libgpod puts a question mark), and the rest goes on."""
        bad = os.path.join(ib.TMP, "bad.jpg")
        with open(bad, "wb") as f:
            f.write(b"\xff\xd8 not an image")
        mount = new_ipod()
        db = gpod_py.IpodDB(mount, "MA146")
        for n, cover in enumerate((bad, covers()[0], os.path.join(ib.TMP, "missing.jpg"))):
            db.set_cover(db.add(put(mount, rel(n)), song(n)), cover)
        db.write()
        found = read(mount, "MA146")
        self.assertEqual([(t["mhii_link"], t["has_artwork"], t["artwork_count"]) for t in found.tracks],
                         [(0, 2, 0), (100, 1, 1), (0, 2, 0)])


class WithoutLibgpod(unittest.TestCase):
    def test_what_ffmpeg_writes_is_read_as_bytes(self):
        """On Windows every child's text is asked for as UTF-8: pixels aren't text."""
        device = gpod_py.PyDevice(None)
        device.set("ModelNumStr", "xA446")
        formats = device.formats()
        picture = image("noise.jpg", "300x300", "testsrc2")
        plain = gpod_py.render(picture, formats)
        self.assertEqual([len(p[0]) for p in plain], [2 * f.width * f.height for f in formats])
        with mock.patch.object(gpod_py.system, "background_process_kwargs",
                               return_value={"encoding": "utf-8", "errors": "replace"}):
            self.assertEqual(gpod_py.render(picture, formats), plain)


if __name__ == "__main__":
    unittest.main()
