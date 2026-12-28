# SPDX-FileCopyrightText: 2026 Techthropic
# SPDX-License-Identifier: GPL-3.0-or-later
"""Podcasts and audiobooks on a player (jellywheel/hablado.py): what is chosen, what was listened to, what goes in and out,
and that whatever cuts it off, the next sync puts everything right. The source is a stand-in; the players are temporary
folders, the iPods with a real database (libgpod's and gpod_py's), and the music of the later syncs is synced for real."""
import contextlib
import copy
import json
import os
import shutil
import struct
import subprocess
import tempfile
import types
import unittest
from unittest import mock

from entorno import HAY_MUSIC_SYNC, TMP, core  # noqa: F401
from jellywheel import fuentes, hablado, videos

HAY_FFMPEG = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None
AUDIO = tempfile.mkdtemp(dir=TMP, prefix="audio-")
DIA = 86400
RESERVA = 1 << 20


def ffmpeg(*args):
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", *args], check=True)


def audio(nombre):
    """Un audio inventado de 2 segundos, con capítulos y carátula, en el formato de la extensión."""
    ruta = os.path.join(AUDIO, nombre)
    if not os.path.exists(ruta):
        caps, dibujo = os.path.join(AUDIO, "caps.txt"), os.path.join(AUDIO, "dibujo.jpg")
        if not os.path.exists(caps):
            with open(caps, "w", encoding="utf-8") as f:
                f.write(";FFMETADATA1\ntitle=Otro\nalbum=Otro\ngenre=News\ndisc=7\n"
                        "[CHAPTER]\nTIMEBASE=1/1000\nSTART=0\nEND=1000\ntitle=Uno\n"
                        "[CHAPTER]\nTIMEBASE=1/1000\nSTART=1000\nEND=2000\ntitle=Dos\n")
            ffmpeg("-f", "lavfi", "-i", "testsrc2=size=300x300", "-frames:v", "1", "-pix_fmt", "yuvj420p", dibujo)
        con_dibujo = nombre.endswith((".mp3", ".m4a", ".m4b"))
        ffmpeg("-f", "lavfi", "-i", "sine=duration=2", "-i", caps, *(["-i", dibujo] if con_dibujo else []), "-map", "0:a",
               *(["-map", "2:v", "-c:v", "copy", "-disposition:v:0", "attached_pic"] if con_dibujo else []),
               "-map_metadata", "1", "-map_chapters", "1",
               *(["-f", "ipod"] if nombre.endswith((".m4a", ".m4b")) else []), ruta)
    return ruta


def sondear(ruta):
    return json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_chapters", "-show_streams", "-show_format", "-of",
                                      "json", ruta], capture_output=True, text=True, check=True).stdout)


def huella_audio(ruta):
    return subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", ruta, "-map", "0:a:0", "-c", "copy", "-f", "md5",
                           "-"], capture_output=True, text=True, check=True).stdout


def programa(pid, tipo="podcast", n=5, ext=".mp3", fuente="abs"):
    """Un programa de n piezas; las de un podcast, la más nueva primero (e5, e4…)."""
    libro = tipo == "libro"
    titulo, piezas = f"{'Libro' if libro else 'Podcast'} {pid} ñ", []
    for k in range(1, n + 1):
        iid = f"{fuente}:{pid}:{k if libro else f'e{k}'}"
        piezas.append({"id": iid, "programa": f"{fuente}:{pid}", "tipo": tipo, "titulo": f"{'Parte' if libro else 'Ep'} {k}",
                       "programa_titulo": titulo, "autor": "Alguien", "fecha": 0 if libro else 1_700_000_000 + k * DIA,
                       "seg": 2.0, "bytes": 30_000, "ext": ext, "numero": k, "total": n, "terminado": False,
                       "clave": "c1", "descripcion": "Algo", "origen": {}})
    return {"id": f"{fuente}:{pid}", "tipo": tipo, "titulo": titulo, "autor": "Alguien", "terminado": False, "origen": {},
            "piezas": piezas if libro else piezas[::-1]}


def conf(podcasts=(), libros=(), fuente="abs", **mas):
    sufijo = "abs" if fuente == "abs" else "carpeta"
    return {"hablado": True, "hablado_fuente": "abs" if fuente == "abs" else "carpeta", f"podcasts_{sufijo}": [f"{fuente}:{i}" for i in podcasts],
            f"libros_{sufijo}": [f"{fuente}:{i}" for i in libros], **mas}


class Fuente:
    """El papel de fuentes.py: programas en memoria."""

    def __init__(self, *programas):
        self.programas, self.marcados, self.error, self.sin_marcar = list(programas), [], None, False
        self.pedidos, self.fallan, self.configurado = [], set(), True

    def leer(self, _fuente, tipos=("podcast", "libro"), detener=None):
        self.pedidos.append(tipos)
        self.detener = detener
        if self.error:
            raise self.error
        return copy.deepcopy([p for p in self.programas if p["tipo"] in tipos])

    def abrir(self, pieza, destino, avance=None, detener=None):
        if pieza["id"] in self.fallan or (detener and detener()):
            raise fuentes.ErrorFuente("no")
        shutil.copyfile(audio("a" + pieza["ext"]), destino)
        if avance:
            avance(1.0)

    def portada(self, _programa, destino):
        shutil.copyfile(os.path.join(AUDIO, "dibujo.jpg"), destino)
        return True

    def marcar_terminados(self, ids):
        self.marcados.append(sorted(ids))
        if self.sin_marcar:
            return set()
        self.terminar(ids)
        return set(ids)

    def terminar(self, ids, si=True):
        for p in self.programas:
            if p["id"] in ids:
                p["terminado"] = si
            for x in p["piezas"]:
                if x["id"] in ids:
                    x["terminado"] = si

    def pieza(self, iid):
        return next(x for p in self.programas for x in p["piezas"] if x["id"] == iid)


class Seleccion(unittest.TestCase):
    def ids(self, c, *programas, **mas):
        return [i.split(":", 1)[1] for i in hablado.seleccion(c, programas, **mas)]

    def test_los_mas_recientes_sin_terminar(self):
        p = programa("p")
        self.assertEqual(self.ids(conf("p"), p), ["p:e5", "p:e4", "p:e3"])
        self.assertEqual(self.ids(conf("p", episodios={"abs:p": 1}), p), ["p:e5"])
        p["piezas"][0]["terminado"] = True
        self.assertEqual(self.ids(conf("p"), p, terminados={"abs:p:e4"}), ["p:e3", "p:e2", "p:e1"])

    def test_uno_empezado_no_sale_por_uno_nuevo(self):
        self.assertEqual(self.ids(conf("p"), programa("p"), empezados={"abs:p:e1"}), ["p:e5", "p:e4", "p:e3", "p:e1"])
        self.assertEqual(self.ids(conf("p"), programa("p"), empezados={"abs:p:e1"}, terminados={"abs:p:e1"}),
                         ["p:e5", "p:e4", "p:e3"])

    def test_un_libro_va_entero_y_despues(self):
        b = programa("b", "libro", 2)
        self.assertEqual(self.ids(conf("p", "b"), b, programa("p", n=1)), ["p:e1", "b:1", "b:2"])
        self.assertEqual(self.ids(conf(libros="b"), b, terminados={"abs:b"}), [])
        self.assertEqual(self.ids(conf(libros="b"), {**b, "terminado": True}), [])

    def test_de_una_carpeta_va_todo(self):
        p = programa("p", fuente="dir")
        self.assertEqual(len(self.ids(conf("p", fuente="dir"), p, terminados={"dir:p:e5"})), 5)

    def test_apagado(self):
        self.assertFalse(hablado.activo({}))
        self.assertEqual(hablado.seleccion({**conf("p"), "hablado": False}, [programa("p")]), {})
        self.assertTrue(hablado.activo({"hablado": True}))          # (lo desmarcado tiene que salir)

    def test_faltantes(self):
        self.assertEqual(hablado.faltantes(conf("px"), [programa("p")]), ["abs:x"])


