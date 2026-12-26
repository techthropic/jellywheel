# SPDX-FileCopyrightText: 2026 Techthropic
# SPDX-License-Identifier: GPL-3.0-or-later
"""Drives, files and folders on Windows and macOS. Most of it runs anywhere, with stand-ins for diskutil, ioreg and
the Windows calls; the classes at the end run the real ones, each on its own system, and never eject anything."""
import errno
import os
import plistlib
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

TMP = tempfile.mkdtemp(prefix="music-sync-tests-")
for var, sub in (("HOME", "home"), ("APPDATA", "roaming"), ("LOCALAPPDATA", "local"),
                 ("XDG_CONFIG_HOME", "config"), ("XDG_CACHE_HOME", "cache"),
                 ("XDG_DATA_HOME", "data"), ("XDG_STATE_HOME", "state"), ("XDG_RUNTIME_DIR", "run")):
    os.environ[var] = os.path.join(TMP, sub)
    os.makedirs(os.environ[var], exist_ok=True)

from musicsync import backups, library, macos, paths, system, winapi   # noqa: E402


def on(name):
    """system.py as if it ran on this system."""
    return mock.patch.multiple(system, WINDOWS=name == "win", MAC=name == "mac", LINUX=name == "linux")


# ------------------------------------------------------------------ macOS

LIST = {"AllDisksAndPartitions": [
    {"DeviceIdentifier": "disk0", "Content": "GUID_partition_scheme", "Partitions": [
        {"DeviceIdentifier": "disk0s1", "Content": "EFI", "Size": 500}]},
    {"DeviceIdentifier": "disk4", "Content": "FDisk_partition_scheme", "Partitions": [
        {"DeviceIdentifier": "disk4s1", "Content": "0x00", "Size": 80},
        {"DeviceIdentifier": "disk4s2", "Content": "DOS_FAT_32", "Size": 29_000, "MountPoint": "/Volumes/MY IPOD",
         "VolumeName": "MY IPOD"}]},
    {"DeviceIdentifier": "disk5", "Content": "Apple_partition_scheme", "Partitions": [
        {"DeviceIdentifier": "disk5s3", "Content": "Apple_HFS", "Size": 40_000}]},
    {"DeviceIdentifier": "disk6", "Content": "", "Size": 1000, "MountPoint": "/Volumes/SHUFFLE",
     "VolumeName": "SHUFFLE"},
    {"DeviceIdentifier": "disk7", "Content": "GUID_partition_scheme", "Partitions": [
        {"DeviceIdentifier": "disk7s1", "Content": "EFI", "Size": 200},
        {"DeviceIdentifier": "disk7s2", "Content": "Apple_APFS", "Size": 9000}]}]}
INFO = {
    "disk0": {"Internal": True, "MediaName": "APPLE SSD"},
    "disk4": {"Internal": False, "MediaName": "Apple iPod Media", "BusProtocol": "USB"},
    "disk4s2": {"FilesystemType": "msdos", "VolumeName": "MY IPOD", "VolumeUUID": "AAAA-1", "TotalSize": 29_000,
                "MountPoint": "/Volumes/MY IPOD", "ParentWholeDisk": "disk4"},
    "disk5": {"Internal": False, "MediaName": "iPod", "BusProtocol": "USB"},
    "disk5s3": {"MountPoint": "", "TotalSize": 40_000, "ParentWholeDisk": "disk5"},
    "disk6": {"Internal": False, "RemovableMedia": True, "MediaName": "iPod", "FilesystemType": "msdos",
              "VolumeName": "SHUFFLE", "VolumeUUID": "BBBB", "TotalSize": 1000, "MountPoint": "/Volumes/SHUFFLE"},
    "disk7": {"Internal": False, "MediaName": "Backup"},
    "disk7s2": {"Content": "Apple_APFS"},
}
INFO["/Volumes/MY IPOD"] = INFO["disk4s2"]
USB = [{"idVendor": 0x05AC, "idProduct": 0x8007, "IORegistryEntryChildren": [
    {"idVendor": 0x05AC, "idProduct": 0x1209, "USB Serial Number": "000A27001234ABCD", "IORegistryEntryChildren": [
        {"IORegistryEntryChildren": [{"BSD Name": "disk4", "IORegistryEntryChildren": [{"BSD Name": "disk4s2"}]}]}]},
    {"idVendor": 0x1234, "idProduct": 1, "IORegistryEntryChildren": [{"BSD Name": "disk7"}]}]}]


