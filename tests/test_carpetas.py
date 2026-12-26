# SPDX-FileCopyrightText: 2026 Techthropic
# SPDX-License-Identifier: GPL-3.0-or-later
"""Music chosen from folders on this computer (jellywheel/carpetas.py), without Jellyfin: ticking artists, albums and
.m3u files, what it takes, what gets written to the player's profile, and what stops a sync. The last class syncs for
real, to a folder player and to a fake iPod."""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from entorno import HAY_MUSIC_SYNC, TMP, core

if HAY_MUSIC_SYNC:
    from jellywheel import carpetas, videos
    from musicsync import engine, jellyfin as jf, library, run
FFMPEG = shutil.which("ffmpeg")


def poner(raiz, rel, datos=b"x" * 1000):
    ruta = os.path.join(raiz, *rel.split("/"))
    os.makedirs(os.path.dirname(ruta), exist_ok=True)
    with open(ruta, "wb") as f:
        f.write(datos)
    return ruta


def usar(raiz):
    s = core.settings.load()
    s.source, s.local_path = "local", raiz
    core.settings.save(s)


CANCIONES = ["A/Uno/1.mp3", "A/Uno/2.mp3", "A/Dos/1.mp3", "A/suelta.mp3", "B/Tres/1.mp3", "arriba.mp3"]


@unittest.skipUnless(HAY_MUSIC_SYNC, "music-sync not found")
class ConBiblioteca(unittest.TestCase):
    def setUp(self):
        for ruta in (core.CONF, carpetas.DETALLES):
            if os.path.exists(ruta):
                os.remove(ruta)
        self.raiz = tempfile.mkdtemp(dir=TMP)
        for rel in CANCIONES:
            poner(self.raiz, rel)
        poner(self.raiz, "Listas/Mezcla.m3u8", b"../B/Tres/1.mp3\n../A/Uno/1.mp3\n../no/esta.mp3\n")
        poner(self.raiz, "Listas/Rota.m3u", b"nada.mp3\n")
        usar(self.raiz)
        self.b = carpetas.escanear()

    def sel(self, *entradas, listas=()):
        return carpetas.Seleccion(self.b, {"carpetas": list(entradas), "listas_m3u": list(listas)})

    def nodo(self, entrada):
        for a in self.b.carpetas:
            for n in (a, *a.hijos):
                if n.entrada == entrada:
                    return n
        raise KeyError(entrada)


class Escanear(ConBiblioteca):
    def test_artistas_albumes_y_listas(self):
        self.assertEqual([(c.entrada, [h.entrada for h in c.hijos]) for c in self.b.carpetas],
                         [("A", ["A/Dos", "A/Uno", "A/."]), ("B", ["B/Tres"]), (".", [])])
        self.assertEqual([(li.nombre, li.canciones, li.fuera) for li in self.b.listas],
                         [("Mezcla", ["B/Tres/1.mp3", "A/Uno/1.mp3"], 1), ("Rota", [], 1)])

    def test_sin_carpeta(self):
        usar(os.path.join(self.raiz, "no-existe"))
        with self.assertRaises((OSError, library.LibraryError)):
            carpetas.escanear()

    def test_los_detalles_se_leen_una_vez_por_archivo(self):
        flac = poner(self.raiz, "C/Alb/1.flac")
        with mock.patch.object(carpetas, "_duracion_y_codec", return_value=(100, "flac")) as leer:
            self.assertEqual(carpetas.detalles(carpetas.escanear()), 1)       # (los MP3 no hacen falta)
            b = carpetas.escanear()
            self.assertEqual(b.canciones["C/Alb/1.flac"]["seg"], 100)
            self.assertEqual(carpetas.detalles(b), 0)
            self.assertEqual(leer.call_count, 1)
            os.utime(flac, (1, 1))                                            # (cambió: se lee otra vez)
            self.assertEqual(carpetas.detalles(carpetas.escanear()), 1)

    def test_cache_danada(self):
        os.makedirs(core.CACHE, exist_ok=True)
        for malo in ("{", "[]", json.dumps({"raiz": self.raiz, "canciones": {CANCIONES[0]: [1]}})):
            with open(carpetas.DETALLES, "w", encoding="utf-8") as f:
                f.write(malo)
            self.assertEqual(len(carpetas.escanear().canciones), len(CANCIONES))

    def test_buscar(self):
        for texto, nombre, esta in (("beyonce", "Beyoncé", True), ("ac dc", "AC/DC", True), ("!!!", "!!!", True),
                                    ("uno", "Dos", False)):
            self.assertEqual(carpetas.filtro(texto)(nombre), esta, texto)


