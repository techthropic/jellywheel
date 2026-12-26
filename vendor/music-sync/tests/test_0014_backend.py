# SPDX-FileCopyrightText: 2026 Techthropic
# SPDX-License-Identifier: GPL-3.0-or-later
"""0014: gpod_py leaves the iPod's database as libgpod does. The same steps
with each, on iPods with an unsigned database (5G, 5.5G) and a signed one
(classic), new or already with music; then libgpod reads both.

Run with music-sync on PYTHONPATH:
    PYTHONPATH=.. python3 -m unittest -v test_0014_backend"""

import os
import struct
import types
import unittest
from unittest import mock

import ipod_backends as ib
from ipod_backends import GUID, NOW, SPL, Compare, both, gpod, needs_both, new_ipod, put, read, rel, song

from pygpod.db.parser import parse_itunesdb
from pygpod.hash.hash58 import compute_hash58

MODELS = {"MA146": {}, "MA446": {}, "MB029": {"FirewireGuid": "0x" + GUID}}
ITUNES = ("iPod_Control", "iTunes")
DAY = 86400
MUSIC = (SPL.MEDIA_KIND, SPL.HAS, SPL.MUSIC, 0)
SMART = [("Recent", [MUSIC, (SPL.DATE_ADDED, SPL.IN_THE_LAST, 30, SPL.DAY)], (5, SPL.RECENTLY_ADDED)),
         ("Most", [MUSIC, (SPL.PLAYCOUNT, SPL.MORE_THAN, 0, 0)], (4, SPL.MOST_PLAYED)),
         ("Played", [MUSIC, (SPL.LAST_PLAYED, SPL.IN_THE_LAST, 2, SPL.WEEK)], (50, SPL.RECENTLY_PLAYED)),
         ("Never", [MUSIC, (SPL.PLAYCOUNT, SPL.IS, 0, 0)], (3, SPL.RANDOM)),
         ("While", [MUSIC, (SPL.PLAYCOUNT, SPL.MORE_THAN, 0, 0), (SPL.LAST_PLAYED, SPL.NOT_IN_THE_LAST, 6, SPL.MONTH)],
          (None, SPL.LEAST_RECENTLY_PLAYED)),
         ("All", [MUSIC], (0, SPL.MOST_PLAYED))]


def episode(n):
    return types.SimpleNamespace(date=NOW - n * DAY, url=f"https://example.org/ñ/{n}.mp3",
                                 feed="https://example.org/feed", description=f"About {n}")


def fill(db, mount):
    """Some of everything."""
    songs = []
    for n in range(20):
        tr = db.add(put(mount, rel(n), 5000 + n), song(n))
        tr.plays, tr.rating = n % 4, n % 6 * 20
        tr.last_played = NOW - n * 20 * DAY if n % 4 else 0
        tr.t.time_added = NOW - n * 7 * DAY
        songs.append(tr)
    songs[3].lyrics = True
    songs[4].genre = ""
    songs[5].soundcheck = 4242
    for n in range(4):
        ep = db.add_podcast(put(mount, f"iPod_Control/Music/F03/P{n}.mp3"),
                            song(n, album=f"Show {n % 2}", title=f"Episode {n}"), episode(n))
        assert not db.in_library(ep)
    video = db.add_video(put(mount, "iPod_Control/Music/F04/V.m4v"), song(1, title="Clip", album="", kind="m4v"))
    assert video.is_video and db.in_library(video)
    db.set_playlists({"Mix": songs[5:0:-1] + [songs[2]], "Vacía": [], "日本": songs[10:]}, [])
    db.set_smart_playlists(SMART, [])


def play_counts(mount, entries, size=0x1C):
    """The file where Apple's firmware leaves what was played."""
    body = b"".join(struct.pack("<7I", *e)[:size] for e in entries)
    head = b"mhdp" + struct.pack("<3I", 0x60, size, len(entries))
    with open(os.path.join(mount, *ITUNES, "Play Counts"), "wb") as f:
        f.write(head.ljust(0x60, b"\0") + body)


def on_the_go(mount, name, places):
    with open(os.path.join(mount, *ITUNES, name), "wb") as f:
        f.write(b"mhpo" + struct.pack("<4I", 0x14, 4, len(places), 0) + struct.pack(f"<{len(places)}I", *places))


