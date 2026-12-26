# SPDX-FileCopyrightText: 2026 Ballycon
# SPDX-License-Identifier: GPL-3.0-or-later
"""The platform layer: everything that depends on the operating system lives
here, so the rest of Music Sync (the sync engine, profiles, skip lists,
Jellyfin, the app's screens) never needs to know which one it's on.

Linux is what it was written for and tested on. Windows (its calls are in
winapi.py) and macOS (macos.py) do the same for drives and files; Music
Sync's own start at login is only on Linux."""

import copy
import dataclasses
import errno
import json
import ntpath
import os
import random
import shutil
import subprocess
import tempfile
import threading
import time

from . import macos, paths, winapi

WINDOWS = paths.WINDOWS
MAC = paths.MAC
LINUX = not WINDOWS and not MAC and os.name == "posix"


class Unsupported(RuntimeError):
    """Something this computer's system can't do (yet)."""


# ------------------------------------------------------------------ files

# The permissions new files get (read once: os.umask can only be read by setting it)
_UMASK = os.umask(0o022)
os.umask(_UMASK)


INSIST = 3


def _insist(do):
    """On Windows, opening a file while another process replaces it, or
    replacing one while another reads it, is refused (PermissionError). That
    lasts moments, so it's tried again, often, for up to INSIST seconds."""
    until = time.monotonic() + INSIST
    while WINDOWS and time.monotonic() < until:
        try:
            return do()
        except PermissionError:
            time.sleep(random.uniform(0.001, 0.03))
    return do()


def replace(src, dst):
    """os.replace, for a file something else may have open (see _insist)."""
    return _insist(lambda: os.replace(src, dst))


def read_text(path):
    """A text file's contents, though another process may be replacing it."""
    def read():
        with open(path, encoding="utf-8") as f:
            return f.read()
    return _insist(read)


def long_path(path):
    """A path on a player, for Windows: with the \\\\?\\ prefix, which lifts
    the limit of 260 characters and lets names like "Aux" (a device there)
    be ordinary files, as they are for a player filled on another system.
    Unchanged elsewhere."""
    if not WINDOWS or path.startswith("\\\\?\\"):
        return path
    path = ntpath.normpath(path).replace("/", "\\")   # (MSYS2's Python prefers "/")
    return "\\\\?\\UNC\\" + path[2:] if path.startswith("\\\\") else "\\\\?\\" + path


def write_atomic(path, data, private=False):
    """Write a whole file or nothing (a full player can't be left with half a
    file). private: readable only by the user. The data goes first into a
    temporary file of its own beside it (".part-…": a sync cut off on a
    player leaves those, which engine.remove_part_files clears), so two
    processes writing the same file at once never share one: the last to
    finish wins, and a reader sees one whole version or the other."""
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    tmp = None
    try:
        fd, tmp = tempfile.mkstemp(prefix=".part-", dir=folder or ".")
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            if WINDOWS:   # (there's no os.sync there for flush_to_disk to use)
                f.flush()
                os.fsync(f.fileno())
        if not private and not WINDOWS:
            try:
                os.chmod(tmp, 0o644 & ~_UMASK)   # (as before; mkstemp makes it 0600, like a private one)
            except OSError:
                pass   # (FAT and the like: the drive's mount options decide)
        replace(tmp, path)
    except BaseException:
        if tmp is not None:
            try:
                os.remove(tmp)
            except OSError:
                pass
        raise


_json_cache = {}


def read_json(path):
    """A JSON file's contents, read again only when the file has changed
    (callers get their own copy, so they can change it freely)."""
    try:
        st = _insist(lambda: os.stat(path))
    except OSError:
        _json_cache.pop(path, None)
        raise
    key = (st.st_mtime_ns, st.st_size, st.st_ino)
    hit = _json_cache.get(path)
    if hit is None or hit[0] != key:
        hit = (key, json.loads(read_text(path)))
        if len(_json_cache) > 128:
            _json_cache.clear()
        _json_cache[path] = hit
    return copy.deepcopy(hit[1])


