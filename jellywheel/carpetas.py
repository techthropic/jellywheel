# SPDX-FileCopyrightText: 2026 Techthropic
# SPDX-License-Identifier: GPL-3.0-or-later
"""La música elegida en carpetas del computador, sin Jellyfin: leer la carpeta de la música (artistas, álbumes y listas
.m3u), marcar y desmarcar, y saber qué falta. No usa GTK: lo usan la ventana y el ícono.

Lo elegido se guarda en CONF por reproductor ("carpetas" y "listas_m3u": rutas dentro de la carpeta de la música, como
las entiende musicsync/folders.py) y la selección de Jellyfin se conserva aparte, para poder volver a ella:
- «Artista» o «Artista/Álbum»: todo lo que hay adentro, y lo que se le agregue después;
- «Artista/.» : solo las canciones sueltas de esa carpeta; «.»: las sueltas de la carpeta de la música.

Quien de verdad impide vaciar un reproductor es music-sync, que revisa la selección contra los archivos justo antes de
sincronizar; lo de aquí avisa antes y en el idioma del usuario."""
import concurrent.futures
import contextlib
import json
import os
import posixpath

from jellywheel import core
from jellywheel.core import _, ngettext

if core.musicsync is not None:      # (sin music-sync, la ventana y el ícono lo dicen en vez de caerse)
    from musicsync import folders, library, media, room
    from musicsync.names import loose, natural_key

DETALLES = os.path.join(core.CACHE, "songs.json")    # lo que se leyó de cada archivo, para no leerlo otra vez
GUARDAR_CADA = 500                                   # archivos leídos entre un guardado de DETALLES y otro


class Carpeta:
    """Una fila para marcar: un artista (con sus álbumes en hijos) o un álbum. entrada: lo que se guarda al marcarla."""
    __slots__ = ("nombre", "entrada", "canciones", "hijos", "padre")

    def __init__(self, nombre, entrada, padre=None):
        self.nombre, self.entrada, self.padre = nombre, entrada, padre
        self.canciones, self.hijos = [], []


class Lista:
    """Un archivo .m3u: canciones son las que están en la carpeta de la música; fuera, cuántas entradas no están.
    error: por qué no se pudo leer (None si se pudo)."""
    __slots__ = ("nombre", "entrada", "canciones", "fuera", "error")

    def __init__(self, nombre, entrada, canciones=(), fuera=0, error=None):
        self.nombre, self.entrada, self.canciones = nombre, entrada, list(canciones)
        self.fuera, self.error = fuera, error


class Biblioteca:
    """Lo que hay en la carpeta de la música. canciones: {ruta: lo que pide core.costo}."""

    def __init__(self, lib):
        self.lib, self.raiz = lib, lib.root
        self.canciones, self.rutas, self.fechas = {}, {}, {}
        self.carpetas, self.listas = [], []


def filtro(texto):
    """Para el buscador: una función que dice si un nombre lo contiene, sin mirar mayúsculas, acentos ni signos."""
    clave, crudo = loose(texto), texto.strip().casefold()
    if not clave:                    # (solo signos: «!!!»)
        return lambda nombre: crudo in nombre.casefold()
    return lambda nombre: clave in loose(nombre) or crudo in nombre.casefold()


def _tamano_y_fecha(lib, ruta):
    try:
        if not lib.remote:
            st = os.stat(ruta)
            return st.st_size, st.st_mtime
        return lib.size(ruta), lib.mtime(ruta)
    except OSError:
        return 0, 0


def escanear(lib=None):
    """Lee la carpeta de la música: nombres, tamaños y fechas, y las listas .m3u; de las canciones no abre ninguna
    (detalles lo hace después). library.LibraryError u OSError si no se puede leer."""
    lib = lib or library.open_library(core.settings.load())
    lib.check()

    def fallo(e):
        raise e
    b = Biblioteca(lib)
    m3u = []
    for raiz, archivos in folders.walk(lib, fallo):
        for n in archivos:
            ruta = lib.join(raiz, n)
            ext = os.path.splitext(n)[1].lower()
            if ext in media.AUDIO_EXT:
                rel = lib.rel(ruta)
                tamano, fecha = _tamano_y_fecha(lib, ruta)
                b.rutas[rel], b.fechas[rel] = ruta, fecha
                b.canciones[rel] = {"bytes": tamano, "seg": 0, "ext": ext, "codec": "", "bits": 0, "hz": 0,
                                    "album": posixpath.dirname(rel)}
            elif folders.is_playlist(n):
                m3u.append((lib.rel(ruta), ruta))
    _armar(b)
    pistas = folders.Tracks(b.canciones)
    for rel, ruta in m3u:
        try:
            li = folders.read_list(lib, rel, ruta, pistas)
            b.listas.append(Lista(li.name, rel, (t[0] for t in li.tracks), len(li.missing) + len(li.outside)))
        except OSError as e:
            b.listas.append(Lista(folders.playlist_name(rel), rel, error=str(e)))
    b.listas.sort(key=lambda li: natural_key(li.nombre))
    _poner_detalles(b, _leer_detalles(b.raiz))
    return b


