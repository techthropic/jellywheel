# SPDX-FileCopyrightText: 2026 Techthropic
# SPDX-License-Identifier: GPL-3.0-or-later
"""Lo que comparten el ícono de la barra (tray.py, sincro.py) y la ventana (window.py).

El trabajo lo hace music-sync (incluido en vendor/music-sync/, con cambios). Este módulo solo:
- guarda, en el computador, qué va a cada reproductor (listas de Jellyfin, o carpetas y listas .m3u de este
  computador: carpetas.py) y si se sincroniza al conectar;
- copia esa selección al perfil del reproductor justo antes de sincronizar;
- lista los reproductores y las listas de Jellyfin, y estima cuánto ocupa la selección.

La verdad de cada cosa: los archivos, en la biblioteca de music-sync; las listas, en Jellyfin; qué lista va a qué
reproductor, en CONF (este computador). Ver README.md.
"""
import contextlib
import functools
import gettext
import hashlib
import json
import re
import os
import shutil
import subprocess
import sys
import tempfile
import time

from . import plataforma
from .plataforma import comun
from .plataforma.comun import leer_texto, reemplazar

APP = "jellywheel"
APP_ID = "io.github.techthropic.Jellywheel"
WEB = "https://github.com/techthropic/jellywheel"
RAIZ = comun.RAIZ                             # la carpeta de Jellywheel (la de install.sh)
_CARPETAS = plataforma.carpetas(APP)

# Idioma de la interfaz: el inglés es la base y las traducciones son po/*.po, que install.sh compila en
# RAIZ/locale/<idioma>/LC_MESSAGES/jellywheel.mo. Lo elige el usuario en Preferencias (PREFERENCIAS, "idioma"); en
# "auto", gettext mira LANGUAGE, LC_ALL, LC_MESSAGES y LANG; en Windows y macOS no suelen estar, y se le pregunta
# al sistema. El separador decimal sale de la traducción, no del locale: así sale bien aunque el sistema esté en otro idioma o
# no tenga ese locale instalado. El registro está en inglés, salvo los errores, que salen en el idioma de la interfaz.
IDIOMAS = ("auto", "en", "es")


def migrar_configuracion(base=None):
    """Hasta 2026-12 el programa se llamaba Jellypod: si hay configuración con ese nombre y ninguna con el de ahora, se
    copia (la vieja no se toca). Se arma aparte y se renombra: o queda entera o no queda. Devuelve True si copió."""
    base = base or os.path.dirname(_CARPETAS["config"])
    vieja, nueva = os.path.join(base, "jellypod"), os.path.join(base, APP)
    if os.path.exists(nueva) or not os.path.isdir(vieja):
        return False
    tmp = tempfile.mkdtemp(dir=base, prefix=f".{APP}-")
    try:
        for n in ("players.json", "preferences.json"):
            if os.path.isfile(os.path.join(vieja, n)):
                shutil.copy2(os.path.join(vieja, n), os.path.join(tmp, n))
        os.rename(tmp, nueva)
        return True
    except OSError:
        shutil.rmtree(tmp, ignore_errors=True)
        return False


migrar_configuracion()
PREFERENCIAS = os.path.join(_CARPETAS["config"], "preferences.json")


def preferencias():
    try:
        d = json.loads(leer_texto(PREFERENCIAS))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def guardar_preferencias(**valores):
    d = {**preferencias(), **valores}
    os.makedirs(os.path.dirname(PREFERENCIAS), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(PREFERENCIAS), suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=2)
    reemplazar(tmp, PREFERENCIAS)


def idioma():
    i = preferencias().get("idioma", "auto")
    return i if i in IDIOMAS else "auto"


def idioma_instalado(i):
    """El inglés y «automático» siempre; los demás, si install.sh compiló su traducción (hace falta gettext)."""
    return i in ("auto", "en") or os.path.exists(os.path.join(RAIZ, "locale", i, "LC_MESSAGES", APP + ".mo"))


