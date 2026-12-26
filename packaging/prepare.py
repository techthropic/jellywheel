# SPDX-FileCopyrightText: 2026 Techthropic
# SPDX-License-Identifier: GPL-3.0-or-later
"""Leaves in build/ what jellywheel.spec needs: translations, icons and Windows' version block. Needs msgfmt,
rsvg-convert and Pillow. ffmpeg and the licenses are up to each system's build.sh."""
import importlib.metadata
import io
import os
import shutil
import subprocess

from PIL import Image

# Python's packages that go inside (Windows, macOS)
PACKAGES = ["pystray", "pillow", "six", "pygobject", "pycairo", "pyinstaller", "pyobjc-core", "pyobjc-framework-Cocoa",
            "pyobjc-framework-Quartz"]

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BUILD = os.path.join(ROOT, "build")
SVG = os.path.join(ROOT, "data", "icons", "hicolor", "scalable", "apps", "io.github.techthropic.Jellywheel.svg")


def tool(name):
    # (Windows' own search doesn't look at PATH the way a shell does)
    found = shutil.which(name)
    if not found:
        raise SystemExit(f"{name} is needed")
    return found


def png(size):
    r = subprocess.run([tool("rsvg-convert"), "-w", str(size), "-h", str(size), SVG], capture_output=True, check=True)
    return Image.open(io.BytesIO(r.stdout)).convert("RGBA")


def python_licenses():
    """The license files, versions and source addresses of Python's packages, in build/licenses."""
    folder = os.path.join(BUILD, "licenses")
    os.makedirs(folder, exist_ok=True)
    lines = ["Python packages inside Jellywheel. Their licenses are in the python-… folders beside this file; the source of",
             "each one is at the address under it.", ""]
    for name in PACKAGES:
        try:
            d = importlib.metadata.distribution(name)
        except importlib.metadata.PackageNotFoundError:
            continue
        m = d.metadata
        # (some older packages put the whole text where the name goes)
        kind = m.get("License-Expression") or (m.get("License") or "").strip().split("\n")[0] or "see its folder"
        lines += [f"{name} {d.version} - {kind}", f"    https://pypi.org/project/{name}/{d.version}/#files"]
        for f in d.files or []:
            if f.name.upper().startswith(("COPYING", "LICENSE", "LICENCE")) and os.path.isfile(d.locate_file(f)):
                os.makedirs(os.path.join(folder, "python-" + name), exist_ok=True)
                shutil.copyfile(d.locate_file(f), os.path.join(folder, "python-" + name, f.name))
    with open(os.path.join(folder, "PYTHON-PACKAGES.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def main():
    python_licenses()
    with open(os.path.join(ROOT, "po", "LINGUAS"), encoding="utf-8") as f:
        languages = [w for line in f for w in line.split("#")[0].split()]
    for lang in languages:
        folder = os.path.join(BUILD, "locale", lang, "LC_MESSAGES")
        os.makedirs(folder, exist_ok=True)
        subprocess.run([tool("msgfmt"), "-c", "-o", os.path.join(folder, "jellywheel.mo"),
                        os.path.join(ROOT, "po", lang + ".po")], check=True)
    sizes = [16, 24, 32, 48, 64, 128, 256]
    images = [png(s) for s in sizes]
    images[-1].save(os.path.join(BUILD, "icon.ico"), sizes=[(s, s) for s in sizes], append_images=images[:-1])
    png(1024).save(os.path.join(BUILD, "icon.icns"), append_images=[png(s) for s in (16, 32, 64, 128, 256, 512)])

    # The picture beside the Windows installer's first and last pages
    side = Image.new("RGB", (164, 314))
    for y in range(314):
        side.paste(tuple(round(a + (b - a) * y / 313) for a, b in zip((0x3a, 0xd6, 0x81), (0x1b, 0x7a, 0x50))),
                   (0, y, 164, y + 1))
    icon = png(116)
    side.paste(icon, (24, 86), icon)
    side.save(os.path.join(BUILD, "side.bmp"))

    with open(os.path.join(ROOT, "jellywheel", "__init__.py"), encoding="utf-8") as f:
        version = f.read().split('__version__ = "')[1].split('"')[0]
    numbers = tuple(int(n) for n in (version.split("-")[0].split(".") + ["0"] * 4)[:4])
    with open(os.path.join(BUILD, "version.txt"), "w", encoding="utf-8") as f:
        f.write(f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers={numbers}, prodvers={numbers}),
  kids=[StringFileInfo([StringTable("040904B0", [
      StringStruct("CompanyName", "Techthropic"), StringStruct("FileDescription", "Jellywheel"),
      StringStruct("FileVersion", "{version}"), StringStruct("ProductName", "Jellywheel"),
      StringStruct("ProductVersion", "{version}"), StringStruct("OriginalFilename", "Jellywheel.exe"),
      StringStruct("LegalCopyright", "(c) 2026 Techthropic. GPL-3.0-or-later")])]),
    VarFileInfo([VarStruct("Translation", [1033, 1200])])])
""")
    print(version)


if __name__ == "__main__":
    main()
