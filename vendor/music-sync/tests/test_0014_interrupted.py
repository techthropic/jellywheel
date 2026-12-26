# SPDX-FileCopyrightText: 2026 Techthropic
# SPDX-License-Identifier: GPL-3.0-or-later
"""0014: a save by gpod_py that fails or is cut off, at any step, leaves the
iPod with the old database or the new one, whole; and files another program
has open for a moment (Windows) are waited for.

Run with music-sync on PYTHONPATH:
    PYTHONPATH=.. python3 -m unittest -v test_0014_interrupted"""

import os
import shutil
import unittest
from unittest import mock

import ipod_backends as ib
from ipod_backends import gpod, gpod_py, image, new_ipod, put, rel, song

from pygpod.db import transaction

ITUNES = ("iPod_Control", "iTunes")


class Cut(BaseException):
    """The computer went off."""


def titles(mount, cls=gpod_py.IpodDB, create=False):
    """What's on the iPod: {title: its pictures' pixels}."""
    db = cls(mount, "MA146", create)
    pictures = ib.pictures(mount)
    out = {tr.title: {f: p for f, (_at, p) in pictures[tr.t.mhii_link][2].items()} if tr.t.mhii_link else None
           for tr in db.tracks()}
    db.close()
    return out


@unittest.skipUnless(shutil.which("ffmpeg"), "needs ffmpeg")
class Interrupted(unittest.TestCase):
    def setUp(self):
        self.a, self.b = image("a.jpg", "300x300"), image("b.jpg", "300x200", "smptebars")
        self.start = new_ipod("start")
        db = gpod_py.IpodDB(self.start, "MA146")
        for n in range(4):
            db.set_cover(db.add(put(self.start, rel(n)), song(n)), self.a)
        db.write()
        self.old = titles(self.start)
        self.done = self.copy()
        self.change(self.done)
        self.new = titles(self.done)
        self.assertNotEqual(self.old, self.new)

    def copy(self):
        mount = new_ipod()
        shutil.copytree(self.start, mount, dirs_exist_ok=True)
        with open(os.path.join(mount, *ITUNES, "Play Counts"), "wb") as f:
            f.write(b"mhdp" + (0x60).to_bytes(4, "little") + (0x1C).to_bytes(4, "little") + bytes(0x54))
        return mount

    def change(self, mount):
        db = gpod_py.IpodDB(mount, "MA146")
        db.remove(db.get(rel(0)))
        db.set_cover(db.get(rel(1)), self.b)
        db.set_cover(db.add(put(mount, rel(9)), song(9)), self.b)
        db.write()

    def test_cut_at_every_step(self):
        """Power off at any moment of a save: the iPod as it is right before
        each write to disk, rename, delete and truncate, opened again."""
        mount, moments = self.copy(), []

        def watch(name):
            real = getattr(os, name)

            def step(*args, **more):
                with mock.patch.multiple(os, **real_ones):   # (copying isn't part of the save)
                    moments.append((name, new_ipod("moment")))
                    shutil.copytree(mount, moments[-1][1], dirs_exist_ok=True)
                return real(*args, **more)
            return step
        names = ("fsync", "replace", "unlink", "remove", "truncate")
        real_ones = {name: getattr(os, name) for name in names}
        with mock.patch.multiple(os, **{name: watch(name) for name in names}):
            self.change(mount)
        self.assertGreater(len(moments), 8 if os.name == "nt" else 12)   # (Windows can't fsync a folder)
        self.assertGreaterEqual({name for name, _m in moments}, {"fsync", "replace", "unlink"})
        seen = []
        for n, (name, moment) in enumerate(moments):
            for cls in ib.BACKENDS.values() if ib.have_libgpod() else [gpod_py.IpodDB]:
                after = new_ipod()
                shutil.copytree(moment, after, dirs_exist_ok=True)
                found = titles(after, cls, create=True)   # (opened to write: it finishes the save, or undoes it)
                self.assertIn(found, (self.old, self.new), (n, name, cls))
                seen.append(found == self.new)
            self.assertFalse(transaction.leftover_files(after), (n, name))
            self.assertFalse(transaction.interrupted_commit(after), (n, name))
        self.assertEqual(seen, sorted(seen))   # (the old one up to some moment, the new one from there on)
        self.assertEqual(set(seen), {False, True})

    def test_error_leaves_it_as_it_was(self):
        """The iPod filled up, or a file can't be written."""
        for what in ("stage_bytes", "_write_journal"):
            mount = self.copy()
            before = ib.ithmb_sizes(mount)
            with mock.patch.object(transaction.Transaction, what, side_effect=OSError(28, "No space left")):
                with self.assertRaisesRegex(gpod.GpodError, "Couldn't save the iPod's music database .*No space"):
                    self.change(mount)
            self.assertEqual(titles(mount), self.old)
            self.assertEqual(ib.ithmb_sizes(mount), before)
            self.assertTrue(os.path.exists(os.path.join(mount, *ITUNES, "Play Counts")))
            self.change(mount)
            self.assertEqual(titles(mount), self.new)

    def test_another_program_saved_since(self):
        """A save cut off after its commit isn't put over a newer database."""
        mount = self.copy()
        with mock.patch.object(transaction, "_apply_journal", side_effect=Cut):
            with self.assertRaises(Cut):
                self.change(mount)
        self.assertTrue(transaction.interrupted_commit(mount))
        shutil.copyfile(os.path.join(self.done, *ITUNES, "iTunesDB"), os.path.join(mount, *ITUNES, "iTunesDB"))
        path = os.path.join(mount, *ITUNES, "iTunesDB")
        with open(path, "r+b") as f:   # (another id: neither the old one nor the one being saved)
            f.seek(0x18)
            f.write(b"another!")
        with open(path, "rb") as f:
            data = f.read()
        gpod.finish_interrupted_save(mount)
        with open(path, "rb") as f:
            self.assertEqual(f.read(), data)
        self.assertFalse(transaction.interrupted_commit(mount))
        self.assertFalse(transaction.leftover_files(mount))

    def test_check_doesnt_finish_it(self):
        """Reading only reads, also with a save half done."""
        mount = self.copy()
        with mock.patch.object(transaction, "_apply_journal", side_effect=Cut):
            with self.assertRaises(Cut):
                self.change(mount)
        self.assertEqual(titles(mount), self.old)
        self.assertTrue(transaction.interrupted_commit(mount))

    def test_waits_for_files_in_use(self):
        """Windows: an antivirus has the file open for a moment."""
        calls = []

        def busy(value):
            calls.append(value)
            if len(calls) < 4:
                raise PermissionError(13, "in use")
            return value
        with mock.patch.object(transaction.os, "name", "nt"), mock.patch.object(transaction.time, "sleep"):
            self.assertEqual(transaction.retry(busy, 7), 7)
        self.assertEqual(len(calls), 4)
        with mock.patch.object(transaction.os, "name", "nt"), mock.patch.object(transaction, "RETRY_SECONDS", 0.2):
            with self.assertRaises(PermissionError):
                transaction.retry(mock.Mock(side_effect=PermissionError))
        once = mock.Mock(side_effect=PermissionError)   # (elsewhere it isn't for a moment)
        if os.name != "nt":
            with self.assertRaises(PermissionError):
                transaction.retry(once)
            self.assertEqual(once.call_count, 1)

    def test_journal_paths(self):
        """The journal is the same whatever the system's separator is, and
        nothing in it reaches outside the iPod."""
        mount = self.copy()
        change = transaction.Transaction(mount)
        self.assertEqual(change._rel(os.path.join(mount, *ITUNES, "iTunesDB")), "iPod_Control/iTunes/iTunesDB")
        for bad in ("../x", "a/../../x", "a\\..\\..\\x", "/etc/passwd"):
            with self.assertRaises(transaction.TransactionError):
                transaction._resolve(mount, bad)


if __name__ == "__main__":
    unittest.main()