class Marcar(ConBiblioteca):
    def test_tres_estados(self):
        s = self.sel("A/Uno")
        self.assertEqual([s.estado(self.nodo(e)) for e in ("A", "A/Uno", "A/Dos", "B")], [None, True, False, False])
        s = self.sel("A")
        self.assertEqual([s.estado(self.nodo(e)) for e in ("A", "A/Uno", "A/.")], [True, True, True])

    def test_quitar_un_album_deja_los_demas(self):
        s = self.sel("A")
        s.alternar(self.nodo("A/Uno"))
        self.assertEqual(s.carpetas, {"A/Dos", "A/."})
        self.assertEqual(set(s.canciones()), {"A/Dos/1.mp3", "A/suelta.mp3"})

    def test_todos_los_albumes_es_el_artista(self):
        s = self.sel("A/Uno", "A/.")
        s.alternar(self.nodo("A/Dos"))
        self.assertEqual(s.carpetas, {"A"})

    def test_artista_a_medias_se_marca_entero_y_luego_se_quita(self):
        s = self.sel("A/Uno", "B")
        s.alternar(self.nodo("A"))
        self.assertEqual(s.carpetas, {"A", "B"})
        s.alternar(self.nodo("A"))
        self.assertEqual(s.carpetas, {"B"})

    def test_un_nombre_que_empieza_igual_no_es_suyo(self):
        poner(self.raiz, "A bis/Uno/1.mp3")
        self.b = carpetas.escanear()
        s = self.sel("A")
        self.assertNotIn("A bis/Uno/1.mp3", s.canciones())
        s.alternar(self.nodo("A bis"))
        s.alternar(self.nodo("A"))
        self.assertEqual(s.carpetas, {"A bis"})

    def test_canciones_y_lo_que_falta(self):
        s = self.sel("A/Uno", "Se fue", listas=["Listas/Mezcla.m3u8", "Listas/Rota.m3u", "x.m3u"])
        self.assertEqual(set(s.canciones()), {"A/Uno/1.mp3", "A/Uno/2.mp3", "B/Tres/1.mp3"})
        self.assertEqual(s.faltan(), ["Se fue", "Listas/Rota.m3u", "x.m3u"])
        for e in s.faltan():
            s.quitar(e)
        self.assertEqual(s.valores(), {"carpetas": ["A/Uno"], "listas_m3u": ["Listas/Mezcla.m3u8"]})


class Revisar(ConBiblioteca):
    """Lo que avisa el ícono antes de llamar a music-sync."""

    def c(self, *entradas, listas=()):
        return {"modo": core.CARPETAS, "carpetas": list(entradas), "listas_m3u": list(listas)}

    def test_todo_esta(self):
        carpetas.revisar(self.c("A", "B/Tres", ".", "A/.", listas=["Listas/Mezcla.m3u8"]))

    def test_falta_algo(self):
        for c in (self.c("A", "Se fue"), self.c("A", listas=["Listas/otra.m3u"])):
            with self.assertRaises(core.SinSeleccion):
                carpetas.revisar(c)

    def test_carpeta_de_la_musica_desconectada(self):
        os.rename(self.raiz, self.raiz + "-fuera")
        with self.assertRaisesRegex(core.SinSeleccion, "music folder isn't there"):
            carpetas.revisar(self.c("A"))


