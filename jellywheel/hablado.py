# SPDX-FileCopyrightText: 2026 Techthropic
# SPDX-License-Identifier: GPL-3.0-or-later
"""Podcasts y audiolibros en el reproductor: qué cambia y hacerlo. De dónde salen es cosa de fuentes.py.

- Qué va: con Audiobookshelf, los N episodios más recientes sin terminar de cada podcast elegido, más los ya empezados en
  el reproductor, y los libros elegidos sin terminar. Con una carpeta del computador, lo elegido tal como está en ella:
  allí no se mira qué se escuchó.
- Dónde: en un iPod con la base de datos de Apple, en iPod_Control/Music y registrados en ella (podcast o audiolibro); en
  otro reproductor, en Podcasts/ y Audiobooks/. El archivo mismo dice en sus etiquetas qué es, para los firmwares que no
  leen la base (ProkBox5g, Rockbox).
- Qué borra: solo lo que está en su manifiesto (MANIFIESTO), si el manifiesto es de este reproductor y el archivo sigue
  siendo el que se copió (_ajena); en la base de Apple, solo si la pista es el podcast o audiolibro que se puso. Si la
  fuente no se puede leer, está vacía o le falta un programa elegido, no se cambia nada; si un programa llega sin piezas,
  o un libro con menos partes, no se quita nada de él (_se_quedan).
- Lo terminado en el reproductor se anota en el manifiesto antes de quitar nada y se marca en Audiobookshelf; si no
  responde, queda pendiente. Una vez marcado, manda Audiobookshelf.

Los cortes (el cable, el proceso): antes de copiar un archivo, su entrada queda en "entrando"; antes de quitarlo, en
"saliendo". _asentar compara eso con lo que de verdad hay en la base y en el disco, y deja las tres cosas de acuerdo. Es
el mismo paso con el que termina una sincronización normal. En la base de Apple nunca queda una pista sin su archivo:
el archivo llega antes que la pista y se va después.
"""
import collections
import contextlib
import json
import os
import random
import re
import shutil
import string
import subprocess
import tempfile
import time
import types

from . import core, fuentes, plataforma, videos

_ = core._
ngettext = core.ngettext

if core.musicsync is not None:      # (sin music-sync, la ventana y el ícono lo dicen en vez de caerse)
    from musicsync import media, podcasts

MANIFIESTO = os.path.join(".jellywheel", "spoken.json")     # en el reproductor: lo que copió Jellywheel
CARPETAS = {"podcast": "Podcasts", "libro": "Audiobooks"}   # en un reproductor sin la base de Apple
GENEROS = {"podcast": "Podcast", "libro": "Audiobook"}      # (los que reconoce ProkBox5g)
POR_DEFECTO = {"hablado": False, "hablado_fuente": fuentes.ABS, "podcasts_abs": [], "libros_abs": [],
               "podcasts_carpeta": [], "libros_carpeta": [], "episodios": {}}
CLAVES = {"podcast": "podcasts_", "libro": "libros_"}       # en la configuración, más "abs" o "carpeta"
ORIGEN = {fuentes.ABS: "abs:", fuentes.CARPETA: "dir:"}      # con qué empiezan los ids de cada fuente
FEED = "jellywheel:"                                        # el feed de sus episodios en la base de Apple
EPISODIOS = 3                                               # de cada podcast, si no se eligió otro número
TRABAJO = os.path.join(core.CACHE, "spoken")                # en el computador: el archivo que se está preparando
PARCIAL = ".jellywheel-part"
SE_COPIAN = (".mp3", ".m4a", ".m4b", ".mp4", ".aac")        # lo demás se convierte a MP3
MP3_POR_SEGUNDO = 30_000                                    # bytes, por lo alto, de lo que se convierte
BYTES_FIJOS = 200_000                                       # etiquetas y carátula
FFMPEG_TIMEOUT = 3 * 3600
_RUTA_APPLE = re.compile(r"iPod_Control/Music/F\d\d/[^/\\]+")
_RUTA_CARPETA = re.compile(r"(Podcasts|Audiobooks)/[^/\\]+/[^/\\]+")


class ErrorHablado(Exception):
    """No se puede sincronizar lo hablado, o una pieza no se pudo preparar (se sigue con las demás)."""


class _Detenido(Exception):
    """El usuario pidió parar."""


# ------------------------------------------------------------------ lo elegido

def conf_hablado(c):
    return {**POR_DEFECTO, **{k: c[k] for k in POR_DEFECTO if c.get(k) is not None}}


def activo(c):
    """¿Está encendido? También sin nada elegido: lo que se desmarcó tiene que salir."""
    return bool(conf_hablado(c)["hablado"])


def _por_tipo(c):
    """{tipo: [ids elegidos]} de la fuente en uso, solo los tipos con algo elegido."""
    h = conf_hablado(c)
    sufijo = "carpeta" if h["hablado_fuente"] == fuentes.CARPETA else "abs"
    return {tipo: list(h[clave + sufijo]) for tipo, clave in CLAVES.items() if h[clave + sufijo]}


def _elegidos(c):
    return list(dict.fromkeys(i for ids in _por_tipo(c).values() for i in ids))


def faltantes(c, programas):
    existen = {p["id"] for p in programas}
    return [i for i in _elegidos(c) if i not in existen]


def _cuantos(c, programa):
    try:
        return max(int(conf_hablado(c)["episodios"].get(programa) or EPISODIOS), 1)
    except (TypeError, ValueError, AttributeError):
        return EPISODIOS


def seleccion(c, programas, empezados=(), terminados=()):
    """{id: pieza} de lo que debe estar en el reproductor, en orden: los podcasts y después los libros. empezados y
    terminados: ids según el reproductor (de pieza, o de libro). Con una carpeta no cuentan."""
    h = conf_hablado(c)
    if not h["hablado"]:
        return {}
    elegidos, out = set(_elegidos(c)), {}
    for p in sorted((p for p in programas if p["id"] in elegidos), key=lambda p: p["tipo"] != "podcast"):
        piezas = p["piezas"]
        if h["hablado_fuente"] != fuentes.CARPETA:
            if p["tipo"] == "podcast":
                piezas = [x for x in piezas if not x["terminado"] and x["id"] not in terminados]
                n = _cuantos(c, p["id"])
                piezas = [x for k, x in enumerate(piezas) if k < n or x["id"] in empezados]
            elif p["terminado"] or p["id"] in terminados:
                piezas = []
        out.update((x["id"], x) for x in piezas)
    return out


def estimado(pieza):
    """Bytes que ocupará en el reproductor: los del archivo, o una cota por la duración si hay que convertirlo."""
    if pieza["ext"].lower() in SE_COPIAN or not pieza["seg"]:
        return int(pieza["bytes"]) + BYTES_FIJOS
    return int(pieza["seg"] * MP3_POR_SEGUNDO) + BYTES_FIJOS


# ------------------------------------------------------------------ el manifiesto