def hide(folder):
    """Dot folders are hidden on Linux and macOS already; on Windows set the hidden attribute."""
    if WINDOWS:
        try:
            winapi.set_hidden(folder)
        except (OSError, AttributeError):
            pass


def flush_to_disk():
    """Make sure everything written has reached the drives. (On Windows, the
    external ones; ejecting one writes out the rest whether this could or not.)"""
    if hasattr(os, "sync"):
        os.sync()
    elif WINDOWS:
        for vol in _windows_volumes():
            try:
                winapi.flush(vol.device)
            except OSError:
                pass


def space(path):
    """(total, used, free) bytes of the drive holding path."""
    try:
        u = shutil.disk_usage(path)
        return u.total, u.used, u.free
    except OSError:
        return 0, 0, 0


def free_space(path):
    """Free bytes on the drive holding path, or None if it can't be told."""
    try:
        return shutil.disk_usage(path).free
    except OSError:
        return None


def probe_dir(path, timeout=30):
    """Try to list a folder (a network share can hang). Returns how many
    entries it has, or None if it can't be read in time."""
    result = {}

    def probe():
        try:
            result["n"] = len(os.listdir(path))
        except OSError:
            pass
    t = threading.Thread(target=probe, daemon=True)
    t.start()
    t.join(timeout)
    return result.get("n")


# ------------------------------------------------------------------ one sync per player

LOCK_AT = 1 << 30   # (Windows: the byte that's locked, past the end, since nobody else can read a locked one)


class Lock:
    """Held while a player is syncing, so only one sync per player runs at a
    time (two different players can sync side by side)."""

    def __init__(self, name):
        self.path = os.path.join(paths.runtime_dir(), f"{paths.APP}-{name}.lock")
        self.fh = None

    def acquire(self):
        fh = open(self.path, "a+")
        try:
            if WINDOWS:
                import msvcrt
                os.lseek(fh.fileno(), LOCK_AT, os.SEEK_SET)
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            fh.close()
            return False
        fh.seek(0)
        fh.truncate()
        fh.write(str(os.getpid()))
        fh.flush()
        self.fh = fh
        return True

    def release(self):
        fh, self.fh = self.fh, None
        if fh:
            try:
                fh.seek(0)
                fh.truncate()
                fh.flush()
                if WINDOWS:
                    import msvcrt
                    os.lseek(fh.fileno(), LOCK_AT, os.SEEK_SET)
                    msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
                fh.close()
            except OSError:
                pass

    def holder(self):
        """PID of the sync holding the lock, or None if nobody is."""
        if self.acquire():
            self.release()
            return None
        try:
            with open(self.path) as f:
                return int(f.read().strip() or 0) or None
        except (OSError, ValueError):
            return None


# ------------------------------------------------------------------ processes

def background_process_kwargs():
    """Popen arguments so a child (ffmpeg) isn't hit by Ctrl+C meant for us."""
    if WINDOWS:
        kwargs = child_kwargs()
        kwargs["creationflags"] |= getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200)
        return kwargs
    return {"start_new_session": True}


def child_kwargs():
    """Popen arguments every child needs on Windows: no console window of its
    own, and its text read as UTF-8 (what ffmpeg writes), not in the
    system's code page. None elsewhere."""
    if WINDOWS:
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
                "encoding": "utf-8", "errors": "replace"}
    return {}


def utf8_streams():
    """Windows: stdin, stdout and stderr in UTF-8 when they're pipes or
    files (they start in the system's code page, and the app writes and
    reads UTF-8). Nothing elsewhere."""
    if not WINDOWS:
        return
    import sys
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        try:
            if not stream.isatty():
                stream.reconfigure(encoding="utf-8", errors="replace" if stream is not sys.stdin else "strict")
        except (AttributeError, ValueError, OSError):
            pass   # (no such stream: a program without a console)


# ------------------------------------------------------------------ system figures for the sync screen

_CLK_TCK = os.sysconf("SC_CLK_TCK") if hasattr(os, "sysconf") else 100