class Diskutil:
    """macos.run, answering from the tables above."""
    def __init__(self, info=None, fail=(), after_mount=None):
        self.info = dict(INFO if info is None else info)
        self.fail, self.after_mount, self.calls = fail, after_mount or {}, []

    def __call__(self, args, timeout=60):
        self.calls.append(args)
        if args[0] == macos.IOREG:
            return 0, plistlib.dumps(USB), b""
        verb = args[1]
        if verb in self.fail:
            return 1, b"", b"Volume on disk could not be " + verb.encode() + b"ed\n"
        if verb == "list":
            return 0, plistlib.dumps(LIST), b""
        if verb == "info":
            d = self.info.get(args[3].removeprefix("/dev/"))
            return (0, plistlib.dumps(d), b"") if d else (1, b"", b"Could not find disk")
        if verb == "mount":
            self.info.update(self.after_mount)
        return 0, b"done", b""


class Mac(unittest.TestCase):
    def test_drives(self):
        with on("mac"), mock.patch.object(macos, "run", Diskutil()):
            vols = {v.device: v for v in system.drives()}
        self.assertEqual(sorted(vols), ["/dev/disk4s2", "/dev/disk5s3", "/dev/disk6"])   # (not the Mac's, nor APFS)
        fat, hfs = vols["/dev/disk4s2"], vols["/dev/disk5s3"]
        self.assertEqual((fat.label, fat.fstype, fat.mountpoint, fat.uuid, fat.model),
                         ("MY IPOD", "vfat", "/Volumes/MY IPOD", "AAAA-1", "Apple iPod Media"))
        self.assertEqual((hfs.fstype, hfs.mountpoint), ("hfsplus", ""))

    def test_no_answer_is_not_no_drives(self):
        with on("mac"), mock.patch.object(macos, "run", Diskutil(fail=("list",))):
            self.assertRaises(OSError, system.drives)
            self.assertEqual(system.list_volumes(), [])

    def test_usb_device_and_uuid(self):
        with on("mac"), mock.patch.object(macos, "run", Diskutil()):
            self.assertEqual(system.usb_device("/Volumes/MY IPOD"),
                             {"vendor": 0x05AC, "product": 0x1209, "serial": "000A27001234ABCD"})
            self.assertIsNone(system.usb_device("/Volumes/NOTHING"))
            self.assertEqual(system.filesystem_uuid("/Volumes/MY IPOD"), "AAAA-1")

    def test_mount(self):
        run = Diskutil(after_mount={"disk5s3": {"MountPoint": "/Volumes/iPod"}})
        with on("mac"), mock.patch.object(macos, "run", run):
            vol = system.Volume("/dev/disk5s3", fstype="hfsplus")
            self.assertEqual(system.mount(vol), "/Volumes/iPod")

    def test_a_password_only_when_asked_for(self):
        vol = system.Volume("/dev/disk5s3", label="iPod", fstype="hfsplus")
        with on("mac"), mock.patch.object(macos, "run", Diskutil(fail=("mount",))), \
                mock.patch.object(macos, "mount_as_admin", return_value="/Volumes/iPod") as admin:
            self.assertRaises(OSError, system.mount, vol)
            admin.assert_not_called()
            self.assertEqual(system.mount(vol, admin_prompt="why"), "/Volumes/iPod")
            admin.assert_called_once_with("/dev/disk5s3", "iPod", "hfsplus", "why")

    def test_the_label_is_never_part_of_the_command(self):
        run = mock.Mock(return_value=(0, b"", b""))
        with mock.patch.object(macos, "run", run), mock.patch.object(os.path, "ismount", return_value=True), \
                mock.patch.object(os, "getuid", return_value=501, create=True):
            where = macos.mount_as_admin("/dev/disk4s2", 'x"; rm -rf ~ $(id)/..', "vfat", "why")
        args = run.call_args[0][0]
        self.assertNotIn("rm -rf", args[2])
        self.assertEqual(args[4], where)
        self.assertEqual(os.path.dirname(where), "/Volumes")

    def test_ejected_only_when_it_is_gone(self):
        vol = system.Volume("/dev/disk4s2", mountpoint="/Volumes/MY IPOD")
        for exists, info, code_fails, ok in ((False, INFO, (), True), (True, INFO, (), False),
                                             (True, {}, (), False),      # diskutil can't tell: not ejected
                                             (True, {"disk4s2": {"MountPoint": ""}}, (), True),
                                             (True, {"disk4s2": {"MountPoint": ""}}, ("eject",), False)):
            with self.subTest(exists=exists, fails=code_fails), on("mac"), \
                    mock.patch.object(macos, "run", Diskutil(info, fail=code_fails)), \
                    mock.patch.object(macos.os.path, "exists", return_value=exists), \
                    mock.patch.object(system, "flush_to_disk"):
                self.assertEqual(system.eject(vol)[0], ok)

    def test_folders(self):
        with mock.patch.multiple(paths, WINDOWS=False, MAC=True):
            home = os.path.expanduser("~/Library")
            self.assertEqual(paths.config_dir().replace("\\", "/"),
                             (home + "/Application Support/music-sync").replace("\\", "/"))
            self.assertEqual(paths.cache_dir().replace("\\", "/"), (home + "/Caches/music-sync").replace("\\", "/"))

    def test_names_are_compared_composed(self):
        # HFS+ gives names decomposed (e + accent); the lists have them composed
        root = tempfile.mkdtemp(dir=TMP)
        with mock.patch.object(paths, "MAC", True):
            self.assertEqual(library.Folder(root).rel(os.path.join(root, "Beyonce\u0301", "a.mp3")),
                             "Beyonc\u00e9/a.mp3")