def _entrada_buena(montaje, e):
    return (isinstance(e, dict) and isinstance(e.get("ruta"), str)
            and bool((_RUTA_APPLE if e.get("apple") else _RUTA_CARPETA).fullmatch(e["ruta"]))
            and not {".", ".."} & set(e["ruta"].split("/")) and core.dentro(montaje, e["ruta"]) is not None)


def leer_manifiesto(montaje):
    """{"piezas": {id: entrada}, "terminados": {id: {cuando, enviado, ruta, rutas}}, "entrando": {id: entrada},
    "saliendo": [[id, entrada]], "reproductor": id}, vacío si no hay archivo. OSError si está dañado: no se debe cambiar
    nada."""
    m = {"piezas": {}, "terminados": {}, "entrando": {}, "saliendo": [], "reproductor": ""}
    malo = _("it isn't what it should be")
    try:
        with open(os.path.join(montaje, MANIFIESTO), encoding="utf-8") as f:
            d = json.load(f)
        if not isinstance(d, dict) or d.get("version") != 1 or not isinstance(d.get("piezas"), dict):
            raise ValueError(malo)
        for k, vacio in list(m.items()):
            m[k] = d.get(k, vacio)
            if not isinstance(m[k], type(vacio)):
                raise ValueError(malo)
        if not m["reproductor"]:
            raise ValueError(malo)
        if not all(isinstance(x, list) and len(x) == 2 and isinstance(x[0], str) for x in m["saliendo"]):
            raise ValueError(malo)
        entradas = [*m["piezas"].values(), *m["entrando"].values(), *(e for _i, e in m["saliendo"])]
        if not all(_entrada_buena(montaje, e) for e in entradas) \
                or not all(isinstance(t, dict) and isinstance(t.get("ruta"), str) for t in m["terminados"].values()):
            raise ValueError(malo)
        return m
    except FileNotFoundError:
        return m
    except (OSError, ValueError) as e:
        raise OSError(_("Jellywheel's list of podcasts and audiobooks on the player can't be read ({error}); nothing was "
                        "changed").format(error=e)) from None


def _leer_el_suyo(r):
    """El manifiesto de este reproductor. ErrorHablado si es de otro: sus rutas, aquí, pueden ser archivos del usuario."""
    m = leer_manifiesto(r["montaje"])
    if m["reproductor"] not in ("", r["id"]):
        raise ErrorHablado(_("the list of podcasts and audiobooks on this player was copied from another one: nothing was "
                             "changed in them"))
    return {**m, "reproductor": r["id"]}


def _mismo_reproductor(r):
    """El reproductor sigue montado y es el mismo. Aquí tiene que tener su perfil: un disco sin él puede ser cualquiera
    que se conectó en la misma ruta."""
    videos._mismo_reproductor(r)
    if core.perfil_en_disco(r) is None:
        raise core.OtroReproductor(_("what is mounted where the player was isn't that player: reload and try again"))


def _en(montaje, rel):
    """La ruta tal cual, sin seguir enlaces (core.dentro los sigue)."""
    return os.path.join(montaje, *rel.split("/"))


def _crear_carpeta(montaje, *partes):
    """Crea una carpeta dentro del montaje, sin crear nunca el montaje: si el reproductor se fue, falla. Tampoco escribe a
    través de un enlace: lo que quedara allá no se podría volver a quitar."""
    ruta = montaje
    for parte in partes:
        ruta = os.path.join(ruta, parte)
        if os.path.islink(ruta):
            raise ErrorHablado(_("bad path on the player: {path}").format(path="/".join(partes)))
        with contextlib.suppress(FileExistsError):
            os.mkdir(ruta)


def _guardar(r, m):
    ruta = os.path.join(r["montaje"], MANIFIESTO)
    _mismo_reproductor(r)
    _crear_carpeta(r["montaje"], os.path.dirname(MANIFIESTO))
    core.system.hide(os.path.dirname(ruta))
    d = {"version": 1, "reproductor": r["id"], "piezas": m["piezas"], "terminados": m["terminados"],
         **{k: m[k] for k in ("entrando", "saliendo") if m[k]}}
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(ruta), prefix=".tmp-spoken-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=1)
            f.flush()
            os.fsync(f.fileno())
        core.reemplazar(tmp, ruta)
    except BaseException:
        with contextlib.suppress(OSError):
            os.remove(tmp)
        raise


def bytes_en(montaje):
    """Lo que ocupa en el reproductor lo que copió Jellywheel. OSError si su manifiesto está dañado."""
    m = leer_manifiesto(montaje)
    rutas = {e["ruta"] for e in [*m["piezas"].values(), *m["entrando"].values(), *(e for _i, e in m["saliendo"])]}
    return sum(core.ocupa(core.dentro(montaje, ruta) or "") for ruta in rutas)


# ------------------------------------------------------------------ lo que hay en el reproductor

def _modelo(r):
    return getattr(core.perfil_en_disco(r), "ipod_model", "") or None


def _leer_base(r):
    """{ruta en minúsculas: pista} de la base de Apple, sin escribir nada, o None si el reproductor no la usa. De cada
    pista: qué es (None: ni podcast ni audiolibro), su feed y lo que anotó el firmware (también lo de «Play Counts»)."""
    if not videos.es_ipod_apple(r):
        return None
    db = core.gpod.IpodDB(r["montaje"], _modelo(r), create=False)
    try:
        return {t.path.lower(): types.SimpleNamespace(
            tipo="podcast" if t.is_podcast else "libro" if t.is_audiobook else None, feed=t.podcast_feed or "",
            # (sin el punto de «nuevo», pero con un punto donde seguir, solo está terminado si es casi el final)
            oida=bool(t.plays > 0 or (t.marked_played and (
                not t.bookmark or podcasts.is_finished(t.bookmark, t.t.tracklen)))),
            empezada=podcasts.is_started(t.bookmark, t.t.tracklen)) for t in db.tracks()}
    finally:
        db.close()


def _pista(base, e):
    return base.get(e["ruta"].lower()) if base and e.get("apple") else None


def _presente(montaje, e, base=None):
    """El archivo está entero y, si va en la base de Apple (base: lo que da _leer_base), registrado como lo que es."""
    try:
        if os.path.getsize(core.dentro(montaje, e["ruta"]) or "") != e.get("tam"):
            return False
    except OSError:
        return False
    if not e.get("apple") or base is None:
        return True
    pista = _pista(base, e)
    return pista is not None and pista.tipo == e.get("tipo")


def _ajena(montaje, e, base=None):
    """Por qué lo que hay en la ruta de una entrada ya no es lo que copió Jellywheel (en inglés, para el registro), o None.
    Entonces no se toca, ni el archivo ni su pista: la entrada se olvida. Un archivo vacío no cuenta: es lo que deja un
    corte de energía, y borrarlo no pierde nada."""
    ruta = montaje
    for parte in e["ruta"].split("/"):
        ruta = os.path.join(ruta, parte)
        if os.path.islink(ruta):
            return "it's a link"
    pista = _pista(base, e)
    if pista is not None and (pista.tipo != e.get("tipo")
                              or (pista.tipo == "podcast" and not pista.feed.startswith(FEED))):
        return "the iPod's database has something else there"
    with contextlib.suppress(OSError):
        if os.path.getsize(ruta) not in (0, e.get("tam")):
            return "its size changed"
    return None


