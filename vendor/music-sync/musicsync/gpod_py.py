# SPDX-FileCopyrightText: 2026 Techthropic
# SPDX-FileCopyrightText: 2002-2010 Jorg Schuler, Christophe Fergeau and the other authors of libgpod
# SPDX-License-Identifier: GPL-3.0-or-later
"""The iPod's music database without libgpod (Windows and macOS).

The same as gpod.py's LibgpodDB, in Python: the same tracks, the same methods
and, as nearly as it can be, the same bytes. pygpod (vendor/pygpod, LGPL)
reads the binary records, signs the database (hash58), sorts the library's
indexes and replaces the iPod's files all together; what's written, and how
the database read is understood, follows libgpod 0.8.3's itdb_itunesdb.c,
itdb_track.c, itdb_playlist.c and db-artwork-*.c (LGPL-2.1-or-later).

What's different from libgpod is in ../CHANGES.md (0014). Two things matter
here: every file of a save is replaced in one go (a journal on the iPod
finishes or undoes a save cut off halfway), and new pictures only go where
no picture of the database on the iPod is, so a save that fails leaves the
iPod as it was."""

import concurrent.futures
import itertools
import os
import random
import re
import secrets
import shutil
import struct
import subprocess
import sys
import time

from . import gpod, system
from .gpod import DEVICE_DIR, GEN, ITUNESDB, SPL, GpodError

_VENDORED = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "pygpod")
if os.path.isdir(_VENDORED) and _VENDORED not in sys.path:
    sys.path.insert(0, _VENDORED)

from pygpod import __version__ as VERSION                                                # noqa: E402
from pygpod.db import parser as itdb_parser, sortindex, transaction                      # noqa: E402
from pygpod.db.artwork_parser import parse_artworkdb                                     # noqa: E402
from pygpod.device import artwork_formats, models                                        # noqa: E402
from pygpod.exceptions import PyGpodError                                                # noqa: E402
from pygpod.hash.hash58 import compute_hash58                                            # noqa: E402
from pygpod.model.sysinfo import read_sysinfo                                            # noqa: E402
from pygpod.utils.timezone import device_timezone_shift                                  # noqa: E402

ITUNES_DIR = "iPod_Control/iTunes"
ARTWORK_DIR = "iPod_Control/Artwork"
MAC_EPOCH = 2082844800   # seconds from 1904 to 1970
U32 = 0xFFFFFFFF


def _on(mountpoint, rel):
    return os.path.join(mountpoint, *rel.split("/"))


def _random_id():
    return secrets.randbits(64) or 1


def _why(e):
    """An exception in words, for a message."""
    return str(e) or type(e).__name__


# ------------------------------------------------------------------ the device

G, M = models.IpodGeneration, models.IpodModel
# pygpod's generations and models as libgpod numbers and names them
GENERATIONS = {
    G.FIRST: (1, "Regular (1st Gen.)"), G.SECOND: (2, "Regular (2nd Gen.)"), G.THIRD: (3, "Regular (3rd Gen.)"),
    G.FOURTH: (4, "Regular (4th Gen.)"), G.PHOTO: (5, "Photo"), G.MINI_1: (7, "Mini (1st Gen.)"),
    G.MINI_2: (8, "Mini (2nd Gen.)"), G.SHUFFLE_1: (9, "Shuffle (1st Gen.)"), G.SHUFFLE_2: (10, "Shuffle (2nd Gen.)"),
    G.SHUFFLE_3: (11, "Shuffle (3rd Gen.)"), G.NANO_1: (12, "Nano (1st Gen.)"), G.NANO_2: (13, "Nano (2nd Gen.)"),
    G.NANO_3: (14, "Nano Video (3rd Gen.)"), G.NANO_4: (15, "Nano Video (4th Gen.)"),
    G.VIDEO_1: (16, "Video (1st Gen.)"), G.VIDEO_2: (17, "Video (2nd Gen.)"), G.CLASSIC_1: (18, "Classic"),
    G.CLASSIC_2: (19, "Classic"), G.SHUFFLE_4: (22, "Shuffle (4th Gen.)"), G.CLASSIC_3: (26, "Classic"),
    G.NANO_5: (27, "Nano with camera (5th Gen.)"), G.NANO_6: (32, "Nano touch (6th Gen.)")}
MODELS = {
    M.INVALID: (0, "Invalid"), M.UNKNOWN: (1, "Unknown"), M.COLOR: (2, "Color"), M.COLOR_U2: (3, "Color U2"),
    M.REGULAR: (4, "Grayscale"), M.REGULAR_U2: (5, "Grayscale U2"), M.MINI: (6, "Mini (Silver)"),
    M.MINI_BLUE: (7, "Mini (Blue)"), M.MINI_PINK: (8, "Mini (Pink)"), M.MINI_GREEN: (9, "Mini (Green)"),
    M.MINI_GOLD: (10, "Mini (Gold)"), M.SHUFFLE: (11, "Shuffle"), M.NANO_WHITE: (12, "Nano (White)"),
    M.NANO_BLACK: (13, "Nano (Black)"), M.VIDEO_WHITE: (14, "Video (White)"), M.VIDEO_BLACK: (15, "Video (Black)"),
    M.VIDEO_U2: (17, "Video U2"), M.NANO_SILVER: (18, "Nano (Silver)"), M.NANO_BLUE: (19, "Nano (Blue)"),
    M.NANO_GREEN: (20, "Nano (Green)"), M.NANO_PINK: (21, "Nano (Pink)"), M.NANO_RED: (22, "Nano (Red)"),
    M.NANO_YELLOW: (23, "Nano (Yellow)"), M.NANO_PURPLE: (24, "Nano (Purple)"), M.NANO_ORANGE: (25, "Nano (Orange)"),
    M.SHUFFLE_SILVER: (27, "Shuffle (Silver)"), M.SHUFFLE_PINK: (28, "Shuffle (Pink)"),
    M.SHUFFLE_BLUE: (29, "Shuffle (Blue)"), M.SHUFFLE_GREEN: (30, "Shuffle (Green)"),
    M.SHUFFLE_ORANGE: (31, "Shuffle (Orange)"), M.SHUFFLE_PURPLE: (32, "Shuffle (Purple)"),
    M.SHUFFLE_RED: (33, "Shuffle (Red)"), M.CLASSIC_SILVER: (34, "Classic (Silver)"),
    M.CLASSIC_BLACK: (35, "Classic (Black)"), M.SHUFFLE_BLACK: (37, "Shuffle (Black)"),
    M.SHUFFLE_GOLD: (40, "Shuffle (Gold)"), M.SHUFFLE_STAINLESS: (41, "Shuffle (Stainless)")}
SHUFFLES = {G.SHUFFLE_1, G.SHUFFLE_2, G.SHUFFLE_3, G.SHUFFLE_4}
# (nano 3G and 4G, classic: tracks of an album share their picture)
SPARSE = {GEN.NANO_3, GEN.NANO_4, GEN.CLASSIC_1, GEN.CLASSIC_2, GEN.CLASSIC_3}
RGB = {artwork_formats.ThumbFormat.RGB565_LE, artwork_formats.ThumbFormat.RGB565_BE,
       artwork_formats.ThumbFormat.RGB555_LE, artwork_formats.ThumbFormat.RGB555_BE}


