# SPDX-License-Identifier: GPL-3.0-or-later
"""Patch 0009: a profile on a player that has no id is given one that stays
the same: it's worked out from the player (the same on every read, without
writing anything), and a sync saves it in the profile on the player before
it changes anything else there. The sync's stage folder and lock (both
named by the id) and its "is it still the same player" check
(engine.player_gone) follow it.

    PYTHONPATH=<checkout> python3 -m unittest -v test_0009_persist_profile_id

Everything happens in temporary folders (HOME and XDG_* point there): fake
players are plain folders with a .musicsync/profile.json written by hand,
and the library is two tiny MP3s made with ffmpeg."""

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

TMP = tempfile.mkdtemp(prefix="ms0009-")
for var, sub in (("HOME", "home"), ("APPDATA", "roaming"), ("LOCALAPPDATA", "local"),
                 ("XDG_CONFIG_HOME", "config"), ("XDG_CACHE_HOME", "cache"),
                 ("XDG_DATA_HOME", "data"), ("XDG_STATE_HOME", "state"), ("XDG_RUNTIME_DIR", "run")):
    os.environ[var] = os.path.join(TMP, sub)
    os.makedirs(os.environ[var], exist_ok=True)

from musicsync import devices, engine, library, profile as profiles, run, system   # noqa: E402
from musicsync.context import C, HANGUP, STOP                                     # noqa: E402

print("musicsync from", os.path.dirname(engine.__file__), file=sys.stderr)

# A profile as a person (or another program) might write it: no id, and a key
# Music Sync doesn't know, which must stay
PROFILE = {"name": "Hand-made", "scope": "all", "music_dir": "Music", "art": "none", "plays": False,
           "playlists": False, "favourites": False, "reserve_mb": 0, "someone_elses_key": [1, 2]}
LIB = os.path.join(TMP, "lib")
for rel in ("A/Alb/01 - a.mp3", "A/Alb/02 - b.mp3"):
    path = os.path.join(LIB, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=1",
                    "-metadata", f"title={rel[-8:-4]}", "-metadata", "artist=A", "-metadata", "album=Alb",
                    "-b:a", "64k", path], check=True)


def player(profile=PROFILE):
    dest = tempfile.mkdtemp(prefix="player-", dir=TMP)
    folder = os.path.join(dest, ".musicsync")
    os.makedirs(folder)
    with open(os.path.join(folder, "profile.json"), "w", encoding="utf-8") as f:
        json.dump(profile, f)
    return dest


def on_disk(dest):
    with open(profiles.profile_path(dest), encoding="utf-8") as f:
        return json.load(f)


def write_profile(dest, data):
    """Another program saving the profile."""
    system.write_atomic(profiles.profile_path(dest), json.dumps(data).encode())


def snapshot(folder):
    """{path: (sha1, mtime)} of everything under a folder."""
    out = {}
    for root, dirs, files in os.walk(folder):
        for name in files + dirs:
            full = os.path.join(root, name)
            st = os.lstat(full)
            digest = ""
            if os.path.isfile(full):
                with open(full, "rb") as f:
                    digest = hashlib.sha1(f.read()).hexdigest()
            out[os.path.relpath(full, folder)] = (digest, st.st_mtime_ns)
    return out


def read_only(dest):
    """Make the player's profile folder read-only (as a drive mounted read-only)."""
    folder = os.path.join(dest, ".musicsync")
    os.chmod(os.path.join(folder, "profile.json"), 0o444)
    os.chmod(folder, 0o555)


def writable(dest):
    folder = os.path.join(dest, ".musicsync")
    os.chmod(folder, 0o755)
    os.chmod(os.path.join(folder, "profile.json"), 0o644)


def configure(dest):
    engine.configure(profiles.load(dest), dest, library.Folder(LIB), None, jobs=1)


def sync(dest, mode="sync"):
    configure(dest)
    events = []
    code = run.sync(mode, events.append)
    shown = [(e["event"], e.get("phase") or e.get("message")) for e in events
             if e["event"] in ("phase", "error", "summary")]
    print(f"\n    {mode}: code {code}: {shown}", file=sys.stderr)
    return code, events


