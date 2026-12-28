# Jellywheel guide

**English** · [Español](guide.es.md) · [Back to the README](../README.md)

- [Choosing the music](#choosing-the-music)
- [What it changes on the player](#what-it-changes-on-the-player)
- [How it works out the space](#how-it-works-out-the-space)
- [Stopping, unplugging and ejecting](#stopping-unplugging-and-ejecting)
- [Podcasts and audiobooks](#podcasts-and-audiobooks)
- [Music videos](#music-videos)
- [Problems and solutions](#problems-and-solutions)
- [Check the download](#check-the-download)
- [Where things are kept](#where-things-are-kept)

## Choosing the music

Each player takes its music from one place at a time: **Jellyfin Playlists** or **Folders on This Computer** (under
**Music From** in the window). Different players can use different ones. Changing it asks first, because the next sync
leaves only what's chosen in the new place; what you had chosen in the other is kept in case you go back.

### From folders

You tick artists (the folders at the top of your music folder), albums (the folders inside them) and the `.m3u` and
`.m3u8` playlists found anywhere in it.

- A ticked artist or album includes the songs you add to it later. If you untick one album of a ticked artist, the others
  stay ticked one by one, so a new album of that artist isn't added by itself.
- A playlist goes on the player as a playlist, in its order, with its songs, even if their folders aren't ticked. Songs
  it names that aren't in your music folder are skipped.
- It won't sync if a ticked folder or playlist is gone or has no songs (the window shows it and offers to remove it), or
  if more than half of the player would go because most of the ticked files are missing.

### From Jellyfin

You tick playlists, and Jellyfin's favorites if you want. **All Playlists** includes the
favorites and the ones you create later.

- **The files are read from this computer, not downloaded from Jellyfin.** The music folder must have the same folders
  and file names as Jellyfin's library: that's how each song is matched. It can be a local folder or a network drive.
- Plays and favorites from the iPod go back to Jellyfin at each sync, and Jellyfin's go to the iPod.
- It won't sync if Jellyfin can't be reached, or if a chosen playlist was deleted. The window shows its name and offers to
  remove it, or to use the new one if you made another with the same name.
- The API key is stored in a file on this computer, unencrypted. Jellyfin gives these keys full control of the server:
  make one just for Jellywheel, so you can revoke it on its own.

## What it changes on the player

- Songs the player can play are copied as they are. Lossless ones (FLAC, ALAC) are usually converted to MP3 V0; the window
  shows what will happen under **How It's Calculated**. WMA files aren't copied, and it tells you how many there are.
- On an iPod, the songs go into Apple's database. Rockbox sees them too.
- If Rockbox keeps a play log, its plays (of at least half the song, or 4 minutes) are added to the iPod's own play counts,
  and the log is emptied.
- On an iPod, five smart playlists are added, which it keeps up to date itself: Recently Added, Most Played, Recently
  Played, Never Played and Not Heard in a While. One of your own with the same name stays as it is.
- Files and playlists that you copied to the player yourself are never changed or removed. If one has the same name as a
  song or playlist you choose, yours is used, and the preview says so.
- **Covers** come from the album's folder (`cover`, `folder` or `front`, as `.jpg`, `.jpeg` or `.png`) or, without one,
  from the picture inside the album's first song. Images that only Jellyfin has aren't used.
- Two hidden folders are added: `.musicsync` (settings and what was copied) and, if you use videos, podcasts
  or audiobooks, `.jellywheel`.
- What gets deleted is explained in [the README](../README.md#before-you-sync-what-it-deletes).

## How it works out the space

The figures are estimates (≈), made with the same sums the sync uses:

- a song copied as it is counts its file; a converted one, its length at the MP3's bit rate;
- plus its cover, the iPod's menu artwork and its share of the database;
- a song in two playlists counts once.

**Space for Music** is the disk, minus a reserve (1 GB on an iPod), minus what isn't Jellywheel's music. It's measured
when the player is connected and remembered, so you can choose with the player unplugged.

If the music doesn't fit, nothing is changed. **When the player is nearly full, a change can take two syncs**, because the
new songs are written before the old ones are removed: sync once after unticking, and again after ticking the new ones.

## Stopping, unplugging and ejecting

**Stop** ends a sync safely. What was copied stays, and the next sync copies the rest.

**Don't unplug the iPod while it's syncing.** If it happens, plug it in again and sync: it carries on with what's
missing. While it syncs, Jellywheel asks the computer not to go to sleep. On a laptop, don't close the lid: a Mac sleeps
anyway.

When it finishes, it ejects the player, unless you turn off **Eject When Done**. On Rockbox, the USB screen stays until
you unplug the cable, even after ejecting: once Jellywheel says you can, unplug it.

## Podcasts and audiobooks

**New.** On a real iPod Video (5G, on Linux), two podcast episodes from Audiobookshelf were copied, played in ProkBox and
listed with their covers by Apple's firmware. One was heard to the end in Apple's firmware: the next sync took it off, marked it as finished in
Audiobookshelf and put on the next one. A folder as the source, and audiobooks, have only been tried on simulated iPods. The section is off until you turn on **Copy Podcasts and
Audiobooks**. They go after the music, so the player needs some music chosen too.

They come from one of two places. Jellywheel doesn't download podcasts from the internet by itself.

| | Audiobookshelf | A folder on this computer |
|---|---|---|
| Podcasts | the newest unfinished episodes of each one you tick: 3, or the number you choose | every episode in the folder |
| Audiobooks | the ones you tick, whole | the ones you tick, whole |
| What you finish | comes off by itself, and is marked as finished in Audiobookshelf | stays until you take it off |

[Audiobookshelf](https://www.audiobookshelf.org) is a free server for your own podcasts and audiobooks, which remembers what
you've heard. The automatic options need it.

### Setting up Audiobookshelf

1. In Audiobookshelf, go to Settings → API Keys and create a key for your own user: what you finish is marked for the user
   the key belongs to.
2. In Jellywheel's **Preferences**, write the server's address and the key, press **Test**, and then **Save**.
3. In the player's page, turn on **Copy Podcasts and Audiobooks**, and tick yours.

<img src="../data/screenshots/8-audiobookshelf-en.png" width="460" alt="Preferences: Audiobookshelf's address and API key, and below, the podcast and audiobook folders">

Jellywheel only reads your library and marks what you finish: it never deletes or changes anything else there. The files are
downloaded from the server, so you don't need its folder. The key is stored on this computer, unencrypted.

### Using a folder

Choose a podcast folder, an audiobook folder or both in **Preferences**, and press **Save**. Jellywheel only reads them.

```
Podcasts/                     Audiobooks/
  A podcast/                    A book.m4b
    Episode 1.mp3               An author/
    Episode 2.mp3                 Another book/
                                    01.mp3
                                    02.mp3
```

Each folder is a podcast or a book, and so is a loose file. Books can also be inside a folder for their author. A book
in several discs can have a folder for each (`CD 1`, `CD 2`).

### Where they show up

- **On an iPod with Apple's firmware:** in its Podcasts and Audiobooks menus, not among the songs.
- **With [ProkBox5g](https://github.com/prokbox/prokbox5g):** also in its Podcasts and Audiobooks menus. It's the same copy.
- **With Rockbox:** it has no menus for them. The files say `Podcast` or `Audiobook` as their genre.
- **On a player that works as a USB drive:** in the `Podcasts` and `Audiobooks` folders, with a folder for each podcast or
  book.

MP3 and AAC files (`.mp3`, `.m4a`, `.m4b`) usually go as they are, and most other formats are converted to MP3. What
doesn't fit is left out; a book goes whole or not at all. If you stop a sync, or the server goes away halfway through a
book, the files already copied stay and the next sync adds the rest.

### When something comes off

Only what Jellywheel copied, and never because of its age:

- **With both:** when you untick it. If you switch to the other place, what came from the first one comes off once you've
  ticked something in the new one.
- **With Audiobookshelf:** when you finish it, on the player or there, when newer episodes push it out of the number you
  chose (it waits until the new one is on the player or, without room for both, ready to be copied: if that copy is cut short, it arrives with the next sync), or when an episode you haven't started is deleted there. An episode you've started stays until you finish it. A book in several files is finished when you've heard
  all of them.
- **With a folder:** when you delete an episode from its podcast's folder. To take off a whole podcast or book, untick it
  before deleting it.

**If Audiobookshelf or the folder can't be read, or is empty, nothing comes off.** The same if a podcast or book you ticked
is no longer there: the window shows it, and none of this syncs until you press **Remove**. Turning off the switch
leaves on the player what was already copied.

### So that what you hear in ProkBox5g or Rockbox counts

Those two only write down what you hear if their play log is on, and it's off to begin with. **While it's off, the episodes you finish
there don't come off by themselves**; you can still mark them as finished in Audiobookshelf. Apple's firmware needs nothing.

- **ProkBox5g:** it has no menu for it. Open `.rockbox/config.cfg` on the iPod with a text editor and leave the line
  `play log: on`. Then restart the iPod.
- **Rockbox:** Settings → Playback Settings → Logging, or the same line.

An episode or a book's file counts as finished at 90% with 10 minutes or less to go, or in its last minute if it lasts 10
minutes or more.

## Music videos

Only for players that take their music from Jellyfin, and for iPods that play video. The **Videos** section is off until
you turn on **Copy Videos**. You tick video playlists and, if you want, the favorite videos of some libraries.

- After the music, each video is converted to 320×240 and copied to the `Music Videos` folder on the player. That's
  where firmware that plays videos from folders finds them, such as
  [ProkBox5g](https://github.com/prokbox/prokbox5g) on the iPod Video. **Apple's firmware doesn't see them there.**
- Each video playlist you ticked is also written to the `Video Playlists` folder on the player, in Jellyfin's order.
  Firmware that doesn't know that folder ignores it; the videos themselves work the same. No released firmware reads it
  yet. If you change one of those files by hand, it's yours from then on: Jellywheel doesn't touch it again, and writes
  its own next to it with a number.
- If you turn off **Copy Videos**, the videos and their playlists already on the player stay there.
- With **Also in Apple's Firmware**, they go in Apple's database instead, and show up in Videos → Music Videos.
- The converted videos are kept on the computer, up to 5 GB, so they aren't converted again.
- Only the videos Jellywheel copied are ever removed. The ones that don't fit are left out.
- Unlike songs, a video that isn't in your folders is downloaded from Jellyfin.

## Problems and solutions

### The player doesn't appear

- Wait a few seconds, then try another cable or USB port. The iPod's screen should say it's connected.
- It has to show up in your file manager as a disk. If iTunes ejects it, open iTunes, select the iPod and turn on
  **Enable disk use**, and then close iTunes.
- **On Windows and Linux**, an iPod formatted on a Mac (HFS+) can't be used. Restoring it with iTunes on Windows changes
  its format and **erases everything on it**.
- **On a Mac**, some people report that recent versions of macOS don't mount old iPods. When you add the player or press
  Sync Now, Jellywheel tries to mount it, and may ask for your administrator password to do so. It never asks just because
  you plugged it in.

### It asks for the iPod's model number

The iPod classic and the nano 3rd and 4th generation may need it, because their database is signed. The number is on the
iPod itself, under Settings → About (for example, MC297). Write it in **iPod Model Number**, in the player's page: the field
is there when the iPod doesn't say which model it is.

### It doesn't sync when I plug it in

- The tray icon has to be running: it's the one that syncs. Opening the window starts it.
- Check **Sync When Plugged In** for that player.
- On Windows and macOS, a player whose first sync hasn't finished well yet doesn't sync on its own: open the window, press
  **Sync Now** and accept the preview.

### There's something wrong with the iPod's music

**Check the iPod**, in the icon's menu, looks at its database and files without changing anything. The last five different
copies of its database are kept on the computer. To list them, and to put one back, on Linux from Jellywheel's folder:

```bash
python3 -m jellywheel musicsync ipod-restore "iPod's name"
python3 -m jellywheel musicsync ipod-restore "iPod's name" "copy's name"
```

This restores the list of songs, not the songs. Then sync again.

### ProkBox5g shows a four-letter name at 0:00

It happens if you press play right after a sync took off the episode that was playing: ProkBox5g still remembers it, but the
file is no longer there. Restart the iPod (hold Menu and the center button until the screen goes dark).

### On a Mac, the window takes a long time to appear

It was seen on a Mac without a graphics card, a virtual machine: 20 seconds. Quit Jellywheel and open it from Terminal, drawing
without the card: `GSK_RENDERER=cairo /Applications/Jellywheel.app/Contents/MacOS/Jellywheel`. If it's a normal Mac, please
[tell us](https://github.com/techthropic/jellywheel/issues/new/choose).

### Reporting a problem

Open a [report](https://github.com/techthropic/jellywheel/issues/new/choose) and add the log (**Log**, in the window's
menu). It's in English, except for some errors, which are in the window's language. **Read it before sharing it**: it can have names of songs, playlists and folders, and your
server's address.

## Check the download

The releases page gives the SHA-256 of each file. Work out the one of your copy and compare them: they must be the same.

```powershell
# Windows, in PowerShell, from the folder with the download
Get-FileHash .\Jellywheel-Setup-<version>.exe
```

```bash
# macOS, in Terminal, from the folder with the download
shasum -a 256 Jellywheel-<version>-arm64.dmg
```

## Where things are kept

Nothing here is deleted when you uninstall, so it can be reused. **`music-sync` has the Jellyfin API key, and
`jellywheel`, the Audiobookshelf one.**

| | Windows | macOS | Linux |
|---|---|---|---|
| Jellywheel's settings, Audiobookshelf and its API key | `%APPDATA%\jellywheel` | `~/Library/Application Support/jellywheel` | `~/.config/jellywheel` |
| Log | `%LOCALAPPDATA%\jellywheel\state` | `~/Library/Application Support/jellywheel/state` | `~/.local/state/jellywheel` |
| Music folder, Jellyfin and API key | `%APPDATA%\music-sync` | `~/Library/Application Support/music-sync` | `~/.config/music-sync` |
| Copies of the iPods' databases | `%LOCALAPPDATA%\music-sync\data` | `~/Library/Application Support/music-sync/data` | `~/.local/share/music-sync` |
| Temporary files and converted videos | `%LOCALAPPDATA%\jellywheel\cache`, `%LOCALAPPDATA%\music-sync\cache` | `~/Library/Caches/jellywheel`, `~/Library/Caches/music-sync` | `~/.cache/jellywheel`, `~/.cache/music-sync` |

If you use the original music-sync on the same computer, it shares the `music-sync` folders.
