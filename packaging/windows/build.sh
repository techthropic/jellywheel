#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 Techthropic
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Builds dist/Jellywheel-Setup-<version>.exe. From MSYS2's UCRT64 shell, in any folder, with these installed:
#
#   pacman -S --needed mingw-w64-ucrt-x86_64-{python,python-gobject,python-pillow,python-six,python-tzdata,python-pip,gtk4,libadwaita} \
#             mingw-w64-ucrt-x86_64-{ffmpeg,librsvg,gettext-tools,pyinstaller,nsis}
#   python -m pip install --break-system-packages --no-deps pystray==0.19.5
set -euo pipefail
cd "$(dirname "$0")/../.."
[ "${MSYSTEM:-}" = UCRT64 ] || { echo "run it from MSYS2's UCRT64 shell" >&2; exit 1; }

rm -rf build dist
mkdir -p build/bin build/licenses
version="$(python packaging/prepare.py | tr -d '\r' | tail -1)"
cp "$MINGW_PREFIX/bin/ffmpeg.exe" "$MINGW_PREFIX/bin/ffprobe.exe" build/bin/

python -m PyInstaller --noconfirm --log-level WARN --distpath dist --workpath build/work packaging/jellywheel.spec

mkdir -p dist/Jellywheel/_internal/licenses
# The licenses, name and version of every MSYS2 package with a file inside, found by the name of each DLL
find dist/Jellywheel -iname '*.dll' -printf '%f\n' | sort -u | while read -r f; do
  if [ -e "$MINGW_PREFIX/bin/$f" ]; then echo "$MINGW_PREFIX/bin/$f"; fi
done | xargs pacman -Qqo | sort -u > build/packages
{ echo "Jellywheel for Windows includes these packages, built by MSYS2 (https://packages.msys2.org). Their licenses are in"
  echo "the folders beside this file (the GPL's text is LICENSE, in the folder above), and Python's packages are in"
  echo "PYTHON-PACKAGES.txt. The complete source of each one, as built, is at the address under it."
  echo
  xargs pacman -Qi < build/packages | awk -F' : ' '/^Name/{n=$2} /^Version/{v=$2} /^URL/{u=$2} /^Licenses/{print n, v, "-", $2, "-", u}' |
    while read -r name version rest; do
      echo "$name $version $rest"
      base="$(awk '/^%BASE%/{getline; print}' "/var/lib/pacman/local/$name-$version/desc")"
      echo "    https://repo.msys2.org/mingw/sources/${base:-$name}-$version.src.tar.zst"
    done
} > dist/Jellywheel/_internal/licenses/PACKAGES.txt
while read -r p; do
  for d in $(pacman -Qlq "$p" | grep '/share/licenses/.*/$' || true); do
    [ "$(basename "$d")" = licenses ] || cp -r "$d" dist/Jellywheel/_internal/licenses/ 2>/dev/null || true
  done
done < build/packages

makensis -V2 -INPUTCHARSET UTF8 -DVERSION="$version" -DROOT="$(cygpath -w "$PWD")" packaging/windows/installer.nsi
cd dist && sha256sum "Jellywheel-Setup-$version.exe" | tee "Jellywheel-Setup-$version.exe.sha256"
du -sh Jellywheel "Jellywheel-Setup-$version.exe"
