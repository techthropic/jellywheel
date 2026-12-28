# SPDX-FileCopyrightText: 2026 Techthropic
# SPDX-License-Identifier: GPL-3.0-or-later
"""Podcasts and audiobooks in the app: when they sync (after the music, before the videos, and a failure there isn't a
failed sync), what the preview says, the space they take, the report for a bug, and their section in the window. Where
they come from and what goes on the player (fuentes.py, hablado.py) are stand-ins here: they have their own tests."""
import contextlib
import faulthandler
import json
import os
import tempfile
import time
import unittest
from unittest import mock

import test_primera
from entorno import TMP, core

from jellywheel import fuentes, hablado, sincro, videos

try:
    from jellywheel import window
    from gi.repository import Adw, Gdk, GLib, Gtk
    HAY_PANTALLA = Gdk.Display.get_default() is not None
except (ImportError, ValueError):      # (sin GTK 4 / libadwaita no hay ventana que probar)
    window, HAY_PANTALLA = None, False

LLAVE = "llave-que-nadie-debe-ver"
ENCENDIDO = {"hablado": True, "hablado_fuente": "abs", "podcasts_abs": ["abs:p1"]}


def pieza(programa, n, tipo="podcast", titulo=None, **mas):
    return {"id": f"{programa}:{n}", "programa": programa, "tipo": tipo, "titulo": titulo or f"Episode {n}",
            "programa_titulo": programa, "autor": "", "fecha": 1_700_000_000 - n, "seg": 600.0, "bytes": 10_000_000,
            "ext": ".mp3", "numero": n, "total": 0, "terminado": False, "clave": "k", "descripcion": "", "origen": {}, **mas}


def programa(pid, titulo, tipo="podcast", n=5, autor="Someone"):
    return {"id": pid, "tipo": tipo, "titulo": titulo, "autor": autor, "terminado": False, "origen": {},
            "piezas": [pieza(pid, i, tipo) for i in range(1, n + 1)]}


PROGRAMAS = [programa("abs:p1", "Rock & Talk"), programa("abs:p2", "Morning", n=1),
             programa("abs:l1", "A Long Book", "libro", 3)]
DE_CARPETA = [programa("dir:podcast:Local", "Local")]


def plan(**mas):
    return {"agregar": [], "reemplazar": [], "quitar": [], "iguales": [], "no_caben": [], "libera": 0, "necesita": 0,
            "libre": 0, "reserva": 0, **mas}


def hecho(**mas):
    return {"copiados": 0, "quitados": 0, "fallidos": [], "no_caben": 0, "terminados": 0, **mas}