def _borrar(r, e):
    """Borra el archivo de una entrada (_ajena ya lo miró), lo que quedara de su copia y su carpeta si quedó vacía. False
    si no se pudo; OSError si el reproductor ya no es el mismo."""
    ruta = _en(r["montaje"], e["ruta"])
    _mismo_reproductor(r)
    try:
        for x in (ruta, ruta + PARCIAL):
            with contextlib.suppress(FileNotFoundError):
                os.remove(x)
    except OSError:
        return False
    if not e.get("apple"):
        with contextlib.suppress(OSError):
            os.rmdir(os.path.dirname(ruta))         # (solo si quedó vacía)
    return True


def _asentar(r, m, base, log, tocar=True):
    """Pone de acuerdo el manifiesto con lo que hay de verdad, después de copiar y quitar, o de que algo lo cortara.
    Lo que estaba entrando se queda si llegó (en Apple: si está en la base); si no, se borra. Lo que estaba saliendo se
    borra si ya no está en la base; si sigue en ella, no llegó a salir. Lo que ya no es suyo (_ajena) se deja y se olvida.
    Con tocar=False solo cambia m, en memoria."""
    montaje = r["montaje"]
    if not m["entrando"] and not m["saliendo"]:
        return
    piezas, borrar, saliendo = m["piezas"], [], list(m["saliendo"])

    def ajena(e):
        motivo = _ajena(montaje, e, base)
        if motivo:
            log(f"  left as it is, no longer Jellywheel's: {e['ruta']} ({motivo})")
        return motivo is not None
    for i, e in m["entrando"].items():
        if ajena(e):
            continue
        if _pista(base, e) is not None if e.get("apple") else _presente(montaje, e):
            vieja = piezas.get(i)
            if vieja and vieja["ruta"] != e["ruta"]:
                saliendo.append([i, vieja])
                if not _ya_enviada(m, i, vieja):
                    e.update((k, True) for k in ("oida", "empezada") if vieja.get(k))
            piezas[i] = e
        else:
            borrar.append(e)
    for i, e in saliendo:
        suya, de_otro = piezas.get(i, {}).get("ruta") == e["ruta"], ajena(e)
        if not de_otro and _pista(base, e) is not None:
            if not suya:
                piezas[f"{i}@{e['ruta']}"] = e       # (nunca se elige: sale la próxima vez)
            continue
        if suya:
            del piezas[i]
        if not de_otro:
            borrar.append(e)
    m["entrando"] = {}
    m["saliendo"] = [["", e] for e in borrar]
    if tocar:
        _guardar(r, m)
        m["saliendo"] = [["", e] for e in borrar if not _borrar(r, e)]
        _guardar(r, m)


# ------------------------------------------------------------------ lo escuchado

def _rutas(t):
    return t.get("rutas") or [t["ruta"]]


def _ya_enviada(m, i, e):
    """Esta copia ya se dio por terminada y se marcó en Audiobookshelf: lo que diga de ella el reproductor es viejo."""
    return any(t and t.get("enviado") and e["ruta"] in _rutas(t)
               for t in (m["terminados"].get(i), m["terminados"].get(e.get("pid"))))


def _suelta(i, e):
    """Una copia que quedó de más (_asentar): solo espera a salir."""
    return i.endswith("@" + e["ruta"])


def _anotar(r, m, base=None):
    """Anota en m qué copias se terminaron ("oida") o se empezaron ("empezada"), según la base de Apple y el registro de
    Rockbox. Solo lo que vino de Audiobookshelf; también lo que un corte dejó entrando. True si algo cambió."""
    suyas = {e["ruta"].lower(): e for grupo in (m["piezas"], m["entrando"]) for i, e in grupo.items()
             if i.startswith(ORIGEN[fuentes.ABS]) and not _suelta(i, e) and not _ya_enviada(m, i, e)}
    oidas, empezadas = podcasts._rockbox_heard({ruta: ruta for ruta in suyas}, r["montaje"])
    cambio = False
    for ruta, e in suyas.items():
        pista = _pista(base, e)
        for clave, si in (("oida", ruta in oidas or (pista is not None and pista.oida)),
                          ("empezada", ruta in empezadas or (pista is not None and pista.empezada))):
            if si and not e.get(clave):
                e[clave] = cambio = True
    return cambio


def anotar_escuchado(r, log=None):
    """Para llamar ANTES de sincronizar la música: music-sync vacía el registro de Rockbox (.rockbox/playback.log) al
    contar las canciones, y con él se perdería lo que dice de los podcasts y audiolibros. Lo pasa al manifiesto; no
    cambia nada más. Lo que anota el firmware de Apple no hace falta: music-sync lo conserva en la base."""
    if not r.get("montaje") or not os.path.exists(os.path.join(r["montaje"], MANIFIESTO)):
        return False
    with candado(r["id"]):
        _mismo_reproductor(r)
        m = _leer_el_suyo(r)
        if not _anotar(r, m):
            return False
        _guardar(r, m)
    if log:
        log("spoken: noted what Rockbox's play log says was listened to")
    return True


def _partes(suyas):
    """De cuántas partes es un libro, según lo anotado de las que hay en el reproductor."""
    return max(e.get("total") or 1 for e in suyas.values())


def _se_quedan(c, m, programas, terminados, log):
    """(ids, programas incompletos). Los ids son de lo que hay en el reproductor que no sale aunque no esté elegido: lo
    de la otra fuente, si en esta no hay nada elegido; lo que se está oyendo de un programa elegido y ya no está allá; y
    todo lo no terminado de un programa incompleto, que llega sin piezas o, si es un libro, con menos partes de las anotadas."""
    piezas, elegidos = {i: e for i, e in m["piezas"].items() if not _suelta(i, e)}, _elegidos(c)
    if not elegidos:
        return {i for i in piezas if not i.startswith(ORIGEN[conf_hablado(c)["hablado_fuente"]])}, set()
    out, incompletos = set(), set()
    for p in programas:
        suyas = {i: e for i, e in piezas.items() if e.get("pid") == p["id"] and i not in terminados
                 and not _ya_enviada(m, i, e)}
        libro = p["tipo"] == "libro"
        if p["id"] not in elegidos or not suyas or (libro and (p["terminado"] or p["id"] in terminados)):
            continue
        ids = {x["id"] for x in p["piezas"]}
        if not ids or (libro and len(ids) < _partes(suyas)):
            log(f"  {p['titulo']}: it came with {len(ids)} files, fewer than before: nothing of it is changed")
            out |= set(suyas)
            incompletos.add(p["id"])
        else:
            out |= {i for i, e in suyas.items() if i not in ids and e.get("empezada") and not e.get("oida")}
    return out, incompletos


