#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 Techthropic
# SPDX-License-Identifier: GPL-3.0-or-later
# Runs the iPod tests on a disk image with that format: test-on.sh "MS-DOS FAT32"
set -euo pipefail
cd "$(dirname "$0")/../.."
. packaging/macos/retry.sh
image="$(mktemp -d)/t.dmg"
retry hdiutil create -size 600m -fs "$1" -volname JWTEST -ov "$image"
retry hdiutil attach "$image"
code=0
TMPDIR=/Volumes/JWTEST python3 tests/all.py -j 2 Ipod 0014 || code=$?
retry hdiutil detach /Volumes/JWTEST || hdiutil detach -force /Volumes/JWTEST
exit "$code"
