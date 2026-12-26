# SPDX-License-Identifier: GPL-3.0-or-later
"""Patch 0008: the space estimate uses the real length of lossless files
that aren't FLAC (Apple Lossless, WAV...), from Jellyfin or ffprobe,
instead of working it out from their size.

    PYTHONPATH=<checkout> python3 -m unittest -v test_0008_lossless_lengths

Real files of 3 seconds are made with ffmpeg in a temporary folder (white
noise, which lossless codecs can't shrink, so the files are as big as the
high-resolution music they stand for). The free space on the fake players
is set by replacing system.free_space; the rest is a real prepare() (a
preview: nothing is written), for a folder player converting to MP3 V0
and an iPod (libgpod, MA146) keeping Apple Lossless."""

import os
import subprocess
import sys
import tempfile
import types
import unittest

TMP = tempfile.mkdtemp(prefix="ms0008-")
for var, sub in (("HOME", "home"), ("APPDATA", "roaming"), ("LOCALAPPDATA", "local"),
                 ("XDG_CONFIG_HOME", "config"), ("XDG_CACHE_HOME", "cache"),
                 ("XDG_DATA_HOME", "data"), ("XDG_STATE_HOME", "state"), ("XDG_RUNTIME_DIR", "run")):
    os.environ[var] = os.path.join(TMP, sub)
    os.makedirs(os.environ[var], exist_ok=True)

from musicsync import engine, library, profile as profiles, room, system   # noqa: E402
from musicsync.runner import Job                                          # noqa: E402

print("musicsync from", os.path.dirname(engine.__file__), file=sys.stderr)

LIB = os.path.join(TMP, "lib")
SECONDS = 3
V0 = 260 * 125              # bytes a second of MP3 V0, as room.py counts it
ALAC16 = 1150 * 125         # ...and of Apple Lossless at 16 bits
# library path: ffmpeg options (noise, 3 s)
FILES = {
    "Art/Hires/01 - alac 24-96.m4a": ["-ar", "96000", "-c:a", "alac", "-sample_fmt", "s32p"],
    "Art/Hires/02 - wav 24-96.wav": ["-ar", "96000", "-c:a", "pcm_s24le"],
    "Art/Hires/03 - alac 16-44.m4a": ["-ar", "44100", "-c:a", "alac", "-sample_fmt", "s16p"],
}
for rel, opts in FILES.items():
    path = os.path.join(LIB, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    f"anoisesrc=d={SECONDS}:a=0.5:r=96000", "-ac", "2", *opts, path], check=True)
HIRES = os.path.join(LIB, "Art/Hires/01 - alac 24-96.m4a")


class RemoteFolder(library.Folder):
    """A library read as if it were on a NAS share (no ffprobe on it)."""
    remote = True


class Free:
    """system.free_space, replaced while a test runs."""

    def __init__(self):
        self.real = system.free_space
        self.value = None

    def __enter__(self):
        system.free_space = lambda path: self.value if self.value is not None else self.real(path)
        return self

    def __exit__(self, *exc):
        system.free_space = self.real


def player(ipod):
    dest = tempfile.mkdtemp(prefix="ipod-" if ipod else "folder-", dir=TMP)
    prof = profiles.new_profile("Test", "ipod" if ipod else "plain")
    prof.scope, prof.art, prof.plays, prof.sound_check, prof.reserve_mb = "all", "none", False, False, 0
    prof.playlists = prof.favourites = False
    prof.when_full, prof.quality = "stop", "V0"
    if ipod:
        prof.ipod_model, prof.ipod_lyrics, prof.smart_playlists, prof.allow_lossless = "MA146", False, False, True
    profiles.save(dest, prof)
    return dest


def preview(dest, free=None, lib=None):
    engine.configure(profiles.load(dest), dest, lib or library.Folder(LIB), None, jobs=1)
    room._lengths = None     # (nothing remembered between tests)
    with Free() as f:
        f.value = free
        p = engine.prepare("preview")
    if getattr(p, "ipod", None):
        p.ipod.close()
    return p