class Orden(test_primera.Base, unittest.TestCase):
    """What a sync does with them."""
    beta = False

    def setUp(self):
        super().setUp()
        self.pasos = []
        self.registro = []
        for p in (mock.patch.object(hablado, "sincronizar", self.hablar),
                  mock.patch.object(videos, "sincronizar", self.filmar),
                  mock.patch.object(core, "registrar", self.registro.append)):
            p.start()
            self.addCleanup(p.stop)
        self.error = None

    def hablar(self, _r, _c, avance=None, log=None, detener=None, solo_plan=False):
        self.pasos.append("hablado")
        if self.error:
            raise self.error
        avance(1, 2, "Episode", 0.5)
        return plan(), hecho(copiados=2, quitados=1)

    def filmar(self, *_a, **_k):
        self.pasos.append("videos")
        return {}, {"copiados": 0, "quitados": 0, "fallidos": [], "no_caben": 0}

    def correr_una(self, **conf):
        core.cambiar(self.pid, **conf)
        self.sinc.sincronizar(self.r)
        self.terminar()

    def test_off_changes_nothing(self):
        self.correr_una()
        self.assertEqual(self.pasos, [])
        self.assertNotIn(self.pid, self.sinc.con_error)

    def test_after_the_music_and_before_the_videos(self):
        self.correr_una(**ENCENDIDO, videos=True, video_listas=["v"])
        self.assertEqual(self.pasos, ["hablado", "videos"])
        self.motor.assert_called_once()

    def test_what_was_listened_to_is_noted_before_the_music(self):
        """music-sync empties Rockbox's play log, and with it what it says about the episodes."""
        self.motor.side_effect = lambda *_a: (self.pasos.append("music"), self.motor.return_value)[1]
        with mock.patch.object(hablado, "anotar_escuchado", lambda *_a: self.pasos.append("noted")):
            self.correr_una(**ENCENDIDO)
        self.assertEqual(self.pasos, ["noted", "music", "hablado"])

    def test_not_being_able_to_note_it_doesnt_stop_the_music(self):
        with mock.patch.object(hablado, "anotar_escuchado", side_effect=OSError("damaged list")):
            self.correr_una(**ENCENDIDO)
        self.motor.assert_called_once()
        self.assertNotIn(self.pid, self.sinc.con_error)

    def test_a_failed_music_sync_leaves_them_alone(self):
        self.motor.return_value = [test_primera.sys.executable, "-c", "import sys; sys.exit(2)"]
        self.correr_una(**ENCENDIDO)
        self.assertEqual(self.pasos, [])

    def test_a_failure_is_told_and_isnt_a_failed_sync(self):
        self.error = fuentes.ErrorFuente("the server is asleep")
        self.correr_una(**ENCENDIDO, videos=True, video_listas=["v"])
        self.assertEqual(self.pasos, ["hablado", "videos"])
        self.assertNotIn(self.pid, self.sinc.con_error)
        self.assertTrue(any("the server is asleep" in t for t in self.registro))

    def test_a_missing_one_says_where_to_remove_it(self):
        self.error = hablado.ErrorHablado("one isn't there: nothing was changed in them")
        with mock.patch.object(fuentes, "leer", return_value=PROGRAMAS), \
                mock.patch.object(self.ui, "avisar") as avisar:
            self.correr_una(**{**ENCENDIDO, "podcasts_abs": ["abs:gone"]})
        texto = avisar.call_args.args[1]
        self.assertTrue(texto.endswith("press Remove next to what's missing."), texto)

    def test_the_hint_is_only_for_that(self):
        c = {**core.POR_DEFECTO, **ENCENDIDO}
        with mock.patch.object(fuentes, "leer", return_value=PROGRAMAS) as leer:
            self.assertEqual(sincro.pista_faltantes(c, fuentes.ErrorFuente("asleep")), "")
            leer.assert_not_called()
            self.assertEqual(sincro.pista_faltantes(c, hablado.ErrorHablado("full")), "")
            leer.side_effect = fuentes.ErrorFuente("asleep")
            self.assertEqual(sincro.pista_faltantes(c, hablado.ErrorHablado("full")), "")

    def test_stopping_there_leaves_the_videos_out(self):
        with mock.patch.object(hablado, "sincronizar",
                               lambda *_a, **_k: (self.sinc.detenidos.add(self.pid), (plan(), hecho()))[1]):
            self.correr_una(**ENCENDIDO, videos=True, video_listas=["v"])
        self.assertEqual(self.pasos, [])

    def test_a_new_choice_ends_the_silence(self):
        antes = sincro.eleccion(self.pid)
        core.cambiar(self.pid, episodios={"abs:p1": 5})
        self.assertNotEqual(antes, sincro.eleccion(self.pid))


class PrimeraVez(Orden, unittest.TestCase):
    """Windows and macOS: what was confirmed is what runs."""
    beta = True

    def correr_una(self, **conf):
        core.cambiar(self.pid, **conf)
        self.confirmar()
        self.sinc.sincronizar(self.r)
        self.terminar()

    def test_choosing_after_the_preview_doesnt_count(self):
        for cambio in (ENCENDIDO, {"podcasts_abs": ["abs:p2"]}, {"episodios": {"abs:p2": 9}}):
            self.confirmar()
            core.cambiar(self.pid, **cambio)
            self.assertFalse(core.gastar_confirmacion(self.pid), cambio)

    def test_neither_does_another_folder(self):
        core.cambiar(self.pid, **ENCENDIDO)
        self.confirmar()
        core.guardar_preferencias(carpeta_podcasts="/somewhere/else")
        self.addCleanup(core.guardar_preferencias, carpeta_podcasts="")
        self.assertFalse(core.gastar_confirmacion(self.pid))

    def test_what_couldnt_be_shown_waits(self):
        core.cambiar(self.pid, **ENCENDIDO)
        core.confirmar_primera(self.pid, core.huella(self.conf()), sin_hablado=True)
        self.sinc.sincronizar(self.r)
        self.terminar()
        self.motor.assert_called_once()
        self.assertEqual(self.pasos, [])
        self.sinc.sincronizar(self.r)
        self.terminar()
        self.assertEqual(self.pasos, ["hablado"])