# ------------------------------------------------------------------ Windows

def descriptor(bus, vendor=b"Apple", model=b"iPod"):
    text = vendor.ljust(8) + b"\0" + model + b"\0"
    return struct.pack("<IIBBBBIIIIII", 40, 40 + len(text), 0, 0, 1, 0, 40, 40 + len(vendor.ljust(8)) + 1, 0, 0,
                       bus, 0).ljust(40, b"\0") + text


class Windows(unittest.TestCase):
    def drives(self, table):
        """system.drives() with {letter: (type, bus or None, volume or None)}."""
        vol = {"label": "IPOD", "serial": 0x1234ABCD, "fstype": "fat32", "size": 5}
        with on("win"), mock.patch.dict(os.environ, SystemDrive="C:"), mock.patch.multiple(
                winapi, logical_drives=lambda: list(table), drive_type=lambda x: table[x][0],
                storage=lambda x: table[x][1] and {"bus": table[x][1], "vendor": "Apple", "model": "iPod"},
                volume_information=lambda x: vol if table[x][2] else None):
            return system.drives()

    def test_only_external_drives(self):
        fixed, removable, usb, sata = winapi.FIXED, winapi.REMOVABLE, winapi.BUS_USB, 11
        vols = self.drives({"C:": (fixed, usb, True),         # Windows itself, though on USB
                            "D:": (fixed, sata, True),        # an internal disk
                            "E:": (removable, usb, True),     # a player
                            "F:": (fixed, usb, True),         # a USB hard disk
                            "G:": (fixed, None, True),        # fixed, and Windows won't say on what
                            "H:": (removable, None, True),
                            "I:": (removable, sata, True),    # an internal disk in a tray
                            "J:": (removable, usb, False),    # an empty card reader
                            "K:": (5, usb, True), "L:": (4, None, True)})     # a CD, a network drive
        self.assertEqual([v.device for v in vols], ["E:", "F:", "H:"])
        self.assertEqual((vols[0].mountpoint, vols[0].uuid, vols[0].label), ("E:\\", "1234-ABCD", "IPOD"))

    def test_descriptor(self):
        self.assertEqual(winapi.parse_descriptor(descriptor(7)), {"bus": 7, "vendor": "Apple", "model": "iPod"})
        self.assertIsNone(winapi.parse_descriptor(b"short"))

    def test_usb_ids(self):
        self.assertEqual(winapi.parse_usb_id("USB\\VID_05AC&PID_1209\\000A27001234ABCD"),
                         {"vendor": 0x05AC, "product": 0x1209, "serial": "000A27001234ABCD"})
        self.assertEqual(winapi.parse_usb_id("USB\\VID_05AC&PID_1209\\6&2A&0&3")["serial"], "")
        self.assertIsNone(winapi.parse_usb_id("USB\\ROOT_HUB30\\4&1&0"))
        self.assertIsNone(winapi.parse_usb_id("nonsense"))

    def eject(self, opens=True, locks=True, takes=True, usb=True, pnp=True, leaves="eject"):
        """winapi.eject with a stand-in drive that goes when `leaves` happens."""
        calls, here = [], [True]

        def ioctl(_h, code, data=b"", room=0):
            calls.append(code)
            if code == winapi.FSCTL_LOCK_VOLUME and not locks or \
                    code == winapi.IOCTL_STORAGE_EJECT_MEDIA and not takes:
                raise OSError("no")
            if code == winapi.IOCTL_STORAGE_EJECT_MEDIA and leaves == "eject":
                here[0] = False
            return b""

        def request(_devinst):
            calls.append("pnp")
            if pnp and leaves in ("eject", "pnp"):
                here[0] = False
            return pnp
        with mock.patch.multiple(
                winapi, usb_instance=lambda x: (1, "USB\\VID_05AC") if usb else None, ioctl=ioctl,
                open_volume=mock.Mock(return_value=9, side_effect=None if opens else OSError("denied")),
                close=lambda h: calls.append("close"), request_eject=request, gone=lambda x: not here[0],
                LOCK_WAIT=0, GONE_WAIT=0):
            return winapi.eject("E:"), calls

    def test_eject(self):
        result, calls = self.eject()
        self.assertEqual(result, "ok")
        self.assertEqual(calls, [winapi.FSCTL_LOCK_VOLUME, winapi.FSCTL_DISMOUNT_VOLUME,
                                 winapi.IOCTL_STORAGE_MEDIA_REMOVAL, winapi.IOCTL_STORAGE_EJECT_MEDIA, "close"])

    def test_eject_in_use(self):
        result, calls = self.eject(locks=False)
        self.assertEqual(result, "busy")
        self.assertNotIn(winapi.FSCTL_DISMOUNT_VOLUME, calls)       # nothing is forced
        self.assertNotIn("pnp", calls)
        self.assertEqual(calls[-1], "close")

    def test_eject_other_ways(self):
        self.assertEqual(self.eject(opens=False)[0], "ok")                    # a "fixed" USB disk: Plug and Play
        self.assertEqual(self.eject(takes=False)[0], "ok")
        self.assertEqual(self.eject(opens=False, pnp=False)[0], "busy")
        self.assertEqual(self.eject(opens=False, usb=False)[0], "failed")
        self.assertEqual(self.eject(leaves="never")[0], "failed")             # every call says yes, and it's there

    def test_eject_says_so(self):
        for result, ok in (("ok", True), ("busy", False), ("failed", False)):
            with on("win"), mock.patch.object(winapi, "eject", return_value=result), \
                    mock.patch.object(system, "flush_to_disk"):
                vol = system.Volume("E:", mountpoint="E:\\")
                self.assertEqual(system.eject(vol)[0], ok)
                self.assertEqual(vol.mountpoint, "" if ok else "E:\\")

    def test_long_paths(self):
        with on("win"):
            self.assertEqual(system.long_path("E:/Music/a.mp3"), "\\\\?\\E:\\Music\\a.mp3")   # (MSYS2's Python)
            self.assertEqual(system.long_path("\\\\?\\E:\\a"), "\\\\?\\E:\\a")
            self.assertEqual(system._drive_letter("e:/Music"), "E:")
        with on("linux"):
            self.assertEqual(system.long_path("/mnt/a"), "/mnt/a")

    def test_refused_for_a_moment(self):
        """Windows refuses to replace or open a file while another process uses it: tried again, within a limit."""
        folder = tempfile.mkdtemp(dir=TMP)
        path, real, left = os.path.join(folder, "f"), os.replace, [3]

        def replace(a, b):
            if left[0]:
                left[0] -= 1
                raise PermissionError(errno.EACCES, "in use")
            return real(a, b)
        with on("win"), mock.patch.object(winapi, "set_hidden"), mock.patch.object(os, "replace", replace):
            system.write_atomic(path, b"new")
            self.assertEqual(system.read_text(path), "new")
            left[0] = 10**9
            with mock.patch.object(system, "INSIST", 0.05):
                self.assertRaises(PermissionError, system.write_atomic, path, b"newer")
        self.assertEqual(os.listdir(folder), ["f"])
        left[0] = 1
        with on("linux"), mock.patch.object(os, "replace", replace):
            self.assertRaises(PermissionError, system.replace, path, path + "2")     # (elsewhere it's a real refusal)

    def test_folders(self):
        with mock.patch.multiple(paths, WINDOWS=True, MAC=False), mock.patch.dict(os.environ, APPDATA=TMP + "/r"):
            self.assertEqual(paths.config_dir(), os.path.join(os.path.normpath(TMP + "/r"), "music-sync"))


