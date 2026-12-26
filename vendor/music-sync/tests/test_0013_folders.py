# SPDX-FileCopyrightText: 2026 Techthropic
# SPDX-License-Identifier: GPL-3.0-or-later
"""Change 0013: scope "folders": a player gets the folders and the .m3u/.m3u8
files chosen in the music folder, without Jellyfin; and a sync refuses,
changing nothing, whenever the choice is empty or isn't all there.

    PYTHONPATH=<checkout> python3 -m unittest -v test_0013_folders

Same harness as test_0007_unmatched_playlists: temporary HOME and XDG_*, tiny
MP3s made with ffmpeg, a fake folder player and a fake iPod (libgpod, MA146).
Any call to Jellyfin fails the test. Each test has its own library and
starts from a player synced with folder A and the list "Mix"."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

TMP = tempfile.mkdtemp(prefix="ms0013-")
for var, sub in (("HOME", "home"), ("XDG_CONFIG_HOME", "config"), ("XDG_CACHE_HOME", "cache"),
                 ("XDG_DATA_HOME", "data"), ("XDG_STATE_HOME", "state"), ("XDG_RUNTIME_DIR", "run"),
                 ("APPDATA", "config"), ("LOCALAPPDATA", "cache")):
    os.environ[var] = os.path.join(TMP, sub)
    os.makedirs(os.environ[var], exist_ok=True)

from musicsync import engine, folders, gpod, gpod_py, jellyfin as jf, library, profile as profiles, run   # noqa: E402
from musicsync.context import C                                                                  # noqa: E402
from musicsync.profile import Profile                                                            # noqa: E402

print("musicsync from", os.path.dirname(engine.__file__), file=sys.stderr)


def no_jellyfin(*_a, **_k):
    raise AssertionError("Jellyfin was called")


run.TICK = 0.02      # (seconds between progress events: these syncs are tiny)
jf.connect = jf.user_id = jf.items = jf.get = jf.send = no_jellyfin

TRACKS = ["A/Alb1/01 - a.mp3", "A/Alb1/02 - b.mp3", "A/Alb2/01 - c.mp3", "A/Alb2/02 - d.mp3", "A/loose.mp3",
          "B/Alb3/01 - e.mp3", "B/Alb3/02 - f.mp3", "Ñandú/Año/01 - canción.mp3", "top.mp3"]
MIX = ["B/Alb3/02 - f.mp3", "A/Alb1/01 - a.mp3"]     # (B isn't a chosen folder)
FOLDER_A = TRACKS[:5]

MP3 = os.path.join(TMP, "tiny.mp3")
subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=1",
                "-b:a", "64k", MP3], check=True)


def put(lib, rel, data=None):
    path = os.path.join(lib, *rel.split("/"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if data is None:
        shutil.copy2(MP3, path)
    else:
        with open(path, "wb") as f:
            f.write(data)
    return path


def everything(folder):
    """{path: (size, time)} of every file under a folder, but Music Sync's
    and the iPod's bookkeeping times."""
    out = {}
    for root, _d, files in os.walk(folder):
        for name in files:
            path = os.path.join(root, name)
            with open(path, "rb") as f:
                out[os.path.relpath(path, folder)] = f.read()
    return out