class Avisos(unittest.TestCase):
    def test_one_period_at_most(self):
        for dado, sale in (("a", "a."), ("a.", "a."), ("a?", "a?"), ("a… ", "a…")):
            self.assertEqual(sincro.con_punto(dado), sale)

    def test_only_what_there_is(self):
        self.assertEqual(sincro.texto_hablado(1, 0), "podcasts and audiobooks: 1 copied")
        self.assertEqual(sincro.texto_hablado(0, 2), "podcasts and audiobooks: 2 taken off")
        self.assertEqual(sincro.texto_hablado(3, 1), "podcasts and audiobooks: 3 copied, 1 taken off")


class RegistroDeRockbox(unittest.TestCase):
    def test_off_unless_its_settings_say_on(self):
        base = tempfile.mkdtemp(dir=TMP)
        self.assertFalse(core.sin_registro(base))
        os.mkdir(os.path.join(base, ".rockbox"))
        self.assertTrue(core.sin_registro(base))
        cfg = os.path.join(base, ".rockbox", "config.cfg")
        for texto, sin in (("volume: -20\n", True), ("play log: off\n", True), ("# play log: on\n", True),
                           ("volume: -20\r\nplay log: on\r\n", False), ("play log: on\nplay log: off\n", True)):
            with open(cfg, "w", newline="") as f:
                f.write(texto)
            self.assertEqual(core.sin_registro(base), sin, texto)
            with open(cfg, newline="") as f:
                self.assertEqual(f.read(), texto)


class VistaPrevia(unittest.TestCase):
    R = {"id": "v1", "nombre": "iPod", "montaje": TMP}

    def test_off_says_nothing(self):
        with mock.patch.object(hablado, "sincronizar") as f:
            self.assertEqual(sincro.vista_hablado(self.R, {**core.POR_DEFECTO}), ("", True))
        f.assert_not_called()

    def test_titles_of_what_goes_and_what_comes_off(self):
        p = plan(agregar=[pieza("Rock Talk", 1, titulo="The New One")],
                 quitar=[("abs:x", {"titulo": "The Old One", "programa": "Rock Talk"})])
        with mock.patch.object(hablado, "sincronizar", return_value=(p, None)) as f:
            texto, ok = sincro.vista_hablado(self.R, {**core.POR_DEFECTO, **ENCENDIDO})
        self.assertTrue(f.call_args.kwargs["solo_plan"])
        self.assertTrue(ok)
        self.assertIn("+ Rock Talk: The New One", texto)
        self.assertIn("- Rock Talk: The Old One", texto)

    def test_an_unreadable_source_is_said(self):
        with mock.patch.object(hablado, "sincronizar", side_effect=fuentes.ErrorFuente("asleep")):
            texto, ok = sincro.vista_hablado(self.R, {**core.POR_DEFECTO, **ENCENDIDO})
        self.assertFalse(ok)
        self.assertIn("asleep", texto)


class Espacio(unittest.TestCase):
    O = {"necesita": 50, "disponible": 80, "capacidad": 100, "otros": 10, "reserva": 10}

    def test_music_first_then_spoken_then_videos(self):
        d = core.reparto(self.O, 30, 20)
        self.assertEqual((d["musica"], d["hablado"], d["videos"], d["videos_sobra"], d["libre"]), (50, 20, 10, 20, 0))
        d = core.reparto(self.O, 5, 40)
        self.assertEqual((d["hablado"], d["hablado_sobra"], d["videos"], d["videos_sobra"]), (30, 10, 0, 5))

    def test_music_that_doesnt_fit(self):
        d = core.reparto({**self.O, "necesita": 90}, 0, 5)
        self.assertEqual((d["musica"], d["musica_sobra"], d["hablado"], d["hablado_sobra"]), (80, 10, 0, 5))

    def test_measured_apart_from_other_files(self):
        base = tempfile.mkdtemp(dir=TMP)
        prof = core.profiles.new_profile("X", "plain")
        core.profiles.save(base, prof)
        r = {"id": prof.id, "nombre": "X", "ipod": False, "montaje": base}
        with mock.patch.object(core.system, "space", return_value=(10**9, 10**8, 9 * 10**8)):
            with mock.patch.object(hablado, "bytes_en", return_value=0):
                sin = core.medir(r)
            with mock.patch.object(hablado, "bytes_en", return_value=3 * 10**7):
                con = core.medir(r)
            with mock.patch.object(hablado, "bytes_en", side_effect=ValueError("damaged")):
                danado = core.medir(r)
        self.assertEqual(sin["otros"] - con["otros"], 3 * 10**7)
        self.assertEqual(con["hablado"], 3 * 10**7)
        self.assertEqual(danado["otros"], sin["otros"])

    def test_turned_off_what_stays_counts_as_other_files(self):
        r = {"id": "fijo", "ipod": False}
        core.cambiar("fijo", medida={"capacidad": 10**10, "otros": 5, "hablado": 7, "fecha": "x"})
        self.assertEqual(core.ocupacion(r, [], set())["otros"], 5)
        self.assertEqual(core.ocupacion(r, [], set(), hablado_fijo=True)["otros"], 12)


