# SPDX-FileCopyrightText: 2026 Techthropic
# SPDX-License-Identifier: GPL-3.0-or-later
"""0014: gpod_py tells iPods apart as libgpod does (every model, the same
messages, the same SysInfo), refuses the ones it can't write, and a preview
or a check never writes. And which backend is used where.

Run with music-sync on PYTHONPATH:
    PYTHONPATH=.. python3 -m unittest -v test_0014_identity"""

import dataclasses
import hashlib
import os
import subprocess
import sys
import unittest
from unittest import mock

import ipod_backends as ib
from ipod_backends import GUID, gpod, gpod_py, new_ipod, put, rel, song

from pygpod.device import models

needs_libgpod = unittest.skipUnless(ib.have_libgpod(), "needs libgpod")
EXTENDED = """<?xml version="1.0" encoding="UTF-8"?>
<plist version="1.0"><dict><key>SerialNumber</key><string>8K0000000{serial}</string>
<key>FireWireGUID</key><string>{guid}</string><key>DBVersion</key><integer>{version}</integer>{more}</dict></plist>"""
SPEC = "<key>{key}</key><array>" + "".join(
    f"<dict><key>FormatId</key><integer>{fmt}</integer><key>RenderWidth</key><integer>{size}</integer>"
    f"<key>RenderHeight</key><integer>{size}</integer><key>PixelFormat</key><string>4C353635</string>"
    "<key>AlignRowBytes</key><true/></dict>" for fmt, size in ((1061, 55), (1055, 128))) + "</array>"


def tree(mount):
    out = {}
    for folder, dirs, names in os.walk(mount):
        for n in dirs:
            out[os.path.join(folder, n)] = None
        for n in names:
            with open(os.path.join(folder, n), "rb") as f:
                out[os.path.join(folder, n)] = hashlib.sha1(f.read()).hexdigest()
    return out


