# SPDX-License-Identifier: GPL-3.0-or-later
"""Patch 0005: a sync stopped (or hung up) while the library is scanned
changes nothing, and a sync never writes to another drive mounted where
its player was.

    PYTHONPATH=<checkout> python3 -m unittest -v test_0005_stop_and_player

Everything happens in temporary folders (HOME and XDG_* point there): a
library of tiny MP3s made with ffmpeg, a fake folder player and a fake iPod
(libgpod makes its database there, model MA146). Each test starts from a
player synced with five tracks; then one track leaves the library (the next
plan removes it) and a new one arrives (the next plan writes it).

What happens "during the scan" is done from engine.walk_library (the scan
itself); what happens "while writing" is done right after apply_changes."""

import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import uuid

TMP = tempfile.mkdtemp(prefix="ms0005-")
for var, sub in (("HOME", "home"), ("APPDATA", "roaming"), ("LOCALAPPDATA", "local"),
                 ("XDG_CONFIG_HOME", "config"), ("XDG_CACHE_HOME", "cache"),
                 ("XDG_DATA_HOME", "data"), ("XDG_STATE_HOME", "state"), ("XDG_RUNTIME_DIR", "run")):
    os.environ[var] = os.path.join(TMP, sub)
    os.makedirs(os.environ[var], exist_ok=True)

from musicsync import engine, library, profile as profiles, run   # noqa: E402
from musicsync.context import HANGUP, STOP                          # noqa: E402

print("musicsync from", os.path.dirname(engine.__file__), file=sys.stderr)

TEMPLATE = os.path.join(TMP, "template")
TRACKS = ["A/Alb1/01 - a.mp3", "A/Alb1/02 - b.mp3", "B/Alb2/01 - c.mp3", "B/Alb2/02 - d.mp3",
          "Z/Old/01 - old.mp3", "N/New/01 - new.mp3"]
OLD, NEW = TRACKS[4], TRACKS[5]

for rel in TRACKS:
    path = os.path.join(TEMPLATE, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    title = os.path.splitext(os.path.basename(rel))[0]
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=1",
                    "-metadata", f"title={title}", "-metadata", f"artist={rel.split('/')[0]}",
                    "-metadata", f"album={rel.split('/')[1]}", "-b:a", "64k", path], check=True)


def snapshot(folder):
    """{path: sha1} of every file under a folder."""
    out = {}
    for root, _dirs, files in os.walk(folder):
        for name in files:
            full = os.path.join(root, name)
            with open(full, "rb") as f:
                out[os.path.relpath(full, folder)] = hashlib.sha1(f.read()).hexdigest()
    return out


def music_files(folder):
    """The audio files on a player (by name, not path: an iPod renames them)."""
    return sorted(n for _r, _d, fs in os.walk(folder) for n in fs if n.endswith(".mp3"))


