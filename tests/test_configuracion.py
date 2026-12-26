# SPDX-FileCopyrightText: 2026 Techthropic
# SPDX-License-Identifier: GPL-3.0-or-later
"""Jellywheel's settings file, the selection it writes to a player's profile, and the guards that keep a sync from
emptying a player."""
import json
import multiprocessing
import os
import shutil
import stat
import tempfile
import unittest
from unittest import mock

from entorno import HAY_MUSIC_SYNC, TMP, core


def limpiar():
    for ruta in (core.CONF, core.CONF + ".lock"):
        if os.path.exists(ruta):
            os.remove(ruta)


def _escribir_muchas(conf, clave, veces):
    core.CONF = conf          # (cada proceso importa entorno.py y tiene su propia carpeta temporal)
    for i in range(veces):
        core.cambiar(clave, contador=i)


class Configuracion(unittest.TestCase):
    def setUp(self):
        limpiar()

    def test_reproductor_nuevo_no_esta_configurado(self):
        c = core.conf_de({}, "nuevo")
        self.assertFalse(c["configurado"])
        self.assertEqual(c["listas"], [])
        self.assertTrue(core.seleccion_vacia(c))

    def test_cambiar_guarda(self):
        core.cambiar("r", listas=["a"], configurado=True)
        self.assertEqual(core.conf_de(core.cargar_conf(estricto=True), "r")["listas"], ["a"])

    def test_configuracion_danada(self):
        os.makedirs(os.path.dirname(core.CONF), exist_ok=True)
        with open(core.CONF, "w") as f:
            f.write("{no es json")
        with self.assertRaises(core.ConfDanada):
            core.cargar_conf(estricto=True)
        with self.assertRaises(core.ConfDanada):
            core.cambiar("r", auto=False)        # no se sobrescribe con valores por defecto
        with open(core.CONF) as f:
            self.assertEqual(f.read(), "{no es json")

    def test_escrituras_simultaneas_no_se_pisan(self):
        ctx = multiprocessing.get_context("spawn")
        procesos = [ctx.Process(target=_escribir_muchas, args=(core.CONF, f"r{i}", 150)) for i in range(3)]
        for p in procesos:
            p.start()
        for p in procesos:
            p.join(60)
            self.assertEqual(p.exitcode, 0)
        conf = core.cargar_conf(estricto=True)
        self.assertEqual({conf[f"r{i}"]["contador"] for i in range(3)}, {149})
        sobrantes = [n for n in os.listdir(os.path.dirname(core.CONF)) if n.endswith(".tmp") or n.startswith("tmp")]
        self.assertEqual(sobrantes, [])


def lista(lid, nombre):
    return {"id": lid, "nombre": nombre}


