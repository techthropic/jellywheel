# Jellywheel on Linux

**English** · [Español](linux.es.md) · [Back to the README](../README.md)

## What it needs

- **Ubuntu 24.04, Debian 13, Fedora 40, or newer, or Arch**, with systemd. Debian 12 and Ubuntu 22.04 have a GTK and a
  libadwaita too old for the window. It's used daily on Ubuntu 24.04 with GNOME; the installer has also been run on a clean
  Fedora 40, in a container. The others haven't been tried.
- Python 3.11 or newer, GTK 4.10 and libadwaita 1.5 for the window, GTK 3 and libnotify for the tray icon.
- `ffmpeg` built with LAME, to convert; `python3-jeepney`, to see the players; and `libgpod`, for iPods.
- On GNOME, the [AppIndicator extension](https://extensions.gnome.org/extension/615/appindicator-support/) for the icon
  (Ubuntu ships it). Without it, Jellywheel still syncs when you plug the player in, but there's no icon to see.

`install.sh` checks all this and says what's missing. To install everything beforehand:

```bash
# Ubuntu, Debian
sudo apt install git gettext ffmpeg python3-gi python3-jeepney gir1.2-gtk-3.0 gir1.2-gtk-4.0 gir1.2-adw-1 \
  gir1.2-notify-0.7 gir1.2-ayatanaappindicator3-0.1 libgpod4
```

```bash
# Fedora
sudo dnf install git gettext ffmpeg-free python3-gobject python3-jeepney gtk3 gtk4 libadwaita libnotify \
  libayatana-appindicator-gtk3 libgpod
```

```bash
# Arch
sudo pacman -S --needed git gettext ffmpeg python-gobject python-jeepney gtk3 gtk4 libadwaita libnotify \
  libayatana-appindicator libgpod
```

`gettext` is only for the interface in Spanish. Fedora's `ffmpeg-free` can't convert the optional music videos, because it
doesn't have libx264: for those, use RPM Fusion's `ffmpeg`.

## What install.sh does

It installs for your user only, without `sudo`, and runs from the folder where you cloned it: don't delete or move that
folder. It:

1. checks what's missing;
2. compiles the Spanish translation;
3. adds **Jellywheel** to the applications menu; and
4. starts the tray icon as a user service, `jellywheel.service`, which also starts with your session.

music-sync comes included, so nothing else is downloaded.

## Update

```bash
cd ~/.local/share/jellywheel/app
git pull
./install.sh
```

If a player is syncing, it waits for it to finish.

## The service

```bash
systemctl --user status jellywheel.service      # is it running?
systemctl --user restart jellywheel.service     # restart it
journalctl --user -u jellywheel.service         # why it didn't start
```

**Quit**, in the icon's menu, closes it until the next session or until you open the window.

## Uninstall

```bash
./install.sh uninstall
```

It waits for a sync in progress, gives the connected players back the settings they had (plug in the others and run it
again) and removes the service, the menu entry and the icons. It leaves, and lists, your settings, the log and the copies
of the iPods' databases: see [where things are kept](guide.md#where-things-are-kept). Then you can delete the folder.
