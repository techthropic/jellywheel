# SPDX-FileCopyrightText: 2026 Techthropic
# SPDX-License-Identifier: GPL-3.0-or-later
"""Music videos on a player (jellywheel/videos.py): what is chosen, the titles, the plan (it only ever removes what
Jellywheel copied), copying with its own list on the player, the cache and the ffmpeg recipe. Jellyfin is a stand-in;
the "player" is a temporary folder."""
import json
import os
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest import mock

from entorno import HAY_MUSIC_SYNC, TMP, core  # noqa: F401
from jellywheel import videos

HAY_FFMPEG = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None


def item(iid, nombre, tipo="MusicVideo", artistas=(), seg=200, etag="e1", cartel="c1", ruta=None):
    return {"Id": iid, "Name": nombre, "Type": tipo, "MediaType": "Video", "Artists": list(artistas),
            "RunTimeTicks": seg * 10_000_000, "Etag": etag, "ImageTags": {"Primary": cartel} if cartel else {},
            "ProductionYear": 2020, "Album": "",
            "MediaSources": [{"Path": ruta or f"/media/videoclips/{iid}.mkv", "Size": 50_000_000}]}


def datos(listas=(), favoritos=None, bibs=None):
    bibs = bibs if bibs is not None else [{"id": "mv", "nombre": "Videoclips", "tipo": "musicvideos"},
                                          {"id": "yt", "nombre": "YouTube", "tipo": "movies"}]
    return {"listas": list(listas), "bibliotecas": bibs, "favoritos": favoritos or {}}


class Titulos(unittest.TestCase):
    def test_videoclip_usa_solo_el_primer_artista(self):
        v = videos.video(item("a", "Marea alta", artistas=["Faro Sur", "FaroSurVEVO"]))
        self.assertEqual(v["titulo"], "Faro Sur – Marea alta")
        self.assertEqual(v["artista"], "Faro Sur")

    def test_otro_video_usa_el_nombre(self):
        v = videos.video(item("b", "Adele - Rolling in the Deep", tipo="Movie", artistas=["Adele"]))
        self.assertEqual(v["titulo"], "Adele - Rolling in the Deep")

    def test_videoclip_sin_artista(self):
        self.assertEqual(videos.video(item("c", "Solo")).get("titulo"), "Solo")

    def test_nombre_de_archivo_para_fat32(self):
        self.assertEqual(videos.nombre_archivo('AC/DC: "Back" <in> Black?*|'), "AC-DC - Back in Black")
        self.assertEqual(videos.nombre_archivo("...  "), "video")
        self.assertEqual(videos.nombre_archivo("Fin."), "Fin")
        self.assertEqual(videos.nombre_archivo("Ha*Ash"), "Ha-Ash")
        self.assertLessEqual(len(videos.nombre_archivo("x" * 500)), 120)


class Seleccion(unittest.TestCase):
    def setUp(self):
        a, b, c = (videos.video(item(i, i.upper())) for i in "abc")
        self.d = datos(listas=[{"id": "L1", "nombre": "Clips", "videos": [a, b], "cuantos": 2}],
                       favoritos={"mv": [b, c], "yt": [videos.video(item("y", "Y", tipo="Movie"))]})

    def test_apagado_no_elige_nada(self):
        self.assertEqual(videos.seleccion({"videos": False, "video_listas": ["L1"]}, self.d), {})
        self.assertFalse(videos.activo({"videos": False, "video_listas": ["L1"]}))

    def test_listas_y_favoritos_de_videoclips_sin_repetir(self):
        c = {"videos": True, "video_listas": ["L1"], "video_favoritos": True}
        self.assertEqual(list(videos.seleccion(c, self.d)), ["a", "b", "c"])    # (sin los de YouTube: por defecto)

    def test_bibliotecas_elegidas(self):
        c = {"videos": True, "video_listas": [], "video_favoritos": True, "video_bibliotecas": ["yt", "borrada"]}
        self.assertEqual(list(videos.seleccion(c, self.d)), ["y"])

    def test_lista_faltante(self):
        c = {"videos": True, "video_listas": ["L1", "L9"]}
        self.assertEqual(videos.listas_faltantes(c, self.d), ["L9"])

    def test_activo(self):
        self.assertTrue(videos.activo({"videos": True, "video_listas": ["L1"]}))
        self.assertFalse(videos.activo({"videos": True, "video_listas": [], "video_favoritos": False}))


