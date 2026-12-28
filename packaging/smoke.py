# SPDX-FileCopyrightText: 2026 Techthropic
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tries a packaged Jellywheel (Windows or macOS), with its settings in a throwaway folder:

    python smoke.py path/to/Jellywheel[.exe] [folder for the pictures of the window]

The engine syncs a folder of music to an iPod's folder and to a plain one (with the ffmpeg inside: PATH is emptied),
the tray icon and the window start and stay up, and every screen of the window is drawn (jellywheel/recorrido.py)."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time


def main(exe, pictures=None):
    tmp = tempfile.mkdtemp(prefix="jellywheel-smoke-")
    env = {k: v for k, v in os.environ.items() if k.upper() not in ("MSYSTEM", "PYTHONPATH", "PYTHONHOME")}
    for var, sub in (("HOME", "home"), ("USERPROFILE", "home"), ("APPDATA", "roaming"), ("LOCALAPPDATA", "local"),
                     ("XDG_CONFIG_HOME", "config"), ("XDG_DATA_HOME", "data"), ("XDG_STATE_HOME", "state"),
                     ("XDG_CACHE_HOME", "cache")):
        env[var] = os.path.join(tmp, sub)
        os.makedirs(env[var], exist_ok=True)
    env["PATH"] = os.path.join(os.environ["SYSTEMROOT"], "System32") if os.name == "nt" else "/usr/bin:/bin"
    failed = []

    def check(what, ok, more=""):
        print(("ok   " if ok else "FAIL ") + what + ("" if ok else f"\n{more}"), flush=True)
        if not ok:
            failed.append(what)

    def run(*args, timeout=180):
        r = subprocess.run([exe, *args], env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout,
                           check=False)
        return r.returncode, (r.stdout + r.stderr).decode("utf-8", "replace")

    code, out = run("musicsync", "--help")
    check("the engine starts", code == 0 and "ipod-check" in out, f"{code}: {out}")
    code, out = run("selftest", os.path.join(tmp, "selftest"))
    check("it converts and copies music", code == 0, f"{code}: {out}")

    for part in ("tray", "window"):
        log = os.path.join(tmp, part + ".txt")
        with open(log, "wb") as f:
            p = subprocess.Popen([exe, part], env=env, stdin=subprocess.DEVNULL, stdout=f, stderr=f)
            time.sleep(15)
            up = p.poll() is None
            if up and part == "tray":
                code, out = run("quit", timeout=60)
                try:
                    p.wait(30)
                    check("the tray icon quits when asked", code == 0, f"{code}: {out}")
                except subprocess.TimeoutExpired:
                    check("the tray icon quits when asked", False, "it's still running")
            if p.poll() is None:
                p.kill()
        with open(log, encoding="utf-8", errors="replace") as f:
            text = f.read()
        check(f"the {part} starts and stays up", up and "Traceback" not in text, f"exit {p.returncode}: {text}")
    run("quit", timeout=60)          # (the window starts a tray icon of its own)
    # (a Mac without a graphics card needs 25 s for its first window. Without OpenGL it's another path, and a fast one)
    for name, more in (("window", {}), ("window-cairo", {"GSK_RENDERER": "cairo"})) if sys.platform == "darwin" else (
            ("window", {}),):
        env.update(more)
        folder = os.path.join(tmp, "tour-" + name)
        code, out = run("tour", folder, timeout=300)
        print(out)
        check(f"every screen is drawn ({name})", code == 0, f"exit {code}")
        if pictures and os.path.isdir(folder):
            os.makedirs(os.path.join(pictures, name), exist_ok=True)
            for f in os.listdir(folder):
                if f.endswith((".png", ".json", ".txt")):
                    shutil.copy(os.path.join(folder, f), os.path.join(pictures, name))
    print(json.dumps({"failed": failed}))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(*map(os.path.abspath, sys.argv[1:3])))
