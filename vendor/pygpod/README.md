# pygpod (part of it)

Some modules of [pygpod](https://github.com/Bionded/pygpod) 0.2.3, by Yurii Kovrihin, a pure Python library for the
iPod's database that descends from libgpod. License: LGPL-2.1-or-later (`LICENSE`).

- Origin: `pygpod-0.2.3.tar.gz` from PyPI, SHA-256
  `61539b18820ea0161fc3bde1fc627bb1aab931695c1aa870c764b51af313a7d1`.
- Used by `../music-sync/musicsync/gpod_py.py`, which writes the iPod's database where there's no libgpod (Windows and
  macOS). It needs only Python's standard library.

## What is here

`exceptions`, `utils/{compat,encoding,timezone}`, `db/{constants,parser,artwork_parser,sortindex,transaction}`,
`hash/hash58`, `device/{models,artwork_formats}` and `model/sysinfo`. Everything else is left out: its `Database`,
the artwork manager, the command line, USB detection, tags, conversion, photos, chapters, hash72 and the tests.

## What was changed (Techthropic, 2026-12-26)

- `__init__.py` of the package and of its folders: replaced by ones that import nothing.
- `db/transaction.py`: a file in use by another process is tried again for up to 5 seconds (Windows); paths don't
  depend on `os.sep`; a journal left by an interrupted save is discarded when another program has written the database
  since. Each change is noted at the top of the file.

The other files are as in the original.

## What it touches

Nothing here uses the network, runs other programs or writes outside the iPod. Only `db/transaction.py` writes and
deletes, all inside the iPod's mount point: files ending in `.pygpod-new` next to the ones they replace,
`iPod_Control/iTunes/pygpod.journal`, and the files its caller asks to replace or delete. `utils/timezone.py` also
reads this computer's time zone data.