def cpu_seconds(pids):
    """CPU time used by the conversions: the running ones (pids) plus every
    finished child. None where the system can't tell."""
    if not LINUX:
        return None
    import resource
    total = 0.0
    for pid in pids:
        try:
            with open(f"/proc/{pid}/stat") as f:
                fields = f.read().rsplit(")", 1)[1].split()
            total += (int(fields[11]) + int(fields[12])) / _CLK_TCK
        except (OSError, IndexError, ValueError):
            pass
    ru = resource.getrusage(resource.RUSAGE_CHILDREN)
    return total + ru.ru_utime + ru.ru_stime


def block_device(path):
    """The drive holding path ('sdb1'), for its write counter; None if unknown."""
    if not LINUX:
        return None
    try:
        st = os.stat(path)
    except OSError:
        return None
    sys_path = f"/sys/dev/block/{os.major(st.st_dev)}:{os.minor(st.st_dev)}"
    return os.path.basename(os.path.realpath(sys_path)) if os.path.exists(sys_path) else None


def filesystem_uuid(path):
    """The UUID of the filesystem holding path (for FAT/exFAT its volume
    serial, "ABCD-1234"), from /dev/disk/by-uuid; None if it can't be told
    (not on a block device udev lists). On Windows it's the serial too; on
    macOS, the UUID macOS works out, which for FAT is another one."""
    if WINDOWS:
        letter = _drive_letter(path)
        found = winapi.volume_information(letter) if letter else None
        return _serial_text(found["serial"]) if found else None
    if MAC:
        return (macos.info(path) or {}).get("VolumeUUID") or None
    if not LINUX:
        return None
    try:
        dev = os.stat(path).st_dev
        names = os.listdir(BY_UUID)
    except OSError:
        return None
    for name in sorted(names):
        try:
            st = os.stat(os.path.join(BY_UUID, name))
        except OSError:
            continue
        if st.st_rdev and st.st_rdev == dev:
            return name
    return None


BY_UUID = "/dev/disk/by-uuid"


SYS = "/sys"   # the kernel's device list (tests point this at a stand-in)


def _read_sys(folder, name):
    with open(os.path.join(folder, name), encoding="ascii", errors="replace") as f:
        return f.read().strip()


def _drive_letter(path):
    """"E:" for a path on drive E: (Windows); "" for a network path."""
    drive = ntpath.splitdrive(path[4:] if path.startswith("\\\\?\\") else path)[0].upper()
    return drive if len(drive) == 2 and drive[1] == ":" else ""


def _serial_text(serial):
    return f"{serial >> 16:04X}-{serial & 0xFFFF:04X}"


def usb_device(path):
    """The USB device a mounted drive is on, from the kernel's device list:
    {"vendor": 0x05ac, "product": 0x1261, "serial": "000A27…"} (serial is ""
    if it gives none). None if it isn't on USB, or it can't be told."""
    if WINDOWS:
        letter = _drive_letter(path)
        usb = winapi.usb_instance(letter) if letter else None
        return winapi.parse_usb_id(usb[1]) if usb else None
    if MAC:
        disk = (macos.info(path) or {}).get("ParentWholeDisk")
        return macos.usb_device(disk) if disk else None
    if not LINUX:
        return None
    try:
        st = os.stat(path)
    except OSError:
        return None
    devices = os.path.join(SYS, "devices") + os.sep
    node = os.path.realpath(os.path.join(SYS, "dev", "block", f"{os.major(st.st_dev)}:{os.minor(st.st_dev)}"))
    # (from the partition up through the disk and the USB interface to the
    # USB device itself, the first one with a vendor and product id)
    while node.startswith(devices):
        try:
            vendor, product = int(_read_sys(node, "idVendor"), 16), int(_read_sys(node, "idProduct"), 16)
        except (OSError, ValueError):
            node = os.path.dirname(node)
            continue
        try:
            serial = _read_sys(node, "serial")
        except OSError:
            serial = ""
        return {"vendor": vendor, "product": product, "serial": serial}
    return None