class Base(unittest.TestCase):
    """Un reproductor de mentira y la fuente de mentira."""
    ipod = False
    MOTOR = None

    def setUp(self):
        self.montaje = tempfile.mkdtemp(dir=TMP, prefix="rep-")
        self.log = []
        for p in (mock.patch.object(core.system, "flush_to_disk"), mock.patch.object(os, "fsync")):   # (lentos)
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(shutil.rmtree, self.montaje, ignore_errors=True)
        prof = core.profiles.new_profile("Prueba", "ipod" if self.ipod else "plain")
        prof.reserve_mb, prof.keep_lossy = RESERVA >> 20, True
        if self.ipod:
            prof.ipod_model = "MA146"
        core.profiles.save(self.montaje, prof)
        self.r = {"id": core.profiles.load(self.montaje).id, "nombre": "Prueba", "montaje": self.montaje, "ipod": self.ipod}
        if self.ipod:
            db = core.gpod.IpodDB(self.montaje, "MA146")
            db.write()
            db.close()
        self.poner_fuente(programa("p"), programa("b", "libro", 3))

    def poner_fuente(self, *programas):
        self.f = Fuente(*programas)
        self.f.conf_abs = lambda: {"url": "http://x", "token": "x"} if self.f.configurado else None
        for n in ("leer", "abrir", "portada", "marcar_terminados", "conf_abs"):
            p = mock.patch.object(fuentes, n, getattr(self.f, n))
            p.start()
            self.addCleanup(p.stop)

    def sincronizar(self, c, **mas):
        return hablado.sincronizar(self.r, c, log=self.log.append, **mas)

    def manifiesto(self):
        return hablado.leer_manifiesto(self.montaje)

    def ids(self):
        return sorted(i.split(":", 1)[1] for i in self.manifiesto()["piezas"])

    def ruta(self, iid):
        return self.manifiesto()["piezas"][iid]["ruta"]

    def en_disco(self, rel):
        return os.path.join(self.montaje, *rel.split("/"))

    def archivos(self, *carpetas):
        return sorted(os.path.relpath(os.path.join(d, n), self.montaje).replace(os.sep, "/")
                      for c in carpetas or ("Podcasts", "Audiobooks", "iPod_Control/Music")
                      for d, _s, ns in os.walk(self.en_disco(c)) for n in ns)

    def foto(self):
        """Todo lo que hay en el reproductor, byte por byte."""
        out = {}
        for rel in self.archivos("."):
            with open(self.en_disco(rel), "rb") as f:
                out[rel] = f.read()
        return out

    def rockbox(self, *lineas):
        """El registro: (ruta, fracción oída) de un audio de 1000 s."""
        os.makedirs(self.en_disco(".rockbox"), exist_ok=True)
        with open(self.en_disco(".rockbox/playback.log"), "a", encoding="utf-8") as f:
            f.writelines(f"1000:{int(fr * 1e6)}:1000000:/<HDD0>/{ruta}\n" for ruta, fr in lineas)

    def cuadra(self):
        """El manifiesto y el disco dicen lo mismo, y no queda nada a medias."""
        m = self.manifiesto()
        self.assertEqual((m["entrando"], m["saliendo"]), ({}, []))
        self.assertEqual(sorted(e["ruta"] for e in m["piezas"].values()), self.archivos())