class ListasDeMusica(unittest.TestCase):
    def test_las_listas_de_video_no_son_de_musica(self):
        pls = [{"Id": "m", "Name": "Música", "MediaType": "Audio"}, {"Id": "v", "Name": "Clips", "MediaType": "Video"},
               {"Id": "o", "Name": "Vieja"}]
        with mock.patch.object(core, "jf") as jf, mock.patch.object(core, "settings"):
            jf.items.side_effect = lambda cfg, uid, **q: pls if q.get("IncludeItemTypes") == "Playlist" else []
            jf.natural_key.side_effect = lambda s: s
            ids = [l["id"] for l in core.listas_jellyfin(con_tamano=False)]
        self.assertEqual(ids, [core.FAVORITOS, "m", "o"])

    def test_datos_jellyfin_solo_listas_de_video(self):
        pls = [{"Id": "m", "Name": "Música", "MediaType": "Audio"},
               {"Id": "v", "Name": "Clips", "MediaType": "Video", "ChildCount": 1}]
        vistas = [{"Id": "mv", "Name": "Videoclips", "CollectionType": "musicvideos"},
                  {"Id": "mu", "Name": "Music", "CollectionType": "music"},
                  {"Id": "tv", "Name": "Shows", "CollectionType": "tvshows"}]

        def items(cfg, uid, **q):
            if q.get("IncludeItemTypes") == "Playlist":
                return pls
            return [item("f", "Fav", artistas=["X"])] if q.get("ParentId") == "mv" else []

        def get(cfg, ruta, **q):
            return {"Items": vistas} if ruta == "/UserViews" else {"Items": [item("a", "A", artistas=["X"])]}
        with mock.patch.object(videos, "_conexion", return_value=({}, "u")), \
                mock.patch.object(core.jf, "items", items), mock.patch.object(core.jf, "get", get):
            d = videos.datos_jellyfin()
        self.assertEqual([l["id"] for l in d["listas"]], ["v"])
        self.assertEqual([b["id"] for b in d["bibliotecas"]], ["mv"])
        self.assertEqual([v["id"] for v in d["favoritos"]["mv"]], ["f"])


class RutaLocal(unittest.TestCase):
    def test_encuentra_el_final_de_la_ruta_del_servidor(self):
        raiz = tempfile.mkdtemp(dir=TMP)
        os.makedirs(os.path.join(raiz, "videoclips", "Faro Sur"))
        archivo = os.path.join(raiz, "videoclips", "Faro Sur", "x.mkv")
        open(archivo, "w").close()
        self.assertEqual(videos.ruta_local("/media/videoclips/Faro Sur/x.mkv", [raiz]), archivo)
        self.assertIsNone(videos.ruta_local("/media/otra/y.mkv", [raiz]))


class ConReproductor(unittest.TestCase):
    """Un reproductor de mentira (carpeta temporal) con espacio de sobra salvo que la prueba diga otra cosa."""

    def setUp(self):
        self.montaje = tempfile.mkdtemp(dir=TMP, prefix="ipod-")
        self.r = {"id": "rep", "nombre": "iPod", "montaje": self.montaje}
        self.cache = tempfile.mkdtemp(dir=TMP, prefix="cache-")
        self.parches = [mock.patch.object(videos, "CACHE_VIDEOS", self.cache),
                        mock.patch.object(core, "perfil_en_disco", return_value=None),
                        mock.patch.object(core.system, "space", return_value=(30e9, 1e9, 29e9))]
        for p in self.parches:
            p.start()

    def tearDown(self):
        for p in self.parches:
            p.stop()

    def poner(self, rel, contenido=b"x" * 5000):
        ruta = os.path.join(self.montaje, rel)
        os.makedirs(os.path.dirname(ruta), exist_ok=True)
        with open(ruta, "wb") as f:
            f.write(contenido)
        return ruta

    def convertido(self, v):
        ruta = videos.ruta_cache(v)
        os.makedirs(os.path.dirname(ruta), exist_ok=True)
        with open(ruta, "wb") as f:
            f.write(b"m4v " + v["id"].encode() * 100)
        return ruta


