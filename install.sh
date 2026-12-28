#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 Techthropic
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Installs Jellywheel for this user (no sudo): the tray icon as a systemd user service and the window in the
# applications menu, running from this folder. music-sync comes with it, in vendor/.
#
#   ./install.sh             install, or update after pulling a new version
#   ./install.sh uninstall   give the players back their own settings, and remove the service and the menu entry
#
# A sync in progress is never cut: both wait for it to end.
set -euo pipefail

AQUI="$(cd "$(dirname "$0")" && pwd)"
APP_ID="$(sed -n 's/^APP_ID = "\([^"]*\)".*/\1/p' "$AQUI/jellywheel/core.py")"
CONFIG="${XDG_CONFIG_HOME:-$HOME/.config}"
DATOS="${XDG_DATA_HOME:-$HOME/.local/share}"
ESTADO="${XDG_STATE_HOME:-$HOME/.local/state}/jellywheel"
UNIDADES="$CONFIG/systemd/user"
UNIDAD="$UNIDADES/jellywheel.service"
ACCESO="$DATOS/applications/$APP_ID.desktop"
INICIO="$CONFIG/autostart/$APP_ID.Tray.desktop"
ICONOS="$DATOS/icons/hicolor"
export PYTHONPATH="$AQUI${PYTHONPATH:+:$PYTHONPATH}"

falla() { echo "Jellywheel: $*" >&2; exit 1; }

# Los íconos de Jellywheel (data/icons/hicolor/<tamaño>/apps/$APP_ID*.svg): la caché de hicolor del usuario, si existe,
# se rehace; si no, GTK puede no ver un ícono nuevo (o seguir viendo uno borrado).
actualizar_cache_iconos() {
  [ -f "$ICONOS/index.theme" ] || [ -f "$ICONOS/icon-theme.cache" ] || return 0
  for herramienta in gtk-update-icon-cache gtk4-update-icon-cache; do
    if command -v "$herramienta" >/dev/null; then "$herramienta" -q -t -f "$ICONOS" 2>/dev/null || true; fi
  done
}
iconos_de_jellywheel() { (cd "$AQUI/data/icons/hicolor" 2>/dev/null && find . -name "$APP_ID*.svg") || true; }
aviso() { echo "  ! $*"; }

esperar_sincronizacion() {
  # (progress.json tiene una entrada por reproductor que se está sincronizando; el ícono lo vacía al terminar)
  local avisado=""
  while systemctl --user is-active --quiet jellywheel.service 2>/dev/null \
        && python3 -c 'import json, sys; sys.exit(not json.load(open(sys.argv[1])))' "$ESTADO/progress.json" 2>/dev/null; do
    [ -n "$avisado" ] || { echo "A player is syncing: waiting for it to finish (Ctrl+C to leave everything as it is)…"; avisado=1; }
    sleep 5
  done
}

if [ "${1:-}" = "uninstall" ]; then
  esperar_sincronizacion
  systemctl --user disable --now jellywheel.service 2>/dev/null || true
  echo "Giving the players back their own settings:"
  python3 - <<'PY' || aviso "couldn't check the players"
import sys
from jellywheel import core
try:
    print(core.soltar_todos())
except Exception as e:  # noqa: BLE001  (sin UDisks, por ejemplo: un error de una línea, no un traceback)
    print(f"  {e}", file=sys.stderr)
    sys.exit(1)
PY
  rm -f "$UNIDAD" "$ACCESO" "$INICIO"
  iconos_de_jellywheel | while read -r i; do rm -f "$ICONOS/$i"; done
  actualizar_cache_iconos
  systemctl --user daemon-reload 2>/dev/null || true
  echo "Removed. Left in place (delete them by hand if you want):"
  echo "  Jellywheel's settings, with your Audiobookshelf API key if you added it: $CONFIG/jellywheel/"
  echo "  Jellywheel's log:       $ESTADO/"
  echo "  music-sync's settings, with your Jellyfin API key: $CONFIG/music-sync/"
  echo "  backups of your iPods' databases: $DATOS/music-sync/ipod-backups/"
  echo "  this folder (with the translations compiled into $AQUI/locale/)"
  exit 0
fi

echo "Checking what Jellywheel needs…"
command -v python3 >/dev/null || falla "python3 is needed (apt/dnf: python3, pacman: python)"
python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' || falla "Python 3.11 or newer is needed"
# (todo lo que falta se junta y se dice de una vez, con el comando de la distribución)
incompleto=""
python3 - <<'PY' || incompleto=1
import sys
try:
    import gi
except ImportError:
    print("  - PyGObject (apt: python3-gi, dnf: python3-gobject, pacman: python-gobject)", file=sys.stderr)
    sys.exit(1)
faltan = []
def cargar(nombre, v):
    try:
        gi.require_version(nombre, v)
        return __import__("gi.repository", fromlist=[nombre]).__dict__[nombre]
    except (ValueError, ImportError, KeyError):
        return None
def version(modulo):
    return f"{modulo.get_major_version()}.{modulo.get_minor_version()}"
gtk4 = cargar("Gtk", "4.0")
if gtk4 is None:
    faltan.append("GTK 4 for Python (apt: gir1.2-gtk-4.0, dnf: gtk4, pacman: gtk4)")
elif (gtk4.get_major_version(), gtk4.get_minor_version()) < (4, 10):
    faltan.append(f"GTK 4.10 or newer (this system has {version(gtk4)}; Ubuntu 24.04+, Debian 13+, Fedora 40+)")
adw = cargar("Adw", "1")
if adw is None:
    faltan.append("libadwaita (apt: gir1.2-adw-1, dnf: libadwaita, pacman: libadwaita)")
elif (adw.get_major_version(), adw.get_minor_version()) < (1, 5):
    faltan.append(f"libadwaita 1.5 or newer (this system has {version(adw)}; Ubuntu 24.04+, Debian 13+, Fedora 40+)")
if faltan:
    print("\n".join("  - " + f for f in faltan), file=sys.stderr)
    sys.exit(1)
PY
# (el ícono es GTK 3: se revisa en otro proceso, porque GTK 3 y 4 no se cargan juntos)
python3 - <<'PY' || incompleto=1
import sys
try:
    import gi
except ImportError:
    sys.exit(1)      # (ya lo dijo la revisión anterior)
faltan = []
for nombre, v, paquete in (("Gtk", "3.0", "GTK 3 for Python (apt: gir1.2-gtk-3.0, dnf: gtk3, pacman: gtk3)"),
                           ("Notify", "0.7", "libnotify (apt: gir1.2-notify-0.7, dnf: libnotify, pacman: libnotify)")):
    try:
        gi.require_version(nombre, v)
        __import__("gi.repository", fromlist=[nombre]).__dict__[nombre]
    except (ValueError, ImportError, KeyError):
        faltan.append(paquete)
if faltan:
    print("\n".join("  - " + f for f in faltan), file=sys.stderr)
    sys.exit(1)
PY
if [ -n "$incompleto" ]; then
  case "$( . /etc/os-release 2>/dev/null; echo " ${ID:-} ${ID_LIKE:-} ")" in
    *" debian "*|*" ubuntu "*) todo="sudo apt install gettext ffmpeg python3-gi python3-jeepney gir1.2-gtk-3.0 gir1.2-gtk-4.0 gir1.2-adw-1 gir1.2-notify-0.7 gir1.2-ayatanaappindicator3-0.1 libgpod4" ;;
    *" fedora "*) todo="sudo dnf install gettext ffmpeg-free python3-gobject python3-jeepney gtk3 gtk4 libadwaita libnotify libayatana-appindicator-gtk3 libgpod" ;;
    *" arch "*) todo="sudo pacman -S --needed gettext ffmpeg python-gobject python-jeepney gtk3 gtk4 libadwaita libnotify libayatana-appindicator libgpod" ;;
    *) todo="" ;;
  esac
  [ -z "$todo" ] || printf '\nEverything Jellywheel needs, in one command:\n  %s\n\n' "$todo" >&2
  falla "install what's missing above, then run ./install.sh again"
