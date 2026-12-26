# Contributing

Thank you. This is a personal project, so answers may take a while. English and Spanish are both fine.

## The most useful thing: tell us what happened

Most combinations of system and iPod haven't been tried by anyone. A
[short report](https://github.com/techthropic/jellywheel/issues/new/choose) saying that it worked is as useful as one saying
that it didn't. Read the log before attaching it: it can have names of songs and folders, and your server's address.

## Changing the code

1. For anything big, open an issue first, so nobody works for nothing.
2. Keep each pull request to one thing, and say how you tested it and on what: system, player, or only the automated tests.
3. Run the tests. They need no iPod and don't touch your settings:

   ```bash
   python3 -m unittest discover -s tests
   cd vendor/music-sync/tests
   for t in test_*.py; do PYTHONPATH=.. python3 -m unittest "${t%.py}"; done
   ```

   They need `ffmpeg` and what Jellywheel itself needs. The ones that compare with `libgpod` are skipped without it.

4. If you change what gets copied or removed, add a test for the case where a mistake would empty the player.
5. If you change `vendor/music-sync`, describe it in [CHANGES.md](vendor/music-sync/CHANGES.md). Problems with our copy are
   ours: please don't report them to its author.
6. If you change a document that exists in both languages, change both, or say that one is missing.

[AGENTS.md](AGENTS.md) has a map of the code, which is useful for people too. The code's names and comments are in Spanish;
yours can be in English.

## Translating

See [po/README.md](po/README.md).

## License

What you contribute is published under the [GPL-3.0-or-later](LICENSE), like the rest. Inside `vendor/`, each part keeps its
own license.