class Reporte(unittest.TestCase):
    """The key, the server, the folders and the titles never get into the report for a bug."""

    def test_nothing_personal(self):
        fuentes.guardar_abs("http://nas.example.org:13378", LLAVE)
        core.guardar_preferencias(carpeta_podcasts="/srv/zutano/Shows")
        core.cambiar("rep1", **ENCENDIDO, nombres_hablado={"abs:p1": "Secret Show"})
        self.addCleanup(fuentes.guardar_abs, "", "")
        self.addCleanup(core.guardar_preferencias, carpeta_podcasts="")
        os.makedirs(core.ESTADO_DIR, exist_ok=True)
        with open(core.REGISTRO, "w", encoding="utf-8") as f:
            f.write("".join(f"2026-01-02 10:00:00 iPod: {t}\n" for t in (
                "spoken: 3 to copy, 1 to remove",
                "spoken: not synced: http://nas.example.org:13378/api/me timed out",
                "spoken: not synced: nas.example.org:13378 said no to Bearer abc.def-123",
                f"couldn't read Secret Show with {LLAVE}",
                "couldn't open other.example.net:8080?token=zzz999",
                "couldn't read /srv/zutano/Shows/Secret Show/1.mp3: gone",
                "couldn't resolve nas.example.org")))
        self.addCleanup(os.remove, core.REGISTRO)
        rep = {"id": "rep1", "nombre": "iPod", "ipod": True, "conectado": False, "montaje": "", "volumen": None}
        with mock.patch.object(core, "reproductores", return_value=[rep]):
            texto = core.diagnostico()
        for dato in (LLAVE, "example", "13378", "abc.def", "zzz999", "Secret", "zutano", "Shows"):
            self.assertNotIn(dato, texto)
        for util in ("spoken: 3 to copy", "timed out", "Audiobookshelf: set", "podcast folder: set",
                     "audiobook folder: not set", "spoken from Audiobookshelf"):
            self.assertIn(util, texto)
        self.assertNotIn(LLAVE, core.leer_texto(core.PREFERENCIAS))


class Nombres(unittest.TestCase):
    def test_a_missing_one_keeps_its_name(self):
        core.cambiar("n1", podcasts_abs=["a", "b"])
        core.recordar_hablado("n1", ["podcasts_abs"], [{"id": "a", "titulo": "A"}, {"id": "b", "titulo": "B"}])
        core.recordar_hablado("n1", ["podcasts_abs"], [{"id": "a", "titulo": "A2"}])
        self.assertEqual(core.cargar_conf()["n1"][core.NOMBRES_HABLADO], {"a": "A2", "b": "B"})
        core.cambiar("n1", podcasts_abs=["a"])
        core.recordar_hablado("n1", ["podcasts_abs"], [])
        self.assertEqual(core.cargar_conf()["n1"][core.NOMBRES_HABLADO], {"a": "A2"})


def todos(w):
    yield w
    h = w.get_first_child()
    while h is not None:
        yield from todos(h)
        h = h.get_next_sibling()