def idiomas_del_sistema():
    """Para «auto»: None si gettext lo saca de las variables de entorno; si no hay ninguna, lo que diga el sistema."""
    if any(os.environ.get(v) for v in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG")):
        return None
    return plataforma.idiomas() or None


_elegido = idioma()
_traduccion = gettext.translation(APP, localedir=os.path.join(RAIZ, "locale"), fallback=True,
                                  languages=idiomas_del_sistema() if _elegido == "auto" else [_elegido])
_ = _traduccion.gettext
ngettext = _traduccion.ngettext
# TRANSLATORS: the decimal separator in sizes such as 306.1 MB
SEPARADOR_DECIMAL = _traduccion.pgettext("decimal separator", ".")


CONFIG_DIR, ESTADO_DIR, DATOS_DIR = _CARPETAS["config"], _CARPETAS["estado"], _CARPETAS["datos"]
CONF = os.path.join(CONFIG_DIR, "players.json")
REGISTRO = os.path.join(ESTADO_DIR, "jellywheel.log")
PROGRESO = os.path.join(ESTADO_DIR, "progress.json")     # el ícono escribe el avance; la ventana lo muestra
PEDIDOS = os.path.join(ESTADO_DIR, "sync-requests")     # la ventana deja aquí un archivo por reproductor a sincronizar
PEDIDO_VIEJO = 600                                       # segundos: un pedido más viejo (el ícono no corría) se descarta
PID_BANDEJA = os.path.join(ESTADO_DIR, "tray.pid")       # para saber si el ícono está corriendo (y que haya uno solo)
REGISTRO_MAX = 1 << 20                                   # el registro rota al pasar de 1 MB (queda uno anterior)

# music-sync va incluido, ya con los cambios de Jellywheel (vendor/music-sync/CHANGES.md). MUSIC_SYNC_DIR usa otra copia.
MUSIC_SYNC = os.path.expanduser(os.environ.get("MUSIC_SYNC_DIR") or comun.VENDOR)
MUSIC_SYNC_VERSION = "0.5.9"

sys.path.insert(0, MUSIC_SYNC)
try:
    import musicsync
    from musicsync import (devices, engine, gpod, jellyfin as jf, media, paths, profile as profiles, room,
                           settings, system)
    ERROR_MUSIC_SYNC = None
except ImportError as e:      # (sin music-sync, la ventana y el ícono lo dicen en vez de caerse)
    musicsync = None
    ERROR_MUSIC_SYNC = _("music-sync wasn't found in {path} ({error})").format(path=MUSIC_SYNC, error=e)


def problema_music_sync():
    """None si music-sync está y es el que trae Jellywheel (con el ámbito «folders», el último de sus cambios); si no,
    qué pasa."""
    arreglo = _("install Jellywheel again")
    if ERROR_MUSIC_SYNC:
        # TRANSLATORS: {problem} is "music-sync wasn't found in …"; {fix} is "install Jellywheel again"
        return _("{problem}: {fix}").format(problem=ERROR_MUSIC_SYNC, fix=arreglo)
    version = getattr(musicsync, "__version__", "?")
    if version != MUSIC_SYNC_VERSION:
        return _("music-sync {version} isn't the tested version ({tested}): {fix}").format(
            version=version, tested=MUSIC_SYNC_VERSION, fix=arreglo)
    if not hasattr(gpod.IpodDB, "add_video") or "folders" not in getattr(profiles, "SCOPES", ()):
        return _("music-sync is missing Jellywheel's changes: {fix}").format(fix=arreglo)
    return None


# Lo que tiene un reproductor que todavía no se configuró aquí: no se sincroniza ni se toca su perfil hasta que se le
# elijan listas en la ventana ("configurado"). "listas": None = todas; [] = ninguna. "modo" dice de dónde sale su
# música, una sola cosa a la vez: JELLYFIN (también si no está: configuraciones de antes de que hubiera otro) o CARPETAS
# (carpetas.py). Lo elegido en cada modo se conserva al pasar al otro.
JELLYFIN, CARPETAS = "jellyfin", "carpetas"
POR_DEFECTO = {"configurado": False, "auto": True, "expulsar": True, "favoritos": False, "listas": [],
               "carpetas": [], "listas_m3u": []}


class ConfDanada(Exception):
    """CONF existe pero no se puede leer. Quien sincroniza no debe suponer valores por defecto: serían otras listas."""


# ------------------------------------------------------------------ configuración propia

def cargar_conf(estricto=False):
    """La configuración, o {} si no existe. Si existe y está dañada: ConfDanada con estricto, {} sin él."""
    try:
        d = json.loads(leer_texto(CONF))
        if not isinstance(d, dict):
            raise ValueError(_("not a JSON object"))
        return d
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        if estricto:
            raise ConfDanada(_("{path} can't be read ({error})").format(path=CONF, error=e)) from None
        return {}


def guardar_conf(conf):
    """Escribe CONF entera de una vez: temporal propio en la misma carpeta y os.replace (quien lee nunca ve un
    archivo a medias)."""
    os.makedirs(os.path.dirname(CONF), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(CONF), prefix=".reproductores-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(conf, f, indent=2, ensure_ascii=False)
        reemplazar(tmp, CONF)
    except BaseException:
        with contextlib.suppress(OSError):
            os.remove(tmp)
        raise


@contextlib.contextmanager
def candado_conf():
    """Candado entre procesos (ventana e ícono) para leer, cambiar y guardar CONF sin pisarse."""
    os.makedirs(os.path.dirname(CONF), exist_ok=True)
    with open(CONF + ".lock", "a") as f:
        plataforma.bloquear(f)
        try:
            yield
        finally:
            plataforma.desbloquear(f)


def conf_de(conf, pid):
    return {**POR_DEFECTO, **conf.get(pid, {})}


def modo(c):
    """De dónde sale la música de un reproductor: JELLYFIN o CARPETAS."""
    return CARPETAS if c.get("modo") == CARPETAS else JELLYFIN


def lista_de(c, clave):
    """c["carpetas"] o c["listas_m3u"]; [] (nada elegido: no se sincroniza) si está dañada."""
    v = c.get(clave)
    return [e for e in v if isinstance(e, str) and e] if isinstance(v, list) else []


def cambiar(pid, **valores):
    """Cambia la configuración de un reproductor y la guarda. Lee, cambia y escribe con el candado tomado, así dos
    procesos no se pisan. Si CONF está dañada, ConfDanada: no se sobrescribe con valores por defecto."""
    with candado_conf():
        conf = cargar_conf(estricto=True)
        conf[pid] = {**conf_de(conf, pid), **valores}
        guardar_conf(conf)
        return conf[pid]


def apartar_conf_danada():
    """Mueve una CONF dañada a un lado (…json.danado-FECHA) para empezar de nuevo. Devuelve la ruta nueva."""
    with candado_conf():
        destino = CONF + time.strftime(".danado-%Y%m%d-%H%M%S")
        reemplazar(CONF, destino)
        return destino


def registrar(texto):
    """Una línea en el registro (solo para el usuario: 0600). Al pasar de REGISTRO_MAX, el actual pasa a .1."""
    os.makedirs(ESTADO_DIR, exist_ok=True)
    with contextlib.suppress(OSError):
        if os.path.getsize(REGISTRO) > REGISTRO_MAX:
            reemplazar(REGISTRO, REGISTRO + ".1")
    fd = os.open(REGISTRO, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    with os.fdopen(fd, "a", encoding="utf-8") as f:
        f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + texto + "\n")


# ------------------------------------------------------------------ reproductores

def reproductores():
    """Los reproductores conocidos por music-sync en este computador, conectados o no.
    [{id, nombre, ipod, conectado, montaje, volumen, perfil}]"""
    s = settings.load()
    # (system.list_volumes devuelve [] si UDisks o diskutil no responden: eso no es «no hay nada conectado», es «no sé»;
    # drives deja subir el error, para que el ícono no tome a todos los reproductores por desconectados)
    volumenes = system.drives()
    conectados = {p.profile.id: p for p in devices.find_players(s.players, volumenes)}
    out = []
    for pid in dict.fromkeys(list(conectados) + list(s.players)):
        p, kp = conectados.get(pid), s.players.get(pid)
        out.append({
            "id": pid,
            "nombre": p.profile.name if p else kp.name,
            "ipod": p.profile.ipod if p else kp.ipod,
            "conectado": p is not None,
            "montaje": p.volume.mountpoint if p else "",
            "volumen": p.volume if p else None,
            "perfil": p.profile if p else None,
            "tamano_disco": kp.size if kp else 0,   # (music-sync lo guarda: sirve con el reproductor desconectado)
        })
    return out


def ultima_sync(r):
    info = engine.load_last_sync(r["montaje"] or None, r["id"])
    if not info:
        return _("never")
    t = time.strftime("%Y-%m-%d %H:%M", time.localtime(info["time"]))
    canciones = (info.get("counts") or {}).get("songs", info.get("tracks", 0))
    if info.get("stopped"):
        return ngettext("{when} · {n} song · stopped", "{when} · {n} songs · stopped", canciones).format(
            when=t, n=canciones)
    return ngettext("{when} · {n} song", "{when} · {n} songs", canciones).format(when=t, n=canciones)


def espacio(r):
    """(usado, libre) en bytes, o None si no está montado."""
    if not r["montaje"]:
        return None
    _t, usado, libre = system.space(r["montaje"])
    return usado, libre


# ------------------------------------------------------------------ cuánto ocupa la selección
#
# El mismo cálculo que hace music-sync antes de escribir (musicsync/room.py), para que la ventana y la sincronización
# no se contradigan: cada canción ocupa lo que ocupa su archivo si se copia tal cual, o su duración × la tasa del MP3
# si se convierte; más la carátula dentro del archivo, la carátula de los menús de Apple y su parte de la base de
# datos. La duración viene de Jellyfin, así que no hay que leer los FLAC.
#
# El espacio para la música = disco − reserva del perfil − lo que no es música (Rockbox, otros archivos). El perfil y
# lo que no es música se miden con el reproductor conectado (medir) y se guardan en CONF, para seguir calculando
# desconectado.

# Lo que se supone mientras el reproductor no se haya medido: el preset ipod-video con keep_lossy=yes, el que
# propone la ventana al agregar un iPod. "arte_menus" no es del perfil: es lo que
# ocupa por canción la carátula de los menús de Apple, que depende del modelo (gpod.ART_BYTES: 100 KB en un iPod
# Video, 270 KB en un classic, 0 si el modelo no las lleva). Sin medir se supone la más grande, para no prometer
# espacio que no hay.
PERFIL_SUPUESTO = {"ipod": True, "quality": "V0", "keep_lossy": True, "allow_lossless": False, "art": "embedded",
                   "reserve_mb": 1024, "whole_albums": False, "keep_listed": False,
                   "arte_menus": max(gpod.ART_BYTES.values()) if musicsync else 313_736}
FAVORITOS = "favoritos"                         # id de la fila de favoritos entre las listas


def ocupa(ruta):
    """Lo que ocupa un archivo en el disco (bloques asignados: en FAT32, clústeres enteros), o 0."""
    try:
        st = os.stat(system.long_path(ruta))
    except OSError:
        return 0
    if hasattr(st, "st_blocks"):
        return st.st_blocks * 512
    bloque = _tamano_bloque(os.path.splitdrive(ruta)[0])     # (Windows no lo dice: se redondea al clúster del disco)
    return -(-st.st_size // bloque) * bloque


@functools.lru_cache(maxsize=32)
def _tamano_bloque(disco):
    return plataforma.tamano_bloque(disco + os.sep)


def tamano_carpeta(ruta):
    total = 0
    for raiz, _d, archivos in os.walk(ruta):
        for a in archivos:
            total += ocupa(os.path.join(raiz, a))
    return total


def esta_en(base, ruta):
    """Si ruta es base o está adentro. La raíz de un disco de Windows («E:») ya termina en la barra, allí las rutas no
    distinguen mayúsculas, y el Python de MSYS2 usa «/»: por eso normcase y join, y no base + os.sep."""
    b, x = os.path.normcase(base), os.path.normcase(ruta)
    return x == b or x.startswith(os.path.normcase(os.path.join(base, "")))


def dentro(montaje, rel):
    """La ruta de rel dentro del montaje, o None si se sale de él (un perfil o un estado con «..»)."""
    base = os.path.realpath(montaje)
    ruta = os.path.realpath(os.path.join(base, *str(rel).replace("\\", "/").split("/")))
    return ruta if esta_en(base, ruta) else None


def rutas_de_music_sync(montaje, ipod):
    """Las rutas relativas de las canciones que copió music-sync: en un iPod, las de su estado
    (.musicsync/ipod-state.json); en cualquier reproductor, las que anotó en .musicsync/files.txt."""
    rutas = set()
    carpeta = paths.device_dir(montaje)
    try:
        with open(os.path.join(carpeta, paths.FILES_FILE), encoding="utf-8") as f:
            rutas |= {ln.rstrip("\n") for ln in f if ln.strip()}
    except OSError:
        pass
    if ipod:
        try:
            with open(os.path.join(carpeta, "ipod-state.json"), encoding="utf-8") as f:
                estado = json.load(f)
            rutas |= {e["path"] for e in (estado.get("tracks") or {}).values() if isinstance(e, dict) and e.get("path")}
        except (OSError, ValueError, AttributeError):
            pass
    return rutas


def musica_de_music_sync(montaje, ipod):
    """Bytes de lo que music-sync maneja en el reproductor: lo que es suyo y puede reemplazar o quitar. Sus canciones
    (rutas_de_music_sync), sus registros y, en un iPod, la base de datos de Apple y las carátulas de los menús. Lo demás
    (Rockbox, canciones que vinieron de iTunes, podcasts, archivos del usuario) no se toca y cuenta como «lo que no es
    música»."""
    rutas, carpeta = rutas_de_music_sync(montaje, ipod), paths.device_dir(montaje)
    total = 0
    if ipod:
        for sub in (("iPod_Control", "iTunes"), ("iPod_Control", "Artwork")):
            total += tamano_carpeta(os.path.join(montaje, *sub))
    total += tamano_carpeta(carpeta)
    for rel in rutas:
        ruta = dentro(montaje, rel)
        if ruta and not esta_en(os.path.realpath(carpeta), ruta):
            total += ocupa(ruta)
    return total


def limpiar_appledouble(r):
    """En macOS, un archivo con atributos extendidos copiado a un disco FAT deja al lado un «._nombre» (AppleDouble) que
    ocupa un clúster y que algunos firmwares muestran como una canción dañada. Se borran solo los de las canciones que
    copió music-sync, y solo si de verdad son AppleDouble (por su firma). Devuelve cuántos."""
    if plataforma.NOMBRE != "mac" or not r["montaje"]:
        return 0
    n = 0
    for rel in rutas_de_music_sync(r["montaje"], r["ipod"]):
        ruta = dentro(r["montaje"], rel)
        if not ruta or not os.path.isfile(ruta):
            continue
        extra = os.path.join(os.path.dirname(ruta), "._" + os.path.basename(ruta))
        with contextlib.suppress(OSError):
            with open(extra, "rb") as f:
                if f.read(4) != b"\x00\x05\x16\x07":
                    continue
            os.remove(extra)
            n += 1
    return n


MANIFIESTO_VIDEOS = os.path.join(".jellywheel", "videos.json")   # en el reproductor: los videos que copió Jellywheel


# Hasta 2026-12 el programa se llamaba Jellypod: su lista de videos en el reproductor se sigue reconociendo (si no, los
# videos que copió pasarían por ajenos y no se quitarían nunca). videos.guardar_manifiesto la pasa al nombre nuevo.
MANIFIESTO_VIEJO = os.path.join(".jellypod", "videos.json")


def manifiesto_videos(montaje):
    """La ruta de la lista de videos que hay en el reproductor: la de hoy o, si solo está la vieja, esa."""
    nueva, vieja = os.path.join(montaje, MANIFIESTO_VIDEOS), os.path.join(montaje, MANIFIESTO_VIEJO)
    return vieja if not os.path.exists(nueva) and os.path.exists(vieja) else nueva


def videos_de_jellywheel(montaje):
    """Bytes de los videos que copió Jellywheel (los de su manifiesto, videos.py) y de su carpeta .jellywheel. Al medir,
    no cuentan como «lo que no es música»: la ventana los muestra aparte, como Videos."""
    total = sum(tamano_carpeta(os.path.join(montaje, os.path.dirname(m))) for m in (MANIFIESTO_VIDEOS, MANIFIESTO_VIEJO))
    try:
        with open(manifiesto_videos(montaje), encoding="utf-8") as f:
            d = json.load(f)
        entradas = (d.get("videos") or {}).values() if isinstance(d, dict) else []
    except (OSError, ValueError, AttributeError):
        return total
    for e in entradas:
        ruta = dentro(montaje, e.get("ruta")) if isinstance(e, dict) and isinstance(e.get("ruta"), str) else None
        if ruta:
            total += ocupa(ruta)
    return total


def hablado_de_jellywheel(montaje):
    """Bytes de los podcasts y audiolibros que copió Jellywheel (hablado.py). Como los videos, al medir no cuentan como «lo
    que no es música». Sin poder leer su lista, 0: cuentan como otros archivos, que es lo prudente."""
    from . import hablado                 # (hablado usa core: no se puede importar arriba)
    try:
        return int(hablado.bytes_en(montaje) or 0)
    except Exception as e:  # noqa: BLE001 — una lista dañada no puede impedir medir la música
        registrar(f"couldn't measure the podcasts and audiobooks: {e}")
        return 0


def sin_registro(montaje):
    """¿Hay un Rockbox (o ProkBox5g) que no anota lo que se escucha? Su ajuste «play log» viene apagado, y solo se escribe
    en config.cfg cuando está encendido. Ese archivo es suyo: aquí solo se lee."""
    carpeta = os.path.join(montaje, ".rockbox")
    if not os.path.isdir(carpeta):
        return False
    try:
        with open(os.path.join(carpeta, "config.cfg"), encoding="utf-8", errors="replace") as f:
            valores = re.findall(r"^\s*play log\s*:\s*(\S+)", f.read(), flags=re.M | re.I)
    except OSError:
        valores = []
    return not valores or valores[-1].lower() != "on"


class OtroReproductor(OSError):
    """En el montaje de este reproductor ahora hay otro (se cambió por uno que se monta en la misma ruta)."""


def perfil_en_disco(r):
    """El perfil de music-sync que hay en el montaje de r, si es el de r (mismo id); None si no hay perfil.
    OtroReproductor si es el de otro: nunca se escribe en un reproductor por estar en la ruta de otro."""
    prof = profiles.load(r["montaje"])
    if prof is not None and prof.id != r["id"]:
        raise OtroReproductor(_("another player ({name}) is now where {expected} was: reload and try again").format(
            name=prof.name, expected=r.get("nombre") or r["id"]))
    return prof


def medir(r):
    """Con el reproductor montado: lee su perfil del disco (no el mínimo que arma music-sync cuando no está montado)
    y mide lo que no es música. Lo guarda en CONF y lo devuelve."""
    if not r["montaje"]:
        return None
    leido = perfil_en_disco(r)
    if leido is None:
        return None
    prof = leido.effective()
    total, usado, _libre = system.space(r["montaje"])
    videos = videos_de_jellywheel(r["montaje"])
    hablado = hablado_de_jellywheel(r["montaje"])
    otros = max(usado - musica_de_music_sync(r["montaje"], prof.ipod) - videos - hablado, 0)
    perfil = {k: getattr(prof, k, v) for k, v in PERFIL_SUPUESTO.items()}
    perfil["arte_menus"] = arte_menus(r["montaje"], prof)
    perfil["scope"] = leido.scope
    perfil["when_full"] = leido.when_full
    medida = {"capacidad": total, "otros": otros, "videos": videos, "hablado": hablado,
              "fecha": time.strftime("%Y-%m-%d"), "perfil": perfil}
    if sin_registro(r["montaje"]):
        medida["sin_registro"] = True
    modelo = modelo_ipod(r["montaje"], prof.ipod_model or "")
    if modelo:
        medida["modelo"] = modelo
    if pide_modelo(r["montaje"], prof, modelo):
        medida["pide_modelo"], medida["numero_modelo"] = True, prof.ipod_model or ""
    cambiar(r["id"], medida=medida)
    return medida


def arte_menus(montaje, prof):
    """Bytes por canción de la carátula de los menús de Apple en este iPod, como los cuenta music-sync
    (ipodsync.py: gpod.ART_BYTES de su generación). gpod.identify solo lee. Si no se puede saber, el supuesto."""
    if not prof.ipod:
        return 0
    try:
        generacion = gpod.identify(montaje, prof.ipod_model or "").generation
    except Exception:  # noqa: BLE001 — sin libgpod o con un SysInfo raro: mejor sobrar que faltar
        return PERFIL_SUPUESTO["arte_menus"]
    return gpod.ART_BYTES.get(generacion, 0)     # (generación 0, modelo desconocido: music-sync tampoco las escribe)


# ------------------------------------------------------------------ modelo e imagen del reproductor
# La imagen de un iPod es una silueta propia (data/players/<plantilla>.svg, GPL como el resto) coloreada por código
# según el modelo que libgpod lee del iPod (no hay un set libre y completo de
# imágenes de iPods; las que hay son de 2007, con licencia dudosa, o arte de Apple). En el SVG, los colores que cambian
# van como #ff0001…#ff0006 (PARTES, en ese orden); colores.json dice cuáles van con cada color de cada plantilla y
# familias.json qué plantilla dibuja cada generación (por el texto de libgpod, que no cambia desde 0.8.3, de 2013).
PLAYERS = os.path.join(RAIZ, "data", "players")
PARTES = ("carcasa", "frente", "rueda", "centro", "pantalla", "marcas")
CACHE = _CARPETAS["cache"]
GENERACIONES = {
    "Regular (1st Gen.)": _("iPod (1st generation)"), "Regular (2nd Gen.)": _("iPod (2nd generation)"),
    "Regular (3rd Gen.)": _("iPod (3rd generation)"), "Regular (4th Gen.)": _("iPod (4th generation)"),
    "Photo": _("iPod photo"),
    "Mini (1st Gen.)": _("iPod mini (1st generation)"), "Mini (2nd Gen.)": _("iPod mini (2nd generation)"),
    "Shuffle (1st Gen.)": _("iPod shuffle (1st generation)"), "Shuffle (2nd Gen.)": _("iPod shuffle (2nd generation)"),
    "Shuffle (3rd Gen.)": _("iPod shuffle (3rd generation)"), "Shuffle (4th Gen.)": _("iPod shuffle (4th generation)"),
    "Nano (1st Gen.)": _("iPod nano (1st generation)"), "Nano (2nd Gen.)": _("iPod nano (2nd generation)"),
    "Nano Video (3rd Gen.)": _("iPod nano (3rd generation)"), "Nano Video (4th Gen.)": _("iPod nano (4th generation)"),
    "Nano with camera (5th Gen.)": _("iPod nano (5th generation)"),
    "Nano touch (6th Gen.)": _("iPod nano (6th generation)"),
    "Video (1st Gen.)": _("iPod Video (5th generation)"),
    "Video (2nd Gen.)": _("iPod Video (5th generation, late 2006)"),
    "Classic": _("iPod classic"),
}
COLORES = {"black": _("black"), "white": _("white"), "silver": _("silver"), "blue": _("blue"), "pink": _("pink"),
           "green": _("green"), "gold": _("gold"), "red": _("red"), "yellow": _("yellow"), "purple": _("purple"),
           "orange": _("orange"), "stainless": _("stainless steel"), "u2": _("U2 edition")}


# Los números de generación y de modelo de libgpod (Itdb_IpodGeneration, Itdb_IpodModel), con el texto en inglés de
# su tabla: libgpod devuelve esos textos traducidos al idioma del sistema (g_dgettext), así que no sirven de clave;
# los números no cambian (libgpod 0.8.3, la última versión, es de 2013). Sacados de itdb_info_get_ipod_*_string con
# el idioma en inglés, 2026-12-11. Touch, iPhone e iPad no están: Jellywheel no los sincroniza.
GENERACION_LIBGPOD = {
    1: "Regular (1st Gen.)", 2: "Regular (2nd Gen.)", 3: "Regular (3rd Gen.)", 4: "Regular (4th Gen.)", 5: "Photo",
    7: "Mini (1st Gen.)", 8: "Mini (2nd Gen.)", 9: "Shuffle (1st Gen.)", 10: "Shuffle (2nd Gen.)",
    11: "Shuffle (3rd Gen.)", 12: "Nano (1st Gen.)", 13: "Nano (2nd Gen.)", 14: "Nano Video (3rd Gen.)",
    15: "Nano Video (4th Gen.)", 16: "Video (1st Gen.)", 17: "Video (2nd Gen.)", 18: "Classic", 19: "Classic",
    22: "Shuffle (4th Gen.)", 26: "Classic", 27: "Nano with camera (5th Gen.)", 32: "Nano touch (6th Gen.)",
}
COLOR_LIBGPOD = {
    3: "u2", 5: "u2", 6: "silver", 7: "blue", 8: "pink", 9: "green", 10: "gold", 12: "white", 13: "black",
    14: "white", 15: "black", 17: "u2", 18: "silver", 19: "blue", 20: "green", 21: "pink", 22: "red", 23: "yellow",
    24: "purple", 25: "orange", 27: "silver", 28: "pink", 29: "blue", 30: "green", 31: "orange", 32: "purple",
    33: "red", 34: "silver", 35: "black", 37: "black", 40: "gold", 41: "stainless",
}   # (los demás, p. ej. 2 «Color», 4 «Grayscale», 11 «Shuffle»: "default")


def color_de_libgpod(nombre_modelo):
    """«Video (Black)» -> "black"; «Video U2», «Color U2» -> "u2"; sin color («Grayscale», «Shuffle») -> "default"."""
    if re.search(r"\bU2\b", nombre_modelo or ""):
        return "u2"
    m = re.search(r"\(([^)]+)\)\s*$", nombre_modelo or "")
    return m.group(1).strip().lower() if m else "default"


def modelo_ipod(montaje, numero=""):
    """{"generacion": texto de libgpod («Video (1st Gen.)»), "color": "black"…} del iPod montado en montaje, o None si
    no es un iPod con firmware de Apple o libgpod no lo reconoce. numero: el número de modelo del perfil (ipod_model),
    para los iPods que no lo guardan. Solo lee: lo que se le dice a libgpod queda en memoria (como gpod.model_info)."""
    if musicsync is None or not os.path.isdir(os.path.join(montaje, *gpod.DEVICE_DIR.split("/"))):
        return None
    try:
        modelo = gpod.device_model(montaje, numero)       # (con los números de libgpod, también sin libgpod)
        if modelo is None:
            return None
        gen = GENERACION_LIBGPOD.get(modelo[0])
        color = COLOR_LIBGPOD.get(modelo[1], "default")
    except Exception:  # noqa: BLE001 — sin libgpod o con un SysInfo raro: sin imagen, que no es grave
        return None
    return {"generacion": gen, "color": color} if gen else None


def pide_modelo(montaje, prof, modelo):
    """Si hay que ofrecer escribir el número de modelo: el iPod no dice cuál es (o dice el de otro), o ya se escribió."""
    if not prof.ipod:
        return False
    if prof.ipod_model or not modelo:
        return True
    try:
        return "model number" in gpod.identify(montaje, "").problem
    except Exception:  # noqa: BLE001 — con un SysInfo raro, que se pueda escribir
        return True


def poner_modelo(r, texto):
    """Guarda en el perfil del iPod su número de modelo («MC297», «MC297LL/A»), o lo quita. ValueError si no es uno."""
    texto = texto.strip()
    if texto and (not gpod.model_number(texto) or not modelo_ipod(r["montaje"], texto)):
        raise ValueError(_("“{number}” isn't a model number Jellywheel knows. On the iPod, Settings → About shows it "
                           "(for example MC297).").format(number=texto))
    codigo, salida = correr("set", r["id"], "ipod_model=" + texto)
    if codigo:
        raise OSError(salida.strip()[-300:])
    medir(r)


def modelo_de(r):
    """El modelo guardado en la última medida (sirve con el reproductor desconectado), o None."""
    m = (conf_de(cargar_conf(), r["id"]).get("medida") or {}).get("modelo")
    return m if isinstance(m, dict) and m.get("generacion") else None


def _json_de_players(nombre):
    try:
        with open(os.path.join(PLAYERS, nombre), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def imagen_de(r):
    """Ruta de la silueta del reproductor ya coloreada (en CACHE), o None si no hay (no es un iPod, no se sabe el
    modelo, o falta la plantilla): entonces se usa icono_de."""
    m = modelo_de(r)
    if not m:
        return None
    plantilla = _json_de_players("familias.json").get(m["generacion"])
    paleta = _json_de_players("colores.json").get(plantilla) or {}
    colores = paleta.get(m.get("color")) or paleta.get("default")
    if not plantilla or not re.fullmatch(r"[a-z0-9-]+", plantilla) or not isinstance(colores, dict):
        return None
    try:
        with open(os.path.join(PLAYERS, plantilla + ".svg"), encoding="utf-8") as f:
            svg = f.read()
    except OSError:
        return None
    for i, parte in enumerate(PARTES, 1):
        color = colores.get(parte)
        if isinstance(color, str) and re.fullmatch(r"#[0-9a-fA-F]{3,8}", color):
            svg = svg.replace(f"#ff000{i}", color)
    nombre = f"{plantilla}-{hashlib.sha256(svg.encode()).hexdigest()[:12]}.svg"   # (otro dibujo, otro archivo)
    ruta = os.path.join(CACHE, "players", nombre)
    if not os.path.exists(ruta):
        try:
            os.makedirs(os.path.dirname(ruta), exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=os.path.dirname(ruta), suffix=".tmp")
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(svg)
            reemplazar(tmp, ruta)
        except OSError:
            return None
    return ruta


def icono_de(r):
    """Ícono del tema para el reproductor, cuando no hay imagen_de."""
    return "multimedia-player-symbolic" if r.get("ipod") else "drive-removable-media-symbolic"


def nombre_modelo(r):
    """«iPod Video (5th generation), black», traducido; "" si no se sabe."""
    m = modelo_de(r)
    if not m:
        return ""
    nombre = GENERACIONES.get(m["generacion"], "iPod " + m["generacion"])
    color = COLORES.get(m.get("color"))
    return f"{nombre}, {color}" if color else nombre


def medida_de(r):
    """La última medida guardada, o una supuesta (con "fecha": None) si nunca se midió."""
    m = conf_de(cargar_conf(), r["id"]).get("medida")
    if isinstance(m, dict) and m.get("capacidad"):
        return {**m, "perfil": {**PERFIL_SUPUESTO, **(m.get("perfil") or {})}}
    perfil = {**PERFIL_SUPUESTO, "ipod": bool(r.get("ipod", True))}
    if not perfil["ipod"]:
        perfil["arte_menus"] = 0
    return {"capacidad": r.get("tamano_disco") or 0, "otros": 0, "fecha": None, "perfil": perfil}


def cancion(item):
    """Lo que hace falta de una canción de Jellyfin para estimar lo que ocupa."""
    fuente = (item.get("MediaSources") or [{}])[0]
    audio = next((s for s in fuente.get("MediaStreams") or [] if s.get("Type") == "Audio"), {})
    return {"bytes": int(fuente.get("Size") or 0), "seg": int(item.get("RunTimeTicks") or 0) / 10_000_000,
            "ext": os.path.splitext(fuente.get("Path") or item.get("Path") or "")[1].lower(),
            "codec": (audio.get("Codec") or "").lower(), "bits": int(audio.get("BitDepth") or 0),
            "hz": int(audio.get("SampleRate") or 0), "album": item.get("AlbumId") or ""}


def accion(c, perfil):
    """Qué hace music-sync con la canción: "copia", "mp3", "alac", "flac" o None (no la copia: WMA, por ejemplo).
    Igual que choose_action de musicsync/ipodsync.py y musicsync/engine.py."""
    ext = c["ext"]
    if ext not in media.AUDIO_EXT:
        return None
    if ext == ".mp3":
        return "copia"
    if ext in media.LOSSLESS or (ext == ".m4a" and c["codec"] == "alac"):
        if not perfil["allow_lossless"]:
            return "mp3"
        return "alac" if perfil["ipod"] else ("copia" if ext == ".flac" else "flac")
    if perfil["ipod"]:
        return "copia" if ext in (".m4a", ".aac") and perfil["keep_lossy"] else "mp3"
    return "copia" if perfil["keep_lossy"] else "mp3"


def tipo(c):
    """La clase de archivo para el bit rate típico de room.TYPICAL_KBPS (lo que hace room._kind, con el códec que
    da Jellyfin en vez de leer el archivo)."""
    ext = c["ext"]
    if ext in room.PCM:
        return "pcm"
    if ext in media.LOSSLESS or (ext == ".m4a" and c["codec"] == "alac"):
        return "lossless"
    return "ogg" if ext in (".ogg", ".opus") else "lossy"


def costo(c, perfil):
    """(bytes en el reproductor, acción). Como room.job_bytes, más la parte de cada canción en la base de datos y
    en las carátulas de los menús de Apple."""
    que = accion(c, perfil)
    if que is None:
        return 0, None
    size = c["bytes"]
    kbps = room.TYPICAL_KBPS.get(tipo(c), 256)
    if not size and c["seg"]:                # (Jellyfin sin el tamaño del archivo: por la duración)
        size = int(c["seg"] * kbps * 125)
    seg = c["seg"] or size * 8 / (kbps * 1000)
    if que == "copia":
        b = size
    elif que == "mp3":
        b = int(seg * room.MP3_KBPS.get(perfil["quality"], 260) * 125)
    elif que == "alac":
        # (como room.job_bytes con la duración de Jellyfin, que no trae bits ni frecuencia: lo que sea menos entre el
        # archivo + 6 % y la duración a 16 bits; para un FLAC de 16 bits es casi siempre lo primero)
        b = int(min(size * 1.06, seg * room.ALAC_16_KBPS * 125))
    else:
        b = int(size * (0.75 if c["ext"] in room.PCM else 1.0))
    if perfil["art"] in ("embedded", "both"):
        b += room.ART_IN_FILE
    if perfil["ipod"]:
        b += perfil["arte_menus"] + room.DB_PER_TRACK
    return b, que


def ocupacion(r, listas, elegidas, hablado_fijo=False):
    """Cuánto ocupa en el reproductor la unión de las listas elegidas (ids, FAVORITOS incluido) y cuánto cabe.
    Una canción en dos listas cuenta una vez. hablado_fijo: como en ocupacion_de."""
    canciones = {}
    for l in listas:
        if l["id"] in elegidas:
            canciones.update(l["items"])
    return ocupacion_de(r, canciones, hablado_fijo=hablado_fijo)


def ocupacion_de(r, canciones, videos_fijos=False, hablado_fijo=False):
    """Lo mismo para {id: canción}. videos_fijos: los videos que ya están en el reproductor se quedan y cuentan como
    otros archivos (en modo carpetas no se eligen ni se quitan). hablado_fijo: lo mismo con los podcasts y audiolibros
    (apagados, los que haya se quedan)."""
    m = medida_de(r)
    perfil = m["perfil"]
    otros = m["otros"] + (int(m.get("videos") or 0) if videos_fijos else 0)
    otros += int(m.get("hablado") or 0) if hablado_fijo else 0
    musica = extra = convertidas = ignoradas = 0
    for c in canciones.values():
        b, que = costo(c, perfil)
        if que is None:
            ignoradas += 1
            continue
        por_cancion = (perfil["arte_menus"] + room.DB_PER_TRACK) if perfil["ipod"] else 0
        musica += b - por_cancion
        extra += por_cancion
        convertidas += que == "mp3"
    if not perfil["ipod"] and perfil["art"] in ("cover", "both"):
        # (un cover.jpg por carpeta de álbum; music-sync cuenta hasta COVER_FILE por cada uno)
        extra += room.COVER_FILE * len({c.get("album") or k for k, c in canciones.items()})
    extra += room.DB_BASE if perfil["ipod"] else room.PLAIN_BASE
    reserva = int(perfil["reserve_mb"] or 0) << 20
    disponible = max(m["capacidad"] - reserva - otros, 0)
    return {"canciones": len(canciones) - ignoradas, "ignoradas": ignoradas, "convertidas": convertidas,
            "musica": musica, "extra": extra, "necesita": musica + extra, "capacidad": m["capacidad"],
            "reserva": reserva, "otros": otros, "disponible": disponible, "medida": m["fecha"],
            "perfil": perfil, "ids": set(canciones)}


def reparto(o, videos=0, hablado=0):
    """Cómo se reparte el disco entre la música (o: lo que da ocupacion), los podcasts y audiolibros (hablado) y los
    videos elegidos (bytes estimados). La música va primero: si no cabe, no se sincroniza. Lo hablado va después y los
    videos al final, en lo que quede, y lo que no cabe se deja fuera sin detener nada (hablado.planear, videos.planear).
    Todo en bytes, más "fraccion" (lo elegido sobre el espacio para todo eso) y "total" (el ancho de la barra: el disco,
    o más si algo no cabe)."""
    libre, d = o["disponible"], {}
    for clave, bytes_ in (("musica", o["necesita"]), ("hablado", hablado), ("videos", videos)):
        d[clave] = min(bytes_, libre)
        d[clave + "_sobra"] = bytes_ - d[clave]
        libre -= d[clave]
    d["libre"] = libre
    pedido = o["necesita"] + hablado + videos
    d["total"] = max(o["capacidad"], pedido + o["otros"] + o["reserva"])
    d["fraccion"] = pedido / o["disponible"] if o["disponible"] else 0.0
    return d


def aportes(listas, elegidas, perfil):
    """{id de lista: bytes}. Elegida: lo que se libera al quitarla (sus canciones que no están en otra elegida).
    No elegida: lo que se agrega al ponerla (sus canciones que todavía no están)."""
    cuantas = {}
    for l in listas:
        if l["id"] in elegidas:
            for i in l["items"]:
                cuantas[i] = cuantas.get(i, 0) + 1
    out = {}
    for l in listas:
        if l["id"] in elegidas:
            ids = [i for i in l["items"] if cuantas[i] == 1]
        else:
            ids = [i for i in l["items"] if i not in cuantas]
        out[l["id"]] = sum(costo(l["items"][i], perfil)[0] for i in ids)
    return out


def tamano_lista(lista, perfil):
    return sum(costo(c, perfil)[0] for c in lista["items"].values())


def montar(r, a_pedido=False):
    """Monta el reproductor si está conectado pero sin montar (sin contraseña). Devuelve el montaje. a_pedido: lo
    acaba de pedir el usuario; en macOS, si el sistema no lo monta (hay reportes desde la 15.4.1), se le puede pedir la
    contraseña para montarlo como administrador. Nunca al conectar: una contraseña que sale sola no se escribe."""
    if r["montaje"] or not r["volumen"]:
        return r["montaje"]
    motivo = _("Jellywheel needs to mount {player}: macOS didn't do it on its own.").format(player=r["nombre"])
    return system.mount(r["volumen"], admin_prompt=motivo if a_pedido else "")


class SinSeleccion(Exception):
    """La selección no tiene nada, o le falta algo de lo elegido: sincronizar vaciaría el reproductor."""


CAMPOS_ADMINISTRADOS = ("playlist_ids", "favourites", "scope", "eject_after", "on_plug", "folders", "m3u_files")


def seleccion_vacia(c):
    if modo(c) == CARPETAS:
        return not (lista_de(c, "carpetas") or lista_de(c, "listas_m3u"))
    return c["listas"] == [] and not c["favoritos"]


def aplicar_seleccion(r, c):
    """Copia al perfil que vive en el reproductor la selección c, ya revisada por quien sincroniza (no se vuelve a
    leer CONF: entre revisarla y aplicarla la ventana pudo cambiarla). Devuelve True si cambió algo.

    Lo que escribe: playlist_ids, favourites, scope="playlists" (el reproductor lleva solo lo de las listas; con
    "all", music-sync copia la biblioteca entera) o, en modo carpetas, scope="folders" con folders y m3u_files; y
    eject_after y on_plug="nothing" (quien sincroniza al conectar es este programa, no la app de music-sync). La primera vez guarda en CONF cómo estaban esos campos, para devolverlos al
    dejar de administrar el reproductor (soltar)."""
    if not c.get("configurado"):
        raise SinSeleccion(_("no music has been chosen for it in the window yet"))
    if seleccion_vacia(c):
        raise SinSeleccion(_("no music is chosen: syncing would empty the player"))
    if not r["montaje"]:
        raise OSError(_("the player isn't mounted"))
    prof = perfil_en_disco(r)
    if prof is None:
        raise OSError(_("the player has no music-sync profile"))
    if "perfil_original" not in conf_de(cargar_conf(), r["id"]):
        cambiar(r["id"], perfil_original={k: getattr(prof, k) for k in CAMPOS_ADMINISTRADOS})
    if modo(c) == CARPETAS:
        nuevo = {"playlist_ids": [], "favourites": False, "scope": "folders", "folders": lista_de(c, "carpetas"),
                 "m3u_files": lista_de(c, "listas_m3u")}
    else:
        nuevo = {"playlist_ids": c["listas"], "favourites": True if c["listas"] is None else bool(c["favoritos"]),
                 "scope": "playlists", "folders": [], "m3u_files": []}
    nuevo.update(eject_after=bool(c["expulsar"]), on_plug="nothing")
    if all(getattr(prof, k) == v for k, v in nuevo.items()):
        return False
    for k, v in nuevo.items():
        setattr(prof, k, v)
    profiles.save(r["montaje"], profiles.from_dict(profiles.to_dict(prof)))
    return True


def soltar(r):
    """Deja de administrar el reproductor: le devuelve al perfil los campos como estaban antes de Jellywheel y lo marca
    sin configurar. Devuelve (ok, mensaje).

    Si no está montado, queda pendiente: se apaga «Sincronizar al conectar» y el ícono se lo devuelve la próxima vez
    que se conecte (soltar_pendiente), en vez de sincronizarlo. Antes había que alcanzar a oprimir el botón con el
    reproductor conectado, entre que el ícono lo sincronizaba y lo expulsaba (medido con una memoria USB)."""
    c = conf_de(cargar_conf(), r["id"])
    original = c.get("perfil_original")
    if original and not r.get("montaje"):
        cambiar(r["id"], auto=False, soltar_pendiente=True)
        return False, _("it gets its settings back the next time you plug it in")
    if original:
        prof = perfil_en_disco(r)
        if prof is not None:
            # (los que se guardaron antes de que hubiera modo carpetas no traen folders ni m3u_files)
            for k, v in {"folders": [], "m3u_files": [], **original}.items():
                if k in CAMPOS_ADMINISTRADOS:
                    setattr(prof, k, v)
            profiles.save(r["montaje"], profiles.from_dict(profiles.to_dict(prof)))
    cambiar(r["id"], configurado=False, auto=False, soltar_pendiente=False, primera_ok=False, confirmada=None)
    return True, _("done: the player is back the way it was before Jellywheel")


def soltar_todos():
    """Para desinstalar: devuelve su configuración a los reproductores administrados que estén conectados y dice cuáles
    faltan. Devuelve el texto para la consola."""
    lineas = []
    for r in reproductores():
        if not conf_de(cargar_conf(), r["id"])["configurado"]:
            continue
        if r["conectado"] and not r["montaje"]:
            with contextlib.suppress(OSError):
                r = {**r, "montaje": montar(r)}
        ok, msg = soltar(r) if r["montaje"] else (False, _("not connected"))
        # (su configuración original está en CONF, que desinstalar no borra: conectarlo y repetir basta)
        lineas.append(f"  {r['nombre']}: " + (_("restored") if ok else
                                              _("{reason}: plug it in and uninstall again")
                                              .format(reason=msg)))
    return "\n".join(lineas) or "  " + _("(no players were managed by Jellywheel)")


# {id: nombre} de las listas elegidas (de música y de video) en la configuración de cada reproductor. Jellywheel
# guarda ids; el nombre se recuerda para poder decir cuál era una lista que ya se borró en Jellyfin.
NOMBRES = "nombres_listas"
# Lo mismo con los podcasts y audiolibros elegidos: {id: título}
NOMBRES_HABLADO = "nombres_hablado"


# ------------------------------------------------------------------ la primera sincronización, fuera de Linux
#
# Sincronizar borra del reproductor lo que sale de la selección. En Windows y macOS (plataforma.BETA) la primera de cada
# reproductor no empieza sola ni desde el ícono: la ventana muestra la vista previa, el usuario la confirma, y eso deja
# una confirmación en CONF que el ícono gasta al empezar. Cuando una termina bien ("primera_ok"), sigue como en Linux.

CONFIRMACION_VALE = 600         # segundos entre confirmar y empezar
# Lo de la configuración de un reproductor que cambia sin que cambie qué se copia o se borra
SIN_HUELLA = ("medida", "seleccion", NOMBRES, NOMBRES_HABLADO, "perfil_original", "primera_ok", "confirmada", "auto", "expulsar",
              "soltar_pendiente")


def falta_confirmar(c):
    return plataforma.BETA and not c.get("primera_ok")


def huella(c):
    """Identifica lo que se le mostró al usuario: la selección (también la de podcasts y audiolibros), la carpeta de la
    música y las de lo hablado. Si algo de eso cambia después de la vista previa, la confirmación no sirve."""
    s = settings.load()
    que = [{k: v for k, v in c.items() if k not in SIN_HUELLA}, s.source, s.source_text() if s.source else ""]
    if c.get("hablado"):
        p = preferencias()
        que += [p.get("carpeta_podcasts"), p.get("carpeta_audiolibros")]
    return hashlib.sha256(json.dumps(que, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def confirmar_primera(pid, vista, sin_hablado=False):
    """Solo lo llama la ventana, cuando el usuario acepta la vista previa. vista: la huella de cuando se calculó.
    sin_hablado: no se pudo ver qué cambiaría en los podcasts y audiolibros; esa primera vez no se tocan."""
    cambiar(pid, confirmada={"huella": vista, "cuando": time.time(), **({"sin_hablado": True} if sin_hablado else {})})


def gastar_confirmacion(pid):
    """Si la confirmación de pid vale para lo que hay elegido ahora. Sirva o no, se borra: es para una sola vez."""
    c = conf_de(cargar_conf(estricto=True), pid)
    dada = c.get("confirmada")
    if not dada:
        return False
    cambiar(pid, confirmada=None)
    try:
        return dada["huella"] == huella(c) and 0 <= time.time() - dada["cuando"] <= CONFIRMACION_VALE
    except (TypeError, KeyError):
        return False


def listas_faltantes(c, listas):
    """Los ids elegidos que ya no existen en Jellyfin (lista borrada, o borrada y vuelta a crear con otro id)."""
    if c["listas"] is None:
        return []
    existen = {l["id"] for l in listas}
    return [i for i in c["listas"] if i not in existen]


def nombres_de_listas(c, *colecciones):
    """El {id: nombre} que corresponde guardar: de cada lista elegida, el nombre que tiene hoy en las colecciones
    dadas (listas de música o de video, como las devuelven listas_jellyfin y videos.datos_jellyfin) o, si no está en
    ellas (borrada, o no se pudo leer Jellyfin), el que ya estaba guardado. Las que dejaron de estar elegidas salen."""
    antes = c.get(NOMBRES) or {}
    hoy = {l["id"]: l["nombre"] for col in colecciones for l in (col or []) if l["id"] != FAVORITOS and l.get("nombre")}
    elegidas = list(c.get("listas") or []) + list(c.get("video_listas") or [])
    return {i: hoy.get(i) or antes[i] for i in elegidas if hoy.get(i) or antes.get(i)}


def recordar_nombres(pid, *colecciones):
    """Guarda en la configuración del reproductor el nombre de sus listas elegidas (nombres_de_listas). Solo
    escribe si algo cambió, y nunca crea la entrada de un reproductor que no tiene. ConfDanada si CONF lo está."""
    with candado_conf():
        conf = cargar_conf(estricto=True)
        if pid not in conf:
            return
        c = conf_de(conf, pid)
        nuevos = nombres_de_listas(c, *colecciones)
        if nuevos != (c.get(NOMBRES) or {}):
            conf[pid] = {**conf[pid], NOMBRES: nuevos}
            guardar_conf(conf)


def recordar_hablado(pid, claves, programas):
    """Guarda el título de los podcasts y audiolibros elegidos (los ids de las listas c[clave] de claves), para poder
    nombrar uno que después falte. Como recordar_nombres: solo escribe si algo cambió. ConfDanada si CONF lo está."""
    hoy = {p["id"]: p["titulo"] for p in programas if p.get("titulo")}
    with candado_conf():
        conf = cargar_conf(estricto=True)
        if pid not in conf:
            return
        antes = conf[pid].get(NOMBRES_HABLADO) or {}
        elegidos = [i for clave in claves for i in conf[pid].get(clave) or []]
        nuevos = {i: hoy.get(i) or antes[i] for i in elegidos if hoy.get(i) or antes.get(i)}
        if nuevos != antes:
            conf[pid] = {**conf[pid], NOMBRES_HABLADO: nuevos}
            guardar_conf(conf)


def nombre_guardado(c, lid):
    return (c.get(NOMBRES) or {}).get(lid)


def reemplazo(c, lid, listas):
    """El id de la lista que parece haber reemplazado a la borrada lid (una lista borrada y vuelta a crear en
    Jellyfin queda con otro id): la única de listas con su mismo nombre (sin mirar mayúsculas ni espacios de los
    extremos) que no esté elegida ya. None si no se sabe el nombre de lid, si no hay ninguna o si hay más de una."""
    nombre = nombre_guardado(c, lid)
    if not nombre:
        return None
    clave = nombre.strip().casefold()
    iguales = [l["id"] for l in (listas or [])
               if l["id"] != FAVORITOS and (l.get("nombre") or "").strip().casefold() == clave]
    elegidas = set(c.get("listas") or []) | set(c.get("video_listas") or [])
    return iguales[0] if len(iguales) == 1 and iguales[0] not in elegidas else None


def reemplazar_id(ids, viejo, nuevo):
    """La lista de ids con viejo cambiado por nuevo en su mismo lugar (y sin repetir nuevo)."""
    return [nuevo if i == viejo else i for i in (ids or []) if i != nuevo]


def nombrar_faltantes(c, ids):
    """Para los avisos: “Rock”, “Viaje”; el id de las que no tienen nombre guardado (configuraciones viejas)."""
    return ", ".join(_("“{name}”").format(name=nombre_guardado(c, i)) if nombre_guardado(c, i) else i for i in ids)


def expulsar(r):
    """Desmonta y expulsa el reproductor, como el «Expulsar» del escritorio (plataforma.expulsar): el iPod recibe la
    orden y muestra «OK to disconnect». Devuelve (ok, mensaje)."""
    vol = r["volumen"]
    if vol is None:
        return False, _("the player isn't connected")
    system.flush_to_disk()
    try:
        ok, detalle = plataforma.expulsar(system, vol)
    except OSError as e:
        ok, detalle = False, str(e)
    if not ok:
        return False, _("couldn't eject: {error}").format(error=detalle[:160])
    return True, _("ejected: you can unplug it now")


def comando(*args):
    """La línea para correr music-sync (sin shell)."""
    return comun.comando_propio("musicsync", *args)


def carpeta_music_sync():
    """Desde dónde se corre: «-m musicsync» lo busca ahí. Empaquetado va dentro del ejecutable y da igual."""
    return None if comun.EMPAQUETADO else MUSIC_SYNC


def correr(*args, timeout=600):
    """Corre music-sync y devuelve (código, salida)."""
    r = subprocess.run(comando(*args), cwd=carpeta_music_sync(), stdin=subprocess.DEVNULL, capture_output=True,
                       timeout=timeout, **plataforma.opciones_proceso())
    return r.returncode, (r.stdout + r.stderr).strip()


# ------------------------------------------------------------------ Jellyfin

def es_lista_de_musica(pl):
    """Una lista de Jellyfin de canciones (MediaType Audio, sin MediaType en un Jellyfin viejo, o Unknown, como quedan los
    .m3u que Jellyfin encuentra en la biblioteca), no de videos."""
    return (pl.get("MediaType") or "Unknown") in ("Audio", "Unknown")


def listas_jellyfin(con_tamano=True):
    """[{id, nombre, canciones, segundos, items: {id de canción: cancion()}}]: primero los favoritos (id FAVORITOS),
    luego las listas de música del usuario de Jellyfin de music-sync (no las de video). Sin con_tamano solo trae los nombres y los ids (sin
    canciones): sirve para saber qué listas existen."""
    campos = "MediaSources,Path" if con_tamano else "Path"
    cfg = jf.connect(settings.jellyfin())
    uid = jf.user_id(cfg)

    def lista(lid, nombre, items):
        return {"id": lid, "nombre": nombre, "canciones": len(items),
                "segundos": sum(int(i.get("RunTimeTicks") or 0) for i in items) // 10_000_000,
                "items": {i["Id"]: cancion(i) for i in items}}

    favs = jf.items(cfg, uid, IncludeItemTypes="Audio", Recursive="true", Filters="IsFavorite",
                    Fields=campos) if con_tamano else []
    out = [lista(FAVORITOS, _("♥ Jellyfin favorites"), favs)]
    for pl in sorted(jf.items(cfg, uid, IncludeItemTypes="Playlist", Recursive="true"),
                     key=lambda p: jf.natural_key(p.get("Name", ""))):
        if not es_lista_de_musica(pl):
            continue        # (las de video van en la sección Videos: music-sync tampoco las copia, parche 0011)
        items = jf.get(cfg, f"/Playlists/{pl['Id']}/Items", userId=uid, Fields=campos).get("Items", []) \
            if con_tamano else []
        canciones = jf.only_songs(pl, items)
        if items and not canciones:
            continue        # (solo tiene videos)
        out.append(lista(pl["Id"], pl.get("Name", _("Playlist")), canciones))
    return out


def elegidas_de(c, listas):
    """Los ids elegidos según la configuración. «Todas las listas» (listas=None) lleva también los favoritos: así
    lo hace music-sync con playlist_ids=None (vendor/music-sync/CHANGES.md, 0001)."""
    if c["listas"] is None:
        return {l["id"] for l in listas}
    return set(c["listas"]) | ({FAVORITOS} if c["favoritos"] else set())


def escribir_atomico(ruta, texto):
    os.makedirs(os.path.dirname(ruta), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(ruta), prefix=".tmp-")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(texto)
    reemplazar(tmp, ruta)


def desconectados_a_mitad(sincronizando, conectados, excluir=()):
    """Los ids con una sincronización sin cerrar (music-sync corriendo, o recién terminado y Jellywheel todavía
    cerrándola) que ya no están conectados: se desconectaron a mitad. excluir: los ya avisados y los que Jellywheel mismo
    está expulsando al terminar (que desaparezcan entonces no es una desconexión: antes se avisaba «se desconectó
    durante la sincronización» después de cada sincronización con «Expulsar al terminar», medido con un iPod). No se mira si music-sync sigue corriendo: cuando el reproductor se desconecta, music-sync puede
    notarlo y terminar antes que el ícono, y eso también es una desconexión a mitad."""
    return set(sincronizando) - set(conectados) - set(excluir)


def archivo_pedido(pid):
    return os.path.join(PEDIDOS, re.sub(r"[^A-Za-z0-9_.-]", "_", pid))


def pedir_sincronizar(pid):
    """La ventana le pide al ícono que sincronice: un archivo por reproductor (dos pedidos seguidos no se pisan), con
    el id adentro, escrito de una vez (el ícono nunca lo lee a medias)."""
    escribir_atomico(archivo_pedido(pid), pid)


SUFIJO_DETENER = ".detener"


def pedir_detener(pid):
    """La ventana le pide al ícono que detenga la sincronización de un reproductor: como pedir_sincronizar, con
    otro nombre de archivo. El ícono le dice «stop» a music-sync, que para de forma segura."""
    escribir_atomico(archivo_pedido(pid) + SUFIJO_DETENER, pid)


pid_vivo = plataforma.pid_vivo


def bandeja_viva():
    """El PID del ícono si está corriendo, o None."""
    return plataforma.bandeja_viva(PID_BANDEJA)


PEDIDO_SALIR = "salir.control"


def pedir_salir():
    """Le pide al ícono que se cierre como con «Salir» (para lo que esté sincronizando, de forma segura). Donde no hay
    systemd es como lo apagan el cambio de idioma y el instalador."""
    escribir_atomico(os.path.join(PEDIDOS, PEDIDO_SALIR), "salir")


def url_jellyfin():
    cfg = settings.jellyfin() or {}
    return ((cfg.get("urls") or [""])[0]).rstrip("/")


def tamano_legible(n):
    """En unidades decimales, como GNOME y como se vende el disco (30 GB), con el separador decimal del idioma
    («306,1 MB» en español, «306.1 MB» en inglés)."""
    n = float(n)
    for unidad in ("B", "kB", "MB", "GB"):
        if abs(n) < 1000 or unidad == "GB":
            numero = (f"{n:.0f}" if unidad in ("B", "kB") else f"{n:.1f}").replace(".", SEPARADOR_DECIMAL)
            if unidad == "B":
                return _("{size} B").format(size=numero)
            if unidad == "kB":
                return _("{size} kB").format(size=numero)
            if unidad == "MB":
                return _("{size} MB").format(size=numero)
            return _("{size} GB").format(size=numero)
        n /= 1000


def porcentaje(fraccion):
    """«83 %» en español, «83%» en inglés (la fracción 0.83)."""
    # TRANSLATORS: a percentage; Spanish and French put a space before the % sign
    return _("{n}%").format(n=f"{fraccion * 100:.0f}")


# ------------------------------------------------------------------ diagnóstico para un reporte

def _secretos():
    """Lo que nunca puede salir en un reporte, tal como está guardado: [(texto, por qué se cambia)]. La llave y la
    dirección de Audiobookshelf (con y sin el puerto), las carpetas de lo hablado y los títulos elegidos."""
    out = []
    with contextlib.suppress(Exception):
        from . import fuentes
        abs_ = fuentes.conf_abs() or {}
        out.append((abs_.get("token"), "<key>"))
        url = (abs_.get("url") or "").rstrip("/")
        servidor = url.split("://")[-1].split("/")[0]
        out += [(url, "<address>"), (servidor, "<address>"), (servidor.rsplit(":", 1)[0], "<address>")]
    with contextlib.suppress(Exception):
        out.append(((settings.jellyfin() or {}).get("api_key"), "<key>"))
    p = preferencias()
    out += [(p.get(k), "<path>") for k in ("carpeta_podcasts", "carpeta_audiolibros")]
    with contextlib.suppress(Exception):
        out += [(t, "<name>") for c in cargar_conf().values() for t in (c.get(NOMBRES_HABLADO) or {}).values()]
    # (los más largos primero: un título puede contener a otro. Uno de una o dos letras rompería las demás palabras)
    return sorted(((t, por) for t, por in out if isinstance(t, str) and len(t) > 2), key=lambda x: -len(x[0]))


def _sin_datos(texto, reps, secretos=()):
    """Una línea del registro sin lo que dice de quién es: carpetas, servidor, llaves, nombres de reproductores, de listas
    y de programas."""
    texto = re.sub(r"[a-z][a-z0-9+.-]*://[^\s,;)\"']+", "<address>", texto, flags=re.I)
    for secreto, por in secretos:
        texto = texto.replace(secreto, por)
    texto = re.sub(r"\b(Bearer\s+|(?:token|api_?key)\s*[=:]\s*)[^\s,;&)]+", r"\1<key>", texto, flags=re.I)
    for i, r in enumerate(reps, 1):
        texto = texto.replace(r["id"], f"<player {i}>")
        if r["nombre"]:
            texto = texto.replace(r["nombre"], f"<player {i}>")
        if r["montaje"]:
            texto = texto.replace(r["montaje"], "<player's drive>")
    texto = re.sub(r"\b\d{1,3}(\.\d{1,3}){3}(:\d+)?\b", "<address>", texto)
    texto = re.sub(r"(?<![\w<])[A-Za-z][\w-]*(\.[\w-]+)+:\d+\b", "<address>", texto)     # (nas.example.org:13378)
    texto = re.sub(r"«[^»]*»|“[^”]*”|\"[^\"]*\"|(?<!\w)'[^']*'", "<name>", texto)
    return re.sub(r"(?<![\w<])(~|[A-Za-z]:[\\/]|\\\\|/)[^:,;()]*", "<path>", texto)


# Del registro solo van las líneas que se sabe qué traen; las de canciones y las de lo elegido, nunca
_UTILES = re.compile(r":\s+(phase: |plan: |summary: |spoken: |eject: |── sync|music-sync said: |not syncing|couldn't )")


def diagnostico():
    """Texto para pegar en un reporte: versiones, tipo de reproductores y las últimas líneas útiles del registro, sin
    nombres, carpetas ni direcciones. Solo lee."""
    import platform
    from . import __version__
    lineas = [f"Jellywheel {__version__}" + (" (packaged)" if comun.EMPAQUETADO else ""),
              f"{platform.system()} {platform.release()} ({platform.version()}), {platform.machine()}, "
              f"Python {platform.python_version()}",
              f"music-sync {getattr(musicsync, '__version__', '?')}, iPod library: "
              f"{getattr(gpod, 'BACKEND', '?') if musicsync else '?'}"]
    reps, secretos = [], _secretos()
    try:
        s = settings.load()
        lineas.append(f"music folder: {'set' if s.source else 'not set'} ({s.source or '-'}); "
                      f"Jellyfin: {'set' if settings.jellyfin() else 'not set'}")
        from . import fuentes
        p = fuentes.carpetas()
        lineas.append(f"Audiobookshelf: {'set' if fuentes.conf_abs() else 'not set'}; podcast folder: "
                      f"{'set' if p.get('podcast') else 'not set'}; audiobook folder: "
                      f"{'set' if p.get('libro') else 'not set'}")
        reps, conf = reproductores(), cargar_conf()
        for i, r in enumerate(reps, 1):
            c, v = conf_de(conf, r["id"]), r["volumen"]
            m = modelo_de(r) or {}
            lineas.append(f"player {i}: {'iPod' if r['ipod'] else 'folder player'} {m.get('generacion', '')}, "
                          f"{'connected' if r['conectado'] else 'not connected'}, "
                          f"{getattr(v, 'fstype', '') or '?'}, {tamano_legible(getattr(v, 'size', 0) or 0)}, "
                          f"music from {'folders' if modo(c) == CARPETAS else 'Jellyfin'}"
                          + (f", spoken from {'a folder' if c.get('hablado_fuente') == 'carpeta' else 'Audiobookshelf'}"
                             if c.get("hablado") else ""))
    except Exception as e:  # noqa: BLE001 — (el diagnóstico sale igual: puede ser justo lo que falla)
        lineas.append("couldn't list the players: " + _sin_datos(str(e), reps, secretos))
    with contextlib.suppress(OSError):
        utiles = [l.strip() for l in leer_texto(REGISTRO).splitlines() if _UTILES.search(l)]
        lineas += ["", "log:"] + [l[:20] + _sin_datos(l[20:], reps, secretos) for l in utiles[-40:]]
    return "\n".join(lineas) + "\n"