def _terminar(m, programas):
    """Pasa a "terminados" los episodios oídos y los libros con todos sus archivos oídos. True si algo cambió."""
    libros, nuevos = {}, {}
    for i, e in m["piezas"].items():
        if not i.startswith(ORIGEN[fuentes.ABS]) or _suelta(i, e) or _ya_enviada(m, i, e):
            continue
        if e.get("tipo") == "libro":
            libros.setdefault(e.get("pid"), {})[i] = e
        elif e.get("oida"):
            nuevos[i] = [e["ruta"]]
    de_ahora = {p["id"]: {x["id"] for x in p["piezas"]} for p in programas}
    for pid, suyas in libros.items():
        oidas = {i for i, e in suyas.items() if e.get("oida")}
        # (las que dice la fuente y las anotadas: un libro a medio leer en el servidor no está terminado)
        if de_ahora.get(pid, set()) <= oidas and len(oidas) >= _partes(suyas):
            nuevos[pid] = [e["ruta"] for e in suyas.values()]
    cambio = False
    for i, rutas in nuevos.items():
        antes = m["terminados"].get(i)
        if antes and not antes.get("enviado"):
            continue
        # (rutas: todas las que ha tenido; no se vuelven a usar, porque el registro puede seguir hablando de ellas)
        m["terminados"][i] = {"cuando": int(time.time()), "enviado": False, "ruta": rutas[0],
                              "rutas": list(dict.fromkeys([*(_rutas(antes) if antes else []), *rutas]))}
        cambio = True
    return cambio


def _enviar(m, programas, log):
    """Marca en Audiobookshelf lo terminado que falte (también lo de un programa que ya no está elegido). Devuelve los ids
    aceptados ahora; lo demás queda pendiente. Si no está configurado, no se manda nada."""
    if fuentes.conf_abs() is None:
        return set()
    estado = {}
    for p in programas:
        estado[p["id"]] = p["terminado"]
        estado.update((x["id"], x["terminado"]) for x in p["piezas"])
    ids = []
    for i, t in m["terminados"].items():
        if t.get("enviado"):
            continue
        if estado.get(i):
            t["enviado"] = True                      # (allá ya estaba)
        else:
            ids.append(i)
    aceptados = set()
    if ids:
        try:
            aceptados = set(fuentes.marcar_terminados(ids)) & set(ids)
        except Exception as e:  # noqa: BLE001 — se manda la próxima vez
            log(f"  not marked as finished yet: {e}")
        for i in aceptados:
            m["terminados"][i]["enviado"] = True
        log(f"  marked as finished in Audiobookshelf: {len(aceptados)} of {len(ids)}")
    return aceptados


# ------------------------------------------------------------------ el plan

def planear(r, elegidas, manifiesto=None, base=None, se_quedan=(), relevos=None):
    """Qué cambiaría en el reproductor, sin cambiar nada:
    {"agregar": [pieza], "reemplazar": [pieza], "quitar": [(id, entrada)], "iguales": [id], "no_caben": [pieza],
     "libera": bytes, "necesita": bytes, "libre": bytes, "reserva": bytes, "apple": bool, "relevos": relevos}.
    se_quedan: ids que no salen aunque no estén en elegidas.
    relevos: {podcast: [ids]}, del más viejo al más nuevo: los que salen porque llegan otros (_relevos). Por cada uno
    nuevo que no cabe se queda uno.
    Un libro va entero o no va. Lo que se reemplaza necesita lugar además de lo que ya ocupa: la copia vieja se borra
    cuando la nueva está."""
    montaje, apple = r["montaje"], videos.es_ipod_apple(r)
    m = leer_manifiesto(montaje) if manifiesto is None else manifiesto
    piezas = m["piezas"]
    quitar = [(i, e) for i, e in piezas.items() if i not in elegidas and i not in se_quedan]
    unidades, reemplaza, iguales = {}, set(), []
    for i, p in elegidas.items():
        e = piezas.get(i)
        if e is not None and _presente(montaje, e, base):
            igual = e.get("clave") == p["clave"] and (p["tipo"] != "libro" or e.get("numero") == p["numero"])
            en_curso = e.get("empezada") and not e.get("oida")      # (cambiarla perdería por dónde va)
            if (igual or en_curso) and bool(e.get("apple")) == apple and not _ya_enviada(m, i, e):
                iguales.append(i)
                continue
            reemplaza.add(i)
        unidades.setdefault(p["programa"] if p["tipo"] == "libro" else i, []).append(p)

    def ocupan(entradas):
        return sum(core.ocupa(core.dentro(montaje, e["ruta"]) or "") for e in entradas)
    libera = ocupan(e for _i, e in quitar)
    _t, _u, libre = core.system.space(montaje)
    res = videos.reserva(r)
    relevos, salian = relevos or {}, quitar
    while True:
        necesita, no_caben, agregar, reemplazar = 0, [], [], []
        for unidad in unidades.values():
            b = sum(estimado(p) for p in unidad)
            if necesita + b > libre + libera - res:
                no_caben += unidad
                continue
            necesita += b
            for p in unidad:
                (reemplazar if p["id"] in reemplaza else agregar).append(p)
        faltan = collections.Counter(p["programa"] for p in no_caben if p["id"] not in reemplaza)
        siguen = {i for pid, ids in relevos.items() if faltan[pid] for i in ids[-faltan[pid]:]}
        if not any(i in siguen for i, _e in quitar):
            break
        quitar = [(i, e) for i, e in quitar if i not in siguen]      # (y con menos lugar, se vuelve a mirar)
        libera = ocupan(e for _i, e in quitar)
    # (en otra vuelta pudo caber el que antes no cabía: el que esperaba por él sí sale)
    quitar = [(i, e) for i, e in salian if i not in siguen]
    libera = ocupan(e for _i, e in quitar)
    return {"agregar": agregar, "reemplazar": reemplazar, "quitar": quitar, "iguales": iguales, "no_caben": no_caben,
            "libera": libera + ocupan(piezas[p["id"]] for p in reemplazar), "necesita": necesita, "libre": libre,
            "reserva": res, "apple": apple, "relevos": relevos}


def _relevos(r, m, base, programas, elegidas, quedan, terminados):
    """{podcast: [ids]}, del más viejo al más nuevo: los episodios sin terminar que salen solo porque los desplazan otros
    más nuevos. Cada uno espera a que el suyo haya llegado."""
    out = {}
    for p in programas:
        if p["tipo"] != "podcast":
            continue
        for x in sorted(reversed(p["piezas"]), key=lambda x: x["fecha"]):      # (vienen del más nuevo al más viejo)
            e = m["piezas"].get(x["id"])
            if e and x["id"] not in elegidas and x["id"] not in quedan and x["id"] not in terminados \
                    and not x["terminado"] and not e.get("oida") and not _ya_enviada(m, x["id"], e) \
                    and _presente(r["montaje"], e, base):
                out.setdefault(p["id"], []).append(x["id"])
    return out


