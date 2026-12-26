# SPDX-FileCopyrightText: 2026 Ballycon
# SPDX-License-Identifier: GPL-3.0-or-later
"""A player's profile: how music is put on it. Stored on the player itself
(.musicsync/profile.json), so every computer that syncs it does the same.
Nothing in here is about a particular model of player: presets only fill in
the form."""

import dataclasses
import json
import os
import uuid

from . import paths, system

# MP3 quality when converting: LAME VBR presets or constant bit rates (kbps)
QUALITIES = ("V0", "V2", "V4", "320", "256", "192")
ART_MODES = ("none", "embedded", "cover", "both")
NAME_STYLES = ("numbered", "title")
PLAYLIST_EXTS = (".m3u8", ".m3u")


@dataclasses.dataclass
class Profile:
    id: str = ""
    name: str = "Music player"
    # An iPod running Apple's firmware: Apple's layout and database (libgpod)
    # with its artwork and playlists. The plain-folder options below that
    # don't apply to it are fixed (see effective()).
    ipod: bool = False
    # Plain folders
    names: str = "numbered"        # "numbered" ("07 - Title.mp3") or "title" ("Title.mp3")
    in_order: bool = False         # write albums whole, in track order (players listing by copy time)
    music_dir: str = ""            # folder on the player for the music ("" = the top)
    # Format
    allow_lossless: bool = False   # keep lossless: FLAC as is (others to FLAC), or ALAC on an iPod
    quality: str = "V0"            # MP3 quality when converting
    keep_lossy: bool = True        # AAC/Ogg/Opus as they are (else converted to MP3)
    # Extras
    art: str = "none"              # none / embedded / cover (cover.jpg) / both
    art_size: int = 240            # pixels, longest side (never enlarged)
    lyrics: bool = False           # copy .lrc files next to the tracks
    # Playlists
    playlists: bool = True         # copy Jellyfin's playlists
    favourites: bool = True        # a Favourites playlist
    playlist_dir: str = "Playlists"
    playlist_ext: str = ".m3u8"
    # Which of Jellyfin's playlists go on this player, by Jellyfin id: None = all
    # of them (as before); a list = only those, and Favourites only if `favourites`
    playlist_ids: list = None
    # scope "folders": what goes on it, by path inside the music folder (see
    # folders.py): folders, and .m3u/.m3u8 files that go on it as playlists
    folders: list = dataclasses.field(default_factory=list)
    m3u_files: list = dataclasses.field(default_factory=list)
    # Plays and favourites, where the player records them (Apple's firmware,
    # Rockbox): synced with Jellyfin if it's set up, otherwise kept on the player
    plays: bool = True
    ipod_model: str = ""           # e.g. MC297: when the iPod doesn't record its model itself (see gpod.identify)
    sound_check: bool = True       # iPods: even out loudness (Sound Check), from ReplayGain tags or Jellyfin
    ipod_lyrics: bool = True       # iPods: lyrics inside the MP3s, from the .lrc files in the library
    smart_playlists: bool = True   # iPods: smart playlists the iPod keeps up to date itself
    # What goes on it: "all" (the library minus the skip list), "playlists"
    # (only tracks in Jellyfin's playlists and favourites, for small players)
    # or "folders" (only the chosen folders and .m3u files: no Jellyfin at all)
    scope: str = "all"
    whole_albums: bool = False     # "playlists": every album with a track in one goes on whole
    keep_listed: bool = False      # "playlists": tracks stay after they leave them (until skipped)
    # When the music won't all fit: "ask", "fit" (sync what fits) or "stop" (see room.py)
    when_full: str = "ask"
    # Limits
    track_limit: int = 0           # 0 = none
    reserve_mb: int = 0            # space always left free
    # When it's plugged in: "sync", "ask" (a notification with a Sync button) or "nothing"
    on_plug: str = "sync"
    eject_after: bool = True       # eject it when a plug-in sync finishes cleanly
    # Podcasts: [{"feed": url, "title": name, "keep": newest episodes to start with (or to keep),
    #             "latest_only": only ever its newest `keep` unplayed, "image": url}]
    podcasts: list = dataclasses.field(default_factory=list)
    version: int = 1

    def effective(self):
        """The settings as the sync uses them (an iPod fixes a few)."""
        p = dataclasses.replace(self)
        if p.ipod:
            p.names, p.in_order, p.music_dir = "numbered", False, ""
            p.playlist_dir, p.playlist_ext = "Playlists", ".m3u8"
            if p.art in ("none", "cover"):
                p.art = "embedded"   # Apple's firmware and Rockbox both read it from the file
            elif p.art == "both":
                p.art = "embedded"
        p.music_dir = p.music_dir.strip().strip("/\\").replace("\\", "/")
        p.playlist_dir = p.playlist_dir.strip().strip("/\\").replace("\\", "/") or "Playlists"
        return p


