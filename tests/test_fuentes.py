# SPDX-FileCopyrightText: 2026 Techthropic
# SPDX-License-Identifier: GPL-3.0-or-later
"""Where podcasts and audiobooks come from (jellywheel/fuentes.py): a fake Audiobookshelf on this computer, and folders.
What matters most: reading is all or nothing, the key goes nowhere else, and only GET and one PATCH are ever sent."""
import copy
import errno
import hashlib
import http.client
import http.server
import json
import os
import shutil
import socket
import ssl
import stat
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.error
from unittest import mock

from entorno import HAY_MUSIC_SYNC, TMP, core

if HAY_MUSIC_SYNC:
    from jellywheel import fuentes
LLAVE = "llave-muy-secreta"
FFMPEG = shutil.which("ffmpeg") and shutil.which("ffprobe")
AUDIO = bytes(range(256)) * 3000


def archivo(ino, nombre, tam=len(AUDIO), titulo=None, **mas):
    return {"ino": ino, "duration": 20, "metaTags": {"tagTitle": titulo},
            "metadata": {"filename": nombre, "ext": os.path.splitext(nombre)[1], "size": tam, "mtimeMs": 1700000000123},
            **mas}


def episodio(i, ms, **mas):
    return {"id": f"ep-{i}", "title": f"Episode {i}", "publishedAt": ms, "duration": 20.5,
            "description": "<p>Hi &amp; bye</p>", "audioFile": archivo(str(100 + i), f"e{i}.mp3"), **mas}


PARTES = {n: "a-" + hashlib.sha1(n.encode()).hexdigest()[:12] for n in ("a.mp3", "b.mp3", "c.mp3")}


def datos():
    return {
        "yo": {"username": "ana", "mediaProgress": [
            {"libraryItemId": "pod", "episodeId": "ep-1", "isFinished": True},
            {"libraryItemId": "pod", "episodeId": "ep-2", "isFinished": False, "currentTime": 5},
            {"libraryItemId": "lib1", "episodeId": None, "isFinished": True}]},
        "bibliotecas": [{"id": "B1", "name": "P", "mediaType": "podcast"},
                        {"id": "B2", "name": "L", "mediaType": "book"},
                        {"id": "B3", "name": "?", "mediaType": "other"}],
        "items": {
            "pod": ("B1", {"media": {"metadata": {"title": "Show", "author": "Ana"}, "coverPath": "/x/cover.jpg",
                                     "episodes": [episodio(1, 1000_000), episodio(3, 3000_000), episodio(2, 2000_000),
                                                  episodio(4, 4000_000, audioFile=None)]}}),
            "vacio": ("B1", {"media": {"metadata": {"title": "Empty"}, "episodes": []}}),
            "ido": ("B1", {"isMissing": True, "media": {"metadata": {"title": "Gone"}, "episodes": [episodio(9, 1)]}}),
            "lib1": ("B2", {"media": {"metadata": {"title": "One", "authorName": "Eva"},
                                      "audioFiles": [archivo("7", "one.m4b", titulo="Tag")]}}),
            "lib3": ("B2", {"media": {"metadata": {"title": "Three", "authorName": None}, "audioFiles": [
                archivo("13", "c.mp3", titulo="Three", index=3), archivo("11", "a.mp3", titulo="Three", index=1),
                archivo("12", "b.mp3", titulo="Second", index=2), archivo("14", "z.mp3", index=4, exclude=True)]}}),
        }}