@unittest.skipUnless(HAY_MUSIC_SYNC, "music-sync not found")
class Modo(unittest.TestCase):
    def test_sin_el_campo_es_jellyfin(self):
        self.assertEqual(core.modo(core.conf_de({"r": {"listas": ["a"]}}, "r")), core.JELLYFIN)
        self.assertFalse(core.seleccion_vacia(core.conf_de({"r": {"listas": ["a"]}}, "r")))

    def test_la_seleccion_del_otro_modo_no_cuenta(self):
        c = {**core.POR_DEFECTO, "listas": ["a"], "favoritos": True, "modo": core.CARPETAS}
        self.assertTrue(core.seleccion_vacia(c))
        c = {**core.POR_DEFECTO, "carpetas": ["A"], "listas_m3u": ["x.m3u"]}
        self.assertTrue(core.seleccion_vacia(c))

    def test_una_seleccion_danada_es_ninguna(self):
        for v in (None, "A", {"A": 1}, [None, "", 3]):
            self.assertTrue(core.seleccion_vacia({**core.POR_DEFECTO, "modo": core.CARPETAS, "carpetas": v}), v)

    def test_sin_videos_en_carpetas(self):
        c = {**core.POR_DEFECTO, "videos": True, "video_listas": ["v"]}
        self.assertTrue(videos.activo(c))
        self.assertFalse(videos.activo({**c, "modo": core.CARPETAS}))


def sin_jellyfin(*_a, **_k):
    raise AssertionError("Jellyfin was called")


