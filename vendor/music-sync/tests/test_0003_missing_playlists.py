# SPDX-License-Identifier: GPL-3.0-or-later
"""Patch 0003: a sync or preview refuses (SyncError, "error" event) when
playlists chosen in playlist_ids are gone from Jellyfin, or when the choice
is empty, instead of planning to take every track off the player.

Run with the music-sync checkout to test on PYTHONPATH:
    PYTHONPATH=<checkout> python3 -m unittest -v test_0003_missing_playlists

Everything happens in temporary folders (HOME and XDG_* point there): a
fake library of tiny MP3s, a fake folder player, a fake iPod (libgpod
makes its database in the temporary folder) and a stand-in for Jellyfin
(musicsync.jellyfin.connect/user_id/items/get are replaced)."""

import os
import subprocess
import sys
import tempfile
import unittest

TMP = tempfile.mkdtemp(prefix="ms0003-")
for var, sub in (("HOME", "home"), ("APPDATA", "roaming"), ("LOCALAPPDATA", "local"),
                 ("XDG_CONFIG_HOME", "config"), ("XDG_CACHE_HOME", "cache"),
                 ("XDG_DATA_HOME", "data"), ("XDG_RUNTIME_DIR", "run")):
    os.environ[var] = os.path.join(TMP, sub)
    os.makedirs(os.environ[var], exist_ok=True)

from musicsync import engine, jellyfin as jf, library, run   # noqa: E402
from musicsync.context import C                                  # noqa: E402
from musicsync.profile import Profile                            # noqa: E402

print("musicsync from", os.path.dirname(engine.__file__), file=sys.stderr)

LIB = os.path.join(TMP, "lib")
TRACKS = ["A/Alb1/01 - a.mp3", "A/Alb1/02 - b.mp3", "B/Alb2/01 - c.mp3", "B/Alb2/02 - d.mp3"]
JF_ROOT = "/media/music/"


def make_library():
    for rel in TRACKS:
        path = os.path.join(LIB, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        title = os.path.splitext(os.path.basename(rel))[0]
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                        "sine=frequency=440:duration=1", "-metadata", f"title={title}",
                        "-metadata", f"artist={rel.split('/')[0]}", "-metadata",
                        f"album={rel.split('/')[1]}", "-b:a", "64k", path], check=True)


make_library()

# The stand-in Jellyfin: playlist id -> (name, library paths); favourites
JF = {"playlists": {"id-one": ("One", TRACKS[:2]), "id-two": ("Two", TRACKS[2:3]),
                    "id-empty": ("Empty", [])},
      "favourites": TRACKS[3:]}


def _item(rel):
    return {"Path": JF_ROOT + rel, "Name": os.path.basename(rel), "AlbumArtist": rel.split("/")[0],
            "RunTimeTicks": 10_000_000}


def fake_items(cfg, uid, **q):
    if q.get("IncludeItemTypes") == "Playlist":
        return [{"Id": i, "Name": n} for i, (n, _) in JF["playlists"].items()]
    if q.get("Filters") == "IsFavorite":
        return [_item(r) for r in JF["favourites"]]
    raise AssertionError(f"unexpected Jellyfin query {q}")


def fake_get(cfg, path, **q):
    if path.startswith("/Playlists/") and path.endswith("/Items"):
        return {"Items": [_item(r) for r in JF["playlists"][path.split("/")[2]][1]]}
    raise AssertionError(f"unexpected Jellyfin request {path}")


jf.connect = lambda cfg, timeout=4: {"url": "http://jellyfin.invalid", "user": "me"}
jf.user_id = lambda cfg: "uid"
jf.items = fake_items
jf.get = fake_get


def setup_player(kind, **opts):
    """A fresh fake player (folder or iPod) holding all four tracks, synced
    with playlist_ids=None (every playlist and favourites)."""
    dest = tempfile.mkdtemp(prefix=f"{kind}-", dir=TMP)
    base = dict(id=os.path.basename(dest), name="Test " + kind, scope="playlists", plays=False,
                sound_check=False, art="none", when_full="stop")
    if kind == "ipod":
        base.update(ipod=True, ipod_model="MA146", ipod_lyrics=False, smart_playlists=False)
    configure(dict(base, playlist_ids=None), dest)
    events = []
    code = run.sync("sync", events.append)
    assert code == 0, [e for e in events if e.get("event") == "error"]
    return base, dest