class Reproductor(ConReproductor):
    def test_la_primera_vez_no_borra_nada(self):
        ajeno = self.poner(f"{videos.CARPETA}/Mío.m4v")
        p = videos.planear(self.r, {}, {})
        self.assertEqual(p["quitar"], [])
        videos.aplicar(self.r, p, {})
        self.assertTrue(os.path.exists(ajeno))

    def test_copia_y_anota(self):
        v = videos.video(item("a", "Marea alta", artistas=["Faro Sur"]))
        self.convertido(v)
        p = videos.planear(self.r, {"a": v}, {})
        self.assertEqual([x["id"] for x in p["agregar"]], ["a"])
        hecho = videos.aplicar(self.r, p, {})
        self.assertEqual(hecho["copiados"], 1)
        rel = f"{videos.CARPETA}/Faro Sur – Marea alta.m4v"
        self.assertTrue(os.path.isfile(os.path.join(self.montaje, rel)))
        m = videos.leer_manifiesto(self.montaje)
        self.assertEqual(m["a"]["ruta"], rel)
        self.assertEqual(m["a"]["clave"], videos.clave(v))
        self.assertEqual([n for n in os.listdir(os.path.join(self.montaje, videos.CARPETA))
                          if not n.endswith(".m4v")], [])        # (sin temporales)
        p2 = videos.planear(self.r, {"a": v})
        self.assertEqual((p2["agregar"], p2["reemplazar"], p2["iguales"]), ([], [], ["a"]))

    def test_no_pisa_un_archivo_ajeno_con_el_mismo_nombre(self):
        ajeno = self.poner(f"{videos.CARPETA}/Faro Sur – Marea alta.m4v", b"del usuario")
        v = videos.video(item("a", "Marea alta", artistas=["Faro Sur"]))
        self.convertido(v)
        videos.aplicar(self.r, videos.planear(self.r, {"a": v}, {}), {})
        with open(ajeno, "rb") as f:
            self.assertEqual(f.read(), b"del usuario")
        self.assertEqual(videos.leer_manifiesto(self.montaje)["a"]["ruta"],
                         f"{videos.CARPETA}/Faro Sur – Marea alta (2).m4v")

    def test_quita_solo_lo_suyo(self):
        v = videos.video(item("a", "A", artistas=["X"]))
        self.convertido(v)
        videos.aplicar(self.r, videos.planear(self.r, {"a": v}, {}), {})
        ajeno = self.poner(f"{videos.CARPETA}/Mío.m4v")
        p = videos.planear(self.r, {})
        self.assertEqual([i for i, _e in p["quitar"]], ["a"])
        hecho = videos.aplicar(self.r, p, videos.leer_manifiesto(self.montaje))
        self.assertEqual(hecho["quitados"], 1)
        self.assertEqual(os.listdir(os.path.join(self.montaje, videos.CARPETA)), ["Mío.m4v"])
        self.assertTrue(os.path.exists(ajeno))
        self.assertEqual(videos.leer_manifiesto(self.montaje), {})

    def test_manifiesto_que_se_sale_del_reproductor_no_borra_afuera(self):
        afuera = os.path.join(TMP, "no-tocar.m4v")
        open(afuera, "w").close()
        m = {"z": {"ruta": "../no-tocar.m4v", "clave": "k"}}
        videos.aplicar(self.r, videos.planear(self.r, {}, m), m)
        self.assertTrue(os.path.exists(afuera))

    def test_cambio_de_etag_reemplaza(self):
        v1 = videos.video(item("a", "A", artistas=["X"], etag="1"))
        self.convertido(v1)
        videos.aplicar(self.r, videos.planear(self.r, {"a": v1}, {}), {})
        v2 = videos.video(item("a", "A", artistas=["X"], etag="2"))
        self.convertido(v2)
        p = videos.planear(self.r, {"a": v2})
        self.assertEqual([x["id"] for x in p["reemplazar"]], ["a"])
        videos.aplicar(self.r, p, videos.leer_manifiesto(self.montaje))
        self.assertEqual(os.listdir(os.path.join(self.montaje, videos.CARPETA)), ["X – A.m4v"])
        self.assertEqual(videos.leer_manifiesto(self.montaje)["a"]["clave"], videos.clave(v2))

    def test_lo_que_no_cabe_no_se_copia(self):
        grande = videos.video(item("g", "G", seg=3600))          # sin convertir: ~400 MB estimados
        chico = videos.video(item("c", "C", seg=10))
        with mock.patch.object(core.system, "space", return_value=(30e9, 29e9, 1024 * 2**20 + 50_000_000)):
            p = videos.planear(self.r, {"g": grande, "c": chico}, {})
        self.assertEqual([x["id"] for x in p["no_caben"]], ["g"])
        self.assertEqual([x["id"] for x in p["agregar"]], ["c"])

    def test_un_video_que_falla_no_para_los_demas(self):
        a = videos.video(item("a", "A", artistas=["X"]))
        b = videos.video(item("b", "B", artistas=["X"]))
        self.convertido(b)

        def convertir(v, *_a, **_k):
            if v["id"] == "a":
                raise videos.ErrorVideo("dañado")
            return videos.ruta_cache(v)
        with mock.patch.object(videos, "convertir", convertir):
            hecho = videos.aplicar(self.r, videos.planear(self.r, {"a": a, "b": b}, {}), {})
        self.assertEqual(hecho["copiados"], 1)
        self.assertEqual(hecho["fallidos"], [("X – A", "dañado")])

    def test_otro_reproductor_en_el_montaje_para_todo(self):
        a = videos.video(item("a", "A", artistas=["X"]))
        self.convertido(a)
        with mock.patch.object(core, "perfil_en_disco", side_effect=core.OtroReproductor("otro")):
            with self.assertRaises(core.OtroReproductor):
                videos.aplicar(self.r, videos.planear(self.r, {"a": a}, {}), {})
        self.assertFalse(os.path.exists(os.path.join(self.montaje, videos.CARPETA)))

    def test_manifiesto_danado_no_cambia_nada(self):
        self.poner(videos.MANIFIESTO, b"{roto")
        with self.assertRaises(OSError):
            videos.leer_manifiesto(self.montaje)

    def test_restos_de_una_copia_cortada(self):
        resto = self.poner(f"{videos.CARPETA}/X – A.m4v.jellywheel-part")
        ajeno = self.poner(f"{videos.CARPETA}/otro.part")
        videos.aplicar(self.r, videos.planear(self.r, {}, {}), {})
        self.assertFalse(os.path.exists(resto))
        self.assertTrue(os.path.exists(ajeno))