def _armar(b):
    """b.carpetas: los artistas (las carpetas de arriba) con sus álbumes, y al final las canciones sueltas."""
    tops, albumes, sueltas = {}, {}, Carpeta(_("Songs Not in Any Folder"), folders.LOOSE)
    for rel in b.canciones:
        partes = rel.split("/")
        if len(partes) == 1:
            sueltas.canciones.append(rel)
            continue
        a = tops.get(partes[0])
        if a is None:
            a = tops[partes[0]] = Carpeta(partes[0], partes[0])
        a.canciones.append(rel)
        en_album = len(partes) > 2
        entrada = f"{partes[0]}/{partes[1] if en_album else folders.LOOSE}"
        h = albumes.get(entrada)
        if h is None:
            h = albumes[entrada] = Carpeta(partes[1] if en_album else _("Songs Not in an Album"), entrada, a)
            a.hijos.append(h)
        h.canciones.append(rel)
    b.carpetas = sorted(tops.values(), key=lambda c: natural_key(c.nombre))
    for a in b.carpetas:
        a.hijos.sort(key=lambda h: (h.entrada.endswith("/" + folders.LOOSE), natural_key(h.nombre)))
    if sueltas.canciones:
        b.carpetas.append(sueltas)


# ------------------------------------------------------------------ duración y códec (para estimar el espacio)
# Un MP3 se copia tal cual: basta su tamaño. De los demás hace falta la duración (lo que ocupa el MP3 convertido) y, en
# un .m4a, si es AAC o ALAC. Se leen una vez y se recuerdan mientras el archivo no cambie de tamaño ni de fecha;
# mientras tanto, core.costo estima por el tamaño y el bit rate típico del formato.

def _leer_detalles(raiz):
    try:
        with open(DETALLES, encoding="utf-8") as f:
            d = json.load(f)
        return d["canciones"] if d["raiz"] == raiz and isinstance(d["canciones"], dict) else {}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def _poner_detalles(b, leidos):
    for rel, c in b.canciones.items():
        d = leidos.get(rel)
        if isinstance(d, list) and len(d) == 4 and d[:2] == [c["bytes"], b.fechas[rel]]:
            c["seg"], c["codec"] = d[2] or 0, d[3] or ""
            c["leida"] = True


def _guardar_detalles(b):
    canciones = {rel: [c["bytes"], b.fechas[rel], c["seg"], c["codec"]] for rel, c in b.canciones.items()
                 if c.get("leida")}
    with contextlib.suppress(OSError):      # (sin caché se vuelve a leer: más lento, no peor)
        core.escribir_atomico(DETALLES, json.dumps({"raiz": b.raiz, "canciones": canciones}, ensure_ascii=False))


def _duracion_y_codec(lib, ruta, ext):
    """(segundos, códec), 0 y "" lo que no se sepa. FLAC: su cabecera. Lo demás, ffprobe (no en un recurso que lee
    music-sync por su cuenta: habría que bajar cada archivo entero)."""
    try:
        if ext == ".flac":
            info = room.flac_info(lib.head(ruta, 8192))
            if info:
                return info[0], "flac"
        if lib.remote:
            return 0, ""
        d = media._ffprobe(ruta, "-select_streams", "a:0", "-show_entries", "format=duration:stream=codec_name")
        return (float((d.get("format") or {}).get("duration") or 0),
                ((d.get("streams") or [{}])[0]).get("codec_name") or "")
    except (OSError, ValueError):
        return 0, ""


def pendientes(b):
    return [rel for rel, c in b.canciones.items() if c["ext"] != ".mp3" and not c.get("leida")]


def detalles(b, parar=lambda: False):
    """Lee la duración y el códec de lo que falte (varios a la vez) y los recuerda. Tarda: va en un hilo. Devuelve
    cuántos leyó."""
    faltan, n = pendientes(b), 0
    if not faltan:
        return 0

    def leer(rel):
        return rel, None if parar() else _duracion_y_codec(b.lib, b.rutas[rel], b.canciones[rel]["ext"])
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(os.cpu_count() or 4, 8)) as hilos:
        for rel, d in hilos.map(leer, faltan):
            if d is None:
                continue
            c = b.canciones[rel]
            c["seg"], c["codec"] = d
            c["leida"] = True
            n += 1
            if n % GUARDAR_CADA == 0:
                _guardar_detalles(b)
    if n:
        _guardar_detalles(b)
    return n


# ------------------------------------------------------------------ lo elegido