class Cases:
    kind = None

    def setUp(self):
        C.skip_override = None
        self.lib = tempfile.mkdtemp(prefix="lib-", dir=TMP)
        for rel in TRACKS:
            put(self.lib, rel)
        put(self.lib, "Lists/Mix.m3u8", ("#EXTM3U\n" + "\n".join("../" + t for t in MIX) + "\n").encode())
        self.dest = tempfile.mkdtemp(prefix=f"{self.kind}-", dir=TMP)
        self.base = dict(id=os.path.basename(self.dest), name="Test " + self.kind, scope="folders", plays=False,
                         sound_check=False, art="none", when_full="stop", favourites=False, playlist_ids=[],
                         folders=["A"], m3u_files=["Lists/Mix.m3u8"])
        if self.kind == "ipod":
            self.base.update(ipod=True, ipod_model="MA146", ipod_lyrics=False, smart_playlists=False)
        self.sync()
        self.assertEqual(self.on_player(), sorted(set(FOLDER_A + MIX)))

    def tearDown(self):
        C.skip_override = None

    def configure(self, **opts):
        engine.configure(Profile(**dict(self.base, **opts)), self.dest, library.Folder(self.lib),
                         {"urls": ["x"], "api_key": "k"}, jobs=2)

    def run_sync(self, mode="sync", **opts):
        self.configure(**opts)
        events = []
        return run.sync(mode, events.append), events

    def sync(self, **opts):
        code, events = self.run_sync(**opts)
        self.assertEqual(code, 0, [e for e in events if e["event"] == "error"])
        return next(e for e in events if e["event"] == "summary")

    def refused(self, *words, **opts):
        """A preview and a sync say no, with these words, and the player stays as it was."""
        before = everything(self.dest)
        for mode in ("preview", "sync"):
            code, events = self.run_sync(mode, **opts)
            self.assertEqual(code, 2, f"{mode}: not refused: {[e for e in events if e['event'] != 'progress']}")
            message = events[-1]["message"]
            for w in words:
                self.assertIn(w, message)
        after = everything(self.dest)
        if self.kind == "ipod":   # (a sync opens the database and may write its SysInfo note first)
            before, after = ({k: v for k, v in d.items() if k.endswith(".mp3") or k.endswith("iTunesDB")}
                             for d in (before, after))
        self.assertEqual(after, before)
        self.assertEqual(self.on_player(), sorted(set(FOLDER_A + MIX)))

    # -------------------------------------------------- what goes on it

    def test_a_choice_then_another(self):
        self.assertEqual(self.playlist("Mix"), MIX)
        again = self.sync()
        self.assertEqual((again["written"], again["removed"]), (0, 0))
        # another choice: one album of A, the album of B, no list
        summary = self.sync(folders=["A/Alb1", "B/Alb3"], m3u_files=[])
        self.assertEqual(self.on_player(), sorted(TRACKS[:2] + TRACKS[5:7]))
        self.assertIsNone(self.playlist("Mix"))
        self.assertLessEqual(summary["written"], 2)               # (e; f was there, but its album's cover is e's now)

    def test_added_later_goes_too(self):
        put(self.lib, "A/Alb1/03 - new.mp3")
        put(self.lib, "A/New Album/01 - new.mp3")
        self.sync()
        self.assertEqual(self.on_player(), sorted(set(FOLDER_A + MIX)
                                                  | {"A/Alb1/03 - new.mp3", "A/New Album/01 - new.mp3"}))

    def test_loose_tracks_only(self):
        self.sync(folders=["A/.", ".", "B"], m3u_files=[])
        self.assertEqual(self.on_player(), sorted(["A/loose.mp3", "top.mp3", *TRACKS[5:7]]))

    def test_a_folder_isnt_the_start_of_a_name(self):
        put(self.lib, "AB/Alb/01 - x.mp3")
        self.sync(m3u_files=[])
        self.assertEqual(self.on_player(), sorted(FOLDER_A))

    def test_names_with_accents(self):
        self.sync(folders=["Ñandú/Año"], m3u_files=[])
        self.assertEqual(self.on_player(), [TRACKS[7]])

    def test_list_only_and_its_changes(self):
        self.sync(folders=[])
        self.assertEqual(self.on_player(), sorted(MIX))
        put(self.lib, "Lists/Mix.m3u8", "\n".join(["../top.mp3", *("../" + t for t in MIX[::-1])]).encode())
        self.sync(folders=[])
        self.assertEqual(self.playlist("Mix"), ["top.mp3", *MIX[::-1]])

    def test_lists_with_the_same_name_and_a_reserved_one(self):
        put(self.lib, "Other/Mix.m3u", b"../top.mp3\n")
        put(self.lib, "Other/Favourites.m3u", b"../top.mp3\n")
        self.sync(m3u_files=["Lists/Mix.m3u8", "Other/Mix.m3u", "Other/Favourites.m3u"])
        self.assertEqual(self.playlist("Mix"), MIX)
        self.assertEqual(self.playlist("Mix (2)"), ["top.mp3"])
        self.assertEqual(self.playlist("Favourites"), ["top.mp3"])

    def test_skipped_tracks_stay_off(self):
        C.skip_override = ["A/*"]
        self.sync()
        self.assertEqual(self.on_player(), [MIX[0]])

    def test_outside_entries_never_go_on(self):
        out = tempfile.mkdtemp(prefix="outside-", dir=TMP)
        secret = put(out, "secret.mp3")
        entries = ["../top.mp3", "../../" + os.path.basename(out) + "/secret.mp3", secret, "http://x.invalid/a.mp3",
                   "../gone.mp3"]
        put(self.lib, "Lists/Mix.m3u8", "\n".join(entries).encode())
        code, events = self.run_sync("preview")
        self.assertEqual(code, 0)
        notes = " ".join(n["text"] for n in events[-1]["notes"])
        self.assertIn("4 of its 5 track(s) left out (1 not in the music folder, 3 outside it", notes)
        self.sync()
        self.assertEqual(self.on_player(), sorted(FOLDER_A + ["top.mp3"]))
        self.assertEqual(self.playlist("Mix"), ["top.mp3"])

    # -------------------------------------------------- what stops a sync

    def test_nothing_chosen(self):
        self.refused("Nothing is chosen", folders=[], m3u_files=[])

    def test_damaged_choice_is_nothing(self):
        prof = profiles.from_dict(dict(self.base, folders="A", m3u_files={"x": 1}))
        self.assertEqual((prof.folders, prof.m3u_files), ([], []))
        self.assertEqual(profiles.from_dict(dict(self.base, folders=["A/", "", 3, "A"])).folders, ["A"])

    def test_library_gone(self):
        os.rename(self.lib, self.lib + "-away")
        self.refused("isn't there")

    def test_library_empty(self):       # (an unmounted drive: its folder is there, empty)
        os.rename(self.lib, self.lib + "-away")
        os.mkdir(self.lib)
        self.refused("no music in")

    def test_library_unreadable(self):
        def walk(onerror=None):
            onerror(OSError("network down"))
            yield from ()
        real = library.Folder.walk
        library.Folder.walk = lambda _self, onerror=None: walk(onerror)
        try:
            self.refused("Couldn't read part of the library")
        finally:
            library.Folder.walk = real

    def test_chosen_folder_gone(self):
        os.rename(os.path.join(self.lib, "B"), os.path.join(self.lib, "B2"))
        self.refused("1 of the folders", "B", folders=["A", "B"], m3u_files=[])

    def test_chosen_folder_emptied(self):
        shutil.rmtree(os.path.join(self.lib, "B", "Alb3"))
        self.refused("1 of the folders", "has no music", folders=["A", "B"], m3u_files=[])

    def test_chosen_list_gone(self):
        os.remove(os.path.join(self.lib, "Lists", "Mix.m3u8"))
        self.refused("Lists/Mix.m3u8", "no longer in the music folder")

    def test_chosen_list_unreadable(self):
        real = library.Folder.head
        library.Folder.head = no_reading
        try:
            self.refused("Couldn't read part of the library")
        finally:
            library.Folder.head = real

    def test_list_with_nothing_found(self):
        put(self.lib, "Lists/Mix.m3u8", b"D:\\Music\\x.mp3\nnot here.mp3\n")
        self.refused("None of the 2 track(s)", "Lists/Mix.m3u8")

    def test_only_empty_lists(self):
        put(self.lib, "Lists/Mix.m3u8", b"#EXTM3U\n")
        self.refused("all empty", folders=[])

    def test_most_files_missing_from_a_folder(self):
        # 6 on the player; 4 of A's 5 go away (its folder is still there, with one)
        shutil.rmtree(os.path.join(self.lib, "A", "Alb1"))
        shutil.rmtree(os.path.join(self.lib, "A", "Alb2"))
        put(self.lib, "Lists/Mix.m3u8", b"../B/Alb3/02 - f.mp3\n")
        put(self.lib, "B/Alb3/03 - g.mp3")
        self.refused("4 track(s)", "are no longer in the music folder", "4 of the 6")
        # ...nor does choosing more music at the same time hide it
        for n in range(8):
            put(self.lib, f"C/Alb/{n:02} - x.mp3")
        self.refused("are no longer in the music folder", folders=["A", "C"])

    def test_most_files_missing_from_a_list(self):
        put(self.lib, "Lists/Big.m3u", "\n".join("../" + t for t in FOLDER_A + MIX[:1]).encode())
        self.sync(folders=[], m3u_files=["Lists/Big.m3u"])
        shutil.rmtree(os.path.join(self.lib, "A", "Alb1"))
        shutil.rmtree(os.path.join(self.lib, "A", "Alb2"))
        self.refused("are no longer in the music folder", folders=[], m3u_files=["Lists/Big.m3u"])

    # -------------------------------------------------- what doesn't

    def test_some_files_missing_is_a_change(self):
        shutil.rmtree(os.path.join(self.lib, "A", "Alb2"))
        self.sync()
        self.assertEqual(self.on_player(), sorted(set(FOLDER_A + MIX) - set(TRACKS[2:4])))

    def test_choosing_much_less_is_a_choice(self):
        self.sync(folders=["A/."], m3u_files=[])
        self.assertEqual(self.on_player(), ["A/loose.mp3"])

    def test_files_renamed(self):          # (all of them, by a tagging program: they're there, with other names)
        for rel in FOLDER_A:
            path = os.path.join(self.lib, *rel.split("/"))
            os.rename(path, path[:-4] + " (renamed).mp3")
        self.sync(m3u_files=[])
        self.assertEqual(self.on_player(), sorted(r[:-4] + " (renamed).mp3" for r in FOLDER_A))