class ListasDeVideo(ConReproductor):
    """The chosen video playlists as .m3u8 files in a folder of their own, next to the videos."""

    def setUp(self):
        super().setUp()
        self.v = {i: videos.video(item(i, n, artistas=["X"], seg=61)) for i, n in
                  (("a", "Uno"), ("b", "Dos\nlíneas"), ("c", "Tres"))}
        for v in self.v.values():
            self.convertido(v)
        self.c = {"videos": True, "video_listas": ["l1", "l2"]}

    def sincronizar(self, listas, c=None):
        d = datos([{"id": i, "nombre": n, "videos": [self.v[x] for x in xs]} for i, n, xs in listas])
        with mock.patch.object(videos, "_conexion", return_value=({}, "u")), \
             mock.patch.object(videos, "datos_jellyfin", return_value=d), \
             mock.patch.object(core.system, "flush_to_disk"):
            return videos.sincronizar(self.r, c or self.c)[1]

    def leer(self, nombre):
        with open(os.path.join(self.montaje, videos.CARPETA_LISTAS, nombre), encoding="utf-8") as f:
            return f.read().splitlines()

    def listas(self):
        carpeta = os.path.join(self.montaje, videos.CARPETA_LISTAS)
        return sorted(os.listdir(carpeta)) if os.path.isdir(carpeta) else []

    def test_en_el_orden_de_jellyfin_y_con_repetidos(self):
        hecho = self.sincronizar([("l1", "Clips: lo/nuevo", "bab"), ("l2", "Otra", "c")])
        self.assertEqual(hecho["fallidos"], [])
        self.assertEqual(self.listas(), ["Clips - lo-nuevo.m3u8", "Otra.m3u8"])
        m = videos.leer_manifiesto(self.montaje)
        self.assertEqual(self.leer("Clips - lo-nuevo.m3u8"),
                         ["#EXTM3U", "#EXTINF:61,X – Dos líneas", "/" + m["b"]["ruta"], "#EXTINF:61,X – Uno",
                          "/" + m["a"]["ruta"], "#EXTINF:61,X – Dos líneas", "/" + m["b"]["ruta"]])
        self.assertFalse(os.path.exists(os.path.join(self.montaje, "Playlists")))

    def test_sin_cambios_no_escribe(self):
        self.sincronizar([("l1", "A", "ab"), ("l2", "B", "c")])
        with mock.patch.object(videos, "_escribir") as e, mock.patch.object(videos, "_guardar_json") as g:
            self.sincronizar([("l1", "A", "ab"), ("l2", "B", "c")])
        e.assert_not_called()
        g.assert_not_called()

    def test_una_lista_ajena_no_se_toca(self):
        ajena = self.poner(f"{videos.CARPETA_LISTAS}/A.m3u8", b"mia")
        self.sincronizar([("l1", "A", "a"), ("l2", "B", "c")])
        self.assertEqual(self.listas(), ["A (2).m3u8", "A.m3u8", "B.m3u8"])
        self.sincronizar([("l1", "A", "ab"), ("l2", "B", "c")])
        self.assertEqual(len(self.leer("A (2).m3u8")), 5)
        self.sincronizar([("l1", "A", "a"), ("l2", "B", "c")], {**self.c, "video_listas": [], "video_favoritos": True})
        self.assertEqual(self.listas(), ["A.m3u8"])
        with open(ajena, "rb") as f:
            self.assertEqual(f.read(), b"mia")

    def test_quitar_renombrar_e_intercambiar(self):
        self.sincronizar([("l1", "A", "a"), ("l2", "B", "c")])
        self.sincronizar([("l1", "B", "a"), ("l2", "A", "c")])
        self.assertEqual(self.listas(), ["A.m3u8", "B.m3u8"])
        self.assertIn("X – Tres", self.leer("A.m3u8")[1])
        self.sincronizar([("l1", "Nuevo", "a"), ("l2", "A", "c")], {**self.c, "video_listas": ["l1"]})
        self.assertEqual(self.listas(), ["Nuevo.m3u8"])
        self.sincronizar([("l1", "Nuevo", ""), ("l2", "A", "c")], {**self.c, "video_listas": ["l1"]})
        self.assertFalse(os.path.exists(os.path.join(self.montaje, videos.CARPETA_LISTAS)))

    def test_dos_con_el_mismo_nombre(self):
        self.sincronizar([("l1", "A", "a"), ("l2", "a", "c")])
        self.assertEqual(self.listas(), ["A.m3u8", "a (2).m3u8"])
        self.sincronizar([("l1", "A", "a"), ("l2", "a", "c")])
        self.assertEqual(self.listas(), ["A.m3u8", "a (2).m3u8"])

    def test_solo_lo_que_esta_en_el_reproductor(self):
        os.remove(videos.ruta_cache(self.v["b"]))
        with mock.patch.object(videos, "convertir", side_effect=lambda v, *_a, **_k: self._convertir(v)):
            hecho = self.sincronizar([("l1", "A", "ab"), ("l2", "B", "b")])
        self.assertEqual(len(hecho["fallidos"]), 1)
        self.assertEqual(self.listas(), ["A.m3u8"])
        self.assertEqual(len(self.leer("A.m3u8")), 3)

    def _convertir(self, v):
        if v["id"] == "b":
            raise videos.ErrorVideo("no")
        return videos.ruta_cache(v)

    def test_un_manifiesto_que_apunta_afuera_no_borra(self):
        otra = self.poner("Playlists/Mia.m3u8")
        afuera = self.poner(f"{videos.CARPETA_LISTAS}/x.txt")
        videos._guardar_json(self.montaje, videos.MANIFIESTO_LISTAS, {"version": 1, "listas": {
            i: {"ruta": rel, "huellas": [videos._huella(b"x" * 5000)]} for i, rel in (
                ("z", "Playlists/Mia.m3u8"), ("y", f"{videos.CARPETA_LISTAS}/../Playlists/Mia.m3u8"),
                ("x", f"{videos.CARPETA_LISTAS}/x.txt"))}})
        self.sincronizar([("l1", "A", "a"), ("l2", "B", "c")])
        self.assertTrue(os.path.exists(otra) and os.path.exists(afuera))

    def test_una_lista_cambiada_a_mano_ya_no_es_de_jellywheel(self):
        dos = [("l1", "A", "a"), ("l2", "B", "c")]
        self.sincronizar(dos)
        for n in ("A", "B"):
            self.poner(f"{videos.CARPETA_LISTAS}/{n}.m3u8", b"a mano")
        self.sincronizar([("l1", "A", "ab"), ("l2", "B", "c")], {**self.c, "video_listas": ["l1"]})
        self.assertEqual(self.listas(), ["A (2).m3u8", "A.m3u8", "B.m3u8"])
        self.assertEqual((self.leer("A.m3u8"), self.leer("B.m3u8")), (["a mano"], ["a mano"]))
        self.assertEqual(len(self.leer("A (2).m3u8")), 5)

    def test_un_corte_al_escribir_no_la_deja_huerfana(self):
        self.sincronizar([("l1", "A", "a"), ("l2", "B", "c")])
        real = videos._escribir

        def cortar(ruta, contenido):
            if ruta.endswith(".m3u8"):
                self.poner(f"{videos.CARPETA_LISTAS}/.tmp-x{videos.RESTO}")
                raise OSError("sin corriente")
            real(ruta, contenido)
        with mock.patch.object(videos, "_escribir", side_effect=cortar):
            self.assertEqual(len(self.sincronizar([("l1", "A", "ab"), ("l2", "B", "c")])["fallidos"]), 1)
        self.assertEqual(len(self.leer("A.m3u8")), 3)                     # (sigue la de antes, completa)
        self.sincronizar([("l1", "A", "ab"), ("l2", "B", "c")])
        self.assertEqual(self.listas(), ["A.m3u8", "B.m3u8"])             # (sin repetir ni restos)
        self.assertEqual(len(self.leer("A.m3u8")), 5)

    def test_si_la_lista_falla_los_videos_quedan(self):
        self.poner(".jellywheel/video-playlists.json", b"{roto")
        hecho = self.sincronizar([("l1", "A", "a"), ("l2", "B", "c")])
        self.assertEqual((hecho["copiados"], len(hecho["fallidos"])), (2, 1))
        self.assertEqual(self.listas(), [])