fi
python3 - <<'PY' || aviso "no tray icon library (apt: gir1.2-ayatanaappindicator3-0.1, dnf: libayatana-appindicator-gtk3, pacman: libayatana-appindicator): Jellywheel will sync without an icon"
import gi, importlib, sys
gi.require_version("Gtk", "3.0")
for n in ("AyatanaAppIndicator3", "AppIndicator3"):
    try:
        gi.require_version(n, "0.1"); importlib.import_module("gi.repository." + n); sys.exit(0)
    except (ValueError, ImportError):
        pass
sys.exit(1)
PY
bandeja="$(gdbus call --session --dest org.freedesktop.DBus --object-path /org/freedesktop/DBus \
           --method org.freedesktop.DBus.NameHasOwner org.kde.StatusNotifierWatcher 2>/dev/null || echo "?")"
case "$bandeja" in
  *true*) ;;
  "?") aviso "couldn't ask the desktop whether it shows tray icons (run ./install.sh from the desktop session to check)" ;;
  *) aviso "this desktop shows no tray icons right now (on GNOME: the AppIndicator extension, extensions.gnome.org/extension/615)" ;;
esac

if command -v msgfmt >/dev/null; then
  for po in "$AQUI"/po/*.po; do
    [ -e "$po" ] || continue
    idioma="$(basename "$po" .po)"
    mkdir -p "$AQUI/locale/$idioma/LC_MESSAGES"
    msgfmt -o "$AQUI/locale/$idioma/LC_MESSAGES/jellywheel.mo" "$po"
  done
else
  aviso "msgfmt not found (apt/dnf/pacman: gettext): the interface will be in English only"
fi

# Las plantillas de data/ llevan @JELLYWHEEL_DIR@ y @APP_ID@
reemplazar() {
  python3 -c 'import sys; t = open(sys.argv[1], encoding="utf-8").read(); sys.stdout.write(t.replace("@JELLYWHEEL_DIR@", sys.argv[2]).replace("@APP_ID@", sys.argv[3]))' \
    "$1" "$AQUI" "$APP_ID"
}
mkdir -p "$UNIDADES" "$(dirname "$ACCESO")" "$(dirname "$INICIO")"
reemplazar "$AQUI/data/jellywheel.service" > "$UNIDAD"
reemplazar "$AQUI/data/jellywheel.desktop" > "$ACCESO"
iconos_de_jellywheel | while read -r i; do install -D -m 644 "$AQUI/data/icons/hicolor/$i" "$ICONOS/$i"; done
actualizar_cache_iconos
# Al iniciar sesión, el servicio lo arranca graphical-session.target (GNOME, KDE). Otros escritorios (XFCE, MATE…) no
# lo activan: este acceso de inicio lo arranca igual (si ya está corriendo, no hace nada).
reemplazar "$AQUI/data/jellywheel-autostart.desktop" > "$INICIO"

# What music-sync needs to sync (checked every time: it's only used when syncing, so nothing else would say so)
faltan=()
python3 -c 'import jeepney' 2>/dev/null || faltan+=("python3-jeepney (apt/dnf) or python-jeepney (pacman): to see the players")
if ! { command -v ffmpeg && command -v ffprobe; } >/dev/null; then
  faltan+=("ffmpeg, built with LAME: to convert")
elif ! ffmpeg -hide_banner -encoders 2>/dev/null | grep mp3lame >/dev/null; then
  faltan+=("an ffmpeg built with LAME (this one has no mp3lame encoder): to convert")
fi
python3 -c 'import ctypes.util, sys; sys.exit(not ctypes.util.find_library("gpod"))' 2>/dev/null \
  || faltan+=("libgpod (apt: libgpod4, dnf/pacman: libgpod): for iPods with Apple's firmware")
# (los videos son opcionales: sin libx264 se avisa, pero la música sincroniza igual)
if command -v ffmpeg >/dev/null && ! ffmpeg -hide_banner -encoders 2>/dev/null | grep -w libx264 >/dev/null; then
  aviso "this ffmpeg has no libx264 encoder: music syncs, but the optional music videos can't be converted (Fedora: ffmpeg from RPM Fusion)"
fi
if [ ${#faltan[@]} -gt 0 ]; then
  echo
  echo "Before the first sync, install what music-sync still needs:"
  printf '  - %s\n' "${faltan[@]}"
fi

if ! systemctl --user show-environment >/dev/null 2>&1; then
  echo
  echo "Jellywheel is in the applications menu, but its tray service isn't installed: this session has no systemd user"
  echo "manager (a container, su/sudo, or a session without systemd). Run ./install.sh again from your desktop session."
  echo "Until then, the tray (and syncing when a player is plugged in) can be started by hand:"
  echo "  PYTHONPATH=$AQUI python3 -m jellywheel.tray"
  exit 1
fi
systemctl --user daemon-reload || falla "couldn't reload systemd's user manager"
systemctl --user enable jellywheel.service >/dev/null 2>&1 || falla "couldn't enable jellywheel.service"
esperar_sincronizacion
systemctl --user restart jellywheel.service
sleep 2
if systemctl --user is-active --quiet jellywheel.service; then
  echo "Jellywheel is running. Open «Jellywheel» from the applications menu to choose what goes on your player."
else
  falla "the service didn't start: journalctl --user -u jellywheel.service"
fi