class PyDevice:
    """What pygpod knows of an iPod (as gpod.LibgpodDevice)."""

    library = "pygpod"

    def __init__(self, mountpoint=None):
        self.mountpoint = mountpoint
        self.fields, self.extended, self._changed = {}, {}, {}
        if mountpoint:
            try:
                info = read_sysinfo(mountpoint)
            except OSError as e:
                raise GpodError(f"Couldn't read the iPod's {DEVICE_DIR} folder: {_why(e)}") from None
            self.fields, self.extended = dict(info.raw), info.extended
            if info.firewire_guid and self.extended.get("FireWireGUID"):
                self.fields["FirewireGuid"] = info.firewire_guid   # (SysInfoExtended's goes over SysInfo's)

    def close(self):
        pass

    def _model(self):
        """The model's row of pygpod's table: by SysInfoExtended's serial
        number, or else by the model number."""
        found = models.lookup_model_by_serial(str(self.extended.get("SerialNumber") or ""))
        number = self.get("ModelNumStr").upper()
        return found or models.lookup_model(re.sub(r"^[A-Z](?=[A-Z]?\d{3})", "", number) if number else "?")

    def info(self):
        row = self._model()
        if row.generation not in GENERATIONS:
            return 0, "Unknown", 1, "Unknown"
        return (*GENERATIONS[row.generation], *MODELS[row.model])

    def get(self, field):
        return str(self.fields.get(field) or "").strip()

    def set(self, field, value):
        self.fields[field] = self._changed[field] = value

    def save(self):
        """SysInfo with what was set, its other lines as they were."""
        path = _on(self.mountpoint, DEVICE_DIR + "/SysInfo")
        try:
            try:
                with open(path, "rb") as f:
                    lines = f.read().decode("utf-8", "surrogateescape").splitlines()
            except FileNotFoundError:
                lines = []
            left = dict(self._changed)
            for n, line in enumerate(lines):
                field = line.partition(":")[0].strip()
                if field in left:
                    lines[n] = f"{field}: {left.pop(field)}"
            lines += [f"{field}: {value}" for field, value in left.items()]
            transaction.retry(system.write_atomic, path,
                              "".join(line + "\n" for line in lines).encode("utf-8", "surrogateescape"))
        except OSError as e:
            raise GpodError(_why(e)) from None
        self._changed = {}

    def formats(self):
        """The sizes of cover art this iPod shows (pygpod's ArtworkFormatInfo)."""
        if self.extended:
            found = next(filter(None, (artwork_formats.formats_from_sysinfo_extended(self.extended, key)
                                       for key in ("AlbumArt", "AlbumArt2"))), None)
        else:
            found = artwork_formats.get_cover_art_formats(self._model().generation)
        return [f for f in found or [] if f.pixel_format in RGB]

    def supports_artwork(self):
        return bool(self.formats())

    def supports_photo(self):
        return bool(artwork_formats.get_photo_formats(self._model().generation))

    def supports_video(self):
        return self._model().generation in models.VIDEO_GENERATIONS

    def sparse_artwork(self):
        return self.extended.get("SupportsSparseArtwork") is True or self.info()[0] in SPARSE

    def signed(self):
        """Whether the database is signed with hash58."""
        version = self.extended.get("DBVersion")
        return version == 3 if isinstance(version, int) else self.info()[0] in gpod.SIGNED

    def unsupported(self):
        """Why this can't write the iPod's database, or ""."""
        generation = self._model().generation
        version = self.extended.get("DBVersion")
        folder = _on(self.mountpoint, ITUNES_DIR)
        if (generation in (G.NANO_5, G.NANO_6) or self.extended.get("SQLiteDB") is True
                or (isinstance(version, int) and version > 3)
                or os.path.exists(os.path.join(folder, "iTunesCDB"))
                or os.path.exists(os.path.join(folder, "iTunes Library.itlp"))):
            return "This iPod keeps its music in a newer kind of database (iPod nano 5th generation and later)"
        if generation in SHUFFLES:
            return "The iPod shuffle has a database of its own"
        return ""


# ------------------------------------------------------------------ tracks

# Where each of a track's fields is in its record (mhit), and its struct code;
# "t" is a date (seconds since 1904, in the iPod's time zone)
MHIT = [(name, int(off, 16), code) for name, off, code in (f.split(":") for f in """
visible:14:I filetype_marker:18:I type1:1c:B type2:1d:B compilation:1e:B rating:1f:B time_modified:20:t size:24:I
tracklen:28:i track_nr:2c:i tracks:30:i year:34:i bitrate:38:i samplerate_low:3c:H samplerate:3e:H volume:40:i
starttime:44:I stoptime:48:I soundcheck:4c:I playcount:50:I playcount2:54:I time_played:58:t cd_nr:5c:i cds:60:i
drm_userid:64:I time_added:68:t bookmark_time:6c:I dbid:70:Q checked:78:B app_rating:79:B BPM:7a:h
artwork_count:7c:H unk126:7e:H artwork_size:80:I unk132:84:I samplerate2:88:f time_released:8c:t unk144:90:H
explicit_flag:92:H unk148:94:I unk152:98:I
skipcount:9c:I last_skipped:a0:t has_artwork:a4:B skip_when_shuffling:a5:B remember_playback_position:a6:B flag4:a7:B
dbid2:a8:Q lyrics_flag:b0:B movie_flag:b1:B mark_unplayed:b2:B unk179:b3:B unk180:b4:I pregap:b8:I samplecount:bc:Q
unk196:c4:I postgap:c8:I unk204:cc:I mediatype:d0:I season_nr:d4:I episode_nr:d8:I unk220:dc:I unk224:e0:I
unk228:e4:I unk232:e8:I unk236:ec:I unk240:f0:I
unk244:f4:I gapless_data:f8:I unk252:fc:I gapless_track_flag:100:H gapless_album_flag:102:H mhii_link:160:I
""".split())]
MHIT_SIZE = 0x248
# A track's strings: the type of the record (mhod) each is in, in the order libgpod writes them
STRINGS = {"title": 1, "artist": 4, "album": 3, "filetype": 6, "comment": 8, "ipod_path": 2, "genre": 5,
           "category": 9, "composer": 12, "grouping": 13, "description": 14, "subtitle": 18, "tvshow": 19,
           "tvepisode": 20, "tvnetwork": 21, "albumartist": 22, "keywords": 24, "podcasturl": 15, "podcastrss": 16,
           "sort_artist": 23, "sort_title": 27, "sort_album": 28, "sort_albumartist": 29, "sort_composer": 30,
           "sort_tvshow": 31}
STRING_OF = {kind: name for name, kind in STRINGS.items()}
URLS = {15, 16}
CHAPTERS = 17


class _Layout:
    """Some of MHIT's fields, read or written in one go."""

    def __init__(self, fields, start, size):
        code, pos = "<", start
        for _name, off, kind in fields:
            code += f"{off - pos}x" + ("I" if kind == "t" else kind)
            pos = off + struct.calcsize("<" + ("I" if kind == "t" else kind))
        self.struct = struct.Struct(code + f"{start + size - pos}x")
        self.start, self.fields = start, fields


def _part(first, last):
    return _Layout([f for f in MHIT if first <= f[1] < last], first, last - first)


# (older databases have shorter records: each part is read if the record reaches there)
PARTS = [(0x9C, _part(0x10, 0x9C)), (0xF4, _part(0x9C, 0xF4)), (0x148, _part(0xF4, 0x104)),
         (0x184, _part(0x160, 0x164))]
MHIT_MASK = {"B": 0xFF, "H": 0xFFFF, "h": 0xFFFF, "I": U32, "i": U32, "Q": (1 << 64) - 1}


class Fields:
    """A track's fields, with libgpod's names (itdb.h's Itdb_Track): numbers,
    dates in Unix time, and strings (None: it hasn't any)."""

    __slots__ = [f.split(":")[0] for f in gpod.ITDB_TRACK_FIELDS.split()
                 if not f.split(":")[0].startswith(("reserved", "userdata"))] + ["chapters", "art"]

    def __init__(self):
        for name in self.__slots__:
            setattr(self, name, 0)
        for name in STRINGS:
            setattr(self, name, None)
        self.samplerate2 = 0.0
        self.visible = 1
        self.chapters = None   # its chapters' record, as it was read
        self.art = None        # its Picture


class PyTrack(gpod.IpodTrack):
    """One track in the iPod's database (ptr is its Fields)."""

    @property
    def t(self):
        return self.ptr

    def _get(self, name):
        return getattr(self.ptr, name) or ""

    def _set(self, name, value):
        setattr(self.ptr, name, str(value).partition("\0")[0] if value else None)


def _text(record):
    """An mhod's string (None if it isn't one)."""
    raw = record.fields.get("string_raw")
    if raw is None:
        return None
    utf8 = record.fields.get("url_format") or record.fields.get("string_encoding") == 2
    return raw.decode("utf-8" if utf8 else "utf-16-le", "replace").partition("\0")[0]


def _utf16(text):
    return text.encode("utf-16-le", "surrogatepass")


def _mhod(kind, body):
    return b"mhod" + struct.pack("<5I", 24, 24 + len(body), kind, 0, 0) + body


def _string(kind, text):
    if kind in URLS:
        return _mhod(kind, text.encode("utf-8", "replace"))
    raw = _utf16(text)
    return _mhod(kind, struct.pack("<4I", 1, len(raw), 1, 0) + raw)