def texto_plan(p):
    """El plan en una línea, para la vista previa (en el idioma de la interfaz)."""
    n = len(p["agregar"])
    partes = [ngettext("{n} episode or audiobook file to copy", "{n} episodes or audiobook files to copy", n).format(n=n),
              ngettext("{n} to update", "{n} to update", len(p["reemplazar"])).format(n=len(p["reemplazar"])),
              ngettext("{n} to remove", "{n} to remove", len(p["quitar"])).format(n=len(p["quitar"])),
              ngettext("{n} already there", "{n} already there", len(p["iguales"])).format(n=len(p["iguales"]))]
    if p["no_caben"]:
        partes.append(ngettext("{n} doesn't fit", "{n} don't fit", len(p["no_caben"])).format(n=len(p["no_caben"])))
    return ", ".join(partes)


# ------------------------------------------------------------------ preparar un archivo en el computador

def _ffmpeg(args, carpeta, detener=None):
    """Corre ffmpeg; ErrorHablado si falla, _Detenido si se pide parar."""
    with open(os.path.join(carpeta, "ffmpeg.err"), "w+", encoding="utf-8", errors="replace") as err:
        proc = subprocess.Popen(["ffmpeg", "-nostdin", "-v", "error", "-y", *args], stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=err, **core.system.child_kwargs())
        inicio = time.monotonic()
        try:
            while True:
                try:
                    proc.wait(timeout=0.25)
                    break
                except subprocess.TimeoutExpired:
                    if detener and detener():
                        raise _Detenido from None
                    if time.monotonic() - inicio > FFMPEG_TIMEOUT:
                        raise ErrorHablado(_("ffmpeg took too long")) from None
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
        if proc.returncode:
            err.seek(0)
            raise ErrorHablado(_("ffmpeg failed: {error}").format(error=err.read().strip()[-300:]))


def _limpio(texto):
    return re.sub(r"[\x00-\x1f\x7f]+", " ", str(texto or "")).strip()


def _etiquetas(p):
    """Las etiquetas del archivo (y lo que dice la base): el álbum es el programa, y un libro va en orden por pista."""
    programa = _limpio(p["programa_titulo"]) or _limpio(p["titulo"]) or "?"
    autor = _limpio(p["autor"]) or programa
    d = {"genre": GENEROS[p["tipo"]], "title": _limpio(p["titulo"]) or programa, "album": programa, "artist": autor,
         "album_artist": autor}
    if p["tipo"] == "libro":
        d.update(track=f"{p['numero']}/{p['total']}", disc="")   # (discos distintos partirían el orden)
    return d


def _preparar(p, carpeta, conservar, apple, portada, log, avance=None, detener=None):
    """Trae una pieza a la carpeta y la deja lista para el reproductor: en un formato que reproduce y con sus etiquetas.
    Se trabaja por archivos: un libro puede pesar cientos de MB. Devuelve (archivo, extensión)."""
    ext = p["ext"].lower()
    bruto = os.path.join(carpeta, "original" + ext)
    fuentes.abrir(p, bruto, avance=avance, detener=detener)
    if detener and detener():
        raise _Detenido
    pistas = videos._ffprobe(bruto).get("streams", [])
    audio = next((s for s in pistas if s.get("codec_type") == "audio"), None)
    if audio is None:
        raise ErrorHablado(_("it has no audio"))
    codec = audio.get("codec_name")
    fino = codec == "alac" and (int(audio.get("sample_rate") or 0) > 48000
                                or int(audio.get("bits_per_raw_sample") or 16) > 16)     # (el iPod no lo reproduce)
    if codec == "mp3" and ext == ".mp3":
        salida, accion = ".mp3", None
    elif codec in ("aac", "alac") and ext in SE_COPIAN and (apple or conservar) and not (apple and fino):
        salida, accion = (ext, None) if ext in (".m4a", ".m4b") else (".m4a", "m4a-copy")
    elif not apple and conservar and ext in (".ogg", ".oga", ".opus") and codec in ("vorbis", "opus"):
        return bruto, ext        # (la carpeta donde queda ya dice qué es)
    else:
        salida, accion = ".mp3", "mp3-enc"
    listo = bruto
    if accion:
        listo = os.path.join(carpeta, "convertido" + salida)
        _ffmpeg(media.audio_args(accion, bruto, listo, cover=portada() if accion == "mp3-enc" else None,
                                 quality="V0"), carpeta, detener)
        os.remove(bruto)
        pistas = videos._ffprobe(listo).get("streams", [])
    con_etiquetas = os.path.join(carpeta, "listo" + salida)
    etiquetas = _etiquetas(p)
    if salida != ".mp3" and p["tipo"] == "libro":
        etiquetas["media_type"] = "2"                # (stik: audiolibro)
    dibujo = any((s.get("disposition") or {}).get("attached_pic") for s in pistas)
    # (la base de Apple no les sirve a los que leen el archivo: si no trae carátula, lleva la del programa)
    nueva = None if dibujo else portada()
    for con_dibujo in ((True, False) if dibujo or nueva else (False,)):
        try:
            _ffmpeg(podcasts.tag_args(listo, con_etiquetas, salida, etiquetas, pictures=con_dibujo,
                                      cover=nueva if con_dibujo else None), carpeta, detener)
            os.remove(listo)
            return con_etiquetas, salida
        except ErrorHablado as e:
            log(f"  couldn't write the tags of {p['titulo']}{' with its cover' if con_dibujo else ''}: {e}")
    with contextlib.suppress(OSError):
        os.remove(con_etiquetas)
    return listo, salida


def _meta(p, archivo):
    """Lo que va en la base de Apple."""
    d = _etiquetas(p)
    meta = media.probe_meta(archivo)
    libro = p["tipo"] == "libro"
    meta.update(title=d["title"], album=d["album"], artist=d["artist"], albumartist=d["album_artist"], genre=d["genre"],
                track=p["numero"] if libro else 0, tracks=p["total"] if libro else 0, disc=0, discs=0,
                compilation=False, gain=None)
    return meta


class _Portadas:
    """La carátula de cada programa como JPEG, que se busca una vez. La carpeta dura hasta que la base se escribe."""

    def __init__(self, programas, carpeta):
        self.programas = {p["id"]: p for p in programas}
        self.carpeta, self.hechas = carpeta, {}

    def _jpeg(self, origen, nombre):
        destino = os.path.join(self.carpeta, nombre + ".jpg")
        try:
            _ffmpeg(media.cover_args(origen, "v:0", 600, destino), self.carpeta)
            return destino if os.path.getsize(destino) else None
        except (ErrorHablado, OSError):
            return None

    def de(self, programa):
        if programa not in self.hechas:
            n, ruta = len(self.hechas), None
            bruta = os.path.join(self.carpeta, f"portada-{n}")
            with contextlib.suppress(Exception):         # (sin carátula también sirve)
                if programa in self.programas and fuentes.portada(self.programas[programa], bruta):
                    ruta = self._jpeg(bruta, f"programa-{n}")
            self.hechas[programa] = ruta
        return self.hechas[programa]

    def de_archivo(self, archivo, nombre):
        return self._jpeg(archivo, nombre)