class NombresDeListasBorradas(unittest.TestCase):
    """Jellywheel guarda ids; recuerda el nombre de cada lista elegida para poder decir cuál se borró en Jellyfin, y
    ofrece la nueva si se volvió a crear con el mismo nombre (otro id)."""

    def setUp(self):
        limpiar()

    def test_recuerda_el_nombre_de_las_elegidas(self):
        core.cambiar("r", listas=["a", "b"], video_listas=["v"], configurado=True)
        core.recordar_nombres("r", [lista(core.FAVORITOS, "♥"), lista("a", "relax"), lista("b", "power"),
                                    lista("z", "otra")], [lista("v", "Clips")])
        c = core.conf_de(core.cargar_conf(), "r")
        self.assertEqual(c[core.NOMBRES], {"a": "relax", "b": "power", "v": "Clips"})   # (solo las elegidas)

    def test_la_borrada_conserva_su_nombre_y_la_renombrada_se_pone_al_dia(self):
        core.cambiar("r", listas=["a", "b"], configurado=True, **{core.NOMBRES: {"a": "relax", "b": "power"}})
        core.recordar_nombres("r", [lista("b", "Power 2026")])        # (a se borró; b cambió de nombre)
        c = core.conf_de(core.cargar_conf(), "r")
        self.assertEqual(c[core.NOMBRES], {"a": "relax", "b": "Power 2026"})

    def test_sin_jellyfin_no_borra_lo_guardado(self):
        core.cambiar("r", listas=["a"], configurado=True, **{core.NOMBRES: {"a": "relax"}})
        core.recordar_nombres("r", None, None)
        self.assertEqual(core.conf_de(core.cargar_conf(), "r")[core.NOMBRES], {"a": "relax"})

    def test_la_que_deja_de_estar_elegida_sale(self):
        c = {"listas": ["b"], core.NOMBRES: {"a": "relax", "b": "power"}}
        self.assertEqual(core.nombres_de_listas(c, []), {"b": "power"})

    def test_no_crea_reproductores(self):
        core.recordar_nombres("desconocido", [lista("a", "relax")])
        self.assertEqual(core.cargar_conf(), {})

    def test_no_escribe_si_nada_cambio(self):
        core.cambiar("r", listas=["a"], configurado=True, **{core.NOMBRES: {"a": "relax"}})
        with mock.patch.object(core, "guardar_conf") as guardar:
            core.recordar_nombres("r", [lista("a", "relax")])
        guardar.assert_not_called()

    def test_reemplazo_por_mismo_nombre(self):
        c = {"listas": ["viejo"], core.NOMBRES: {"viejo": "Relax"}}
        self.assertEqual(core.reemplazo(c, "viejo", [lista("x", "Otra"), lista("nuevo", " relax ")]), "nuevo")

    def test_sin_reemplazo(self):
        c = {"listas": ["viejo", "nuevo"], core.NOMBRES: {"viejo": "relax"}}
        self.assertIsNone(core.reemplazo(c, "viejo", [lista("nuevo", "relax")]))       # (ya está elegida)
        c = {"listas": ["viejo"], core.NOMBRES: {"viejo": "relax"}}
        self.assertIsNone(core.reemplazo(c, "viejo", [lista("n1", "relax"), lista("n2", "relax")]))   # (ambigua)
        self.assertIsNone(core.reemplazo(c, "viejo", [lista("n1", "power")]))
        self.assertIsNone(core.reemplazo({"listas": ["viejo"]}, "viejo", [lista("n1", "relax")]))   # (sin nombre)
        self.assertIsNone(core.reemplazo(c, "viejo", [lista(core.FAVORITOS, "relax")]))

    def test_reemplazar_en_su_lugar(self):
        self.assertEqual(core.reemplazar_id(["a", "viejo", "b"], "viejo", "nuevo"), ["a", "nuevo", "b"])

    def test_nombrar_faltantes(self):
        c = {core.NOMBRES: {"a": "relax"}}
        self.assertEqual(core.nombrar_faltantes(c, ["a", "b0b0"]), "“relax”, b0b0")


class RepartoConVideos(unittest.TestCase):
    """La barra de espacio con los videos: la música va primero, los videos en lo que quede."""
    GB = 10 ** 9

    def o(self, necesita, disponible=20, capacidad=24, otros=1, reserva=1):
        g = self.GB
        return {"necesita": necesita * g, "disponible": disponible * g, "capacidad": capacidad * g,
                "otros": otros * g, "reserva": reserva * g}

    def test_todo_cabe(self):
        r = core.reparto(self.o(12), 5 * self.GB)
        self.assertEqual((r["musica"], r["videos"], r["libre"]), (12 * self.GB, 5 * self.GB, 3 * self.GB))
        self.assertEqual(r["musica_sobra"] + r["videos_sobra"], 0)
        self.assertAlmostEqual(r["fraccion"], 17 / 20)

    def test_los_videos_que_no_caben(self):
        r = core.reparto(self.o(17), 5 * self.GB)
        self.assertEqual((r["videos"], r["videos_sobra"], r["libre"]), (3 * self.GB, 2 * self.GB, 0))
        self.assertEqual(r["total"], 24 * self.GB)

    def test_si_la_musica_no_cabe_no_hay_lugar_para_videos(self):
        r = core.reparto(self.o(22), 5 * self.GB)
        self.assertEqual((r["musica"], r["musica_sobra"], r["videos"], r["videos_sobra"]),
                         (20 * self.GB, 2 * self.GB, 0, 5 * self.GB))
        self.assertEqual(r["total"], (20 + 2 + 5 + 1 + 1) * self.GB)     # (la barra se estira)

    def test_sin_videos_es_como_antes(self):
        r = core.reparto(self.o(12))
        self.assertEqual((r["videos"], r["libre"]), (0, 8 * self.GB))


class PedirDetener(unittest.TestCase):
    def test_un_archivo_aparte_del_de_sincronizar(self):
        core.pedir_detener("r1")
        ruta = core.archivo_pedido("r1") + core.SUFIJO_DETENER
        with open(ruta, encoding="utf-8") as f:
            self.assertEqual(f.read(), "r1")
        os.remove(ruta)
        self.assertFalse(os.path.exists(core.archivo_pedido("r1")))


