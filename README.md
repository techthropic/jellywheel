# Jellywheel

**English** · [Español](README.es.md)

**Put your music on an old iPod without iTunes, and keep it up to date.** Tick your Jellyfin playlists, or artists and albums
from a folder. After the first time, plugging the iPod in is enough. It can carry your podcasts and audiobooks too.

For anyone with a click-wheel iPod in a drawer. On Linux, Windows and Mac.

<img src="data/screenshots/demo-en.gif" width="520" alt="Demo: ticking three Jellyfin playlists in Jellywheel, pressing Sync Now, and the iPod with 28 songs">

> **Status: early.** One person uses it on Linux with two iPod Videos. The Windows version is new.
> The macOS version is a **beta**: it passes the automatic tests on a Mac, but nobody has synced a real iPod with it yet.
> Podcasts are new: tried on one real iPod. Audiobooks haven't been tried on any yet.
> [Which devices have been tested](#devices) · [What a sync deletes](#before-you-sync-what-it-deletes)

## How it works

<img src="data/diagrams/flow-en.png" width="820" alt="Jellyfin says which songs, your music folder has the files, and Jellywheel copies them to the iPod">

**With [Jellyfin](https://jellyfin.org), the recommended way.** Make your playlists in Jellyfin, tick them in Jellywheel, and
they go to the iPod, along with your favorites. Change a playlist, and the iPod follows the next time you plug it in.
Jellyfin says *which* songs; the files are read from your music folder, so that folder has to be open on the same computer
(on its own disk, or as a network drive).

**Without a server.** Tick artists, albums and `.m3u` or `.m3u8` playlists straight from a folder on your computer. No
account needed.

It writes Apple's own music database, so the songs show up in the iPod's normal menus, and it works with iPods that run
[another firmware](#firmware) too. It also copies to players that work as a USB drive.

**Podcasts and audiobooks too, if you want.** They come from [Audiobookshelf](https://www.audiobookshelf.org), a free server
you run at home that keeps your podcasts and audiobooks and remembers what you've heard: the newest unfinished episodes go
on the player, and what you finish comes off by itself. Without it, they come from a folder on your computer, and you
manage them by hand. With ProkBox5g or Rockbox, [turn on their play log first](docs/guide.md#so-that-what-you-hear-in-prokbox5g-or-rockbox-counts). [How it works, and what's been
tried](docs/guide.md#podcasts-and-audiobooks).

<img src="data/diagrams/episode-en.png" width="820" alt="The newest unfinished episodes go on the iPod; the ones you finish come off, are marked as finished in Audiobookshelf, and the next one takes their place">

**Made for GNOME.** It's built with GTK 4 and libadwaita, and Linux with GNOME is where it was born and is used every day.
Windows and macOS get the same window.

## Is this what you're looking for?

- **Yes**, if you want to put music on an iPod Video, classic, nano or mini without iTunes, from Linux, Windows or a Mac;
  to sync Jellyfin playlists to an iPod; or to fill an iPod that runs Rockbox or ProkBox5g.
- **No**, if you have an iPod touch or an iPhone, or your music is in Apple Music or Spotify, which is locked to their apps.
- **Something else may suit you better:** [iOpenPod](https://github.com/therealsavi/iOpenPod) manages the whole iPod by hand,
  and finds and downloads podcasts on its own, which Jellywheel doesn't do.
  [Subpod](https://codeberg.org/rfranco/subpod) syncs iPods from Jellyfin and other servers as a background service, set up
  from a terminal. Jellywheel is for choosing in a window and then just plugging in.

## Install

The download is on the [releases page](https://github.com/techthropic/jellywheel/releases/latest).

| System | Download |
|---|---|
| Windows | `Jellywheel-Setup-<version>.exe` |
| macOS (beta) | `Jellywheel-<version>-arm64.dmg`: Apple Silicon (M1 or later), macOS 15 or newer |
| Linux | no download: [install from the source](#linux) |

The Windows and macOS versions **aren't signed**, because signing costs money every year. The system will warn you that
it doesn't know who made them. The warning means exactly that; it doesn't mean that something was
found. If you'd rather be sure the file is the one published here, [check it](docs/guide.md#check-the-download) before
opening it.

### Windows

1. Open `Jellywheel-Setup-<version>.exe`.
2. If a blue window says "Windows protected your PC", click **More info** and then **Run anyway**.
3. Open **Jellywheel** from the Start menu.

### macOS

**It's a beta.** It was built and tested on a Mac in the cloud: it opens, it converts music, and it syncs to simulated
iPods. **Nobody has tried it yet with a real iPod, or on their own Mac.** If you do,
[tell us how it went](https://github.com/techthropic/jellywheel/issues/new/choose).

You need Apple Silicon (M1 or later) and macOS 15 or newer. There's no version for Intel Macs: the libraries it needs are no
longer made for them.

1. Open the `.dmg` and drag **Jellywheel** to **Applications**.
2. Open it. macOS says it can't verify it: close that message without moving the app to the Trash.
3. Go to **System Settings → Privacy & Security**, scroll down to the message about Jellywheel and click **Open
   Anyway**. macOS asks you to confirm, and may ask for your password. You may have to do this again after
   updating.

If macOS asks whether Jellywheel can use files on a removable or network drive, allow it: the iPod is one.

### Linux

You need Ubuntu 24.04, Debian 13, Fedora 40, or newer, or Arch.

```bash
git clone https://github.com/techthropic/jellywheel.git ~/.local/share/jellywheel/app
cd ~/.local/share/jellywheel/app
./install.sh
```

Run it from your desktop session and without `sudo`. If something is missing, it names the packages and gives you the
command to install them. The details are in [Jellywheel on Linux](docs/linux.md).

### Updating

Close Jellywheel's window first. Your settings, your players and what you chose are kept.

- **Windows:** run the new installer over the old version.
- **macOS:** quit from the icon in the menu bar, drag the new app to **Applications** and choose **Replace**.
- **Linux:** `cd ~/.local/share/jellywheel/app && git pull && ./install.sh`

## First steps

### 1. Say where your music is

<img src="data/screenshots/1-source-en.png" width="400" alt="The first screen, with two buttons: Folders on This Computer and Jellyfin Playlists"> <img src="data/screenshots/2-jellyfin-en.png" width="400" alt="Preferences: Jellyfin's address, user and API key, the connection test, and the music folder">

- **Jellyfin Playlists…**: enter your server's address, your user and an API key (in Jellyfin: Dashboard → API Keys), and
  press **Test**. Then choose the music folder: **the same one Jellyfin reads**, opened from this computer, and press
  **Save**. If it's on another machine, connect it first as a network drive.
- **Folders on This Computer…**: choose your music folder. It should have a folder per artist, with a folder per album
  inside. That's all the setup there is.

### 2. Add your iPod

Plug it in and press **Add Player…** Choose its disk, a name and its type. This only writes a small settings file on it.

<img src="data/screenshots/3-add-en.png" width="460" alt="Add Player: the iPod's disk, its name and its type">

### 3. Tick what you want on it

Playlists from Jellyfin, or artists and albums from your folder. It shows how much room each one takes and whether it all
fits.

<img src="data/screenshots/4-choose-jellyfin-en.png" width="400" alt="Jellyfin playlists with a checkbox each, and the room they take or free"> <img src="data/screenshots/4-choose-folders-en.png" width="400" alt="Artists and albums from a folder, with the total at the bottom">

**Podcasts and audiobooks**, if you want them: write Audiobookshelf's address and an API key in **Preferences**, or choose a
folder there, and press **Save**. Then turn on **Copy Podcasts and Audiobooks** in the player's page, and tick yours. The
player needs some music chosen too.
[Step by step](docs/guide.md#podcasts-and-audiobooks).

<img src="data/screenshots/7-podcasts-en.png" width="400" alt="Podcasts and audiobooks from Audiobookshelf, with a checkbox each and how many episodes of each podcast to keep on the player">

### 4. Look before you sync

**Preview Changes** lists what would be copied and removed, without touching anything. On Windows and macOS it appears by
itself the first time, and no music is touched until you accept it.

<img src="data/screenshots/5-preview-en.png" width="560" alt="The preview: how many songs would be written, renamed and removed, one by one">

### 5. Press Sync Now

Wait for the notification saying you can unplug it. **Stop** is safe: what was copied stays, and the rest goes next time.

<img src="data/screenshots/6-syncing-en.png" width="400" alt="A sync in progress, with its percentage and the Stop button">

### After that, just plug it in

<img src="data/diagrams/plug-en.png" width="820" alt="Each time you plug it in: Jellywheel recognizes it, compares, copies and ejects it">

The icon in the tray (the menu bar on a Mac) does this on its own. You can turn it off for each player with **Sync When
Plugged In**. On Windows and macOS, the icon only starts with your session if **Start When You Log In** is on in
Preferences.

If the iPod doesn't appear, look at [problems and solutions](docs/guide.md#problems-and-solutions).

## Before you sync: what it deletes

<img src="data/diagrams/keep-en.png" width="820" alt="A sync adds what you ticked, removes what Jellywheel copied and you unticked, and leaves alone what other programs put there">

**Syncing removes from the player the songs that Jellywheel copied and that you no longer have chosen.** Untick an
artist or a playlist, and its songs come off at the next sync. The same happens if you delete the songs from your
music folder, or take them out of the playlist. Your computer's music is never changed.

- **On Windows and macOS**, the first sync of each player shows a preview that you have to accept. It never starts on
  its own. Once one has finished well, the next ones run without asking. On Linux there is no such step: use **Preview
  Changes** if you want to look first.
- **Music that iTunes or another program put on the iPod stays**, and takes up room. If you also choose it in
  Jellywheel, it will be there twice.
- **Files in the iPod's hidden `iPod_Control/Music` folder that its database doesn't list are deleted**, because they're
  taken for leftovers of an interrupted sync. Don't keep files of your own there. If the database is missing or empty (a
  damaged iPod), it refuses to sync, so you can rescue the music first.
- **Podcasts and audiobooks** that Jellywheel copied come off when you untick them, and, with Audiobookshelf, when you
  finish them or newer episodes take their place. [The details](docs/guide.md#when-something-comes-off).
- **Don't sync the same iPod with iTunes or the Finder as well.** They may offer to erase it and start over.
- Before each sync of an iPod, a copy of its database is saved on your computer. It's the list of songs, not the songs
  themselves: keep the originals.

It stops without changing anything if nothing is chosen, the music doesn't fit, the music folder is missing, or a chosen
playlist or folder has disappeared.

## Devices

**This list grows with you.** Two iPods and one person can't cover twenty years of models. If you have one of the 🟡, you
can be the first to confirm it: **[tell us how it went](https://github.com/techthropic/jellywheel/issues/new?template=it-worked.yml)**. It takes a minute, and your name goes in the
last column if you want.

✅ synced with a real one · 🟡 it should work, and nobody has confirmed it yet · ❓ doubtful · ❌ it doesn't work

| Device | Linux | Windows | macOS | Confirmed by |
|---|:---:|:---:|:---:|---|
| **iPod Video**, 5th generation (2005) | ✅ | 🟡 | 🟡 | Techthropic |
| **iPod Video**, 5.5 generation (late 2006) | ✅ | ✅ | 🟡 | Techthropic |
| **iPod classic**, 6th generation (2007), 80 and 160 GB | 🟡 | 🟡 | 🟡 | *you?* |
| **iPod classic**, 6.5 generation (2008), 120 GB | 🟡 | 🟡 | 🟡 | *you?* |
| **iPod classic**, 7th generation (2009), 160 GB | 🟡 | 🟡 | 🟡 | *you?* |
| **iPod nano**, 1st and 2nd generation (2005, 2006) | 🟡 | 🟡 | 🟡 | *you?* |
| **iPod nano**, 3rd and 4th generation (2007, 2008) | 🟡 | 🟡 | 🟡 | *you?* |
| **iPod mini**, 1st and 2nd generation (2004, 2005) | 🟡 | 🟡 | 🟡 | *you?* |
| **iPod**, 3rd and 4th generation, and **iPod photo** (2003 to 2005) | 🟡 | 🟡 | 🟡 | *you?* |
| **iPod**, 1st and 2nd generation (2001, 2002): they need a FireWire port | ❓ | ❓ | ❓ | *you?* |
| **iPod nano**, 5th generation and later (2009 on) | ❓ | ❌ | ❌ | |
| **iPod shuffle**, all of them | ❓ | ❌ | ❌ | |
| **iPod touch, iPhone** | ❌ | ❌ | ❌ | |
| **Players that work as a USB drive** | 🟡 | 🟡 | 🟡 | *you?* |

- **iPod classic, nano 3rd and 4th generation:** their music database has to be signed. The code does it, but we haven't
  tried it with a real one. The author of pygpod, which part of our code comes from, reports a 6th and a 7th generation
  classic working on Linux. They may also ask for [their model number](docs/guide.md#it-asks-for-the-ipods-model-number).
- Where it says ❌ on Windows and macOS for the nano and the shuffle, Jellywheel refuses them and changes nothing on them.

### Firmware

| Firmware | Tested on | |
|---|---|---|
| **Apple's original**, 1.3 | iPod Video 5G and 5.5G | ✅ |
| **[ProkBox5g](https://github.com/prokbox/prokbox5g)**, 0.9.0 | iPod Video 5G and 5.5G | ✅ The one we use every day: a free version of Rockbox made for these two iPods, with menus in the spirit of the original. It also plays the music videos |
| **[Rockbox](https://www.rockbox.org)**, 4.0 | iPod Video 5G | ✅ |

The same sync works for Apple's firmware and for the other one, so an iPod with both sees the same music in each.

### Systems

| System | What was tested |
|---|---|
| **Linux** | ✅ With real iPods, in daily use on Ubuntu 24.04 with GNOME. Other desktops: not tried |
| **Windows 11** | 🧪 In a virtual machine, with a real iPod Video (5.5G) that already had music and videos: songs added, nothing else changed. Jellyfin on Windows: not tried yet |
| **macOS** | 🧪 Beta. On a Mac in the cloud (Apple Silicon, macOS 15.5): it opens, and the automatic tests pass with simulated iPods, FAT32 and HFS+. **Never with a real iPod**, so the macOS column above is what we expect |

- **iPods formatted on a Mac (HFS+)** only work with the macOS version, and that is beta: never tried with a real one.
  On Windows and Linux, the iPod has to be in Windows format (FAT32). Changing the format erases it.
- **Music videos** are optional and need Jellyfin; they can't be chosen from folders. See
  [the guide](docs/guide.md#music-videos).
- **Podcasts** were tried on one real iPod Video, on Linux. **Audiobooks** only pass the automatic tests with simulated iPods:
  nobody has tried them on a real one.

**Did you try it? [It worked](https://github.com/techthropic/jellywheel/issues/new?template=it-worked.yml) · [It didn't, or something else](https://github.com/techthropic/jellywheel/issues/new/choose)**. Both help just as much: a failure with
its details is what gets the next iPod working.

## Uninstall

First, with each player plugged in, press **Stop Managing…** in the window. It gives the player back the settings it had
and deletes no music.

- **Windows:** quit from the tray icon, then Settings → Apps → Installed apps → **Jellywheel** → Uninstall.
- **macOS:** turn off **Start When You Log In** in Preferences, quit from the icon in the menu bar, and move Jellywheel
  to the Trash.
- **Linux:** run `./install.sh uninstall` from its folder.

**The music stays on the player.** Your settings stay on the computer, **including the Jellyfin and
Audiobookshelf API keys**, along with the log and the copies of the iPods' databases.
[Where each thing is](docs/guide.md#where-things-are-kept), if you want to delete it by hand. You can also revoke each key in its server.

## More

- [Guide](docs/guide.md): how choosing works, podcasts and audiobooks, videos, space, ejecting, problems and where
  things are kept.
- [Jellywheel on Linux](docs/linux.md): packages, the service, updating.
- [Contributing](CONTRIBUTING.md) and [changelog](CHANGELOG.md). Using an AI assistant? Point it at [AGENTS.md](AGENTS.md).

This is a personal project: reports are read, but there are no promised times.

## Who makes this

**An iPod from 2005 doesn't ask for an account, a subscription or permission to play your music.**

So when did the things we buy stop being ours? That's one of the questions behind **Techthropic**, a documentary channel, in
Spanish, about how technology changes culture, power, the economy and daily life. The first films are on the way:
**[subscribe on YouTube to catch the first one](https://www.youtube.com/@Techthropic)**.

Also on [Instagram](https://www.instagram.com/techthropic) · [TikTok](https://www.tiktok.com/@techthropic) ·
[X](https://x.com/techthropic)

## Credits and license

Jellywheel stands on the work of others:

- **[music-sync](https://github.com/harry42203/music-sync)**, by Ballycon (GPL-3.0-or-later), does the syncing. **For now,
  Jellywheel carries its own patched copy** of version 0.5.9: the patches add Windows and macOS, choosing from folders, and
  protection for music that isn't ours ([every change](vendor/music-sync/CHANGES.md)). We're going to offer them to its
  author. If they're adopted, Jellywheel will be able to use the original directly, with no copy of its own. Until then,
  problems with this copy are ours: please don't report them to its author.
- **[pygpod](https://github.com/Bionded/pygpod)**, by Yurii Kovrihin (LGPL-2.1-or-later), is used to write the iPod's
  database on Windows and macOS. Part of version 0.2.3 is included; [which part](vendor/pygpod/README.md). It descends from
  libgpod, which is what Jellywheel uses on Linux.

- **[ProkBox5g](https://github.com/prokbox/prokbox5g)**, the firmware we use on our iPods: the way music videos are converted follows its converter's.
- The Windows and macOS versions carry [GTK](https://www.gtk.org), libadwaita, [Python](https://www.python.org),
  [FFmpeg](https://ffmpeg.org) (GPL build), [pystray](https://github.com/moses-palmer/pystray) (LGPL-3.0) and other free
  software. The `licenses` folder inside the program lists each one, with its license and where its source is.

Jellywheel is free software under the [GPL-3.0-or-later](LICENSE), including its icons and drawings. It was built with
Claude (Anthropic) as a coding assistant.

Jellywheel isn't made, endorsed or supported by the Jellyfin project or by Apple. iPod, iTunes and Mac are trademarks of
Apple Inc.