@unittest.skipUnless(HAY_FFMPEG and HAY_MUSIC_SYNC, "needs ffmpeg and music-sync")
class EnCarpetas(Base):
    def test_nombres_y_etiquetas(self):
        plan, hecho = self.sincronizar(conf("p", "b"))
        self.assertEqual((hecho["copiados"], hecho["fallidos"], len(plan["agregar"])), (6, [], 6), self.log)
        self.cuadra()
        self.assertEqual(self.archivos(), [
            "Audiobooks/Libro b ñ/01 - Parte 1.mp3", "Audiobooks/Libro b ñ/02 - Parte 2.mp3",
            "Audiobooks/Libro b ñ/03 - Parte 3.mp3", "Podcasts/Podcast p ñ/2023-11-17 - Ep 3.mp3",
            "Podcasts/Podcast p ñ/2023-11-18 - Ep 4.mp3", "Podcasts/Podcast p ñ/2023-11-19 - Ep 5.mp3"])
        d = sondear(self.en_disco("Audiobooks/Libro b ñ/02 - Parte 2.mp3"))["format"]["tags"]
        self.assertEqual([d.get(k) for k in ("genre", "album", "title", "track", "artist", "disc")],
                         ["Audiobook", "Libro b ñ", "Parte 2", "2/3", "Alguien", None])
        d = sondear(self.en_disco("Podcasts/Podcast p ñ/2023-11-19 - Ep 5.mp3"))["format"]["tags"]
        self.assertEqual((d["genre"], d["album"]), ("Podcast", "Podcast p ñ"))
        self.assertGreater(hablado.bytes_en(self.montaje), 6 * 10_000)
        self.assertEqual(self.sincronizar(conf("p", "b"))[1]["copiados"], 0)
        self.assertEqual(os.listdir(hablado.TRABAJO), [])

    def test_la_portada_del_programa_si_no_trae_una(self):
        with tempfile.TemporaryDirectory() as d:
            portada = os.path.join(d, "portada.jpg")
            ffmpeg("-f", "lavfi", "-i", "color=red:size=120x120", "-frames:v", "1", "-pix_fmt", "yuvj420p", portada)
            for ext in (".mp3", ".m4a", ".m4b"):
                pelado = os.path.join(d, "pelado" + ext)
                ffmpeg("-i", audio("a" + ext), "-map", "0:a", "-c", "copy", "-map_chapters", "0",
                       *(["-f", "ipod"] if ext != ".mp3" else []), pelado)
                for origen, dibujo, ancho in ((pelado, portada, 120), (pelado, None, None), (audio("a" + ext), portada, 300)):
                    p = programa("p", ext=ext)["piezas"][0]
                    with (self.subTest(ext=ext, ancho=ancho), tempfile.TemporaryDirectory() as t,
                          mock.patch.object(hablado.fuentes, "abrir", lambda _p, a, o=origen, **_k: shutil.copyfile(o, a))):
                        listo, _ext = hablado._preparar(p, t, True, True, lambda q=dibujo: q, self.fail)
                        s = sondear(listo)
                        dibujos = [x for x in s["streams"] if x["codec_type"] == "video"]
                        self.assertEqual([(x["width"], x["disposition"]["attached_pic"]) for x in dibujos],
                                         [(ancho, 1)] if ancho else [])
                        self.assertEqual(huella_audio(listo), huella_audio(origen))
                        self.assertEqual(len(s["chapters"]), 2)

    def test_solo_lee_lo_elegido(self):
        self.sincronizar(conf("p"))
        self.assertEqual(self.f.pedidos, [("podcast",)])
        self.f.error = fuentes.ErrorFuente("apagado")
        _p, hecho = self.sincronizar(conf())                        # (sin nada elegido, no hace falta la fuente)
        self.assertEqual((hecho["quitados"], self.archivos()), (3, []))
        self.assertFalse(os.path.exists(self.en_disco("Podcasts/Podcast p ñ")))

    def test_la_fuente_falla_y_no_cambia_nada(self):
        self.sincronizar(conf("p", "b"))
        antes, programas = self.foto(), self.f.programas
        for preparar in (lambda: setattr(self.f, "error", fuentes.ErrorFuente("apagado")),
                         lambda: setattr(self.f, "programas", []),
                         lambda: setattr(self.f, "programas", programas[:1])):
            self.f.error = None
            preparar()
            with self.assertRaises((fuentes.ErrorFuente, hablado.ErrorHablado)):
                self.sincronizar(conf("p", "b"))
            self.assertEqual(self.foto(), antes)

    def test_nombra_lo_que_falta(self):
        self.sincronizar(conf("p", "b"))
        self.f.programas.pop()
        with self.assertRaisesRegex(hablado.ErrorHablado, "Libro b ñ"):
            self.sincronizar(conf("p", "b"))

    def test_manifiesto_danado(self):
        self.sincronizar(conf("p"))
        ruta = self.en_disco(".jellywheel/spoken.json")
        with open(ruta, encoding="utf-8") as f:
            bueno = json.load(f)
        ajena = copy.deepcopy(bueno)
        next(iter(ajena["piezas"].values()))["ruta"] = "Music/Mi canción.mp3"
        sale = copy.deepcopy(bueno)
        next(iter(sale["piezas"].values()))["ruta"] = "Podcasts/../x.mp3"
        for malo in ("", "{", "[]", "{}", json.dumps(ajena), json.dumps(sale), json.dumps({**bueno, "version": 2}),
                     json.dumps({**bueno, "reproductor": ""}),
                     json.dumps({**bueno, "terminados": []}), json.dumps({**bueno, "saliendo": [1]})):
            with open(ruta, "w", encoding="utf-8") as f:
                f.write(malo)
            antes = self.foto()
            with self.assertRaises(OSError):
                self.sincronizar(conf())
            self.assertEqual(self.foto(), antes, malo)

    def test_lo_ajeno_no_se_toca(self):
        mio = "Podcasts/Podcast p ñ/2023-11-19 - Ep 5.mp3"
        os.makedirs(os.path.dirname(self.en_disco(mio)))
        with open(self.en_disco(mio), "w") as f:
            f.write("mío")
        self.sincronizar(conf("p"))
        self.assertEqual(self.ruta("abs:p:e5"), "Podcasts/Podcast p ñ/2023-11-19 - Ep 5 (2).mp3")
        self.sincronizar(conf())
        self.assertEqual(self.archivos(), [mio])

    def test_la_vista_previa_no_escribe(self):
        self.sincronizar(conf("p", "b"))
        self.rockbox((self.ruta("abs:p:e5"), 1), (self.ruta("abs:p:e3"), 0.3))
        self.f.programas[0]["piezas"][:0] = [{**self.f.pieza("abs:p:e5"), "id": "abs:p:e6"}]
        antes = self.foto()
        plan, hecho = self.sincronizar(conf("p", "b"), solo_plan=True)
        self.assertIsNone(hecho)
        self.assertEqual((self.foto(), self.f.marcados), (antes, []))
        self.assertEqual(([i for i, _e in plan["quitar"]], [p["id"] for p in plan["agregar"]]),
                         (["abs:p:e5"], ["abs:p:e6"]))
        self.assertIn("1 episode or audiobook file to copy", hablado.texto_plan(plan))

    def test_terminado_en_rockbox(self):
        self.sincronizar(conf("p"))
        self.rockbox((self.ruta("abs:p:e5"), 0.95), (self.ruta("abs:p:e3"), 0.4))
        vieja = self.ruta("abs:p:e5")
        _p, hecho = self.sincronizar(conf("p"))
        self.assertEqual((hecho["terminados"], self.f.marcados), (1, [["abs:p:e5"]]))
        self.assertEqual(self.ids(), ["p:e2", "p:e3", "p:e4"])
        self.assertEqual(self.sincronizar(conf("p"))[1]["terminados"], 0)
        # en Audiobookshelf se vuelve a poner sin terminar: se copia otra vez, y el registro viejo no la termina
        self.f.terminar({"abs:p:e5"}, False)
        for _i in range(2):
            self.sincronizar(conf("p"))
            self.assertIn("p:e5", self.ids())
        self.assertNotEqual(self.ruta("abs:p:e5"), vieja)
        self.assertEqual(len(self.f.marcados), 1)
        otra = self.ruta("abs:p:e5")                                # y si se oye de nuevo, se termina de nuevo
        self.rockbox((otra, 1))
        self.sincronizar(conf("p"))
        self.assertNotIn("p:e5", self.ids())
        self.f.terminar({"abs:p:e5"}, False)
        self.sincronizar(conf("p"))
        self.assertNotIn(self.ruta("abs:p:e5"), (vieja, otra))

    def test_enviada_pero_sin_quitar(self):
        """Se cortó después de marcarla; antes de volver, el usuario la puso sin terminar: va una copia nueva."""
        self.sincronizar(conf("p"))
        vieja = self.ruta("abs:p:e5")
        self.rockbox((vieja, 1))
        with mock.patch.object(hablado, "planear", side_effect=OSError("cable")), self.assertRaises(OSError):
            self.sincronizar(conf("p"))
        self.assertTrue(self.manifiesto()["terminados"]["abs:p:e5"]["enviado"])
        self.f.terminar({"abs:p:e5"}, False)
        plan, _h = self.sincronizar(conf("p"))
        self.assertEqual([p["id"] for p in plan["reemplazar"]], ["abs:p:e5"])
        self.assertNotEqual(self.ruta("abs:p:e5"), vieja)
        self.cuadra()
        self.assertEqual(len(self.sincronizar(conf("p"))[0]["iguales"]), 3)

    def test_sin_servidor_para_marcar_queda_pendiente(self):
        self.sincronizar(conf("p"))
        self.rockbox((self.ruta("abs:p:e5"), 1))
        self.f.sin_marcar = True
        self.sincronizar(conf("p"))
        self.assertEqual(self.ids(), ["p:e2", "p:e3", "p:e4"])
        self.assertFalse(self.manifiesto()["terminados"]["abs:p:e5"]["enviado"])
        self.sincronizar(conf("p"))
        self.assertNotIn("p:e5", self.ids())
        self.f.sin_marcar = False
        _p, hecho = self.sincronizar(conf())                        # (aunque ya no esté elegido)
        self.assertEqual(hecho["terminados"], 1)
        self.assertTrue(self.manifiesto()["terminados"]["abs:p:e5"]["enviado"])

    def test_se_anota_antes_de_que_la_musica_borre_el_registro(self):
        self.sincronizar(conf("p", "b"))
        self.rockbox((self.ruta("abs:p:e5"), 1), (self.ruta("abs:p:e3"), 0.4), (self.ruta("abs:b:1"), 1))
        self.assertTrue(hablado.anotar_escuchado(self.r))
        os.remove(self.en_disco(".rockbox/playback.log"))
        self.assertFalse(hablado.anotar_escuchado(self.r))
        self.f.programas[0]["piezas"][:0] = [{**self.f.pieza("abs:p:e5"), "id": f"abs:p:e{n}"} for n in (8, 7, 6)]
        self.sincronizar(conf("p", "b"))
        self.assertEqual(self.ids(), ["b:1", "b:2", "b:3", "p:e3", "p:e6", "p:e7", "p:e8"])
        self.assertEqual(self.f.marcados, [["abs:p:e5"]])

    def test_un_libro_termina_con_todos_sus_archivos(self):
        c = conf(libros="b")
        self.sincronizar(c)
        self.rockbox((self.ruta("abs:b:1"), 1), (self.ruta("abs:b:2"), 1), (self.ruta("abs:b:3"), 0.5))
        self.sincronizar(c)
        self.assertEqual((self.ids(), self.f.marcados), (["b:1", "b:2", "b:3"], []))
        self.rockbox((self.ruta("abs:b:3"), 1))
        self.sincronizar(c)
        self.assertEqual((self.ids(), self.f.marcados), ([], [["abs:b"]]))
        self.f.terminar({"abs:b"}, False)
        for _i in range(2):
            self.sincronizar(c)
            self.assertEqual((self.ids(), len(self.f.marcados)), (["b:1", "b:2", "b:3"], 1))

    def test_de_una_carpeta_no_se_mira_lo_escuchado(self):
        self.poner_fuente(programa("p", fuente="dir"))
        c = conf("p", fuente="dir")
        with mock.patch.object(fuentes, "leer", lambda _f, _t, detener=None: [programa("p", fuente="dir")]):
            self.sincronizar(c)
            self.rockbox(*((e["ruta"], 1) for e in self.manifiesto()["piezas"].values()))
            hablado.anotar_escuchado(self.r)
            _p, hecho = self.sincronizar(c)
        self.assertEqual((hecho["quitados"], len(self.ids()), self.f.marcados), (0, 5, []))
        self.assertEqual(self.manifiesto()["terminados"], {})

    def test_archivo_cambiado_o_perdido(self):
        self.sincronizar(conf("p"))
        self.f.pieza("abs:p:e5")["clave"] = "c2"
        os.remove(self.en_disco(self.ruta("abs:p:e4")))
        with open(self.en_disco(self.ruta("abs:p:e3")), "w"):       # (vacío: lo dejó así un corte de energía)
            pass
        plan, _h = self.sincronizar(conf("p"))
        self.assertEqual(([p["id"][-2:] for p in plan["reemplazar"]], sorted(p["id"][-2:] for p in plan["agregar"])),
                         (["e5"], ["e3", "e4"]))
        self.cuadra()
        self.assertEqual(len(self.ids()), 3)

    def test_un_fallo_no_toca_lo_que_habia(self):
        self.sincronizar(conf("p"))
        vieja = self.ruta("abs:p:e5")
        self.f.pieza("abs:p:e5")["clave"] = "c2"
        self.f.fallan = {"abs:p:e5"}
        _p, hecho = self.sincronizar(conf("p", "b"))
        self.assertEqual((len(hecho["fallidos"]), hecho["copiados"]), (1, 3))
        self.assertEqual(self.ruta("abs:p:e5"), vieja)
        self.cuadra()

    def con_nuevos(self, *ns):
        """Tres episodios en el reproductor (e3, e4, e5), y estos otros recién publicados."""
        self.sincronizar(conf("p"))
        self.f.programas[0]["piezas"][:0] = [{**self.f.pieza("abs:p:e5"), "id": f"abs:p:e{n}", "titulo": f"Ep {n}",
                                              "fecha": 1_700_000_000 + n * DIA} for n in sorted(ns, reverse=True)]

    def test_el_viejo_espera_a_que_llegue_el_nuevo(self):
        self.con_nuevos(6, 7)
        self.f.fallan = {"abs:p:e7"}
        plan, hecho = self.sincronizar(conf("p"))
        self.assertEqual((len(plan["quitar"]), hecho["quitados"], hecho["copiados"]), (2, 1, 1))
        self.assertEqual(self.ids(), ["p:e4", "p:e5", "p:e6"])       # (se queda el más nuevo de los dos)
        self.f.fallan = {f"abs:p:e{n}" for n in range(1, 9)}
        self.assertEqual(self.sincronizar(conf("p"))[1]["quitados"], 0)
        self.f.fallan = set()
        self.sincronizar(conf("p"))
        self.assertEqual(self.ids(), ["p:e5", "p:e6", "p:e7"])
        self.cuadra()

    def test_lo_terminado_o_desmarcado_no_espera(self):
        self.con_nuevos(6)
        self.f.fallan = {"abs:p:e6", "abs:p:e2"}
        self.f.terminar({"abs:p:e4"})
        self.sincronizar(conf("p"))
        self.assertEqual(self.ids(), ["p:e3", "p:e5"])
        self.sincronizar(conf(libros="b"))
        self.assertEqual(self.ids(), ["b:1", "b:2", "b:3"])

    def test_si_el_nuevo_no_cabe_se_queda_el_viejo(self):
        self.con_nuevos(6)
        self.f.pieza("abs:p:e6")["bytes"] = 1 << 50
        plan, _h = self.sincronizar(conf("p"))
        self.assertEqual((plan["quitar"], len(plan["no_caben"])), ([], 1))
        self.assertEqual(self.ids(), ["p:e3", "p:e4", "p:e5"])

    def test_sin_lugar_para_los_dos_sale_cuando_el_nuevo_esta_listo(self):
        for falla in (True, False):
            with self.subTest(falla=falla):
                if falla:
                    self.con_nuevos(6)
                self.f.fallan = {"abs:p:e6"} if falla else set()
                real, orden = core.system.space, []
                tam = os.path.getsize(self.en_disco(self.ruta("abs:p:e3")))

                def espacio(x):         # (lugar para uno, si sale otro)
                    libre = RESERVA + 3 * tam + tam // 2 - sum(os.path.getsize(self.en_disco(a)) for a in self.archivos())
                    return (*real(x)[:2], libre)

                def anotar(que, f):
                    return lambda *a, **k: (orden.append(que), f(*a, **k))[1]
                with mock.patch.object(core.system, "space", espacio), \
                        mock.patch.object(hablado, "estimado", lambda _p: tam), \
                        mock.patch.object(hablado, "_copiar", anotar("copiar", hablado._copiar)), \
                        mock.patch.object(hablado, "_borrar", anotar("borrar", hablado._borrar)):
                    self.sincronizar(conf("p"))
                self.assertEqual(orden[:2], [] if falla else ["borrar", "copiar"])
                self.assertEqual(self.ids(), ["p:e3", "p:e4", "p:e5"] if falla else ["p:e4", "p:e5", "p:e6"])
                self.cuadra()

    def lugar_para(self, n, tamanos=None, estimados=None):
        """Un reproductor donde caben n episodios de 100 kB; tamanos: {fin del id: cuántas veces eso}."""
        def cuanto(p, dic):
            return next((k for fin, k in (dic or {}).items() if p["id"].endswith(fin)), 1) * 100_000

        def preparar(p, carpeta, *_a, **_k):
            if p["id"] in self.f.fallan:
                raise hablado.ErrorHablado("no")
            ruta = os.path.join(carpeta, "listo.mp3")
            shutil.copyfile(audio("a.mp3"), ruta)
            with open(ruta, "ab") as f:
                f.write(bytes(cuanto(p, tamanos) - os.path.getsize(ruta)))
            return ruta, ".mp3"

        def espacio(_m):
            return 1 << 40, 0, RESERVA + n * 100_000 + 1000 - sum(os.path.getsize(self.en_disco(a)) for a in self.archivos())
        for donde, que, por in ((hablado, "_preparar", preparar), (core.system, "space", espacio),
                                (hablado, "estimado", lambda p: cuanto(p, estimados or tamanos)),
                                (core, "ocupa", lambda ruta: os.path.getsize(ruta) if os.path.exists(ruta) else 0),
                                (videos, "reserva", lambda _r: RESERVA)):
            p = mock.patch.object(donde, que, por)
            p.start()
            self.addCleanup(p.stop)

    def test_lo_que_sale_deja_lugar_para_cualquiera(self):
        self.lugar_para(6)
        self.con_nuevos(6, 7, 8)
        plan, hecho = self.sincronizar(conf("p", "b"))
        self.assertEqual((len(plan["agregar"]), plan["no_caben"], hecho["copiados"], hecho["no_caben"]), (6, [], 6, 0))
        self.assertEqual(self.ids(), ["b:1", "b:2", "b:3", "p:e6", "p:e7", "p:e8"])
        self.cuadra()

    def test_lo_que_no_cupo_se_intenta_otra_vez_al_final(self):
        self.poner_fuente(programa("q"), programa("p"))
        self.lugar_para(4, {"q:e6": 3, "p:e5": 3})
        c = conf("qp", episodios={"abs:p": 1, "abs:q": 1})
        self.con_nuevos_de(c, 6)
        self.sincronizar(c)
        self.assertEqual(self.ids(), ["p:e6", "q:e6"])
        self.cuadra()

    def con_nuevos_de(self, c, n):
        self.sincronizar(c)
        for p in self.f.programas:
            p["piezas"].insert(0, {**p["piezas"][0], "id": f"{p['id']}:e{n}", "titulo": f"Ep {n}",
                                   "fecha": 1_700_000_000 + n * DIA})

    def test_un_libro_no_mezcla_versiones(self):
        self.sincronizar(conf("p", "b"))
        os.remove(self.en_disco(self.ruta("abs:b:2")))
        for i in ("abs:b:1", "abs:b:2", "abs:b:3", "abs:p:e5"):
            self.f.pieza(i)["clave"] = "c2"
        copiadas, real = [], hablado._copiar
        with mock.patch.object(hablado, "_copiar", lambda a, r, ruta, **k: (copiadas.append(ruta), real(a, r, ruta, **k))[1]):
            self.sincronizar(conf("p", "b"))
        de = {e["ruta"]: i for i, e in self.manifiesto()["piezas"].items()}
        libro = [n for n, ruta in enumerate(copiadas) if ":b:" in de[ruta]]
        self.assertEqual((len(copiadas), libro[-1] - libro[0]), (4, 2))      # (seguidas)
        self.assertEqual({self.manifiesto()["piezas"][f"abs:b:{n}"]["clave"] for n in (1, 2, 3)}, {"c2"})

    def test_el_plan_no_deja_uno_de_mas(self):
        """Uno que no cabía cabe en otra vuelta: el viejo que esperaba por él sale igual."""
        self.lugar_para(4)
        self.con_nuevos(6)
        m = self.manifiesto()
        ids = [f"abs:p:e{n}" for n in (3, 4, 5)]
        nuevas = {i: {**self.f.pieza("abs:p:e6"), "id": i, "programa": pid} for i, pid in
                  (("abs:a:1", "abs:a"), ("abs:p:e6", "abs:p"), ("abs:p:e7", "abs:p"))}
        tam = {"abs:a:1": 3, "abs:p:e6": 2, "abs:p:e7": 1}
        with mock.patch.object(hablado, "estimado", lambda p: tam[p["id"]] * 100_000):
            plan = hablado.planear(self.r, nuevas, m, relevos={"abs:p": ids})
        esperan = sum(p["programa"] == "abs:p" for p in plan["no_caben"])
        self.assertEqual(len(plan["quitar"]), 3 - esperan)

    def test_si_ni_asi_cabe_no_sale_nada(self):
        self.lugar_para(3, {"e6": 3}, {"e6": 1})         # (pesa más de lo estimado)
        self.con_nuevos(6)
        _p, hecho = self.sincronizar(conf("p"))
        self.assertEqual((self.ids(), hecho["quitados"], hecho["no_caben"]), (["p:e3", "p:e4", "p:e5"], 0, 1))

    def test_relevos_con_la_misma_fecha_o_ya_borrados(self):
        for x in self.f.programas[0]["piezas"]:
            x["fecha"] = 1_700_000_000
        self.con_nuevos(6, 7)
        self.f.fallan = {"abs:p:e7"}
        self.sincronizar(conf("p"))
        self.assertEqual(self.ids(), ["p:e4", "p:e5", "p:e6"])
        self.con_nuevos_de(conf("p"), 8)
        os.remove(self.en_disco(self.ruta("abs:p:e5")))
        self.f.fallan |= {"abs:p:e8"}
        self.sincronizar(conf("p"))
        self.assertIn("p:e4", self.ids())

    def test_parar(self):
        copiados = []
        _p, hecho = self.sincronizar(conf("p"), avance=lambda n, _t, _ti, fr: copiados.append(n) if fr == 1 else None,
                                     detener=lambda: bool(copiados))
        self.assertEqual((hecho["copiados"], hecho["fallidos"], len(self.ids())), (1, [], 1))
        self.cuadra()

    def test_un_libro_cabe_entero_o_no_va(self):
        with mock.patch.object(core.system, "space", return_value=(1e9, 0, RESERVA + 3 * 230_000 + 10)):
            plan, hecho = self.sincronizar(conf("p", "b", episodios={"abs:p": 1}))
        self.assertEqual((len(plan["no_caben"]), hecho["no_caben"], self.ids()), (3, 3, ["p:e5"]))

    def test_un_libro_que_resulta_mas_grande(self):
        """Lo estimado cabía, pero al ir copiando no: no queda medio libro."""
        libres = iter([10e9, 10e9, 10e9, 0])
        with mock.patch.object(core.system, "space", side_effect=lambda _r: (1e10, 0, next(libres))):
            _p, hecho = self.sincronizar(conf(libros="b"))
        self.assertEqual((hecho["no_caben"], self.archivos()), (3, []))
        self.cuadra()

    def test_con_la_musica_sincronizando_espera(self):
        c = core.system.Lock(self.r["id"])
        self.assertTrue(c.acquire())
        self.addCleanup(c.release)
        with self.assertRaises(hablado.ErrorHablado):
            self.sincronizar(conf("p"))
        self.assertEqual(self.archivos(), [])

    # lo que cambió la auditoría

    def registro(self, *lineas, nombre="playback.log"):
        """Líneas (id de la pieza, ms oídos, ms que dura)."""
        os.makedirs(self.en_disco(".rockbox"), exist_ok=True)
        with open(self.en_disco(f".rockbox/{nombre}"), "a", encoding="utf-8") as f:
            f.writelines(f"1000:{ms}:{dura}:/<HDD0>/{self.ruta(i)}\n" for i, ms, dura in lineas)

    def estado(self, *ids):
        """(oída, empezada) de cada una, después de leer el registro."""
        hablado.anotar_escuchado(self.r)
        piezas = self.manifiesto()["piezas"]
        return [(bool(piezas[i].get("oida")), bool(piezas[i].get("empezada"))) for i in ids]

    def test_el_ultimo_minuto_solo_en_lo_largo(self):
        self.sincronizar(conf("p", "b"))
        partes = [f"abs:b:{n}" for n in (1, 2, 3)]
        self.registro(*((i, 65_000, 120_000) for i in partes), ("abs:p:e5", 541_000, 600_000),
                      ("abs:p:e4", 535_000, 599_000), ("abs:p:e3", 30_000, 45_000))
        self.assertEqual(self.estado(*partes, "abs:p:e5", "abs:p:e4", "abs:p:e3"),
                         [(False, True)] * 3 + [(True, False), (False, True), (False, True)])
        self.sincronizar(conf("p", "b"))
        self.assertEqual(self.f.marcados, [["abs:p:e5"]])

    def test_abrirlo_un_momento_no_es_empezarlo(self):
        self.sincronizar(conf("p"))
        self.registro(("abs:p:e5", 59_000, 3_600_000), ("abs:p:e4", 60_000, 3_600_000), ("abs:p:e3", 6_000, 100_000))
        self.assertEqual(self.estado("abs:p:e5", "abs:p:e4", "abs:p:e3"), [(False, False), (False, True), (False, True)])

    def test_lo_empezado_se_queda_aunque_ya_no_este_alla(self):
        self.sincronizar(conf("p"))
        self.rockbox((self.ruta("abs:p:e4"), 0.4))
        self.f.programas[0]["piezas"] = [x for x in self.f.programas[0]["piezas"] if x["id"][-1] not in "34"]
        self.sincronizar(conf("p"))
        self.assertEqual(self.ids(), ["p:e1", "p:e2", "p:e4", "p:e5"])
        self.cuadra()
        self.rockbox((self.ruta("abs:p:e4"), 1))
        self.sincronizar(conf("p"))
        self.assertEqual(self.ids(), ["p:e1", "p:e2", "p:e5"])

    def test_un_programa_sin_piezas_o_un_libro_incompleto(self):
        self.f.programas.append(programa("q", n=2))
        self.sincronizar(conf("pq", "b"))
        self.f.programas[0]["piezas"] = []
        self.f.programas[1]["piezas"] = [{**x, "clave": "c2"} for x in self.f.programas[1]["piezas"][:2]]
        self.f.programas[2]["piezas"][:0] = [{**self.f.pieza("abs:q:e2"), "id": "abs:q:e3"}]
        antes = {i: e for i, e in self.manifiesto()["piezas"].items() if ":q" not in i}
        self.sincronizar(conf("pq", "b", episodios={"abs:q": 1}))
        self.assertEqual(self.ids(), ["b:1", "b:2", "b:3", "p:e3", "p:e4", "p:e5", "q:e3"])     # (q sí siguió)
        self.assertEqual({i: e for i, e in self.manifiesto()["piezas"].items() if ":q" not in i}, antes)
        self.assertEqual(len([x for x in self.log if "fewer than before" in x]), 2)
        self.rockbox((self.ruta("abs:b:1"), 1), (self.ruta("abs:b:2"), 1))                      # (falta la tercera)
        self.sincronizar(conf("pq", "b"))
        self.assertEqual(self.f.marcados, [])
        self.sincronizar(conf("q"))                                                             # (desmarcado, sale)
        self.assertEqual(self.ids(), ["q:e1", "q:e2", "q:e3"])

    def test_el_manifiesto_de_otro_reproductor(self):
        self.sincronizar(conf("p"))
        ruta = self.en_disco(".jellywheel/spoken.json")
        with open(ruta, encoding="utf-8") as f:
            d = json.load(f)
        self.assertEqual(d["reproductor"], self.r["id"])
        with open(ruta, "w", encoding="utf-8") as f:
            json.dump({**d, "reproductor": "otro"}, f)
        self.rockbox((self.ruta("abs:p:e5"), 1))
        antes = self.foto()
        for hacer in (lambda: self.sincronizar(conf()), lambda: hablado.anotar_escuchado(self.r)):
            with self.assertRaisesRegex(hablado.ErrorHablado, "copied from another"):
                hacer()
        self.assertEqual(self.foto(), antes)

    def test_un_archivo_que_ya_no_es_el_que_copio(self):
        for datos in (b"m" * 100, b"m" * 1_000_000):
            self.sincronizar(conf("p"))
            suya = self.ruta("abs:p:e5")
            with open(self.en_disco(suya), "wb") as f:
                f.write(datos)
            self.sincronizar(conf())
            self.assertEqual((self.archivos(), self.ids()), ([suya], []))
            self.assertTrue(any("no longer Jellywheel's" in x for x in self.log))
            os.remove(self.en_disco(suya))

    @unittest.skipIf(os.name == "nt", "links need permission there")
    def test_un_enlace_no_se_sigue(self):
        mia = self.en_disco("Music")
        self.sincronizar(conf("p"))
        suya = self.en_disco(self.ruta("abs:p:e5"))
        os.mkdir(mia)
        shutil.move(suya, mia)                                      # el archivo
        os.symlink(os.path.join(mia, os.path.basename(suya)), suya)
        self.sincronizar(conf())
        self.assertEqual((len(os.listdir(mia)), os.path.islink(suya), self.ids()), (1, True, []))
        os.remove(suya)
        self.sincronizar(conf("p"))                                 # la carpeta
        carpeta = os.path.dirname(suya)
        otra = self.en_disco("Mios")
        shutil.move(carpeta, otra)
        os.symlink(otra, carpeta)
        self.sincronizar(conf())
        self.assertEqual((len(os.listdir(otra)), self.ids()), (3, []))
        _p, hecho = self.sincronizar(conf("p"))                     # (y no se copia a través de él)
        self.assertEqual((hecho["copiados"], len(hecho["fallidos"]), len(os.listdir(otra))), (0, 3, 3))

    def test_empezada_espera_a_terminarse_para_cambiar(self):
        self.sincronizar(conf("p", "b"))
        self.rockbox((self.ruta("abs:p:e5"), 0.4), (self.ruta("abs:b:2"), 0.4))
        antes = self.ruta("abs:p:e5"), self.ruta("abs:b:2")
        for i in ("abs:p:e5", "abs:p:e4", "abs:b:2", "abs:b:1"):
            self.f.pieza(i)["clave"] = "c2"
        plan, _h = self.sincronizar(conf("p", "b"))
        self.assertEqual(sorted(p["id"] for p in plan["reemplazar"]), ["abs:b:1", "abs:p:e4"])
        self.assertEqual((self.ruta("abs:p:e5"), self.ruta("abs:b:2")), antes)
        self.rockbox((antes[1], 1))
        plan, _h = self.sincronizar(conf("p", "b"))
        self.assertEqual([p["id"] for p in plan["reemplazar"]], ["abs:b:2"])

    def test_sin_nada_elegido_en_esta_fuente_queda_lo_de_la_otra(self):
        self.sincronizar(conf("p", "b"))
        self.sincronizar({**conf("p", "b"), "hablado_fuente": "carpeta"})
        self.assertEqual(len(self.ids()), 6)
        self.f.programas.append(programa("d", n=1, fuente="dir"))
        self.sincronizar(conf("d", fuente="dir"))
        self.assertEqual(self.ids(), ["d:e1"])
        self.sincronizar(conf())                                    # (al revés, igual)
        self.assertEqual(self.ids(), ["d:e1"])
        self.sincronizar(conf(fuente="dir"))
        self.assertEqual(self.ids(), [])

    def test_sin_su_perfil_no_se_escribe(self):
        self.sincronizar(conf("p"))
        m, e = self.manifiesto(), self.manifiesto()["piezas"]["abs:p:e5"]
        perfil = core.profiles.load(self.montaje)
        for cambio in ("sin", "otro", "ido"):
            guardada = self.montaje + "-ido"
            shutil.copytree(self.montaje, guardada)
            if cambio == "ido":
                shutil.rmtree(self.montaje)
            else:
                shutil.rmtree(self.montaje)
                shutil.copytree(guardada, self.montaje)
                for rel in self.archivos("."):
                    if core.profiles.load(self.montaje) is not None and not rel.startswith(("Podcasts", ".jellywheel/")):
                        os.remove(self.en_disco(rel))
                self.assertIsNone(core.profiles.load(self.montaje))
                if cambio == "otro":
                    core.profiles.save(self.montaje, core.profiles.new_profile("Otro", "plain"))
            antes = self.foto()
            for hacer in (lambda: self.sincronizar(conf()), lambda: hablado._guardar(self.r, m),
                          lambda: hablado._borrar(self.r, e), lambda: hablado._copiar(audio("a.mp3"), self.r, e["ruta"])):
                with self.subTest(cambio), self.assertRaises(OSError):
                    hacer()
            self.assertEqual((self.foto(), os.path.exists(self.montaje)), (antes, cambio != "ido"))
            shutil.rmtree(self.montaje, ignore_errors=True)
            shutil.move(guardada, self.montaje)
        self.assertEqual(core.profiles.load(self.montaje).id, perfil.id)

    def test_se_anota_lo_que_un_corte_dejo_entrando(self):
        with mock.patch.object(hablado, "_registrar", side_effect=Corte), self.assertRaises(Corte):
            self.sincronizar(conf("p", episodios={"abs:p": 1}))
        e = self.manifiesto()["entrando"]["abs:p:e5"]
        self.rockbox((e["ruta"], 1))
        self.assertTrue(hablado.anotar_escuchado(self.r))
        os.remove(self.en_disco(".rockbox/playback.log"))           # (lo vació la música)
        self.sincronizar(conf("p"))
        self.assertEqual(self.f.marcados, [["abs:p:e5"]])

    def test_primero_copia_y_despues_quita(self):
        for libre, primero in ((None, "copiar"), (RESERVA + 300_000, "borrar")):
            self.sincronizar(conf(libros="b"))
            orden, real = [], core.system.space

            def anotar(que, f):
                return lambda *a, **k: (orden.append(que), f(*a, **k))[1]
            with mock.patch.object(hablado, "_copiar", anotar("copiar", hablado._copiar)), \
                    mock.patch.object(hablado, "_borrar", anotar("borrar", hablado._borrar)), \
                    mock.patch.object(core, "ocupa", lambda _r: 1_000_000), \
                    mock.patch.object(core.system, "space", lambda x: (*real(x)[:2], libre or real(x)[2])):
                self.sincronizar(conf("p"))
            self.assertEqual((orden[0], orden.count("copiar"), orden.count("borrar")), (primero, 3, 3))
            self.assertEqual(self.ids(), ["p:e3", "p:e4", "p:e5"])
            self.sincronizar(conf())

    def test_lo_pendiente_se_manda_con_cualquier_fuente(self):
        self.sincronizar(conf("p"))
        self.rockbox((self.ruta("abs:p:e5"), 1))
        self.f.sin_marcar = True
        self.sincronizar(conf("p"))
        self.f.sin_marcar, self.f.configurado, self.f.marcados = False, False, []
        self.sincronizar(conf(fuente="dir"))
        self.assertEqual(self.f.marcados, [])                       # (sin configurar, no hay a quién)
        self.f.configurado = True
        _p, hecho = self.sincronizar(conf(fuente="dir"))
        self.assertEqual((hecho["terminados"], self.f.marcados), (1, [["abs:p:e5"]]))

    def test_los_registros_que_aparto_prokbox(self):
        self.sincronizar(conf("p"))
        self.registro(("abs:p:e5", 1_000_000, 1_000_000), nombre="playback_0001.log")
        self.registro(("abs:p:e4", 400_000, 1_000_000), nombre="playback_0002.log")
        self.registro(("abs:p:e3", 1_000_000, 1_000_000), nombre="playback_viejo.log")          # (no es de esos)
        self.assertEqual(self.estado("abs:p:e5", "abs:p:e4", "abs:p:e3"), [(True, False), (False, True), (False, False)])

    def test_parar_tambien_mientras_lee(self):
        def detener():
            return False
        self.sincronizar(conf("p"), detener=detener)
        self.assertIs(self.f.detener, detener)

    def test_sin_nada_elegido_no_crea_nada(self):
        antes = self.foto()
        self.assertEqual(self.sincronizar(conf())[1]["copiados"], 0)
        self.assertEqual((self.foto(), self.f.pedidos), (antes, []))