class Registro(unittest.TestCase):
    def test_es_privado_y_rota(self):
        with mock.patch.object(core, "REGISTRO_MAX", 200):
            for i in range(20):
                core.registrar(f"línea {i} " + "x" * 20)
        if os.name == "posix":       # (en Windows lo protege la carpeta del usuario)
            self.assertEqual(stat.S_IMODE(os.stat(core.REGISTRO).st_mode), 0o600)
        self.assertTrue(os.path.exists(core.REGISTRO + ".1"))
        self.assertLess(os.path.getsize(core.REGISTRO), 400)


class Rutas(unittest.TestCase):
    def test_dentro_del_montaje(self):
        base = tempfile.mkdtemp()
        self.assertEqual(core.dentro(base, "Music/a.mp3"), os.path.join(os.path.realpath(base), "Music", "a.mp3"))
        self.assertIsNone(core.dentro(base, "../afuera"))
        self.assertIsNone(core.dentro(base, "Music/../../afuera"))
        self.assertIsNone(core.dentro(base, "..\\afuera"))


@unittest.skipUnless(HAY_MUSIC_SYNC, "music-sync isn't installed")
class Seleccion(unittest.TestCase):
    """aplicar_seleccion y soltar sobre un reproductor de carpetas falso (una carpeta con su perfil)."""

    def setUp(self):
        limpiar()
        self.montaje = tempfile.mkdtemp()
        prof = core.profiles.new_profile("Prueba", "plain")
        prof.on_plug = "sync"
        core.profiles.save(self.montaje, prof)
        self.r = {"id": prof.id, "nombre": "Prueba", "montaje": self.montaje}

    def tearDown(self):
        shutil.rmtree(self.montaje, ignore_errors=True)

    def test_sin_configurar_no_se_toca(self):
        with self.assertRaises(core.SinSeleccion):
            core.aplicar_seleccion(self.r, core.conf_de({}, self.r["id"]))

    def test_seleccion_vacia_no_se_aplica(self):
        c = {**core.POR_DEFECTO, "configurado": True, "listas": [], "favoritos": False}
        with self.assertRaises(core.SinSeleccion):
            core.aplicar_seleccion(self.r, c)

    def test_aplicar_y_soltar(self):
        c = {**core.POR_DEFECTO, "configurado": True, "listas": ["a", "b"], "favoritos": True}
        self.assertTrue(core.aplicar_seleccion(self.r, c))
        prof = core.profiles.load(self.montaje)
        self.assertEqual((prof.playlist_ids, prof.favourites, prof.scope, prof.on_plug),
                         (["a", "b"], True, "playlists", "nothing"))
        self.assertFalse(core.aplicar_seleccion(self.r, c))           # nada que cambiar
        self.assertEqual(core.conf_de(core.cargar_conf(), self.r["id"])["perfil_original"]["on_plug"], "sync")

        ok, _msg = core.soltar(self.r)
        self.assertTrue(ok)
        prof = core.profiles.load(self.montaje)
        self.assertEqual(prof.on_plug, "sync")
        self.assertFalse(core.conf_de(core.cargar_conf(), self.r["id"])["configurado"])

    def test_soltar_desconectado_queda_pendiente(self):
        # (con «Sincronizar al conectar» y «Expulsar al terminar», el reproductor se iba antes de alcanzar a soltarlo)
        c = {**core.POR_DEFECTO, "configurado": True, "listas": ["a"], "favoritos": False}
        core.cambiar(self.r["id"], **c)
        core.aplicar_seleccion(self.r, c)
        ok, _msg = core.soltar({**self.r, "montaje": ""})
        self.assertFalse(ok)
        conf = core.conf_de(core.cargar_conf(), self.r["id"])
        self.assertEqual((conf["soltar_pendiente"], conf["auto"], conf["configurado"]), (True, False, True))
        self.assertEqual(core.profiles.load(self.montaje).on_plug, "nothing")     # (todavía no se tocó)

        ok, _msg = core.soltar(self.r)                                            # (al conectarlo otra vez)
        self.assertTrue(ok)
        conf = core.conf_de(core.cargar_conf(), self.r["id"])
        self.assertEqual((conf["soltar_pendiente"], conf["configurado"]), (False, False))
        self.assertEqual(core.profiles.load(self.montaje).on_plug, "sync")

    def test_otro_reproductor_en_la_misma_ruta_no_se_toca(self):
        otro = {**self.r, "id": "otro-id", "nombre": "Otro"}
        c = {**core.POR_DEFECTO, "configurado": True, "listas": ["a"], "favoritos": False}
        with self.assertRaises(core.OtroReproductor):
            core.aplicar_seleccion(otro, c)
        with self.assertRaises(core.OtroReproductor):
            core.medir(otro)
        prof = core.profiles.load(self.montaje)
        self.assertEqual(prof.on_plug, "sync")
        self.assertNotIn("otro-id", core.cargar_conf())

    def test_todas_las_listas_lleva_favoritos(self):
        c = {**core.POR_DEFECTO, "configurado": True, "listas": None, "favoritos": False}
        core.aplicar_seleccion(self.r, c)
        prof = core.profiles.load(self.montaje)
        self.assertEqual((prof.playlist_ids, prof.favourites), (None, True))