# ------------------------------------------------------------------ copiar y quitar

def _seguro(pid):
    return re.sub(r"[^A-Za-z0-9_.-]", "_", pid)


@contextlib.contextmanager
def candado(pid):
    """Una sola sincronización de esto por reproductor a la vez."""
    os.makedirs(core.ESTADO_DIR, exist_ok=True)
    with open(os.path.join(core.ESTADO_DIR, f"spoken-{_seguro(pid)}.lock"), "a") as f:
        try:
            plataforma.bloquear(f, esperar=False)
        except BlockingIOError:
            raise OSError(_("the podcasts and audiobooks of this player are already being synced")) from None
        try:
            yield
        finally:
            plataforma.desbloquear(f)


@contextlib.contextmanager
def _sin_music_sync(r):
    """Con el candado de music-sync: una sincronización de la música borraría, por huérfanos, los archivos que todavía no
    están en la base."""
    c = core.system.Lock(r["id"])
    if not c.acquire():
        raise ErrorHablado(_("music-sync is syncing this player: the podcasts and audiobooks go next time"))
    try:
        yield
    finally:
        c.release()


def _copiar(origen, r, rel, avance=None, detener=None):
    """Copia a un temporal en la misma carpeta y lo renombra: nunca queda un archivo a medias con su nombre."""
    destino, total, n = _en(r["montaje"], rel), os.path.getsize(origen), 0
    _mismo_reproductor(r)
    _crear_carpeta(r["montaje"], *rel.split("/")[:-1])
    with open(origen, "rb") as fo, open(destino + PARCIAL, "wb") as fd:
        while trozo := fo.read(1 << 20):
            if detener and detener():
                raise _Detenido
            fd.write(trozo)
            n += len(trozo)
            if avance:
                avance(n / total)
        fd.flush()
        os.fsync(fd.fileno())
    core.reemplazar(destino + PARCIAL, destino)


def _ruta_nueva(montaje, p, ext, apple, m):
    """Una ruta que no use nadie, ni haya usado una copia ya terminada (el registro puede seguir hablando de ella)."""
    usadas = {e["ruta"].lower() for e in [*m["piezas"].values(), *m["entrando"].values()]}
    usadas |= {x.lower() for t in m["terminados"].values() for x in _rutas(t)}

    def libre(rel):
        return rel.lower() not in usadas and not os.path.exists(core.dentro(montaje, rel) or os.sep)
    if apple:
        carpetas = videos.carpetas_apple(montaje)
        for _i in range(10000):
            nombre = "".join(random.choice(string.ascii_uppercase) for _j in range(4))
            rel = f"iPod_Control/Music/F{random.randrange(carpetas):02d}/{nombre}{ext}"
            if libre(rel):
                return rel
    else:
        d = _etiquetas(p)
        if p["tipo"] == "libro":
            antes = str(p["numero"]).zfill(max(2, len(str(p["total"])))) + " - "
        else:
            antes = time.strftime("%Y-%m-%d - ", time.gmtime(p["fecha"])) if p["fecha"] else ""
        base = "/".join((CARPETAS[p["tipo"]], videos.nombre_archivo(d["album"], 60),
                         antes + videos.nombre_archivo(d["title"], 80)))
        for n in range(1, 1000):
            rel = f"{base}{'' if n == 1 else f' ({n})'}{ext}"
            if libre(rel):
                return rel
    raise ErrorHablado(_("too many files with the same name"))


def _escribir_base(r, salen, nuevos, m, log):
    """La base de datos de Apple, de una vez: respaldo, fuera las pistas de salen (_registrar ya miró que son suyas),
    dentro las de nuevos, y se escribe. Los archivos nuevos ya están; los viejos se borran después (_asentar)."""
    core.system.flush_to_disk()              # (los archivos y el manifiesto llegan al disco antes que la base)
    _mismo_reproductor(r)
    modelo = _modelo(r)
    respaldo = videos.respaldar_itunesdb(r)
    log(f"  iTunesDB backed up to {os.path.basename(respaldo)}")
    db = core.gpod.IpodDB(r["montaje"], modelo)
    try:
        for e in salen:
            pista = db.get(e["ruta"])
            if pista is not None and (pista.is_podcast or pista.is_audiobook):
                db.remove(pista)
        for x in nuevos:
            p, rel = x["pieza"], m["entrando"][x["pieza"]["id"]]["ruta"]
            if p["tipo"] == "libro":
                pista = db.add_audiobook(rel, x["meta"])
            else:
                # (feed: propio, para que music-sync no lo tome por un episodio de sus suscripciones)
                pista = db.add_podcast(rel, x["meta"], types.SimpleNamespace(
                    date=p["fecha"], url="", feed=FEED + p["programa"],
                    description=str(p.get("descripcion") or "").replace("\0", "")[:4000]))
            if db.artwork and x["portada"]:
                db.set_cover(pista, x["portada"])
        _mismo_reproductor(r)
        db.write()
    finally:
        db.close()
    core.system.flush_to_disk()


def _registrar(r, m, quitar, nuevos, log):
    """Cierra lo copiado y saca lo de quitar. Devuelve el error de la base de Apple, o None."""
    montaje, error = r["montaje"], None
    m["saliendo"] += [[i, e] for i, e in quitar]
    _guardar(r, m)
    apple = [x for x in nuevos if m["entrando"][x["pieza"]["id"]].get("apple")]
    salen = [e for _i, e in quitar if e.get("apple")]
    salen += [e for e in (m["piezas"].get(x["pieza"]["id"]) for x in nuevos) if e and e.get("apple")]
    if salen:
        base = _leer_base(r)
        salen = [e for e in salen if not _ajena(montaje, e, base)]
    if apple or salen:
        try:
            _escribir_base(r, salen, apple, m, log)
        except core.OtroReproductor:
            raise
        except Exception as e:  # noqa: BLE001 — _asentar mira qué quedó de verdad en la base
            error = e
            log(f"  Apple's database not saved: {e}")
    _mismo_reproductor(r)
    core.gpod.finish_interrupted_save(montaje)
    _asentar(r, m, _leer_base(r), log)
    return error


