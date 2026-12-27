# Changelog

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