class Servidor(http.server.ThreadingHTTPServer):
    """Un Audiobookshelf de mentira. fallas: {parte de la ruta: función(petición)}."""
    daemon_threads = True

    def __init__(self, base=""):
        super().__init__(("127.0.0.1", 0), Peticion)
        self.base, self.d, self.fallas, self.vistas = base, datos(), {}, []
        self.a_la_vez = self.maximo = 0
        self.candado = threading.Lock()
        self.url = f"http://127.0.0.1:{self.server_port}{base}"
        threading.Thread(target=self.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()

    def handle_error(self, *_a):
        pass        # (el cliente cortó la conexión: es lo que se prueba)

    def cerrar(self):
        self.shutdown()
        self.server_close()


class Peticion(http.server.BaseHTTPRequestHandler):
    def log_message(self, *_a):
        pass

    def dar(self, cuerpo, codigo=200, tipo="application/json", largo=None, **cabeceras):
        if not isinstance(cuerpo, bytes):
            cuerpo = json.dumps(cuerpo).encode()
        self.send_response(codigo)
        self.send_header("Content-Type", tipo)
        if largo != -1:
            self.send_header("Content-Length", str(len(cuerpo) if largo is None else largo))
        for k, v in cabeceras.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(cuerpo)

    def atender(self):
        s = self.server
        n = int(self.headers.get("Content-Length") or 0)
        cuerpo = self.rfile.read(n)
        with s.candado:
            s.vistas.append((self.command, self.path, self.headers.get("Authorization"), cuerpo))
            s.a_la_vez += 1
            s.maximo = max(s.maximo, s.a_la_vez)
        try:
            self.responder()
        finally:
            with s.candado:
                s.a_la_vez -= 1

    do_GET = do_PATCH = do_DELETE = do_POST = do_PUT = atender

    def responder(self):
        s = self.server
        for parte, f in s.fallas.items():
            if parte in self.path:
                return f(self)
        if self.headers.get("Authorization") != "Bearer " + LLAVE:
            return self.dar(b"Unauthorized", 401)
        if not self.path.startswith(s.base + "/api/"):
            return self.dar(b"Not Found", 404)
        ruta, _s, consulta = self.path[len(s.base + "/api/"):].partition("?")
        p = ruta.split("/")
        if self.command == "PATCH":
            existe = p[:2] == ["me", "progress"] and p[2] in s.d["items"]
            return self.dar(b"OK" if existe else b"Not Found", 200 if existe else 404, "text/plain")
        if p == ["me"]:
            return self.dar(s.d["yo"])
        if p == ["libraries"]:
            return self.dar({"libraries": s.d["bibliotecas"]})
        if p[0] == "libraries":
            r = [{"id": i, "isMissing": bool(x.get("isMissing"))} for i, (b, x) in s.d["items"].items() if b == p[1]]
            return self.dar({"results": r[:1] if "limit=1" in consulta else r, "total": len(r)})
        if p[0] == "items" and p[1] in s.d["items"]:
            if len(p) == 2:
                return self.dar({"id": p[1], **s.d["items"][p[1]][1]})
            if p[2] == "cover":
                return self.dar(b"\xff\xd8jpeg", tipo="image/jpeg")
            return self.dar(AUDIO, tipo="audio/mpeg")
        return self.dar(b"Not Found", 404)


@unittest.skipUnless(HAY_MUSIC_SYNC, "music-sync not found")
class ConServidor(unittest.TestCase):
    BASE = ""

    def setUp(self):
        self.s = Servidor(self.BASE)
        self.addCleanup(self.s.cerrar)
        fuentes.guardar_abs(self.s.url + "/", f" {LLAVE}\n")
        self.addCleanup(fuentes.guardar_abs, "", "")
        self.dir = tempfile.mkdtemp(dir=TMP)
        self.destino = os.path.join(self.dir, "a.mp3")

    def error(self, f, *a, **k):
        """El texto del ErrorFuente que da f, que nunca lleva la llave."""
        with self.assertRaises(fuentes.ErrorFuente) as e:
            f(*a, **k)
        self.assertNotIn(LLAVE, str(e.exception) + repr(e.exception))
        self.assertTrue(str(e.exception))
        return str(e.exception)

    def pieza(self, i="abs:pod:ep-3"):
        return next(p for g in fuentes.leer("abs") for p in g["piezas"] if p["id"] == i)

    def metodos(self):
        return {(m, r.split("/api/")[1].split("/")[0]) for m, r, _a, _c in self.s.vistas if m != "GET"}


class Subruta(ConServidor):
    BASE = "/audiobookshelf"

    def test_leer_y_bajar(self):
        fuentes.abrir(self.pieza(), self.destino)
        self.assertEqual(os.path.getsize(self.destino), len(AUDIO))


class Conexion(ConServidor):
    def test_guardar(self):
        self.assertEqual(fuentes.conf_abs(), {"url": self.s.url, "token": LLAVE})
        ruta = os.path.join(core.CONFIG_DIR, "audiobookshelf.json")
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(os.stat(ruta).st_mode), 0o600)
        fuentes.guardar_abs("", "")
        fuentes.guardar_abs("", "")
        self.assertFalse(os.path.exists(ruta))
        self.assertIsNone(fuentes.conf_abs())
        self.error(fuentes.leer, "abs")
        with open(ruta, "w") as f:
            f.write("{")
        self.assertIsNone(fuentes.conf_abs())

    def test_direcciones_y_llaves_malas(self):
        for url in ("file:///etc/passwd", "ftp://x/", "x:13378", "http://", "http://a:b@x/", "http://x:puerto/",
                    "http://x/?a=1", "http://a b/"):
            self.error(fuentes.guardar_abs, url, LLAVE)
            self.error(fuentes.probar_abs, url, LLAVE)
        for llave in ("", LLAVE + "\nX: 1", LLAVE + "ñ", None):
            self.error(fuentes.probar_abs, self.s.url, llave)
        self.assertEqual(self.s.vistas, [])

    def test_probar(self):
        self.assertEqual(fuentes.probar_abs(self.s.url + "/", LLAVE), {"usuario": "ana", "podcasts": 3, "libros": 2})
        self.assertIn("key", self.error(fuentes.probar_abs, self.s.url, "otra"))
        self.error(fuentes.probar_abs, self.s.url + "/nada", LLAVE)
        self.s.fallas["/api/me"] = lambda p: p.dar(b"<html>", tipo="text/html")
        self.error(fuentes.probar_abs, self.s.url, LLAVE)

    def test_la_llave_no_va_a_otro_servidor(self):
        otro = Servidor()
        self.addCleanup(otro.cerrar)
        pieza = self.pieza()
        for codigo in (301, 302, 307, 308):
            self.s.fallas = {"/": lambda p, c=codigo: p.dar(b"", c, Location=otro.url + p.path)}
            self.error(fuentes.leer, "abs")
            self.error(fuentes.abrir, pieza, self.destino)
            self.assertEqual(fuentes.marcar_terminados(["abs:pod:ep-1"]), set())
        self.assertEqual(otro.vistas, [])
        self.assertEqual(os.listdir(self.dir), [])

    def test_redireccion_en_el_mismo_servidor(self):
        self.s.fallas["/file/"] = lambda p: p.dar(b"", 302, Location="/directo")
        self.s.fallas["/directo"] = lambda p: p.dar(AUDIO, tipo="audio/mpeg")
        fuentes.abrir(self.pieza(), self.destino)
        self.assertEqual(os.path.getsize(self.destino), len(AUDIO))

    def test_sin_servidor(self):
        self.s.cerrar()
        self.assertIn("reach", self.error(fuentes.leer, "abs"))
        self.assertEqual(fuentes.marcar_terminados(["abs:pod:ep-1"]), set())

    def test_los_errores_de_la_red_se_entienden(self):
        for e, texto in (
                (ConnectionRefusedError(111, "Connection refused"), "refused"),
                (socket.gaierror(-2, "Name or service not known"), "wasn't found"),
                (http.client.RemoteDisconnected("Remote end closed"), "cut off"), (ConnectionResetError(104, "x"), "cut off"),
                (http.client.IncompleteRead(b""), "cut off"), (http.client.BadStatusLine("x"), "understood"),
                (ssl.SSLCertVerificationError(1, "self-signed"), "certificate"), (ssl.SSLError(1, "wrong version"), "http://"),
                (TimeoutError("timed out"), "too long"), (OSError(errno.EHOSTUNREACH, "No route to host"), "network"),
                (OSError(5, "Input/output error"), "connection failed")):
            for dado in (e, urllib.error.URLError(e)):
                texto_final = fuentes._motivo(dado)
                self.assertIn(texto, texto_final)
                self.assertNotIn(type(e).__name__, texto_final)
        self.s.fallas["/api/me"] = lambda p: p.connection.close()
        self.assertIn("cut off", self.error(fuentes.leer, "abs"))

    def test_no_contesta(self):
        listo = threading.Event()
        self.addCleanup(listo.set)
        self.s.fallas["/api/me"] = lambda p: listo.wait(5)
        with mock.patch.object(fuentes, "ESPERA", 0.2):
            self.assertIn("too long", self.error(fuentes.leer, "abs"))