def configure(prof_kwargs, dest):
    engine.configure(Profile(**prof_kwargs), dest, library.Folder(LIB), {"urls": ["x"], "api_key": "k"},
                     jobs=1)


def removals(p):
    """The tracks a plan would take off the player (not its playlists)."""
    if C.ipod:
        return list(getattr(p, "removed_tracks", None) or [])
    return [f for f in p.stale if f.endswith(".mp3")]


class Cases:
    kind = None

    def setUp(self):
        self.base, self.dest = setup_player(self.kind)   # (a fresh one each time)

    def prepare(self, mode, **opts):
        configure(dict(self.base, **opts), self.dest)
        return engine.prepare(mode)

    def close(self, p):
        if C.ipod and getattr(p, "ipod", None):
            p.ipod.close()

    def assert_refused(self, words, **opts):
        for mode in ("preview", "sync"):
            with self.subTest(mode=mode):
                try:
                    p = self.prepare(mode, **opts)
                except engine.SyncError as e:
                    for w in words:
                        self.assertIn(w, str(e))
                    print(f"\n    [{self.kind} {mode}] SyncError: {e}", file=sys.stderr)
                    continue
                gone = removals(p)
                self.close(p)
                self.fail(f"no SyncError; the plan takes {len(gone)} track(s) off the player")
        # with --events: run.sync emits one "error" event and changes nothing
        configure(dict(self.base, **opts), self.dest)
        before = sorted(os.listdir(self.dest))
        events = []
        self.assertEqual(run.sync("sync", events.append), 2)
        self.assertEqual([e["event"] for e in events], ["phase", "error"])
        self.assertEqual(sorted(os.listdir(self.dest)), before)

    # (a) ids that aren't in Jellyfin
    def test_a_missing_ids(self):
        self.assert_refused(["2 of the 2", "id-gone-1, id-gone-2", "nothing was changed"],
                            playlist_ids=["id-gone-1", "id-gone-2"], favourites=True)

    # (b) an empty choice, without favourites
    def test_b_empty_choice(self):
        self.assert_refused(["Nothing is chosen", "nothing was changed"], playlist_ids=[], favourites=False)

    # (c) one id there, one gone
    def test_c_one_missing(self):
        self.assert_refused(["1 of the 2", "id-gone", "is no longer"],
                            playlist_ids=["id-one", "id-gone"], favourites=False)

    # (b') every chosen playlist is empty, no favourites
    def test_b2_chosen_all_empty(self):
        self.assert_refused(["are all empty"], playlist_ids=["id-empty"], favourites=False)

    # (d) valid ids: planned as before
    def test_d_valid_ids(self):
        p = self.prepare("preview", playlist_ids=["id-one"], favourites=False)
        gone = sorted(removals(p))
        self.close(p)
        self.assertEqual(len(gone), 2, gone)        # c and d come off, a and b stay
        p = self.prepare("preview", playlist_ids=["id-one", "id-empty"], favourites=True)
        gone = sorted(removals(p))
        self.close(p)
        self.assertEqual(len(gone), 1, gone)        # c comes off (an empty list chosen is fine)
        p = self.prepare("preview", playlist_ids=None)
        self.assertEqual(removals(p), [])
        self.assertEqual(p.stats["tracks"], 4)
        self.close(p)


    # whole-library players: a chosen playlist gone is refused too (its copy
    # would be taken off), but an empty choice only means no playlists
    def test_e_scope_all(self):
        self.assert_refused(["1 of the 1", "id-gone"], scope="all", playlist_ids=["id-gone"])
        p = self.prepare("preview", scope="all", playlist_ids=[], favourites=False)
        self.assertEqual((removals(p), p.stats["tracks"]), ([], 4))
        self.close(p)


class FolderPlayer(Cases, unittest.TestCase):
    kind = "folder"


class Ipod(Cases, unittest.TestCase):
    kind = "ipod"


if __name__ == "__main__":
    unittest.main()