class Idioma(unittest.TestCase):
    def tearDown(self):
        if os.path.exists(core.PREFERENCIAS):
            os.remove(core.PREFERENCIAS)

    def test_por_defecto_automatico(self):
        self.assertEqual(core.idioma(), "auto")

    def test_se_guarda_y_lo_desconocido_es_automatico(self):
        core.guardar_preferencias(idioma="es")
        self.assertEqual(core.idioma(), "es")
        core.guardar_preferencias(idioma="xx")
        self.assertEqual(core.idioma(), "auto")

    def test_tamanos_en_ingles(self):       # (entorno.py fija LANGUAGE=en)
        self.assertEqual(core.tamano_legible(306_100_000), "306.1 MB")
        self.assertEqual(core.tamano_legible(64_000), "64 kB")


@unittest.skipUnless(HAY_MUSIC_SYNC, "music-sync isn't installed")
class MusicSync(unittest.TestCase):
    def test_el_incluido_sirve(self):
        self.assertIsNone(core.problema_music_sync())

    def test_sin_los_cambios_se_avisa(self):
        with mock.patch.object(core.gpod, "IpodDB", object):
            self.assertIsNotNone(core.problema_music_sync())

    def test_otra_version_se_avisa(self):
        with mock.patch.object(core, "MUSIC_SYNC_VERSION", "0.0.1"):
            self.assertIsNotNone(core.problema_music_sync())


class MigrarDeJellypod(unittest.TestCase):
    """The program used to be called Jellypod: its settings are taken over once, and never written over newer ones."""
    def setUp(self):
        self.base = tempfile.mkdtemp(dir=TMP)
        os.makedirs(os.path.join(self.base, "jellypod"))
        with open(os.path.join(self.base, "jellypod", "players.json"), "w", encoding="utf-8") as f:
            f.write('{"a": {}}')

    def test_copia_y_deja_la_vieja(self):
        self.assertTrue(core.migrar_configuracion(self.base))
        for d in ("jellypod", "jellywheel"):
            with open(os.path.join(self.base, d, "players.json"), encoding="utf-8") as f:
                self.assertEqual(f.read(), '{"a": {}}')
        self.assertEqual(sorted(os.listdir(self.base)), ["jellypod", "jellywheel"])

    def test_no_pisa_la_nueva(self):
        os.makedirs(os.path.join(self.base, "jellywheel"))
        self.assertFalse(core.migrar_configuracion(self.base))
        self.assertEqual(os.listdir(os.path.join(self.base, "jellywheel")), [])


if __name__ == "__main__":
    unittest.main()


class DesconectadoAMitad(unittest.TestCase):
    """Measured with the iPod (2026-12-11): ejecting it after a good sync was reported as "unplugged during the sync";
    and (fourth audit) a real unplug that music-sync noticed first was reported as "sync failed"."""

    def test_sincronizando_y_desconectado(self):
        self.assertEqual(core.desconectados_a_mitad(["a"], set()), {"a"})

    def test_music_sync_ya_termino_pero_se_desconecto_igual_cuenta(self):
        # (music-sync notó el desmontaje y terminó antes que el ícono: sigue siendo una desconexión a mitad)
        self.assertEqual(core.desconectados_a_mitad(["a"], set(), set()), {"a"})

    def test_la_expulsion_de_jellywheel_no_cuenta(self):
        self.assertEqual(core.desconectados_a_mitad(["a"], set(), {"a"}), set())

    def test_conectado_o_ya_avisado_no_cuenta(self):
        self.assertEqual(core.desconectados_a_mitad(["a", "b"], {"a"}, {"b"}), set())