@unittest.skipUnless(HAY_PANTALLA, "no display, or no GTK 4 / libadwaita")
class Seccion(unittest.TestCase):
    """The section, in the real window (it needs a display: xvfb-run)."""

    @classmethod
    def setUpClass(cls):
        Adw.init()
        cls.app = Adw.Application(application_id="org.example.JellywheelTest", flags=window.Gio.ApplicationFlags.NON_UNIQUE)
        cls.app.register(None)

    def setUp(self):
        self.pid = "w-" + os.path.basename(tempfile.mkdtemp(dir=TMP))
        self.r = {"id": self.pid, "nombre": "Player", "ipod": False, "conectado": False, "montaje": "", "volumen": None,
                  "perfil": None, "tamano_disco": 10**10}
        self.lecturas, self.leer, self.abs = [], {"abs": PROGRAMAS, "carpeta": DE_CARPETA}, {"url": "u", "token": "t"}
        self.carpetas = {"podcast": "/x", "libro": ""}
        core.settings.set_jellyfin("http://jellyfin.example", "", "u", "k")
        for p in (mock.patch.object(core, "reproductores", lambda: [self.r]),
                  mock.patch.object(core, "listas_jellyfin", lambda con_tamano=True: [
                      {"id": "l1", "nombre": "L", "canciones": 0, "segundos": 0, "items": {}}]),
                  mock.patch.object(videos, "datos_jellyfin", lambda: None),
                  mock.patch.object(core, "medir", lambda r: None),
                  mock.patch.object(fuentes, "conf_abs", lambda: self.abs),
                  mock.patch.object(fuentes, "carpetas", lambda: self.carpetas),
                  mock.patch.object(fuentes, "leer", self.leer_fuente)):
            p.start()
            self.addCleanup(p.stop)

    def leer_fuente(self, fuente, tipos=("podcast", "libro"), detener=None):
        self.lecturas.append(fuente)
        que = self.leer.get((fuente, *tipos), self.leer.get(fuente))
        if isinstance(que, Exception):
            raise que
        return [p for p in que if p["tipo"] in tipos]

    def abrir(self, **conf):
        core.cambiar(self.pid, configurado=True, listas=["l1"], **conf)
        v = window.Ventana(self.app)
        self.addCleanup(v.destroy)
        self.esperar(lambda: v.actual is not None and not v.leyendo_hablado and not v.por_armar)
        return v

    def esperar(self, cond, t=10):
        fin = time.monotonic() + t
        while not cond():
            self.assertLess(time.monotonic(), fin)
            faulthandler.dump_traceback_later(5)      # (si una sola vuelta se queda detenida, dice dónde)
            GLib.MainContext.default().iteration(False)
            faulthandler.cancel_dump_traceback_later()
            time.sleep(0.002)
        for _i in range(20):
            GLib.MainContext.default().iteration(False)

    def filas(self, v):
        return [w.get_title() for w in todos(v.grupo_hablado) if isinstance(w, Adw.PreferencesRow)]

    def conf(self):
        return core.conf_de(core.cargar_conf(), self.pid)

    def test_off_by_default_reads_nothing(self):
        v = self.abrir()
        self.assertEqual(self.filas(v), ["Copy Podcasts and Audiobooks"])
        self.assertEqual(self.lecturas, [])
        self.assertFalse(self.conf().get("hablado"))

    def test_in_both_ways_of_choosing_music(self):
        v = self.abrir(modo="carpetas", **ENCENDIDO)
        self.assertIn("Rock &amp; Talk", self.filas(v))

    def test_checking_one_and_its_number(self):
        v = self.abrir(hablado=True)
        fila, num = v.filas_hablado["abs:p1"]
        self.assertIsNone(num)
        self.assertIn("would add 3", fila.get_subtitle())
        fila.get_activatable_widget().set_active(True)
        num = v.filas_hablado["abs:p1"][1]
        self.assertIn("3 go on the player", fila.get_subtitle())
        self.assertEqual(self.conf()["podcasts_abs"], ["abs:p1"])
        self.assertTrue(num.get_visible())
        self.assertEqual(num.get_value_as_int(), 3)
        self.assertEqual(self.conf()[core.NOMBRES_HABLADO], {"abs:p1": "Rock & Talk"})
        antes = v.resumen.get_label()
        num.set_value(5)
        self.assertEqual(self.conf()["episodios"], {"abs:p1": 5})
        self.assertNotEqual(antes, v.resumen.get_label())
        self.assertIs(v.filas_hablado["abs:p1"][0], fila)          # (changed in place, not drawn again)
        self.assertIsNone(v.filas_hablado["abs:l1"][1])
        fila.get_activatable_widget().set_active(False)
        self.assertEqual(self.conf()["podcasts_abs"], [])
        self.assertFalse(num.get_visible())
        self.assertIn("would add ≈", fila.get_subtitle())          # (all 5 of 5)

    def test_a_folder_has_no_audiobookshelf_options(self):
        v = self.abrir(hablado=True, hablado_fuente="carpeta")
        self.assertEqual(self.lecturas, ["carpeta"])
        self.assertIsNone(v.filas_hablado["dir:podcast:Local"][1])
        self.assertFalse([w for w in todos(v.grupo_hablado) if isinstance(w, Gtk.SpinButton)])

    def test_with_only_a_folder_that_is_the_source(self):
        self.abs = None
        v = self.abrir()
        next(w for w in todos(v.grupo_hablado) if isinstance(w, Adw.SwitchRow)).set_active(True)
        self.esperar(lambda: self.lecturas and not v.leyendo_hablado)
        self.assertEqual((self.lecturas, self.conf()["hablado_fuente"]), (["carpeta"], "carpeta"))

    def test_nothing_set_up(self):
        self.abs, self.carpetas = None, {"podcast": "", "libro": ""}
        v = self.abrir(hablado=True)
        self.assertEqual(self.filas(v), ["Copy Podcasts and Audiobooks", "Nothing Set Up Yet"])
        self.assertEqual(self.lecturas, [])

    def test_a_failure_shows_there_and_the_music_stays(self):
        self.leer["abs"] = fuentes.ErrorFuente("asleep")
        v = self.abrir(**ENCENDIDO)
        self.assertIn("Couldn&apos;t Read Audiobookshelf", self.filas(v))
        self.assertIn("l1", v.casillas)
        self.leer["abs"] = PROGRAMAS
        v.releer_hablado(window.lectura_hablada("abs", "podcast"))
        self.esperar(lambda: v.programas)
        self.assertIn("Rock &amp; Talk", self.filas(v))

    def test_one_folder_failing_leaves_the_other(self):
        self.carpetas["libro"] = "/y"
        self.leer["carpeta", "libro"] = fuentes.ErrorFuente("no disk")
        v = self.abrir(hablado=True, hablado_fuente="carpeta", podcasts_carpeta=["dir:podcast:Local"])
        filas = self.filas(v)
        self.assertIn("Local", filas)
        self.assertIn("Couldn&apos;t Read the Folder", filas)
        self.assertEqual(v.hablado_elegido(self.r, self.conf())[0], 5)

    def test_no_audiobooks_in_audiobookshelf_isnt_an_error(self):
        self.leer["abs"] = PROGRAMAS[:2]
        v = self.abrir(**ENCENDIDO)
        filas = self.filas(v)
        self.assertIn("Rock &amp; Talk", filas)
        self.assertIn("No Audiobooks Here Yet", filas)
        self.assertEqual(v.error_hablado, {})

    def test_a_missing_one_is_said_and_can_be_removed(self):
        v = self.abrir(**{**ENCENDIDO, "podcasts_abs": ["abs:gone", "abs:p1"]}, nombres_hablado={"abs:gone": "Old Show"})
        self.assertIn("“Old Show” Isn&apos;t There", self.filas(v))
        v.present()
        f = next(w for w in todos(v.grupo_hablado) if isinstance(w, Adw.ActionRow) and "Old Show" in w.get_title())
        otra = v.filas_hablado["abs:p1"][0]
        next(w for w in todos(f) if isinstance(w, Gtk.Button)).emit("clicked")
        self.assertEqual(self.conf()["podcasts_abs"], ["abs:p1"])
        self.esperar(lambda: "“Old Show” Isn&apos;t There" not in self.filas(v))
        self.assertIs(v.filas_hablado["abs:p1"][0], otra)
        foco = v.get_focus()
        self.assertTrue(foco is otra or foco is not None and foco.is_ancestor(otra), foco)

    def cambiar_a(self, v, fuente, responder=None):
        """Chooses the other source; returns what it asked, or None."""
        preguntas = []

        def confirmar(_titulo, cuerpo, _boton, si, si_no=lambda: None):
            preguntas.append(cuerpo)
            (si if responder else si_no)()
        titulo = "Audiobookshelf" if fuente == "abs" else "Folder on This Computer"
        with mock.patch.object(v, "confirmar", confirmar):
            next(w for w in todos(v.grupo_hablado) if isinstance(w, Adw.ActionRow) and w.get_title() == titulo
                 ).get_activatable_widget().set_active(True)
            self.esperar(lambda: not v.leyendo_hablado and not v.por_armar)
        return preguntas[0] if preguntas else None

    def test_changing_the_source_with_nothing_chosen_doesnt_ask(self):
        v = self.abrir(hablado=True)
        self.assertIsNone(self.cambiar_a(v, "carpeta"))
        self.assertEqual(self.conf()["hablado_fuente"], "carpeta")

    def test_changing_the_source_asks(self):
        v = self.abrir(**ENCENDIDO)
        self.assertIn("until you choose something there", self.cambiar_a(v, "carpeta", False))
        self.assertEqual(self.conf()["hablado_fuente"], "abs")
        self.assertIn("Rock &amp; Talk", self.filas(v))
        self.assertIn("until you choose", self.cambiar_a(v, "carpeta", True))
        self.assertEqual((self.conf()["hablado_fuente"], self.conf()["podcasts_abs"]), ("carpeta", ["abs:p1"]))
        v.filas_hablado["dir:podcast:Local"][0].get_activatable_widget().set_active(True)
        self.assertIn("already chosen there", self.cambiar_a(v, "abs", True))

    def test_what_is_already_copied_also_asks(self):
        v = self.abrir(hablado=True)
        v.medida = {**(v.medida or {}), "hablado": 5}
        self.assertTrue(self.cambiar_a(v, "carpeta", False))

    def test_rockbox_without_its_play_log(self):
        self.r.update(conectado=True, montaje=TMP)
        v = self.abrir(**ENCENDIDO)
        aviso = "ProkBox5g or Rockbox Isn&apos;t Noting What You Hear"
        self.assertNotIn(aviso, self.filas(v))
        v.medida = {**(v.medida or {}), "sin_registro": True}
        v.refrescar_hablado()
        self.assertIn(aviso, self.filas(v))
        self.assertNotIn("Apple", v.fila_sin_registro().get_subtitle())
        self.r["ipod"] = v.actual["ipod"] = True
        self.assertIn("Apple", v.fila_sin_registro().get_subtitle())

    def test_after_a_sync_they_are_read_again(self):
        v = self.abrir(**ENCENDIDO)
        self.leer["abs"] = [programa("abs:p1", "Rock & Talk", n=2), *PROGRAMAS[1:]]
        v.recargar_reproductores(sincronizado=True)
        self.esperar(lambda: len(self.lecturas) == 2 and not v.leyendo_hablado and not v.por_armar)
        self.assertIn("2 episodes", v.filas_hablado["abs:p1"][0].get_subtitle())

    def test_hundreds_are_built_a_few_at_a_time(self):
        self.leer["abs"] = [programa(f"abs:n{i}", f"Show {i}", n=2) for i in range(400)]
        v = self.abrir(hablado=True)
        self.assertEqual(len(v.filas_hablado), 400)
        self.assertEqual([t for t in self.filas(v) if t.startswith("Show ")], [f"Show {i}" for i in range(400)])
        t = time.monotonic()
        v.refrescar_hablado()
        self.assertLess(time.monotonic() - t, 1)
        self.assertTrue(v.por_armar)
        v.refrescar_hablado()                    # (the first round is dropped, not added twice)
        self.esperar(lambda: not v.por_armar)
        self.assertEqual(len([t for t in self.filas(v) if t.startswith("Show ")]), 400)

    def test_the_key_isnt_shown_nor_kept_with_the_preferences(self):
        with mock.patch.object(fuentes, "conf_abs", lambda: {"url": "http://abs.example", "token": LLAVE}), \
                mock.patch.object(fuentes, "guardar_abs") as guardar:
            v = self.abrir()
            p = window.Preferencias(v, lambda: None)
            self.addCleanup(p.destroy)
            self.assertEqual(p.abs_llave.get_text(), "")
            p.carpeta = TMP
            p.abs_url.set_text("http://other.example")
            p.poner_hablada("libro", "/books")
            p.guardar(None)
            guardar.assert_called_once_with("http://other.example", LLAVE)
        prefs = core.preferencias()
        self.addCleanup(core.guardar_preferencias, carpeta_audiolibros="", carpeta_podcasts="")
        self.assertEqual(prefs["carpeta_audiolibros"], "/books")
        self.assertNotIn(LLAVE, json.dumps(prefs))
        with contextlib.suppress(FileNotFoundError):
            self.assertNotIn(LLAVE, core.leer_texto(core.REGISTRO))


if __name__ == "__main__":
    unittest.main()