def no_reading(_self, _path, _n):
    raise OSError("permission denied")


class FolderPlayer(Cases, unittest.TestCase):
    kind = "folder"

    def on_player(self):
        return sorted(r.replace(os.sep, "/") for r in everything(self.dest) if r.endswith(".mp3"))

    def playlist(self, name):
        try:
            with open(os.path.join(self.dest, "Playlists", name + ".m3u8"), encoding="utf-8") as f:
                return [ln.strip()[1:] for ln in f if not ln.startswith("#")]
        except OSError:
            return None

    def test_your_own_files_stay(self):
        put(self.dest, "Mine/own.mp3")
        put(self.dest, "Playlists/Own.m3u8", b"/Mine/own.mp3\n")
        self.sync(folders=["B"], m3u_files=[])
        self.assertEqual(self.on_player(), sorted(["Mine/own.mp3", *TRACKS[5:7]]))
        self.assertEqual(self.playlist("Own"), ["Mine/own.mp3"])

    def test_missing_files_seen_through_other_names(self):
        # (a music folder on the player, short names, characters FAT can't hold)
        if os.name == "nt":
            self.skipTest("Windows can't have these names in the library")
        for n in range(1, 6):
            put(self.lib, f"AC:DC/What?/{n:02} - t{n}.mp3")
        opts = dict(folders=["AC:DC"], m3u_files=[], music_dir="Music", names="title")
        self.sync(**opts)
        self.assertIn("Music/AC_DC/What_/t1.mp3", self.on_player())
        for n in range(1, 5):
            os.remove(os.path.join(self.lib, "AC:DC", "What?", f"{n:02} - t{n}.mp3"))
        code, events = self.run_sync(**opts)
        self.assertEqual(code, 2)
        self.assertIn("4 of the 5", events[-1]["message"])