@needs_both
class SameAsLibgpod(Compare):
    def started(self, model, sysinfo):
        """An iPod with music on it, saved by libgpod."""
        mount = new_ipod("start", sysinfo)
        with mock.patch("time.time", return_value=float(NOW)):
            db = gpod.LibgpodDB(mount, model)
            fill(db, mount)
            db.write()
            db.close()
        return mount

    def test_new_database(self):
        for model, sysinfo in MODELS.items():
            mounts = both(self, fill, model, sysinfo=sysinfo)
            one, _two = self.assert_same(mounts, model)
            self.assertEqual(len(one.tracks), 25)
            self.assertEqual(len(one.playlists), 1 + 1 + 3 + 6)
            # (the same folders and files)
            def tree(m):
                return sorted(os.path.relpath(os.path.join(d, n), m) for d, dirs, names in os.walk(m)
                              for n in dirs + names)
            self.assertEqual(tree(mounts["libgpod"]), tree(mounts["pygpod"]))

    def test_opened_and_saved(self):
        """Nothing changed: every track's and playlist's record is the same,
        byte by byte."""
        for model, sysinfo in MODELS.items():
            start = self.started(model, sysinfo)
            mounts = both(self, lambda db, mount: None, model, start=start)
            self.assert_same(mounts, model, random_ids=False)
            roots = []
            for mount in mounts.values():
                with open(os.path.join(mount, *ITUNES, "iTunesDB"), "rb") as f:
                    roots.append(parse_itunesdb(f.read()))
            one, two = ({s.fields["mhsd_type"]: s for s in r.children} for r in roots)
            self.assertEqual([t.raw_bytes for t in one[1].children[0].children],
                             [t.raw_bytes for t in two[1].children[0].children])
            for a, b in zip(one[2].children[0].children, two[2].children[0].children):
                self.assertEqual(a.raw_header, b.raw_header)
                for x, y in zip(a.children, b.children):
                    if x.fields.get("mhod_type") not in (52, 53):   # (the sort orders: see CHANGES.md)
                        self.assertEqual(x.raw_bytes, y.raw_bytes, x)
            for kind in (4, 8):   # (albums and artists: the same ones, in another order)
                lists = [sorted((c.fields.get("album_id") or c.fields.get("artist_id"),
                                 [m.raw_bytes for m in c.children]) for c in r[kind].children[0].children)
                         for r in (one, two)]
                self.assertEqual(*lists)

    def test_changes(self):
        def change(db, mount):
            get = lambda n: db.get(rel(n))   # noqa: E731
            for n in (0, 7, 19):
                db.remove(get(n))
            db.remove(db.get("iPod_Control/Music/F03/P1.mp3"))
            db.update(get(2), song(2, title="Otra", album="Nuevo", gapless=None))
            db.take_out_of_library(get(3))
            get(4).rating, get(4).plays = 100, 9
            get(5).genre = "Cumbia"
            for n in range(30, 33):
                db.add(put(mount, rel(n)), song(n))
            db.set_playlists({"Mix": [get(30), get(2)], "Otra": [get(4)]}, ["Mix", "Vacía", "日本"])
            db.set_smart_playlists(SMART[:2], ["Most", "Never", "All"])
        for model, sysinfo in MODELS.items():
            start = self.started(model, sysinfo)
            one, _two = self.assert_same(both(self, change, model, start=start), model)
            self.assertEqual([p["name"] for p in one.playlists if not p["smart"]],
                             ["iPod", "Podcasts", "Mix", "Otra"])

    def test_plays_from_the_ipod(self):
        for size in (0x0C, 0x10, 0x1C):
            for model, sysinfo in MODELS.items():
                start = self.started(model, sysinfo)
                mac = NOW + 2082844800
                play_counts(start, [(n % 3, mac - n * DAY if n % 3 else 0, 1000 * (n % 2), n % 6 * 20, 0, n % 4, mac)
                                    for n in range(25)], size)
                on_the_go(start, "OTGPlaylistInfo", [3, 1, 2])
                on_the_go(start, "OTGPlaylistInfo_1", [0])
                seen = {}

                def look(db, mount, seen=seen):
                    seen[type(db).__name__ + type(db).__module__] = [
                        (tr.path, tr.recent_plays, tr.plays, tr.skips, tr.bookmark, tr.rating, tr.last_played,
                         tr.marked_played) for tr in db.tracks()]
                mounts = both(self, look, model, start=start)
                a, b = seen.values()
                self.assertEqual(a, b)
                self.assertTrue(any(t[1] for t in a))
                one, _two = self.assert_same(mounts, model)
                self.assertIn("OTG Playlist 1", [p["name"] for p in one.playlists])
                left = [sorted(n for n in os.listdir(os.path.join(m, *ITUNES))) for m in mounts.values()]
                self.assertEqual(*left)
                self.assertIn("Play Counts.bak", left[0])
                self.assertNotIn("OTGPlaylistInfo", left[0])

    def test_damaged_side_files(self):
        """Damaged play counts stop everything; a damaged On-The-Go playlist
        only goes as far as it can be read."""
        start = self.started("MA146", {})
        path = os.path.join(start, *ITUNES, "Play Counts")
        for data in (b"junk" * 40, b"mhdp" + struct.pack("<3I", 0x60, 0x1C, 50) + bytes(200)):
            with open(path, "wb") as f:
                f.write(data)
            for cls in ib.BACKENDS.values():
                with self.assertRaisesRegex(gpod.GpodError, "Couldn't read the iPod's music database .*Nothing on"):
                    cls(start, "MA146")
        os.remove(path)
        on_the_go(start, "OTGPlaylistInfo", [2, 99, 1])
        on_the_go(start, "OTGPlaylistInfo_1", [1])
        one, _two = self.assert_same(both(self, lambda db, mount: None, "MA146", start=start), "MA146")
        self.assertEqual([len(p["tracks"]) for p in one.playlists if p["name"].startswith("OTG")], [1])

    def test_signature(self):
        """gpod_py's signature is the one libgpod makes of the same bytes."""
        start = self.started("MB029", MODELS["MB029"])
        for mount in (start, both(self, fill, "MB029", sysinfo=MODELS["MB029"])["pygpod"]):
            with open(os.path.join(mount, *ITUNES, "iTunesDB"), "rb") as f:
                data = f.read()
            self.assertEqual(gpod.database_signature(mount), "hash58")
            self.assertEqual(compute_hash58(data, GUID), data)

    def test_back_and_forth(self):
        """An iPod that goes from one computer to another."""
        for model, sysinfo in MODELS.items():
            mount = new_ipod("both", sysinfo)
            for turn, cls in enumerate((ib.gpod_py.IpodDB, gpod.LibgpodDB, ib.gpod_py.IpodDB, gpod.LibgpodDB)):
                db = cls(mount, model)
                self.assertEqual(len(db.tracks()), turn)
                db.set_cover(db.add(put(mount, rel(turn)), song(turn)), ib.image(f"t{turn}.jpg", "300x300"))
                db.write()
                db.close()
            found = read(mount, model)
            self.assertEqual((len(found.tracks), len(found.pictures)), (4, 4))


if __name__ == "__main__":
    unittest.main()
