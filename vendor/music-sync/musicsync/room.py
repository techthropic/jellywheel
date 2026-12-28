# SPDX-FileCopyrightText: 2026 Ballycon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Whether a sync's music fits on the player, worked out before anything is
written.

Each job's size on the player is estimated from its library file:
- copied as it is (MP3, AAC, FLAC to a FLAC player): its size;
- converted to MP3: its length × the bit rate it's converted at;
- Apple Lossless from 16-bit FLAC: a little more than the FLAC; from high-
  resolution files, at most what 16 bits at 44.1/48 kHz take.
A first estimate takes the lengths Jellyfin gives for the tracks in its
playlists, and works the others out from the files' sizes at a typical
bit rate for their kind (CD-quality FLAC and Apple Lossless: 900 kbps;
WAV and AIFF: 1411 kbps; AAC: 256 kbps; Opus and Vorbis: 128 kbps).
Unless that clearly fits (within three quarters of the room), the real
lengths of the lossless files being converted are read (remembered by
file time, so each file is read once) and it's worked out again: FLAC
from its header (the first few KB), Apple Lossless, WAV, AIFF, APE and
WavPack with ffprobe, when the music folder is on this computer (from a
NAS share that would fetch each whole file, so those keep the lengths
Jellyfin gave, or the estimate from their size).

On an iPod, Apple's database and its cover art need room too: libgpod
makes the pictures when the database is saved, after the music (about
100 KB a track on an iPod video, 270 KB on an iPod classic). Files the
sync removes before writing count as room; tracks taken off an iPod are
only removed after, so they don't.