class Corte(BaseException):
    """El proceso murió aquí."""


class Cortes:
    """Corta en el paso número k, antes o después de cada cosa que se escribe. Desde ahí ya nada se puede hacer."""

    def __init__(self, k, error):
        self.k, self.error, self.pasos, self.muerto = k, error, 0, False

    def punto(self):
        self.pasos += 1
        if self.muerto or self.pasos == self.k:
            self.muerto = True
            raise self.error("corte")

    def envolver(self, f):
        def g(*a, **k):
            self.punto()
            out = f(*a, **k)
            self.punto()
            return out
        return g

    def copiar_a_medias(self, origen, r, rel, **_k):
        self.punto()
        destino = core.dentro(r["montaje"], rel)
        os.makedirs(os.path.dirname(destino), exist_ok=True)
        with open(origen, "rb") as f, open(destino + hablado.PARCIAL, "wb") as g:
            datos = f.read()
            g.write(datos[:1000])
            g.flush()
            self.punto()
            g.write(datos[1000:])
        core.reemplazar(destino + hablado.PARCIAL, destino)
        self.punto()

    @contextlib.contextmanager
    def puestos(self, clase):
        with contextlib.ExitStack() as s:
            for donde, nombre in ((hablado, "_guardar"), (hablado, "_borrar"), (fuentes, "marcar_terminados"),
                                  (videos, "respaldar_itunesdb"), (clase, "write")):
                s.enter_context(mock.patch.object(donde, nombre, self.envolver(getattr(donde, nombre))))
            s.enter_context(mock.patch.object(hablado, "_copiar", self.copiar_a_medias))
            yield


