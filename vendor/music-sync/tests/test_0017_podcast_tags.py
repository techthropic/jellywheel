# SPDX-FileCopyrightText: 2026 Techthropic
# SPDX-License-Identifier: GPL-3.0-or-later
"""0017: an episode put on an iPod says in the file itself that it's a podcast.
Apple's firmware reads that from its database, but other firmware (ProkBox,
Rockbox) reads the file's own tags, and iPod_Control/Music/Fxx says nothing.
A real sync of episodes from a web server on this computer to a fake iPod."""

import functools
import http.server
import json
import os
import shutil
import subprocess
import tempfile
import threading
import types
import unittest
from unittest import mock

import ipod_backends as ib   # (first: it sets the folders)
from musicsync import gpod_py, podcasts
from musicsync.context import C

EXTS = (".mp3", ".m4a")


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *_a):
        pass


def ffmpeg(*args):
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", *args], check=True)


def probe(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_chapters", "-show_streams", "-show_format", "-of", "json",
                          path], capture_output=True, text=True, check=True).stdout
    return json.loads(out)


def audio_hash(path):
    return subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", path, "-map", "0:a:0", "-c", "copy", "-f",
                           "md5", "-"], capture_output=True, text=True, check=True).stdout


@unittest.skipUnless(shutil.which("ffmpeg"), "needs ffmpeg")
class EpisodeTags(unittest.TestCase):
    def setUp(self):
        self.web = tempfile.mkdtemp(prefix="web-", dir=ib.TMP)
        chapters = os.path.join(self.web, "chapters.txt")
        with open(chapters, "w", encoding="utf-8") as f:
            f.write(";FFMETADATA1\ntitle=As published\nalbum=Something else\ngenre=News\n"
                    "[CHAPTER]\nTIMEBASE=1/1000\nSTART=0\nEND=1000\ntitle=One\n"
                    "[CHAPTER]\nTIMEBASE=1/1000\nSTART=1000\nEND=2000\ntitle=Two\n")
        cover = ib.image("pod.jpg", "300x300")
        for ext in EXTS:
            ffmpeg("-f", "lavfi", "-i", "sine=duration=2", "-i", chapters, "-i", cover, "-map", "0:a", "-map", "2:v",
                   "-map_metadata", "1", "-map_chapters", "1", "-c:v", "copy", "-disposition:v:0", "attached_pic",
                   os.path.join(self.web, "ep" + ext))
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=self.web))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.base = f"http://127.0.0.1:{server.server_port}"
        self.mount = ib.new_ipod("podcast")

    def sync(self):
        """Puts one episode of each kind on the iPod. {ext: its file there}."""
        model = "MA146"
        db = gpod_py.IpodDB(self.mount, model)
        self.addCleanup(db.close)
        eps = [podcasts.Episode(key=ext, feed="https://example.org/feed", show="The show ñ", title=f"Episode {ext}",
                                date=ib.NOW, url=f"{self.base}/ep{ext}", ext=ext, author="Someone") for ext in EXTS]
        pod = types.SimpleNamespace(state={"episodes": {}}, add=eps, failed=[], written=0, bytes=0)
        p = types.SimpleNamespace(pod=pod, ipod=db, notes=[])
        prof = types.SimpleNamespace(ipod=True, reserve_mb=0, quality="V0", keep_lossy=True)
        with mock.patch.multiple(C, dest=self.mount, prof=prof, create=True):
            podcasts._write(p, pod, lambda _ev: None)
        self.assertEqual([], pod.failed)
        return {k: os.path.join(self.mount, *e["path"].split("/")) for k, e in pod.state["episodes"].items()}, p

    def test_file_says_podcast(self):
        files, _p = self.sync()
        for ext, path in files.items():
            with self.subTest(ext):
                tags = {k.lower(): v for k, v in probe(path)["format"]["tags"].items()}
                self.assertEqual("Podcast", tags.get("genre"))
                self.assertEqual("The show ñ", tags.get("album"))
                self.assertEqual(f"Episode {ext}", tags.get("title"))

    def test_sound_cover_and_chapters_stay(self):
        files, p = self.sync()
        for ext, path in files.items():
            with self.subTest(ext):
                info = probe(path)
                self.assertEqual(audio_hash(os.path.join(self.web, "ep" + ext)), audio_hash(path))
                self.assertEqual(["One", "Two"], [c["tags"]["title"] for c in info["chapters"]])
                self.assertTrue(any(s["codec_type"] == "video" for s in info["streams"]))
                rel = p.pod.state["episodes"][ext]["path"]
                self.assertEqual(os.path.getsize(path), p.ipod.get(rel).t.size)


if __name__ == "__main__":
    unittest.main()
