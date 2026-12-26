# SPDX-FileCopyrightText: 2026 Techthropic
# SPDX-License-Identifier: GPL-3.0-or-later
"""The space estimate: what each track takes on the player, and what each playlist adds or frees."""
import unittest
import unittest.mock

from entorno import HAY_MUSIC_SYNC, core

if HAY_MUSIC_SYNC:
    room = core.room


def cancion(ext, bytes_=4_000_000, seg=240, codec="", bits=16, hz=44100):
    return {"bytes": bytes_, "seg": seg, "ext": ext, "codec": codec, "bits": bits, "hz": hz}


def lista(lid, **items):
    return {"id": lid, "nombre": lid, "items": items}


@unittest.skipUnless(HAY_MUSIC_SYNC, "music-sync isn't installed")
class Accion(unittest.TestCase):
    def setUp(self):
        self.ipod = {**core.PERFIL_SUPUESTO}
        self.carpetas = {**core.PERFIL_SUPUESTO, "ipod": False, "arte_menus": 0}

    def test_mp3_se_copia(self):
        self.assertEqual(core.accion(cancion(".mp3"), self.ipod), "copia")

    def test_flac_se_convierte_sin_lossless(self):
        self.assertEqual(core.accion(cancion(".flac"), self.ipod), "mp3")

    def test_flac_va_como_alac_al_ipod_con_lossless(self):
        self.assertEqual(core.accion(cancion(".flac"), {**self.ipod, "allow_lossless": True}), "alac")

    def test_aac_se_copia_con_keep_lossy(self):
        self.assertEqual(core.accion(cancion(".m4a", codec="aac"), self.ipod), "copia")

    def test_alac_se_convierte_sin_lossless(self):
        self.assertEqual(core.accion(cancion(".m4a", codec="alac"), self.ipod), "mp3")

    def test_ogg_se_convierte_para_el_ipod(self):
        self.assertEqual(core.accion(cancion(".ogg"), self.ipod), "mp3")

    def test_ogg_se_copia_a_carpetas(self):
        self.assertEqual(core.accion(cancion(".ogg"), self.carpetas), "copia")

    def test_wma_no_se_copia(self):
        self.assertIsNone(core.accion(cancion(".wma"), self.ipod))


@unittest.skipUnless(HAY_MUSIC_SYNC, "music-sync isn't installed")
class Costo(unittest.TestCase):
    def setUp(self):
        self.ipod = {**core.PERFIL_SUPUESTO, "arte_menus": 100_000}
        self.por_cancion = room.ART_IN_FILE + 100_000 + room.DB_PER_TRACK

    def test_copia(self):
        self.assertEqual(core.costo(cancion(".mp3"), self.ipod), (4_000_000 + self.por_cancion, "copia"))

    def test_mp3_v0_por_duracion(self):
        b, que = core.costo(cancion(".flac", bytes_=30_000_000, seg=240), self.ipod)
        self.assertEqual(que, "mp3")
        self.assertEqual(b, 240 * room.MP3_KBPS["V0"] * 125 + self.por_cancion)

    def test_sin_duracion_se_estima_por_el_tamano(self):
        # Jellyfin no siempre da la duración; la estimación sale del tamaño y el bit rate típico del formato
        for ext, codec in ((".flac", ""), (".m4a", "aac"), (".m4a", "alac"), (".ogg", ""), (".opus", "")):
            with self.subTest(ext=ext, codec=codec):
                b, que = core.costo(cancion(ext, bytes_=7_680_000, seg=0, codec=codec),
                                    {**self.ipod, "keep_lossy": False})
                self.assertEqual(que, "mp3")
                self.assertGreater(b, self.por_cancion)

    def test_aac_sin_duracion_no_se_cuenta_como_lossless(self):
        aac = core.costo(cancion(".m4a", bytes_=7_680_000, seg=0, codec="aac"),
                         {**self.ipod, "keep_lossy": False})[0]
        alac = core.costo(cancion(".m4a", bytes_=7_680_000, seg=0, codec="alac"), self.ipod)[0]
        self.assertGreater(aac, alac)      # 7,68 MB de AAC son más minutos que 7,68 MB de ALAC

    def test_alac_alta_resolucion_sin_duracion_no_cuenta_cero(self):
        hi = cancion(".flac", bytes_=80_000_000, seg=0, bits=24, hz=96000)
        b, que = core.costo(hi, {**self.ipod, "allow_lossless": True})
        self.assertEqual(que, "alac")
        self.assertGreater(b - self.por_cancion, 30_000_000)

    def test_sin_tamano_se_estima_por_la_duracion(self):
        b, que = core.costo(cancion(".mp3", bytes_=0, seg=240), self.ipod)
        self.assertEqual(que, "copia")
        self.assertEqual(b - self.por_cancion, 240 * 256 * 125)

    def test_carpetas_no_cuenta_la_base_del_ipod(self):
        carpetas = {**core.PERFIL_SUPUESTO, "ipod": False, "arte_menus": 0}
        self.assertEqual(core.costo(cancion(".mp3"), carpetas)[0], 4_000_000 + room.ART_IN_FILE)