def aplicar(r, plan, m, programas, avance=None, log=None, detener=None):
    """Hace el plan: prepara cada archivo en el computador y lo copia, de a uno, y al final quita lo que sale. En un iPod,
    la base de Apple se escribe una vez al final (o dos, si para copiar hace falta primero el lugar de lo que sale). Lo
    que falla no toca lo que ya había, y un episodio que sale por otro más nuevo espera a que ese llegue. Devuelve {"copiados", "quitados", "fallidos": [(titulo, error)], "no_caben"}."""
    log = log or (lambda _t: None)
    montaje, apple = r["montaje"], plan["apple"]
    unidades = {}                                    # (las partes de un libro van seguidas, sean nuevas o cambiadas)
    for p in plan["agregar"] + plan["reemplazar"]:
        unidades.setdefault(p["programa"] if p["tipo"] == "libro" else p["id"], []).append(p)
    trabajos, quitar = [p for u in unidades.values() for p in u], list(plan["quitar"])
    agregar = {p["id"] for p in plan["agregar"]}
    hecho = {"copiados": 0, "quitados": 0, "fallidos": [], "no_caben": len(plan["no_caben"])}
    if not trabajos and not quitar:
        return hecho
    _mismo_reproductor(r)
    prefijo = f"{_seguro(r['id'])}-"
    os.makedirs(TRABAJO, exist_ok=True)
    for n in os.listdir(TRABAJO):                    # (de un proceso que murió: con el candado tomado, no es de nadie)
        if n.startswith(prefijo):
            shutil.rmtree(os.path.join(TRABAJO, n), ignore_errors=True)
    trabajo = tempfile.mkdtemp(dir=TRABAJO, prefix=prefijo)
    portadas = _Portadas(programas, tempfile.mkdtemp(dir=trabajo))
    conservar = bool(getattr(core.perfil_en_disco(r), "keep_lossy", True))
    nuevos, no_entran, sin_red = [], {}, 0       # (no_entran: {unidad: cuántos se habían quitado al no caber})
    salientes = dict(quitar)
    relevos = {pid: [i for i in ids if i in salientes] for pid, ids in plan["relevos"].items()}
    copiados, fallaron = {}, set()

    def unidad_de(p):
        return p["programa"] if p["tipo"] == "libro" else p["id"]

    def llego(p):
        """Está en el reproductor, o copiado y por registrar (si la base de Apple falla, deja de estarlo)."""
        return any(x["pieza"]["id"] == p["id"] for x in nuevos) or (
            p["id"] in copiados and (m["piezas"].get(p["id"]) or {}).get("ruta") == copiados[p["id"]])

    def libres(pid, llega=0):
        """Los que ya pueden salir de un podcast: los que sobran de los que faltan por llegar."""
        ids = relevos.get(pid, [])
        faltan = sum(p["programa"] == pid and not llego(p) for p in plan["agregar"])
        return ids[:max(len(ids) - faltan + llega, 0)]

    def sacar(ids):
        """Las entradas de esos ids, que dejan de estar por salir."""
        return [(i, salientes.pop(i)) for i in ids if i in salientes]

    def listas():
        esperan = {i for pid, ids in relevos.items() for i in ids if i not in libres(pid)}
        return [i for i in salientes if i not in esperan]

    def registrar(salen):
        antes = {e["ruta"] for e in m["piezas"].values()}
        error = _registrar(r, m, salen, nuevos, log)
        quedan = {e["ruta"] for e in m["piezas"].values()}
        for _i, e in salen:
            if e["ruta"] not in quedan and not os.path.lexists(_en(montaje, e["ruta"])):
                hecho["quitados"] += 1
                log(f"  removed: {e['ruta']} ({e.get('titulo')})")
        for e in m["piezas"].values():
            if e["ruta"] not in antes:
                hecho["copiados"] += 1
                log(f"  copied: {e['ruta']} ({e.get('titulo')})")
        nuevos.clear()
        if error is not None:
            hecho["fallidos"].append((_("Apple's database"), str(error)))

    def lugar(p, tam):
        """True si cabe. Si no, sale primero lo que ya puede salir; y si aun así no cabe, el episodio que este reemplaza,
        solo si con eso alcanza (este ya está listo en el computador)."""
        def falta(tam=tam):
            return plan["reserva"] + tam - core.system.space(montaje)[2]
        if p["tipo"] == "libro":
            if any(x["pieza"]["programa"] == p["programa"] for x in nuevos):
                return falta() <= 0          # (a medias no se registra nada: si no cabe, vuelve entero al final)
            resto = sum(estimado(q) for q in trabajos if q["programa"] == p["programa"] and q["id"] != p["id"])
        else:
            resto = 0
        if falta(tam + resto) <= 0:
            return True
        salen = sacar(listas())
        if salen:
            registrar(salen)
            if falta() <= 0:
                return True
        salen = [i for i in libres(p["programa"], 1) if i in salientes] if p["id"] in agregar else []
        if not salen or falta() > sum(core.ocupa(core.dentro(montaje, salientes[i]["ruta"]) or "") for i in salen):
            return False
        registrar(sacar(salen))
        return falta() <= 0

    def cola():
        """Los trabajos; al final, otra vez lo que no cupo, si después salió algo."""
        yield from enumerate(trabajos)
        if no_entran:
            salen = sacar(listas())
            if salen or nuevos:
                registrar(salen)
            otra = {u for u, antes in no_entran.items() if hecho["quitados"] > antes}
            for u in otra:
                del no_entran[u]
            yield from ((n, p) for n, p in enumerate(trabajos) if unidad_de(p) in otra)

    def descartar(ids):
        for i in ids:
            e = m["entrando"].get(i)
            if e is not None and not _borrar(r, e):  # (si ya no es el mismo reproductor, falla y sigue anotada)
                m["saliendo"].append(["", e])
            m["entrando"].pop(i, None)
        nuevos[:] = [x for x in nuevos if x["pieza"]["id"] not in ids]
        _guardar(r, m)

    try:
        if quitar and plan["necesita"] > plan["libre"] - plan["reserva"]:
            primero = sacar(listas())                # (primero lo que sale, solo si hace falta el lugar)
            if primero:
                registrar(primero)
        for n, p in cola():
            unidad = unidad_de(p)
            if detener and detener():
                break
            if unidad in no_entran:
                continue

            def paso(fr, n=n, p=p):
                if avance:
                    avance(n, len(trabajos), p["titulo"], fr)
            carpeta = tempfile.mkdtemp(dir=trabajo)
            try:
                paso(0.0)
                archivo, ext = _preparar(p, carpeta, conservar, apple, lambda p=p: portadas.de(p["programa"]), log,
                                         avance=lambda fr: paso(fr * 0.5), detener=detener)
                sin_red = 0
                tam = os.path.getsize(archivo)
                _mismo_reproductor(r)
                if not lugar(p, tam):
                    # (ocupó más de lo estimado: un libro va entero o no va)
                    no_entran[unidad] = hecho["quitados"]
                    juntas = [x["pieza"]["id"] for x in nuevos if p["tipo"] == "libro"
                              and x["pieza"]["programa"] == unidad]
                    descartar(juntas)
                    log(f"  doesn't fit: {p['titulo']}")
                    continue
                x = {"pieza": p}
                if apple:
                    x["meta"] = _meta(p, archivo)
                    x["portada"] = portadas.de(p["programa"]) or portadas.de_archivo(archivo, f"pieza-{n}")
                e = {"ruta": _ruta_nueva(montaje, p, ext, apple, m), "clave": p["clave"], "bytes": tam, "tam": tam,
                     "titulo": p["titulo"], "programa": p["programa_titulo"], "pid": p["programa"], "tipo": p["tipo"],
                     "numero": p["numero"], "total": p["total"], "apple": apple}
                vieja = m["piezas"].get(p["id"])
                if vieja and not _ya_enviada(m, p["id"], vieja):
                    e.update((k, True) for k in ("oida", "empezada") if vieja.get(k))
                m["entrando"][p["id"]] = e
                _guardar(r, m)
                try:
                    _copiar(archivo, r, e["ruta"], avance=lambda fr: paso(0.5 + fr * 0.5), detener=detener)
                except BaseException:
                    with contextlib.suppress(OSError):   # (sin el reproductor, _asentar lo borra la próxima vez)
                        descartar([p["id"]])
                    raise
                nuevos.append(x)
                copiados[p["id"]] = e["ruta"]
                paso(1.0)
            except _Detenido:
                break
            except (ErrorHablado, fuentes.ErrorFuente, videos.ErrorVideo, OSError, subprocess.SubprocessError,
                    ValueError) as e:
                if isinstance(e, core.OtroReproductor) or not os.path.isdir(montaje):
                    raise
                if detener and detener():
                    break
                hecho["fallidos"].append((p["titulo"], str(e)))
                fallaron.add(p["id"])
                log(f"  failed: {p['titulo']}: {e}")
                sin_red = sin_red + 1 if isinstance(e, getattr(fuentes, "_SinRed", ())) else 0
                if sin_red == 3:                     # (el servidor se cayó: insistir solo suma esperas)
                    hecho["fallidos"] += [(q["titulo"], str(e)) for q in trabajos[n + 1:]
                                          if not llego(q) and q["id"] not in fallaron and unidad_de(q) not in no_entran]
                    break
            finally:
                shutil.rmtree(carpeta, ignore_errors=True)
            siguiente = trabajos[n + 1] if n + 1 < len(trabajos) else None
            if nuevos and not apple and not (p["tipo"] == "libro" and siguiente and siguiente["programa"] == unidad):
                registrar([])                        # (en una carpeta, cada episodio o libro queda anotado al terminar)
        # (parar es parar; lo ya copiado sí se registra)
        salen = [] if detener and detener() else sacar(listas())
        if nuevos or salen:
            registrar(salen)
        hecho["no_caben"] += sum(unidad_de(p) in no_entran for p in trabajos)
        for e in salientes.values():
            log(f"  stays until a newer one arrives: {e.get('titulo')}")
    finally:
        shutil.rmtree(trabajo, ignore_errors=True)
    core.system.flush_to_disk()
    return hecho


