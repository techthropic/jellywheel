# SPDX-License-Identifier: GPL-3.0-or-later
"""Patch 0006: system.write_atomic gives each write a temporary file of its
own, so two processes writing the same file (settings, a cache) don't
collide, and a reader never sees a half-written file.

    PYTHONPATH=<checkout> python3 -m unittest -v test_0006_temp_files

Two writer processes and a reader run at once on one JSON file in a
temporary folder."""

import json
import os
import stat
import subprocess
import sys
import tempfile
import time
import unittest

TMP = tempfile.mkdtemp(prefix="ms0006-")
for var, sub in (("HOME", "home"), ("APPDATA", "roaming"), ("LOCALAPPDATA", "local"),
                 ("XDG_CONFIG_HOME", "config"), ("XDG_CACHE_HOME", "cache"),
                 ("XDG_DATA_HOME", "data"), ("XDG_STATE_HOME", "state"), ("XDG_RUNTIME_DIR", "run")):
    os.environ[var] = os.path.join(TMP, sub)
    os.makedirs(os.environ[var], exist_ok=True)

from musicsync import engine, system   # noqa: E402

print("musicsync from", os.path.dirname(system.__file__), file=sys.stderr)

WRITER = """
import json, sys
from musicsync import system
path, who, n = sys.argv[1], sys.argv[2], int(sys.argv[3])
data = json.dumps({"who": who, "fill": "x" * 20000}).encode()
failed = 0
for _ in range(n):
    try:
        system.write_atomic(path, data)
    except OSError:
        failed += 1
print(failed)
"""

READER = """
import json, sys, time
path, stop = sys.argv[1], sys.argv[2]
import os
from musicsync import system
bad = reads = 0
while not os.path.exists(stop):
    try:
        b = system.read_text(path)
    except FileNotFoundError:
        continue
    reads += 1
    try:
        json.loads(b)
    except ValueError:
        bad += 1
print(reads, bad)
"""


class WriteAtomic(unittest.TestCase):
    def test_two_writers_and_a_reader(self):
        folder = tempfile.mkdtemp(dir=TMP)
        path = os.path.join(folder, "settings.json")
        stop = os.path.join(TMP, "stop-reader")
        system.write_atomic(path, b"{}")
        env = dict(os.environ, PYTHONPATH=os.path.dirname(os.path.dirname(system.__file__)))
        reader = subprocess.Popen([sys.executable, "-c", READER, path, stop], stdout=subprocess.PIPE, text=True,
                                  env=env)
        writers = [subprocess.Popen([sys.executable, "-c", WRITER, path, who, "1500"], stdout=subprocess.PIPE,
                                    text=True, env=env) for who in ("a", "b")]
        failed = [int(w.communicate(timeout=300)[0].strip() or -1) for w in writers]
        open(stop, "w").close()
        reads, bad = map(int, reader.communicate(timeout=60)[0].split())
        os.remove(stop)
        left = [n for n in os.listdir(folder) if n != "settings.json"]
        print(f"\n    writers' exceptions: {failed}; reader: {reads} reads, {bad} damaged JSON; "
              f"left in the folder: {left}", file=sys.stderr)
        self.assertGreater(reads, 0)
        self.assertEqual(failed, [0, 0])
        self.assertEqual(bad, 0)
        self.assertEqual(left, [])
        with open(path, "rb") as f:
            self.assertIn(json.loads(f.read())["who"], ("a", "b"))

    def test_modes(self):
        folder = tempfile.mkdtemp(dir=TMP)
        umask = os.umask(0o022)
        os.umask(umask)
        system.write_atomic(os.path.join(folder, "plain"), b"x")
        system.write_atomic(os.path.join(folder, "secret"), b"x", private=True)
        if os.name == "posix":   # (Windows has no such modes: the user's folder is what's private there)
            self.assertEqual(stat.S_IMODE(os.stat(os.path.join(folder, "plain")).st_mode), 0o644 & ~umask)
            self.assertEqual(stat.S_IMODE(os.stat(os.path.join(folder, "secret")).st_mode), 0o600)
        self.assertEqual(sorted(os.listdir(folder)), ["plain", "secret"])

    def test_failure_leaves_nothing(self):
        folder = tempfile.mkdtemp(dir=TMP)
        target = os.path.join(folder, "a-folder")
        os.makedirs(target)                          # (os.replace can't put a file over a folder)
        with self.assertRaises(OSError):
            system.write_atomic(target, b"x")
        self.assertEqual(os.listdir(folder), ["a-folder"])

    def test_left_on_a_player_are_cleared(self):
        # a sync cut off on a player leaves ".part-…" files; the next sync clears them
        from musicsync.context import C
        from musicsync.profile import Profile
        dest = tempfile.mkdtemp(dir=TMP)
        os.makedirs(os.path.join(dest, "A", "B"))
        fd, left = tempfile.mkstemp(prefix=".part-", dir=os.path.join(dest, "A", "B"))
        os.close(fd)
        C.prof, C.dest = Profile(id="t").effective(), dest
        engine.remove_part_files({"A/B/x.mp3"})
        self.assertFalse(os.path.exists(left))


if __name__ == "__main__":
    unittest.main()
