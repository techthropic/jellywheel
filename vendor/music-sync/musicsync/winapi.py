# SPDX-FileCopyrightText: 2026 Techthropic
# SPDX-License-Identifier: GPL-3.0-or-later
"""The Windows calls system.py needs, through ctypes: drives, what bus a
drive is on, its USB ids, flushing and ejecting. Each function is small and
decides nothing, except eject(), so the tests can put stand-ins in place of
the others anywhere. Nothing is loaded until it's called: importing this
works on every system.

None of it needs administrator rights on a removable drive; a drive Windows
calls "fixed" (a USB hard disk) can't be opened for writing without them, and
eject() then asks Plug and Play instead."""

import ctypes
import functools
import struct
import time

REMOVABLE, FIXED = 2, 3   # GetDriveTypeW

# STORAGE_BUS_TYPE: the buses a player can be on
BUS_1394, BUS_USB, BUS_SD, BUS_MMC = 4, 7, 12, 13
EXTERNAL_BUSES = (BUS_1394, BUS_USB, BUS_SD, BUS_MMC)

FSCTL_LOCK_VOLUME = 0x00090018
FSCTL_UNLOCK_VOLUME = 0x0009001C
FSCTL_DISMOUNT_VOLUME = 0x00090020
IOCTL_STORAGE_GET_DEVICE_NUMBER = 0x002D1080
IOCTL_STORAGE_QUERY_PROPERTY = 0x002D1400
IOCTL_STORAGE_MEDIA_REMOVAL = 0x002D4804
IOCTL_STORAGE_EJECT_MEDIA = 0x002D4808

GENERIC_READ, GENERIC_WRITE = 0x80000000, 0x40000000
SHARE_READ_WRITE = 0x1 | 0x2
OPEN_EXISTING = 3
INVALID_HANDLE = ctypes.c_void_p(-1).value
FILE_ATTRIBUTE_HIDDEN = 0x2
SEM_FAILCRITICALERRORS = 0x1
DIGCF_PRESENT, DIGCF_DEVICEINTERFACE = 0x2, 0x10

LOCK_TRIES, LOCK_WAIT = 20, 0.5      # an indexer or antivirus lets go of a drive within seconds
GONE_TRIES, GONE_WAIT = 20, 0.5


class Guid(ctypes.Structure):
    _fields_ = [("a", ctypes.c_uint32), ("b", ctypes.c_uint16), ("c", ctypes.c_uint16), ("d", ctypes.c_ubyte * 8)]


GUID_DEVINTERFACE_DISK = Guid(0x53F56307, 0xB6BF, 0x11D0,
                              (ctypes.c_ubyte * 8)(0x94, 0xF2, 0x00, 0xA0, 0xC9, 0x1E, 0xFB, 0x8B))


class DeviceInterfaceData(ctypes.Structure):    # SP_DEVICE_INTERFACE_DATA
    _fields_ = [("size", ctypes.c_uint32), ("guid", Guid), ("flags", ctypes.c_uint32),
                ("reserved", ctypes.c_size_t)]


class DevinfoData(ctypes.Structure):            # SP_DEVINFO_DATA
    _fields_ = [("size", ctypes.c_uint32), ("guid", Guid), ("devinst", ctypes.c_uint32),
                ("reserved", ctypes.c_size_t)]


# ------------------------------------------------------------------ the libraries

@functools.lru_cache(maxsize=None)
def _k32():
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    vp, u32, text = ctypes.c_void_p, ctypes.c_uint32, ctypes.c_wchar_p
    for name, result, args in (
            ("GetLogicalDrives", u32, []),
            ("GetDriveTypeW", u32, [text]),
            ("GetVolumeInformationW", ctypes.c_int, [text, text, u32, vp, vp, vp, text, u32]),
            ("GetDiskFreeSpaceExW", ctypes.c_int, [text, vp, vp, vp]),
            ("GetDiskFreeSpaceW", ctypes.c_int, [text, vp, vp, vp, vp]),
            ("CreateFileW", vp, [text, u32, u32, vp, u32, u32, vp]),
            ("DeviceIoControl", ctypes.c_int, [vp, u32, vp, u32, vp, u32, vp, vp]),
            ("FlushFileBuffers", ctypes.c_int, [vp]),
            ("CloseHandle", ctypes.c_int, [vp]),
            ("SetFileAttributesW", ctypes.c_int, [text, u32]),
            ("SetErrorMode", u32, [u32])):
        f = getattr(k, name)
        f.restype, f.argtypes = result, args
    # (no "there's no disk in the drive" boxes for an empty card reader)
    k.SetErrorMode(k.SetErrorMode(SEM_FAILCRITICALERRORS) | SEM_FAILCRITICALERRORS)
    return k


