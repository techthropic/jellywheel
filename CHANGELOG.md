# Changelog

## 0.2.0 (2026-12-28)

Podcasts and audiobooks.

### Added

- Podcasts and audiobooks, off until you turn them on. From [Audiobookshelf](https://www.audiobookshelf.org): the newest
  unfinished episodes of each podcast; what you finish comes off the player and is marked as finished there. Or from a
  folder on the computer, by hand and without those options. [The guide](docs/guide.md#podcasts-and-audiobooks) has the
  details, and [what to turn on](docs/guide.md#so-that-what-you-hear-in-prokbox5g-or-rockbox-counts)
  with ProkBox5g or Rockbox. Files without a picture get the cover of their podcast or book.
- The chosen Jellyfin video playlists are written to the player too, in a `Video Playlists` folder of their own. No
  released firmware reads them yet, and the ones that don't aren't affected.

### Fixed

- A song that moved in your library stays on the player until its new file is there, if it can be recognized: by the
  artist's folder and the file name or, on an iPod, also by its tags. Before, if that file couldn't be converted or you
  stopped the sync, the song was missing until a later sync. On a player that works as a USB drive without room for both,
  the old one still goes first, and Jellywheel says so.
- An `.mp3` or `.flac` file that's really in another format, such as MP2, is converted instead of failing.

### Not tested yet

- Podcasts were tried on one real iPod Video (5G), on Linux, with ProkBox and Apple's firmware. **Not on a real iPod yet:**
  audiobooks, and a folder as the source.

## 0.1.0 (2026-12-26)

First public version.

### Added

- Music from folders and `.m3u`/`.m3u8` playlists on the computer, or from Jellyfin playlists and favorites. Each player
  has its own choice.
- iPods with Apple's firmware, iPods with Rockbox, and players that work as a USB drive.
- A window that shows how much room the choice takes, and a tray icon that syncs each player when it's plugged in.
- A preview of what would change. On Windows and macOS, it has to be accepted before the first sync of each player.
- Optional music videos from Jellyfin, for iPods that play video.
- Includes music-sync 0.5.9 with [changes of its own](vendor/music-sync/CHANGES.md), so nothing else has to be installed for
  it.
- In English and Spanish.

### Not tested yet, and known limits

- Tested with real iPods on Linux (iPod Video 5G and 5.5G) and, once, on Windows (5.5G).
- **The macOS version is a beta**, added on 2026-12-27, for Apple Silicon and macOS 15 or newer. It passes the automatic tests
  on a Mac, and nobody has tried it with a real iPod.
- The Windows and macOS versions aren't signed.
- iPod nano 5th generation and later, and the shuffle, don't work on Windows or macOS.
- iPods formatted on a Mac (HFS+) only work with the macOS version, and haven't been tried with a real one.