def device_file(mount, name, text):
    path = os.path.join(mount, "iPod_Control", "Device", name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


@needs_libgpod
class SameAsLibgpod(unittest.TestCase):
    maxDiff = None

    def test_every_model(self):
        for row in models.IPOD_INFO_TABLE[2:]:
            for number in (f"M{row.model_number}", f"x{row.model_number}", row.model_number, f"{row.model_number}LL"):
                found = []
                for cls in (gpod.LibgpodDevice, gpod_py.PyDevice):
                    device = cls()
                    device.set("ModelNumStr", number)
                    found.append((device.info(), device.supports_artwork()))
                    device.close()
                self.assertEqual(*found, number)

    def test_identify(self):
        usbs = [None, {"vendor": 0x1234, "product": 1, "serial": ""}] + [
            {"vendor": 0x05AC, "product": p, "serial": s} for p in (0x1209, 0x1261, 0x1262, 0x1265, 0x1260)
            for s in ("", GUID)]
        sysinfos = [None, {}, {"ModelNumStr": "MA146"}, {"ModelNumStr": "xB029", "FirewireGuid": "0x" + GUID},
                    {"ModelNumStr": "xB029", "FirewireGuid": "0x000A270099999999"}, {"ModelNumStr": "nonsense"}]
        problems = set()
        for sysinfo in sysinfos:
            for extended in (None, ("YXX", GUID, 3), ("V9K", "000A270099999999", 0)):
                mount = new_ipod(sysinfo=sysinfo)
                if extended:
                    device_file(mount, "SysInfoExtended", EXTENDED.format(
                        serial=extended[0], guid=extended[1], version=extended[2], more=""))
                for usb in usbs:
                    for setting in ("", "MA146", "MC297LL/A", "MB754", "junk", "MA999"):
                        with mock.patch.object(gpod.system, "usb_device", return_value=usb):
                            a, b = (dataclasses.asdict(gpod.identify(mount, setting, cls))
                                    for cls in (gpod.LibgpodDevice, gpod_py.PyDevice))
                        a["problem"] = a["problem"].replace("libgpod", "pygpod")
                        self.assertEqual(a, b, (sysinfo, extended, usb, setting))
                        problems.add(a["problem"][:30])
        self.assertGreater(len(problems), 4)

    def test_sysinfo(self):
        text = {"BoardHwName": "iPod Q21C", "pszSerialNumber": "SERIAL", "ModelNumStr": "MA146", "Other": "a: b"}
        found = []
        for cls in (gpod.LibgpodDevice, gpod_py.PyDevice):
            mount = new_ipod(sysinfo=text)
            gpod.write_sysinfo(mount, {"ModelNumStr": "xC297", "FirewireGuid": "0x" + GUID}, cls)
            with open(os.path.join(mount, "iPod_Control", "Device", "SysInfo"), encoding="utf-8") as f:
                found.append(sorted(f.read().splitlines()))
        self.assertEqual(*found)
        self.assertIn("ModelNumStr: xC297", found[1])

    def test_sysinfo_extended(self):
        """Sizes of cover art and signature from SysInfoExtended."""
        cover = ib.image("cover.jpg", "300x200")
        for key in ("AlbumArt", "AlbumArt2"):
            read = []
            for cls in ib.BACKENDS.values():
                mount = new_ipod()
                device_file(mount, "SysInfoExtended", EXTENDED.format(serial="YXX", guid=GUID, version=3,
                                                                      more=SPEC.replace("{key}", key)))
                db = cls(mount)
                db.set_cover(db.add(put(mount, rel(1)), song(1)), cover)
                db.write()
                db.close()
                self.assertEqual(gpod.database_signature(mount), "hash58")
                found = ib.read(mount, "")
                read.append([(size, {fmt: (place, len(pixels)) for fmt, (place, pixels) in sizes.items()})
                             for _dbid, size, sizes in found.pictures.values()])
            self.assertEqual(*read)
            self.assertEqual(sorted(read[0][0][1]), [1055, 1061])


class Backend(unittest.TestCase):
    def test_refused_before_writing(self):
        for model, name, text in (("MC027", "", "iPod nano 5th generation"), ("MA546", "", "shuffle"),
                                  ("MC525", "", "nano 5th generation"), ("MB029", "", "FireWire ID"),
                                  ("", "", "doesn't record which model"),
                                  ("MA146", "iPod_Control/iTunes/iTunesCDB", "newer kind of database")):
            mount = new_ipod()
            if name:
                put(mount, name)
            before = tree(mount)
            for create in (True, "memory"):
                with self.assertRaisesRegex(gpod.GpodError, text + ".*Nothing on the iPod was changed"):
                    gpod_py.IpodDB(mount, model, create)
            self.assertEqual(tree(mount), before)

    def test_preview_never_writes(self):
        mount = new_ipod()
        for create, error in (("memory", None), (False, "no music database yet")):
            if error:
                with self.assertRaisesRegex(gpod.GpodError, error):
                    gpod_py.IpodDB(mount, "MA146", create)
                continue
            db = gpod_py.IpodDB(mount, "MA146", create)
            self.assertEqual((db.tracks(), db.created, db.artwork, db.musicdirs), ([], False, True, 50))
            put(mount, rel(1))
            db.add(rel(1), song(1))
            with self.assertRaises(gpod.GpodError):
                db.write()
            os.remove(os.path.join(mount, *rel(1).split("/")))
        self.assertFalse(os.path.exists(os.path.join(mount, *gpod.ITUNESDB.split("/"))))
        db = gpod_py.IpodDB(mount, "MA146")
        db.write()
        before = tree(mount)
        for create in ("memory", False):
            db = gpod_py.IpodDB(mount, "MA146", create)
            db.set_playlists({"X": []}, [])
            db.close()
        self.assertEqual(tree(mount), before)

    def test_closed_when_it_never_opened(self):
        """Without libgpod the constructor fails before there's a database."""
        for cls in ib.BACKENDS.values():
            db = cls.__new__(cls)
            db.close()
            db.__del__()

    def test_missing_file(self):
        for cls in ib.BACKENDS.values() if ib.have_libgpod() else [gpod_py.IpodDB]:
            db = cls(new_ipod(), "MA146")
            with self.assertRaisesRegex(gpod.GpodError, r"gpod couldn't add iPod_Control/Music/F01/T001\.m4a: "):
                db.add(rel(1), song(1))
            self.assertEqual(db.tracks(), [])

    def test_which_one(self):
        def chosen(value, first="gpod", platform=""):
            env = {**os.environ, "MUSICSYNC_IPOD_BACKEND": value, "PYTHONPATH": os.pathsep.join(sys.path)}
            code = (f"import ctypes.util, sys; sys.platform = {platform!r} or sys.platform\n"
                    f"from musicsync import {first}, gpod\n"
                    "print(gpod.BACKEND, gpod.IpodDB.__module__, gpod.Device.__name__)")
            return subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True,
                                  check=True).stdout.split()
        py, lib = ["pygpod", "musicsync.gpod_py", "PyDevice"], ["libgpod", "musicsync.gpod", "LibgpodDevice"]
        self.assertEqual(chosen("pygpod"), py)
        self.assertEqual(chosen("pygpod", "gpod_py"), py)
        self.assertEqual(chosen("libgpod", "gpod_py"), lib)
        if sys.platform.startswith("linux"):
            self.assertEqual(chosen(""), lib)
        self.assertEqual(chosen("", platform="darwin"), py)


if __name__ == "__main__":
    unittest.main()