# Starting points in the "add a player" form. Nothing here is assumed about a
# device: they just fill in the form.
PRESETS = {
    # Starts from the plain defaults with nothing chosen for you; the form
    # opens with every setting shown, to build the profile by hand.
    "custom": ("Custom (start blank and set everything yourself)", dict()),
    "plain": ("Music player (plain folders)",
              dict(names="numbered", art="embedded", playlist_dir="Playlists", playlist_ext=".m3u8")),
    "copy-order": ("Player that lists files in copy order",
                   dict(names="title", in_order=True, art="none", playlist_dir="!Playlists",
                        playlist_ext=".m3u")),
    "rockbox": ("Rockbox player (plain folders)",
                dict(names="numbered", art="cover", playlist_dir="Playlists", playlist_ext=".m3u8")),
    "ipod": ("iPod with Apple's firmware",
             dict(ipod=True, art="embedded", reserve_mb=1024)),
    # Based on the user's own players (8 Nov 2026)
    "echo-nano": ("Snowsky Echo Nano",
                  dict(names="title", in_order=True, art="none", playlist_dir="!Playlists",
                       playlist_ext=".m3u", allow_lossless=False, quality="V0", keep_lossy=True,
                       track_limit=8192)),
    "ipod-video": ("iPod Video (Apple's firmware + Rockbox), MP3 only",
                   dict(ipod=True, art="embedded", art_size=240, allow_lossless=False, quality="V0",
                        keep_lossy=False, reserve_mb=1024)),
    # (pictures at 320 px: the size of the iPod classic's Now Playing picture)
    "ipod-classic": ("iPod classic (Apple's firmware)",
                     dict(ipod=True, art="embedded", art_size=320, reserve_mb=1024)),
}


def new_profile(name, preset="plain"):
    p = Profile(id=uuid.uuid4().hex, name=name)
    return dataclasses.replace(p, **PRESETS.get(preset, PRESETS["plain"])[1])


SCOPES = ("all", "playlists", "folders")
# A Music Sync from before scope "folders" would take it for "all" and put the
# whole library on the player. So such a profile is saved (see save) with
# reserve_mb as a dict, {"mb": …, NEEDS: "folders"}: the older ones can't
# read that, take the drive as not set up, and leave it alone.
NEEDS = "needs_scope"


def _paths(value):
    """A list of library paths as saved ([] for anything else: a damaged
    file chooses nothing, which a sync refuses)."""
    if not isinstance(value, list):
        return []
    return list(dict.fromkeys(v.strip("/") for v in value if isinstance(v, str) and v.strip("/")))


def from_dict(d):
    fields = {f.name for f in dataclasses.fields(Profile)}
    p = Profile(**{k: v for k, v in d.items() if k in fields})
    if isinstance(p.reserve_mb, dict):
        p.reserve_mb = p.reserve_mb.get("mb")
    if p.quality not in QUALITIES:
        p.quality = "V0"
    if p.art not in ART_MODES:
        p.art = "none"
    if p.names not in NAME_STYLES:
        p.names = "numbered"
    if p.playlist_ext not in PLAYLIST_EXTS:
        p.playlist_ext = ".m3u8"
    if p.scope not in SCOPES:
        p.scope = "all"
    if p.when_full not in ("ask", "fit", "stop"):
        p.when_full = "ask"
    if p.on_plug not in ("sync", "ask", "nothing"):
        p.on_plug = "sync"
    if p.playlist_ids is not None:
        # (anything but a list is a damaged file: none chosen, which a sync refuses,
        # rather than None, which would mean every playlist)
        p.playlist_ids = [str(i) for i in p.playlist_ids] if isinstance(p.playlist_ids, list) else []
    p.folders, p.m3u_files = _paths(p.folders), _paths(p.m3u_files)
    if not isinstance(p.podcasts, list):
        p.podcasts = []
    p.track_limit = max(int(p.track_limit or 0), 0)
    p.reserve_mb = max(int(p.reserve_mb or 0), 0)
    p.art_size = min(max(int(p.art_size or 240), 32), 2000)
    if not p.id:
        p.id = uuid.uuid4().hex
    return p


