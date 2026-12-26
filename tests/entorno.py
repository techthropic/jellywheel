# SPDX-FileCopyrightText: 2026 Techthropic
# SPDX-License-Identifier: GPL-3.0-or-later
"""Import this first in every test: it points Jellywheel (and HOME) at a throwaway folder before jellywheel.core is
imported, so the tests never read or write the real settings. music-sync is the one in vendor/."""
import os
import sys
import tempfile

TMP = tempfile.mkdtemp(prefix="jellywheel-tests-")
for var, sub in (("HOME", "home"), ("USERPROFILE", "home"), ("APPDATA", "roaming"), ("LOCALAPPDATA", "local"),
                 ("XDG_CONFIG_HOME", "config"), ("XDG_STATE_HOME", "state"),
                 ("XDG_DATA_HOME", "data"), ("XDG_CACHE_HOME", "cache"),
                 ("XDG_RUNTIME_DIR", "run")):          # (music-sync's locks: two test runs at once don't meet)
    os.environ[var] = os.path.join(TMP, sub)
    os.makedirs(os.environ[var], mode=0o700, exist_ok=True)
os.environ["LANGUAGE"] = "en"

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from jellywheel import core  # noqa: E402

assert core.esta_en(TMP, core.CONF), core.CONF
HAY_MUSIC_SYNC = core.musicsync is not None