class Cases:
    kind = None

    def setUp(self):
        STOP.clear()
        HANGUP.clear()
        self.real_walk, self.real_apply = engine.walk_library, engine.apply_changes
        base = tempfile.mkdtemp(prefix=f"{self.kind}-", dir=TMP)
        self.lib = os.path.join(base, "lib")
        shutil.copytree(TEMPLATE, self.lib)
        shutil.rmtree(os.path.join(self.lib, "N"))           # (the new track arrives later)
        self.dest = os.path.join(base, "player")
        os.makedirs(self.dest)
        prof = profiles.new_profile("Test " + self.kind, "ipod" if self.kind == "ipod" else "plain")
        prof.scope, prof.art, prof.plays, prof.sound_check, prof.reserve_mb = "all", "none", False, False, 0
        prof.playlists = prof.favourites = False
        if self.kind == "ipod":
            prof.ipod_model, prof.ipod_lyrics, prof.smart_playlists = "MA146", False, False
        profiles.save(self.dest, prof)
        events = []
        self.configure()
        self.assertEqual(run.sync("sync", events.append), 0, [e for e in events if e["event"] == "error"])
        self.assertEqual(len(music_files(self.dest)), 5)
        shutil.rmtree(os.path.join(self.lib, "Z"))           # leaves the library: the next plan removes it
        shutil.copytree(os.path.join(TEMPLATE, "N"), os.path.join(self.lib, "N"))   # and writes this one
        self.base = base

    def tearDown(self):
        engine.walk_library, engine.apply_changes = self.real_walk, self.real_apply
        STOP.clear()
        HANGUP.clear()

    def configure(self):
        engine.configure(profiles.load(self.dest), self.dest, library.Folder(self.lib), None, jobs=1)

    def sync(self, mode="sync"):
        self.configure()
        events = []
        code = run.sync(mode, events.append)
        shown = [(e["event"], e.get("phase") or e.get("message")) for e in events
                 if e["event"] in ("phase", "error", "plan", "preview", "summary")]
        print(f"\n    [{self.kind} {self._testMethodName}] code {code}: {shown}", file=sys.stderr)
        return code, events

    # -- stop or hang-up while the library is scanned

    def stop_during_scan(self, hangup):
        real = self.real_walk

        def walk():
            if hangup:
                HANGUP.set()
            STOP.set()
            yield from real()
        engine.walk_library = walk
        before = snapshot(self.dest)
        code, events = self.sync()
        self.assertEqual(snapshot(self.dest), before, "the player was changed")
        self.assertEqual(code, 1)
        self.assertIn(("phase", "stopped"), [(e["event"], e.get("phase")) for e in events])
        self.assertNotIn("plan", [e["event"] for e in events])

    def test_stop_during_scan(self):
        self.stop_during_scan(hangup=False)

    def test_hangup_during_scan(self):
        self.stop_during_scan(hangup=True)

    def test_preview_stopped(self):
        real = self.real_walk

        def walk():
            STOP.set()
            yield from real()
        engine.walk_library = walk
        before = snapshot(self.dest)
        code, events = self.sync("preview")
        self.assertEqual(code, 1)
        self.assertNotIn("preview", [e["event"] for e in events])
        self.assertEqual(snapshot(self.dest), before)

    # -- another drive mounted where the player was

    def other_player(self, same_id=False):
        """Another player like this one (same music), with its own profile
        id unless same_id: returns its folder (not mounted yet)."""
        other = os.path.join(self.base, "other")
        shutil.copytree(self.dest, other, symlinks=True)
        if not same_id:
            prof = profiles.load(other)
            prof.id = uuid.uuid4().hex
            profiles.save(other, prof)
        return other

    def swap(self, other):
        os.rename(self.dest, os.path.join(self.base, "unplugged"))   # this player goes…
        os.rename(other, self.dest)                                   # …and the other is mounted there

    def test_other_player_during_scan(self):
        other = self.other_player()
        before = snapshot(other)
        real = self.real_walk

        def walk():
            self.swap(other)
            yield from real()
        engine.walk_library = walk
        code, events = self.sync()
        self.assertEqual(snapshot(self.dest), before, "the other player was changed")
        self.assertNotEqual(code, 0)
        self.assertNotIn("plan", [e["event"] for e in events])
        errors = " ".join(e["message"] for e in events if e["event"] == "error")
        self.assertIn("another drive", errors)

    def test_other_player_while_writing(self):
        # (an exact copy, profile id and all: the mount point's folder tells them apart. Not on Windows, where FAT's
        # file numbers are made up: there it's the drive's serial number, which two folders share, or the id)
        other = self.other_player(same_id=os.name != "nt")
        before = snapshot(other)
        real = self.real_apply

        def apply(p):
            real(p)
            self.swap(other)
        engine.apply_changes = apply
        code, events = self.sync()
        self.assertEqual(snapshot(self.dest), before, "the other player was changed")
        self.assertEqual(code, 1)
        summary = [e for e in events if e["event"] == "summary"]
        self.assertEqual(summary[0]["phase"], "stopped")


class FolderPlayer(Cases, unittest.TestCase):
    kind = "folder"


class Ipod(Cases, unittest.TestCase):
    kind = "ipod"


if __name__ == "__main__":
    unittest.main()
