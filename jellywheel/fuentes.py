# SPDX-FileCopyrightText: 2026 Techthropic
# SPDX-License-Identifier: GPL-3.0-or-later
"""De dónde salen los podcasts y los audiolibros: un servidor Audiobookshelf o una carpeta del computador. No sabe de
reproductores (eso es hablado.py) ni usa GTK.

- leer(fuente, tipos) devuelve todos los programas con sus piezas, o falla entero (ErrorFuente). Nunca devuelve una lectura a
  medias: lo que faltara en ella se borraría del reproductor. Por eso también es un error no encontrar nada.
- Con Audiobookshelf, la llave puede ser de administrador. Aquí solo se hacen GET y un PATCH de /api/me/progress/…
  (marcar terminado). La llave va en la cabecera, no se manda a otro servidor si hay una redirección y no sale en los
  errores.
- Con una carpeta no hay progreso: «terminado» siempre es False.
"""
import calendar
import collections
import contextlib
import errno
import hashlib
import html
import http.client
import json
import os
import queue
import re
import shutil
import socket
import ssl
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from . import core

_ = core._

if core.musicsync is not None:      # (sin music-sync, la ventana y el ícono lo dicen en vez de caerse)
    from musicsync import media
    from musicsync.names import natural_key
    AUDIO_EXT = frozenset(media.AUDIO_EXT) | {".m4b", ".oga"}

ABS, CARPETA = "abs", "carpeta"
TIPOS = {"podcast": "carpeta_podcasts", "libro": "carpeta_audiolibros"}     # la preferencia de cada carpeta
BIBLIOTECAS = {"podcast": "podcast", "book": "libro"}                       # el mediaType de Audiobookshelf
A_LA_VEZ = 4                                     # peticiones a la vez a Audiobookshelf
ESPERA, ESPERA_DESCARGA = 30, 60                 # segundos sin respuesta
CADA = 0.2                                       # segundos entre una mirada y otra a si hay que parar
TROZO = 256 << 10
PARCIAL = ".jellywheel-part"                     # (el mismo de videos.py)
DETALLES = os.path.join(core.CACHE, "spoken.json")      # las etiquetas de cada archivo, para no leerlas otra vez
DETALLES_VERSION = 1
GUARDAR_CADA = 500                               # archivos leídos entre un guardado de DETALLES y otro
CARPETAS_BASURA = {"$recycle.bin", "system volume information", "lost+found", "@eadir", "#recycle", "__macosx"}
_DISCO = re.compile(r"(cd|dis[ck]|disco|part|parte)[\s._-]*\d+\b.*", re.IGNORECASE)     # «CD 1»: parte de un libro
_ID = re.compile(r"[A-Za-z0-9_-]+")
_PARTE = re.compile(r"a-[0-9a-f]{12}|\d+")         # un archivo de un libro de Audiobookshelf (_id_archivo)
_EXT = re.compile(r"\.[a-z0-9]{1,5}")


class ErrorFuente(Exception):
    """La fuente no se pudo leer (o una pieza no se pudo traer). El mensaje va traducido y nunca lleva la llave."""


class _NoEsta(ErrorFuente):
    """Audiobookshelf respondió 404."""


class _SinRed(ErrorFuente):
    """No hubo respuesta: insistir con lo demás solo suma esperas."""


def leer(fuente, tipos=("podcast", "libro"), detener=None):
    """[programa] de la fuente (ABS o CARPETA). ErrorFuente si algo no se pudo leer o si no hay nada. Solo se leen los
    tipos pedidos, y solo ellos pueden fallar: la carpeta de los libros sin montar no impide leer los podcasts. Al pedir
    uno solo tiene que estar configurado; al pedir los dos, con carpetas, se leen las que estén elegidas. detener()
    verdadero corta enseguida (ErrorFuente), aunque el servidor o el disco no respondan."""
    tipos = tuple(t for t in TIPOS if t in tipos)
    if not tipos:
        raise ValueError("tipos")
    f = {ABS: _leer_abs, CARPETA: _leer_carpetas}.get(fuente)
    if f is None:
        raise ErrorFuente(_("unknown source: {name}").format(name=fuente))
    if detener is None:
        return f(tipos, lambda: False)
    # (lo que espera al servidor va en otro hilo; al cortar se abandona, y para solo antes de su siguiente petición)
    parar, salida = threading.Event(), []

    def trabajar():
        try:
            salida.append((f(tipos, parar.is_set), None))
        except Exception as e:  # noqa: BLE001 — sale en el hilo de quien llamó
            salida.append((None, e))
    hilo = threading.Thread(target=trabajar, daemon=True)
    hilo.start()
    while hilo.is_alive():
        if detener():
            parar.set()
            raise ErrorFuente(_("stopped"))
        hilo.join(CADA)
    programas, error = salida[0]
    if error is not None:
        raise error
    return programas


