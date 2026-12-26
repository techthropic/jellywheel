# Translations

Jellywheel's interface is written in English and translated with gettext. Each language is a `<lang>.po` file in this
folder; `jellywheel.pot` is the template with every translatable string. `install.sh` compiles the `.po` files to
`locale/<lang>/LC_MESSAGES/jellywheel.mo` (not tracked by git). The language is the one chosen in Preferences;
"Automatic" follows `LANGUAGE`, `LC_ALL`, `LC_MESSAGES` and `LANG`. The decimal separator in sizes is part of the
translation (the string with context "decimal separator"), not of the system's locale, so it's right even when that
locale isn't installed. A language shows up in Preferences only once its `.mo` is compiled.

The log (`~/.local/state/jellywheel/jellywheel.log`) is in English (except errors, which are in the interface's language), so it can be shared when reporting a problem.

Run these commands from the `jellywheel/` folder (the one with `install.sh`). They need GNU gettext
(apt/dnf: `gettext`).

## Regenerate the template

After changing any user-visible text in `jellywheel/*.py`:

```sh
xgettext --language=Python --keyword=_ --keyword=ngettext:1,2 --keyword=pgettext:1c,2 --from-code=UTF-8 \
         --add-comments=TRANSLATORS: --package-name=Jellywheel -o po/jellywheel.pot jellywheel/*.py
```

Wrap visible text in `_()` (or `ngettext()` for plurals) and use named placeholders,
`_("{n} songs").format(n=...)`: xgettext can't extract f-strings. A comment starting with `TRANSLATORS:` right
above the line is copied to the template as a note for translators.

## Update a translation

```sh
msgmerge --update --backup=none po/es.po po/jellywheel.pot
```

Then translate the new entries, review the ones marked `#, fuzzy` (and remove the mark), and check that nothing is
left. **Read every fuzzy entry**: msgmerge guesses from similar strings and often pairs a new string with an
unrelated translation (e.g. "About Jellywheel" got "Jellywheel log"); a fuzzy entry isn't used until the mark is
removed, but removing it without reading ships the wrong text. Remove obsolete entries (`#~`) with
`msgattrib --no-obsolete -o po/es.po po/es.po`.

```sh
msgfmt --check --statistics -o /dev/null po/es.po
```

## Add a language

```sh
msginit --no-translator -l fr -i po/jellywheel.pot -o po/fr.po
```

Translate `po/fr.po`, add `fr` to `po/LINGUAS`, and run `./install.sh` to compile it. To try it without
installing:

```sh
mkdir -p locale/fr/LC_MESSAGES && msgfmt -o locale/fr/LC_MESSAGES/jellywheel.mo po/fr.po
LANGUAGE=fr python3 -m jellywheel.window
```