class ProfileId(unittest.TestCase):
    def test_reading_writes_nothing(self):
        dest = player()
        before = snapshot(dest)
        first, second = profiles.load(dest), profiles.load(dest)
        with mock.patch.object(system, "list_volumes", return_value=[system.Volume("/dev/x", mountpoint=dest)]):
            found = devices.find_players()
        print(f"\n    two reads: {first.id} / {second.id}; listed: {[p.profile.id for p in found]}",
              file=sys.stderr)
        self.assertTrue(first.id)
        self.assertEqual(first.id, second.id)
        self.assertEqual([p.profile.id for p in found], [first.id])
        self.assertEqual(first.id, profiles.player_id_for(dest))
        self.assertEqual(snapshot(dest), before, "reading the profile changed the player")

    def test_an_id_already_there_is_kept(self):
        dest = player(dict(PROFILE, id="abc123"))
        before = snapshot(dest)
        self.assertEqual(profiles.load(dest).id, "abc123")
        self.assertEqual(profiles.keep_id(dest, "other"), "abc123")
        self.assertEqual(snapshot(dest), before)

    def test_change_saved_meanwhile_stays(self):
        # read (no id), another program saves a change, then the id is saved
        dest = player()
        prof = profiles.load(dest)
        write_profile(dest, dict(PROFILE, name="Renamed meanwhile"))
        self.assertEqual(profiles.keep_id(dest, prof.id), prof.id)
        saved = on_disk(dest)
        self.assertEqual(saved, dict(PROFILE, name="Renamed meanwhile", id=prof.id))

    def test_id_saved_meanwhile_stays(self):
        dest = player()
        prof = profiles.load(dest)
        write_profile(dest, dict(PROFILE, id="theirs"))
        before = snapshot(dest)
        self.assertEqual(profiles.keep_id(dest, prof.id), "theirs")
        self.assertEqual(snapshot(dest), before, "the file was written again")

    @unittest.skipIf(not hasattr(os, "geteuid") or os.geteuid() == 0,
                     "Windows, and root, can write to read-only folders")
    def test_read_only_player(self):
        dest, other = player(), player()
        read_only(dest)
        read_only(other)
        try:
            ids = {profiles.load(dest).id for _ in range(3)}
            print(f"\n    read-only, three reads: {ids}", file=sys.stderr)
            self.assertEqual(len(ids), 1)
            self.assertEqual(profiles.keep_id(dest, next(iter(ids))), next(iter(ids)))   # (can't be saved)
            self.assertNotIn("id", on_disk(dest))
            self.assertEqual(profiles.load(dest).id, next(iter(ids)))
            # another read-only player gets another id
            self.assertNotEqual(profiles.load(other).id, ids.pop())
        finally:
            writable(dest)
            writable(other)

    def test_follows_the_filesystem_not_the_mount_point(self):
        # a drive mounted at another path keeps its id; another drive gets another one
        a, b = player(), player()
        with mock.patch("os.path.ismount", return_value=True), \
                mock.patch.object(system, "filesystem_uuid", return_value="ABCD-1234"):
            self.assertEqual(profiles.player_id_for(a), profiles.player_id_for(b))
        with mock.patch("os.path.ismount", return_value=True), \
                mock.patch.object(system, "filesystem_uuid", side_effect=lambda p: p):
            self.assertNotEqual(profiles.player_id_for(a), profiles.player_id_for(b))


class Sync(unittest.TestCase):
    def setUp(self):
        STOP.clear()
        HANGUP.clear()

    def test_preview_writes_nothing_and_sync_saves_the_id(self):
        dest = player()
        before = snapshot(dest)
        code, _events = sync(dest, "preview")
        self.assertEqual(code, 0)
        self.assertEqual(snapshot(dest), before, "the preview changed the player")
        code, events = sync(dest)
        self.assertEqual(code, 0, [e for e in events if e["event"] == "error"])
        saved = on_disk(dest)
        self.assertEqual(saved.get("id"), C.prof.id)
        self.assertEqual(saved.get("id"), profiles.player_id_for(dest))
        self.assertEqual({k: v for k, v in saved.items() if k != "id"}, PROFILE)
        self.assertEqual(len(os.listdir(os.path.join(dest, "Music", "A", "Alb"))), 2)
        self.assertFalse(engine.player_gone())
        self.assertEqual(profiles.load(dest).id, saved["id"])

    def test_sync_keeps_a_change_saved_meanwhile(self):
        # the profile is read when the sync starts; another program saves a change
        # before the sync saves the id: the change stays
        dest = player()
        configure(dest)
        write_profile(dest, dict(PROFILE, name="Renamed meanwhile"))
        events = []
        self.assertEqual(run.sync("sync", events.append), 0, [e for e in events if e["event"] == "error"])
        self.assertEqual(on_disk(dest), dict(PROFILE, name="Renamed meanwhile", id=C.prof.id))

    def test_sync_stops_if_another_id_was_saved_meanwhile(self):
        dest = player()
        configure(dest)
        write_profile(dest, dict(PROFILE, id="another-player"))
        events = []
        self.assertNotEqual(run.sync("sync", events.append), 0)
        self.assertFalse(os.path.exists(os.path.join(dest, "Music")), "it wrote to another player")
        self.assertEqual(on_disk(dest).get("id"), "another-player")

    def test_stage_folder_and_lock(self):
        dest = player()
        configure(dest)
        stage, lock = C.stage, C.lock
        configure(dest)
        print(f"\n    stage folders: {os.path.basename(stage)} / {os.path.basename(C.stage)}", file=sys.stderr)
        self.assertEqual(C.stage, stage)
        # a second sync of the same player is refused while the first holds its lock
        self.assertTrue(lock.acquire())
        try:
            self.assertFalse(C.lock.acquire())
        finally:
            lock.release()
        self.assertFalse(engine.player_gone())

    def test_player_check_when_the_id_is_saved(self):
        dest = player()
        configure(dest)
        self.assertIsNone(C.dest_id)
        self.assertFalse(engine.player_gone())
        # the sync's own id saved in the profile: still this player
        profiles.keep_id(dest, C.prof.id)
        self.assertEqual(on_disk(dest).get("id"), C.prof.id)
        self.assertFalse(engine.player_gone())
        # another id there: another player
        write_profile(dest, dict(PROFILE, id="other"))
        self.assertTrue(engine.player_gone())


if __name__ == "__main__":
    unittest.main()
