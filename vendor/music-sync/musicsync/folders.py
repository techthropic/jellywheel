# SPDX-FileCopyrightText: 2026 Techthropic
# SPDX-License-Identifier: GPL-3.0-or-later
"""Players set to "folders": what goes on them is chosen in the music folder
itself, with no Jellyfin: folders (profile.folders) and .m3u/.m3u8 playlist
files (profile.m3u_files), by their paths inside the library.

A folder is:
- "Artist" or "Artist/Album": everything in it, at any depth, so what's added
  to it later goes on the player too;
- "Artist/.": only the tracks directly in it, not its folders;
- ".": only the tracks loose at the top of the library.

A playlist file goes on the player as a playlist, in its own order, and its
tracks go with it wherever in the library they are. Its entries can only ever
name tracks that the scan of the library found: an entry that isn't there, or
that points outside the library, is left out (and noted), and nothing outside
is ever opened."""

import collections
import os
import posixpath
import re
import sys
import unicodedata
import urllib.parse

from . import media
from .library import LibraryError
from .names import natural_key

EXTS = (".m3u", ".m3u8")
MAX_BYTES = 16 << 20       # a playlist file bigger than this isn't one
LOOSE = "."                # "Artist/." (or "."): the tracks directly in a folder

EXTINF = re.compile(r"#EXTINF:\s*(-?\d+)[^,]*,(.*)", re.IGNORECASE)
DRIVE = re.compile(r"[A-Za-z]:/")
SCHEME = re.compile(r"[A-Za-z][A-Za-z0-9+.-]+:/")   # (two letters or more: one is a Windows drive)

# name: the playlist's; file: its path in the library; tracks: [(library path, title, artist, seconds)];
# missing: entries that would be in the library but aren't; outside: entries that aren't in it at all
List = collections.namedtuple("List", "name file tracks missing outside")


# ------------------------------------------------------------------ folders

def walk(lib, onerror):
    """(folder, its files in track order) for every folder of a library, but
    the hidden ones."""
    for root, dirs, files in lib.walk(onerror=onerror):
        dirs[:] = sorted((d for d in dirs if not d.startswith(".")), key=natural_key)
        yield root, sorted((f for f in files if not f.startswith(".")), key=natural_key)


class Chosen:
    """Tells which library paths are in some chosen folders."""

    def __init__(self, folders):
        self.folders = set(folders)

    def by(self, rel):
        """The chosen folders a library path is in."""
        folder = posixpath.dirname(rel)
        found = {f"{folder}/{LOOSE}" if folder else LOOSE} & self.folders
        while folder:
            if folder in self.folders:
                found.add(folder)
            folder = posixpath.dirname(folder)
        return found

    def __contains__(self, rel):
        return bool(self.by(rel))


# ------------------------------------------------------------------ playlist files

def is_playlist(name):
    return name.lower().endswith(EXTS)


def playlist_name(rel):
    return os.path.splitext(rel.rsplit("/", 1)[-1])[0]


def decode(data):
    """A playlist file's text: UTF-8 (with or without its mark), UTF-16 with
    its mark, or else Western European (what old Windows programs write)."""
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", errors="replace")
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1")


def parse(data):
    """A playlist file's bytes -> [(path as written, title, artist, seconds)]."""
    entries, about = [], ("", "", 0)
    for line in re.split(r"[\r\n]+", decode(data)):
        line = line.strip()
        if not line:
            continue
        if line.startswith("#"):
            m = EXTINF.match(line)
            if m:
                artist, sep, title = m.group(2).strip().partition(" - ")
                about = (title if sep else artist, artist if sep else "", max(int(m.group(1)), 0))
            continue
        entries.append((line, *about))
        about = ("", "", 0)
    return entries


def _key(rel):
    """For names that differ only in case or in how accents are stored (a
    playlist made on Windows or a Mac)."""
    return unicodedata.normalize("NFC", rel).casefold()


class Tracks:
    """The library's tracks, by path as a playlist might write it."""

    def __init__(self, rels):
        self.exact = set(rels)
        self.loose = {}
        for rel in rels:
            key = _key(rel)
            self.loose[key] = None if key in self.loose else rel   # (two alike: only the exact path will do)

    def find(self, rel):
        return rel if rel in self.exact else self.loose.get(_key(rel))


