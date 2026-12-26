#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 Techthropic
# SPDX-License-Identifier: GPL-3.0-or-later
# For ". retry.sh": hdiutil fails now and then with "Resource busy", and works a moment later
retry() {
  local n
  for n in 1 2 3 4 5; do
    "$@" && return 0
    echo "try $n failed: $*" >&2
    sleep 5
  done
  return 1
}
