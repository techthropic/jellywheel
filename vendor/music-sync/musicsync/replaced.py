# SPDX-FileCopyrightText: 2026 Techthropic
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tracks leaving a player whose replacement hasn't arrived.

Moving or renaming a song in the library makes it another track: the old one
leaves the player and the new one is written. If the new one couldn't be
written (it can't be converted, the sync was stopped, there was no room), the
old one stays, standing in for it in the playlists, until a later sync writes
it. They're the same song if the artist and title are the same, in the tags or
in the names of the folder and the file."""

import concurrent.futures
import os
import re

from . import media
from .context import C
from .names import loose, title_name
from .runner import AUDIO_ACTIONS

NUMBER = re.compile(r"^\d{1,4}(?:\s*[-._]\s*|\s+)(?=\S)")


def key(artist, title):
    artist, title = loose(artist or ""), loose(title or "")
    return (artist, title) if artist and title else None


def path_key(rel):
    """The song a path names: its artist's folder and the file's name without
    its number. None if it doesn't say ("07.mp3", or no folder)."""
    if "/" not in rel:
        return None
    title = NUMBER.sub("", os.path.splitext(os.path.basename(title_name(rel)))[0])
    return None if title.isdigit() else key(rel.split("/", 1)[0], title)


def tag_key(path):
    """The song a library file's tags name, or None."""
    try:
        with C.lib.local(path) as local:
            meta = media.probe_meta(local)
        return key(meta["artist"], meta["title"])
    except Exception:  # noqa: BLE001 — (an unreadable file: only its name counts)
        return None


def library_path(job):
    return C.lib.rel(job.src)


def unwritten(p):
    """The tracks this sync should have written and aren't on the player:
    failed, stopped, or left for lack of room."""
    return [job for job in [*p.todo, *p.left_jobs]
            if job.action in AUDIO_ACTIONS and not os.path.exists(job.dst)]


def stand_ins(jobs, leaving, tags=True):
    """{path in the library of a track not written: the one of leaving that
    stays for it}. leaving: {name: its keys}. tags: look at the new tracks'
    tags too, if the library is on this computer."""
    by_key = {}
    for name, keys in leaving.items():
        for k in keys:
            if k:
                by_key.setdefault(k, []).append(name)
    if not by_key:
        return {}
    out, used, rest = {}, set(), []

    def take(job, k):
        name = next((n for n in by_key.get(k, ()) if n not in used), None)
        if name is not None:
            used.add(name)
            out[library_path(job)] = name
        return name is not None
    for job in jobs:
        if not take(job, path_key(library_path(job))):
            rest.append(job)
    if tags and rest and not C.lib.remote:
        with concurrent.futures.ThreadPoolExecutor(max_workers=max(C.jobs or 1, 1)) as pool:
            for job, k in zip(rest, pool.map(tag_key, [job.src for job in rest])):
                take(job, k)
    return out


def note(p, kept):
    """Say what stayed, and take it out of what was removed."""
    if not kept:
        return
    p.removed -= len(kept)
    p.notes = [n for n in p.notes if not n[1].startswith("Removed ") or "half-written" in n[1]]
    if p.removed:
        from .engine import removed_why
        what = "track(s) and file(s)" if C.ipod else "file(s)"
        p.notes.insert(1, ("info", f"Removed {p.removed:,} {what} {removed_why()}"))
    first = min(kept)
    p.notes.append(("warn", f"{len(kept):,} old track(s) stay on the {C.name} because their new version couldn't be "
                            f"written (e.g. {first}): they're replaced once it can"))