def _seguir(parar):
    if parar():
        raise ErrorFuente(_("stopped"))


def _a_la_vez(f, cosas, cuantos, parar):
    """f(cosa) de cada una, varias a la vez, en orden. Un fallo o parar() salen sin esperar a las que falten (por eso no
    es un ThreadPoolExecutor, que las espera, también al cerrar el programa)."""
    cosas, hechas, fin = list(cosas), queue.Queue(), threading.Event()
    turnos = queue.SimpleQueue()
    for i in range(len(cosas)):
        turnos.put(i)

    def trabajar():
        while not (fin.is_set() or parar()):
            try:
                i = turnos.get_nowait()
            except queue.Empty:
                return
            try:
                hechas.put((i, f(cosas[i]), None))
            except Exception as e:  # noqa: BLE001 — sale en el hilo de quien llamó
                hechas.put((i, None, e))
    for _n in range(min(cuantos, len(cosas))):
        threading.Thread(target=trabajar, daemon=True).start()
    listas = {}
    try:
        for i in range(len(cosas)):
            while i not in listas:
                _seguir(parar)
                with contextlib.suppress(queue.Empty):
                    j, valor, error = hechas.get(timeout=CADA)
                    if error is not None:
                        raise error
                    listas[j] = valor
            yield listas.pop(i)
    finally:
        fin.set()


# ------------------------------------------------------------------ lo común

def _texto(s):
    """Un texto que siempre se puede guardar en UTF-8 (un nombre de archivo de Linux puede traer bytes sueltos)."""
    return str(s or "").encode("utf-8", "backslashreplace").decode("utf-8").strip()


def _texto_plano(s):
    """Una descripción sin HTML."""
    s = re.sub(r"(?i)<br\s*/?>|</p>|</li>", "\n", _texto(s))
    s = html.unescape(re.sub(r"<[^<>]*>", "", s))
    return re.sub(r"\n{3,}", "\n\n", re.sub(r"[ \t\r\f\v]+", " ", s)).strip()


def _armar(ident, tipo, titulo, autor, origen, piezas, terminado=None):
    """Un programa con sus piezas ya ordenadas. Las de un podcast se numeran de la más vieja a la más nueva, para que el
    número de un episodio no cambie cada vez que sale otro."""
    n = len(piezas)
    for i, p in enumerate(piezas):
        p.update(programa=ident, tipo=tipo, programa_titulo=titulo, autor=p.get("autor") or autor,
                 numero=n - i if tipo == "podcast" else i + 1, total=n)
    if terminado is None:
        terminado = bool(piezas) and all(p["terminado"] for p in piezas)
    return {"id": ident, "tipo": tipo, "titulo": titulo, "autor": autor, "terminado": terminado, "origen": origen,
            "piezas": piezas}


def _mas_nuevas_primero(piezas):
    return sorted(piezas, key=lambda p: (p["fecha"], natural_key(p["titulo"]), p["id"]), reverse=True)


def _titulos_distintos(piezas, nombres):
    """En muchos libros cada archivo trae como título el del libro: entonces sirve más el nombre del archivo."""
    veces = collections.Counter(p["titulo"] for p in piezas)
    for p, nombre in zip(piezas, nombres):
        if veces[p["titulo"]] > 1:
            p["titulo"] = nombre


def _ordenar(programas):
    return sorted(programas, key=lambda p: (p["tipo"] != "podcast", natural_key(p["titulo"]), p["id"]))


def _guardar_en(destino, trozos, total=0, avance=None, detener=None):
    """Escribe los trozos en un temporal al lado y lo renombra al final. Devuelve los bytes. Si algo falla no deja ni el
    archivo ni el temporal, y un destino que ya existía queda como estaba. total: para el avance."""
    tmp, n = destino + PARCIAL, 0
    try:
        with open(tmp, "wb") as f:
            for trozo in trozos:
                if detener and detener():
                    raise ErrorFuente(_("stopped"))
                f.write(trozo)
                n += len(trozo)
                if avance and total:
                    avance(min(n / total, 1.0))
        if not n:
            raise ErrorFuente(_("the file is empty"))
        core.reemplazar(tmp, destino)
    except BaseException:
        with contextlib.suppress(OSError):
            os.remove(tmp)
        raise
    return n


def abrir(pieza, destino, avance=None, detener=None):
    """Deja en destino el audio de una pieza, tal cual. avance(fracción); detener() verdadero corta. ErrorFuente si no
    se pudo, y entonces no queda nada."""
    origen = pieza["origen"]
    if detener and detener():
        raise ErrorFuente(_("stopped"))
    try:
        if origen["fuente"] == ABS:
            _bajar(_exigir_conf(), f"/api/items/{_id(origen['item'])}/file/{_id(origen['ino'])}/download", destino,
                   pieza["bytes"], avance, detener)
        else:
            _copiar(origen, destino, avance, detener)
    except OSError as e:
        raise ErrorFuente(_("couldn't copy “{title}”: {error}").format(
            title=pieza["titulo"], error=e.strerror or type(e).__name__)) from None
    if avance:
        avance(1.0)