# ------------------------------------------------------------------ everywhere

class Everywhere(unittest.TestCase):
    def test_ipod_database_back_up(self):
        """What's copied before a sync touches an iPod works with this system's file names."""
        dest = tempfile.mkdtemp(dir=TMP)
        os.makedirs(os.path.join(dest, "iPod_Control", "iTunes"))
        for data in (b"one", b"one", b"two"):
            with open(os.path.join(dest, "iPod_Control", "iTunes", "iTunesDB"), "wb") as f:
                f.write(data)
            backups.take("pid", dest, {}, 1, 0)
        self.assertEqual(len(backups.list_backups("pid")), 2)      # (the same database isn't copied twice)

    def test_lock_between_processes(self):
        code = "from musicsync import system; print(system.Lock('p14').acquire())"
        env = dict(os.environ, PYTHONPATH=os.path.dirname(os.path.dirname(system.__file__)))

        def other():
            return subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True,
                                  check=True).stdout.strip()
        lock = system.Lock("p14")
        self.assertTrue(lock.acquire())
        self.assertEqual(other(), "False")
        lock.release()
        self.assertEqual(other(), "True")


class LinuxEject(unittest.TestCase):
    def eject(self, again):
        def call(_conn, _path, _interface, method, *_a, **_k):
            if method == "PowerOff":
                raise OSError("Device or resource busy")
        vol = system.Volume(device="/dev/sdz1", label="IPOD", mountpoint="/media/IPOD", object_path="/b", drive_path="/d")
        now = system.Volume(device="/dev/sdz1", label="IPOD", mountpoint="/media/IPOD" if again else "")
        with on("linux"), mock.patch.object(system, "flush_to_disk"), mock.patch.object(system, "_dbus", mock.MagicMock()), \
                mock.patch.object(system, "_call", call), mock.patch.object(system, "_udisks_volumes", lambda: [now]):
            return system.eject(vol)

    def test_says_so_only_if_it_is(self):
        self.assertTrue(self.eject(again=False)[0])      # (a drive that can't be powered off, but is unmounted)
        ok, why = self.eject(again=True)
        self.assertFalse(ok)
        self.assertIn("mounted it again", why)