def save_error(e, what):
    """Why something couldn't be saved on a player, in plain words."""
    if e.errno == errno.EROFS:
        if WINDOWS:
            return f"Couldn't save {what}: the player's drive is write-protected."
        return (f"Couldn't save {what}: the player's drive has gone read-only. {'macOS' if MAC else 'Linux'} "
                "does that when it finds an error on the drive: eject it, check it for errors, then plug it "
                "in again.")
    if e.errno == errno.ENOSPC:
        return f"Couldn't save {what}: the player is full."
    if e.errno in (errno.EIO, errno.ENODEV, errno.ENXIO):
        return f"Couldn't save {what}: the player stopped responding (was it unplugged?)."
    return f"Couldn't save {what}: {e.strerror or e}"


def bytes_written(dev):
    """Bytes the drive has had written to it since it was plugged in."""
    if not dev:
        return None
    try:
        with open(f"/sys/class/block/{dev}/stat") as f:
            return int(f.read().split()[6]) * 512
    except (OSError, IndexError, ValueError):
        return None


def pending_writes():
    """Bytes in memory still waiting to reach the drives, or None."""
    if not LINUX:
        return None
    total = 0
    try:
        with open("/proc/meminfo") as f:
            for line in f:
                if line.startswith(("Dirty:", "Writeback:")):
                    total += int(line.split()[1]) * 1024
    except OSError:
        return None
    return total


# ------------------------------------------------------------------ the system's disk service (UDisks)
#
# On Linux, drives are listed, mounted and ejected through UDisks over D-Bus:
# the same service the desktop's own device notifier uses. It works the same
# on every distribution and inside a Flatpak (which can't run lsblk or
# udisksctl), and needs no password for the user's own removable drives.

SANDBOXED = os.path.exists("/.flatpak-info")   # running as a Flatpak

UDISKS = "org.freedesktop.UDisks2"
_BLOCK, _FS, _DRIVE = (f"{UDISKS}.Block", f"{UDISKS}.Filesystem", f"{UDISKS}.Drive")


def _dbus(bus="SYSTEM"):
    try:
        from jeepney.io.blocking import open_dbus_connection
    except ImportError:
        raise Unsupported("the jeepney Python package (D-Bus) isn't installed") from None
    try:
        return open_dbus_connection(bus=bus)
    except OSError as e:
        raise OSError(f"couldn't reach the system's D-Bus ({e})") from None


def _call(conn, path, interface, method, signature=None, args=(), bus_name=UDISKS, timeout=60):
    """A D-Bus method call; an error reply is raised as OSError (with the
    error's name, e.g. org.freedesktop.UDisks2.Error.NotMounted)."""
    from jeepney import DBusAddress, new_method_call
    from jeepney.wrappers import DBusErrorResponse, unwrap_msg
    addr = DBusAddress(path, bus_name=bus_name, interface=interface)
    reply = conn.send_and_get_reply(new_method_call(addr, method, signature, args), timeout=timeout)
    try:
        return unwrap_msg(reply)
    except DBusErrorResponse as e:
        raise OSError(" ".join([e.name] + [str(x) for x in (e.data or [])])) from None


def _val(props, key, default=None):
    """A property's value (jeepney gives (signature, value) pairs)."""
    v = props.get(key)
    return default if v is None else v[1]


def _text(raw):
    """A UDisks byte string (NUL-terminated) as text."""
    return bytes(raw or b"").rstrip(b"\0").decode("utf-8", "replace")


def _udisks_volumes():
    with _dbus() as conn:
        objects = _call(conn, "/org/freedesktop/UDisks2", "org.freedesktop.DBus.ObjectManager",
                        "GetManagedObjects")[0]
    drives = {path: ifaces[_DRIVE] for path, ifaces in objects.items() if _DRIVE in ifaces}
    vols = []
    for path, ifaces in objects.items():
        blk, fs = ifaces.get(_BLOCK), ifaces.get(_FS)
        if blk is None or fs is None or _val(blk, "HintIgnore", False):
            continue
        drive = drives.get(_val(blk, "Drive", "/"))
        if drive is None:
            continue
        external = (_val(drive, "Removable", False) or _val(drive, "MediaRemovable", False)
                    or _val(drive, "ConnectionBus", "") in ("usb", "sdio", "ieee1394"))
        if not external:
            continue
        mounts = [_text(m) for m in _val(fs, "MountPoints", [])]
        vols.append(Volume(
            device=_text(_val(blk, "PreferredDevice") or _val(blk, "Device")),
            label=_val(blk, "IdLabel", ""), uuid=_val(blk, "IdUUID", ""), fstype=_val(blk, "IdType", ""),
            size=int(_val(blk, "Size", 0) or 0), mountpoint=mounts[0] if mounts else "",
            model=(_val(drive, "Model", "") or "").strip(), vendor=(_val(drive, "Vendor", "") or "").strip(),
            removable=True, object_path=path, drive_path=_val(blk, "Drive", "")))
    vols.sort(key=lambda v: v.device)
    return vols