What happens when it doesn't fit is the player's "when_full": "ask" (the
app asks, with Remember this choice), "fit" (write the albums that fit, in
the plan's order, up to the first one that doesn't, and say what's left
for later) or "stop" (write nothing and say how much is over). While
writing, the sync still checks each album against the space really left
(runner), keeping room for the database and the pictures to come."""

import concurrent.futures
import json
import os
import threading

from . import jellyfin as jf, media, paths, system
from .context import C
from .library import same_time
from .runner import AUDIO_ACTIONS, albums, human

CHOICES = ("ask", "fit", "stop")
# Bit rates the MP3 settings come out at (a little over the usual average)
MP3_KBPS = {"V0": 260, "V2": 205, "V4": 175, "320": 322, "256": 258, "192": 194}
ALAC_16_KBPS = 1150        # Apple Lossless at 16 bits, 44.1/48 kHz: at most about this, on average
# A file's bit rate when its length isn't known (typical for its kind). AAC
# from Apple and Amazon is 256 kbps; Opus and Vorbis are usually made at less,
# so 128 (on the low side: a guess then errs high)
TYPICAL_KBPS = {"lossless": 900, "pcm": 1411, "lossy": 256, "ogg": 128}
CLEARLY = 0.75             # a first estimate this far under the room is taken as it is
PCM = {".wav", ".aif", ".aiff"}
COPIES = {"mp3-copy", "m4a-copy", "flac-copy", "copy"}
ART_IN_FILE = 64 << 10     # the cover put inside each file
COVER_FILE = 256 << 10     # a cover.jpg made for an album folder
DB_PER_TRACK = 4 << 10     # Apple's database, per track (written beside the old one, then swapped)
DB_BASE = 4 << 20          # its other files, the playlists and Music Sync's records
PLAIN_BASE = 8 << 20       # a plain player's playlists and Music Sync's records


# ------------------------------------------------------------------ lossless files' lengths

_lock = threading.Lock()
_lengths = None            # {library path: [file time, seconds, sample rate, bits]} (0s: not readable)
_dirty = False


def _lengths_file():
    return os.path.join(paths.cache_dir(), "flac-lengths.json")


def flac_info(head):
    """(seconds, sample rate, bits per sample) from the start of a FLAC file
    (its STREAMINFO block, after an ID3 tag if it has one), or None."""
    pos = 0
    if head[:3] == b"ID3" and len(head) >= 10:
        pos = 10 + ((head[6] << 21) | (head[7] << 14) | (head[8] << 7) | head[9]) + (10 if head[5] & 0x10 else 0)
    if head[pos:pos + 4] != b"fLaC" or len(head) < pos + 8 + 18 or head[pos + 4] & 0x7F:
        return None
    si = head[pos + 8:pos + 8 + 18]
    rate = (si[10] << 12) | (si[11] << 4) | (si[12] >> 4)
    bits = (((si[12] & 0x01) << 4) | (si[13] >> 4)) + 1
    samples = ((si[13] & 0x0F) << 32) | int.from_bytes(si[14:18], "big")
    return (samples / rate, rate, bits) if rate and samples else None


def read_lengths(files):
    """{library path: (seconds, rate, bits) or None} for lossless files (see
    the top of this file; rate and bits are 0 if ffprobe doesn't say).
    ffprobe runs for a few files at once (C.jobs)."""
    global _lengths
    with _lock:
        if _lengths is None:
            try:
                _lengths = system.read_json(_lengths_file())
            except (OSError, ValueError):
                _lengths = {}
            if not isinstance(_lengths, dict):
                _lengths = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(C.jobs or 1, 1)) as pool:
        return dict(zip(files, pool.map(_length, files)))


def _length(path):
    """One file's (seconds, rate, bits), or None (see read_lengths)."""
    global _dirty
    flac = os.path.splitext(path)[1].lower() == ".flac"
    if not flac and C.lib.remote:
        return None
    try:
        mtime = C.lib.mtime(path)
    except OSError:
        mtime = None
    with _lock:
        hit = _lengths.get(path)
    if hit and mtime is not None and same_time(hit[0], mtime):
        return tuple(hit[1:]) if hit[1] else None
    try:
        if flac:
            head = C.lib.head(path, 8192)
            info = flac_info(head)
            if info is None and head[:3] == b"ID3" and len(head) >= 10:
                # (a big ID3 tag before the FLAC data: read past it)
                end = 10 + ((head[6] << 21) | (head[7] << 14) | (head[8] << 7) | head[9]) + 10 + 64
                if end > len(head):
                    info = flac_info(C.lib.head(path, end))
        else:
            with C.lib.local(path) as local:
                info = media.audio_length(local)
    except OSError:
        info = None
    if mtime is not None:
        with _lock:
            _lengths[path] = [mtime, *(info or (0, 0, 0))]
            _dirty = True
    return info


def save_lengths():
    global _dirty
    with _lock:
        if not _dirty:
            return
        try:
            system.write_atomic(_lengths_file(), json.dumps(_lengths).encode("utf-8"))
            _dirty = False
        except OSError:
            pass


# ------------------------------------------------------------------ estimates

def _kind(src, ext):
    if ext in PCM:
        return "pcm"
    if ext in media.LOSSLESS:
        return "lossless"
    if ext == ".m4a":   # (AAC or Apple Lossless: the plan has already asked, so it's remembered)
        return "lossless" if media.m4a_codec(src, C.lib) == "alac" else "lossy"
    return "ogg" if ext in (".ogg", ".opus") else "lossy"


def jellyfin_lengths(p, jobs):
    """{library file: (seconds, 0, 0)} for the jobs whose tracks are in the
    playlists Jellyfin sent (p.jf_lists) with a length. Jellyfin's lengths
    are whole seconds, rounded down: one more is counted."""
    if C.prof.scope == "folders":   # (playlist files: the lengths in them are only what some program wrote)
        return {}
    lookup = {C.lib.rel(job.src): job.src for job in jobs if job.action in AUDIO_ACTIONS}
    out = {}
    for _name, tracks in getattr(p, "jf_lists", None) or []:
        for path, _title, _artist, seconds in tracks:
            if seconds and seconds > 0:
                src = jf.map_path(path, lookup)
                if src:
                    out[src] = (seconds + 1, 0, 0)
    return out


def job_bytes(job, size, info):
    """What a job's file will take on the player (estimated, a little high).
    size: the library file's; info: its (seconds, rate, bits) if known
    (rate and bits 0 if not)."""
    action = job.action
    if action not in AUDIO_ACTIONS:
        return size if action == "lyrics" else min(size, COVER_FILE)
    art = ART_IN_FILE if job.cover and C.prof.art in ("embedded", "both") else 0
    if action in COPIES:
        return size + art
    ext = os.path.splitext(job.src)[1].lower()
    seconds = info[0] if info else size * 8 / (TYPICAL_KBPS[_kind(job.src, ext)] * 1000)
    if action == "mp3-enc":
        return int(seconds * MP3_KBPS.get(C.prof.quality, 260) * 125) + art
    if action == "alac":
        if info and 0 < info[2] <= 16 and 0 < info[1] <= 48000 and ext not in PCM:
            return int(size * 1.06) + art
        return int(min(size * 1.06, seconds * ALAC_16_KBPS * 125)) + art
    if action == "flac-enc":
        return int(size * (0.75 if ext in PCM else 1.0)) + art
    return size + art


class Room:
    """Will this sync's music fit? (see the top of this file)"""

    def __init__(self, todo, free, freed, reserve, extra, art_each, on_ipod):
        self.free, self.freed, self.reserve, self.extra = free, freed, reserve, extra
        self.art_each, self.on_ipod = art_each, on_ipod
        self.todo = todo
        self.albums = albums(todo)
        self.sizes = []          # each album's estimated bytes, net of the files it replaces
        self.lengths_read = False

    def estimate(self, lengths=None):
        self.sizes = []
        for album in self.albums:
            total = 0
            for job in album:
                try:
                    size = C.lib.size(job.src)
                except OSError:
                    size = 0
                total += job_bytes(job, size, (lengths or {}).get(job.src))
                if job.action in AUDIO_ACTIONS and job.cover:
                    total += self.art_each
                try:
                    total -= os.path.getsize(job.dst)   # (a copy it replaces)
                except OSError:
                    pass
            self.sizes.append(total)

    @property
    def need(self):
        return sum(self.sizes)

    @property
    def available(self):
        """What the music can take: free space, plus what's removed first,
        less the space kept free and the room for the database."""
        return self.free + self.freed - self.reserve - self.extra

    @property
    def fits(self):
        return self.need <= self.available

    def fitting(self):
        """How many albums fit, in order (up to the first that doesn't)."""
        used = 0
        for n, size in enumerate(self.sizes):
            if used + size > self.available:
                return n
            used += size
        return len(self.sizes)

    def tracks(self, albums_):
        return sum(1 for album in albums_ for job in album if job.action in AUDIO_ACTIONS)

    def label(self, album):
        """"Artist – Album" (from where its first file goes)."""
        rel = os.path.dirname(album[0].rel)
        top = (C.prof.music_dir or "").strip("/")
        if top and rel.startswith(top + "/"):
            rel = rel[len(top) + 1:]
        return rel.replace("/", " – ") or album[0].rel

    def overview(self):
        """In words: what's to write and the room for it."""
        art = self.art_each * sum(1 for job in self.todo if job.action in AUDIO_ACTIONS and job.cover)
        bits = [f"about {human(max(self.need, 0))} to write"
                + (f" (with {human(art)} of cover art for Apple's menus)" if art else "")]
        if self.extra:
            bits.append(f"{human(self.extra)} for Apple's database and the playlists" if self.on_ipod
                        else f"{human(self.extra)} for the playlists and records")
        text = " and ".join(bits) + f"; {human(self.free)} free"
        if self.freed:
            text += f" (+{human(self.freed)} removed first)"
        if self.reserve:
            text += f", keeping {human(self.reserve)} free"
        return text

    def shortfall(self):
        """The "won't fit" details: (text, event fields)."""
        n = self.fitting()
        fit_tracks, all_tracks = self.tracks(self.albums[:n]), self.tracks(self.albums)
        over = self.need - self.available
        left = self.albums[n:]
        first = self.label(left[0]) if left else ""
        text = f"It won't all fit: {self.overview()}: about {human(over)} too much. "
        if n:
            text += (f"{fit_tracks:,} of {all_tracks:,} track(s) fit ({n:,} of {len(self.albums):,} album(s)); "
                     f"the rest, from {first} on, would wait for room.")
        else:
            text += "None of it fits."
        return text, {"need": self.need, "available": self.available, "over": over,
                      "fit_tracks": fit_tracks, "tracks": all_tracks, "fit_albums": n,
                      "albums": len(self.albums), "first_left": first, "text": text}


def check(p, art_each=0, on_ipod=False, tracks_after=0):
    """Work out whether p.todo fits (p.room), reading the FLAC lengths only
    if the first estimate says it doesn't; a note says what was found.
    art_each: bytes of cover art per track in Apple's database (iPods);
    tracks_after: tracks on the iPod after the sync (its database's size)."""
    free = system.free_space(C.dest)
    if free is None or not p.todo:
        p.room = None
        return None
    freed = 0
    for card in p.stale:
        try:
            freed += os.path.getsize(os.path.join(C.dest, *card.split("/")))
        except OSError:
            pass
    reserve = (C.prof.reserve_mb or 0) << 20
    extra = DB_BASE + DB_PER_TRACK * tracks_after if on_ipod else PLAIN_BASE
    room = Room(p.todo, free, freed, reserve, extra, art_each, on_ipod)
    known = jellyfin_lengths(p, p.todo)
    room.estimate(known)
    if room.need > room.available * CLEARLY:
        # (the lengths matter for the files made from them: MP3 and Apple Lossless)
        lossless = []
        for j in p.todo:
            ext = os.path.splitext(j.src)[1].lower()
            if j.action in ("mp3-enc", "alac") and _kind(j.src, ext) in ("lossless", "pcm") \
                    and (ext == ".flac" or j.src not in known):
                lossless.append(j.src)
        read = {src: info for src, info in read_lengths(lossless).items() if info}
        room.estimate({**known, **read})
        room.lengths_read = True
        save_lengths()
    p.room = room
    if room.fits:
        p.notes.append(("info", "Room: " + room.overview() + ": it fits"))
    else:
        p.notes.append(("warn", room.shortfall()[0] + {
            "fit": " This player is set to sync what fits.",
            "stop": " This player is set not to sync then: add more to the skip list.",
        }.get(C.prof.when_full, "")))
    return room


def trim(p):
    """Leave out the albums that don't fit (from the first one that
    doesn't), noting what waits for room."""
    room = p.room
    n = room.fitting()
    left = room.albums[n:]
    if not left:
        return
    keep = {id(job) for album in room.albums[:n] for job in album}
    p.left_jobs = [job for job in p.todo if id(job) not in keep]
    p.todo = [job for job in p.todo if id(job) in keep]
    p.left_for_room = room.tracks(left)
    p.stats["albums"] = max(p.stats["albums"] - len(left), 0)
    p.notes.append(("warn", f"Not enough room for it all: writing {room.tracks(room.albums[:n]):,} of "
                            f"{room.tracks(room.albums):,} track(s). {p.left_for_room:,} track(s) in "
                            f"{len(left):,} album(s), from {room.label(left[0])} on, wait for room: add "
                            "more to the skip list to choose what's left off."))
