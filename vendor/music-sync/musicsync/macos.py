# SPDX-FileCopyrightText: 2026 Techthropic
# SPDX-License-Identifier: GPL-3.0-or-later
"""What system.py needs from macOS: drives through diskutil (its -plist
output), and the USB device a drive is on through ioreg. system_profiler's
SPUSBDataType isn't used: macOS 26 dropped it. Everything goes through
run(), so the tests can answer in its place on any system."""

import os
import plistlib
import re
import subprocess

DISKUTIL = "/usr/sbin/diskutil"
IOREG = "/usr/sbin/ioreg"
OSASCRIPT = "/usr/bin/osascript"

# What diskutil calls the partitions a player's files can be on, for one that
# isn't mounted (mounted ones say their filesystem)
CONTENTS = {"DOS_FAT_32": "msdos", "DOS_FAT_16": "msdos", "DOS_FAT_16_S": "msdos", "DOS_FAT_12": "msdos",
            "Windows_FAT_32": "msdos", "Windows_FAT_16": "msdos", "Windows_NTFS": "", "Microsoft Basic Data": "",
            "Apple_HFS": "hfs", "Apple_HFSX": "hfs"}
# The names the other systems give them
FSTYPES = {"msdos": "vfat", "hfs": "hfsplus"}


def run(args, timeout=60):
    """(exit code, output, error output), as bytes. Raises OSError if it
    can't be run or doesn't answer."""
    try:
        r = subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        raise OSError(f"{os.path.basename(args[0])} didn't answer in {timeout} seconds") from None
    return r.returncode, r.stdout, r.stderr


def _said(out, err):
    return " ".join((err or out).decode("utf-8", "replace").split())[:200]


def _plist(args):
    code, out, err = run(args)
    if code:
        raise OSError(_said(out, err) or f"{os.path.basename(args[0])} failed ({code})")
    try:
        return plistlib.loads(out)
    except Exception as e:  # noqa: BLE001 — (plistlib lets the XML parser's own errors through)
        raise OSError(f"{os.path.basename(args[0])} gave something unreadable ({e})") from None


def info(target):
    """diskutil's facts about a disk, partition or mount point, or None."""
    try:
        d = _plist([DISKUTIL, "info", "-plist", target])
    except OSError:
        return None
    return d if isinstance(d, dict) and not d.get("Error") else None


def _external(d):
    """Whether a disk (info) can be a player: outside the Mac, or a card."""
    if d.get("VirtualOrPhysical") == "Virtual" or d.get("BusProtocol") == "Disk Image":
        return False
    return d.get("Internal") is False or bool(d.get("RemovableMedia") or d.get("Removable"))


def volumes():
    """The volumes on external disks, mounted or not, as keywords for
    system.Volume. Raises OSError when diskutil can't be asked: that isn't
    the same as no drives."""
    listed = _plist([DISKUTIL, "list", "-plist", "physical"])
    out = []
    for disk in listed.get("AllDisksAndPartitions") or []:
        whole = disk.get("DeviceIdentifier")
        facts = info(whole) if whole else None
        if facts is None or not _external(facts):
            continue
        # (a disk without partitions, like an iPod shuffle's, is a volume itself)
        for part in disk.get("Partitions") or [disk]:
            name = part.get("DeviceIdentifier")
            content = part.get("Content") or ""
            if not name or not (part.get("MountPoint") or part.get("VolumeName") or content in CONTENTS):
                continue
            d = info(name)
            if d is None:       # (it went away meanwhile)
                continue
            fstype = d.get("FilesystemType") or CONTENTS.get(content, "")
            if not fstype and not d.get("MountPoint") or fstype == "apfs" or content == "EFI":
                continue
            out.append({"device": "/dev/" + name, "label": d.get("VolumeName") or part.get("VolumeName") or "",
                        "uuid": d.get("VolumeUUID") or "", "fstype": FSTYPES.get(fstype, fstype),
                        "size": int(d.get("TotalSize") or d.get("Size") or part.get("Size") or 0),
                        "mountpoint": d.get("MountPoint") or "",
                        "model": (facts.get("MediaName") or facts.get("IORegistryEntryName") or "").strip(),
                        "removable": True, "drive_path": "/dev/" + whole})
    return sorted(out, key=lambda v: v["device"])


