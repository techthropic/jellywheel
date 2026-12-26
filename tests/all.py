# SPDX-FileCopyrightText: 2026 Techthropic
# SPDX-License-Identifier: GPL-3.0-or-later
"""Every test, Jellywheel's and music-sync's, each class in a process of its own and several at once:

    python3 tests/all.py [-j N] [words]      only the classes with one of the words in their name

On Windows, run it with MSYS2's Python but from PowerShell or cmd: from MSYS2's own shell its paths are written with
"/", which isn't how Jellywheel runs."""
import argparse
import ast
import glob
import os
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
FOLDERS = (HERE, os.path.join(os.path.dirname(HERE), "vendor", "music-sync", "tests"))
LIMIT = 300


def classes(path):
    with open(path, encoding="utf-8") as f:
        tree = ast.parse(f.read())
    found = {n.name: n for n in tree.body if isinstance(n, ast.ClassDef)}

    def bases(n):
        return {b.attr if isinstance(b, ast.Attribute) else getattr(b, "id", "") for b in n.bases}

    def is_case(n):
        return "TestCase" in bases(n) or any(is_case(found[b]) for b in bases(n) if b in found)

    def has_tests(n):
        return any(isinstance(m, ast.FunctionDef) and m.name.startswith("test") for m in n.body) or any(
            has_tests(found[b]) for b in bases(n) if b in found)
    return [name for name, n in found.items() if is_case(n) and has_tests(n)]


def run(job):
    folder, name = job
    env = {**os.environ, "PYTHONUTF8": "1", "PYTHONPATH": "" if folder == HERE else ".."}
    start = time.monotonic()
    with tempfile.TemporaryFile() as out:
        try:
            code = subprocess.run([sys.executable, "-m", "unittest", name], cwd=folder, env=env, stdout=out,
                                  stderr=out, stdin=subprocess.DEVNULL, timeout=LIMIT, check=False).returncode
        except subprocess.TimeoutExpired:
            code = f"nothing after {LIMIT} s"
        out.seek(0)
        text = out.read().decode("utf-8", "replace").strip()
    last = text.splitlines()[-1] if text else ""
    print(f"{'ok  ' if code == 0 else 'FAIL'} {name} ({time.monotonic() - start:.0f} s) {last}", flush=True)
    return None if code == 0 else (name, code, text)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("-j", type=int, default=min(os.cpu_count() or 2, 8))
    ap.add_argument("words", nargs="*")
    args = ap.parse_args()
    if sys.platform == "win32" and os.sep == "/":
        sys.exit("run it from PowerShell or cmd, not from MSYS2's shell (see the top of this file)")
    jobs = []
    for folder in FOLDERS:
        for path in sorted(glob.glob(os.path.join(folder, "test_*.py"))):
            module = os.path.basename(path)[:-3]
            jobs += [(folder, f"{module}.{c}") for c in classes(path)
                     if not args.words or any(w in f"{module}.{c}" for w in args.words)]
    with ThreadPoolExecutor(args.j) as pool:
        failed = [r for r in pool.map(run, jobs) if r]
    for name, code, text in failed:
        print(f"\n===== {name} ({code})\n{text[-6000:]}")
    print(f"\n{len(jobs) - len(failed)} of {len(jobs)} classes passed")
    return 1 if failed or not jobs else 0


if __name__ == "__main__":
    sys.exit(main())