class Seleccion:
    """Las carpetas y listas marcadas de un reproductor, sobre una Biblioteca."""

    def __init__(self, b, c):
        self.b = b
        self.carpetas, self.listas = set(core.lista_de(c, "carpetas")), list(core.lista_de(c, "listas_m3u"))

    def valores(self):
        """Lo que se guarda en CONF."""
        return {"carpetas": sorted(self.carpetas, key=natural_key), "listas_m3u": list(self.listas)}

    def _debajo(self, carpeta):
        """Lo marcado dentro de una carpeta (sin contarla a ella)."""
        return {e for e in self.carpetas if e.startswith(carpeta.entrada + "/")}

    def estado(self, carpeta):
        """True: marcada entera; None: en parte; False: nada."""
        if carpeta.entrada in self.carpetas or (carpeta.padre and carpeta.padre.entrada in self.carpetas):
            return True
        return None if self._debajo(carpeta) else False

    def alternar(self, carpeta):
        """Marca una carpeta o, si ya está entera, la desmarca. Desmarcar un álbum de un artista marcado deja marcados
        los demás álbumes, uno por uno. Marcar todos los álbumes de un artista es marcar al artista: lo que se ve
        marcado entero incluye lo que se le agregue después."""
        padre, marcada = carpeta.padre, self.estado(carpeta) is True
        if marcada and padre and padre.entrada in self.carpetas:
            self.carpetas.discard(padre.entrada)
            self.carpetas |= {h.entrada for h in padre.hijos}
        self.carpetas -= self._debajo(carpeta) | {carpeta.entrada}
        if not marcada:
            self.carpetas.add(carpeta.entrada)
            if padre and all(self.estado(h) is True for h in padre.hijos):
                self.carpetas -= self._debajo(padre)
                self.carpetas.add(padre.entrada)

    def alternar_lista(self, lista):
        if lista.entrada in self.listas:
            self.listas.remove(lista.entrada)
        else:
            self.listas.append(lista.entrada)

    def quitar(self, entrada):
        self.carpetas.discard(entrada)
        self.listas = [e for e in self.listas if e != entrada]

    def canciones(self):
        """{ruta: canción} de todo lo elegido; una que está en una carpeta y en una lista cuenta una vez."""
        elegidas = folders.Chosen(self.carpetas)
        out = {rel: c for rel, c in self.b.canciones.items() if rel in elegidas}
        for li in self.b.listas:
            if li.entrada in self.listas:
                out.update((rel, self.b.canciones[rel]) for rel in li.canciones)
        return out

    def faltan(self):
        """Lo marcado que ya no está, no tiene música o no se puede leer: mientras siga marcado, no se sincroniza."""
        con_musica = set()
        elegidas = folders.Chosen(self.carpetas)
        for rel in self.b.canciones:
            con_musica |= elegidas.by(rel)
        sirven = {li.entrada for li in self.b.listas if not li.error and (li.canciones or not li.fuera)}
        return sorted(self.carpetas - con_musica, key=natural_key) + [e for e in self.listas if e not in sirven]


def nombre(entrada):
    """Una entrada elegida como se le muestra a una persona."""
    if entrada == folders.LOOSE:
        return _("Songs Not in Any Folder")
    partes = entrada.split("/")
    if partes[-1] == folders.LOOSE:
        return _("{folder} (songs not in an album)").format(folder=" – ".join(partes[:-1]))
    return folders.playlist_name(entrada) if folders.is_playlist(entrada) else " – ".join(partes)


def revisar(c):
    """Antes de sincronizar: core.SinSeleccion si la carpeta de la música o algo de lo elegido ya no está. Solo mira si
    existen (rápido); si tienen música lo revisa music-sync."""
    s = core.settings.load()
    if s.source != "local":
        return            # (un recurso de red que lee music-sync: lo revisa él)
    if not s.local_path or not os.path.isdir(s.local_path):
        raise core.SinSeleccion(_("the music folder isn't there ({path}). Is its disk connected?").format(
            path=s.local_path or _("not chosen")))

    def esta(e):
        ruta = os.path.join(s.local_path, *e.split("/"))
        return os.path.isfile(ruta) if folders.is_playlist(e) and e in core.lista_de(c, "listas_m3u") \
            else os.path.isdir(ruta)
    faltan = [e for e in core.lista_de(c, "carpetas") + core.lista_de(c, "listas_m3u") if not esta(e)]
    if faltan:
        nombres = ", ".join(_("“{name}”").format(name=nombre(e)) for e in faltan[:5])
        raise core.SinSeleccion(ngettext(
            "{n} of the chosen folders or playlists is no longer in the music folder: {names}. Check that its disk is "
            "connected, or remove it in Manage….",
            "{n} of the chosen folders or playlists are no longer in the music folder: {names}. Check that their disk "
            "is connected, or remove them in Manage….", len(faltan)).format(
                n=len(faltan), names=nombres + ("…" if len(faltan) > 5 else "")))


def describir(c):
    """Para el registro (en inglés)."""
    return (f"{len(core.lista_de(c, 'carpetas'))} folders ({', '.join(core.lista_de(c, 'carpetas')[:20])}), "
            f"{len(core.lista_de(c, 'listas_m3u'))} playlist files ({', '.join(core.lista_de(c, 'listas_m3u')[:20])})")
