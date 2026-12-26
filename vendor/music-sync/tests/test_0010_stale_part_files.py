# SPDX-License-Identifier: GPL-3.0-or-later
"""Patch 0010: the ".part-…" files a sync that was cut off leaves on a player
are removed when the next sync starts changing it, only in the folders Music
Sync writes in: never at the top of the player, in folders it doesn't use,
through a symbolic link, or on another player mounted where it was.

    PYTHONPATH=<checkout> python3 -m unittest -v test_0010_stale_part_files

Everything happens in temporary folders (HOME and XDG_* point there): a
library of tiny MP3s made with ffmpeg, a fake folder player (music at its
top, music_dir "") and a fake iPod (libgpod makes its database there, model
MA146). Each test starts from a player synced with four tracks, then leaves
".part-…" files around it as a sync cut off would (and a few it must not
touch), and syncs again."""

import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import uuid

TMP = tempfile.mkdtemp(prefix="ms0010-")
for var, sub in (("HOME", "home"), ("APPDATA", "roaming"), ("LOCALAPPDATA", "local"),
                 ("XDG_CONFIG_HOME", "config"), ("XDG_CACHE_HOME", "cache"),
                 ("XDG_DATA_HOME", "data"), ("XDG_STATE_HOME", "state"), ("XDG_RUNTIME_DIR", "run")):
    os.environ[var] = os.path.join(TMP, sub)
    os.makedirs(os.environ[var], exist_ok=True)

from musicsync import engine, library, profile as profiles, run   # noqa: E402
from musicsync.context import HANGUP, STOP                          # noqa: E402

print("musicsync from", os.path.dirname(engine.__file__), file=sys.stderr)

TEMPLATE = os.path.join(TMP, "template")
TRACKS = ["A/Alb1/01 - a.mp3", "A/Alb1/02 - b.mp3", "B/Alb2/01 - c.mp3", "B/Alb2/02 - d.mp3"]

for rel in TRACKS:
    path = os.path.join(TEMPLATE, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    title = os.path.splitext(os.path.basename(rel))[0]
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=1",
                    "-metadata", f"title={title}", "-metadata", f"artist={rel.split('/')[0]}",
                    "-metadata", f"album={rel.split('/')[1]}", "-b:a", "64k", path], check=True)


def put(path, text="half"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)
    return path


def music_files(folder):
    return sorted(n for _r, _d, fs in os.walk(folder) for n in fs if n.endswith(".mp3") and not n.startswith("."))