@unittest.skipUnless(HAY_MUSIC_SYNC, "music-sync isn't installed")
class Listas(unittest.TestCase):
    def setUp(self):
        self.perfil = {**core.PERFIL_SUPUESTO, "ipod": False, "arte_menus": 0, "art": "none"}
        self.a = lista("a", x=cancion(".mp3", 1000), y=cancion(".mp3", 2000))
        self.b = lista("b", y=cancion(".mp3", 2000), z=cancion(".mp3", 4000))
        self.c = lista("c", x=cancion(".mp3", 1000), w=cancion(".mp3", 8000))

    def test_quitar_una_lista_libera_solo_lo_suyo(self):
        aportes = core.aportes([self.a, self.b, self.c], {"a", "b"}, self.perfil)
        self.assertEqual(aportes["a"], 1000)          # y sigue en b
        self.assertEqual(aportes["b"], 4000)          # y sigue en a
        self.assertEqual(aportes["c"], 8000)          # x ya está: solo agrega w

    def test_ocupacion_cuenta_una_vez_lo_repetido(self):
        r = {"id": "sin-medir", "ipod": False, "tamano_disco": 10_000_000_000}
        o = core.ocupacion(r, [self.a, self.b, self.c], {"a", "b"})
        arte = 3 * room.ART_IN_FILE       # (sin medir se supone la carátula dentro del archivo)
        self.assertEqual(o["canciones"], 3)
        self.assertEqual(o["musica"], 7000 + arte)
        self.assertEqual(o["necesita"], 7000 + arte + room.PLAIN_BASE)
        self.assertEqual(o["disponible"], 10_000_000_000 - (1024 << 20))
        self.assertIsNone(o["medida"])

    def test_ocupacion_no_cuenta_lo_que_no_se_copia(self):
        r = {"id": "sin-medir", "ipod": False, "tamano_disco": 10**9}
        con_wma = lista("d", v=cancion(".wma", 5000), x=cancion(".mp3", 1000))
        o = core.ocupacion(r, [con_wma], {"d"})
        self.assertEqual((o["canciones"], o["ignoradas"], o["musica"]), (1, 1, 1000 + room.ART_IN_FILE))

    def test_caratulas_de_carpeta_una_por_album(self):
        r = {"id": "sin-medir", "ipod": False, "tamano_disco": 10**10}
        uno = dict(cancion(".mp3", 1000), album="A1")
        dos = dict(cancion(".mp3", 1000), album="A1")
        tres = dict(cancion(".mp3", 1000), album="A2")
        con = lista("d", x=uno, y=dos, z=tres)
        base = core.ocupacion(r, [con], {"d"})["extra"]
        with unittest.mock.patch.dict(core.PERFIL_SUPUESTO, {"art": "both"}):
            self.assertEqual(core.ocupacion(r, [con], {"d"})["extra"] - base, 2 * room.COVER_FILE)

    def test_elegidas_todas_incluye_favoritos(self):
        listas = [lista(core.FAVORITOS), self.a, self.b]
        self.assertEqual(core.elegidas_de({"listas": None, "favoritos": False}, listas), {core.FAVORITOS, "a", "b"})

    def test_elegidas_con_favoritos(self):
        self.assertEqual(core.elegidas_de({"listas": ["a"], "favoritos": True}, []), {"a", core.FAVORITOS})

    def test_listas_faltantes(self):
        c = {"listas": ["a", "borrada"], "favoritos": False}
        self.assertEqual(core.listas_faltantes(c, [self.a, self.b]), ["borrada"])
        self.assertEqual(core.listas_faltantes({"listas": None}, []), [])


if __name__ == "__main__":
    unittest.main()