def usb_device(bsd_name):
    """The USB device a whole disk ("disk4") is on: {"vendor", "product",
    "serial"}, or None. ioreg lists each USB device with everything under
    it, down to the disk."""
    try:
        tree = _plist([IOREG, "-a", "-r", "-l", "-c", "IOUSBHostDevice"])
    except OSError:
        return None

    def look(node, usb):
        if not isinstance(node, dict):
            return None
        if isinstance(node.get("idVendor"), int) and isinstance(node.get("idProduct"), int):
            serial = node.get("USB Serial Number") or node.get("kUSBSerialNumberString") or ""
            usb = {"vendor": node["idVendor"], "product": node["idProduct"], "serial": str(serial).strip("\0 ")}
        if usb and node.get("BSD Name") == bsd_name:
            return usb
        for child in node.get("IORegistryEntryChildren") or []:
            found = look(child, usb)
            if found:
                return found
        return None
    for root in tree if isinstance(tree, list) else [tree]:
        found = look(root, None)
        if found:
            return found
    return None


def mount(device):
    """Mount a partition as the user. Returns its mount point; raises OSError."""
    code, out, err = run([DISKUTIL, "mount", device], timeout=120)
    where = (info(device) or {}).get("MountPoint") or ""
    if not where:
        raise OSError(_said(out, err) or f"diskutil mount failed ({code})")
    return where


# (the device, folder, filesystem and user are arguments, quoted by
# AppleScript itself: a label can't become part of the command)
_MOUNT_SCRIPT = ('on run argv\n'
                 'set d to quoted form of (item 1 of argv)\n'
                 'set f to quoted form of (item 2 of argv)\n'
                 'do shell script "/bin/mkdir " & f & " && /usr/sbin/chown " & (item 4 of argv) & " " & f'
                 ' & " && { /sbin/mount -t " & (item 3 of argv) & " " & d & " " & f'
                 ' & " || { /bin/rmdir " & f & "; false; }; }"'
                 ' with prompt (item 5 of argv) with administrator privileges\n'
                 'end run')


def mount_as_admin(device, label, fstype, prompt):
    """Mount with mount(8), which needs an administrator's password (macOS
    asks for it): since macOS 15.4.1 there are reports of iPods that neither
    mount on their own nor with diskutil, and do this way. The folder belongs
    to the user, and FAT gives its files the owner of the folder. Returns the
    mount point; raises OSError."""
    kind = {"vfat": "msdos", "msdos": "msdos", "hfsplus": "hfs", "hfs": "hfs"}.get(fstype)
    if kind is None:
        raise OSError(f"don't know how to mount {fstype or 'this filesystem'}")
    base = "/Volumes/" + (re.sub(r"[/:\x00-\x1f]", "_", label or "").strip(". ") or "PLAYER")
    where, n = base, 1
    while os.path.lexists(where):
        where, n = f"{base} {n}", n + 1
    code, out, err = run([OSASCRIPT, "-e", _MOUNT_SCRIPT, device, where, kind, str(os.getuid()), prompt], timeout=600)
    if code or not os.path.ismount(where):
        raise OSError(_said(out, err) or "it couldn't be mounted")
    return where


def _mounted(device):
    """Whether a partition is mounted; yes, if diskutil can't tell."""
    if not os.path.exists(device):
        return False
    d = info(device)
    return d is None or bool(d.get("MountPoint"))


def unmount(device):
    """(whether it's unmounted, what diskutil said)."""
    _code, out, err = run([DISKUTIL, "unmount", device], timeout=120)
    return not _mounted(device), _said(out, err)


def eject(device):
    """Eject the whole disk a partition is on (an iPod then says it can be
    unplugged). (whether it's gone, what diskutil said): gone means the disk
    isn't there any more or has nothing mounted, whatever diskutil answered."""
    code, out, err = run([DISKUTIL, "eject", device], timeout=120)
    return not os.path.exists(device) or (code == 0 and not _mounted(device)), _said(out, err)


def snapshot():
    """Something that changes when a drive comes, goes, or is mounted."""
    seen = []
    for folder, prefix in (("/dev", "disk"), ("/Volumes", "")):
        try:
            seen += sorted(n for n in os.listdir(folder) if n.startswith(prefix))
        except OSError:
            pass
    return seen