def rapido(p, carpeta, *_a, **_k):
    """En lugar de _preparar: ya listo (estos casos repiten la sincronización muchas veces)."""
    destino = os.path.join(carpeta, "listo.mp3")
    shutil.copyfile(audio("a.mp3"), destino)
    return destino, ".mp3"


class ConCortes:
    """Se corta en cada punto, de las dos formas, y la siguiente sincronización deja todo bien."""

    def test_cortes(self):
        c1, c2 = conf("p", "b"), conf("pq")
        self.f.programas.append(programa("q", n=1))
        self.sincronizar(c1)
        self.f.pieza("abs:p:e4")["clave"] = "c2"                            # e4 se reemplaza, e5 se terminó (entra e2),
        self.escuchar("abs:p:e5")                                           # el libro sale y q entra
        inicio, programas = self.montaje, copy.deepcopy(self.f.programas)
        clase, total = core.gpod.IpodDB, 0
        parches = mock.patch.object(hablado, "_preparar", rapido), mock.patch.object(
            hablado, "_meta", lambda p, _a, m=hablado._meta(self.f.pieza("abs:p:e1"), audio("a.mp3")): {
                **m, "title": p["titulo"], "album": p["programa_titulo"]}), \
            mock.patch.object(hablado._Portadas, "de", lambda *_a: None), \
            mock.patch.object(hablado._Portadas, "de_archivo", lambda *_a: None)
        for p in parches:
            p.start()
            self.addCleanup(p.stop)
        for error in (Corte, OSError):
            for k in range(1, 200):
                self.montaje = self.r["montaje"] = tempfile.mkdtemp(dir=TMP, prefix="corte-")
                shutil.copytree(inicio, self.montaje, dirs_exist_ok=True)
                self.f.programas = copy.deepcopy(programas)
                cortes = Cortes(k, error)
                with cortes.puestos(clase), contextlib.suppress(Corte, OSError):
                    self.sincronizar(c2)
                if not cortes.muerto:
                    break
                total += 1
                with self.subTest(error=error.__name__, k=k):
                    self.sana()
                    self.sincronizar(c2)
                    self.assertEqual(self.ids(), ["p:e2", "p:e3", "p:e4", "q:e1"])
                    self.assertEqual(self.manifiesto()["piezas"]["abs:p:e4"]["clave"], "c2")
                    self.assertTrue(self.f.pieza("abs:p:e5")["terminado"])
                    self.cuadra()
                shutil.rmtree(self.montaje, ignore_errors=True)
        self.assertGreater(total, 40)

    def escuchar(self, iid):
        self.rockbox((self.ruta(iid), 1))

    def sana(self):
        """Recién cortado: cada archivo que hay es de alguien que lo sabe."""
        m = self.manifiesto()
        suyos = {e["ruta"] for e in [*m["piezas"].values(), *m["entrando"].values(), *(e for _i, e in m["saliendo"])]}
        self.assertLessEqual({x.removesuffix(hablado.PARCIAL) for x in self.archivos()}, suyos)