class Leer(ConServidor):
    def test_programas(self):
        vacio, pod, uno, tres = fuentes.leer("abs")
        self.assertEqual((vacio["id"], vacio["piezas"], vacio["terminado"]), ("abs:vacio", [], False))
        self.assertEqual([g["id"] for g in (pod, uno, tres)], ["abs:pod", "abs:lib1", "abs:lib3"])
        self.assertEqual((pod["tipo"], pod["titulo"], pod["autor"], pod["terminado"]),
                         ("podcast", "Show", "Ana", False))
        self.assertEqual([p["id"] for p in pod["piezas"]], ["abs:pod:ep-3", "abs:pod:ep-2", "abs:pod:ep-1"])
        self.assertEqual([p["terminado"] for p in pod["piezas"]], [False, False, True])
        self.assertEqual([(p["numero"], p["total"]) for p in pod["piezas"]], [(3, 3), (2, 3), (1, 3)])
        p = dict(pod["piezas"][0])
        self.assertEqual(p.pop("origen")["ino"], "103")
        self.assertEqual(p, {
            "id": "abs:pod:ep-3", "programa": "abs:pod", "tipo": "podcast", "titulo": "Episode 3",
            "programa_titulo": "Show", "autor": "Ana", "fecha": 3000, "seg": 20.5, "bytes": len(AUDIO), "ext": ".mp3",
            "numero": 3, "total": 3, "terminado": False, "clave": f"{len(AUDIO)}-1700000000123",
            "descripcion": "Hi & bye"})
        self.assertTrue(uno["terminado"] and uno["piezas"][0]["terminado"])
        self.assertEqual((uno["piezas"][0]["titulo"], uno["piezas"][0]["ext"]), ("One", ".m4b"))
        self.assertEqual([(p["id"], p["titulo"], p["numero"]) for p in tres["piezas"]],
                         [(f"abs:lib3:{PARTES[n]}", t, i) for i, (n, t) in enumerate(
                             (("a.mp3", "a"), ("b.mp3", "Second"), ("c.mp3", "c")), 1)])
        self.assertEqual([p["origen"]["ino"] for p in tres["piezas"]], ["11", "12", "13"])
        self.assertEqual({m for m, *_r in self.s.vistas}, {"GET"})

    def test_solo_un_tipo(self):
        self.s.fallas = {"/B2/": lambda p: p.dar(b"", 500), "/items/lib": lambda p: p.dar(b"", 500)}
        self.assertEqual([g["id"] for g in fuentes.leer("abs", ("podcast",))], ["abs:vacio", "abs:pod"])
        self.error(fuentes.leer, "abs", ("libro",))
        self.error(fuentes.leer, "abs")
        self.s.fallas = {}
        self.assertEqual([g["id"] for g in fuentes.leer("abs", ["libro"])], ["abs:lib1", "abs:lib3"])
        del self.s.d["items"]["lib1"], self.s.d["items"]["lib3"]
        self.assertIn("audiobooks", self.error(fuentes.leer, "abs", ("libro",)))
        self.assertEqual([g["id"] for g in fuentes.leer("abs")], ["abs:vacio", "abs:pod"])
        del self.s.d["items"]["pod"]                            # solo queda el que no tiene episodios
        self.error(fuentes.leer, "abs")
        self.error(fuentes.leer, "abs", ("podcast",))

    def test_cualquier_falla_es_un_error_y_no_una_lista_corta(self):
        fallas = [lambda p: p.dar(b"", 500), lambda p: p.dar(b"", 404), lambda p: p.dar(b"<html>", tipo="text/html"),
                  lambda p: p.dar({}), lambda p: p.dar([]), lambda p: p.dar(b'{"a": 1', largo=100),
                  lambda p: p.close_connection]
        for ruta in ("/api/me", "/api/libraries", "/libraries/B1/items", "/libraries/B2/items", "/items/pod?",
                     "/items/lib3?"):
            for i, falla in enumerate(fallas):
                with self.subTest(ruta=ruta, falla=i):
                    self.s.fallas = {ruta: falla}
                    self.error(fuentes.leer, "abs")

    def test_datos_raros(self):
        def cambiar(f):
            self.s.d = datos()
            f(self.s.d)
            self.error(fuentes.leer, "abs")
        cambiar(lambda d: d["yo"].pop("mediaProgress"))
        cambiar(lambda d: d["items"]["pod"][1]["media"].pop("episodes"))
        cambiar(lambda d: d["items"]["pod"][1]["media"]["episodes"][0].update(id="../../x"))
        cambiar(lambda d: d["items"]["lib1"][1]["media"]["audioFiles"][0].update(ino="../x"))
        cambiar(lambda d: d["items"]["lib1"][1]["media"]["audioFiles"][0].pop("metadata"))
        cambiar(lambda d: d["items"].clear())
        self.s.d = datos()
        self.s.fallas = {"B1/items": lambda p: p.dar({"results": [{"id": "pod"}], "total": 9})}
        self.error(fuentes.leer, "abs")

    def test_extension_y_fecha_que_faltan(self):
        e = self.s.d["items"]["pod"][1]["media"]["episodes"][0]
        e["publishedAt"], e["audioFile"]["metadata"]["ext"] = None, "/../x"
        p = self.pieza("abs:pod:ep-1")
        self.assertEqual((p["fecha"], p["ext"]), (1700000000, ".mp3"))

    def test_mover_la_biblioteca_no_cambia_los_ids(self):
        def ids():
            return [p["id"] for g in fuentes.leer("abs", ("libro",)) for p in g["piezas"]]
        antes = ids()
        for a in self.s.d["items"]["lib3"][1]["media"]["audioFiles"]:
            a["ino"] += "999"
        self.assertEqual(ids(), antes)
        for n, a in enumerate(self.s.d["items"]["lib3"][1]["media"]["audioFiles"]):
            a["metadata"].update(filename="1.mp3", relPath=f"CD {n}/1.mp3")
        self.assertEqual(len(set(ids())), 4)

    def test_un_elemento_que_es_otro(self):
        self.s.fallas["/items/pod?"] = lambda p: p.dar({"id": "vacio", **self.s.d["items"]["pod"][1]})
        self.error(fuentes.leer, "abs")

    def test_detener_no_espera_al_servidor(self):
        listo = threading.Event()
        self.addCleanup(listo.set)
        for ruta in ("/api/me", "/B1/items", "/items/pod?"):
            with self.subTest(ruta=ruta):
                self.s.fallas = {ruta: lambda p: listo.wait(5)}
                fin = time.monotonic() + 0.4
                self.assertEqual(self.error(fuentes.leer, "abs", detener=lambda f=fin: time.monotonic() > f), "stopped")
                self.assertLess(time.monotonic(), fin + 1)
        self.s.fallas = {}
        self.assertEqual(len(fuentes.leer("abs", detener=lambda: False)), 4)
        fuentes.guardar_abs(self.s.url, "otra")
        self.assertIn("key", self.error(fuentes.leer, "abs", detener=lambda: False))

    def test_una_falla_no_espera_a_los_demas(self):
        listo = threading.Event()
        self.addCleanup(listo.set)
        self.s.fallas = {"/items/lib3?": lambda p: listo.wait(5), "/items/pod?": lambda p: p.dar(b"", 500)}
        t = time.monotonic()
        self.assertIn("500", self.error(fuentes.leer, "abs"))
        self.assertLess(time.monotonic() - t, 2)

    def test_de_a_cuatro(self):
        for i in range(20):
            self.s.d["items"][f"n{i}"] = copy.deepcopy(self.s.d["items"]["lib1"])

        def lento(p):
            time.sleep(0.02)
            p.dar({**self.s.d["items"]["lib1"][1], "id": p.path.split("/")[-1].split("?")[0]})
        self.s.fallas["/items/n"] = lento
        self.assertEqual(len(fuentes.leer("abs")), 24)
        self.assertGreater(self.s.maximo, 1)
        self.assertLessEqual(self.s.maximo, fuentes.A_LA_VEZ + 1)      # (+1: el que está terminando de cerrar)


