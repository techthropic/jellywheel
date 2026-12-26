#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 Techthropic
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Builds dist/Jellywheel-<version>-<arch>.dmg, for Macs with Apple Silicon and the macOS it runs on, or newer. With Homebrew:
#
#   brew install gtk4 libadwaita pygobject3 adwaita-icon-theme ffmpeg librsvg gettext
#   "$(brew --prefix)/bin/python3" -m venv --system-site-packages .venv && . .venv/bin/activate
#   pip install pyinstaller pillow six pyobjc-framework-Quartz && pip install --no-deps pystray==0.19.5
set -euo pipefail
cd "$(dirname "$0")/../.."
[ "$(uname)" = Darwin ] || { echo "run it on a Mac" >&2; exit 1; }
brew="$(brew --prefix)"

rm -rf build dist
mkdir -p build/bin build/licenses
version="$(python3 packaging/prepare.py | tail -1)"
# (PyInstaller finds the libraries they need and copies them too)
cp -L "$brew/bin/ffmpeg" "$brew/bin/ffprobe" build/bin/
chmod u+w build/bin/*

# The license files, versions and source addresses of the Homebrew packages (what goes inside is a part of them)
{ echo "Jellywheel for macOS includes parts of these packages, built by Homebrew (https://formulae.brew.sh). Their"
  echo "licenses are in the folders beside this file, and Python's packages are in PYTHON-PACKAGES.txt. The source each"
  echo "one was built from is at the address under it, and the recipe is in https://github.com/Homebrew/homebrew-core."
  echo
  brew info --json=v2 --installed | python3 -c 'import json, sys
for f in json.load(sys.stdin)["formulae"]:
    print(f["name"], f["installed"][0]["version"], "-", f["license"], "-", f["homepage"])
    print("   ", f["urls"]["stable"]["url"])'
} > build/licenses/PACKAGES.txt
for d in "$brew"/opt/*; do
  for f in "$d"/COPYING* "$d"/LICENSE* "$d"/LICENCE*; do
    [ -f "$f" ] || continue
    mkdir -p "build/licenses/$(basename "$d")"
    cp -L "$f" "build/licenses/$(basename "$d")/"
  done
done

python3 -m PyInstaller --noconfirm --log-level WARN --distpath dist --workpath build/work packaging/jellywheel.spec

# (not signed with an Apple account: an ad hoc signature, which Apple's chips require to run anything)
codesign --force --deep --sign - dist/Jellywheel.app
codesign --verify --deep --strict dist/Jellywheel.app

name="Jellywheel-$version-$(uname -m)"
mkdir build/dmg
cp -R dist/Jellywheel.app build/dmg/
ln -s /Applications build/dmg/Applications
. packaging/macos/retry.sh
retry hdiutil create -ov -volname Jellywheel -srcfolder build/dmg -fs HFS+ -format UDZO "dist/$name.dmg"
(cd dist && shasum -a 256 "$name.dmg" | tee "$name.dmg.sha256")
du -sh dist/Jellywheel.app "dist/$name.dmg"