@functools.lru_cache(maxsize=None)
def _setupapi():
    s = ctypes.WinDLL("setupapi", use_last_error=True)
    vp, u32 = ctypes.c_void_p, ctypes.c_uint32
    s.SetupDiGetClassDevsW.restype = vp
    s.SetupDiGetClassDevsW.argtypes = [vp, ctypes.c_wchar_p, vp, u32]
    s.SetupDiEnumDeviceInterfaces.restype = ctypes.c_int
    s.SetupDiEnumDeviceInterfaces.argtypes = [vp, vp, vp, u32, vp]
    s.SetupDiGetDeviceInterfaceDetailW.restype = ctypes.c_int
    s.SetupDiGetDeviceInterfaceDetailW.argtypes = [vp, vp, vp, u32, vp, vp]
    s.SetupDiDestroyDeviceInfoList.restype = ctypes.c_int
    s.SetupDiDestroyDeviceInfoList.argtypes = [vp]
    return s


@functools.lru_cache(maxsize=None)
def _cfgmgr():
    c = ctypes.WinDLL("cfgmgr32")
    vp, u32 = ctypes.c_void_p, ctypes.c_uint32
    c.CM_Get_Parent.restype = u32
    c.CM_Get_Parent.argtypes = [vp, u32, u32]
    c.CM_Get_Device_IDW.restype = u32
    c.CM_Get_Device_IDW.argtypes = [u32, ctypes.c_wchar_p, u32, u32]
    c.CM_Request_Device_EjectW.restype = u32
    c.CM_Request_Device_EjectW.argtypes = [u32, vp, ctypes.c_wchar_p, u32, u32]
    return c


def _error():
    return ctypes.WinError(ctypes.get_last_error())


# ------------------------------------------------------------------ drives

def logical_drives():
    """["C:", "E:"]: the letters in use."""
    mask = _k32().GetLogicalDrives()
    return [f"{chr(65 + i)}:" for i in range(26) if mask & (1 << i)]


def drive_type(letter):
    return _k32().GetDriveTypeW(letter + "\\")


def volume_information(letter):
    """{"label", "serial", "fstype", "size"}, or None when there's no volume
    to read (an empty card reader, an ejected player, a Mac-formatted disk)."""
    k = _k32()
    name, fs = ctypes.create_unicode_buffer(261), ctypes.create_unicode_buffer(261)
    serial, total = ctypes.c_uint32(), ctypes.c_ulonglong()
    if not k.GetVolumeInformationW(letter + "\\", name, 261, ctypes.byref(serial), None, None, fs, 261):
        return None
    k.GetDiskFreeSpaceExW(letter + "\\", None, ctypes.byref(total), None)
    return {"label": name.value, "serial": serial.value, "fstype": fs.value.lower(), "size": total.value}


def cluster_size(letter):
    """Bytes in one allocation unit of a drive, or None."""
    sectors, size = ctypes.c_uint32(), ctypes.c_uint32()
    unused = ctypes.c_uint32()
    if not _k32().GetDiskFreeSpaceW(letter + "\\", ctypes.byref(sectors), ctypes.byref(size),
                                    ctypes.byref(unused), ctypes.byref(unused)):
        return None
    return sectors.value * size.value or None


def set_hidden(path):
    _k32().SetFileAttributesW(path, FILE_ATTRIBUTE_HIDDEN)


# ------------------------------------------------------------------ devices

