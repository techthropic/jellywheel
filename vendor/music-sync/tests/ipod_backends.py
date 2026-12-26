# SPDX-FileCopyrightText: 2026 Techthropic
# SPDX-License-Identifier: GPL-3.0-or-later
"""For the tests of 0014 (they import this first): the same thing done with
libgpod and with gpod_py, on two fake iPods in a temporary folder, and what
libgpod then reads from each. Everything in them is made up."""

import atexit
import ctypes
import itertools
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

TMP = tempfile.mkdtemp(prefix="ms0014-")
atexit.register(shutil.rmtree, TMP, ignore_errors=True)
for var, sub in (("HOME", "home"), ("XDG_CONFIG_HOME", "config"), ("XDG_CACHE_HOME", "cache"),
                 ("XDG_DATA_HOME", "data"), ("XDG_RUNTIME_DIR", "run")):
    os.environ[var] = os.path.join(TMP, sub)
    os.makedirs(os.environ[var], exist_ok=True)

from musicsync import gpod, gpod_py            # noqa: E402
from pygpod.db.artwork_parser import parse_artworkdb   # noqa: E402
from pygpod.db.parser import parse_itunesdb    # noqa: E402

print("musicsync from", os.path.dirname(gpod.__file__), file=sys.stderr)

SPL = gpod.SPL
NOW = int(time.time())   # (libgpod looks at the clock itself, for the smart playlists)
GUID = "000A270012345678"
BACKENDS = {"libgpod": gpod.LibgpodDB, "pygpod": gpod_py.IpodDB}
FIELDS = [(name, kind) for name, kind in (f.split(":") for f in gpod.ITDB_TRACK_FIELDS.split())
          if not name.startswith(("reserved", "userdata", "usertype")) and name not in ("itdb", "priv", "artwork",
                                                                                        "chapterdata")]


def have_libgpod():
    try:
        gpod.gpod()
        return True
    except gpod.GpodError:
        return False


needs_both = unittest.skipUnless(have_libgpod() and shutil.which("ffmpeg"), "needs libgpod and ffmpeg")


def new_ipod(name="ipod", sysinfo=None):
    mount = tempfile.mkdtemp(prefix=name + "-", dir=TMP)
    if sysinfo:
        path = os.path.join(mount, "iPod_Control", "Device", "SysInfo")
        os.makedirs(os.path.dirname(path))
        with open(path, "w", encoding="utf-8") as f:
            f.write("".join(f"{k}: {v}\n" for k, v in sysinfo.items()))
    return mount


def image(name, size, pattern="testsrc2"):
    """A made-up cover (JPEG), size as ffmpeg takes it: 300x200."""
    path = os.path.join(TMP, name)
    if not os.path.exists(path):
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", f"{pattern}=size={size}",
                        "-frames:v", "1", "-q:v", "2", "-pix_fmt", "yuvj420p", path], check=True)
    return path