@unittest.skipUnless(HAY_MUSIC_SYNC and FFMPEG, "music-sync or ffmpeg not found")
class DePuntaAPunta(ConBiblioteca):
    """Elegir, sincronizar, cambiar de selección y de modo, con el perfil que escribe aplicar_seleccion."""

    @classmethod
    def setUpClass(cls):
        mp3 = os.path.join(TMP, "tono.mp3")
        subprocess.run([FFMPEG, "-loglevel", "error", "-y", "-f", "lavfi", "-i", "sine=duration=1", "-b:a", "64k", mp3],
                       check=True)
        with open(mp3, "rb") as f:
            cls.mp3 = f.read()

    def preparar(self, ipod):
        for rel in CANCIONES:
            poner(self.raiz, rel, self.mp3)
        self.montaje = tempfile.mkdtemp(dir=TMP)
        prof = core.profiles.new_profile("Prueba", "ipod" if ipod else "plain")
        prof.ipod, prof.ipod_model, prof.plays, prof.scope = ipod, "MA146" if ipod else "", False, "playlists"
        prof.sound_check, prof.playlist_ids, prof.reserve_mb = False, ["original"], 5
        core.profiles.save(self.montaje, prof)
        self.r = {"id": prof.id, "nombre": "Prueba", "ipod": ipod, "conectado": True, "montaje": self.montaje}
        for nombre in ("connect", "user_id", "items", "get", "send"):
            parche = mock.patch.object(jf, nombre, sin_jellyfin)
            parche.start()
            self.addCleanup(parche.stop)

    def sincronizar(self):
        """Como el ícono: revisar, escribir la selección en el perfil y correr music-sync. Devuelve su código."""
        c = core.conf_de(core.cargar_conf(), self.r["id"])
        core.aplicar_seleccion(self.r, c)
        engine.configure(core.profiles.load(self.montaje), self.montaje, library.Folder(self.raiz),
                         {"urls": ["x"], "api_key": "k"}, jobs=2)
        return run.sync("sync", lambda _e: None)

    def cuantas(self):
        return sum(n.endswith(".mp3") for _r, _d, ns in os.walk(self.montaje) for n in ns)

    def recorrido(self, ipod):
        self.preparar(ipod)
        pid = self.r["id"]
        core.cambiar(pid, configurado=True, modo=core.CARPETAS, carpetas=["A"], listas_m3u=["Listas/Mezcla.m3u8"])
        self.assertEqual(self.sincronizar(), 0)
        self.assertEqual(self.cuantas(), 5)                       # (las 4 de A y la de B que está en la lista)
        prof = core.perfil_en_disco(self.r)
        self.assertEqual((prof.scope, prof.playlist_ids, prof.favourites, prof.reserve_mb), ("folders", [], False, 5))
        # Se le agrega un álbum al artista: va, sin volver a elegir
        poner(self.raiz, "A/Nuevo/1.mp3", self.mp3)
        self.assertEqual(self.sincronizar(), 0)
        self.assertEqual(self.cuantas(), 6)
        # Otra selección
        core.cambiar(pid, carpetas=["B", "."], listas_m3u=[])
        self.assertEqual(self.sincronizar(), 0)
        self.assertEqual(self.cuantas(), 2)
        # Algo elegido ya no está: no cambia nada
        core.cambiar(pid, carpetas=["A", "Se fue"])
        self.assertEqual(self.sincronizar(), 2)
        self.assertEqual(self.cuantas(), 2)
        # Pasar a Jellyfin sin nada elegido allá no toca ni el perfil
        core.cambiar(pid, modo=core.JELLYFIN)
        with self.assertRaises(core.SinSeleccion):
            self.sincronizar()
        self.assertEqual(core.perfil_en_disco(self.r).scope, "folders")
        # Con listas elegidas, el perfil queda como siempre, y lo de carpetas se conserva en CONF
        core.cambiar(pid, listas=["l1"])
        core.aplicar_seleccion(self.r, core.conf_de(core.cargar_conf(), pid))
        prof = core.perfil_en_disco(self.r)
        self.assertEqual((prof.scope, prof.playlist_ids, prof.folders, prof.m3u_files), ("playlists", ["l1"], [], []))
        self.assertEqual(core.conf_de(core.cargar_conf(), pid)["carpetas"], ["A", "Se fue"])

    def test_reproductor_de_carpetas(self):
        self.recorrido(False)

    def test_ipod(self):
        self.recorrido(True)

    def test_soltar_devuelve_el_perfil(self):
        """También si lo que se guardó es de antes de que hubiera modo carpetas."""
        for viejo in (False, True):
            self.preparar(False)
            pid = self.r["id"]
            core.cambiar(pid, configurado=True, modo=core.CARPETAS, carpetas=["A"])
            core.aplicar_seleccion(self.r, core.conf_de(core.cargar_conf(), pid))
            if viejo:
                original = core.cargar_conf()[pid]["perfil_original"]
                core.cambiar(pid, perfil_original={k: v for k, v in original.items()
                                                   if k not in ("folders", "m3u_files")})
            core.soltar(self.r)
            prof = core.perfil_en_disco(self.r)
            self.assertEqual((prof.scope, prof.playlist_ids, prof.folders, prof.m3u_files),
                             ("playlists", ["original"], [], []))


@unittest.skipUnless(HAY_MUSIC_SYNC, "music-sync not found")
class Espacio(ConBiblioteca):
    def test_una_cancion_repetida_cuenta_una_vez_y_los_videos_ocupan(self):
        medida = {"capacidad": 10**9, "otros": 1000, "videos": 5000, "fecha": "2026-01-01",
                  "perfil": {**core.PERFIL_SUPUESTO, "ipod": False, "reserve_mb": 0, "arte_menus": 0}}
        with mock.patch.object(core, "medida_de", return_value=medida):
            canciones = self.sel("A/Uno", listas=["Listas/Mezcla.m3u8"]).canciones()
            o = core.ocupacion_de({}, canciones, videos_fijos=True)
            self.assertEqual((o["canciones"], o["otros"]), (3, 6000))
            self.assertEqual(core.ocupacion_de({}, canciones)["otros"], 1000)


if __name__ == "__main__":
    unittest.main()