WATCH_EVERY = 2   # seconds (Windows and macOS)


def _watch_by_looking(snapshot, callback):
    """Call callback() when what snapshot() gives changes. (It only reads
    what the system has in memory: no drive is woken up.)"""
    def run():
        last = snapshot()
        while True:
            time.sleep(WATCH_EVERY)
            now = snapshot()
            if now != last:
                last = now
                callback()
    threading.Thread(target=run, daemon=True).start()
    return True


def watch_drives(callback):
    """Call callback() (from a background thread) whenever a drive appears,
    goes, or is mounted or unmounted. Returns False if it can't watch (then
    the caller checks now and then instead)."""
    if WINDOWS:
        return _watch_by_looking(winapi.logical_drives, callback)
    if MAC:
        return _watch_by_looking(macos.snapshot, callback)
    try:
        from jeepney import MatchRule
        from jeepney.bus_messages import message_bus
        conn = _dbus()
    except (Unsupported, OSError):
        return False
    # (the bus filters on UDisks' name; the signals then arrive from its unique
    # name, so the local filter below goes by path instead)
    rules = [MatchRule(type="signal", sender=UDISKS, interface="org.freedesktop.DBus.ObjectManager",
                       path="/org/freedesktop/UDisks2"),
             MatchRule(type="signal", sender=UDISKS, interface="org.freedesktop.DBus.Properties",
                       member="PropertiesChanged", path_namespace="/org/freedesktop/UDisks2/block_devices")]
    try:
        for rule in rules:
            conn.send_and_get_reply(message_bus.AddMatch(rule))
    except Exception:  # noqa: BLE001 — watching is a nicety; checking now and then still works
        conn.close()
        return False

    def run():
        queue_rule = MatchRule(type="signal", path_namespace="/org/freedesktop/UDisks2")
        try:
            with conn.filter(queue_rule, bufsize=64) as queue:
                while True:
                    conn.recv_until_filtered(queue)
                    callback()
        except Exception:  # noqa: BLE001 — the bus went away (logging out)
            pass
    threading.Thread(target=run, daemon=True).start()
    return True


def device_watch_dirs():
    """Folders that change when a drive is plugged in or unplugged (the
    fallback when the disk service can't be watched)."""
    if LINUX:
        return [d for d in ("/dev/disk/by-uuid", "/dev/disk/by-label") if os.path.isdir(d)]
    return []


def mount_table():
    """A file that signals (as an exceptional condition) when anything is
    mounted or unmounted, or None."""
    return "/proc/self/mounts" if LINUX and os.path.exists("/proc/self/mounts") else None


# ------------------------------------------------------------------ drives

@dataclasses.dataclass
class Volume:
    device: str            # /dev/sdc2, /dev/disk4s2 on macOS, or E: on Windows
    label: str = ""
    uuid: str = ""         # filesystem UUID; for FAT/exFAT the volume serial (same on Linux and Windows)
    fstype: str = ""
    size: int = 0
    mountpoint: str = ""
    model: str = ""
    vendor: str = ""
    removable: bool = True
    object_path: str = ""  # (UDisks: the filesystem's and its drive's objects)
    drive_path: str = ""

    def title(self):
        """How it's shown in the list of devices."""
        bits = [b for b in (self.vendor.strip(), self.model.strip()) if b]
        name = " ".join(bits) or "USB drive"
        label = f" “{self.label}”" if self.label else ""
        return f"{name}{label}"