class ModeloEImagen(unittest.TestCase):
    """The player's picture: a template from data/players, recoloured from the model libgpod reads off the iPod."""

    def setUp(self):
        limpiar()
        self.players = tempfile.mkdtemp()
        self.guardado = core.PLAYERS
        core.PLAYERS = self.players
        with open(os.path.join(self.players, "video.svg"), "w", encoding="utf-8") as f:
            f.write('<svg><rect fill="#ff0001"/><rect fill="#ff0002"/><rect fill="#ff0003"/></svg>')
        with open(os.path.join(self.players, "familias.json"), "w", encoding="utf-8") as f:
            json.dump({"Video (1st Gen.)": "video"}, f)
        with open(os.path.join(self.players, "colores.json"), "w", encoding="utf-8") as f:
            json.dump({"video": {"black": {"carcasa": "#111111", "frente": "#222222", "rueda": "#333333"},
                                 "default": {"carcasa": "#aaaaaa", "frente": "#bbbbbb", "rueda": "#cccccc"}}}, f)
        self.r = {"id": "p1", "nombre": "iPod", "ipod": True}

    def tearDown(self):
        core.PLAYERS = self.guardado
        shutil.rmtree(self.players, ignore_errors=True)

    def test_color_de_libgpod(self):
        self.assertEqual(core.color_de_libgpod("Video (Black)"), "black")
        self.assertEqual(core.color_de_libgpod("Video U2"), "u2")
        self.assertEqual(core.color_de_libgpod("Color U2"), "u2")
        self.assertEqual(core.color_de_libgpod("Grayscale"), "default")
        self.assertEqual(core.color_de_libgpod(""), "default")

    def test_imagen_coloreada(self):
        core.cambiar("p1", medida={"capacidad": 1, "modelo": {"generacion": "Video (1st Gen.)", "color": "black"}})
        ruta = core.imagen_de(self.r)
        with open(ruta, encoding="utf-8") as f:
            svg = f.read()
        self.assertIn("#111111", svg)
        self.assertIn("#333333", svg)
        self.assertNotIn("#ff000", svg)
        self.assertTrue(ruta.startswith(core.CACHE))
        self.assertEqual(core.imagen_de(self.r), ruta)                       # (la misma, sin reescribirla)
        self.assertIn("black", core.nombre_modelo(self.r))

    def test_color_desconocido_usa_default(self):
        core.cambiar("p1", medida={"capacidad": 1, "modelo": {"generacion": "Video (1st Gen.)", "color": "teal"}})
        with open(core.imagen_de(self.r), encoding="utf-8") as f:
            self.assertIn("#aaaaaa", f.read())

    def test_sin_modelo_o_sin_plantilla_no_hay_imagen(self):
        self.assertIsNone(core.imagen_de(self.r))
        self.assertEqual(core.nombre_modelo(self.r), "")
        self.assertEqual(core.icono_de(self.r), "multimedia-player-symbolic")
        self.assertEqual(core.icono_de({**self.r, "ipod": False}), "drive-removable-media-symbolic")
        core.cambiar("p1", medida={"capacidad": 1, "modelo": {"generacion": "Classic", "color": "black"}})
        self.assertIsNone(core.imagen_de(self.r))
        self.assertTrue(core.nombre_modelo(self.r))                          # (el nombre sí se sabe)

    def test_plantilla_con_nombre_raro_no_se_lee(self):
        with open(os.path.join(self.players, "familias.json"), "w", encoding="utf-8") as f:
            json.dump({"Video (1st Gen.)": "../../etc/passwd"}, f)
        core.cambiar("p1", medida={"capacidad": 1, "modelo": {"generacion": "Video (1st Gen.)", "color": "black"}})
        self.assertIsNone(core.imagen_de(self.r))

    @unittest.skipUnless(HAY_MUSIC_SYNC, "music-sync isn't installed")
    def test_modelo_del_sysinfo(self):
        montaje = tempfile.mkdtemp()
        try:
            self.assertIsNone(core.modelo_ipod(montaje))                     # (no es un iPod)
            os.makedirs(os.path.join(montaje, "iPod_Control", "Device"))
            with open(os.path.join(montaje, "iPod_Control", "Device", "SysInfo"), "w") as f:
                f.write("ModelNumStr: xA146\n")
            antes = os.listdir(os.path.join(montaje, "iPod_Control", "Device"))
            self.assertEqual(core.modelo_ipod(montaje), {"generacion": "Video (1st Gen.)", "color": "black"})
            self.assertEqual(os.listdir(os.path.join(montaje, "iPod_Control", "Device")), antes)   # (solo lee)
        finally:
            shutil.rmtree(montaje, ignore_errors=True)