def open_device(path, access=0):
    """A handle to a volume (r"\\\\.\\E:") or a device. Access 0 is enough to
    ask it things. Raises OSError."""
    h = _k32().CreateFileW(path, access, SHARE_READ_WRITE, None, OPEN_EXISTING, 0, None)
    if h is None or h == INVALID_HANDLE:
        raise _error()
    return h


def open_volume(letter, access=0):
    return open_device("\\\\.\\" + letter, access)


def close(handle):
    _k32().CloseHandle(handle)


def ioctl(handle, code, data=b"", room=0):
    """DeviceIoControl: what it answers (bytes). Raises OSError."""
    given = ctypes.create_string_buffer(data, len(data)) if data else None
    answer = ctypes.create_string_buffer(room) if room else None
    n = ctypes.c_uint32()
    if not _k32().DeviceIoControl(handle, code, given, len(data), answer, room, ctypes.byref(n), None):
        raise _error()
    return answer.raw[:n.value] if answer is not None else b""


def flush(letter):
    """Write what's in memory for a drive. Raises OSError."""
    h = open_volume(letter, GENERIC_READ | GENERIC_WRITE)
    try:
        if not _k32().FlushFileBuffers(h):
            raise _error()
    finally:
        close(h)


def parse_descriptor(raw):
    """A STORAGE_DEVICE_DESCRIPTOR: {"bus", "vendor", "model"}, or None."""
    if len(raw) < 36:
        return None
    (_version, _size, _type, _modifier, _removable, _queueing, vendor, product, _revision, _serial, bus,
     _length) = struct.unpack_from("<IIBBBBIIIIII", raw)

    def text(at):
        return raw[at:].split(b"\0", 1)[0].decode("ascii", "replace").strip() if 0 < at < len(raw) else ""
    return {"bus": bus, "vendor": text(vendor), "model": text(product)}


def storage(letter):
    """What a drive is (parse_descriptor), or None if Windows won't say."""
    try:
        h = open_volume(letter)
    except OSError:
        return None
    try:
        return parse_descriptor(ioctl(h, IOCTL_STORAGE_QUERY_PROPERTY, struct.pack("<III", 0, 0, 0), 1024))
    except OSError:
        return None
    finally:
        close(h)


def _device_number(handle):
    kind, number, _partition = struct.unpack_from("<III", ioctl(handle, IOCTL_STORAGE_GET_DEVICE_NUMBER, room=12))
    return kind, number


def _disks():
    """(device path, device instance) of every disk plugged in."""
    s = _setupapi()
    devices = s.SetupDiGetClassDevsW(ctypes.byref(GUID_DEVINTERFACE_DISK), None, None,
                                     DIGCF_PRESENT | DIGCF_DEVICEINTERFACE)
    if devices is None or devices == INVALID_HANDLE:
        return
    try:
        i = 0
        while True:
            item = DeviceInterfaceData(size=ctypes.sizeof(DeviceInterfaceData))
            if not s.SetupDiEnumDeviceInterfaces(devices, None, ctypes.byref(GUID_DEVINTERFACE_DISK), i,
                                                 ctypes.byref(item)):
                return
            i += 1
            need = ctypes.c_uint32()
            s.SetupDiGetDeviceInterfaceDetailW(devices, ctypes.byref(item), None, 0, ctypes.byref(need), None)
            if need.value <= 4:
                continue
            detail = ctypes.create_string_buffer(need.value)
            # (cbSize is that of the fixed part of the structure: a DWORD and one
            # WCHAR, 8 bytes with 64-bit alignment and 6 without)
            struct.pack_into("<I", detail, 0, 8 if ctypes.sizeof(ctypes.c_void_p) == 8 else 6)
            info = DevinfoData(size=ctypes.sizeof(DevinfoData))
            if s.SetupDiGetDeviceInterfaceDetailW(devices, ctypes.byref(item), detail, need.value, None,
                                                  ctypes.byref(info)):
                yield detail.raw[4:].decode("utf-16-le").split("\0", 1)[0], info.devinst
    finally:
        s.SetupDiDestroyDeviceInfoList(devices)