def list_volumes():
    """Removable / USB storage with a filesystem, mounted or not."""
    try:
        return drives()
    except (Unsupported, OSError):
        return []


def drives():
    """list_volumes, but raising Unsupported or OSError when the system's
    disk service can't be asked: "no drives" and "can't tell" aren't the same."""
    if WINDOWS:
        return _windows_volumes()
    if MAC:
        return [Volume(**v) for v in macos.volumes()]
    return _udisks_volumes()


def _windows_volumes():
    """Drives with a letter that can be a player: on USB, FireWire or a card
    reader, whatever Windows calls them ("fixed" is common for a USB hard
    disk, and an internal disk in a tray can be "removable"). One whose bus
    Windows won't say counts only if it's removable. Never the system's."""
    vols = []
    system_drive = os.environ.get("SystemDrive", "C:").upper()
    for letter in winapi.logical_drives():
        kind = winapi.drive_type(letter)
        if kind not in (winapi.REMOVABLE, winapi.FIXED) or letter.upper() == system_drive:
            continue
        what = winapi.storage(letter)
        if what["bus"] not in winapi.EXTERNAL_BUSES if what else kind != winapi.REMOVABLE:
            continue
        found = winapi.volume_information(letter)
        if found is None:
            continue
        vols.append(Volume(device=letter, label=found["label"], uuid=_serial_text(found["serial"]),
                           fstype=found["fstype"], size=found["size"], mountpoint=letter + "\\",
                           vendor=what["vendor"] if what else "", model=what["model"] if what else "",
                           removable=kind == winapi.REMOVABLE))
    return vols


def mount(vol, admin_prompt=""):
    """Mount a volume the way the desktop does (UDisks: no password needed for
    the user's own removable drives). Returns its mount point, or raises
    OSError with the reason. admin_prompt (macOS): if it can't be mounted that
    way, ask for an administrator's password with this text and try as root;
    only for something the user just asked for."""
    if vol.mountpoint or WINDOWS:
        return vol.mountpoint
    if MAC:
        try:
            vol.mountpoint = macos.mount(vol.device)
        except OSError as e:
            if not admin_prompt:
                raise OSError(f"couldn't mount the player ({e})") from None
            try:
                vol.mountpoint = macos.mount_as_admin(vol.device, vol.label, vol.fstype, admin_prompt)
            except OSError as e2:
                raise OSError(f"couldn't mount the player ({e}; as an administrator: {e2})") from None
        return vol.mountpoint
    try:
        with _dbus() as conn:
            where = _call(conn, vol.object_path, _FS, "Mount", "a{sv}", ({},))[0]
    except Unsupported as e:
        raise OSError(f"can't mount the player: {e}") from None
    except OSError as e:
        if "AlreadyMounted" in str(e) or "already mounted" in str(e).lower():
            for v in list_volumes():
                if v.object_path == vol.object_path and v.mountpoint:
                    vol.mountpoint = v.mountpoint
                    return v.mountpoint
        raise OSError(f"couldn't mount the player ({str(e)[:200]})") from None
    vol.mountpoint = where
    return where