def to_dict(p):
    return dataclasses.asdict(p)


def profile_path(mountpoint):
    return os.path.join(paths.device_dir(mountpoint), paths.PROFILE_FILE)


def load(mountpoint):
    """The player's profile, or None if it hasn't been set up. A profile
    without an id (written by hand, or by another program) is given the
    one player_id_for works out, the same on every read; only reading
    never writes it: a sync saves it (keep_id, from engine.apply_changes)."""
    try:
        data = system.read_json(profile_path(mountpoint))
        p = from_dict(data)
    except (OSError, ValueError, TypeError, AttributeError):   # (missing, or not a profile)
        return None
    if not data.get("id"):
        p.id = player_id_for(mountpoint)
    return p


# (made-up ids are uuid5s in this namespace: see player_id_for)
ID_NAMESPACE = uuid.uuid5(uuid.NAMESPACE_URL, "music-sync:player-id")


def player_id_for(mountpoint):
    """The id a profile without one is given: the same every time for the
    same player, so it's the same before and after a sync saves it, and
    when it can't be saved. From the filesystem's UUID when the player is
    mounted at mountpoint (it stays when the player is mounted somewhere
    else), otherwise from the folder's path: then two players without an
    id that are mounted at the same path get the same one."""
    where = os.path.realpath(mountpoint)
    fs = system.filesystem_uuid(where) if os.path.ismount(where) else None
    return uuid.uuid5(ID_NAMESPACE, f"fs:{fs}" if fs else f"path:{where}").hex


def _read_now(path):
    """The profile file as it is on the drive right now (not read_json's
    copy, which is only as fresh as the file's time and size)."""
    return json.loads(system.read_text(path))


def keep_id(mountpoint, pid):
    """Save pid in the profile on the player if it has no id, changing
    nothing else in it. The file is read again just before it's written,
    and the id is added to what's in it then, so a change another program
    saved meanwhile stays; if it has an id by then, that one stays and
    nothing is written. Returns the id now in the file (pid if it can't
    be read or written: a read-only drive)."""
    path = profile_path(mountpoint)
    try:
        data = _read_now(path)
    except (OSError, ValueError):
        return pid
    if not isinstance(data, dict):
        return pid
    if data.get("id"):
        return str(data["id"])
    data = dict(id=pid, **{k: v for k, v in data.items() if k != "id"})
    try:
        system.write_atomic(path, json.dumps(data, indent=2, ensure_ascii=False).encode("utf-8"))
        return str(_read_now(path).get("id") or pid)
    except (OSError, ValueError, AttributeError):
        return pid


def save(mountpoint, p):
    folder = paths.device_dir(mountpoint)
    os.makedirs(folder, exist_ok=True)
    system.hide(folder)
    data = to_dict(p)
    if p.scope == "folders":
        data["reserve_mb"] = {"mb": p.reserve_mb, NEEDS: p.scope}   # (see NEEDS)
    system.write_atomic(profile_path(mountpoint), json.dumps(data, indent=2, ensure_ascii=False).encode("utf-8"))


def looks_like_ipod(mountpoint):
    """A hint for the form: iPods keep their music under iPod_Control."""
    try:
        return any(n.lower() == "ipod_control" for n in os.listdir(mountpoint))
    except OSError:
        return False


def has_rockbox(mountpoint):
    return os.path.isdir(os.path.join(mountpoint, ".rockbox"))


def rockwheel_version(mountpoint):
    """RockWheel's version if the .rockbox folder is RockWheel's ("" if it's
    Rockbox itself, or there's none). RockWheel is a Rockbox for the iPod
    video that plays from Apple's database: it lists the feature
    "covers_inbox" in rockbox-info.txt and keeps its copy of Apple's
    database in .rockbox/itunesdb.dat."""
    folder = os.path.join(mountpoint, ".rockbox")
    try:
        with open(os.path.join(folder, "rockbox-info.txt"), encoding="utf-8", errors="replace") as f:
            info = dict(line.split(":", 1) for line in f if ":" in line)
    except OSError:
        info = {}
    features = info.get("Features", "").strip().split(":")
    if "covers_inbox" in features or os.path.exists(os.path.join(folder, "itunesdb.dat")):
        return info.get("Version", "").strip() or "?"
    return ""