def _record(magic, header_size, head, body=b""):
    """A record whose header (after its two lengths) starts with head."""
    header = magic + struct.pack("<2I", header_size, header_size + len(body)) + head
    return header.ljust(header_size, b"\0") + body


def _list(magic, items, header_size=92):
    """A list record: it has the number of its items, not its length."""
    return (magic + struct.pack("<2I", header_size, len(items))).ljust(header_size, b"\0") + b"".join(items)


def _contains(text, *words):
    return any(w in (text or "") for w in words)


# ------------------------------------------------------------------ playlists

class Playlist:
    """A playlist, with its tracks (Fields) in order."""

    def __init__(self, name, spl=None):
        self.name = name
        self.type = self.flag1 = self.flag2 = self.flag3 = 0
        self.timestamp = self.id = self.podcastflag = self.mhsd5_type = 0
        self.sortorder = 0
        self.spl = spl          # (settings, rules) as they're stored, or None if it isn't a smart playlist
        self.members = []
        self._count = {}        # (how many times each track is in it: to answer contains at once)

    is_master = property(lambda self: self.type == 1)
    is_podcasts = property(lambda self: self.podcastflag == 1)

    def add(self, track):
        self.members.append(track)
        self._count[id(track)] = self._count.get(id(track), 0) + 1

    def contains(self, track):
        return id(track) in self._count

    def remove(self, track):
        if self._count.pop(id(track), 0):
            self.members = [m for m in self.members if m is not track]

    def clear(self):
        self.members, self._count = [], {}


def _long_prefs():
    """The view settings every playlist has (libgpod's mk_long_mhod_id_playlist)."""
    words = [0] * 4 + [0x010084, 5, 9, 3, 0x120001, 0, 0, 0, 0xC80002, 0, 0, 0, 0x3C000D, 0, 0, 0, 0x7D0004, 0, 0, 0,
                       0x7D0003, 0, 0, 0, 0x640008, 0, 0, 0, 0x640017, 1, 0, 0, 0x500014, 1, 0, 0, 0x7D0015, 1]
    return _mhod(100, struct.pack(f"<{len(words)}I", *words).ljust(0x288 - 24, b"\0"))


LONG_PREFS = _long_prefs()


def _spl_bodies(rules, limit, order):
    """A smart playlist's settings and rules, as the iPod stores them."""
    pref = struct.pack("<5B3xI2B2x", 1, 1, 1 if limit else 0, SPL.SONGS, order & 0xFF, limit or 0, 0,
                       1 if order & 0x80000000 else 0).ljust(72, b"\0")
    body = b"SLst" + struct.pack(">3I", 0, len(rules), SPL.AND) + bytes(120)
    for field, action, value, units in rules:
        if units:
            values = (SPL.DATE, -abs(value), units, SPL.DATE, 0, 1)
        else:
            values = (value, 0, 1, value, 0, 1)
        body += struct.pack(">2I44xI", field, action, 0x44) + struct.pack(">QqQQqQ", *values) + bytes(20)
    return pref, body


def _spl_matches(track, rules, now):
    """Whether a track passes a smart playlist's rules (libgpod's itdb_splr_eval,
    for the fields and actions music-sync uses)."""
    for field, action, value, units in rules:
        have = {SPL.DATE_ADDED: track.time_added, SPL.LAST_PLAYED: track.time_played,
                SPL.PLAYCOUNT: track.playcount, SPL.MEDIA_KIND: track.mediatype}[field]
        since = now - abs(value) * units
        if not {SPL.IS: have == value, SPL.MORE_THAN: have > value, SPL.HAS: bool(have & value),
                SPL.IN_THE_LAST: have > since, SPL.NOT_IN_THE_LAST: have <= since}[action]:
            return False
    return True


SPL_ORDER = {SPL.RECENTLY_ADDED: lambda t: -t.time_added, SPL.MOST_PLAYED: lambda t: -t.playcount,
             SPL.RECENTLY_PLAYED: lambda t: -t.time_played, SPL.LEAST_RECENTLY_PLAYED: lambda t: t.time_played}


# ------------------------------------------------------------------ cover art

# (the picture files, F1028_1.ithmb and so on, are full at this size: libgpod starts another)
ITHMB_MAX = 256_000_000


class Picture:
    """A picture in ArtworkDB (mhii) and its sizes."""

    __slots__ = ("id", "meta", "size", "thumbs", "source")

    def __init__(self, source=None, size=0):
        self.id = 0
        self.meta = bytes(20)   # its header from 0x1C to 0x30, as it was read (rating, dates)
        self.size = size        # of the image it was made from, plus 1
        self.source = source    # the image it's to be made from, until it's made
        self.thumbs = []        # [Thumb]


class Thumb:
    """One size of a picture: where it is, and how it's placed in its square."""

    __slots__ = ("format", "file", "offset", "size", "vpad", "hpad", "height", "width")

    def __init__(self, fmt, file, offset, size, vpad, hpad, height, width):
        self.format, self.file, self.offset, self.size = fmt, file, offset, size
        self.vpad, self.hpad, self.height, self.width = vpad, hpad, height, width


def _image_size(path):
    """(width, height) of an image: from a JPEG's header, or else from ffprobe."""
    with open(path, "rb") as f:
        data = f.read(1 << 16)
    pos = 2
    while data[:2] == b"\xff\xd8" and pos + 9 <= len(data) and data[pos] == 0xFF:
        marker, length = data[pos + 1], int.from_bytes(data[pos + 2:pos + 4], "big")
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            return struct.unpack(">2H", data[pos + 5:pos + 9])[::-1]
        pos += 2 + length
    from .media import _ffprobe
    s = (_ffprobe(path, "-select_streams", "v:0", "-show_entries", "stream=width,height").get("streams") or [{}])[0]
    return int(s.get("width") or 0), int(s.get("height") or 0)