# ------------------------------------------------------------------ la sincronización

def _limpiar_temporales(montaje):
    carpeta = os.path.dirname(os.path.join(montaje, MANIFIESTO))
    with contextlib.suppress(OSError):
        for n in os.listdir(carpeta):
            if n.startswith(".tmp-spoken-"):
                os.remove(os.path.join(carpeta, n))


def _leer_fuente(c, m, detener=None):
    """Los programas de los tipos que tienen algo elegido (sin nada elegido, no hace falta leer). ErrorHablado si no hay
    nada o si falta uno elegido: lo que faltara se borraría del reproductor."""
    tipos = tuple(_por_tipo(c))
    if not tipos:
        return []
    programas = fuentes.leer(conf_hablado(c)["hablado_fuente"], tipos, detener=detener)
    if not programas:
        raise ErrorHablado(_("there are no podcasts or audiobooks where they come from: nothing was changed in them"))
    faltan = faltantes(c, programas)
    if faltan:
        titulos = {e.get("pid"): e.get("programa") for e in m["piezas"].values()}
        titulos.update(c.get(core.NOMBRES_HABLADO) or {})
        raise ErrorHablado(ngettext(
            "{n} of the chosen podcasts and audiobooks is no longer there ({names}): nothing was changed in them",
            "{n} of the chosen podcasts and audiobooks are no longer there ({names}): nothing was changed in them",
            len(faltan)).format(n=len(faltan), names=", ".join(titulos.get(i) or i for i in faltan)))
    return programas


def sincronizar(r, c, avance=None, log=None, detener=None, solo_plan=False):
    """La sincronización de podcasts y audiolibros de un reproductor ya montado, después de la música. Devuelve
    (plan, hecho); con solo_plan, (plan, None) sin escribir nada, ni en el reproductor ni en Audiobookshelf. ErrorFuente,
    ErrorHablado u OSError si no se puede ni empezar: entonces no se cambió nada."""
    log = log or (lambda _t: None)
    if not r.get("montaje"):
        raise OSError(_("the player isn't mounted"))
    montaje = r["montaje"]
    with candado(r["id"]):
        _mismo_reproductor(r)
        m = _leer_el_suyo(r)
        pendiente = any(not t.get("enviado") for t in m["terminados"].values())
        if not activo(c) or not (_elegidos(c) or m["piezas"] or m["entrando"] or m["saliendo"] or pendiente):
            nada = {"copiados": 0, "quitados": 0, "fallidos": [], "no_caben": 0, "terminados": 0}
            return planear(r, {}, {**m, "piezas": {}}), None if solo_plan else nada
        if not videos.es_ipod_apple(r) and any(e.get("apple") for e in [
                *m["piezas"].values(), *m["entrando"].values(), *(e for _i, e in m["saliendo"])]):
            raise ErrorHablado(_("the iPod's music database is missing: nothing was changed in the podcasts and "
                                 "audiobooks"))
        programas = _leer_fuente(c, m, detener)
        with contextlib.nullcontext() if solo_plan else _sin_music_sync(r):
            if not solo_plan:
                _mismo_reproductor(r)
                core.gpod.finish_interrupted_save(montaje)
                _limpiar_temporales(montaje)
            base = _leer_base(r)
            _asentar(r, m, base, log, tocar=not solo_plan)
            cambio = _anotar(r, m, base)
            cambio = _terminar(m, programas) or cambio
            if cambio and not solo_plan:
                _guardar(r, m)                 # (antes de quitar nada)
            enviados = set()
            # (los pendientes de antes de enviar: lo que se leyó de la fuente no sabe todavía de los recién enviados)
            pendientes = {i for i, t in m["terminados"].items() if not t.get("enviado")}
            if pendientes and not solo_plan:         # (sea cual sea la fuente en uso)
                enviados = _enviar(m, programas, log)
                _guardar(r, m)
            empezados = {i for i, e in m["piezas"].items() if e.get("empezada") and not _ya_enviada(m, i, e)}
            quedan, incompletos = _se_quedan(c, m, programas, pendientes, log)
            elegidas = {i: p for i, p in seleccion(c, programas, empezados, pendientes).items()
                        if p["programa"] not in incompletos}
            plan = planear(r, elegidas, m, base, quedan, _relevos(r, m, base, programas, elegidas, quedan, pendientes))
            log(f"spoken: {len(plan['agregar'])} to copy, {len(plan['reemplazar'])} to update, {len(plan['quitar'])} to "
                f"remove, {len(plan['iguales'])} already there, {len(plan['no_caben'])} don't fit")
            if solo_plan:
                return plan, None
            hecho = aplicar(r, plan, m, programas, avance=avance, log=log, detener=detener)
            return plan, {**hecho, "terminados": len(enviados)}
