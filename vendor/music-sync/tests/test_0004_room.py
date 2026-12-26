# SPDX-License-Identifier: GPL-3.0-or-later
"""Patch 0004: room.job_bytes for lossy files converted to MP3.

    PYTHONPATH=<checkout> python3 -m unittest -v test_0004_room

Real (short) AAC, Apple Lossless, Opus and FLAC files are made with ffmpeg
in a temporary folder, so media.m4a_codec tells AAC from ALAC as in a sync;
job_bytes is then given the size each file would have at 4 minutes. What
an MP3 V0 of 4 minutes really takes is about 240 s × 260 kbps = 7.8 MB."""

import os
import subprocess
import sys
import tempfile
import unittest

TMP = tempfile.mkdtemp(prefix="ms0004-")
for var, sub in (("HOME", "home"), ("APPDATA", "roaming"), ("LOCALAPPDATA", "local"),
                 ("XDG_CONFIG_HOME", "config"), ("XDG_CACHE_HOME", "cache"),
                 ("XDG_DATA_HOME", "data"), ("XDG_RUNTIME_DIR", "run")):
    os.environ[var] = os.path.join(TMP, sub)
    os.makedirs(os.environ[var], exist_ok=True)

from musicsync import engine, library, room            # noqa: E402
from musicsync.profile import Profile                  # noqa: E402
from musicsync.runner import Job                       # noqa: E402

print("musicsync from", os.path.dirname(engine.__file__), file=sys.stderr)

LIB = os.path.join(TMP, "lib")
os.makedirs(LIB)
SECONDS = 240
V0 = SECONDS * 260 * 125          # 7,800,000 bytes
# name: (ffmpeg codec options, size of 4 minutes, (seconds, rate, bits) if read)
FILES = {
    "aac256.m4a": (["-c:a", "aac", "-b:a", "256k"], 256_000 * SECONDS // 8, None),
    "opus128.opus": (["-c:a", "libopus", "-b:a", "128k"], 128_000 * SECONDS // 8, None),
    "alac.m4a": (["-c:a", "alac"], 850_000 * SECONDS // 8, None),
    "cd.flac": (["-c:a", "flac"], 850_000 * SECONDS // 8, None),
    "cd-read.flac": (["-c:a", "flac"], 850_000 * SECONDS // 8, (SECONDS, 44100, 16)),
}
for name, (opts, _, _) in FILES.items():
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    "sine=frequency=440:duration=1", "-ac", "2", *opts, os.path.join(LIB, name)], check=True)

engine.configure(Profile(id="t", quality="V0", art="none", keep_lossy=False), os.path.join(TMP, "player"),
                 library.Folder(LIB))


def estimate(name):
    _, size, info = FILES[name]
    job = Job("mp3-enc", os.path.join(LIB, name), "x.mp3", name, "", None)
    return room.job_bytes(job, size, info)


class JobBytes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        print(f"\n  {'file (4 min)':<14} {'library size':>13} {'estimate':>11}  vs real MP3 V0 {V0:,}",
              file=sys.stderr)
        for name, (_, size, info) in FILES.items():
            got = estimate(name)
            print(f"  {name:<14} {size:>13,} {got:>11,}  {got / V0:5.2f}×"
                  + ("  (length read from the header)" if info else ""), file=sys.stderr)

    def assert_near_v0(self, name, low=0.97, high=1.05):
        got = estimate(name)
        self.assertTrue(low * V0 <= got <= high * V0, f"{name}: {got:,} for a real {V0:,}")

    def test_aac_256(self):
        self.assert_near_v0("aac256.m4a")

    def test_opus_128(self):
        self.assert_near_v0("opus128.opus")

    def test_alac_unchanged(self):
        # 850 kbps at the typical 900: a little short, as before the patch
        self.assertEqual(estimate("alac.m4a"), int(850_000 * SECONDS / 900_000 * 260 * 125))

    def test_flac_unchanged(self):
        self.assertEqual(estimate("cd.flac"), int(850_000 * SECONDS / 900_000 * 260 * 125))
        self.assertEqual(estimate("cd-read.flac"), V0)


if __name__ == "__main__":
    unittest.main()