class Bajar(ConServidor):
    def test_entero(self):
        avance = []
        fuentes.abrir(self.pieza(), self.destino, avance=avance.append)
        with open(self.destino, "rb") as f:
            self.assertEqual(f.read(), AUDIO)
        self.assertEqual(os.listdir(self.dir), ["a.mp3"])
        self.assertEqual((avance, avance[-1]), (sorted(avance), 1.0))

    def test_fallas_no_dejan_nada(self):
        pieza = self.pieza()
        for falla in (lambda p: p.dar(AUDIO[:5000], tipo="audio/mpeg", largo=len(AUDIO)),
                      lambda p: p.dar(AUDIO[:5000], tipo="audio/mpeg", largo=-1),      # sin Content-Length
                      lambda p: p.dar(b"", tipo="audio/mpeg"), lambda p: p.dar(b"", 404), lambda p: p.dar(b"", 500),
                      lambda p: p.dar(b"<html>entra", tipo="text/html")):
            self.s.fallas = {"/file/": falla}
            self.error(fuentes.abrir, pieza, self.destino)
            self.assertEqual(os.listdir(self.dir), [])
        with open(self.destino, "wb") as f:
            f.write(b"antes")
        self.error(fuentes.abrir, pieza, self.destino)
        with open(self.destino, "rb") as f:
            self.assertEqual(f.read(), b"antes")

    def test_detener(self):
        self.assertIn("stopped", self.error(fuentes.abrir, self.pieza(), self.destino, detener=lambda: True))
        veces = iter([False, False, True])
        self.error(fuentes.abrir, self.pieza(), self.destino, detener=lambda: next(veces, True))
        self.assertEqual(os.listdir(self.dir), [])

    def test_error_del_disco(self):
        pieza = self.pieza()
        e = self.error(fuentes.abrir, pieza, os.path.join(self.dir, "no", "esta.mp3"))
        self.assertIn("No such file", e)
        self.assertNotIn("reach", e)

    def test_portada(self):
        _vacio, pod, uno, _tres = fuentes.leer("abs")
        self.assertTrue(fuentes.portada(pod, self.destino))
        self.assertFalse(fuentes.portada(uno, self.destino + "2"))
        for falla in (lambda p: p.dar(b"", 404), lambda p: p.dar({"a": 1})):
            self.s.fallas["/cover"] = falla
            self.assertFalse(fuentes.portada(pod, self.destino + "2"))
        self.assertEqual(os.listdir(self.dir), ["a.mp3"])