@unittest.skipUnless(HAY_FFMPEG and HAY_MUSIC_SYNC, "needs ffmpeg and music-sync")
class ModoApple(unittest.TestCase):
    """Videos también en el firmware de Apple: un iPod de mentira con la base que crea libgpod."""

    @classmethod
    def setUpClass(cls):
        cls.clip = os.path.join(tempfile.mkdtemp(dir=TMP), "clip.m4v")
        r = subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=320x240:d=1", "-f",
                            "lavfi", "-i", "sine=d=1", "-c:v", "libx264", "-profile:v", "baseline", "-c:a", "aac",
                            "-shortest", "-f", "ipod", cls.clip], capture_output=True)
        if r.returncode:
            raise unittest.SkipTest("ffmpeg can't make an .m4v (libx264)")

    def setUp(self):
        self.montaje = tempfile.mkdtemp(dir=TMP, prefix="ipod-")
        db = core.gpod.IpodDB(self.montaje, "MA146")
        db.write()
        db.close()
        self.r = {"id": "rep-apple", "nombre": "iPod", "montaje": self.montaje, "ipod": True}
        self.cache = tempfile.mkdtemp(dir=TMP, prefix="cache-")
        self.parches = [mock.patch.object(videos, "CACHE_VIDEOS", self.cache),
                        mock.patch.object(core, "CACHE", self.cache),
                        mock.patch.object(core, "perfil_en_disco", return_value=None),
                        mock.patch.object(core.system, "space", return_value=(30e9, 1e9, 29e9))]
        for p in self.parches:
            p.start()
        self.v = videos.video(item("a", "Marea alta", artistas=["Faro Sur"]))
        os.makedirs(self.cache, exist_ok=True)
        shutil.copy(self.clip, videos.ruta_cache(self.v))

    def tearDown(self):
        for p in self.parches:
            p.stop()

    def pistas(self):
        db = core.gpod.IpodDB(self.montaje, "MA146", create=False)
        try:
            return {tr.path: (tr.is_video, tr.title if hasattr(tr, "title") else None, tr.artist)
                    for tr in db.tracks()}
        finally:
            db.close()

    def sincronizar(self, elegidos, apple):
        m = videos.leer_manifiesto(self.montaje)
        p = videos.planear(self.r, elegidos, m, apple=apple)
        return p, videos.aplicar(self.r, p, m)

    def test_modo_apple_solo_en_un_ipod_con_la_base(self):
        c = {"videos": True, "video_apple": True}
        self.assertTrue(videos.modo_apple(self.r, c))
        self.assertFalse(videos.modo_apple({**self.r, "ipod": False}, c))
        self.assertFalse(videos.modo_apple(self.r, {"videos": True}))

    def test_una_sola_copia_registrada_como_video(self):
        _p, hecho = self.sincronizar({"a": self.v}, apple=True)
        self.assertEqual((hecho["copiados"], hecho["fallidos"]), (1, []))
        e = videos.leer_manifiesto(self.montaje)["a"]
        self.assertTrue(e["apple"])
        self.assertRegex(e["ruta"], r"^iPod_Control/Music/F\d\d/[A-Z]{4}\.m4v$")
        self.assertTrue(os.path.isfile(os.path.join(self.montaje, e["ruta"])))
        self.assertFalse(os.path.exists(os.path.join(self.montaje, videos.CARPETA)))
        pistas = self.pistas()
        self.assertEqual(pistas[e["ruta"]][0], True)
        self.assertEqual(pistas[e["ruta"]][2], "Faro Sur")
        self.assertEqual(len(os.listdir(os.path.join(self.cache, "itunesdb", "rep-apple"))), 1)   # (respaldo)

    def test_la_lista_sigue_al_video_al_cambiar_de_modo(self):
        d = datos([{"id": "l1", "nombre": "A", "videos": [self.v]}])
        lista = os.path.join(self.montaje, videos.CARPETA_LISTAS, "A.m3u8")
        for apple in (True, False):
            with mock.patch.object(videos, "_conexion", return_value=({}, "u")), \
                 mock.patch.object(videos, "datos_jellyfin", return_value=d):
                _p, hecho = videos.sincronizar(self.r, {"videos": True, "video_listas": ["l1"], "video_apple": apple})
            self.assertEqual(hecho["fallidos"], [])
            rel = videos.leer_manifiesto(self.montaje)["a"]["ruta"]
            self.assertEqual(rel.startswith("iPod_Control/Music/F"), apple)
            with open(lista, encoding="utf-8") as f:
                self.assertEqual(f.read().splitlines()[2], "/" + rel)

    def test_cambiar_de_modo_mueve_el_video(self):
        self.sincronizar({"a": self.v}, apple=False)
        en_carpeta = videos.leer_manifiesto(self.montaje)["a"]["ruta"]
        p, hecho = self.sincronizar({"a": self.v}, apple=True)
        self.assertEqual([x["id"] for x in p["reemplazar"]], ["a"])
        self.assertFalse(os.path.exists(os.path.join(self.montaje, en_carpeta)))
        e = videos.leer_manifiesto(self.montaje)["a"]
        self.assertTrue(e["apple"])
        self.assertIn(e["ruta"], self.pistas())
        p, hecho = self.sincronizar({"a": self.v}, apple=False)          # y de vuelta
        self.assertEqual(self.pistas(), {})
        self.assertFalse(os.path.exists(os.path.join(self.montaje, e["ruta"])))
        self.assertFalse(videos.leer_manifiesto(self.montaje)["a"].get("apple"))

    def test_quitar_saca_de_la_base_y_borra(self):
        self.sincronizar({"a": self.v}, apple=True)
        rel = videos.leer_manifiesto(self.montaje)["a"]["ruta"]
        _p, hecho = self.sincronizar({}, apple=True)
        self.assertEqual(hecho["quitados"], 1)
        self.assertEqual(self.pistas(), {})
        self.assertFalse(os.path.exists(os.path.join(self.montaje, rel)))
        self.assertEqual(videos.leer_manifiesto(self.montaje), {})

    def test_con_music_sync_sincronizando_no_cambia_la_base(self):
        candado = core.system.Lock("rep-apple")
        self.assertTrue(candado.acquire())
        try:
            _p, hecho = self.sincronizar({"a": self.v}, apple=True)
        finally:
            candado.release()
        self.assertEqual(hecho["copiados"], 0)
        self.assertEqual(len(hecho["fallidos"]), 1)
        self.assertEqual(self.pistas(), {})
        self.assertEqual(videos.leer_manifiesto(self.montaje), {})
        musica = os.path.join(self.montaje, "iPod_Control", "Music")
        self.assertEqual([f for d in os.listdir(musica) for f in os.listdir(os.path.join(musica, d))], [])


    def test_si_la_base_falla_al_volver_a_la_carpeta_se_quita_despues(self):
        self.sincronizar({"a": self.v}, apple=True)
        rel = videos.leer_manifiesto(self.montaje)["a"]["ruta"]
        with mock.patch.object(core.gpod.IpodDB, "write", side_effect=core.gpod.GpodError("falla")):
            _p, hecho = self.sincronizar({"a": self.v}, apple=False)
        self.assertEqual(len(hecho["fallidos"]), 1)
        m = videos.leer_manifiesto(self.montaje)
        self.assertFalse(m["a"].get("apple"))
        self.assertIn(f"a@{rel}", m)
        self.assertIn(rel, self.pistas())
        p, _h = self.sincronizar({"a": self.v}, apple=False)
        self.assertEqual([i for i, _e in p["quitar"]], [f"a@{rel}"])
        self.assertEqual(self.pistas(), {})
        self.assertEqual(list(videos.leer_manifiesto(self.montaje)), ["a"])