@unittest.skipUnless(sys.platform == "win32", "Windows only")
class RealWindows(unittest.TestCase):
    def test_system_drive(self):
        letter = os.environ.get("SystemDrive", "C:").upper()
        self.assertIn(letter, winapi.logical_drives())
        self.assertEqual(winapi.drive_type(letter), winapi.FIXED)
        self.assertGreater(winapi.volume_information(letter)["size"], 0)
        self.assertGreater(winapi.cluster_size(letter), 0)
        self.assertNotIn(letter, [v.device for v in system.drives()])
        winapi.storage(letter)
        winapi.usb_instance(letter)          # (goes through SetupAPI's list of disks)

    def test_disks_are_listed(self):
        self.assertTrue(all(path.startswith("\\\\?\\") and dev for path, dev in winapi._disks()))

    def test_hidden_and_long(self):
        folder = os.path.join(TMP, ".dot")
        os.makedirs(folder)
        system.hide(folder)
        self.assertTrue(os.stat(folder).st_file_attributes & 2)
        deep = system.long_path(os.path.join(TMP, *["x" * 60] * 6))
        os.makedirs(deep)
        system.write_atomic(os.path.join(deep, "f"), b"1")
        self.assertEqual(system.read_text(os.path.join(deep, "f")), "1")


@unittest.skipUnless(sys.platform == "darwin", "macOS only")
class RealMac(unittest.TestCase):
    def test_diskutil_and_ioreg(self):
        for v in system.drives():
            self.assertTrue(v.device.startswith("/dev/disk"))
        root = macos.info("/")
        self.assertTrue(root and root.get("ParentWholeDisk"), root)
        self.assertIn("Internal", macos.info(root["ParentWholeDisk"]))
        self.assertIsNone(macos.usb_device("disk999"))

    def test_disk_image(self):
        """The keys used from diskutil are there, on a FAT32 disk image (never taken for a player)."""
        image = os.path.join(TMP, "t.dmg")
        subprocess.run(["hdiutil", "create", "-size", "64m", "-fs", "MS-DOS FAT32", "-volname", "JWTEST", image],
                       check=True, capture_output=True)
        out = subprocess.run(["hdiutil", "attach", "-plist", image], check=True, capture_output=True).stdout
        parts = [e for e in plistlib.loads(out)["system-entities"] if e.get("mount-point")]
        try:
            d = macos.info(parts[0]["dev-entry"])
            self.assertEqual(d["FilesystemType"], "msdos")
            self.assertEqual(d["MountPoint"], parts[0]["mount-point"])
            self.assertTrue(d["VolumeUUID"] and d["ParentWholeDisk"])
            self.assertNotIn(parts[0]["dev-entry"], [v.device for v in system.drives()])
        finally:
            self.assertTrue(macos.eject(parts[0]["dev-entry"])[0])


if __name__ == "__main__":
    unittest.main()