def put(mount, rel, size=5000):
    path = os.path.join(mount, *rel.split("/"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(b"x" * size)
    return rel


def song(n, **more):
    """A track's details, as probe_meta gives them."""
    meta = {"title": f"Song {n:02d} ñ", "artist": f"Artist {n % 5}", "album": f"Album {n % 7}",
            "albumartist": f"Artist {n % 5}", "genre": ("Rock", "Pop", "Дум")[n % 3], "composer": "",
            "size": 5000, "ms": 180_000 + n, "kbps": 192, "hz": 44100, "year": 1990 + n, "track": n % 7 + 1,
            "tracks": 12, "disc": 1, "discs": 2, "kind": ("mp3", "aac", "alac")[n % 3], "gain": -6.5 + n,
            "gapless": {"pregap": 576, "postgap": 1000 + n, "samplecount": 1 << 33 | n, "gapless_data": 77}}
    meta.update(more)
    return meta


def rel(n):
    return f"iPod_Control/Music/F{n % 10:02d}/T{n:03d}.{('mp3', 'm4a', 'm4a')[n % 3]}"


def both(test, do, model, start=None, sysinfo=None):
    """do(db, mount) with each backend, on an iPod of its own (a copy of
    start, if there is one). Returns {backend: mount}."""
    mounts = {}
    for name, cls in BACKENDS.items():
        mount = new_ipod(name, sysinfo)
        if start:
            shutil.copytree(start, mount, dirs_exist_ok=True)
        with mock.patch("time.time", return_value=float(NOW)):
            db = cls(mount, model)
            try:
                do(db, mount)
                db.write()
            finally:
                db.close()
        mounts[name] = mount
    return mounts


def _struct(value):
    """A libgpod structure as a dict, without its pointers."""
    return {name: getattr(value, name) for name, kind in value._fields_
            if not issubclass(kind, (ctypes._Pointer, ctypes.c_void_p, ctypes.Structure))}


def read(mount, model):
    """Everything libgpod reads from an iPod."""
    db = gpod.LibgpodDB(mount, model, create=False)
    g = gpod.gpod().lib
    try:
        tracks, by_ptr = [], {}
        for data in gpod._glist(db.db.contents.tracks):
            tr = gpod.IpodTrack(ctypes.cast(data, ctypes.POINTER(gpod._ItdbTrack)))
            by_ptr[data] = tr.path
            tracks.append({name: tr._get(name) if kind == "P" else getattr(tr.t, name) for name, kind in FIELDS})
        lists = []
        for pl in db._playlists():
            c = pl.contents
            lists.append({"name": db._name(pl), "type": c.type, "flags": (c.flag1, c.flag2, c.flag3),
                          "smart": bool(c.is_spl), "podcasts": c.podcastflag, "sortorder": c.sortorder,
                          "timestamp": c.timestamp, "id": c.id,
                          "tracks": [by_ptr[data] for data in gpod._glist(c.members)],
                          "settings": _struct(c.splpref) if c.is_spl else None,
                          "operator": c.splrules.match_operator if c.is_spl else None,
                          "rules": [_struct(ctypes.cast(r, ctypes.POINTER(gpod._SPLRule)).contents)
                                    for r in gpod._glist(c.splrules.rules)] if c.is_spl else None})
        return types.SimpleNamespace(tracks=tracks, playlists=lists, artwork=db.artwork, model=db.model,
                                     in_master=db.in_master, musicdirs=g.itdb_musicdirs_number(db.db),
                                     pictures=pictures(mount))
    finally:
        db.close()


def pictures(mount):
    """{number: (dbid, size of the image, {format: (place in its square, its
    pixels)})} from ArtworkDB and the .ithmb files."""
    folder = os.path.join(mount, "iPod_Control", "Artwork")
    try:
        with open(os.path.join(folder, "ArtworkDB"), "rb") as f:
            root = parse_artworkdb(f.read())
    except FileNotFoundError:
        return {}
    out = {}
    for item in root.children[0].children[0].children:
        sizes = {}
        for box in item.children:
            f = box.children[0].fields
            name = box.children[0].children[0].fields["string"].lstrip(":")
            with open(os.path.join(folder, name), "rb") as ithmb:
                ithmb.seek(f["ithumb_offset"])
                pixels = ithmb.read(f["image_size"])
            sizes[f["format_id"]] = ((f["vertical_padding"], f["horizontal_padding"], f["image_height"],
                                      f["image_width"]), pixels)
        out[item.fields["image_id"]] = (item.fields["song_id"], item.fields["artwork_size"], sizes)
    return out


def colours(pixels):
    """RGB565 pixels as three lists of 0-255."""
    values = struct.unpack(f"<{len(pixels) // 2}H", pixels)
    return [v >> 11 << 3 for v in values], [(v >> 5 & 63) << 2 for v in values], [(v & 31) << 3 for v in values]


def difference(a, b):
    """Mean difference of two pictures, in levels of 0-255."""
    return max(sum(abs(x - y) for x, y in zip(p, q)) / len(p) for p, q in zip(colours(a), colours(b)))


def ithmb_sizes(mount):
    folder = os.path.join(mount, "iPod_Control", "Artwork")
    return {n: os.path.getsize(os.path.join(folder, n)) for n in sorted(os.listdir(folder)) if n.endswith(".ithmb")}


# What can't be the same: ids each library makes at random
RANDOM_FIELDS = {"dbid", "dbid2"}


class Compare(unittest.TestCase):
    maxDiff = None

    def assert_same(self, mounts, model, random_ids=True, art=True):
        """What libgpod reads is the same from both iPods."""
        one, two = read(mounts["libgpod"], model), read(mounts["pygpod"], model)
        skip = RANDOM_FIELDS if random_ids else set()
        self.assertEqual([t["ipod_path"] for t in one.tracks], [t["ipod_path"] for t in two.tracks])
        for a, b in zip(one.tracks, two.tracks):
            self.assertEqual({k: v for k, v in a.items() if k not in skip},
                             {k: v for k, v in b.items() if k not in skip})
            self.assertTrue(b["dbid"] and b["dbid"] == b["dbid2"] or not random_ids)
        self.assertEqual(len({t["dbid"] for t in two.tracks}), len(two.tracks))
        self.assertEqual(len(one.playlists), len(two.playlists))
        for a, b in zip(one.playlists, two.playlists):
            if a["podcasts"]:
                # (episodes are grouped by show; libgpod puts the shows in no particular order)
                for found, pl in ((one, a), (two, b)):
                    show = {t["ipod_path"].strip(":").replace(":", "/"): t["album"] for t in found.tracks}
                    self.assertEqual(len(list(itertools.groupby(pl["tracks"], show.get))),
                                     len({show[p] for p in pl["tracks"]}))
                    pl["tracks"].sort(key=show.get)
            self.assertLess(abs(a.pop("timestamp") - b.pop("timestamp")), 86400 * 365 * 50)
            if random_ids:
                self.assertTrue(a.pop("id") and b.pop("id"))
            shuffled = a["smart"] and a["settings"]["limitsort"] == SPL.RANDOM
            if shuffled:
                self.assertEqual(len(a["tracks"]), len(b["tracks"]))
                a.pop("tracks"), b.pop("tracks")
            self.assertEqual(a, b)
        for name in ("artwork", "model", "in_master", "musicdirs"):
            self.assertEqual(getattr(one, name), getattr(two, name), name)
        if art:
            self.assert_same_pictures(one, two)
            if one.artwork:
                self.assertEqual(ithmb_sizes(mounts["libgpod"]), ithmb_sizes(mounts["pygpod"]))
        self.assert_same_headers(mounts)
        return one, two

    def assert_same_pictures(self, one, two, tolerance=4.0):
        self.assertEqual(list(one.pictures), list(two.pictures))
        path = {t["dbid"]: t["ipod_path"] for t in one.tracks}, {t["dbid"]: t["ipod_path"] for t in two.tracks}
        for number, (dbid, size, sizes) in one.pictures.items():
            dbid2, size2, sizes2 = two.pictures[number]
            self.assertEqual((path[0][dbid], size), (path[1][dbid2], size2))
            self.assertEqual(sorted(sizes), sorted(sizes2))   # (libgpod turns their order round on every save)
            for fmt, (place, pixels) in sizes.items():
                self.assertEqual(place, sizes2[fmt][0], fmt)
                self.assertEqual(len(pixels), len(sizes2[fmt][1]))
                self.assertLess(difference(pixels, sizes2[fmt][1]), tolerance, (number, fmt))

    def assert_same_headers(self, mounts):
        """The records' structure, byte by byte, but for the random ids."""
        def parts(mount):
            with open(os.path.join(mount, "iPod_Control", "iTunes", "iTunesDB"), "rb") as f:
                root = parse_itunesdb(f.read())
            head = bytearray(root.raw_header)
            for start, end in ((8, 12), (0x18, 0x20), (0x24, 0x2C), (0x48, 0x50), (0x58, 0x6C)):
                head[start:end] = bytes(end - start)
            return bytes(head), [(s.fields["mhsd_type"], s.total_len) for s in root.children]
        self.assertEqual(parts(mounts["libgpod"]), parts(mounts["pygpod"]))
