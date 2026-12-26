# SPDX-License-Identifier: GPL-3.0-or-later
"""Patch 0012: IpodDB.add_video puts an .m4v in the iPod's database as a
music video (mediatype 0x20, movie flag, "M4V "), and the next sync leaves it
alone: it isn't removed from the database, its file isn't an orphan, and the
music is synced as before. IpodTrack.is_video tells videos apart.

Run with the music-sync checkout to test on PYTHONPATH:
    PYTHONPATH=<checkout> python3 -m unittest -v test_0012_ipod_videos

Everything happens in temporary folders (HOME and XDG_* point there): a
fake library of tiny MP3s, a fake iPod (libgpod makes its database in the
temporary folder), a tiny .m4v made with ffmpeg (libx264) and a stand-in for
Jellyfin."""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest

TMP = tempfile.mkdtemp(prefix="ms0012-")
for var, sub in (("HOME", "home"), ("APPDATA", "roaming"), ("LOCALAPPDATA", "local"),
                 ("XDG_CONFIG_HOME", "config"), ("XDG_CACHE_HOME", "cache"),
                 ("XDG_DATA_HOME", "data"), ("XDG_RUNTIME_DIR", "run")):
    os.environ[var] = os.path.join(TMP, sub)
    os.makedirs(os.environ[var], exist_ok=True)

from musicsync import engine, gpod, jellyfin as jf, library, run   # noqa: E402
from musicsync.profile import Profile                              # noqa: E402

print("musicsync from", os.path.dirname(engine.__file__), file=sys.stderr)

LIB = os.path.join(TMP, "lib")
TRACKS = ["A/Alb1/01 - a.mp3", "A/Alb1/02 - b.mp3"]
JF_ROOT = "/media/music/"
VIDEO = "iPod_Control/Music/F00/JPVD.m4v"


def make_library():
    for rel in TRACKS:
        path = os.path.join(LIB, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=1",
                        "-metadata", f"title={os.path.basename(rel)}", "-metadata", "artist=A", "-metadata",
                        "album=Alb1", "-b:a", "64k", path], check=True)


def _item(rel):
    return {"Path": JF_ROOT + rel, "Name": os.path.basename(rel), "AlbumArtist": "A", "RunTimeTicks": 10_000_000}


jf.connect = lambda cfg, timeout=4: {"url": "http://jellyfin.invalid", "user": "me"}
jf.user_id = lambda cfg: "uid"
jf.items = lambda cfg, uid, **q: [{"Id": "pl", "Name": "One", "MediaType": "Audio"}] \
    if q.get("IncludeItemTypes") == "Playlist" else []
jf.get = lambda cfg, path, **q: {"Items": [_item(r) for r in TRACKS]}


def configure(dest):
    prof = Profile(id=os.path.basename(dest), name="Test iPod", scope="playlists", plays=False, sound_check=False,
                   art="none", when_full="stop", ipod=True, ipod_model="MA146", ipod_lyrics=False,
                   smart_playlists=False, playlist_ids=None)
    engine.configure(prof, dest, library.Folder(LIB), {"urls": ["x"], "api_key": "k"}, jobs=1)


def sync(dest):
    configure(dest)
    events = []
    code = run.sync("sync", events.append)
    assert code == 0, [e for e in events if e.get("event") == "error"]
    return next(e for e in events if e.get("event") == "summary")


@unittest.skipUnless(shutil.which("ffmpeg"), "needs ffmpeg")
class IpodVideos(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        make_library()

    def setUp(self):
        self.dest = tempfile.mkdtemp(prefix="ipod-", dir=TMP)
        sync(self.dest)
        final = os.path.join(self.dest, *VIDEO.split("/"))
        os.makedirs(os.path.dirname(final), exist_ok=True)
        r = subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=320x240:d=1",
                            "-f", "lavfi", "-i", "sine=d=1", "-c:v", "libx264", "-profile:v", "baseline", "-c:a",
                            "aac", "-shortest", "-f", "ipod", final], capture_output=True)
        if r.returncode:
            self.skipTest("ffmpeg can't make an .m4v (libx264)")
        db = gpod.IpodDB(self.dest, "MA146")
        try:
            meta = {"title": "Clip", "artist": "X", "album": "", "size": os.path.getsize(final), "ms": 1000,
                    "kbps": 700, "hz": 44100, "kind": "m4v"}
            tr = db.add_video(VIDEO, meta)
            self.assertTrue(tr.is_video)
            db.write()
        finally:
            db.close()

    def read(self):
        db = gpod.IpodDB(self.dest, "MA146", create=False)
        try:
            return {tr.path: (tr.t.mediatype, tr.t.movie_flag, tr.filetype_marker, tr.is_video, db.in_library(tr))
                    for tr in db.tracks()}
        finally:
            db.close()

    def test_video_in_the_database(self):
        tracks = self.read()
        self.assertEqual(tracks[VIDEO], (0x20, 1, int.from_bytes(b"M4V ", "big"), True, True))
        music = [p for p, t in tracks.items() if not t[3]]
        self.assertEqual(len(music), 2)

    def test_next_sync_leaves_it_alone(self):
        summary = sync(self.dest)
        self.assertEqual(summary.get("removed"), 0)
        self.assertTrue(os.path.isfile(os.path.join(self.dest, *VIDEO.split("/"))))
        tracks = self.read()
        self.assertIn(VIDEO, tracks)
        self.assertEqual(len(tracks), 3)

    def test_removed_by_its_program(self):
        db = gpod.IpodDB(self.dest, "MA146")
        try:
            db.remove(db.get(VIDEO))
            db.write()
        finally:
            db.close()
        os.remove(os.path.join(self.dest, *VIDEO.split("/")))
        sync(self.dest)
        tracks = self.read()
        self.assertNotIn(VIDEO, tracks)
        self.assertEqual(len(tracks), 2)


if __name__ == "__main__":
    unittest.main()