class Cases:
    kind = None

    def setUp(self):
        STOP.clear()
        HANGUP.clear()
        self.base = tempfile.mkdtemp(prefix=f"{self.kind}-", dir=TMP)
        self.lib = os.path.join(self.base, "lib")
        shutil.copytree(TEMPLATE, self.lib)
        self.dest = os.path.join(self.base, "player")
        os.makedirs(self.dest)
        prof = profiles.new_profile("Test " + self.kind, "ipod" if self.kind == "ipod" else "plain")
        prof.scope, prof.art, prof.plays, prof.sound_check, prof.reserve_mb = "all", "none", False, False, 0
        prof.playlists = prof.favourites = False
        if self.kind == "ipod":
            prof.ipod_model, prof.ipod_lyrics, prof.smart_playlists = "MA146", False, False
        profiles.save(self.dest, prof)
        code, events = self.sync()
        self.assertEqual(code, 0, [e for e in events if e["event"] == "error"])
        self.assertEqual(len(music_files(self.dest)), 4)
        # outside the player, where symbolic links on it point
        self.outside = os.path.join(self.base, "outside")
        self.outside_part = put(os.path.join(self.outside, ".part-outside"))

    def tearDown(self):
        STOP.clear()
        HANGUP.clear()

    def configure(self):
        engine.configure(profiles.load(self.dest), self.dest, library.Folder(self.lib), None, jobs=1)

    def sync(self):
        self.configure()
        events = []
        code = run.sync("sync", events.append)
        notes = [n for e in events if e["event"] == "summary" for n in e.get("notes") or []]
        print(f"\n    [{self.kind} {getattr(self, '_testMethodName', '')}] code {code}, notes: {notes}",
              file=sys.stderr)
        return code, events

    def at(self, card):
        return os.path.join(self.dest, *card.split("/"))

    def music_folder(self):
        """A folder on the player with Music Sync's tracks in it (a card)."""
        for root, _dirs, files in os.walk(self.dest):
            if any(f.endswith(".mp3") for f in files):
                return os.path.relpath(root, self.dest).replace(os.sep, "/")
        self.fail("no music on the player")

    def leave_parts(self):
        """(cards that must go, cards that must stay)"""
        music = self.music_folder()
        gone = [f"{music}/.part-01 - a.mp3", f"{music}/.part-zz.mp3", ".musicsync/.part-old"]
        stay = [".part-x",                                  # the top of the player
                "Other/.part-x",                            # a folder Music Sync doesn't use
                ".musicsync/.part-recent"]                  # (could be another program's, saving now)
        if self.kind == "ipod":
            stay.append("iPod_Control/.part-x")             # Apple's, not the music folders
        else:
            gone += ["Podcasts/.part-x", "Podcasts/Some show/.part-2026-11-08 - Episode.mp3"]
        for card in gone + stay:
            put(self.at(card))
        old = time.time() - 2 * engine.PART_AGE if hasattr(engine, "PART_AGE") else time.time() - 7200
        os.utime(self.at(".musicsync/.part-old"), (old, old))
        # symbolic links in a folder Music Sync uses: neither followed nor removed
        try:
            os.symlink(self.outside_part, self.at(f"{music}/.part-link"))   # a ".part-" link to a file
            os.symlink(self.outside, self.at(f"{music}/linked"))            # a link to a folder
            stay.append(f"{music}/.part-link")
        except OSError:
            pass                    # (FAT32 has no links, and Windows may not allow them)
        os.makedirs(self.at(f"{music}/.part-folder"))                       # a folder named like one
        stay.append(f"{music}/.part-folder")
        return gone, stay

    def test_cut_off_sync_leftovers(self):
        gone, stay = self.leave_parts()
        code, events = self.sync()
        self.assertEqual(code, 0, [e for e in events if e["event"] == "error"])
        left = [c for c in gone if os.path.lexists(self.at(c))]
        self.assertEqual(left, [], "half-written files left on the player")
        for card in stay:
            self.assertTrue(os.path.lexists(self.at(card)), f"{card} was removed")
        self.assertTrue(os.path.exists(self.outside_part), "a symbolic link was followed")
        self.assertEqual(len(music_files(self.dest)), 4)
        notes = " ".join(n[1] if isinstance(n, (list, tuple)) else str(n)
                         for e in events if e["event"] == "summary" for n in e.get("notes") or [])
        self.assertIn("half-written", notes)

    def test_not_on_another_player(self):
        # another drive mounted where the player was: nothing removed from it
        gone, stay = self.leave_parts()
        self.configure()
        other = os.path.join(self.base, "other")
        shutil.copytree(self.dest, other, symlinks=True)
        prof = profiles.load(other)
        prof.id = uuid.uuid4().hex
        profiles.save(other, prof)
        os.rename(self.dest, os.path.join(self.base, "unplugged"))
        os.rename(other, self.dest)
        self.assertTrue(engine.player_gone())
        engine.remove_part_files({c for c in gone if "/" in c})
        left = [c for c in gone + stay if os.path.lexists(self.at(c))]
        self.assertEqual(sorted(left), sorted(gone + stay))


class FolderPlayer(Cases, unittest.TestCase):
    kind = "folder"


class Ipod(Cases, unittest.TestCase):
    kind = "ipod"


if __name__ == "__main__":
    unittest.main()