class Cache(unittest.TestCase):
    def test_borra_lo_menos_usado_y_respeta_lo_elegido(self):
        cache = tempfile.mkdtemp(dir=TMP, prefix="cache-")
        rutas = []
        for i, n in enumerate(("viejo", "medio", "nuevo")):
            ruta = os.path.join(cache, f"{n}{videos.EXT}")
            with open(ruta, "wb") as f:
                f.write(b"x" * 100_000)
            os.utime(ruta, (time.time() - 1000 + i * 100,) * 2)
            rutas.append(ruta)
        with mock.patch.object(videos, "CACHE_VIDEOS", cache):
            tam = core.ocupa(rutas[0])
            borrados = videos.limpiar_cache(conservar=[rutas[0]], limite=tam * 2)
        self.assertEqual(borrados, 1)
        self.assertEqual(sorted(os.listdir(cache)), sorted(["viejo.m4v", "nuevo.m4v"]))


class Receta(unittest.TestCase):
    def info(self, fps="30000/1001", sar="1:1", audio=True):
        streams = [{"index": 0, "codec_type": "video", "avg_frame_rate": fps, "sample_aspect_ratio": sar}]
        if audio:
            streams.append({"index": 1, "codec_type": "audio"})
        return {"streams": streams, "format": {"duration": "10.0"}}

    def test_filtros(self):
        _i, vf, gop = videos.filtros(self.info())
        self.assertIn("fps=30000/1001", vf)
        self.assertIn("pad=320:240", vf)
        self.assertNotIn("iw*", vf)
        self.assertEqual(gop, 90)

    def test_60_cuadros_a_la_mitad_y_pixeles_cuadrados(self):
        _i, vf, gop = videos.filtros(self.info(fps="60/1", sar="200:219"))
        self.assertIn("fps=30/1", vf)
        self.assertIn("scale=trunc(iw*200/219/2)*2:ih", vf)

    def test_cartel_incrustado_no_cuenta_como_video(self):
        info = self.info()
        info["streams"].insert(0, {"index": 0, "codec_type": "video", "disposition": {"attached_pic": 1}})
        info["streams"][1]["index"] = 1
        self.assertEqual(videos.filtros(info)[0], 1)

    def test_comando(self):
        v = videos.video(item("a", "A", artistas=["X"]))
        cmd = videos.comando_ffmpeg("in.mkv", self.info(), "out.m4v", v, cartel="c.jpg")
        texto = " ".join(cmd)
        for parte in ("-profile:v:0 baseline", "-level:v:0 1.3", "-f ipod", "-c:v:1 copy",
                      "-disposition:v:1 attached_pic", "title=X – A", "artist=X", "-map 1:v"):
            self.assertIn(parte, texto)

    def test_sin_audio_se_agrega_silencio(self):
        v = videos.video(item("a", "A", artistas=["X"]))
        texto = " ".join(videos.comando_ffmpeg("in.mkv", self.info(audio=False), "out.m4v", v))
        self.assertIn("anullsrc", texto)
        self.assertIn("-map 1:a", texto)

    @unittest.skipUnless(HAY_FFMPEG, "needs ffmpeg")
    def test_conversion_real(self):
        """Un clip de 2 s (720×480, píxeles no cuadrados, 60 cuadros) sale como lo que acepta el iPod."""
        carpeta = tempfile.mkdtemp(dir=TMP, prefix="conv-")
        origen = os.path.join(carpeta, "clip.mkv")
        r = subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=720x480:rate=60:d=2",
                            "-f", "lavfi", "-i", "sine=d=2", "-vf", "setsar=8/9", "-c:v", "libx264", "-c:a", "aac",
                            "-shortest", origen], capture_output=True)
        if r.returncode:
            self.skipTest("ffmpeg can't make the test clip")
        v = videos.video(item("z", "Zeta", artistas=["Yo"], cartel="", ruta=origen))
        with mock.patch.object(videos, "CACHE_VIDEOS", os.path.join(carpeta, "cache")), \
                mock.patch.object(videos, "raices_locales", return_value=["/"]):
            salida = videos.convertir(v)
        info = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json",
                                          salida], capture_output=True, text=True).stdout)
        vid = next(s for s in info["streams"] if s["codec_type"] == "video")
        aud = next(s for s in info["streams"] if s["codec_type"] == "audio")
        self.assertEqual((vid["codec_name"], vid["profile"], vid["level"]), ("h264", "Constrained Baseline", 13))
        self.assertEqual((vid["width"], vid["height"], vid["avg_frame_rate"]), (320, 240, "30/1"))
        self.assertEqual((aud["codec_name"], aud["sample_rate"], aud["channels"]), ("aac", "44100", 2))
        self.assertEqual(info["format"]["tags"]["title"], "Yo – Zeta")
        self.assertTrue(salida.startswith(os.path.join(carpeta, "cache")))
        self.assertEqual(os.listdir(os.path.join(carpeta, "cache")), [os.path.basename(salida)])  # (sin restos)