def _slashes(path):
    return path.replace("\\", "/")


def roots(lib):
    """The library's own folder, as an absolute path in a playlist would have it."""
    if lib.remote:
        return ["//" + lib.root.split("://", 1)[-1].rstrip("/")]
    found = [os.path.abspath(lib.root), os.path.realpath(lib.root)]
    return list(dict.fromkeys((_slashes(r) if os.sep == "\\" else r).rstrip("/") for r in found))


def _under(path, tops):
    """An absolute path -> its path inside the library, or None if it's not in it."""
    path = posixpath.normpath(path)
    for top in tops:
        if path.startswith(top + "/"):
            return path[len(top) + 1:]
        # (names on Windows, on a Mac and on a share don't mind the case)
        if (sys.platform in ("win32", "darwin") or top.startswith("//")) \
                and path.casefold().startswith(top.casefold() + "/"):
            return path[len(top) + 1:]
    return None


def _spellings(raw):
    """What an entry might mean: as written; with Windows' backslashes; and
    with %20 and the like, which some programs write."""
    out = [raw]
    if "\\" in raw:
        out.append(_slashes(raw))
    if "%" in raw:
        out += [urllib.parse.unquote(s) for s in out]
    return out


def _places(path, folder, tops):
    """The library paths an entry could be, in a playlist file in folder
    (inside the library, "" = its top); empty if it's outside the library."""
    if path[:1] == "/" or DRIVE.match(path):
        if path[:1] == "/" and path[:2] != "//" and DRIVE.match(tops[0]):
            path = tops[0][:2] + path   # (on Windows, "\Music\…" is on the same drive)
        inside = _under(path, tops)
        return [inside] if inside else []
    here = posixpath.normpath(posixpath.join(folder, path))
    if here == ".." or here.startswith("../"):
        # (it may come back in through the library's own name: ../Music/A/x.mp3)
        inside = _under(posixpath.join(tops[0], folder, path), tops)
        return [inside] if inside else []
    top = posixpath.normpath(path)   # (some programs write every path from the library's top)
    return [here] + ([top] if folder and not top.startswith("..") else [])


def resolve(raw, folder, tops, tracks):
    """One entry of a playlist file -> (library path or None, where it would
    be in the library if it isn't there, or None if it's outside)."""
    low = raw.lower()
    if low.startswith("file:"):
        url = urllib.parse.urlsplit(_slashes(raw))
        path = urllib.parse.unquote(url.path)
        if url.netloc and url.netloc.lower() != "localhost":
            path = f"//{url.netloc}{path}"
        spellings = [path[1:] if DRIVE.match(path[1:]) else path]
    elif low.startswith("smb://"):
        spellings = [raw[len("smb:"):]]
    elif SCHEME.match(raw):
        return None, None              # (a radio station, a web address)
    else:
        spellings = _spellings(raw)
    would_be = []
    for path in spellings:
        places = _places(path, folder, tops)
        for place in places:
            hit = tracks.find(place)
            if hit:
                return hit, None
        if "\\" not in path:           # (a name with a real backslash in it is only believed when it's there)
            would_be.append(places[0] if places else None)
    return None, would_be[0] if would_be else None


def inside(lib, path):
    """Whether a file listed in the library really is in it (not a symbolic
    link to somewhere else)."""
    if lib.remote:
        return True
    top = os.path.realpath(lib.root)
    return os.path.realpath(path).startswith(os.path.join(top, ""))