class Estimate(unittest.TestCase):
    def check_player(self, ipod, actions):
        dest = player(ipod)
        first = preview(dest).room            # (plenty of room: the first estimate, from the sizes)
        self.assertEqual(sorted({j.action for j in first.todo}), actions)
        free = int(first.free - first.available + 0.6 * first.need)   # room for 60 % of that
        p = preview(dest, free)
        what = "iPod, Apple Lossless" if ipod else "folder, MP3 V0"
        print(f"\n    [{what}] from the sizes {first.need:,} B; room for {p.room.available:,}; "
              f"estimate {p.room.need:,} B → {'fits' if p.room.fits else 'does not fit'}", file=sys.stderr)
        self.assertTrue(p.room.lengths_read)
        self.assertTrue(p.room.fits, p.notes)
        return first, p.room

    def test_folder_mp3(self):
        _first, r = self.check_player(False, ["mp3-enc"])
        self.assertTrue(3 * SECONDS * V0 <= r.need <= 3 * (SECONDS + 0.2) * V0, r.need)

    def test_ipod_alac(self):
        first, r = self.check_player(True, ["alac"])
        art = first.need - sum(room.job_bytes(j, os.path.getsize(j.src), None) for j in first.todo)
        sizes = {os.path.basename(j.src): os.path.getsize(j.src) for j in r.todo}
        expect = (SECONDS * ALAC16 * 2                              # the two 24/96 files: at most 16/44.1's
                  + int(sizes["03 - alac 16-44.m4a"] * 1.06)        # 16/44.1: a little more than itself
                  + sum(room.ART_IN_FILE for j in r.todo if j.cover))
        self.assertAlmostEqual(r.need - art, expect, delta=0.02 * expect)

    def test_jellyfin_length(self):
        # a NAS share (no ffprobe there): the length Jellyfin gives is used
        engine.configure(profiles.load(player(False)), TMP, RemoteFolder(LIB), None, jobs=1)
        size = os.path.getsize(HIRES)
        job = Job("mp3-enc", HIRES, os.path.join(TMP, "x.mp3"), "x.mp3", "Art", None)
        p = types.SimpleNamespace(todo=[job], stale=[], notes=[],
                                  jf_lists=[("List", [("/srv/music/Art/Hires/01 - alac 24-96.m4a", "t", "Art",
                                                       SECONDS)])])
        with Free() as f:
            f.value = (8 << 20) + size // 10           # forces the second estimate
            r = room.check(p)
        print(f"\n    [NAS share] {size:,} B of ALAC 24/96: estimate {r.need:,} B", file=sys.stderr)
        self.assertEqual(r.need, (SECONDS + 1) * V0)

    def test_no_length_known(self):
        # a NAS share and no length from Jellyfin: estimated from the size, as before
        engine.configure(profiles.load(player(False)), TMP, RemoteFolder(LIB), None, jobs=1)
        size = os.path.getsize(HIRES)
        job = Job("mp3-enc", HIRES, os.path.join(TMP, "x.mp3"), "x.mp3", "Art", None)
        p = types.SimpleNamespace(todo=[job], stale=[], notes=[], jf_lists=None)
        with Free() as f:
            f.value = (8 << 20) + size // 10
            r = room.check(p)
        self.assertEqual(r.need, int(size * 8 / 900_000 * V0))

    def test_wav_16_bits_to_alac(self):
        # WAV isn't compressed: from 16-bit WAV, Apple Lossless is the length at 16 bits, not the WAV + 6 %
        engine.configure(profiles.load(player(True)), TMP, RemoteFolder(LIB), None, jobs=1)
        size = SECONDS * 1_411_200 // 8
        job = Job("alac", os.path.join(LIB, "x.wav"), os.path.join(TMP, "x.m4a"), "x.m4a", "Art", None)
        self.assertEqual(room.job_bytes(job, size, (SECONDS, 44100, 16)), int(SECONDS * room.ALAC_16_KBPS * 125))
        flac = Job("alac", os.path.join(LIB, "x.flac"), os.path.join(TMP, "x.m4a"), "x.m4a", "Art", None)
        self.assertEqual(room.job_bytes(flac, size // 2, (SECONDS, 44100, 16)), int(size // 2 * 1.06))

    def test_flac_header_still_read(self):
        # (FLAC: from its header, as before; the function's name changed with the patch)
        folder = tempfile.mkdtemp(dir=TMP)
        flac = os.path.join(folder, "x.flac")
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                        f"anoisesrc=d={SECONDS}:a=0.5:r=96000", "-ac", "2", "-sample_fmt", "s32", flac], check=True)
        engine.configure(profiles.load(player(False)), TMP, RemoteFolder(folder), None, jobs=1)
        room._lengths = None
        read = getattr(room, "read_lengths", None) or room.flac_lengths
        seconds, rate, bits = read([flac])[flac]
        self.assertEqual((round(seconds, 2), rate, bits), (SECONDS, 96000, 24))


if __name__ == "__main__":
    unittest.main()
