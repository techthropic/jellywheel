# music-sync, as changed by Jellywheel

This folder has [music-sync](https://github.com/harry42203/music-sync) 0.5.9 (commit `138f316`), by Ballycon,
GPL-3.0-or-later (`LICENSE`), **modified by Techthropic since December 2026**. Only the sync engine is here: its KDE
app, packaging, documentation and older scripts are left out, and nothing in the engine uses them. If you want
music-sync itself, get it from its own repository; problems with this copy are Jellywheel's to fix, not its author's.

## What changed

| Change | What it does | Why Jellywheel needs it |
|---|---|---|
| `0001-playlist-ids` | A player option `playlist_ids`: `null` = all Jellyfin playlists (as before); a list of ids = only those, and Favourites only if `favourites` is on. Without it, `scope=playlists` always copies the favourites | Choosing which playlists go on each player |
| `0002-cover-colour` | ffmpeg also writes the chroma quantization table (`-force_duplicated_matrix 1`) in the cover JPEGs | Rockbox 4.0 decodes colour with table 1 whatever the JPEG asks for, so covers showed in grey (`apps/recorder/jpeg_load.c`). Only tracks copied afterwards change. Needs ffmpeg 4.1 or newer |
| `0003-missing-playlists` | The sync (and the preview) refuses, changing nothing, when a chosen playlist id is no longer in Jellyfin, or when with `scope=playlists` nothing is chosen or everything chosen is empty | Before it, a deleted (or deleted and re-made) playlist made the next sync take every track off the player |
| `0004-lossy-room-estimate` | The space estimate counts a `.m4a` as lossless only if it's ALAC, and Ogg/Opus at a typical 128 kbps | AAC converted to MP3 was estimated at about a third of its real size, so "it fits" could be wrong; Jellywheel's own estimate uses the same numbers |
| `0005-stop-and-player-check` | Asked to stop (or the player unplugged) while the library is being scanned, the sync stops before changing anything. And it checks that the player is still the same one (device, mount point and profile id) before removing or writing anything, and before saving an iPod's database | Before it, stopping during the scan still removed the tracks that were leaving and wrote nothing new; and if the player was swapped for another mounted at the same path, the sync wrote to the other one |
| `0006-unique-temp-files` | Each atomic write gets a temporary file of its own (`mkstemp`) | Two syncs at once (two players) shared the temporary file of the settings and caches: one could crash, or read an empty file |
| `0007-unmatched-playlists` | With `scope=playlists`, refuses to sync when none of the chosen playlists' tracks are found in the music library, or when fewer than half are found and the sync would remove more than half of the player. A damaged `playlist_ids` means "none" (refused), not "all" | Renaming files before Jellyfin rescans, or pointing the music folder at another copy, made every track look unwanted, and the sync emptied the player |
| `0008-lossless-lengths` | The space estimate uses real lengths for lossless files that aren't FLAC: Jellyfin's for the tracks in its playlists, and ffprobe's (once per file, remembered) when the music folder is local | ALAC and WAV were estimated from their size at a typical bit rate, up to three times too long for high-resolution files, so a sync said the music didn't fit when it did |
| `0009-persist-profile-id` | A profile on a player that has no `id` gets one worked out from the player (`profile.player_id_for`: from the filesystem's UUID, or from the folder's path when there's none), the same on every read; reading writes nothing. A sync saves it in the profile on the player (`engine.apply_changes`, right after `check_player`, before anything else it changes), re-reading the file just before writing so a change saved meanwhile stays and an id saved meanwhile wins. `player_gone` accepts the sync's own id appearing | Without it, a profile written by hand or by another program got a new random id on every read: a new stage folder each sync (they piled up in the cache), a lock that didn't keep two syncs of the same player apart, and a player that never matched its own settings |
| `0010-stale-part-files` | When a sync starts changing the player (right after `check_player`, iPods too), it removes the `.part-…` files a cut-off sync left, only regular files and only where Music Sync writes: the folders of its files, the podcasts folders, Apple's `iPod_Control/Music/F..`, and in `.musicsync` those over an hour old. Never at the top of the player, through a symbolic link, or on another player mounted where it was. iPod orphans no longer include them | Before it, half-written files stayed in the podcasts folders and `.musicsync`, and the old clean-up followed symbolic links, could clear the top of the player and didn't check that it was still the same player |
| `0011-audio-playlists` | Only Jellyfin playlists whose `MediaType` is `Audio` are synced, or missing (an older Jellyfin), or `Unknown` (the `.m3u` files Jellyfin finds in the library; only their songs count): video playlists are left out, with all playlists and when chosen by id (a chosen video playlist isn't "missing") | A playlist of films or music videos was synced as music: its items are never in the music library, so its playlist came out empty on the player and its items counted as unmatched (0007). Jellywheel syncs music videos itself (`jellywheel/videos.py`) |
| `0012-ipod-videos` | `IpodDB.add_video(path, meta)` adds an `.m4v` already copied to `iPod_Control/Music` as a music video (mediatype 0x20, movie flag, file type "MPEG-4 video file" / `M4V `), in the main library; `IpodTrack.is_video` tells movies, music videos and TV shows apart. Nothing in a sync changes: a video isn't one of Music Sync's tracks, so it's never removed, and being in the database keeps its file from counting as an orphan | "Videos also in Apple's firmware" (`jellywheel/videos.py`): Jellywheel adds and removes its own music videos in the iPod's database, with music-sync's lock held |
| `0013-folders` | A third `scope`, `folders`: the player gets the folders (`folders`) and the `.m3u`/`.m3u8` files (`m3u_files`) chosen in the music folder, by their paths in it (`folders.py`). A folder includes what's added to it later; `Artist/.` is only the tracks directly in it. The playlist files go on as playlists, in their order, with their tracks. Jellyfin is never called, even if it's set up. Entries of a playlist file may be relative or absolute, with Windows' backslashes, in UTF-8, UTF-16 or Western European; one that isn't in the library, or is outside it, is noted and left out, and nothing outside is opened. The sync (and the preview) refuses, changing nothing, when nothing is chosen, the library has no music, a chosen folder or file is gone or has no music, none of a playlist file's tracks is found, or it would remove more than half of the player and most of what the choice had there is missing from the library (0007's rule). The library is listed once per sync | Using Jellywheel without Jellyfin |
| `0013`, older versions | A profile with `scope=folders` is saved with `reserve_mb` as `{"mb": …, "needs_scope": "folders"}`. An older music-sync takes a scope it doesn't know for `all`, and would copy the whole library; it can't read that `reserve_mb`, so it takes the drive as not set up and leaves it alone. The other scopes are saved as before | A player synced from two computers, or going back to an older version |
| `0014-without-libgpod` | A second way to read and write the iPod's database, `musicsync/gpod_py.py`, in Python on part of [pygpod](../pygpod/README.md), with the same `IpodDB` as `gpod.py`. Linux keeps using libgpod; every other system uses it. `MUSICSYNC_IPOD_BACKEND=pygpod` (or `libgpod`) forces one, for testing. Also: closing an `IpodDB` that never opened doesn't raise, and `gpod.py` asks a `Device` class for the model, so both share how an iPod is identified | libgpod isn't in MSYS2 or Homebrew, and its binding takes `time_t` for a `long`, which has 4 bytes on Windows |
| `0015-platforms` | macOS is a system of its own (`macos.py`: diskutil and ioreg; mounting an iPod the system didn't, with the administrator's password only if the user just asked), and Windows was reworked (`winapi.py`): only drives on USB, FireWire or a card reader are offered, never the system's or an internal one; ejecting locks and dismounts the volume, sends the eject command, falls back to Plug and Play, and says "ejected" only once the volume is gone; writes are flushed; `usb_device` and `filesystem_uuid` work on both; long paths and names like `Aux` on a player; a file another process has open is tried again for up to 3 s when reading or replacing it (measured on Windows 11: `PermissionError`); text through pipes is UTF-8 and no console windows open. `system.drives()` raises when the disk service can't be asked. Linux behaves as before. Not run on a Mac yet | Jellywheel for Windows and macOS |
| `0016-not-ours` | Files already on a player that no sync recorded writing are somebody's own: used as they are, noted, and never replaced, renamed or removed (`engine.not_ours`; before, a first sync adopted the ones with its names, and later syncs too). The same for a `.m3u8` in the playlists folder and for an iPod's smart playlist with the name of one of Music Sync's. An iPod whose database is missing, or empty with no record of a sync, but with files in `iPod_Control/Music`, is refused, in the preview too. When the database or the playlists can't be saved, the sync ends as `stopped`, with an `error` event and exit status 1 (`p.unsaved`). On Linux, `eject` no longer says it's safe to unplug a player that something mounted again before it could be powered off | Unticking an artist deleted files the user had copied by hand; plugging in a damaged iPod to rescue its music deleted all of it as leftovers; and a full iPod was reported as synced |

## Measured limits

- **0005 on FUSE.** Measured on Linux 7.0 with libfuse 3.14 (sshfs, gvfsd-fuse, document portal) and libfuse 2
  (fusepy with `use_ino`): a FUSE root's `st_ino` is what the daemon reports (1 without `use_ino`), steady over 60 s
  of activity and across remounts; only a deliberately broken daemon made `player_gone()` fire, so no change is
  needed. On FUSE the device and inode add little (the root is 1 and the device number is reused on remount): there,
  the profile id is what tells another player apart.
- **0008 and ffprobe.** Measured on a network library of several thousand tracks (mostly MP3, some AAC and FLAC): no
  ffprobe runs at all (no ALAC or WAV); `read_lengths` took 2.1 s cold and 0.01 s cached, and 4.0 s cold even with
  every `.m4a` probed as if ALAC (52 s with one job), so no change is needed.
- **0009 without a filesystem UUID.** A profile without an id gets it from the filesystem's UUID only when udev lists one for the mount (found for a vfat drive and for ext4; not for tmpfs or a folder that isn't a mount point; on Windows and macOS, the volume's serial number and UUID). Otherwise it comes from the mount path, so two different players without an id mounted one after the other at the same path (same label) share it, and with it the stage folder, the lock and the settings entry (each sync saves that same id, so it stays shared); `player_gone` still tells them apart during a sync (the device number changes).
- **0014 against libgpod 0.8.3.** The same steps with each on iPods with an unsigned database (5G, 5.5G) and a signed
  one (classic, hash58), then both read with libgpod: the same tracks, playlists, smart playlists, podcasts, videos,
  plays and cover art. Opened and saved without changes, every track's record is the same byte by byte. 3,000 tracks
  with covers: 6.5 s to save on a 5G and 10.4 s on a classic (libgpod: 11.4 and 2.6 s). None of it has been checked
  on an iPod yet. What's different:
  - Covers are scaled by ffmpeg, not GdkPixbuf: the same size and place, with pixels 0.4 to 2.6 levels of 255 apart on
    average. An image that can't be read leaves the track without a cover (libgpod draws a question mark).
  - Albums, artists and the shows inside Podcasts are listed in the order they come (libgpod: in no fixed order). The
    sort order of the menus ignores the computer's language (libgpod: follows it).
  - It refuses, changing nothing, the iPods it can't write: nano 5G and later (hash72, hashAB) and the shuffle, which
    has a database of its own (iTunesSD). Also an iPod whose model nobody knows, unless its database is there and
    isn't signed: the model number has to be in its player settings.
  - A save is all or nothing: the files are written next to the old ones and replaced together, with a journal
    (`iPod_Control/iTunes/pygpod.journal`) that the next sync finishes, on any system. The exception is an iPod
    without room for the new covers beside the ones they replace: they're written over them, as libgpod does, so a
    save cut off right then can leave wrong covers until "Redo Cover Art".

## Tests

Each change from 0003 on has its tests in `tests/`, with fake players, a fake Jellyfin and tiny MP3s made with ffmpeg,
all in temporary folders. Those of 0014 do the same with libgpod and with `gpod_py` and compare (the ones that need
libgpod are skipped without it). Each file runs on its own, and all of them also pass with
`MUSICSYNC_IPOD_BACKEND=pygpod`:

```sh
cd vendor/music-sync/tests
for t in test_*.py; do PYTHONPATH=.. python3 -m unittest "${t%.py}"; done
```