def read_list(lib, rel, path, tracks):
    """The List in a playlist file of the library (rel: its library path,
    path: where to read it). Raises LibraryError if it can't be read."""
    if not inside(lib, path):
        raise LibraryError(f"{rel} is a link to a file outside the music folder")
    data = lib.head(path, MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise LibraryError(f"{rel} is too big to be a playlist")
    folder, tops = posixpath.dirname(rel), roots(lib)
    found, missing, outside = [], [], []
    for raw, title, artist, secs in parse(data):
        hit, would_be = resolve(raw, folder, tops, tracks)
        if hit:
            found.append((hit, title or playlist_name(hit), artist, secs))
        elif would_be:
            missing.append(would_be)
        else:
            outside.append(raw)
    return List(playlist_name(rel), rel, found, missing, outside)


# ------------------------------------------------------------------ what a player gets

class Choice:
    """A "folders" player's choice, read from the library. files: {library
    path: where to read it} for every file in it. Raises LibraryError if a
    chosen playlist file can't be read."""

    def __init__(self, lib, folders, m3u_files, files):
        self.folders, self.m3u_files = Chosen(folders), list(m3u_files)
        self.library = [rel for rel in files if os.path.splitext(rel)[1].lower() in media.AUDIO_EXT]
        with_music = set()
        for rel in self.library:
            with_music |= self.folders.by(rel)
        # (gone, renamed, or with no music in them any more: all the same to a sync)
        self.no_folders = sorted(self.folders.folders - with_music)
        self.no_files = [rel for rel in self.m3u_files if rel not in files or not is_playlist(rel)]
        self.lists = []
        if not self.no_files and self.m3u_files:
            tracks = Tracks(self.library)
            self.lists = [read_list(lib, rel, files[rel], tracks) for rel in self.m3u_files]
        self.listed = {t[0] for li in self.lists for t in li.tracks}

    def wanted(self, rel):
        return rel in self.listed or rel in self.folders

    def problem(self, name, src):
        """Why this choice can't be synced (it would take music off the player
        that nobody asked to take off), or None."""
        end = "nothing was changed."
        if not self.folders.folders and not self.m3u_files:
            return (f"Nothing is chosen for the {name}: no folders and no playlist files, so a sync would take all "
                    f"its music off. Choose what goes on it; {end}")
        if not self.library:
            return (f"There's no music in {src} (is it the right folder, and is its drive or share mounted?): a "
                    f"sync would take all the music off the {name}; {end}")
        gone = self.no_folders + self.no_files
        if gone:
            shown = ", ".join(gone[:5]) + (f" and {len(gone) - 5:,} more" if len(gone) > 5 else "")
            return (f"{len(gone):,} of the folders and playlist files chosen for the {name} "
                    f"{'is' if len(gone) == 1 else 'are'} no longer in the music folder ({src}), or "
                    f"{'has' if len(gone) == 1 else 'have'} no music: {shown}. Check that all of it is there, or "
                    f"choose again; {end}")
        for li in self.lists:
            bad = li.missing + li.outside
            if bad and not li.tracks:
                return (f"None of the {len(bad):,} track(s) in the playlist file {li.file}, chosen for the {name}, "
                        f"were found in the music folder ({src}; the first is {bad[0]}): fix it or choose "
                        f"another; {end}")
        if not self.folders.folders and not self.listed:
            return (f"The playlist files chosen for the {name} are all empty, so a sync would take all its music "
                    f"off. Choose something else; {end}")
        return None

    def notes(self):
        out = []
        for li in self.lists:
            bad = li.missing + li.outside
            if bad:
                out.append(("warn", f"{li.file}: {len(bad):,} of its {len(bad) + len(li.tracks):,} track(s) left "
                                    f"out ({len(li.missing):,} not in the music folder, {len(li.outside):,} outside "
                                    f"it; e.g. {bad[0]})"))
            elif not li.tracks:
                out.append(("warn", f"{li.file} is empty"))
        return out

    def lost(self, gone, on_player):
        """(tracks of this choice that come off only because their files
        aren't in the library any more, tracks the library still has for the
        same folders and playlists). gone: {library path the player had} not
        in the library now; on_player: library paths that stay on it.
        Folders and playlists with nothing on the player yet don't count
        (they're new, and say nothing about what's missing)."""
        keys = {id(li): {_key(rel) for rel in li.missing} for li in self.lists}
        lost, folders, lists = set(), set(), set()
        for rel in gone:
            by = self.folders.by(rel)
            in_lists = {n for n, li in enumerate(self.lists) if _key(rel) in keys[id(li)]}
            if by or in_lists:
                lost.add(rel)
                folders |= by
                lists |= in_lists
        for rel in on_player:
            folders |= self.folders.by(rel)
        lists |= {n for n, li in enumerate(self.lists) if any(t[0] in on_player for t in li.tracks)}
        found = {rel for rel in self.library if self.folders.by(rel) & folders}
        found |= {t[0] for n in lists for t in self.lists[n].tracks}
        return lost, found