def device_id(devinst):
    """"USB\\VID_05AC&PID_1261\\000A27…", or ""."""
    text = ctypes.create_unicode_buffer(512)
    return text.value if _cfgmgr().CM_Get_Device_IDW(devinst, text, 512, 0) == 0 else ""


def parent(devinst):
    up = ctypes.c_uint32()
    return up.value if _cfgmgr().CM_Get_Parent(ctypes.byref(up), devinst, 0) == 0 else None


def usb_instance(letter):
    """(device instance, its id) of the USB device a drive is on, or None."""
    try:
        h = open_volume(letter)
        try:
            wanted = _device_number(h)
        finally:
            close(h)
    except (OSError, struct.error):
        return None
    for path, devinst in _disks():
        try:
            h = open_device(path)
        except OSError:
            continue
        try:
            same = _device_number(h) == wanted
        except (OSError, struct.error):
            same = False
        finally:
            close(h)
        if same:
            up = parent(devinst)
            name = device_id(up) if up is not None else ""
            return (up, name) if name.upper().startswith("USB\\VID_") else None
    return None


def parse_usb_id(name):
    """"USB\\VID_05AC&PID_1261\\000A27…" as {"vendor", "product", "serial"},
    or None. A device without a serial number gets one made up by Windows,
    which has "&" in it: serial is "" then."""
    try:
        _bus, ids, serial = name.split("\\", 2)
        parts = dict(p.split("_", 1) for p in ids.upper().split("&") if "_" in p)
        return {"vendor": int(parts["VID"], 16), "product": int(parts["PID"], 16),
                "serial": "" if "&" in serial else serial}
    except (ValueError, KeyError):
        return None


def request_eject(devinst):
    """Plug and Play's "safely remove". Whether it accepted."""
    veto, why = ctypes.c_uint32(), ctypes.create_unicode_buffer(260)
    return _cfgmgr().CM_Request_Device_EjectW(devinst, ctypes.byref(veto), why, 260, 0) == 0


# ------------------------------------------------------------------ ejecting

def gone(letter):
    """Whether a drive's volume can't be read any more."""
    return letter not in logical_drives() or volume_information(letter) is None


def _wait_gone(letter):
    for _ in range(GONE_TRIES):
        if gone(letter):
            return True
        time.sleep(GONE_WAIT)
    return gone(letter)


def _lock(handle):
    for i in range(LOCK_TRIES):
        try:
            ioctl(handle, FSCTL_LOCK_VOLUME)   # (it writes out what's in memory first)
            return True
        except OSError:
            if i + 1 < LOCK_TRIES:
                time.sleep(LOCK_WAIT)
    return False


def eject(letter):
    """Eject a drive: "ok", "busy" (something has a file open on it) or
    "failed". "ok" only once its volume is really gone: what the calls
    answer isn't enough.

    Lock (which fails while a file is open there), dismount, and send the
    drive the eject command: an iPod then says it can be unplugged. When the
    volume can't be opened (a "fixed" USB disk, without administrator rights)
    or the drive doesn't take the command, Plug and Play is asked to remove
    the USB device, which refuses too while something is using it."""
    usb = usb_instance(letter)
    sent = False
    try:
        h = open_volume(letter, GENERIC_READ | GENERIC_WRITE)
    except OSError:
        h = None
    if h is not None:
        try:
            if not _lock(h):
                return "busy"
            ioctl(h, FSCTL_DISMOUNT_VOLUME)
            try:
                ioctl(h, IOCTL_STORAGE_MEDIA_REMOVAL, b"\0")   # (allow it, if something had said no)
            except OSError:
                pass
            ioctl(h, IOCTL_STORAGE_EJECT_MEDIA)
            sent = True
        except OSError:
            pass
        finally:
            close(h)   # (this unlocks it as well)
    if sent and _wait_gone(letter):
        return "ok"
    if usb is None:
        return "failed"
    if not request_eject(usb[0]):
        return "ok" if gone(letter) else "busy"
    return "ok" if _wait_gone(letter) else "failed"