class VideosNoSonOtrosArchivos(unittest.TestCase):
    """Al medir el reproductor, los videos de Jellywheel no cuentan como «lo que no es música» (la ventana los muestra
    aparte): core.videos_de_jellywheel suma los del manifiesto y la carpeta .jellywheel."""

    def test_suma_los_del_manifiesto(self):
        montaje = tempfile.mkdtemp(dir=TMP)
        try:
            os.makedirs(os.path.join(montaje, "Music Videos"))
            for nombre, tam in (("a.m4v", 300_000), ("ajeno.m4v", 500_000)):
                with open(os.path.join(montaje, "Music Videos", nombre), "wb") as f:
                    f.write(b"x" * tam)
            self.assertEqual(core.videos_de_jellywheel(montaje), 0)        # (sin manifiesto: nada es de Jellywheel)
            os.makedirs(os.path.join(montaje, ".jellywheel"))
            with open(os.path.join(montaje, videos.MANIFIESTO), "w", encoding="utf-8") as f:
                json.dump({"videos": {"v1": {"ruta": "Music Videos/a.m4v"}, "v2": {"ruta": "../fuera.m4v"},
                                      "v3": {"ruta": "Music Videos/no-existe.m4v"}}}, f)
            esperado = core.ocupa(os.path.join(montaje, "Music Videos", "a.m4v")) + core.tamano_carpeta(
                os.path.join(montaje, ".jellywheel"))
            self.assertEqual(core.videos_de_jellywheel(montaje), esperado)   # (ni el ajeno ni el que se sale)
        finally:
            shutil.rmtree(montaje, ignore_errors=True)


class ManifiestoDeJellypod(unittest.TestCase):
    """A player synced when the program was called Jellypod: its list of videos still counts, and moves on saving."""
    def test_se_lee_y_se_muda(self):
        montaje = tempfile.mkdtemp(dir=TMP)
        self.addCleanup(shutil.rmtree, montaje, True)
        os.makedirs(os.path.join(montaje, ".jellypod"))
        d = {"v1": {"ruta": "Music Videos/a.m4v", "clave": "k", "bytes": 1}}
        with open(os.path.join(montaje, core.MANIFIESTO_VIEJO), "w", encoding="utf-8") as f:
            json.dump({"version": 1, "videos": d}, f)
        self.assertEqual(videos.leer_manifiesto(montaje), d)
        videos.guardar_manifiesto(montaje, d)
        self.assertEqual(os.listdir(montaje), [".jellywheel"])
        self.assertEqual(videos.leer_manifiesto(montaje), d)


if __name__ == "__main__":
    unittest.main()