def eject(vol, power_off=True):
    """Unmount (and by default power off) so it's safe to unplug.
    Returns (ok, message)."""
    flush_to_disk()
    if WINDOWS:
        result = winapi.eject(vol.device)
        if result == "busy":
            return False, "Couldn't eject: something is still using the player (an Explorer window, say)."
        if result != "ok":
            return False, "Couldn't eject the player: Windows still has it open. Use Safely Remove Hardware."
        vol.mountpoint = ""
        return True, "Ejected. It's safe to unplug the player."
    if MAC:
        try:
            done, said = (macos.eject if power_off else macos.unmount)(vol.device)
        except OSError as e:
            done, said = False, str(e)
        if not done:
            return False, f"Couldn't eject the player ({said or 'something is still using it'})."
        vol.mountpoint = ""
        return True, f"{'Ejected' if power_off else 'Unmounted'}. It's safe to unplug the player."
    try:
        with _dbus() as conn:
            try:
                _call(conn, vol.object_path, _FS, "Unmount", "a{sv}", ({},))
            except OSError as e:
                msg = str(e)
                if "NotMounted" not in msg and "not mounted" not in msg.lower():
                    if "busy" in msg.lower():
                        return False, "Couldn't eject: something is still using the player (a Dolphin window, say)."
                    return False, f"Couldn't eject the player ({msg[:160]})."
            vol.mountpoint = ""
            if not power_off:
                return True, "Unmounted. It's safe to unplug the player."
            if vol.drive_path and vol.drive_path != "/":
                try:
                    _call(conn, vol.drive_path, _DRIVE, "PowerOff", "a{sv}", ({},))
                except OSError:
                    # Unmounted is what matters; powering off is a nicety. But it also fails when
                    # another program has mounted it again meanwhile: then it isn't safe to unplug.
                    if any(v.device == vol.device and v.mountpoint for v in _udisks_volumes()):
                        return False, ("Couldn't eject the player: another program mounted it again. Eject it "
                                       "from the file manager.")
    except (Unsupported, OSError) as e:
        return False, f"Couldn't eject the player ({e})."
    return True, "Ejected. It's safe to unplug the player."


# ------------------------------------------------------------------ starting at login

AUTOSTART = """[Desktop Entry]
Type=Application
Name=Music Sync
Comment=Syncs music players when they're plugged in
Exec=music-sync-app --hidden
Icon=com.ballycon.MusicSync
Terminal=false
NoDisplay=true
X-KDE-autostart-phase=2
"""


def _autostart_file():
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(base, "autostart", f"{paths.APP_ID}.desktop")


def autostart_enabled():
    """Whether Music Sync starts (in the tray) at login. The autostart entry
    is the record, so turning it off in System Settings → Autostart shows
    here too. None inside a Flatpak, where the portal keeps it and can't be
    asked (the app remembers what it last asked for)."""
    if SANDBOXED:
        return None
    if not LINUX:
        return False
    try:
        with open(_autostart_file(), encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return False
    lines = {ln.strip().lower() for ln in text.splitlines()}
    return "hidden=true" not in lines and "x-kde-autostart-enabled=false" not in lines


def migrate_autostart():
    """Before 0.2.0 the autostart entry was called music-sync.desktop: carry it
    over to the app-ID name (on or off as it was), so there's only ever one."""
    if SANDBOXED or not LINUX:
        return
    old = os.path.join(os.path.dirname(_autostart_file()), "music-sync.desktop")
    try:
        with open(old, encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return
    if "music-sync-app" not in text:
        return   # (someone else's entry)
    try:
        lines = {ln.strip().lower() for ln in text.splitlines()}
        on = "hidden=true" not in lines and "x-kde-autostart-enabled=false" not in lines
        if on and not os.path.exists(_autostart_file()):
            write_atomic(_autostart_file(), AUTOSTART.encode("utf-8"))
        os.remove(old)   # (off: no entry is how "off" is kept now)
    except OSError:
        pass


def set_autostart(on):
    if not LINUX:
        raise Unsupported("starting at login isn't available on this system")
    if SANDBOXED:
        _portal_autostart(on)
        return
    path = _autostart_file()
    if on:
        write_atomic(path, AUTOSTART.encode("utf-8"))
    else:
        try:
            os.remove(path)
        except FileNotFoundError:
            pass


def _portal_autostart(on):
    """Inside a Flatpak: ask the desktop's Background portal to start Music
    Sync (in the tray) at login, or not. Plasma may ask the user once."""
    options = {"reason": ("s", "Music Sync syncs your music players as soon as they're plugged in."),
               "autostart": ("b", bool(on)),
               "commandline": ("as", ["music-sync-app", "--hidden"]),
               "dbus-activatable": ("b", False)}
    try:
        with _dbus("SESSION") as conn:
            _call(conn, "/org/freedesktop/portal/desktop", "org.freedesktop.portal.Background",
                  "RequestBackground", "sa{sv}", ("", options), bus_name="org.freedesktop.portal.Desktop")
    except Unsupported as e:
        raise OSError(str(e)) from None
