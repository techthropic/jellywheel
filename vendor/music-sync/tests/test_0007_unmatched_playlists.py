# SPDX-License-Identifier: GPL-3.0-or-later
"""Patch 0007: a "playlists" player refuses (SyncError, "error" event,
nothing changed) when the tracks in its chosen playlists and favourites
aren't in the music library, instead of taking its music off; plus the
two small fixes (a damaged playlist_ids, and the message when only the
favourites are chosen and there are none).

    PYTHONPATH=<checkout> python3 -m unittest -v test_0007_unmatched_playlists

Same harness as test_0003_missing_playlists: temporary HOME and XDG_*, four tiny MP3s
made with ffmpeg, a fake folder player and a fake iPod (libgpod, MA146),
and a stand-in for Jellyfin (jellyfin.connect/user_id/items/get). Each
test starts from a player synced with all four tracks."""

import os
import subprocess
import sys
import tempfile
import unittest

TMP = tempfile.mkdtemp(prefix="ms0007-")
for var, sub in (("HOME", "home"), ("APPDATA", "roaming"), ("LOCALAPPDATA", "local"),
                 ("XDG_CONFIG_HOME", "config"), ("XDG_CACHE_HOME", "cache"),
                 ("XDG_DATA_HOME", "data"), ("XDG_STATE_HOME", "state"), ("XDG_RUNTIME_DIR", "run")):
    os.environ[var] = os.path.join(TMP, sub)
    os.makedirs(os.environ[var], exist_ok=True)

from musicsync import engine, jellyfin as jf, library, profile as profiles, run   # noqa: E402
from musicsync.context import C                                                    # noqa: E402
from musicsync.profile import Profile                                              # noqa: E402

print("musicsync from", os.path.dirname(engine.__file__), file=sys.stderr)

LIB = os.path.join(TMP, "lib")
TRACKS = ["A/Alb1/01 - a.mp3", "A/Alb1/02 - b.mp3", "B/Alb2/01 - c.mp3", "B/Alb2/02 - d.mp3"]
JF_ROOT = "/media/music/"
ELSEWHERE = ["/media/other/Z/W/01 - zz.mp3", "/media/other/Z/W/02 - yy.mp3", "/media/other/Y/V/01 - xx.mp3",
             "/media/other/Y/V/02 - ww.mp3"]

for rel in TRACKS:
    path = os.path.join(LIB, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=1",
                    "-metadata", f"title={os.path.basename(rel)}", "-b:a", "64k", path], check=True)

# The stand-in Jellyfin: playlist id -> (name, server paths); favourites (server paths)
EVERYTHING = {"playlists": {"id-all": ("All", [JF_ROOT + r for r in TRACKS])}, "favourites": []}
JF = dict(EVERYTHING)


def _item(path):
    return {"Path": path, "Name": os.path.basename(path), "AlbumArtist": "x", "RunTimeTicks": 10_000_000}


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


def configure(prof_kwargs, dest):
    engine.configure(Profile(**prof_kwargs), dest, library.Folder(LIB), {"urls": ["x"], "api_key": "k"}, jobs=1)


def removals(p):
    if C.ipod:
        return list(getattr(p, "removed_tracks", None) or [])
    return [f for f in p.stale if f.endswith(".mp3")]


def listing(dest):
    return sorted(os.path.relpath(os.path.join(r, f), dest) for r, _d, fs in os.walk(dest) for f in fs)