@unittest.skipUnless(HAY_FFMPEG and HAY_MUSIC_SYNC, "needs ffmpeg and music-sync")
class CortesEnCarpetas(ConCortes, Base):
    pass


@unittest.skipUnless(HAY_FFMPEG and HAY_MUSIC_SYNC, "needs ffmpeg and music-sync")
class EnIpod(ConCortes, Base):
    """Un iPod con la base de Apple, con libgpod (o lo que use este sistema)."""
    ipod = True

    def setUp(self):
        if self.MOTOR:
            from musicsync import gpod_py, ipodsync
            for donde in (core.gpod, ipodsync):
                p = mock.patch.object(donde, "IpodDB", getattr(gpod_py, self.MOTOR))
                p.start()
                self.addCleanup(p.stop)
        super().setUp()

    def pistas(self):
        db = core.gpod.IpodDB(self.montaje, "MA146", create=False)
        try:
            return {t.path: {"tipo": t.t.mediatype, "titulo": t.title, "album": t.album, "genero": t.genre,
                             "pista": t.t.track_nr, "oida": t.plays, "va": t.bookmark, "tam": t.size,
                             "dibujo": t.t.has_artwork, "biblioteca": db.in_library(t), "dbid": t.t.dbid,
                             "seg": t.seconds} for t in db.tracks()}
        finally:
            db.close()

    def apple(self, **valores):
        """Lo que deja el firmware de Apple en «Play Counts»: {ruta: (veces, ms por donde va)}."""
        db = core.gpod.IpodDB(self.montaje, "MA146", create=False)
        orden = [t.path for t in db.tracks()]
        db.close()
        cuerpo = b"".join(struct.pack("<7I", *(lambda v: (v[0], 0, v[1]))(valores.get(p, (0, 0))), 0, 0, 0, 0)
                          for p in orden)
        with open(self.en_disco("iPod_Control/iTunes/Play Counts"), "wb") as f:
            f.write((b"mhdp" + struct.pack("<3I", 0x60, 0x1C, len(orden))).ljust(0x60, b"\0") + cuerpo)

    def escuchar(self, iid):
        self.apple(**{self.ruta(iid): (1, 0)})

    def cuadra(self):
        super().cuadra()
        habladas = {ruta: t for ruta, t in self.pistas().items() if t["tipo"] in (4, 8)}
        self.assertEqual(sorted(habladas), sorted(e["ruta"] for e in self.manifiesto()["piezas"].values()))
        for ruta, t in habladas.items():
            self.assertEqual(os.path.getsize(self.en_disco(ruta)), t["tam"])

    def sana(self):
        super().sana()
        for ruta in self.pistas():
            self.assertTrue(os.path.isfile(self.en_disco(ruta)), "en la base y sin archivo")

    def test_en_la_base(self):
        self.poner_fuente(programa("p", ext=".flac"), programa("b", "libro", 3), programa("m", "libro", 1, ".m4b"))
        _p, hecho = self.sincronizar(conf("p", "bm"))
        self.assertEqual((hecho["copiados"], hecho["fallidos"]), (7, []), self.log)
        self.cuadra()
        pistas = self.pistas()
        partes = [pistas[self.ruta(f"abs:b:{n}")] for n in (1, 2, 3)]
        self.assertEqual([(t["tipo"], t["album"], t["pista"], t["genero"], t["biblioteca"], t["oida"]) for t in partes],
                         [(8, "Libro b ñ", n, "Audiobook", True, 0) for n in (1, 2, 3)])
        e = pistas[self.ruta("abs:p:e5")]
        self.assertEqual((e["tipo"], e["album"], e["genero"], e["biblioteca"], e["seg"]),
                         (4, "Podcast p ñ", "Podcast", False, 2))
        self.assertTrue(self.ruta("abs:p:e5").endswith(".mp3"))
        self.assertEqual({t["dibujo"] for t in pistas.values()}, {1})
        for iid, genero in (("abs:p:e5", "Podcast"), ("abs:b:2", "Audiobook"), ("abs:m:1", "Audiobook")):
            d = sondear(self.en_disco(self.ruta(iid)))
            self.assertEqual({k.lower(): v for k, v in d["format"]["tags"].items()}["genre"], genero)
            if iid != "abs:p:e5":                                           # (un FLAC no los trae)
                self.assertEqual([c["tags"]["title"] for c in d["chapters"]], ["Uno", "Dos"], iid)
            self.assertIn("video", [s["codec_type"] for s in d["streams"]], iid)
        libro = self.en_disco(self.ruta("abs:m:1"))
        self.assertTrue(libro.endswith(".m4b"))
        self.assertEqual(huella_audio(libro), huella_audio(audio("a.m4b")))
        n = len(os.listdir(os.path.join(core.CACHE, "itunesdb", self.r["id"])))
        self.assertEqual(n, 1)                                              # (un respaldo: una sola escritura)
        self.assertEqual(self.sincronizar(conf("p", "bm"))[1]["copiados"], 0)
        self.assertEqual(len(os.listdir(os.path.join(core.CACHE, "itunesdb", self.r["id"]))), 1)

    def test_terminado_y_empezado_en_apple(self):
        self.sincronizar(conf("p"))
        vieja = self.ruta("abs:p:e5")
        self.apple(**{vieja: (1, 0), self.ruta("abs:p:e3"): (0, 5000)})
        self.f.programas[0]["piezas"][:0] = [{**self.f.pieza("abs:p:e5"), "id": f"abs:p:e{n}"} for n in (8, 7, 6)]
        self.sincronizar(conf("p"))
        self.assertEqual((self.ids(), self.f.marcados), (["p:e3", "p:e6", "p:e7", "p:e8"], [["abs:p:e5"]]))
        self.assertEqual(self.pistas()[self.ruta("abs:p:e3")]["va"], 5000)
        self.cuadra()
        self.f.terminar({"abs:p:e6", "abs:p:e7", "abs:p:e8"})
        self.f.terminar({"abs:p:e5"}, False)
        for _i in range(2):
            self.sincronizar(conf("p"))
            self.assertIn("p:e5", self.ids())
        self.assertEqual(len(self.f.marcados), 1)

    def test_sin_el_punto_de_nuevo_pero_a_medio_oir(self):
        self.sincronizar(conf("p"))
        db = core.gpod.IpodDB(self.montaje, "MA146")
        for n, va in ((5, 500), (4, 0), (3, 1980)):          # (el e3, al 99 %)
            t = db.get(self.ruta(f"abs:p:e{n}")).t
            t.mark_unplayed, t.bookmark_time = 1, va
        db.write()
        db.close()
        self.sincronizar(conf("p"))
        self.assertEqual((self.f.marcados, self.ids()), ([["abs:p:e3", "abs:p:e4"]], ["p:e1", "p:e2", "p:e5"]))

    def test_la_base_falla_al_hacer_lugar(self):
        EnCarpetas.lugar_para(self, 5)
        EnCarpetas.con_nuevos(self, 6, 7, 8)
        real, veces = core.gpod.IpodDB.write, []

        def escribir(db, *a, **k):
            veces.append(1)
            if len(veces) == 1:
                raise core.gpod.GpodError("no")
            return real(db, *a, **k)
        with mock.patch.object(core.gpod.IpodDB, "write", escribir):
            self.sincronizar(conf("p"))
        self.assertGreaterEqual(len(self.ids()), 3)
        self.cuadra()
        self.sincronizar(conf("p"))
        self.assertEqual(self.ids(), ["p:e6", "p:e7", "p:e8"])

    def test_una_cancion_en_su_ruta_no_se_toca(self):
        self.sincronizar(conf("p"))
        ruta = self.ruta("abs:p:e5")
        db = core.gpod.IpodDB(self.montaje, "MA146")
        db.remove(db.get(ruta))
        db.add(ruta, {"title": "Canción", "kind": "mp3"})
        db.write()
        db.close()
        self.sincronizar(conf())
        self.assertEqual(self.archivos(), [ruta])
        self.assertEqual({p: t["titulo"] for p, t in self.pistas().items()}, {ruta: "Canción"})
        self.assertEqual(self.ids(), [])

    def test_un_episodio_de_itunes_en_su_ruta_no_se_toca(self):
        self.sincronizar(conf("p"))
        ruta = self.ruta("abs:p:e5")
        db = core.gpod.IpodDB(self.montaje, "MA146")
        db.remove(db.get(ruta))
        db.add_podcast(ruta, {"title": "De iTunes", "kind": "mp3", "size": os.path.getsize(self.en_disco(ruta))},
                       types.SimpleNamespace(date=1, url="", feed="http://itunes", description=""))
        db.write()
        db.close()
        self.sincronizar(conf())
        self.assertEqual((self.archivos(), list(self.pistas()), self.ids()), ([ruta], [ruta], []))

    def test_empezado_segun_apple(self):
        self.sincronizar(conf("p", "b"))                            # (duran 2 s: el 5 % son 100 ms)
        self.apple(**{self.ruta("abs:p:e5"): (0, 90), self.ruta("abs:p:e4"): (0, 1500), self.ruta("abs:b:2"): (0, 1500)})
        for i in ("abs:p:e5", "abs:p:e4", "abs:b:2"):
            self.f.pieza(i)["clave"] = "c2"
        plan, _h = self.sincronizar(conf("p", "b"))
        self.assertEqual([p["id"] for p in plan["reemplazar"]], ["abs:p:e5"])
        self.assertEqual([self.pistas()[self.ruta(i)]["va"] for i in ("abs:p:e4", "abs:b:2")], [1500, 1500])

    def test_la_base_no_se_puede_escribir(self):
        self.sincronizar(conf("b"[:0], "b"))
        antes, piezas = self.archivos(), self.manifiesto()["piezas"]
        with mock.patch.object(core.gpod.IpodDB, "write", side_effect=core.gpod.GpodError("falla")):
            _p, hecho = self.sincronizar(conf("p"))
        self.assertEqual((hecho["copiados"], hecho["quitados"], len(hecho["fallidos"])), (0, 0, 1))
        self.assertEqual((self.archivos(), self.manifiesto()["piezas"]), (antes, piezas))
        self.cuadra()

    def test_sin_lugar_primero_sale_lo_que_sale(self):
        self.sincronizar(conf(libros="b"))
        real = core.system.space
        with mock.patch.object(videos, "reserva", lambda _r: real(self.montaje)[2] - 100_000), \
                mock.patch.object(core, "ocupa", lambda _r: 1_000_000):
            plan = hablado.sincronizar(self.r, conf("p"), solo_plan=True)[0]
            self.assertEqual((len(plan["agregar"]), len(plan["quitar"])), (3, 3))
            orden = []
            with mock.patch.object(hablado, "_escribir_base", side_effect=lambda r, salen, nuevos, *a, f=hablado._escribir_base:
                                   (orden.append((len(salen), len(nuevos))), f(r, salen, nuevos, *a))):
                self.sincronizar(conf("p"))
        self.assertEqual(orden[0], (3, 0))
        self.assertNotIn("b:1", self.ids())

    def test_sin_su_base_no_se_toca(self):
        self.sincronizar(conf("p"))
        os.remove(self.en_disco("iPod_Control/iTunes/iTunesDB"))
        antes = self.foto()
        with self.assertRaises(hablado.ErrorHablado):
            self.sincronizar(conf())
        self.assertEqual(self.foto(), antes)

    # la música de verdad, con el motor de music-sync

    def musica(self, carpetas):
        from musicsync import engine, library, run
        biblioteca = os.path.join(AUDIO, "musica")
        for n in "AB":
            ruta = os.path.join(biblioteca, n, "X", f"01 - {n}.mp3")
            if not os.path.exists(ruta):
                os.makedirs(os.path.dirname(ruta))
                shutil.copy(audio("a.mp3"), ruta)
        prof = core.profiles.load(self.montaje)
        prof.scope, prof.folders, prof.plays, prof.smart_playlists = "folders", list(carpetas), True, True
        core.profiles.save(self.montaje, prof)
        engine.configure(core.profiles.load(self.montaje), self.montaje, library.Folder(biblioteca), None, jobs=1)
        eventos = []
        self.assertEqual(run.sync("sync", eventos.append), 0, [e for e in eventos if e["event"] == "error"])
        return next(e for e in eventos if e["event"] == "summary")

    def test_la_musica_no_los_toca(self):
        self.musica("AB")
        self.sincronizar(conf("p", "b"))
        self.apple(**{self.ruta("abs:p:e4"): (0, 3000), self.ruta("abs:b:2"): (0, 7000)})
        suyas = {e["ruta"] for e in self.manifiesto()["piezas"].values()}

        def habladas():
            return {p: t for p, t in self.pistas().items() if p in suyas}
        antes, lista = habladas(), self.manifiesto()
        self.assertEqual(sorted(t["va"] for t in antes.values()), [0, 0, 0, 0, 3000, 7000])
        self.rockbox((self.ruta("abs:b:1"), 0.6), (self.ruta("abs:p:e5"), 0.6))
        for carpetas, salen in (("AB", 0), ("A", 1), ("AB", 0)):
            self.assertEqual(self.musica(carpetas)["removed"], salen)
            self.assertEqual((habladas(), self.manifiesto()), (antes, lista))
            self.assertLessEqual(suyas, set(self.archivos()))
        self.assertEqual(len(self.pistas()), 2 + len(suyas))
        plan, _h = self.sincronizar(conf("p", "b"))
        self.assertEqual((len(plan["iguales"]), plan["agregar"], plan["quitar"]), (6, [], []))

    def test_cortado_y_despues_la_musica(self):
        """La música va antes: con archivos a medio registrar, los borra por huérfanos, y lo que sigue los repone."""
        self.musica("AB")
        with mock.patch.object(core.gpod.IpodDB, "write", side_effect=Corte), self.assertRaises(Corte):
            self.sincronizar(conf("p"))
        self.assertEqual(len(self.manifiesto()["entrando"]), 3)
        self.musica("AB")
        self.sincronizar(conf("p"))
        self.assertEqual(len(self.ids()), 3)
        habladas = {p for p, t in self.pistas().items() if t["tipo"] == 4}
        self.assertEqual(habladas, {e["ruta"] for e in self.manifiesto()["piezas"].values()})
        self.assertEqual(len(self.archivos()), 5)


@unittest.skipUnless(HAY_FFMPEG and HAY_MUSIC_SYNC and core.gpod.BACKEND == "libgpod", "the same as above")
class EnIpodSinLibgpod(EnIpod):
    """Lo mismo con gpod_py, el de Windows y macOS."""
    MOTOR = "IpodDB"


if __name__ == "__main__":
    unittest.main()