class Ipod(Cases, unittest.TestCase):
    kind = "ipod"

    def on_player(self):
        with open(os.path.join(self.dest, ".musicsync", "ipod-state.json"), encoding="utf-8") as f:
            tracks = json.load(f)["tracks"]
        self.rels = {e["path"].lower(): rel for rel, e in tracks.items()}
        for e in tracks.values():
            self.assertTrue(os.path.isfile(os.path.join(self.dest, *e["path"].split("/"))))
        return sorted(tracks)

    def playlist(self, name):
        self.on_player()
        db = gpod.IpodDB(self.dest, "MA146", create=False)
        try:
            if hasattr(db.db, "playlists"):        # (gpod_py's)
                found = {pl.name: [gpod_py.PyTrack(t).path for t in pl.members] for pl in db.db.playlists}
            else:
                found = {db._name(pl): [gpod.IpodTrack(gpod.ctypes.cast(d, gpod.ctypes.POINTER(gpod._ItdbTrack))).path
                                        for d in gpod._glist(pl.contents.members)] for pl in db._playlists()}
            return [self.rels[path.lower()] for path in found[name]] if name in found else None
        finally:
            db.close()


class OlderMusicSync(unittest.TestCase):
    """One from before this scope would read it as "all" and copy the whole library."""

    def test_it_cant_read_the_profile(self):
        dest = tempfile.mkdtemp(dir=TMP)
        prof = Profile(id="x", name="P", scope="folders", folders=["A"], m3u_files=["l.m3u"], reserve_mb=512)
        profiles.save(dest, prof)
        with open(profiles.profile_path(dest), encoding="utf-8") as f:
            saved = json.load(f)
        with self.assertRaises(TypeError):     # (its from_dict did this, and load took it for no profile)
            int(saved["reserve_mb"] or 0)
        self.assertEqual(profiles.load(dest), prof)

    def test_the_other_scopes_are_saved_as_before(self):
        dest = tempfile.mkdtemp(dir=TMP)
        for scope in ("all", "playlists"):
            profiles.save(dest, Profile(id="x", name="P", scope=scope, reserve_mb=512))
            with open(profiles.profile_path(dest), encoding="utf-8") as f:
                self.assertEqual(json.load(f)["reserve_mb"], 512)