class Marcar(ConServidor):
    def test_episodios_y_libros(self):
        ids = {"abs:pod:ep-1", "abs:lib3:11", f"abs:lib3:{PARTES['b.mp3']}", "abs:lib1", "abs:borrado:ep-9"}
        malos = {"dir:libro:x", "abs:../x", "abs:pod:a/b", "abs", "abs:a:b:c", "abs:"}
        self.assertEqual(fuentes.marcar_terminados(ids | malos), ids)
        patch = [(r, json.loads(c)) for m, r, _a, c in self.s.vistas if m == "PATCH"]
        self.assertEqual(sorted(r for r, _c in patch), [
            "/api/me/progress/borrado/ep-9", "/api/me/progress/lib1", "/api/me/progress/lib3",
            "/api/me/progress/pod/ep-1"])
        self.assertTrue(all(c == {"isFinished": True} for _r, c in patch))
        self.assertEqual(self.metodos(), {("PATCH", "me")})

    def test_lo_que_no_se_acepta_queda_para_despues(self):
        self.s.fallas["progress/lib1"] = lambda p: p.dar(b"", 500)
        self.assertEqual(fuentes.marcar_terminados(["abs:lib1", "abs:lib3"]), {"abs:lib3"})
        self.s.fallas = {"progress/": lambda p: p.dar(b"", 401)}
        self.assertEqual(fuentes.marcar_terminados(["abs:lib3"]), set())
        self.s.fallas = {"progress/": lambda p: p.connection.close()}
        self.assertEqual(fuentes.marcar_terminados(["abs:lib3"]), set())

    def test_direccion_equivocada_no_cuenta_como_borrado(self):
        fuentes.guardar_abs(self.s.url + "/mala", LLAVE)
        self.assertEqual(fuentes.marcar_terminados(["abs:lib3"]), set())

    def test_nada_que_marcar(self):
        self.assertEqual(fuentes.marcar_terminados([]), set())
        fuentes.guardar_abs("", "")
        self.assertEqual(fuentes.marcar_terminados(["abs:lib3"]), set())
        self.assertEqual(self.s.vistas, [])