class Cases:
    kind = None

    def setUp(self):
        JF.clear()
        JF.update(EVERYTHING)
        C.skip_override = None
        self.dest = tempfile.mkdtemp(prefix=f"{self.kind}-", dir=TMP)
        self.base = dict(id=os.path.basename(self.dest), name="Test " + self.kind, scope="playlists", plays=False,
                         sound_check=False, art="none", when_full="stop", favourites=False,
                         playlist_ids=["id-all"])
        if self.kind == "ipod":
            self.base.update(ipod=True, ipod_model="MA146", ipod_lyrics=False, smart_playlists=False)
        configure(self.base, self.dest)
        events = []
        self.assertEqual(run.sync("sync", events.append), 0, [e for e in events if e["event"] == "error"])
        p = self.prepare("preview")
        self.assertEqual(p.stats["uptodate"], 4)
        self.close(p)

    def tearDown(self):
        C.skip_override = None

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
                self.fail(f"no SyncError; the plan takes {len(gone)} of 4 track(s) off the player")
        configure(dict(self.base, **opts), self.dest)
        before = listing(self.dest)
        events = []
        self.assertEqual(run.sync("sync", events.append), 2)
        self.assertEqual([e["event"] for e in events], ["phase", "error"])
        self.assertEqual(listing(self.dest), before)

    def assert_planned(self, removed, **opts):
        p = self.prepare("preview", **opts)
        gone = removals(p)
        self.close(p)
        self.assertEqual(len(gone), removed, gone)

    # None of the playlist's tracks is in the library (vaciar.py's case)
    def test_none_found(self):
        JF["playlists"]["id-moved"] = ("Moved", ELSEWHERE[:2])
        self.assert_refused(["None of the 2 track(s)", ELSEWHERE[0], "check the music folder",
                             "nothing was changed"], playlist_ids=["id-moved"])

    def test_none_found_favourites_only(self):
        JF["favourites"] = ELSEWHERE
        self.assert_refused(["None of the 4 track(s)"], playlist_ids=[], favourites=True)

    # 1 of 3 found (< half) and 3 of the 4 tracks on the player would come off (> half)
    def test_few_found_and_most_removed(self):
        JF["playlists"]["id-mixed"] = ("Mixed", [JF_ROOT + TRACKS[0]] + ELSEWHERE[:2])
        self.assert_refused(["Only 1 of the 3 track(s)", "take 3 of the 4 track(s)", ELSEWHERE[0]],
                            playlist_ids=["id-mixed"])

    # 3 of 7 found (< half), but only 1 of 4 comes off: planned as before
    def test_few_found_few_removed(self):
        JF["playlists"]["id-mixed"] = ("Mixed", [JF_ROOT + r for r in TRACKS[:3]] + ELSEWHERE)
        self.assert_planned(1, playlist_ids=["id-mixed"])

    # all found, 3 of 4 come off (another playlist chosen): planned as before
    def test_all_found_most_removed(self):
        JF["playlists"]["id-one"] = ("One", [JF_ROOT + TRACKS[0]])
        self.assert_planned(3, playlist_ids=["id-one"])

    # tracks on the skip list are in the library: taking them off is what was asked
    def test_skipped_count_as_found(self):
        C.skip_override = ["A/*", "B/*"]
        self.assert_planned(4)

    # only the favourites chosen, and there are none: say so
    def test_favourites_only_and_empty(self):
        self.assert_refused(["Only the favourites are chosen", "no favourites", "nothing was changed"],
                            playlist_ids=[], favourites=True)
        try:
            self.prepare("preview", playlist_ids=[], favourites=True)
        except engine.SyncError as e:
            self.assertNotIn("Nothing is chosen", str(e))

    # a damaged playlist_ids is "none chosen" (refused), not "every playlist"
    def test_damaged_playlist_ids(self):
        prof = profiles.from_dict(dict(self.base, playlist_ids="id-all"))
        self.assertEqual(prof.playlist_ids, [])
        self.assertEqual(profiles.from_dict(dict(self.base, playlist_ids=None)).playlist_ids, None)
        self.assertEqual(profiles.from_dict(dict(self.base, playlist_ids=[1, "b"])).playlist_ids, ["1", "b"])
        self.assert_refused(["Nothing is chosen"], **dict(profiles.to_dict(prof), id=self.base["id"]))


class FolderPlayer(Cases, unittest.TestCase):
    kind = "folder"


class Ipod(Cases, unittest.TestCase):
    kind = "ipod"


if __name__ == "__main__":
    unittest.main()
