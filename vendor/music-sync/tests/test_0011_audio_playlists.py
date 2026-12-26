# SPDX-License-Identifier: GPL-3.0-or-later
"""Patch 0011: video playlists (MediaType "Video": films, music videos) are left
out of the playlists synced, with all playlists (playlist_ids null) and when
one is chosen by id; a chosen video playlist doesn't count as missing.

Run with the music-sync checkout to test on PYTHONPATH:
    PYTHONPATH=<checkout> python3 -m unittest -v test_0011_audio_playlists

Jellyfin is a stand-in (musicsync.jellyfin.items/get are replaced): nothing
is read from a real server and nothing is written anywhere."""

import os
import sys
import unittest
from unittest import mock

from musicsync import jellyfin as jf   # noqa: E402

print("musicsync from", os.path.dirname(jf.__file__), file=sys.stderr)

PLAYLISTS = [
    {"Id": "music", "Name": "Music", "MediaType": "Audio"},
    {"Id": "clips", "Name": "Clips", "MediaType": "Video"},
    {"Id": "old", "Name": "From an old Jellyfin"},          # no MediaType: counted as music
]
TRACKS = {"music": [{"Id": "t1", "Path": "/media/music/A/a.mp3", "Name": "a"}],
          "clips": [{"Id": "v1", "Path": "/media/videos/x.mkv", "Name": "x"}],
          "old": [{"Id": "t2", "Path": "/media/music/B/b.mp3", "Name": "b"}]}


def fake_items(cfg, uid, **query):
    if query.get("IncludeItemTypes") == "Playlist":
        return [dict(p) for p in PLAYLISTS]
    return []


def fake_get(cfg, path, **params):
    pid = path.split("/")[2]
    return {"Items": TRACKS[pid]}


class AudioPlaylists(unittest.TestCase):
    def setUp(self):
        self.patches = [mock.patch.object(jf, "items", fake_items), mock.patch.object(jf, "get", fake_get)]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def names(self, **kw):
        return [name for name, _tracks in jf.playlists({}, "u", favourites=False, **kw)]

    def test_all_playlists_leave_out_video(self):
        self.assertEqual(self.names(), ["From an old Jellyfin", "Music"])

    def test_chosen_video_playlist_is_skipped_not_missing(self):
        self.assertEqual(self.names(only={"clips", "music"}), ["Music"])

    def test_missing_still_raised(self):
        with self.assertRaises(jf.MissingPlaylists):
            self.names(only={"gone"})

    def test_is_music_playlist(self):
        self.assertTrue(jf.is_music_playlist({"MediaType": "Audio"}))
        self.assertTrue(jf.is_music_playlist({}))
        self.assertFalse(jf.is_music_playlist({"MediaType": "Video"}))

    def test_m3u_found_by_jellyfin(self):
        """Jellyfin says "Unknown" for the .m3u files in the library: their songs count, their videos don't."""
        extra = [{"Id": "m3u", "Name": "Road Trip", "MediaType": "Unknown"},
                 {"Id": "films", "Name": "Films", "MediaType": "Unknown"}]
        song = {"Id": "t3", "Path": "/media/music/C/c.mp3", "Name": "c", "MediaType": "Audio"}
        film = {"Id": "v2", "Path": "/media/videos/y.mkv", "Name": "y", "MediaType": "Video"}
        with mock.patch.object(sys.modules[__name__], "PLAYLISTS", extra), \
                mock.patch.dict(TRACKS, {"m3u": [song, film], "films": [film]}):
            self.assertEqual(jf.playlists({}, "u", favourites=False),
                             [("Road Trip", [("/media/music/C/c.mp3", "c", "", 0)])])


if __name__ == "__main__":
    unittest.main()