@unittest.skipUnless(HAY_MUSIC_SYNC, "music-sync not found")
class Carpetas(unittest.TestCase):
    def setUp(self):
        self.pod, self.lib = tempfile.mkdtemp(dir=TMP), tempfile.mkdtemp(dir=TMP)
        core.guardar_preferencias(carpeta_podcasts=self.pod, carpeta_audiolibros="")
        self.addCleanup(core.guardar_preferencias, carpeta_podcasts="", carpeta_audiolibros="")
        self.destino = os.path.join(tempfile.mkdtemp(dir=TMP), "x.mp3")

    def poner(self, raiz, rel, datos=b"x" * 1000, fecha=None):
        ruta = os.path.join(raiz, *rel.split("/"))
        os.makedirs(os.path.dirname(ruta), exist_ok=True)
        with open(ruta, "wb") as f:
            f.write(datos)
        if fecha:
            os.utime(ruta, (fecha, fecha))
        return ruta

    def libros(self, *rutas):
        core.guardar_preferencias(carpeta_podcasts="", carpeta_audiolibros=self.lib)
        for r in rutas:
            self.poner(self.lib, r)
        return {g["id"]: [p["id"].removeprefix("dir:libro:") for p in g["piezas"]] for g in fuentes.leer("carpeta")}

    def falla(self, *tipos):
        with self.assertRaises(fuentes.ErrorFuente):
            fuentes.leer("carpeta", *tipos)

    def test_podcasts(self):
        self.poner(self.pod, "Show/viejo.mp3", fecha=1000)
        self.poner(self.pod, "Show/2024/nuevo.opus", fecha=2000)
        self.poner(self.pod, "suelto.m4b", fecha=3000)
        for basura in ("Show/._viejo.mp3", ".oculta/a.mp3", "Show/nota.txt", "@eaDir/a.mp3", "Vacia/x.jpg"):
            self.poner(self.pod, basura)
        self.poner(self.pod, "Show/cero.mp3", b"")
        show, suelto = fuentes.leer("carpeta")
        self.assertEqual((show["id"], show["titulo"], show["terminado"]), ("dir:podcast:Show", "Show", False))
        self.assertEqual([(p["id"], p["titulo"], p["fecha"], p["numero"], p["terminado"]) for p in show["piezas"]],
                         [("dir:podcast:Show/2024/nuevo.opus", "nuevo", 2000, 2, False),
                          ("dir:podcast:Show/viejo.mp3", "viejo", 1000, 1, False)])
        self.assertEqual((suelto["id"], suelto["titulo"], len(suelto["piezas"]), suelto["piezas"][0]["ext"]),
                         ("dir:podcast:suelto.m4b", "suelto", 1, ".m4b"))

    def test_libros(self):
        self.assertEqual(self.libros(
            "Libro/10.mp3", "Libro/2.mp3", "Autora/Uno/1.mp3", "Autora/Serie/Dos/1.mp3", "Largo/CD 10/1.mp3",
            "Largo/CD 2/1.mp3", "suelto.m4b"), {
                "dir:libro:Libro": ["Libro/2.mp3", "Libro/10.mp3"],
                "dir:libro:Autora/Uno": ["Autora/Uno/1.mp3"],
                "dir:libro:Autora/Serie/Dos": ["Autora/Serie/Dos/1.mp3"],
                "dir:libro:Largo": ["Largo/CD 2/1.mp3", "Largo/CD 10/1.mp3"],
                "dir:libro:suelto.m4b": ["suelto.m4b"]})
        g = next(g for g in fuentes.leer("carpeta") if g["titulo"] == "Uno")
        self.assertEqual((g["autor"], g["piezas"][0]["autor"], g["tipo"]), ("Autora", "Autora", "libro"))

    def test_las_dos_o_una(self):
        self.poner(self.pod, "A/1.mp3")
        self.poner(self.lib, "B/1.mp3")
        self.assertEqual([g["id"] for g in fuentes.leer("carpeta")], ["dir:podcast:A"])
        core.guardar_preferencias(carpeta_audiolibros=self.lib)
        self.assertEqual([g["id"] for g in fuentes.leer("carpeta")], ["dir:podcast:A", "dir:libro:B"])
        shutil.rmtree(self.lib)
        self.falla()

    def test_solo_un_tipo(self):
        self.poner(self.pod, "A/1.mp3")
        self.falla(("libro",))                                  # sin elegir
        core.guardar_preferencias(carpeta_audiolibros=self.lib)
        self.falla(("libro",))                                  # vacía
        self.falla()
        self.assertEqual([g["id"] for g in fuentes.leer("carpeta", ("podcast",))], ["dir:podcast:A"])
        self.poner(self.lib, "B/1.mp3")
        info = {"format": {"duration": "9"}}
        with mock.patch.object(fuentes.media, "_ffprobe", return_value=info) as sonda:
            fuentes.leer("carpeta")
            veces = sonda.call_count
            fuentes.leer("carpeta", ("podcast",))
            self.assertEqual([g["id"] for g in fuentes.leer("carpeta", ("libro",))], ["dir:libro:B"])
            fuentes.leer("carpeta")
            self.assertEqual(sonda.call_count, veces)           # leer uno no olvida las etiquetas del otro
        with self.assertRaises(ValueError):
            fuentes.leer("carpeta", ())

    def test_sin_nada_es_un_error(self):
        self.falla()                                            # vacía: un disco sin montar
        self.poner(self.pod, "A/nota.txt")
        self.falla()
        core.guardar_preferencias(carpeta_podcasts=os.path.join(self.pod, "no"))
        self.falla()
        core.guardar_preferencias(carpeta_podcasts="")
        self.falla()
        self.assertEqual(fuentes.carpetas(), {"podcast": "", "libro": ""})

    @unittest.skipIf(os.name != "posix" or not hasattr(os, "geteuid") or os.geteuid() == 0, "needs permissions")
    def test_una_subcarpeta_ilegible_es_un_error(self):
        self.poner(self.pod, "A/1.mp3")
        cerrada = os.path.dirname(self.poner(self.pod, "B/1.mp3"))
        os.chmod(cerrada, 0)
        self.addCleanup(os.chmod, cerrada, 0o700)
        self.falla()

    @unittest.skipUnless(os.name == "posix", "symbolic links")
    def test_enlaces(self):
        dentro = self.poner(self.pod, "A/1.mp3")
        fuera = self.poner(self.lib, "B/2.mp3")
        os.symlink(fuera, os.path.join(self.pod, "A", "fuera.mp3"))
        os.symlink(os.path.dirname(fuera), os.path.join(self.pod, "Fuera"))
        os.symlink(self.pod, os.path.join(self.pod, "A", "vuelta"))
        os.symlink(os.path.join(self.pod, "no.mp3"), os.path.join(self.pod, "A", "roto.mp3"))
        os.symlink(dentro, os.path.join(self.pod, "A", "2.mp3"))
        (g,) = fuentes.leer("carpeta")
        self.assertEqual({p["id"] for p in g["piezas"]}, {"dir:podcast:A/1.mp3", "dir:podcast:A/2.mp3"})
        p = {**g["piezas"][0], "origen": {**g["piezas"][0]["origen"], "ruta": fuera}}
        with self.assertRaises(fuentes.ErrorFuente):
            fuentes.abrir(p, self.destino)

    def test_copiar(self):
        ruta = self.poner(self.pod, "A/1.mp3", AUDIO)
        p = fuentes.leer("carpeta")[0]["piezas"][0]
        avance = []
        fuentes.abrir(p, self.destino, avance=avance.append)
        with open(self.destino, "rb") as f:
            self.assertEqual(f.read(), AUDIO)
        self.assertEqual(avance[-1], 1.0)
        self.poner(self.pod, "A/1.mp3", AUDIO + b"x")
        self.assertNotEqual(fuentes.leer("carpeta")[0]["piezas"][0]["clave"], p["clave"])
        os.remove(ruta)
        os.remove(self.destino)
        with self.assertRaises(fuentes.ErrorFuente):
            fuentes.abrir(p, self.destino)
        self.assertEqual(os.listdir(os.path.dirname(self.destino)), [])

    def test_portada_de_la_carpeta(self):
        self.poner(self.pod, "A/1.mp3")
        self.poner(self.pod, "A/otra.png", b"png")
        self.poner(self.pod, "B/1.mp3")
        a, b = fuentes.leer("carpeta")
        self.assertTrue(fuentes.portada(a, self.destino))
        self.poner(self.pod, "A/Folder.JPG", b"jpg")
        self.assertTrue(fuentes.portada(a, self.destino))
        with open(self.destino, "rb") as f:
            self.assertEqual(f.read(), b"jpg")
        self.assertFalse(fuentes.portada(b, self.destino + "2"))

    def test_las_etiquetas_se_leen_una_vez(self):
        for i in range(3):
            self.poner(self.pod, f"A/{i}.mp3")
        info = {"format": {"duration": "61.5", "tags": {"TITLE": "Uno", "artist": "Ana", "date": "2024-05-06"}}}
        with mock.patch.object(fuentes.media, "_ffprobe", return_value=info) as sonda:
            p = fuentes.leer("carpeta")[0]["piezas"][0]
            self.assertEqual((p["titulo"], p["autor"], p["seg"]), ("Uno", "Ana", 61.5))
            self.assertEqual(time.strftime("%Y-%m-%d", time.gmtime(p["fecha"])), "2024-05-06")
            fuentes.leer("carpeta")
            self.assertEqual(sonda.call_count, 3)
            self.poner(self.pod, "A/1.mp3", b"otro")
            fuentes.leer("carpeta")
            self.assertEqual(sonda.call_count, 4)
        self.poner(self.pod, "A/9.mp3")
        with mock.patch.object(fuentes.media, "_ffprobe", side_effect=FileNotFoundError):       # sin ffprobe
            self.assertEqual(len(fuentes.leer("carpeta")[0]["piezas"]), 4)

    def test_fechas(self):
        def dia(etiqueta, archivo=86400):
            return time.strftime("%Y-%m-%d %H:%M", time.gmtime(fuentes._fecha(etiqueta, archivo)))
        self.assertEqual(dia("2024-05-06"), "2024-05-06 12:00")
        self.assertEqual(dia("20240506"), "2024-05-06 12:00")
        self.assertEqual(dia("2024-05-06T07:08:09Z"), "2024-05-06 07:08")
        self.assertEqual(dia("2024"), "2024-01-01 12:00")
        self.assertEqual(dia("2024", 1717243200), "2024-06-01 12:00")
        for mala in ("", None, "ayer", "2024-13-01", "2024-02-31", "0000", "1950-01-01", "123456789"):
            self.assertEqual(dia(mala), "1970-01-02 00:00", mala)

    @unittest.skipUnless(FFMPEG, "ffmpeg not found")
    def test_con_ffmpeg(self):
        ruta = self.poner(self.pod, "A/1.opus")
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=duration=2", "-metadata",
                        "title=Título", "-metadata", "date=2024-05-06", "-c:a", "libopus", ruta], check=True)
        p = fuentes.leer("carpeta")[0]["piezas"][0]
        self.assertEqual(p["titulo"], "Título")
        self.assertAlmostEqual(p["seg"], 2, delta=0.2)
        con_foto = self.poner(self.pod, "B/1.mp3")
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=duration=1", "-f", "lavfi", "-i",
                        "color=red:s=64x64:d=1", "-map", "0", "-map", "1", "-frames:v", "1", "-c:v", "mjpeg",
                        "-disposition:v", "attached_pic", con_foto], check=True)
        self.assertTrue(fuentes.portada(fuentes.leer("carpeta")[1], self.destino))
        with open(self.destino, "rb") as f:
            self.assertEqual(f.read(2), b"\xff\xd8")


if __name__ == "__main__":
    unittest.main()