class PlaylistFiles(unittest.TestCase):
    """How each entry of a playlist file is read, without syncing."""
    LIBRARY = ["A/Alb/01 - a.mp3", "A/Alb/02 - canción.mp3", "B/x.mp3", "Lists/near.mp3", "Case/X.mp3", "Case/x.mp3",
               "C/50% off.mp3"]

    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="Music", dir=TMP)
        self.lib = library.Folder(self.root)
        self.tracks = folders.Tracks(self.LIBRARY)

    def read(self, data, rel="Lists/l.m3u"):
        path = put(self.root, rel, data)
        return folders.read_list(self.lib, rel, path, self.tracks)

    def one(self, entry, encoding="utf-8"):
        li = self.read((entry + "\r\n").encode(encoding))
        self.assertEqual(len(li.tracks) + len(li.missing) + len(li.outside), 1, li)
        return li.tracks[0][0] if li.tracks else ("missing" if li.missing else "outside")

    def test_found(self):
        a, song = self.LIBRARY[:2]
        real = os.path.realpath(self.root)
        for entry in ("../A/Alb/01 - a.mp3", "..\\A\\Alb\\01 - a.mp3", "./../A/./Alb/01 - a.mp3",
                      os.path.join(self.root, "A", "Alb", "01 - a.mp3"), os.path.join(real, "A", "Alb", "01 - a.mp3"),
                      f"../../{os.path.basename(self.root)}/A/Alb/01 - a.mp3", "A/Alb/01 - a.mp3",
                      "../a/ALB/01 - A.mp3", "..%2FA/Alb/01%20-%20a.mp3",
                      "file://" + ("" if self.root.startswith("/") else "/")
                      + self.root.replace("\\", "/").replace(" ", "%20") + "/A/Alb/01%20-%20a.mp3"):
            with self.subTest(entry=entry):
                self.assertEqual(self.one(entry), a)
        self.assertEqual(self.one("near.mp3"), "Lists/near.mp3")
        self.assertEqual(self.one("../C/50% off.mp3"), "C/50% off.mp3")
        self.assertEqual(self.one("../Case/X.mp3"), "Case/X.mp3")
        for encoding in ("utf-8", "utf-8-sig", "latin-1", "utf-16"):
            with self.subTest(encoding=encoding):
                self.assertEqual(self.one("../A/Alb/02 - canción.mp3", encoding), song)
        self.assertEqual(self.one("../A/Alb/02 - cancio\u0301n.mp3"), song)      # (as a Mac may write it)

    def test_not_found(self):
        self.assertEqual(self.one("../A/Alb/03 - no.mp3"), "missing")
        self.assertEqual(self.one("../CASE/X.mp3"), "missing")                   # (it could be either of two)
        for entry in ("/etc/passwd", "../../../../etc/passwd", "..\\..\\..\\x.mp3", "C:\\Users\\me\\x.mp3",
                      "\\\\nas\\music\\A\\Alb\\01 - a.mp3", self.root + "-other/A/Alb/01 - a.mp3",
                      "https://radio.invalid/live.mp3", "file:///etc/passwd", "../..", "/"):
            with self.subTest(entry=entry):
                self.assertEqual(self.one(entry), "outside")

    def test_comments_order_and_titles(self):
        li = self.read("\ufeff#EXTM3U\r\n#PLAYLIST:x\r\n#EXTINF:12,Me - Song, two\r\n../B/x.mp3\r\n\r\n# hello\r\n"
                       "../A/Alb/01 - a.mp3\r\n../B/x.mp3".encode())
        self.assertEqual(li.tracks, [("B/x.mp3", "Song, two", "Me", 12), ("A/Alb/01 - a.mp3", "01 - a", "", 0),
                                     ("B/x.mp3", "x", "", 0)])
        self.assertEqual((li.name, li.file), ("l", "Lists/l.m3u"))

    def test_windows_paths(self):
        tops = ["C:/Music"]
        for raw in ("C:\\Music\\B\\x.mp3", "\\Music\\B\\x.mp3", "..\\B\\x.mp3", "file:///C:/Music/B/x.mp3"):
            with self.subTest(raw=raw):
                self.assertEqual(folders.resolve(raw, "Lists", tops, self.tracks), ("B/x.mp3", None))
        self.assertEqual(folders.resolve("D:\\Music\\B\\x.mp3", "Lists", tops, self.tracks), (None, None))

    def test_a_nas_share(self):
        share = library.Share("nas", "music", folder="Lib")
        self.assertEqual(folders.roots(share), ["//nas/music/Lib"])
        for raw in ("\\\\NAS\\music\\lib\\B\\x.mp3", "smb://nas/music/Lib/B/x.mp3", "../B/x.mp3"):
            with self.subTest(raw=raw):
                self.assertEqual(folders.resolve(raw, "Lists", folders.roots(share), self.tracks), ("B/x.mp3", None))

    def test_a_link_to_a_file_outside_isnt_read(self):
        outside = put(tempfile.mkdtemp(dir=TMP), "l.m3u", b"../B/x.mp3\n")
        os.makedirs(os.path.join(self.root, "Lists"), exist_ok=True)
        link = os.path.join(self.root, "Lists", "link.m3u")
        try:
            os.symlink(outside, link)
        except (OSError, NotImplementedError):
            self.skipTest("no symbolic links here")
        with self.assertRaises(library.LibraryError):
            folders.read_list(self.lib, "Lists/link.m3u", link, self.tracks)

    def test_too_big(self):
        real, folders.MAX_BYTES = folders.MAX_BYTES, 10
        try:
            with self.assertRaises(library.LibraryError):
                self.read(b"../B/x.mp3\n")
        finally:
            folders.MAX_BYTES = real


if __name__ == "__main__":
    unittest.main()