def portada(programa, destino):
    """Deja en destino la portada del programa (JPEG, PNG o WebP, como venga). False si no tiene o no se pudo."""
    origen = programa["origen"]
    try:
        if origen["fuente"] == ABS:
            if not origen.get("portada"):
                return False
            _bajar(_exigir_conf(), f"/api/items/{_id(origen['item'])}/cover?width=600&format=jpeg", destino,
                   tipo="image/")
            return True
        return _portada_carpeta(programa, destino)
    except (ErrorFuente, OSError):
        return False


# ------------------------------------------------------------------ Audiobookshelf: la conexión

def _archivo_abs():
    return os.path.join(core.CONFIG_DIR, "audiobookshelf.json")


def conf_abs():
    """{"url", "token"}, o None si no está configurado."""
    try:
        with open(_archivo_abs(), encoding="utf-8") as f:
            d = json.load(f)
        url, token = d["url"], d["token"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return {"url": url, "token": token} if isinstance(url, str) and isinstance(token, str) and url and token else None


def _exigir_conf():
    c = conf_abs()
    if c is None:
        raise ErrorFuente(_("Audiobookshelf isn't set up. Add its address and key in Preferences."))
    return c


def guardar_abs(url, token):
    """Guarda la conexión (permisos 600); con la url vacía, la borra. ErrorFuente si no tienen sentido."""
    if not (url or "").strip():
        with contextlib.suppress(FileNotFoundError):
            os.remove(_archivo_abs())
        return
    c = {"url": _url_base(url), "token": _token(token)}
    core.escribir_atomico(_archivo_abs(), json.dumps(c, indent=2))      # (mkstemp: nace con permisos 600)


def _url_base(url):
    """La dirección normalizada, sin barra final; puede traer una subruta."""
    mala = ErrorFuente(_("the Audiobookshelf address isn't valid. It looks like http://server:13378"))
    try:
        u = urllib.parse.urlsplit((url or "").strip())
        u.port      # (ValueError si no es un número)
    except ValueError:
        raise mala from None
    if u.scheme.lower() not in ("http", "https") or not u.hostname or u.username is not None or u.query or u.fragment \
            or re.search(r"[\s\x00-\x1f]", u.netloc):
        raise mala
    ruta = urllib.parse.quote(u.path.rstrip("/"), safe="/%~+,;=:@!$&'()*")
    return urllib.parse.urlunsplit((u.scheme.lower(), u.netloc, ruta, "", ""))


def _token(token):
    """La llave sin espacios alrededor. Con un salto de línea adentro, http.client la mostraría en su error."""
    token = (token or "").strip()
    if not re.fullmatch(r"[\x21-\x7e]+", token):
        raise ErrorFuente(_("the Audiobookshelf key is missing or isn't valid"))
    return token


def _id(x):
    """Un identificador que va en una ruta del servidor: sin nada que la pueda cambiar («..», «/», «?»)."""
    if not isinstance(x, str) or not _ID.fullmatch(x):
        raise ErrorFuente(_("Audiobookshelf sent something unexpected"))
    return x


def _origen_url(url):
    u = urllib.parse.urlsplit(url)
    return u.scheme.lower(), (u.hostname or "").lower(), u.port or {"http": 80, "https": 443}.get(u.scheme.lower())


class _MismoOrigen(urllib.request.HTTPRedirectHandler):
    """Sigue una redirección solo dentro del mismo servidor: urllib le mandaría la llave a cualquiera."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        try:
            igual = _origen_url(req.full_url) == _origen_url(newurl)
        except ValueError:
            igual = False
        if not igual:
            raise ErrorFuente(_("Audiobookshelf redirects to another address. Use that address in Preferences."))
        return super().redirect_request(req, fp, code, msg, headers, newurl)


@contextlib.contextmanager
def _pedir(c, ruta, metodo="GET", datos=None, espera=None, acepta="*/*"):
    """La respuesta de Audiobookshelf. Cualquier fallo, también al leerla, sale como ErrorFuente. Un OSError del bloque
    que no sea de la red (el disco lleno al guardar) lo separa _bajar."""
    cabeceras = {"Authorization": "Bearer " + _token(c["token"]), "Accept": acepta}
    if datos is not None:
        cabeceras["Content-Type"] = "application/json"
    try:
        req = urllib.request.Request(_url_base(c["url"]) + ruta, method=metodo, headers=cabeceras,
                                     data=None if datos is None else json.dumps(datos).encode())
        with urllib.request.build_opener(_MismoOrigen).open(req, timeout=espera or ESPERA) as r:
            yield r
    except urllib.error.HTTPError as e:
        e.close()
        if e.code in (401, 403):
            raise ErrorFuente(_("Audiobookshelf didn't accept the key")) from None
        if e.code == 404:
            raise _NoEsta(_("it's no longer in Audiobookshelf, or the address isn't right")) from None
        raise ErrorFuente(_("Audiobookshelf answered with an error ({code})").format(code=e.code)) from None
    except (OSError, http.client.HTTPException) as e:       # (URLError y los tiempos de espera son OSError)
        raise _SinRed(_("couldn't reach Audiobookshelf: {error}").format(error=_motivo(e))) from None
    except ValueError:
        raise ErrorFuente(_("the Audiobookshelf address isn't valid. It looks like http://server:13378")) from None


def _motivo(e):
    """Un fallo de la red, en palabras de quien usa la aplicación."""
    e = e.reason if isinstance(getattr(e, "reason", None), Exception) else e
    if isinstance(e, TimeoutError):
        return _("it took too long to answer")
    if isinstance(e, ConnectionRefusedError):
        return _("it refused the connection. Is it running, and is the port right?")
    if isinstance(e, socket.gaierror):
        return _("the server wasn't found. Is the address right?")
    if isinstance(e, ssl.SSLCertVerificationError):
        return _("its certificate isn't valid")
    if isinstance(e, ssl.SSLError):
        return _("the secure connection failed. Does its address start with http:// instead?")
    if isinstance(e, (ConnectionError, http.client.IncompleteRead)):      # (RemoteDisconnected es un ConnectionError)
        return _("it cut off the answer")
    if isinstance(e, http.client.HTTPException):
        return _("it answered something that can't be understood")
    if getattr(e, "errno", None) in (errno.ENETUNREACH, errno.EHOSTUNREACH, errno.ENETDOWN, errno.EHOSTDOWN):
        return _("this computer has no way to get to it. Is the network connected?")
    return _("the connection failed")


def _json(c, ruta):
    with _pedir(c, ruta, acepta="application/json") as r:
        datos = r.read()
    try:
        d = json.loads(datos)
    except ValueError:
        d = None
    if not isinstance(d, dict):
        raise ErrorFuente(_("that address answers, but it isn't Audiobookshelf"))
    return d


def _lista(d, clave):
    """d[clave], que tiene que ser una lista: si falta, no es lo mismo que vacía."""
    v = d.get(clave)
    if not isinstance(v, list):
        raise ErrorFuente(_("Audiobookshelf sent something unexpected"))
    return v


def _bajar(c, ruta, destino, bytes_=0, avance=None, detener=None, tipo=None):
    """Baja a destino. Menos bytes de los anunciados es un error (http.client no lo dice al leer por trozos)."""
    disco = []

    def trozos(r):
        while True:
            t = r.read1(TROZO)
            if not t:
                break
            leidos[0] += len(t)
            yield t
        if esperados is not None and leidos[0] != esperados:
            raise ErrorFuente(_("the download was cut off"))

    with _pedir(c, ruta, espera=ESPERA_DESCARGA, acepta="image/jpeg" if tipo else "*/*") as r:
        clase = r.headers.get_content_type()
        if clase == "text/html" or (tipo and not clase.startswith(tipo)):     # (la página de entrada de un proxy)
            raise ErrorFuente(_("Audiobookshelf sent something unexpected"))
        largo, leidos = r.headers.get("Content-Length"), [0]
        # (sin Content-Length, un corte limpio solo se nota comparando con el tamaño que dijo la biblioteca)
        esperados = int(largo) if largo and largo.isdigit() else (bytes_ or None)
        try:
            _guardar_en(destino, _de_red(trozos(r)), esperados or 0, avance, detener)
        except OSError as e:
            disco.append(e)
        except _Red as e:
            raise e.error from None
    if disco:
        raise disco[0]


class _Red(Exception):
    """Un error de la red mientras se escribe, para no confundirlo con uno del disco."""

    def __init__(self, error):
        super().__init__()
        self.error = error


def _de_red(trozos):
    try:
        yield from trozos
    except (OSError, http.client.HTTPException) as e:
        raise _Red(e) from None


def probar_abs(url, token):
    """{"usuario", "podcasts": cuántos, "libros": cuántos} con esos datos, sin guardarlos. ErrorFuente si no sirven."""
    c = {"url": url, "token": token}
    out = {"usuario": _texto(_yo(c).get("username")), "podcasts": 0, "libros": 0}
    for b in _lista(_json(c, "/api/libraries"), "libraries"):
        tipo = BIBLIOTECAS.get(b.get("mediaType")) if isinstance(b, dict) else None
        if tipo:
            total = _json(c, f"/api/libraries/{_id(b.get('id'))}/items?limit=1&minified=1").get("total")
            out["podcasts" if tipo == "podcast" else "libros"] += total if isinstance(total, int) else 0
    return out


def _yo(c):
    """El usuario de la llave. Si no trae su progreso, eso no es Audiobookshelf."""
    try:
        d = _json(c, "/api/me")
    except _NoEsta:
        raise ErrorFuente(_("that address answers, but it isn't Audiobookshelf")) from None
    _lista(d, "mediaProgress")
    return d


# ------------------------------------------------------------------ Audiobookshelf: leer y marcar

def _leer_abs(tipos, parar):
    c = _exigir_conf()
    try:
        terminados = {(p.get("libraryItemId"), p.get("episodeId") or None)
                      for p in _lista(_yo(c), "mediaProgress") if p.get("isFinished")}
        ids = {}
        for b in _lista(_json(c, "/api/libraries"), "libraries"):
            tipo = BIBLIOTECAS.get(b.get("mediaType"))
            if tipo not in tipos:
                continue
            _seguir(parar)
            d = _json(c, f"/api/libraries/{_id(b['id'])}/items?limit=0")
            items = _lista(d, "results")
            if isinstance(d.get("total"), int) and d["total"] > len(items):
                raise ErrorFuente(_("Audiobookshelf sent only part of a library"))
            ids.update((_id(i["id"]), tipo) for i in items if not i.get("isMissing"))
        items = list(_a_la_vez(lambda i: _item(c, i), ids, A_LA_VEZ, parar))
        programas = [_programa_abs(i, tipo, d, terminados) for (i, tipo), d in zip(ids.items(), items)]
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
        raise ErrorFuente(_("Audiobookshelf sent something unexpected")) from None
    programas = [p for p in programas if p]
    if not any(p["piezas"] for p in programas):
        raise ErrorFuente(_("Audiobookshelf has no podcasts or audiobooks with audio") if len(tipos) > 1 else
                          _("Audiobookshelf has no podcasts with audio") if tipos == ("podcast",) else
                          _("Audiobookshelf has no audiobooks with audio"))
    return _ordenar(programas)


def _item(c, i):
    """Un elemento con todo. Si el servidor contesta con otro, sus episodios pasarían por los de este."""
    d = _json(c, f"/api/items/{i}?expanded=1")
    if d.get("id") != i:
        raise ErrorFuente(_("Audiobookshelf sent something unexpected"))
    return d


def _id_archivo(archivo):
    """El id de una parte de un libro. No sale del inodo (ino): cambia al mover la biblioteca a otro disco, y todo se
    copiaría otra vez."""
    m = archivo["metadata"]
    nombre = str(m.get("relPath") or m.get("filename") or archivo["ino"])
    return "a-" + hashlib.sha1(nombre.encode("utf-8", "backslashreplace"), usedforsecurity=False).hexdigest()[:12]


def _pieza_abs(ident, item, archivo, titulo, seg, terminado, fecha_ms=None, descripcion=""):
    m = archivo["metadata"]
    ext = str(m.get("ext") or "").lower()
    cambio = int(m.get("mtimeMs") or 0)
    tamano = int(m.get("size") or 0)
    nombre = _texto(os.path.splitext(str(m.get("filename") or ""))[0])
    return {"id": ident, "titulo": _texto(titulo) or nombre or ident, "fecha": int(fecha_ms or cambio) // 1000,
            "seg": float(seg or archivo.get("duration") or 0), "bytes": tamano,
            "ext": ext if _EXT.fullmatch(ext) else ".mp3", "terminado": terminado, "clave": f"{tamano}-{cambio}",
            "descripcion": _texto_plano(descripcion),
            "origen": {"fuente": ABS, "item": item, "ino": _id(str(archivo["ino"]))}}, nombre


def _programa_abs(item, tipo, d, terminados):
    """El programa de un elemento de Audiobookshelf; None si no está en su disco o es un libro sin audio. Un podcast sin
    episodios sí sale, con piezas vacías: existe, y omitirlo lo haría pasar por un programa elegido que falta."""
    if d.get("isMissing"):
        return None
    medio = d["media"]
    meta = medio["metadata"]
    titulo = _texto(meta.get("title")) or _texto(d.get("relPath")) or item
    ident, listo = f"{ABS}:{item}", None
    if tipo == "podcast":
        piezas = _mas_nuevas_primero(
            _pieza_abs(f"{ident}:{_id(e['id'])}", item, e["audioFile"], e.get("title"), e.get("duration"),
                       (item, e["id"]) in terminados, e.get("publishedAt"), e.get("description"))[0]
            for e in _lista(medio, "episodes") if e.get("audioFile"))
        autor = _texto(meta.get("author"))
    else:
        listo = (item, None) in terminados
        archivos = sorted((a for a in _lista(medio, "audioFiles") if not a.get("exclude")),
                          key=lambda a: a.get("index") or 0)
        pares = [_pieza_abs(f"{ident}:{_id_archivo(a)}", item, a,
                            titulo if len(archivos) == 1 else (a.get("metaTags") or {}).get("tagTitle"),
                            a.get("duration"), listo, None, meta.get("description")) for a in archivos]
        piezas = [p for p, _n in pares]
        _titulos_distintos(piezas, [n or p["titulo"] for p, n in pares])
        autor = _texto(meta.get("authorName"))
    if not piezas and tipo != "podcast":
        return None
    return _armar(ident, tipo, titulo, autor, {"fuente": ABS, "item": item, "portada": bool(medio.get("coverPath"))},
                  piezas, listo)


def marcar_terminados(ids):
    """Marca en Audiobookshelf lo terminado y devuelve los ids aceptados; los demás se mandan otra vez después.
    No falla. Acepta ids de episodio (abs:item:episodio), de libro (abs:item) y de un archivo de un libro (abs:item:a-…,
    o solo cifras, como fueron antes), que marca el libro ENTERO: quien llama espera a que se hayan oído todos. Uno que
    ya no existe (404) cuenta como aceptado: no hay a quién decírselo."""
    rutas = collections.defaultdict(set)
    for i in ids:
        partes = str(i).split(":")
        if partes[0] != ABS or len(partes) not in (2, 3) or not all(_ID.fullmatch(p) for p in partes[1:]):
            continue
        if len(partes) == 3 and _PARTE.fullmatch(partes[2]):
            partes.pop()
        rutas["/".join(partes[1:])].add(i)
    aceptados, c = set(), conf_abs()
    if not rutas or c is None:
        return aceptados
    try:
        _yo(c)      # (con la dirección mal puesta todo daría 404, y se perdería lo anotado)
        for ruta, suyos in rutas.items():
            try:
                with _pedir(c, "/api/me/progress/" + ruta, "PATCH", {"isFinished": True}) as r:
                    r.read()
            except _NoEsta:
                pass
            except _SinRed:
                raise
            except ErrorFuente:
                continue
            aceptados |= suyos
    except ErrorFuente:
        pass
    return aceptados


# ------------------------------------------------------------------ una carpeta del computador

def carpetas():
    """{"podcast": ruta, "libro": ruta}, "" la que no esté elegida."""
    p = core.preferencias()
    return {t: os.path.abspath(os.path.expanduser(p[k])) if isinstance(p.get(k), str) and p[k].strip() else ""
            for t, k in TIPOS.items()}


class _Carpeta:
    """Una carpeta con audio, adentro o más abajo. rel: partes de la ruta desde la raíz. archivos: [(partes, ruta,
    bytes, fecha)]."""
    __slots__ = ("rel", "ruta", "archivos", "hijas")

    def __init__(self, rel, ruta):
        self.rel, self.ruta, self.archivos, self.hijas = rel, ruta, [], []

    def todos(self):
        return self.archivos + [a for h in self.hijas for a in h.todos()]


def _recorrer(raiz, ruta, rel=(), arriba=()):
    """El _Carpeta de ruta (OSError si algo no se puede leer). Un enlace que sale de la raíz, o que vuelve a una carpeta
    de más arriba, no se sigue."""
    c = _Carpeta(rel, ruta)
    arriba = (*arriba, os.path.realpath(ruta))
    with os.scandir(ruta) as entradas:
        entradas = sorted(entradas, key=lambda e: natural_key(e.name))
    for e in entradas:
        if e.name.startswith(".") or e.name.lower() in CARPETAS_BASURA:
            continue
        es_carpeta = e.is_dir()
        if not es_carpeta and os.path.splitext(e.name)[1].lower() not in AUDIO_EXT:
            continue
        real = os.path.realpath(e.path)
        if not core.esta_en(raiz, real) or (e.is_symlink() and not os.path.exists(real)):
            continue
        if es_carpeta:
            if real not in arriba:
                h = _recorrer(raiz, e.path, (*rel, e.name), arriba)
                if h.archivos or h.hijas:
                    c.hijas.append(h)
        elif e.is_file():
            st = os.stat(e.path)
            if st.st_size:
                c.archivos.append(((*rel, e.name), e.path, st.st_size, st.st_mtime))
    return c


def _libros(c):
    """Los libros de una carpeta: ella, si tiene audio suelto o solo discos («CD 1», «CD 2»); si no, es un autor o una
    serie, y son los de adentro."""
    if c.archivos or all(_DISCO.fullmatch(h.rel[-1]) for h in c.hijas):
        return [c]
    return [x for h in c.hijas for x in _libros(h)]


def _leer_carpetas(tipos, parar):
    arboles, elegidas = [], carpetas()
    for tipo in tipos:
        raiz = elegidas[tipo]
        if not raiz:
            continue
        _seguir(parar)
        if not os.path.isdir(raiz):
            raise ErrorFuente(_("the folder isn't there ({path}). Is its disk connected?").format(path=_texto(raiz)))
        try:
            arbol = _recorrer(os.path.realpath(raiz), raiz)
        except OSError as e:
            raise ErrorFuente(_("couldn't read the folder {path}: {error}").format(
                path=_texto(e.filename or raiz), error=e.strerror or type(e).__name__)) from None
        if not (arbol.archivos or arbol.hijas):
            raise ErrorFuente(_("there's no audio in the folder {path}. Is its disk connected?").format(
                path=_texto(raiz)))
        arboles.append((tipo, raiz, arbol))
    if not arboles:
        raise ErrorFuente(_("no folder with podcasts or audiobooks has been chosen") if len(tipos) > 1 else
                          _("no folder with podcasts has been chosen") if tipos == ("podcast",) else
                          _("no folder with audiobooks has been chosen"))
    etiquetas = _etiquetas([a for _t, _r, arbol in arboles for a in arbol.todos()],
                           [r for t, r in elegidas.items() if r and t not in tipos], parar)
    programas = []
    for tipo, raiz, arbol in arboles:
        for a in arbol.archivos:
            programas.append(_programa_carpeta(tipo, raiz, a[0], None, [a], etiquetas))
        for h in arbol.hijas:
            for c in (_libros(h) if tipo == "libro" else [h]):
                programas.append(_programa_carpeta(tipo, raiz, c.rel, c.ruta, c.todos(), etiquetas))
    return _ordenar(programas)


def _programa_carpeta(tipo, raiz, rel, carpeta, archivos, etiquetas):
    """carpeta: None si es un archivo suelto."""
    def ident(partes):
        return f"dir:{tipo}:" + "/".join(partes).encode("utf-8", "backslashreplace").decode("utf-8")
    piezas = []
    for partes, ruta, tamano, fecha in sorted(archivos, key=lambda a: [natural_key(p) for p in a[0]]):
        e = etiquetas.get(ruta, {})
        nombre = _texto(os.path.splitext(partes[-1])[0])
        piezas.append(({"id": ident(partes), "titulo": e.get("titulo") or nombre, "autor": e.get("autor") or "",
                        "fecha": _fecha(e.get("fecha"), fecha), "seg": e.get("seg") or 0, "bytes": tamano,
                        "ext": os.path.splitext(partes[-1])[1].lower(), "terminado": False,
                        "clave": f"{tamano}-{int(fecha)}", "descripcion": e.get("descripcion") or "",
                        "origen": {"fuente": CARPETA, "raiz": raiz, "ruta": ruta}}, nombre))
    nombres = [n for _p, n in piezas]
    piezas = [p for p, _n in piezas]
    autores = collections.Counter(p["autor"] for p in piezas if p["autor"])
    autor = autores.most_common(1)[0][0] if autores else ""
    if tipo == "podcast":
        piezas = _mas_nuevas_primero(piezas)
    else:
        _titulos_distintos(piezas, nombres)
        if carpeta and len(rel) > 1:        # Autor/Libro
            autor = _texto(rel[0])
    titulo = _texto(rel[-1]) if carpeta else piezas[0]["titulo"]
    return _armar(ident(rel), tipo, titulo, autor, {"fuente": CARPETA, "raiz": raiz, "ruta": carpeta}, piezas, False)


_FECHA = re.compile(r"(\d{4})(?:-?(\d\d)(?:-?(\d\d)(?:[T ](\d\d):(\d\d))?)?)?(?!\d)")


def _fecha(etiqueta, del_archivo):
    """Segundos desde 1970: la etiqueta de fecha, o la del archivo si no hay o no sirve. De una que solo dice el año no
    se sabe qué episodio es más nuevo: si el archivo es de ese año, vale más su fecha."""
    m = _FECHA.match((etiqueta or "").strip())
    if m:
        a, mes, dia, h, minuto = (int(x) if x else None for x in m.groups())
        if mes is None and a == time.gmtime(max(del_archivo, 0)).tm_year:
            return max(int(del_archivo), 0)
        if a >= 1970 and 1 <= (mes or 1) <= 12 and 1 <= (dia or 1) <= calendar.monthrange(a, mes or 1)[1] \
                and (h or 0) < 24 and (minuto or 0) < 60:
            # (sin hora, a mediodía: así es el mismo día en casi cualquier zona horaria)
            return calendar.timegm((a, mes or 1, dia or 1, 12 if h is None else h, minuto or 0, 0))
    return max(int(del_archivo), 0)


# ------------------------------------------------------------------ las etiquetas de los archivos

def _leer_detalles():
    try:
        with open(DETALLES, encoding="utf-8") as f:
            d = json.load(f)
        return d["archivos"] if d["version"] == DETALLES_VERSION and isinstance(d["archivos"], dict) else {}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def _guardar_detalles(leidas):
    with contextlib.suppress(OSError):      # (sin caché se vuelve a leer: más lento, no peor)
        core.escribir_atomico(DETALLES, json.dumps({"version": DETALLES_VERSION, "archivos": leidas}))


def _etiquetas(archivos, sin_leer=(), parar=lambda: False):
    """{ruta: {seg, titulo, autor, fecha, descripcion}} de los archivos: lo recordado mientras no cambien de tamaño ni
    de fecha, y lo demás con ffprobe, varios a la vez. sin_leer: las carpetas elegidas que no se leyeron esta vez, para
    no olvidar lo suyo."""
    antes, leidas, faltan = _leer_detalles(), {}, []
    leidas.update((ruta, d) for ruta, d in antes.items() if any(core.esta_en(r, ruta) for r in sin_leer))
    for _rel, ruta, tamano, fecha in archivos:
        d = antes.get(ruta)
        if isinstance(d, list) and len(d) == 3 and d[:2] == [tamano, fecha] and isinstance(d[2], dict):
            leidas[ruta] = d
        else:
            faltan.append((ruta, tamano, fecha))
    if faltan:
        # (si se corta a mitad, lo ya leído cuenta la próxima vez hasta el último guardado)
        for n, ((ruta, tamano, fecha), e) in enumerate(zip(faltan, _a_la_vez(
                lambda a: _etiquetas_de(a[0]), faltan, min(os.cpu_count() or 4, 8), parar)), 1):
            if e is not None:
                leidas[ruta] = [tamano, fecha, e]
            if n % GUARDAR_CADA == 0:
                _guardar_detalles(leidas)
    if faltan or len(leidas) != len(antes):
        _guardar_detalles(leidas)
    return {a[1]: leidas[a[1]][2] for a in archivos if a[1] in leidas}


def _etiquetas_de(ruta):
    """Las etiquetas de un archivo; None si ffprobe no lo pudo leer (se usan su nombre y su fecha, y no se recuerda)."""
    try:
        d = media._ffprobe(ruta, "-select_streams", "a:0", "-show_entries", "format=duration:format_tags:stream_tags")
    except OSError:
        return None
    if not d.get("format"):
        return None
    t = {}      # (en Ogg y Opus las etiquetas están en la pista de audio)
    for parte in (*(d.get("streams") or []), d["format"]):
        t.update((k.lower(), v) for k, v in (parte.get("tags") or {}).items() if str(v).strip())
    try:
        seg = float(d["format"].get("duration") or 0)
    except ValueError:
        seg = 0
    return {"seg": seg, "titulo": _texto(t.get("title")), "autor": _texto(t.get("album_artist") or t.get("artist")),
            "fecha": _texto(t.get("date") or t.get("tdrl") or t.get("year")),
            "descripcion": _texto_plano(t.get("description") or t.get("synopsis") or t.get("comment"))[:4000]}


# ------------------------------------------------------------------ copiar de la carpeta

def _copiar(origen, destino, avance, detener):
    ruta = origen["ruta"]
    if not core.esta_en(os.path.realpath(origen["raiz"]), os.path.realpath(ruta)):
        raise ErrorFuente(_("the file is no longer in the folder"))
    with open(ruta, "rb") as f:
        total = os.fstat(f.fileno()).st_size

        def trozos():
            n = 0
            while t := f.read(TROZO):
                n += len(t)
                yield t
            if n != total:
                raise ErrorFuente(_("the file changed while it was being copied"))
        _guardar_en(destino, trozos(), total, avance, detener)


def _portada_carpeta(programa, destino):
    """La imagen que haya en la carpeta del programa (cover, folder…, o la única que haya); si no, la que traiga adentro
    su primer archivo."""
    raiz, carpeta = os.path.realpath(programa["origen"]["raiz"]), programa["origen"]["ruta"]
    if carpeta:
        imagenes = {}
        for n in sorted(os.listdir(carpeta)):
            base, ext = os.path.splitext(n.lower())
            if ext in media.IMAGE_EXT and not n.startswith(".") \
                    and core.esta_en(raiz, os.path.realpath(os.path.join(carpeta, n))):
                imagenes.setdefault(base, os.path.join(carpeta, n))
        elegida = next((imagenes[b] for b in media.IMAGE_NAMES if b in imagenes), None)
        if elegida is None and len(imagenes) == 1:
            elegida = next(iter(imagenes.values()))
        if elegida:
            _copiar({"raiz": raiz, "ruta": elegida}, destino, None, None)
            return True
    if not shutil.which("ffmpeg"):
        return False
    tmp = destino + PARCIAL
    try:
        r = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", "-i", programa["piezas"][0]["origen"]["ruta"],
                            "-map", "0:v:0", "-frames:v", "1", "-c:v", "mjpeg", "-f", "image2pipe", tmp],
                           capture_output=True, stdin=subprocess.DEVNULL, timeout=60, check=False,
                           **core.system.child_kwargs())
        if r.returncode or not os.path.getsize(tmp):
            return False
        core.reemplazar(tmp, destino)
        return True
    except subprocess.TimeoutExpired:
        return False
    finally:
        with contextlib.suppress(OSError):
            os.remove(tmp)
