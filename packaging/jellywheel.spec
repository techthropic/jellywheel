# SPDX-FileCopyrightText: 2026 Techthropic
# SPDX-License-Identifier: GPL-3.0-or-later
"""PyInstaller's recipe for Windows and macOS (Linux runs from the source: install.sh). Run it through
packaging/windows/build.sh or packaging/macos/build.sh, which first leave in build/ what it takes from there:

    build/locale/      the compiled translations
    build/bin/         ffmpeg and ffprobe
    build/icon.ico, build/icon.icns
    build/licenses/    the licenses of what goes inside
"""
import os
import platform
import sys

from PyInstaller.utils.hooks import collect_submodules

ROOT = os.path.dirname(SPECPATH)                                  # noqa: F821 (PyInstaller defines it)
MAC = sys.platform == "darwin"
VENDOR = [os.path.join(ROOT, "vendor", "music-sync"), os.path.join(ROOT, "vendor", "pygpod")]
sys.path[:0] = [ROOT, *VENDOR]
with open(os.path.join(ROOT, "jellywheel", "__init__.py"), encoding="utf-8") as f:
    VERSION = f.read().split('__version__ = "')[1].split('"')[0]


def at(*parts):
    return os.path.join(ROOT, *parts)


a = Analysis(                                                     # noqa: F821
    [at("jellywheel", "__main__.py")],
    pathex=[ROOT, *VENDOR],
    # (each part is imported by name when it's asked for, and the tray icon picks its backend)
    hiddenimports=["jellywheel.tray", "jellywheel.window", "jellywheel.autoprueba", "jellywheel.recorrido",
                   "jellywheel.bandeja_pystray",
                   *collect_submodules("musicsync"), *collect_submodules("pygpod"),
                   "pystray._darwin" if MAC else "pystray._win32"],
    datas=[(at("data", "icons"), "data/icons"), (at("data", "players"), "data/players"),
           *([(at("data", "macos"), "data/macos")] if MAC else []),
           (at("build", "locale"), "locale"), (at("build", "licenses"), "licenses"), (at("LICENSE"), "."),
           *((at("vendor", d, f), "vendor/" + d) for d, f in (("music-sync", "LICENSE"), ("music-sync", "CHANGES.md"),
                                                              ("pygpod", "LICENSE"), ("pygpod", "README.md")))],
    binaries=[(at("build", "bin", n), "bin") for n in sorted(os.listdir(at("build", "bin")))],
    excludes=["jellywheel.bandeja_gtk", "tkinter", "numpy", "pystray._gtk", "pystray._appindicator", "pystray._xorg"],
    hooksconfig={"gi": {"module-versions": {"Gtk": "4.0", "Gdk": "4.0", "GtkSource": "5"},
                        "icons": ["Adwaita"], "themes": [], "languages": ["es"]}},
)
pyz = PYZ(a.pure)                                                 # noqa: F821
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="Jellywheel", console=False, upx=False,   # noqa: F821
          icon=at("build", "icon.icns" if MAC else "icon.ico"),
          version=None if MAC else at("build", "version.txt"))
out = COLLECT(exe, a.binaries, a.datas, name="Jellywheel", upx=False)   # noqa: F821
if MAC:
    BUNDLE(out, name="Jellywheel.app", icon=at("build", "icon.icns"),   # noqa: F821
           bundle_identifier="io.github.techthropic.Jellywheel", version=VERSION,
           info_plist={
               "CFBundleShortVersionString": VERSION,
               # (Homebrew's libraries are made for the macOS it runs on)
               "LSMinimumSystemVersion": platform.mac_ver()[0].split(".")[0] + ".0",
               "NSHighResolutionCapable": True,
               "NSHumanReadableCopyright": "© 2026 Techthropic. GPL-3.0-or-later",
               "NSRemovableVolumesUsageDescription": "Jellywheel copies your music, podcasts and audiobooks to the player you plug in.",
               "NSNetworkVolumesUsageDescription": "Jellywheel reads your music from the folder you choose.",
               "NSLocalNetworkUsageDescription": "Jellywheel connects to your Jellyfin and Audiobookshelf servers.",
           })