def _fit(width, height, fmt):
    """The size of an image in a format's square (libgpod's
    ithumb_writer_scale_and_crop)."""
    across, down = fmt.width / width, fmt.height / height
    if fmt.crop or across == down:
        return fmt.width, fmt.height
    if across < down:
        return fmt.width, min(-int(-height * across // 1), fmt.height)
    return min(-int(-width * down // 1), fmt.width), fmt.height


def _pack(rgb, fmt):
    """24-bit pixels to the iPod's 16-bit ones (without a loop over them:
    each byte of the result is an OR of two whole columns)."""
    red, green, blue = rgb[0::3], rgb[1::3], rgb[2::3]
    T = artwork_formats.ThumbFormat
    if fmt.pixel_format in (T.RGB565_LE, T.RGB565_BE):
        tables = ([v & 0xF8 for v in range(256)], [v >> 5 for v in range(256)],
                  [(v & 0x1C) << 3 for v in range(256)])
    else:
        tables = ([0x80 | (v >> 3) << 2 for v in range(256)], [v >> 6 for v in range(256)],
                  [(v & 0x38) << 2 for v in range(256)])
    red_high, green_high, green_low = (bytes(t) for t in tables)

    def both(a, b):
        return (int.from_bytes(a, "big") | int.from_bytes(b, "big")).to_bytes(len(a), "big")

    high = both(red.translate(red_high), green.translate(green_high))
    low = both(green.translate(green_low), blue.translate(bytes(v >> 3 for v in range(256))))
    out = bytearray(2 * len(high))
    big = fmt.pixel_format in (T.RGB565_BE, T.RGB555_BE)
    out[0::2], out[1::2] = (high, low) if big else (low, high)
    return bytes(out)


def render(path, formats):
    """An image in every format: [(pixels, vertical and horizontal padding,
    height, width as ArtworkDB has them)], or None if ffmpeg can't read it.
    One ffmpeg makes them all, stacked in a single picture."""
    try:
        width, height = _image_size(path)
        if not width or not height:
            return None
        across = max(artwork_formats.aligned_width(f) for f in formats)
        graph = [f"[0:v]split={len(formats)}" + "".join(f"[i{n}]" for n in range(len(formats)))]
        placed = []
        for n, fmt in enumerate(formats):
            w, h = _fit(width, height, fmt)
            x, y = (fmt.width - w) // 2, (fmt.height - h) // 2
            placed.append((y, x, h, w))
            scale = f"scale={w}:{h}:flags={SCALER}" if not fmt.crop else \
                f"scale={w}:{h}:force_original_aspect_ratio=increase:flags={SCALER},crop={w}:{h}"
            colour = "0x" + bytes(fmt.back_color).hex()
            graph.append(f"[i{n}]{scale},format=rgb24,pad={across}:{fmt.height}:{x}:{y}:{colour}[o{n}]")
        graph.append("".join(f"[o{n}]" for n in range(len(formats)))
                     + (f"vstack=inputs={len(formats)}" if len(formats) > 1 else "null") + "[out]")
        how = {k: v for k, v in system.background_process_kwargs().items()     # (what it writes is pixels, not text)
               if k not in ("encoding", "errors", "text", "universal_newlines")}
        r = subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-i", path, "-filter_complex",
                            ";".join(graph), "-map", "[out]", "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24",
                            "pipe:1"], stdin=subprocess.DEVNULL, capture_output=True, timeout=300, check=False, **how)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None
    if r.returncode or len(r.stdout) != 3 * across * sum(f.height for f in formats):
        return None
    out, pos = [], 0
    for fmt, (y, x, h, w) in zip(formats, placed):
        rows, pos = r.stdout[pos:pos + 3 * across * fmt.height], pos + 3 * across * fmt.height
        wide = artwork_formats.aligned_width(fmt)
        if wide != across:
            rows = b"".join(rows[n:n + 3 * wide] for n in range(0, len(rows), 3 * across))
        out.append((_pack(rows, fmt), y, x, h + y, w + x))
    return out


# (of ffmpeg's ways to scale, the nearest to the one libgpod uses, GdkPixbuf's: measured)
SCALER = "area+accurate_rnd+full_chroma_int+full_chroma_inp"


class Ithmb:
    """The iPod's picture files, for one save: where there's room in them, and
    what has to be undone if the save fails.

    A picture is only written where no picture of the database on the iPod is
    (taken), unless reuse is set because the iPod hasn't room for both."""

    def __init__(self, folder, formats, on_ipod, wanted, reuse):
        self.folder = folder
        self.slot = {f.format_id: artwork_formats.image_data_size(f) for f in formats}
        self.sizes = {}
        for name in os.listdir(folder) if os.path.isdir(folder) else []:
            if re.fullmatch(r"F\d+_\d+\.ithmb", name, re.I):
                self.sizes[name] = os.path.getsize(os.path.join(folder, name))
        self._case = {name.lower(): name for name in self.sizes}
        self.before = dict(self.sizes)
        self.open = {}
        self.taken = {}     # {file: slots that mustn't be written}
        self.odd = set()    # files with pictures that aren't one after another: they're left as they are
        kept = {}
        for thumb in wanted if reuse else itertools.chain(on_ipod, wanted):
            self._take(thumb)
        for thumb in wanted:
            kept.setdefault(self.name(thumb.file), set()).add(thumb.offset)
        # Files every picture leaves in this save: not written to, so they go away whole
        self.leaving = set() if reuse else {name for name in self.taken if name not in kept}
        self._next = {}

    def name(self, file):
        return self._case.get(file.lower(), file)

    def _take(self, thumb):
        slot, name = self.slot[thumb.format], self.name(thumb.file)
        if thumb.offset % slot or thumb.size != slot:
            self.odd.add(name)
        self.taken.setdefault(name, set()).add(thumb.offset // slot)

    def free(self, fmt):
        """The first place with room for a picture: (file, its place)."""
        start = self._next.get(fmt, (1, 0))
        for number in itertools.count(start[0]):
            name = self.name(f"F{fmt}_{number}.ithmb")
            if name in self.odd or name in self.leaving:
                continue
            taken = self.taken.setdefault(name, set())
            first = start[1] if number == start[0] else 0
            for place in range(first, -(-ITHMB_MAX // self.slot[fmt])):
                if place not in taken:
                    self._next[fmt] = (number, place)
                    return name, place
        raise AssertionError("unreachable")

    def _file(self, name):
        if name not in self.open:
            path = os.path.join(self.folder, name)
            os.makedirs(self.folder, exist_ok=True)
            self.open[name] = transaction.retry(open, path, "r+b" if name in self.sizes else "w+b")
            self._case.setdefault(name.lower(), name)
            self.sizes.setdefault(name, 0)
        return self.open[name]

    def write(self, fmt, data):
        """Put a picture in the files; returns (file, offset)."""
        name, place = self.free(fmt)
        f, offset = self._file(name), place * self.slot[fmt]
        if offset > self.sizes[name]:
            f.seek(self.sizes[name])
            f.write(bytes(offset - self.sizes[name]))
        f.seek(offset)
        f.write(data)
        self.sizes[name] = max(self.sizes[name], offset + len(data))
        self.taken[name].add(place)
        return name, offset

    def read(self, name, offset, size):
        if name not in self.sizes:
            return b""
        f = self._file(name)
        f.seek(offset)
        return f.read(size)

    def compact(self, thumbs):
        """Move the last pictures into the places that are free, so the files
        are no longer than they need (as libgpod leaves them)."""
        for fmt, slot in self.slot.items():
            uses = {}
            for t in thumbs:
                if t.format == fmt and self.name(t.file) not in self.odd:
                    uses.setdefault((int(re.findall(r"\d+", t.file)[-1]), t.offset // slot), []).append(t)
            for at in sorted(uses, reverse=True):
                name, place = self.free(fmt)
                if (int(re.findall(r"\d+", name)[-1]), place) >= at:
                    break
                old = uses[at][0]
                data = self.read(self.name(old.file), old.offset, slot)
                if len(data) != slot:
                    break   # (the file is shorter than its list says: leave it alone)
                file, offset = self.write(fmt, data)
                for t in uses[at]:
                    t.file, t.offset = file, offset

    def flush(self):
        for f in self.open.values():
            f.flush()
            os.fsync(f.fileno())

    def finish(self, thumbs):
        """After the save: cut off what's past the last picture of each file,
        and delete the files left without any."""
        end = {}
        for t in thumbs:
            name = self.name(t.file)
            end[name] = max(end.get(name, 0), t.offset + t.size)
        self._tidy({name: end.get(name, 0) for name in self.sizes
                    if int(name.split("_")[0][1:]) in self.slot})

    def undo(self):
        """After a save that failed: the files as long as they were."""
        self._tidy({name: self.before.get(name, 0) for name in self.open})

    def _tidy(self, sizes):
        for name, size in sizes.items():
            f, path = self.open.pop(name, None), os.path.join(self.folder, name)
            try:
                if f:
                    f.close()
                if not size:
                    transaction.retry(os.remove, path)
                elif size < os.path.getsize(path):
                    transaction.retry(os.truncate, path, size)
            except OSError:
                pass   # (only room: the next save tries again)

    def close(self):
        for f in self.open.values():
            try:
                f.close()
            except OSError:
                pass
        self.open = {}


# ------------------------------------------------------------------ the database

HEADER = [("id", 0x18, "Q"), ("platform", 0x20, "H"), ("unk_0x22", 0x22, "H"), ("id_0x24", 0x24, "Q"),
          ("lang", 0x46, "H"), ("pid", 0x48, "Q"), ("unk_0x50", 0x50, "I"), ("unk_0x54", 0x54, "I"),
          ("tzoffset", 0x6C, "I"), ("audio_language", 0xA0, "H"), ("subtitle_language", 0xA2, "H"),
          ("unk_0xa4", 0xA4, "H"), ("unk_0xa6", 0xA6, "H"), ("unk_0xa8", 0xA8, "H")]   # (mhbd)


class Database:
    """What's in iTunesDB and ArtworkDB, in memory."""

    def __init__(self, mountpoint, device):
        self.mountpoint, self.device = mountpoint, device
        self.shift = device_timezone_shift(mountpoint)
        self.head = {name: 0 for name, _off, _code in HEADER}
        self.head.update(id=_random_id(), pid=_random_id(), lang=0x656E, platform=1)
        self.tracks, self.playlists, self.special = [], [], []   # (special: the lists of mhsd type 5)
        self.genius = b""
        self.dbids = set()
        self.formats = device.formats()

    # Dates: the iPod keeps its own time zone's, from 1904; 0 is "never"

    def unix(self, mac):
        return mac - MAC_EPOCH - self.shift if mac else 0

    def mac(self, when):
        return int(when + MAC_EPOCH + self.shift) & U32 if when else 0

    @property
    def master(self):
        if not self.playlists or not self.playlists[0].is_master:
            raise GpodError("the iPod's database has no main playlist")
        return self.playlists[0]

    def add_track(self, t):
        """libgpod's itdb_track_add: what every track must have."""
        t.mark_unplayed = t.mark_unplayed or 1
        mp3 = _contains(t.filetype, "MPEG", "MP3", "mpeg", "mp3")
        mp4 = _contains(t.filetype, "AAC", "MP4", "M4A", "aac", "mp4", "m4a")
        book = _contains(t.filetype, "Audible", "audible", "Book", "book")
        t.unk126 = t.unk126 or (0xFFFF if mp3 or (mp4 and not book) else 1 if mp4 else 0)
        t.unk144 = t.unk144 or (0x0C if mp3 else 0x29 if mp4 and book else 0x33 if mp4 else 0)
        if not t.mediatype and self.device.supports_video():
            t.mediatype = 2 if _contains(t.filetype, "M4V", "MP4", "MP4V", "m4v", "mp4", "mp4v", "MOV", "mov") else 1
        t.samplerate2 = float(t.samplerate)
        if not t.dbid:
            t.dbid = _random_id()
            while t.dbid in self.dbids:
                t.dbid = _random_id()
            t.dbid2 = t.dbid
        t.dbid2 = t.dbid2 or t.dbid
        self.dbids.add(t.dbid)
        self.tracks.append(t)

    def add_playlist(self, pl):
        if not pl.id:
            pl.id = _random_id()
        pl.sortorder = pl.sortorder or 1
        pl.timestamp = pl.timestamp or int(time.time())
        self.playlists.append(pl)

    # Reading

    def read(self):
        with transaction.retry(open, _on(self.mountpoint, ITUNESDB), "rb") as f:
            root = itdb_parser.parse_itunesdb(f.read())
        head = root.raw_header.ljust(244, b"\0")
        for name, off, code in HEADER:
            self.head[name] = struct.unpack_from("<" + code, head, off)[0]
        parts = {}
        for section in root.children:
            parts.setdefault(section.fields["mhsd_type"], section)
        if 1 not in parts or not parts[1].children:
            raise GpodError("it has no list of tracks")
        lists = parts.get(3) or parts.get(2)
        if lists is None or not lists.children:
            raise GpodError("it has no playlists")
        by_id = {}
        plays = self._play_counts()
        for n, record in enumerate(parts[1].children[0].children):
            t = self._read_track(record)
            if n < len(plays):
                self._merge_plays(t, plays[n])
            self.add_track(t)
            by_id[record.fields["track_id"]] = t
        for record in lists.children[0].children:
            self.add_playlist(self._read_playlist(record, by_id))
        if 5 in parts:
            raw = parts[5].raw_bytes
            at = parts[5].header_len
            if raw[at:at + 4] == b"mhlp":
                self.special = [self._read_playlist(r, by_id)
                                for r in itdb_parser._parse_mhlp(raw, at, len(raw)).children]
        if 9 in parts:
            self.genius = parts[9].raw_bytes[parts[9].header_len:].partition(b"\0")[0]
        self.master   # (there must be one)
        self._read_on_the_go()
        if self.formats:
            self._read_artwork()

    def _read_track(self, record):
        if record.header_len < 0x9C:
            raise GpodError("its track records are too short")
        t = Fields()
        head = record.raw_header
        for needs, part in PARTS:
            if record.header_len >= needs:
                for (name, _off, code), value in zip(part.fields, part.struct.unpack_from(head, part.start)):
                    setattr(t, name, self.unix(value) if code == "t" else value)
        t.last_skipped &= U32
        t.id = record.fields["track_id"]
        t.transferred = 1
        for mhod in record.children:
            kind = mhod.fields["mhod_type"]
            if kind in STRING_OF:
                text = _text(mhod)
                if text is not None:
                    setattr(t, STRING_OF[kind], text)
            elif kind == CHAPTERS:
                t.chapters = mhod.raw_bytes
        return t

    def _read_playlist(self, record, by_id):
        head = record.raw_header.ljust(0x6C, b"\0")
        pl = Playlist(None)
        pl.type, pl.flag1, pl.flag2, pl.flag3, stamp, pl.id = struct.unpack_from("<4BIQ", head, 0x14)
        pl.podcastflag, pl.sortorder = struct.unpack_from("<HI", head, 0x2A)
        pl.mhsd5_type = struct.unpack_from("<H", head, 0x50)[0]
        pl.timestamp = self.unix(stamp)
        pref = rules = None
        found = []
        for child in record.children:
            if child.magic == b"mhip":
                place = next((m.fields["raw_body"] for m in child.children if m.fields["mhod_type"] == 100), None)
                if place is not None and len(place) >= 4:
                    found.append((struct.unpack_from("<i", place)[0], child.fields["track_id"]))
                continue
            kind = child.fields["mhod_type"]
            if kind == 1:
                pl.name = _text(child) if _text(child) is not None else pl.name
            elif kind == 50:
                pref = child.fields.get("raw_body")
            elif kind == 51:
                rules = child.fields.get("raw_body")
        if pref is not None or rules is not None:
            pl.spl = (pref or bytes(72), rules or b"SLst" + bytes(132))
        if pl.name is None:
            pl.name = "Master-PL" if pl.is_master else "Podcasts" if pl.is_podcasts else "Playlist"
        for _place, track_id in sorted(found, key=lambda f: f[0]):
            if track_id in by_id:
                pl.add(by_id[track_id])
        return pl

    def _side_file(self, name, magic, least_header, least_entry):
        """The entries of one of the small files Apple's firmware leaves next
        to the database: [bytes], and struct's byte order. None if there's no
        such file."""
        try:
            with transaction.retry(open, os.path.join(_on(self.mountpoint, ITUNES_DIR), name), "rb") as f:
                data = f.read()
        except FileNotFoundError:
            return None
        order = "<" if data[:4] == magic else ">" if data[:4] == magic[::-1] else None
        if order is None or len(data) < 16:
            raise GpodError(f"“{name}” isn't what it should be")
        header, size, count = struct.unpack_from(order + "3I", data, 4)
        if header < least_header or size < least_entry or header + size * count > len(data):
            raise GpodError(f"“{name}” is damaged")
        return [data[header + n * size:header + (n + 1) * size] for n in range(count)], order

    def _play_counts(self):
        """The plays Apple's firmware counted since the last sync, by track."""
        path = os.path.join(_on(self.mountpoint, ITUNES_DIR), "Play Counts")
        if not os.path.exists(path) or os.path.getsize(path) < 0x60:
            return []
        entries, order = self._side_file("Play Counts", b"mhdp", 0x60, 0x0C)
        out = []
        for e in entries:
            words = struct.unpack_from(f"{order}{min(len(e), 0x1C) // 4}I", e)
            out.append({"plays": words[0], "played": self.unix(words[1]), "bookmark": words[2],
                        "rating": words[3] & 0xFF if len(words) > 3 else None,
                        "skips": words[5] if len(words) > 6 else 0})
        return out

    @staticmethod
    def _merge_plays(t, new):
        if new["rating"] is not None and new["rating"] != t.rating:
            t.app_rating, t.rating = t.rating, new["rating"]
        t.time_played = new["played"] or t.time_played
        t.bookmark_time = new["bookmark"] or t.bookmark_time
        t.playcount = (t.playcount + new["plays"]) & U32
        if new["plays"]:
            t.mark_unplayed = 1
        t.recent_playcount = new["plays"]
        t.skipcount = (t.skipcount + new["skips"]) & U32
        t.recent_skipcount = new["skips"]

    def _read_on_the_go(self):
        """The playlists made on the iPod itself, as normal ones. One that's
        damaged only goes as far as it can be read (as with libgpod)."""
        for n in itertools.count():
            try:
                found = self._side_file("OTGPlaylistInfo" + (f"_{n}" if n else ""), b"mhpo", 0x14, 4)
            except GpodError:
                return
            if found is None:
                return
            entries, order = found
            if not entries:
                continue
            pl = Playlist(f"OTG Playlist {n + 1}")
            self.add_playlist(pl)
            for e in entries:
                place = struct.unpack_from(order + "I", e)[0]
                if place >= len(self.tracks):
                    return
                pl.add(self.tracks[place])

    def _read_artwork(self):
        """Give each track its picture: by its dbid, then by its link."""
        path = _on(self.mountpoint, ARTWORK_DIR + "/ArtworkDB")
        try:
            with transaction.retry(open, path, "rb") as f:
                root = parse_artworkdb(f.read())
        except FileNotFoundError:
            return
        except PyGpodError:
            return   # (damaged: the tracks go without pictures, as with libgpod; Redo Cover Art makes them again)
        known = {f.format_id for f in self.formats}
        by_dbid = {t.dbid: t for t in self.tracks}
        by_id = {}
        for section in root.children:
            for record in section.children[0].children if section.fields["mhsd_type"] & 0xFFFF == 1 \
                    and section.children else []:
                art = Picture()
                art.id = record.fields["image_id"]
                art.meta = record.raw_header[0x1C:0x30].ljust(20, b"\0")
                art.size = struct.unpack_from("<I", record.raw_header.ljust(0x34, b"\0"), 0x30)[0]
                for box in record.children:
                    mhni = box if box.magic == b"mhni" else next(iter(box.children), None)
                    if mhni is None or box.fields.get("mhod_type", 2) != 2 or mhni.fields["format_id"] not in known:
                        continue
                    f = mhni.fields
                    name = next((c.fields["string"] for c in mhni.children if c.fields.get("string")), "")
                    name = name.replace(":", "/").strip("/")
                    if not re.fullmatch(r"F\d+_\d+\.ithmb", name, re.I):
                        continue
                    art.thumbs.append(Thumb(f["format_id"], name, f["ithumb_offset"], f["image_size"],
                                            f.get("vertical_padding", 0), f.get("horizontal_padding", 0),
                                            f.get("image_height", 0), f.get("image_width", 0)))
                by_id[art.id] = art
                owner = by_dbid.get(record.fields["song_id"])
                if owner is not None:
                    owner.art = art
        for t in self.tracks:
            if t.mhii_link:
                if t.mhii_link in by_id:
                    t.art = by_id[t.mhii_link]
                else:
                    self.remove_cover(t)

    # Cover art

    def set_cover(self, t, image):
        try:
            size = os.stat(image).st_size
        except OSError:
            self.remove_cover(t)
            return
        t.art = Picture(image, (size + 1) & U32)
        t.artwork_size, t.artwork_count, t.has_artwork = size, 1, 1

    @staticmethod
    def remove_cover(t):
        t.art = None
        t.artwork_size = t.artwork_count = t.mhii_link = 0
        t.has_artwork = 2

    def _pictures(self):
        """The pictures in use, each once, in the tracks' order."""
        return list({id(t.art): t.art for t in self.tracks if t.art}.values())

    def _thumbs(self):
        return [th for art in self._pictures() for th in art.thumbs]

    def _share_covers(self):
        """On the iPods that take it, tracks of the same album with the same
        new cover have one picture."""
        if not self.device.sparse_artwork():
            return
        first = {}
        for t in self.tracks:
            if t.art and t.art.source:
                t.art = first.setdefault((t.album or "", t.art.source), t.art)

    def _make_covers(self, files):
        """Make the new pictures, and put them in the picture files."""
        waiting = {}
        for art in self._pictures():
            if art.source:
                waiting.setdefault(art.source, []).append(art)
        sources = list(waiting)
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(8, os.cpu_count() or 1)) as pool:
            for n in range(0, len(sources), 32):   # (a few at a time: they take room in memory)
                batch = sources[n:n + 32]
                for source, made in zip(batch, pool.map(lambda s: render(s, self.formats), batch)):
                    for art in waiting[source]:
                        art.source = None
                        for fmt, (data, y, x, h, w) in zip(self.formats, made or []):
                            name, offset = files.write(fmt.format_id, data)
                            # (libgpod lists them last format first)
                            art.thumbs.insert(0, Thumb(fmt.format_id, name, offset, len(data), y, x, h, w))
        for t in self.tracks:
            if t.art and not t.art.thumbs:   # (an image nothing can read)
                self.remove_cover(t)

    def _number_covers(self):
        """Pictures are numbered from 100, in the tracks' order; returns
        [(picture, the dbid of its track)]."""
        out, sparse, seen = [], self.device.sparse_artwork(), {}
        for t in self.tracks:
            if not t.art:
                t.mhii_link = 0
                continue
            if not sparse or id(t.art) not in seen:
                seen[id(t.art)] = 100 + len(out)
                out.append((t.art, t.dbid))
            t.mhii_link = seen[id(t.art)]
        return out

    def _artwork_bytes(self):
        items = []
        for n, (art, dbid) in enumerate(self._number_covers()):
            sizes = []
            for th in art.thumbs:
                raw = _utf16(":" + th.file)
                pad = -(36 + len(raw)) % 4
                name = _record(b"mhod", 24, struct.pack("<HBB8x", 3, 0, pad),
                               struct.pack("<IB7x", len(raw), 2) + raw + bytes(pad))
                mhni = _record(b"mhni", 0x4C, struct.pack("<4I4H", 1, th.format, th.offset, th.size, th.vpad & 0xFFFF,
                                                          th.hpad & 0xFFFF, th.height & 0xFFFF, th.width & 0xFFFF),
                               name)
                sizes.append(_record(b"mhod", 24, struct.pack("<H", 2), mhni))
            items.append(_record(b"mhii", 0x98, struct.pack("<2IQ", len(sizes), 100 + n, dbid) + art.meta
                                 + struct.pack("<I", art.size & U32), b"".join(sizes)))
        files = [_record(b"mhif", 0x7C, struct.pack("<3I", 0, f.format_id, f.width * f.height * 2))
                 for f in self.formats]
        sections = b"".join(_record(b"mhsd", 0x60, struct.pack("<I", kind), body) for kind, body in
                            ((1, _list(b"mhli", items)), (2, _list(b"mhla", [])), (3, _list(b"mhlf", files))))
        head = struct.pack("<5I16xB", 0, 2, 3, 0, 99 + len(items) if items else 0, 2)
        return _record(b"mhfd", 0x84, head, sections)

    # Writing

    def _numbers(self, key):
        """Number albums, artists or composers from 1, in the order they come:
        ({track: number}, [the first track of each])."""
        seen, number, first = {}, {}, []
        for t in self.tracks:
            k = key(t)
            if k is None:
                continue
            if k not in seen:
                seen[k] = len(seen) + 1
                first.append(t)
            number[id(t)] = seen[k]
        return number, first

    def _album_key(self):
        """What tells albums apart (libgpod's itdb_album_equal): the show, the
        album, and its album artist or else its artist."""
        def key(t):
            if t.album is None:
                return None
            return (t.tvshow, t.album, t.albumartist is None,
                    t.albumartist if t.albumartist is not None else t.artist)
        return key

    def _track_bytes(self, t, number, ids):
        record = bytearray(MHIT_SIZE)
        values = []
        for name, _off, code in MHIT:
            value = getattr(t, name)
            if code == "t":
                value = self.mac(value)
            elif code == "f":
                value = float(value)
            else:
                value = int(value) & MHIT_MASK[code]
                if code in "hi" and value > MHIT_MASK[code] >> 1:
                    value -= MHIT_MASK[code] + 1
            values.append(value)
        WHOLE.struct.pack_into(record, WHOLE.start, *values)
        record[0x78] = 1 if t.checked else 0
        struct.pack_into("<I", record, 0x10, number)
        struct.pack_into("<IQI", record, 0x120, ids[0].get(id(t), 0), self.head["id_0x24"], t.size & U32)
        struct.pack_into("<Q", record, 0x134, 0x808080808080)
        if t.mediatype & 0xC00000:   # (books: EPUB and PDF)
            struct.pack_into("<2H", record, 0x148, 1, 1)
        struct.pack_into("<I", record, 0x168, 1)
        struct.pack_into("<I", record, 0x1E0, ids[1].get(id(t), 0))
        struct.pack_into("<I", record, 0x1F4, ids[2].get(id(t), 0))
        mhods = [_string(kind, getattr(t, name)) for name, kind in STRINGS.items() if getattr(t, name)]
        if t.chapters:
            mhods.append(t.chapters)
        body = b"".join(mhods)
        record[:16] = b"mhit" + struct.pack("<3I", MHIT_SIZE, MHIT_SIZE + len(body), len(mhods))
        return bytes(record) + body

    @staticmethod
    def _member(track_id, place, group=0, own=0):
        return _record(b"mhip", 76, struct.pack("<6I", 1, 0, own, track_id, 0, group),
                       _mhod(100, struct.pack("<5I", place, 0, 0, 0, 0)))

    def _playlist_bytes(self, pl, kind, number, counter, indexes):
        """A playlist's record. kind: its section (2, 3 or 5): in 3, the
        Podcasts playlist has its episodes in groups, by show."""
        mhods = [_string(1, pl.name or ""), LONG_PREFS]
        if not pl.name:
            mhods[0] = _mhod(1, struct.pack("<4I", 1, 0, 1, 0))
        if pl.is_master and pl.members:
            mhods += indexes
        elif pl.spl:
            mhods += [_mhod(50, pl.spl[0]), _mhod(51, pl.spl[1])]
        items = []
        if kind == 3 and pl.is_podcasts:
            shows = {}
            for t in pl.members:
                shows.setdefault(t.album or "", []).append(t)
            for show, episodes in shows.items():
                group = next(counter)
                title = _string(1, show) if show else _mhod(1, struct.pack("<4I", 1, 0, 1, 0))
                items.append(_record(b"mhip", 76, struct.pack("<6I", 1, 256, group, 0, 0, 0), title))
                for t in episodes:
                    own = next(counter)
                    items.append(self._member(number[id(t)], own, group, own))
        elif kind != 5:
            items = [self._member(number[id(t)], place) for place, t in enumerate(pl.members)]
        head = struct.pack("<2I4BIQI2HI", len(mhods), len(items), pl.type, pl.flag1, pl.flag2, pl.flag3,
                           self.mac(pl.timestamp), pl.id, 0, 1, pl.podcastflag, pl.sortorder)
        if kind == 5:
            head += bytes(32) + struct.pack("<2HI", pl.mhsd5_type, pl.mhsd5_type, 1 if pl.mhsd5_type in (6, 7) else 0)
        return _record(b"mhyp", 108, head, b"".join(mhods) + b"".join(items))

    def _indexes(self):
        """The main playlist's sort orders (mhod 52), and where each letter
        starts in them (mhod 53)."""
        entries = [sortindex.SortEntry(*(getattr(t, name) or "" for name in (
            "title", "artist", "album", "genre", "composer", "sort_title", "sort_artist", "sort_album",
            "sort_composer")), t.track_nr, t.cd_nr) for t in self.master.members]
        out = []
        for kind, places, letters in sortindex.build_indexes(entries):
            out += [_mhod(52, sortindex.mhod52_body(kind, places)), _mhod(53, sortindex.mhod53_body(kind, letters))]
        return out

    def order_tracks(self):
        """Tracks go in the main playlist's order, the rest after them (the
        On-The-Go playlists count on it)."""
        first = {id(t): t for t in self.master.members}
        self.tracks = list(first.values()) + [t for t in self.tracks if id(t) not in first]

    def to_bytes(self):
        number = {id(t): 52 + n for n, t in enumerate(self.tracks)}
        albums, artists, composers = (self._numbers(k) for k in (
            self._album_key(), lambda t: t.artist, lambda t: t.composer))
        ids = albums[0], artists[0], composers[0]
        counter = itertools.count(52 + len(self.tracks))
        indexes = self._indexes() if self.master.members else []

        def album(n, t):
            mhods = [_string(kind, text) for kind, text in (
                (200, t.album), (201, t.albumartist or t.artist), (202, t.sort_albumartist or t.sort_artist)) if text]
            return _record(b"mhia", 88, struct.pack("<2IQI", len(mhods), n, _random_id(), 2), b"".join(mhods))

        def artist(n, t):
            mhods = [_string(300, t.artist)] if t.artist else []
            return _record(b"mhii", 80, struct.pack("<2IQI", len(mhods), n, _random_id(), 2), b"".join(mhods))

        def playlists(kind):
            return _list(b"mhlp", [self._playlist_bytes(pl, kind, number, counter, indexes)
                                   for pl in (self.special if kind == 5 else self.playlists)])

        sections = [(1, _list(b"mhlt", [self._track_bytes(t, number[id(t)], ids) for t in self.tracks])),
                    (3, playlists(3)), (2, playlists(2)),
                    (4, _list(b"mhla", [album(n, t) for n, t in enumerate(albums[1], 1)])),
                    (8, _list(b"mhli", [artist(n, t) for n, t in enumerate(artists[1], 1)])),
                    (6, _list(b"mhlt", [])), (10, _list(b"mhlt", [])), (5, playlists(5))]
        if self.genius:
            sections.append((9, self.genius))
        body = b"".join(_record(b"mhsd", 96, struct.pack("<I", kind), data) for kind, data in sections)
        head = bytearray(_record(b"mhbd", 244, struct.pack("<3I", 1, 0x30, len(sections)), body)[:244])
        for name, off, code in HEADER:
            struct.pack_into("<" + code, head, off, self.head[name])
        data = bytes(head) + body
        if self.device.signed():
            guid = gpod._firewire_id(self.device.get("FirewireGuid"))
            if not guid:
                raise GpodError("the iPod's FireWire ID isn't known, and it only takes a signed database")
            data = compute_hash58(data[:0x30] + struct.pack("<H", 1) + data[0x32:], guid)
        return data

    def save(self, on_ipod):
        """Write everything on the iPod, all of it or nothing. on_ipod: the
        pictures the database there has. Returns the ones it has now."""
        self.order_tracks()
        self._share_covers()
        folder = _on(self.mountpoint, ITUNES_DIR)
        change = transaction.Transaction(self.mountpoint)
        files = None
        try:
            if self.formats:
                files = Ithmb(_on(self.mountpoint, ARTWORK_DIR), self.formats, on_ipod, self._thumbs(),
                              self._short_of_room(on_ipod))
                self._make_covers(files)
                files.compact(self._thumbs())
                files.flush()
                os.makedirs(files.folder, exist_ok=True)
                change.stage_bytes(os.path.join(files.folder, "ArtworkDB"), self._artwork_bytes())
            change.stage_bytes(os.path.join(folder, "iTunesDB"), self.to_bytes())
            plays = os.path.join(folder, "Play Counts")
            if os.path.exists(plays):
                with transaction.retry(open, plays, "rb") as f:
                    change.stage_bytes(plays + ".bak", f.read())
                change.delete_on_commit(plays)
            for name in ("OTGPlaylistInfo", "iTunesShuffle", "iTunesStats"):
                if os.path.exists(os.path.join(folder, name)):
                    change.delete_on_commit(os.path.join(folder, name))
            change.commit()
        except BaseException:
            if not (change.journal_written or transaction.interrupted_commit(self.mountpoint)):
                change.abort()
                if files:
                    files.undo()
            elif files:
                files.close()   # (the next time the iPod is opened, the save is finished)
            raise
        thumbs = [(th.format, th.file, th.offset, th.size) for th in self._thumbs()]
        if files:
            files.finish(self._thumbs())
            self._close_gaps()
            thumbs = [(th.format, th.file, th.offset, th.size) for th in self._thumbs()]
        return [Thumb(*th, 0, 0, 0, 0) for th in thumbs]

    def _short_of_room(self, on_ipod):
        """Whether the iPod hasn't room for the new pictures beside the ones
        they replace: then they're written over them, as libgpod does."""
        new = len({(id(t.art)) for t in self.tracks if t.art and t.art.source})
        need = new * sum(artwork_formats.image_data_size(f) for f in self.formats)
        if not need or not on_ipod:
            return False
        database = _on(self.mountpoint, ITUNESDB)
        other = 3 * os.path.getsize(database) if os.path.exists(database) else 0
        return shutil.disk_usage(self.mountpoint).free < need + other + (16 << 20)

    def _close_gaps(self):
        """The places of the pictures that went away could only be used once
        the new database was on the iPod: move the last pictures there now.
        If it can't be done it only takes some room until the next save."""
        thumbs = self._thumbs()
        old = [(th.file, th.offset) for th in thumbs]
        files = Ithmb(_on(self.mountpoint, ARTWORK_DIR), self.formats, thumbs, thumbs, False)
        change = transaction.Transaction(self.mountpoint)
        try:
            files.compact(thumbs)
            if [(th.file, th.offset) for th in thumbs] == old:
                files.close()
                return
            files.flush()
            change.stage_bytes(os.path.join(files.folder, "ArtworkDB"), self._artwork_bytes())
            change.commit()
            files.finish(thumbs)
        except (OSError, PyGpodError):
            if change.journal_written or transaction.interrupted_commit(self.mountpoint):
                files.close()
                return
            for th, (file, offset) in zip(thumbs, old):
                th.file, th.offset = file, offset
            change.abort()
            files.undo()


WHOLE = _Layout(MHIT, 0x10, MHIT_SIZE - 0x10)


def finish_interrupted_save(mountpoint):
    """Finish (or undo) a save that was cut off: see transaction.recover."""
    try:
        transaction.recover(mountpoint)
    except (OSError, ValueError, PyGpodError) as e:
        raise GpodError(f"The last save of the iPod's music database was cut off, and it couldn't be finished "
                        f"({_why(e)}). Nothing on the iPod was changed.") from None


class IpodDB(gpod.LibgpodDB):
    """The iPod's music database, opened with pygpod (see gpod.LibgpodDB)."""

    def __init__(self, mountpoint, model=None, create=True):
        self.mountpoint = mountpoint
        self.created = False
        self._create = create
        self.identity = ident = gpod.identify(mountpoint, model or "", PyDevice)
        has_db = os.path.exists(_on(mountpoint, ITUNESDB))
        problem = ident.problem
        if not problem:
            known = PyDevice(mountpoint)
            known.fields.update(ident.changes)   # (the model may come from the player's settings)
            problem = known.unsupported()
            if problem:
                problem += ", which can only be written with libgpod, on Linux."
            elif not ident.generation and not ident.usb and not (
                    has_db and gpod.database_signature(mountpoint) == "unsigned"):
                # (neither the iPod nor the system tells what it is: it could be one that needs a signed database)
                problem = ("This iPod doesn't record which model it is, and the way its database is written "
                           f"depends on it. Enter its model number in its player settings. {gpod.FIND_MODEL}")
        if problem and create:
            raise GpodError(problem + " Nothing on the iPod was changed.")
        if create is True:
            finish_interrupted_save(mountpoint)
            has_db = os.path.exists(_on(mountpoint, ITUNESDB))
        first = {k: v for k, v in ident.changes.items() if k == "ModelNumStr" or not has_db} \
            if create is True else {}
        if first:
            gpod.write_sysinfo(mountpoint, first, PyDevice)
        self.device = device = PyDevice(mountpoint)
        self._later = {k: v for k, v in ident.changes.items() if k not in first}
        device.fields.update(self._later)   # (in memory: a sync saves them with the database)
        db = Database(mountpoint, device)
        self._on_ipod = []
        if not has_db:
            if not create:
                raise GpodError("The iPod has no music database yet; the first sync creates one.")
            db.add_playlist(Playlist("iPod"))
            db.playlists[0].type = 1
            if create is True:
                try:
                    self._make_folders(device)
                    db.save([])
                except (OSError, PyGpodError, GpodError) as e:
                    raise GpodError(f"Couldn't set up the iPod's music database: {_why(e)}") from None
                self.created = True
        else:
            try:
                db.read()
            except (OSError, PyGpodError, GpodError, struct.error, ValueError, KeyError) as e:
                raise GpodError(f"Couldn't read the iPod's music database ({_why(e)}). "
                                "Nothing on the iPod was changed.") from None
        self._on_ipod = [Thumb(th.format, th.file, th.offset, th.size, 0, 0, 0, 0) for th in db._thumbs()]
        self.db = db
        self.model = gpod._describe(device)[1] or "unknown iPod"
        self.artwork = device.supports_artwork()
        music = _on(mountpoint, "iPod_Control/Music")
        self.musicdirs = next(n for n in itertools.count()
                              if not os.path.isdir(os.path.join(music, f"F{n:02d}"))) or 50
        self.by_path = {}
        self.repaired = 0
        for t in db.tracks:
            tr = PyTrack(t)
            self.by_path[tr.path.lower()] = tr
            if not t.filetype_marker:   # (see LibgpodDB)
                t.filetype_marker = self._marker(tr.path)
                self.repaired += 1
        self.in_master = len(db.master.members)

    @staticmethod
    def _marker(path):
        """"MP3 " or "M4A ", from the file's extension, as a number."""
        ext = os.path.splitext(path)[1][1:5].upper().ljust(4)
        return int.from_bytes(ext.encode("ascii", "replace"), "big")

    def _make_folders(self, device):
        """The folders Apple's firmware expects (libgpod's itdb_create_directories)."""
        row = device._model()
        unknown = row.generation not in GENERATIONS
        count = row.musicdirs or (20 if shutil.disk_usage(self.mountpoint).total < 20 << 30 else 50)
        folders = [ITUNES_DIR, *(f"iPod_Control/Music/F{n:02d}" for n in range(count)), "Calendars", "Contacts",
                   "Notes", DEVICE_DIR]
        if unknown or device.supports_artwork():
            folders.append(ARTWORK_DIR)
        if unknown or device.supports_photo():
            folders.append("Photos/Thumbs")
        for folder in folders:
            os.makedirs(_on(self.mountpoint, folder), exist_ok=True)

    def close(self):
        self.db = None

    def _finalize(self, tr, path):
        """What libgpod's itdb_cp_finalize does for a file now on the iPod."""
        try:
            size = os.stat(_on(self.mountpoint, path)).st_size
        except OSError as e:
            raise GpodError(f"pygpod couldn't add {path}: {_why(e)}") from None
        tr.t.transferred = 1
        tr.t.size = size
        tr.t.filetype_marker = self._marker(path)
        tr.t.ipod_path = ":" + path.replace("/", ":").lstrip(":")

    def add(self, path, meta, library=True):
        tr = PyTrack(Fields())
        tr.set_meta(meta)
        tr.t.time_added = int(time.time())
        self._finalize(tr, path)
        self.db.add_track(tr.t)
        if library:
            self.db.master.add(tr.t)
        self.by_path[path.lower()] = tr
        return tr

    def _add_to_podcasts(self, tr):
        pl = next((p for p in self.db.playlists if p.is_podcasts), None)
        if pl is None:
            pl = Playlist("Podcasts")
            pl.podcastflag = 1
            self.db.add_playlist(pl)
        pl.add(tr.t)

    def in_library(self, tr):
        return self.db.master.contains(tr.t)

    def take_out_of_library(self, tr):
        self.db.master.remove(tr.t)

    def remove(self, tr):
        for pl in self.db.playlists:
            pl.remove(tr.t)
        self.by_path.pop(tr.path.lower(), None)
        self.db.tracks.remove(tr.t)
        self.db.dbids.discard(tr.t.dbid)

    def set_cover(self, tr, image):
        if self.artwork:
            if image:
                self.db.set_cover(tr.t, image)
            else:
                self.db.remove_cover(tr.t)

    def set_playlists(self, wanted, managed):
        mine = {}
        for pl in self.db.playlists:
            if not (pl.is_master or pl.is_podcasts or pl.spl) and pl.name in managed:
                mine.setdefault(pl.name, pl)
        self.db.playlists = [pl for pl in self.db.playlists
                             if pl.name in wanted or mine.get(pl.name) is not pl]
        for name, tracks in wanted.items():
            pl = mine.get(name)
            if pl:
                pl.clear()
            else:
                pl = Playlist(name)
                self.db.add_playlist(pl)
            for tr in tracks:
                pl.add(tr.t)
        return sorted(wanted)

    def set_smart_playlists(self, wanted, managed):
        self.db.playlists = [pl for pl in self.db.playlists if not (pl.spl and pl.name in managed)]
        theirs = {pl.name for pl in self.db.playlists if pl.spl}
        wanted = [w for w in wanted if w[0] not in theirs]
        now = int(time.time())
        for name, rules, (limit, order) in wanted:
            pl = Playlist(name, _spl_bodies(rules, limit, order))
            self.db.add_playlist(pl)
            found = [t for t in self.db.tracks if _spl_matches(t, rules, now)]
            if limit:
                if order == SPL.RANDOM:
                    random.shuffle(found)
                else:
                    found.sort(key=SPL_ORDER[order])
                found = found[:limit]
            for t in found:
                pl.add(t)
        return sorted(name for name, _r, _l in wanted)

    def write(self):
        if self._create is not True:
            raise GpodError("Couldn't save the iPod's music database (it was opened only to read it)")
        try:
            self._on_ipod = self.db.save(self._on_ipod)
            if self._later:
                gpod.write_sysinfo(self.mountpoint, self._later, PyDevice)
                self._later = {}
        except (OSError, PyGpodError, GpodError) as e:
            raise GpodError(f"Couldn't save the iPod's music database ({_why(e)})") from None


if gpod.BACKEND == "pygpod":
    gpod.IpodDB, gpod.Device = IpodDB, PyDevice
