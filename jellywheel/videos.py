# SPDX-FileCopyrightText: 2026 Techthropic
# SPDX-License-Identifier: GPL-3.0-or-later
"""Videoclips de Jellyfin en el reproductor.

Jellywheel copia videos a una carpeta del reproductor (CARPETA, «Music Videos»), donde los encuentra un firmware que
lee video de carpetas, como ProkBox5g en el iPod Video. El firmware de Apple no los ve ahí. Con la opción «también en
el firmware de Apple» (video_apple, solo en un iPod), van en cambio a iPod_Control/Music, registrados en la base de
datos de Apple como videoclips (IpodDB.add_video, parche 0012 a music-sync): una sola copia, que ProkBox5g también
encuentra (indexa los .m4v de todo el disco). music-sync no los quita: no son pistas suyas.

- Qué videos: los de las listas de video de Jellyfin elegidas para el reproductor, más los favoritos de las
  bibliotecas de video elegidas (por defecto, las de tipo «videos musicales»).
- Cómo: cada video se convierte una vez con ffmpeg (RECETA: H.264 Constrained Baseline 1.3, 320×240 con franjas,
  AAC, el contenedor «ipod» y el cartel de Jellyfin incrustado) y se guarda en la caché del computador (CACHE_VIDEOS,
  con un tope); de ahí se copia al reproductor.
- Listas: cada lista de video elegida se escribe además como un .m3u8 en su propia carpeta (CARPETA_LISTAS), en el
  orden de Jellyfin. No van en «Playlists», donde un firmware que no reproduzca videos desde una lista las mostraría
  entre las de música: el que no conozca esta carpeta no la mira.
- Qué borra: solo lo que copió Jellywheel, según su manifiesto en el reproductor (MANIFIESTO). La primera vez no hay
  manifiesto: no se borra nada. Un archivo que Jellywheel no puso nunca se toca.

La receta es la del convertidor de ProkBox5g (scripts/prokbox-convert.py, 0.9.0), que cabe dentro de lo que el
firmware de Apple del iPod Video acepta (H.264 Baseline hasta el nivel 1.3, 768 kbps, 320×240, AAC). Probada en un
iPod Video 5G con ProkBox5g el 2026-12-12: fluido y sincronizado, con cartel.
"""
import contextlib
import fractions
import hashlib
import json
import os
import random
import re
import shutil
import string
import subprocess
import tempfile
import time
import urllib.parse
import urllib.request

from . import core, plataforma

_ = core._
ngettext = core.ngettext

CARPETA = "Music Videos"                        # en el reproductor (la convención de ProkBox5g)
MANIFIESTO = core.MANIFIESTO_VIDEOS                     # en el reproductor: lo que copió Jellywheel
RESTO = ".jellywheel-part"                      # así terminan los temporales (limpiar_restos)
CARPETA_LISTAS = "Video Playlists"              # en el reproductor: las listas de video, un .m3u8 cada una
MANIFIESTO_LISTAS = os.path.join(os.path.dirname(MANIFIESTO), "video-playlists.json")   # las que escribió Jellywheel
EXT = ".m4v"
CACHE_VIDEOS = os.path.join(core.CACHE, "videos")
CACHE_MAX_GB = 5                                # tope por defecto de la caché (preferencia "cache_videos_gb")
RESERVA_POR_DEFECTO = 1024 << 20                # lo que se deja libre si el perfil de music-sync no dice otra cosa
TIPOS_VIDEO = "MusicVideo,Movie,Video"          # lo que cuenta como video en los favoritos
BIBLIOTECAS_TIPOS = ("musicvideos", "movies", "homevideos", "mixed", None, "")
POR_DEFECTO = {"videos": False, "video_listas": [], "video_favoritos": False, "video_bibliotecas": None,
               "video_apple": False}   # video_apple: también en el firmware de Apple (ver modo_apple)

# La receta. Cambiarla cambia RECETA_VERSION: los videos convertidos con la anterior se vuelven a convertir.
RECETA_VERSION = 1
ANCHO, ALTO = 320, 240
VIDEO_KBPS, VIDEO_MAX_KBPS, BUFFER_KBITS = 600, 768, 1536
AUDIO_KBPS = 128
CARTEL_MAX = (480, 720)                          # ProkBox: un JPEG baseline de hasta 480×720
BYTES_POR_SEGUNDO = (VIDEO_MAX_KBPS + AUDIO_KBPS) * 1000 // 8   # para estimar antes de convertir (por lo alto)
BYTES_FIJOS = 200_000                            # cartel y cabeceras
FFMPEG_TIMEOUT = 3600


class ErrorVideo(Exception):
    """Un video que no se pudo preparar (se sigue con los demás)."""


def conf_videos(c):
    return {**POR_DEFECTO, **{k: c[k] for k in POR_DEFECTO if k in c}}


def activo(c):
    """¿Hay algo de video elegido para este reproductor? En modo carpetas no: los videos salen de Jellyfin, y los que
    ya tenga el reproductor se quedan como están."""
    if core.modo(c) == core.CARPETAS:
        return False
    v = conf_videos(c)
    return bool(v["videos"] and (v["video_listas"] or v["video_favoritos"]))


def admite_video(r, c=None):
    """¿Mostrar la sección de videos para este reproductor? Los iPod con pantalla de video (ProkBox5g corre en el
    iPod Video; el firmware de Apple de los classic y los nano de video también los reproduce), o uno que ya tenga
    los videos encendidos."""
    if c is not None and conf_videos(c)["videos"]:
        return True
    m = core.modelo_de(r) or {}
    gen = m.get("generacion") or ""
    return gen.startswith(("Video", "Classic", "Nano Video", "Nano with camera"))


# ------------------------------------------------------------------ Jellyfin

def _conexion():
    cfg = core.jf.connect(core.settings.jellyfin())
    return cfg, core.jf.user_id(cfg)


def bibliotecas(cfg, uid):
    """[{id, nombre, tipo}] de las bibliotecas que pueden tener videos (no las de música, series ni listas)."""
    try:
        vistas = core.jf.get(cfg, "/UserViews", userId=uid).get("Items", [])
    except Exception:  # noqa: BLE001 — Jellyfin viejo
        vistas = core.jf.get(cfg, f"/Users/{uid}/Views").get("Items", [])
    return [{"id": v["Id"], "nombre": v.get("Name", ""), "tipo": v.get("CollectionType") or ""}
            for v in vistas if (v.get("CollectionType") or "") in BIBLIOTECAS_TIPOS]


def bibliotecas_elegidas(c, bibs):
    """Los ids de las bibliotecas cuyos favoritos cuentan: las elegidas, o por defecto las de videos musicales."""
    elegidas = conf_videos(c)["video_bibliotecas"]
    if elegidas is None:
        return [b["id"] for b in bibs if b["tipo"] == "musicvideos"]
    existen = {b["id"] for b in bibs}
    return [i for i in elegidas if i in existen]


def es_lista_de_video(pl):
    return (pl.get("MediaType") or "") == "Video"


def video(item):
    """Lo que hace falta de un video de Jellyfin."""
    fuente = (item.get("MediaSources") or [{}])[0]
    artistas = [a for a in (item.get("Artists") or []) if a]
    nombre = (item.get("Name") or "").strip()
    # Un videoclip (MusicVideo) trae el título sin el artista; el primer artista es el bueno (los demás pueden ser el
    # canal de YouTube). Un video de otra biblioteca ya trae el nombre completo.
    titulo = f"{artistas[0]} – {nombre}" if item.get("Type") == "MusicVideo" and artistas else nombre
    return {"id": item["Id"], "titulo": titulo or item["Id"], "nombre": nombre, "artista": artistas[0] if artistas else "",
            "album": item.get("Album") or "", "anio": item.get("ProductionYear") or 0,
            "tipo": item.get("Type") or "", "seg": int(item.get("RunTimeTicks") or 0) / 10_000_000,
            "bytes": int(fuente.get("Size") or 0), "ruta": fuente.get("Path") or item.get("Path") or "",
            "etag": item.get("Etag") or "", "cartel": (item.get("ImageTags") or {}).get("Primary") or ""}


CAMPOS = "Path,MediaSources,Etag,ProductionYear"


def _videos(items):
    return [video(i) for i in items if (i.get("MediaType") or "Video") == "Video" and i.get("Id")]


def datos_jellyfin(con_videos=True):
    """Lo que la ventana muestra y la sincronización usa:
    {"listas": [{id, nombre, videos: [video()]}], "bibliotecas": [...], "favoritos": {id de biblioteca: [video()]}}.
    Sin con_videos, solo los nombres y los ids (sin los videos de cada lista ni los favoritos)."""
    cfg, uid = _conexion()
    listas = []
    for pl in sorted(core.jf.items(cfg, uid, IncludeItemTypes="Playlist", Recursive="true"),
                     key=lambda p: core.jf.natural_key(p.get("Name", ""))):
        if not es_lista_de_video(pl):
            continue
        items = core.jf.get(cfg, f"/Playlists/{pl['Id']}/Items", userId=uid, Fields=CAMPOS).get("Items", []) \
            if con_videos else []
        listas.append({"id": pl["Id"], "nombre": pl.get("Name", ""), "videos": _videos(items),
                       "cuantos": int(pl.get("ChildCount") or len(items))})
    bibs = bibliotecas(cfg, uid)
    favoritos = {}
    if con_videos:
        for b in bibs:
            favoritos[b["id"]] = _videos(core.jf.items(cfg, uid, ParentId=b["id"], Recursive="true",
                                                       IncludeItemTypes=TIPOS_VIDEO, Filters="IsFavorite",
                                                       Fields=CAMPOS))
    return {"listas": listas, "bibliotecas": bibs, "favoritos": favoritos}


def listas_faltantes(c, datos):
    existen = {l["id"] for l in datos["listas"]}
    return [i for i in conf_videos(c)["video_listas"] if i not in existen]


def seleccion(c, datos):
    """{id: video()} de lo elegido, en orden: primero las listas (en el orden de cada una), luego los favoritos. Un
    video en dos lugares cuenta una vez."""
    v = conf_videos(c)
    out = {}
    if not v["videos"]:
        return out
    elegidas = set(v["video_listas"])
    for l in datos["listas"]:
        if l["id"] in elegidas:
            for x in l["videos"]:
                out.setdefault(x["id"], x)
    if v["video_favoritos"]:
        for bid in bibliotecas_elegidas(c, datos["bibliotecas"]):
            for x in datos["favoritos"].get(bid, []):
                out.setdefault(x["id"], x)
    return out


# ------------------------------------------------------------------ conversión y caché

def clave(v):
    """Cambia si cambia el archivo (Etag), el título, el cartel o la receta: entonces se vuelve a convertir."""
    texto = "|".join(str(x) for x in (RECETA_VERSION, v["etag"], v["titulo"], v["album"], v["anio"], v["cartel"]))
    return hashlib.sha256(texto.encode()).hexdigest()[:16]


def ruta_cache(v):
    return os.path.join(CACHE_VIDEOS, f"{v['id']}-{clave(v)}{EXT}")


def raices_locales():
    """Carpetas del computador donde buscar los archivos de Jellyfin: la de la preferencia "carpeta_videos" y, si no
    hay, la carpeta de música de music-sync y las de arriba (los videos suelen estar al lado de la música)."""
    raices = []
    elegida = core.preferencias().get("carpeta_videos")
    if isinstance(elegida, str) and elegida:
        raices.append(os.path.expanduser(elegida))
    with contextlib.suppress(Exception):
        musica = core.settings.load().local_path
        if musica:
            musica = os.path.abspath(os.path.expanduser(musica))
            raices += [musica, os.path.dirname(musica), os.path.dirname(os.path.dirname(musica))]
    return [r for r in dict.fromkeys(raices) if r and r != "/" and os.path.isdir(r)]


def ruta_local(ruta_servidor, raices=None):
    """El archivo del computador que es el de Jellyfin (que lo ve con otra ruta): se busca el final de la ruta del
    servidor dentro de cada raíz, del más largo al más corto. None si no está."""
    partes = [p for p in (ruta_servidor or "").replace("\\", "/").split("/") if p]
    for raiz in raices if raices is not None else raices_locales():
        for i in range(len(partes)):
            candidata = os.path.join(raiz, *partes[i:])
            if os.path.isfile(candidata):
                return candidata
    return None


def _bajar(cfg, ruta_api, destino, timeout=60):
    """Baja de Jellyfin a un archivo (la llave va en la cabecera, nunca en la línea de comandos)."""
    req = urllib.request.Request(cfg["url"].rstrip("/") + ruta_api,
                                 headers={"Authorization": core.jf._auth(cfg)})
    with urllib.request.urlopen(req, timeout=timeout) as r, open(destino, "wb") as f:
        shutil.copyfileobj(r, f, 1 << 20)


def _ffprobe(ruta):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", ruta],
                       capture_output=True, text=True, timeout=120, **core.system.child_kwargs())
    if r.returncode:
        raise ErrorVideo(_("ffprobe couldn't read it: {error}").format(error=r.stderr.strip()[-200:]))
    return json.loads(r.stdout or "{}")


def _fraccion(texto):
    try:
        f = fractions.Fraction(texto)
        return f if f > 0 else None
    except (ValueError, ZeroDivisionError, TypeError):
        return None


def filtros(info):
    """Los filtros de video de la receta para este original: píxeles cuadrados, 320×240 con franjas, como mucho 30
    cuadros por segundo (50 y 60 a la mitad), 4:2:0."""
    v = next((s for s in info.get("streams", []) if s.get("codec_type") == "video"
              and not (s.get("disposition") or {}).get("attached_pic")), None)
    if v is None:
        raise ErrorVideo(_("it has no video"))
    fps = _fraccion(v.get("avg_frame_rate")) or _fraccion(v.get("r_frame_rate")) or fractions.Fraction(25)
    if fps > 30:
        fps /= 2
    fps = fps.limit_denominator(1001)
    sar = _fraccion((v.get("sample_aspect_ratio") or "1:1").replace(":", "/"))
    vf = []
    if sar and sar != 1:
        vf.append(f"scale=trunc(iw*{sar.numerator}/{sar.denominator}/2)*2:ih,setsar=1")
    vf += [f"scale={ANCHO}:{ALTO}:force_original_aspect_ratio=decrease",
           f"pad={ANCHO}:{ALTO}:(ow-iw)/2:(oh-ih)/2", "setsar=1", f"fps={fps.numerator}/{fps.denominator}",
           "format=yuv420p"]
    gop = max(1, round(float(fps) * 3))
    return v["index"], ",".join(vf), gop


def comando_ffmpeg(origen, info, destino, v, cartel=None):
    """La línea de ffmpeg de la receta (sin shell)."""
    indice, vf, gop = filtros(info)
    tiene_audio = any(s.get("codec_type") == "audio" for s in info.get("streams", []))
    duracion = float((info.get("format") or {}).get("duration") or v["seg"] or 0)
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-y", "-i", origen]
    n = 1
    if not tiene_audio:
        cmd += ["-f", "lavfi", "-t", f"{duracion:.3f}", "-i", "anullsrc=r=44100:cl=stereo"]
        audio, n = f"{n}:a", n + 1
    else:
        audio = "0:a:0"
    cmd += ["-i", cartel] if cartel else []
    cmd += ["-map", f"0:{indice}", "-map", audio]
    if cartel:
        cmd += ["-map", f"{n}:v"]
    cmd += ["-map_metadata", "-1", "-map_chapters", "-1", "-sn", "-dn", "-filter:v:0", vf,
            "-c:v:0", "libx264", "-profile:v:0", "baseline", "-level:v:0", "1.3", "-preset", "medium",
            "-x264-params", "ref=3:slices=1:bframes=0", "-pix_fmt:v:0", "yuv420p",
            "-b:v:0", f"{VIDEO_KBPS}k", "-maxrate:v:0", f"{VIDEO_MAX_KBPS}k", "-bufsize:v:0", f"{BUFFER_KBITS}k",
            "-g:v:0", str(gop), "-sc_threshold:v:0", "0",
            "-c:a", "aac", "-b:a", f"{AUDIO_KBPS}k", "-ac", "2", "-ar", "44100"]
    if cartel:
        cmd += ["-c:v:1", "copy", "-disposition:v:1", "attached_pic"]
    if not tiene_audio:
        cmd += ["-shortest"]
    etiquetas = {"title": v["titulo"], "media_type": "6"}     # 6: videoclip (stik)
    if v["artista"]:
        etiquetas["artist"] = v["artista"]
    if v["album"]:
        etiquetas["album"] = v["album"]
    if v["anio"]:
        etiquetas["date"] = str(v["anio"])
    for k, val in etiquetas.items():
        cmd += ["-metadata", f"{k}={val}"]
    cmd += ["-progress", "pipe:1", "-nostats", "-movflags", "+faststart", "-f", "ipod", destino]
    return cmd


def _cartel(cfg, v, carpeta):
    """El cartel de Jellyfin como JPEG JFIF baseline de hasta CARTEL_MAX (lo que lee ProkBox: el «covr» tiene que
    empezar con FF D8 FF E0), o None si no hay o falla (el video va igual, sin cartel)."""
    if not v["cartel"] or cfg is None:
        return None
    bruto = os.path.join(carpeta, "cartel-original")
    listo = os.path.join(carpeta, "cartel.jpg")
    try:
        _bajar(cfg, f"/Items/{v['id']}/Images/Primary?" + urllib.parse.urlencode(
            {"maxWidth": CARTEL_MAX[0], "maxHeight": CARTEL_MAX[1], "format": "Jpg", "quality": 90}), bruto)
        r = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", "-i", bruto, "-vf",
                            f"scale=w={CARTEL_MAX[0]}:h={CARTEL_MAX[1]}:force_original_aspect_ratio=decrease:"
                            "force_divisible_by=2,format=yuvj420p", "-frames:v", "1", "-c:v", "mjpeg", "-q:v", "3",
                            "-update", "1", "-f", "image2", listo], capture_output=True, timeout=60,
                           **core.system.child_kwargs())
        if r.returncode:
            return None
        with open(listo, "rb") as f:
            return listo if f.read(4) == b"\xff\xd8\xff\xe0" else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def convertir(v, cfg=None, avance=None, detener=None):
    """El video convertido en la caché (lo convierte si no está). Devuelve la ruta. avance(fracción) informa;
    detener() verdadero corta (ErrorVideo)."""
    destino = ruta_cache(v)
    if os.path.exists(destino):
        with contextlib.suppress(OSError):
            os.utime(destino)              # (la caché borra primero lo que hace más tiempo no se usa)
        return destino
    os.makedirs(CACHE_VIDEOS, exist_ok=True)
    trabajo = tempfile.mkdtemp(dir=CACHE_VIDEOS, prefix=".trabajo-")
    try:
        origen = ruta_local(v["ruta"])
        if origen is None:
            if cfg is None:
                raise ErrorVideo(_("its file isn't reachable from this computer"))
            origen = os.path.join(trabajo, "original")
            try:
                _bajar(cfg, f"/Items/{v['id']}/Download", origen, timeout=120)
            except OSError as e:
                raise ErrorVideo(_("couldn't download it from Jellyfin: {error}").format(error=e)) from None
        info = _ffprobe(origen)
        salida = os.path.join(trabajo, "video" + EXT)
        cmd = comando_ffmpeg(origen, info, salida, v, _cartel(cfg, v, trabajo))
        duracion = float((info.get("format") or {}).get("duration") or v["seg"] or 0)
        err_arch = os.path.join(trabajo, "ffmpeg.err")
        with open(err_arch, "w", encoding="utf-8") as ferr:     # (stderr a un archivo: si se llenara un tubo sin leer, ffmpeg se trabaría)
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=ferr, text=True,
                                    **core.system.child_kwargs())
        inicio = time.monotonic()
        try:
            for linea in proc.stdout or ():
                if detener and detener():
                    proc.kill()
                    raise ErrorVideo(_("stopped"))
                if time.monotonic() - inicio > FFMPEG_TIMEOUT:
                    proc.kill()
                    raise ErrorVideo(_("ffmpeg took too long"))
                if avance and duracion and linea.startswith("out_time_us="):
                    with contextlib.suppress(ValueError):
                        avance(min(int(linea.split("=", 1)[1]) / 1e6 / duracion, 1.0))
            proc.wait(timeout=60)
            with open(err_arch, encoding="utf-8", errors="replace") as ferr:
                err = ferr.read()
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            if proc.stdout:
                proc.stdout.close()
        if proc.returncode or not os.path.getsize(salida):
            raise ErrorVideo(_("ffmpeg failed: {error}").format(error=(err or "").strip()[-300:]))
        core.reemplazar(salida, destino)
        return destino
    finally:
        shutil.rmtree(trabajo, ignore_errors=True)


def tamano_cache():
    total = 0
    with contextlib.suppress(OSError):
        for n in os.listdir(CACHE_VIDEOS):
            if n.endswith(EXT):
                total += core.ocupa(os.path.join(CACHE_VIDEOS, n))
    return total


def limite_cache():
    gb = core.preferencias().get("cache_videos_gb", CACHE_MAX_GB)
    return int(float(gb) * 1e9) if isinstance(gb, (int, float)) and gb >= 0 else int(CACHE_MAX_GB * 1e9)


def limpiar_cache(conservar=(), limite=None):
    """Borra de la caché lo que hace más tiempo no se usa hasta quedar bajo el límite; nunca lo de conservar (rutas).
    También las versiones viejas de un video (otra clave) y los restos de trabajos cortados. Devuelve los borrados."""
    limite = limite_cache() if limite is None else limite
    try:
        nombres = os.listdir(CACHE_VIDEOS)
    except OSError:
        return 0
    conservar = {os.path.abspath(p) for p in conservar}
    borrados = 0
    for n in nombres:                          # trabajos cortados hace más de un día
        ruta = os.path.join(CACHE_VIDEOS, n)
        if n.startswith(".trabajo-"):
            with contextlib.suppress(OSError):
                if time.time() - os.path.getmtime(ruta) > 86400:
                    shutil.rmtree(ruta, ignore_errors=True)
    archivos = []
    for n in nombres:
        ruta = os.path.join(CACHE_VIDEOS, n)
        if n.endswith(EXT) and os.path.isfile(ruta):
            with contextlib.suppress(OSError):
                archivos.append((os.path.getmtime(ruta), core.ocupa(ruta), ruta))
    total = sum(a[1] for a in archivos)
    for _t, tam, ruta in sorted(archivos):
        if total <= limite:
            break
        if os.path.abspath(ruta) in conservar:
            continue
        with contextlib.suppress(OSError):
            os.remove(ruta)
            total -= tam
            borrados += 1
    return borrados


# ------------------------------------------------------------------ el reproductor

def ruta_manifiesto(montaje):
    return core.manifiesto_videos(montaje)


def leer_manifiesto(montaje):
    """{id: {"ruta": relativa, "clave": ..., "bytes": ...}} de lo que copió Jellywheel, o {} si no hay."""
    try:
        with open(ruta_manifiesto(montaje), encoding="utf-8") as f:
            d = json.load(f)
        videos = d.get("videos") if isinstance(d, dict) else None
        return {k: e for k, e in (videos or {}).items() if isinstance(e, dict) and isinstance(e.get("ruta"), str)}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        raise OSError(_("Jellywheel's list of videos on the player can't be read ({error}); nothing was changed")
                      .format(error=e)) from None


def _escribir(ruta, contenido):
    """Escribe el archivo completo o nada: primero un temporal en la misma carpeta."""
    os.makedirs(os.path.dirname(ruta), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(ruta), prefix=".tmp-", suffix=RESTO)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(contenido)
            f.flush()
            os.fsync(f.fileno())
        core.reemplazar(tmp, ruta)
    except BaseException:
        with contextlib.suppress(OSError):
            os.remove(tmp)
        raise


def _guardar_json(montaje, rel, datos):
    ruta = os.path.join(montaje, rel)
    _escribir(ruta, json.dumps(datos, ensure_ascii=False, indent=1).encode("utf-8"))
    core.system.hide(os.path.dirname(ruta))                   # (en Windows, un punto adelante no esconde nada)


def guardar_manifiesto(montaje, videos):
    _guardar_json(montaje, MANIFIESTO, {"version": 1, "videos": videos})
    vieja = os.path.join(montaje, core.MANIFIESTO_VIEJO)      # (la de Jellypod: ya quedó en la nueva)
    with contextlib.suppress(OSError):
        os.remove(vieja)
        os.rmdir(os.path.dirname(vieja))                      # (solo si quedó vacía)


_PROHIBIDOS = re.compile(r'[\x00-\x1f"*/:<>?\\|]')


def nombre_archivo(titulo, maximo=120):
    """Un nombre que FAT32 acepta: sin los caracteres prohibidos, sin punto ni espacio al final, no muy largo."""
    n = _PROHIBIDOS.sub("", titulo.replace("/", "-").replace("*", "-").replace(":", " -")).strip()
    n = re.sub(r"\s+", " ", n)[:maximo].strip(" -").rstrip(" .") or "video"
    return plataforma.nombre_de_archivo(n.lstrip(".") or "video")


def _ruta_libre(montaje, titulo, ocupadas):
    """Una ruta relativa en CARPETA que no use otro video ni un archivo que Jellywheel no puso."""
    base = nombre_archivo(titulo)
    for i in range(1, 1000):
        rel = f"{CARPETA}/{base}{'' if i == 1 else f' ({i})'}{EXT}"
        if rel.lower() not in ocupadas and not os.path.exists(core.dentro(montaje, rel) or "/nonexistent"):
            return rel
    raise ErrorVideo(_("too many videos with the same name"))


def reserva(r):
    """Lo que hay que dejar libre en el reproductor: la reserva del perfil de music-sync, o 1 GB."""
    with contextlib.suppress(Exception):
        prof = core.perfil_en_disco(r)
        if prof is not None and prof.reserve_mb:
            return int(prof.reserve_mb) << 20
    return RESERVA_POR_DEFECTO


def estimado(v):
    """Bytes que ocupará en el reproductor: lo que ocupa si ya está convertido, o una cota por la duración."""
    with contextlib.suppress(OSError):
        return core.ocupa(ruta_cache(v)) or os.path.getsize(ruta_cache(v))
    return int(v["seg"] * BYTES_POR_SEGUNDO) + BYTES_FIJOS


def es_ipod_apple(r):
    """Un iPod con la base de datos de Apple (la que escribe music-sync): ahí los videos pueden ir también para el
    firmware de Apple."""
    return bool(r.get("ipod") and r.get("montaje")
                and os.path.isfile(os.path.join(r["montaje"], "iPod_Control", "iTunes", "iTunesDB")))


def modo_apple(r, c):
    """¿Los videos van a la base de datos de Apple (iPod_Control/Music, una sola copia que ven los dos firmwares) en
    vez de a CARPETA? Solo con la opción encendida y en un iPod con la base de Apple."""
    return bool(conf_videos(c)["video_apple"]) and es_ipod_apple(r)


def planear(r, elegidos, manifiesto=None, apple=False):
    """Qué cambiaría en el reproductor, sin cambiar nada:
    {"agregar": [video], "reemplazar": [video], "quitar": [(id, entrada)], "iguales": [id], "no_caben": [video],
     "libera": bytes, "necesita": bytes, "libre": bytes, "reserva": bytes, "apple": bool}.
    apple: dónde deben quedar (ver modo_apple); un video que está en el otro lugar se reemplaza (se mueve)."""
    montaje = r["montaje"]
    manifiesto = leer_manifiesto(montaje) if manifiesto is None else manifiesto
    quitar = [(i, e) for i, e in manifiesto.items() if i not in elegidos]
    agregar, reemplazar, iguales = [], [], []
    for i, v in elegidos.items():
        e = manifiesto.get(i)
        ruta = core.dentro(montaje, e["ruta"]) if e else None
        if e is None or not ruta or not os.path.isfile(ruta):
            agregar.append(v)
        elif e.get("clave") != clave(v) or bool(e.get("apple")) != apple:
            reemplazar.append(v)
        else:
            iguales.append(i)
    libera = sum(core.ocupa(core.dentro(montaje, e["ruta"]) or "") for _i, e in quitar)
    libera += sum(core.ocupa(core.dentro(montaje, manifiesto[v["id"]]["ruta"]) or "") for v in reemplazar)
    _t, _u, libre = core.system.space(montaje)
    res = reserva(r)
    presupuesto = libre + libera - res
    necesita, no_caben, entran_a, entran_r = 0, [], [], []
    for v in agregar + reemplazar:
        b = estimado(v)
        if necesita + b > presupuesto:
            no_caben.append(v)
            continue
        necesita += b
        (entran_r if v in reemplazar else entran_a).append(v)
    return {"agregar": entran_a, "reemplazar": entran_r, "quitar": quitar, "iguales": iguales,
            "no_caben": no_caben, "libera": libera, "necesita": necesita, "libre": libre, "reserva": res,
            "apple": apple}


def texto_plan(p):
    """El plan en una línea, para el registro y la vista previa (en el idioma de la interfaz)."""
    partes = [ngettext("{n} video to copy", "{n} videos to copy", len(p["agregar"])).format(n=len(p["agregar"])),
              ngettext("{n} to update", "{n} to update", len(p["reemplazar"])).format(n=len(p["reemplazar"])),
              ngettext("{n} to remove", "{n} to remove", len(p["quitar"])).format(n=len(p["quitar"])),
              ngettext("{n} already there", "{n} already there", len(p["iguales"])).format(n=len(p["iguales"]))]
    if p["no_caben"]:
        partes.append(ngettext("{n} doesn't fit", "{n} don't fit", len(p["no_caben"])).format(n=len(p["no_caben"])))
    return ", ".join(partes)


@contextlib.contextmanager
def candado(pid):
    """Una sola sincronización de videos por reproductor a la vez (la del ícono o la de la consola)."""
    os.makedirs(core.ESTADO_DIR, exist_ok=True)
    ruta = os.path.join(core.ESTADO_DIR, "videos-" + re.sub(r"[^A-Za-z0-9_.-]", "_", pid) + ".lock")
    with open(ruta, "a") as f:
        try:
            plataforma.bloquear(f, esperar=False)
        except BlockingIOError:
            raise OSError(_("the videos of this player are already being synced")) from None
        try:
            yield
        finally:
            plataforma.desbloquear(f)


def _mismo_reproductor(r):
    """El reproductor sigue montado donde estaba y es el mismo (su perfil de music-sync tiene el mismo id)."""
    if not r["montaje"] or not os.path.isdir(r["montaje"]):
        raise OSError(_("the player is no longer mounted"))
    core.perfil_en_disco(r)       # (OtroReproductor si en el montaje ahora hay otro)


def _copiar(origen, montaje, rel):
    """Copia a un temporal en la misma carpeta y lo renombra: en el reproductor nunca queda un video a medias con su
    nombre (el temporal no termina en .m4v, así ningún firmware lo indexa)."""
    destino = core.dentro(montaje, rel)
    if destino is None:
        raise ErrorVideo(_("bad path on the player: {path}").format(path=rel))
    os.makedirs(os.path.dirname(destino), exist_ok=True)
    tmp = destino + RESTO
    try:
        with open(origen, "rb") as fo, open(tmp, "wb") as fd:
            shutil.copyfileobj(fo, fd, 1 << 20)
            fd.flush()
            os.fsync(fd.fileno())
        core.reemplazar(tmp, destino)
    except BaseException:
        with contextlib.suppress(OSError):
            os.remove(tmp)
        raise
    return core.ocupa(destino)


def limpiar_restos(montaje):
    """Borra los temporales que dejó una copia cortada (solo los de Jellywheel: en sus carpetas y en las de música de
    Apple)."""
    carpetas = [c for c in (core.dentro(montaje, x) for x in (CARPETA, CARPETA_LISTAS, os.path.dirname(MANIFIESTO))) if c]
    with contextlib.suppress(OSError):
        musica = os.path.join(montaje, "iPod_Control", "Music")
        carpetas += [os.path.join(musica, n) for n in os.listdir(musica)]
    for carpeta in carpetas:
        with contextlib.suppress(OSError):
            for n in os.listdir(carpeta):
                if n.endswith(RESTO):
                    with contextlib.suppress(OSError):
                        os.remove(os.path.join(carpeta, n))


def _quitar_archivo(montaje, e):
    ruta = core.dentro(montaje, e["ruta"])
    if ruta and os.path.isfile(ruta):
        os.remove(ruta)


def carpetas_apple(montaje):
    """Cuántas carpetas F.. de música tiene el iPod (las que creó al formatearse; 50 si no se puede saber)."""
    with contextlib.suppress(OSError):
        n = sum(1 for d in os.listdir(os.path.join(montaje, "iPod_Control", "Music")) if re.fullmatch(r"F\d\d", d))
        if n:
            return n
    return 50


def _ruta_apple(montaje, usadas, carpetas):
    """Un nombre como los de iTunes: iPod_Control/Music/F12/KCDI.m4v."""
    for _i in range(10000):
        nombre = "".join(random.choice(string.ascii_uppercase) for _j in range(4))
        rel = f"iPod_Control/Music/F{random.randrange(carpetas):02d}/{nombre}{EXT}"
        if rel.lower() not in usadas and not os.path.exists(core.dentro(montaje, rel) or "/nonexistent"):
            usadas.add(rel.lower())
            return rel
    raise ErrorVideo(_("too many videos with the same name"))


def respaldar_itunesdb(r, guardar=5):
    """Copia de la base de datos de Apple del reproductor, antes de que Jellywheel la escriba, en la caché de este
    computador (se guardan las últimas). Devuelve la ruta."""
    origen = os.path.join(r["montaje"], "iPod_Control", "iTunes", "iTunesDB")
    carpeta = os.path.join(core.CACHE, "itunesdb", re.sub(r"[^A-Za-z0-9_.-]", "_", r["id"]))
    os.makedirs(carpeta, exist_ok=True)
    destino = os.path.join(carpeta, time.strftime("%Y-%m-%d_%H.%M.%S") + "-iTunesDB")
    shutil.copy2(origen, destino)
    for viejo in sorted(n for n in os.listdir(carpeta) if n.endswith("-iTunesDB"))[:-guardar]:
        with contextlib.suppress(OSError):
            os.remove(os.path.join(carpeta, viejo))
    return destino


def _meta_apple(v, archivo):
    """Lo que va en la base de Apple: título y artista por separado (el firmware muestra los dos), duración real."""
    info = _ffprobe(archivo)
    seg = float((info.get("format") or {}).get("duration") or v["seg"] or 0)
    tam = os.path.getsize(archivo)
    titulo = v["nombre"] if v["tipo"] == "MusicVideo" and v["artista"] else v["titulo"]
    return {"title": titulo or v["titulo"], "artist": v["artista"] or None, "albumartist": v["artista"] or None,
            "album": v["album"] or None, "year": int(v["anio"] or 0), "size": tam, "ms": int(seg * 1000),
            "kbps": int(tam * 8 / seg / 1000) if seg else 0, "hz": 44100, "kind": "m4v"}


def _cartel_de(archivo, carpeta):
    """El cartel incrustado en el video convertido, como JPEG suelto (para las imágenes del firmware de Apple), o
    None."""
    destino = os.path.join(carpeta, os.path.basename(archivo) + ".jpg")
    r = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", "-i", archivo, "-map", "0:v:1", "-c", "copy",
                        "-frames:v", "1", "-f", "image2", destino], capture_output=True, timeout=60,
                       **core.system.child_kwargs())
    return destino if r.returncode == 0 and os.path.getsize(destino) else None


def _aplicar_apple(r, quitar, agregar, manifiesto, log):
    """La parte de la base de datos de Apple, de una vez: los archivos nuevos ya copiados en agregar [(video, rel,
    archivo en la caché)], quitar [(id, entrada)]. Con el candado de music-sync tomado (no corre a la vez una
    sincronización de música), respalda la base, quita y agrega las pistas y la escribe. Si algo falla antes de
    escribirla, los archivos nuevos se borran (no quedan huérfanos) y el manifiesto queda como estaba."""
    montaje = r["montaje"]
    candado_ms = core.system.Lock(r["id"])
    trabajo = tempfile.mkdtemp(prefix="jellywheel-carteles-")
    db = None
    escrita = False
    try:
        if not candado_ms.acquire():
            raise ErrorVideo(_("music-sync is syncing this player: the videos for Apple's firmware go next time"))
        _mismo_reproductor(r)
        prof = core.perfil_en_disco(r)
        respaldo = respaldar_itunesdb(r)
        log(f"  iTunesDB backed up to {os.path.basename(respaldo)}")
        db = core.gpod.IpodDB(montaje, getattr(prof, "ipod_model", "") or None)
        for _i, e in quitar:
            tr = db.get(e["ruta"])
            if tr is not None and tr.is_video:     # (solo una pista de video: nunca una canción con esa ruta)
                db.remove(tr)
        for v, rel, archivo in agregar:
            tr = db.add_video(rel, _meta_apple(v, archivo))
            if db.artwork:
                cartel = _cartel_de(archivo, trabajo)
                if cartel:
                    db.set_cover(tr, cartel)
        _mismo_reproductor(r)
        db.write()
        escrita = True
    finally:
        if db is not None:
            db.close()
        candado_ms.release()
        shutil.rmtree(trabajo, ignore_errors=True)
        if not escrita:
            for _v, rel, _a in agregar:
                with contextlib.suppress(OSError):
                    _quitar_archivo(montaje, {"ruta": rel})
    for i, e in quitar:
        with contextlib.suppress(OSError):
            _quitar_archivo(montaje, e)
        if (manifiesto.get(i) or {}).get("ruta") == e["ruta"]:    # (no la entrada nueva si se movió a CARPETA)
            del manifiesto[i]
        log(f"  video removed (Apple): {e['ruta']}")
    for v, rel, _a in agregar:
        manifiesto[v["id"]] = {"ruta": rel, "clave": clave(v), "bytes": core.ocupa(core.dentro(montaje, rel) or ""),
                               "titulo": v["titulo"], "apple": True}
        log(f"  video copied (Apple): {rel} ({v['titulo']})")
    guardar_manifiesto(montaje, manifiesto)


def aplicar(r, plan, manifiesto, cfg=None, avance=None, log=None, detener=None):
    """Hace el plan. Primero convierte (a la caché, lo que tarda); después, en el reproductor: quita lo que sale,
    copia lo nuevo y, si hay videos para el firmware de Apple (plan["apple"]) o que salen de ahí, actualiza su base
    de datos de una vez. El manifiesto se guarda después de cada paso (si se corta, lo hecho queda anotado). Un
    video que no se puede convertir no se toca en el reproductor (si era un reemplazo, queda el anterior).
    Devuelve {"copiados", "quitados", "fallidos": [(titulo, error)], "no_caben"}."""
    montaje = r["montaje"]
    log = log or (lambda _t: None)
    manifiesto = dict(manifiesto)
    apple = bool(plan.get("apple"))
    hecho = {"copiados": 0, "quitados": 0, "fallidos": [], "no_caben": len(plan["no_caben"])}
    _mismo_reproductor(r)
    limpiar_restos(montaje)

    trabajos = plan["agregar"] + plan["reemplazar"]
    listos = []                                     # [(video, archivo en la caché)]
    for n, v in enumerate(trabajos):
        if detener and detener():
            break
        def paso(fr, n=n, v=v):
            if avance:
                avance(n, len(trabajos), v["titulo"], fr)
        try:
            paso(0.0)
            listos.append((v, convertir(v, cfg, avance=lambda fr: paso(fr * 0.9), detener=detener)))
        except (ErrorVideo, OSError, subprocess.SubprocessError, ValueError) as e:
            hecho["fallidos"].append((v["titulo"], str(e)))
            log(f"  video failed: {v['titulo']}: {e}")

    # Lo que sale del reproductor: lo que ya no está elegido, y lo anterior de lo que se reemplaza (solo si lo nuevo
    # quedó convertido)
    salen = list(plan["quitar"]) + [(v["id"], manifiesto[v["id"]]) for v, _a in listos if v["id"] in manifiesto]
    salen_apple = [(i, e) for i, e in salen if e.get("apple")]
    for i, e in salen:
        if e.get("apple"):
            continue
        _mismo_reproductor(r)
        _quitar_archivo(montaje, e)
        manifiesto.pop(i, None)
        guardar_manifiesto(montaje, manifiesto)
        log(f"  video removed: {e['ruta']}")
    hecho["quitados"] = sum(1 for _i, e in plan["quitar"] if not e.get("apple"))

    ocupadas = {e["ruta"].lower() for e in manifiesto.values()} - {e["ruta"].lower() for _i, e in salen_apple}
    nuevos_apple = []
    for n, (v, origen) in enumerate(listos):
        if detener and detener():
            break
        try:
            _mismo_reproductor(r)
            if apple:
                rel = _ruta_apple(montaje, ocupadas, carpetas_apple(montaje))
            else:
                rel = _ruta_libre(montaje, v["titulo"], ocupadas)
                ocupadas.add(rel.lower())
            tam = _copiar(origen, montaje, rel)
            if apple:
                nuevos_apple.append((v, rel, origen))
            else:
                manifiesto[v["id"]] = {"ruta": rel, "clave": clave(v), "bytes": tam, "titulo": v["titulo"]}
                guardar_manifiesto(montaje, manifiesto)
                log(f"  video copied: {rel}")
            hecho["copiados"] += 1
            if avance:
                avance(n, len(listos), v["titulo"], 1.0)
        except (ErrorVideo, OSError) as e:
            if isinstance(e, core.OtroReproductor) or not os.path.isdir(montaje):
                raise
            hecho["fallidos"].append((v["titulo"], str(e)))
            log(f"  video failed: {v['titulo']}: {e}")

    if salen_apple or nuevos_apple:
        try:
            _aplicar_apple(r, salen_apple, nuevos_apple, manifiesto, log)
            hecho["quitados"] += sum(1 for _i, e in plan["quitar"] if e.get("apple"))
        except Exception as e:  # noqa: BLE001 — la música y los videos de la carpeta ya quedaron bien
            if isinstance(e, core.OtroReproductor):
                raise
            hecho["copiados"] -= len(nuevos_apple)
            hecho["fallidos"].append((_("Apple's database"), str(e)))
            # (lo que tenía que salir de la base sigue ahí: si su entrada se reemplazó por la de CARPETA, se anota
            # aparte, con una clave que nunca se elige, para quitarlo la próxima vez)
            for i, e2 in salen_apple:
                if (manifiesto.get(i) or {}).get("ruta") != e2["ruta"]:
                    manifiesto[f"{i}@{e2['ruta']}"] = e2
            guardar_manifiesto(montaje, manifiesto)
            log(f"  videos for Apple's firmware not saved: {e}")
    core.system.flush_to_disk()
    return hecho


# ------------------------------------------------------------------ listas de video

def leer_listas(montaje):
    """{id de la lista: {"ruta": relativa, "huellas": [...]}} de las que escribió Jellywheel. Una ruta fuera de
    CARPETA_LISTAS no cuenta."""
    try:
        with open(os.path.join(montaje, MANIFIESTO_LISTAS), encoding="utf-8") as f:
            d = json.load(f)
        listas = d.get("listas") if isinstance(d, dict) else None
        return {k: e for k, e in (listas or {}).items()
                if isinstance(e, dict) and isinstance(e.get("huellas"), list)
                and re.fullmatch(re.escape(CARPETA_LISTAS) + r"/[^/\\]+\.m3u8", str(e.get("ruta")))}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, AttributeError) as e:
        raise OSError(_("Jellywheel's list of videos on the player can't be read ({error}); nothing was changed")
                      .format(error=e)) from None


def _huella(contenido):
    return hashlib.sha256(contenido).hexdigest()[:16]


def _texto_lista(montaje, videos_lista, manifiesto):
    """El .m3u8 de una lista, en su orden y con lo que de verdad está en el reproductor (b"" si no hay nada)."""
    lineas = []
    for v in videos_lista:
        e = manifiesto.get(v["id"])
        ruta = core.dentro(montaje, e["ruta"]) if e else None
        if ruta and os.path.isfile(ruta):
            titulo = " ".join(v["titulo"].split())            # (un salto de línea partiría la entrada)
            lineas += [f"#EXTINF:{int(v['seg'])},{titulo}", "/" + e["ruta"]]
    return ("\n".join(["#EXTM3U", *lineas]) + "\n").encode("utf-8") if lineas else b""


def escribir_listas(r, c, datos, log=None):
    """Deja en CARPETA_LISTAS una lista por cada lista de video elegida, con lo que quedó copiado, y quita las que
    escribió Jellywheel y ya no van. Una lista que Jellywheel no escribió, o que alguien cambió después (su huella no
    es la anotada), nunca se toca: si el nombre está ocupado, la nueva lleva un número."""
    montaje = r["montaje"]
    log = log or (lambda _t: None)
    _mismo_reproductor(r)
    mias = leer_listas(montaje)
    manifiesto = leer_manifiesto(montaje)
    elegidas = set(conf_videos(c)["video_listas"]) if activo(c) else set()
    textos = {l["id"]: (l["nombre"], _texto_lista(montaje, l["videos"], manifiesto))
              for l in datos["listas"] if l["id"] in elegidas}
    quedan = {}

    def anotar():
        _guardar_json(montaje, MANIFIESTO_LISTAS, {"version": 1, "listas": quedan})

    # Primero salen las que no van o cambiaron de nombre: así, dos que se intercambian el nombre no se estorban
    for i, e in mias.items():
        nombre, texto = textos.get(i, ("", b""))
        ruta = core.dentro(montaje, e["ruta"])
        if ruta is None:
            continue
        try:
            with open(ruta, "rb") as f:
                ajena = _huella(f.read()) not in e["huellas"]
        except FileNotFoundError:
            continue
        if ajena:
            log(f"  video playlist changed by hand, left alone: {e['ruta']}")
        elif texto and re.fullmatch(re.escape(nombre_archivo(nombre)) + r"( \(\d+\))?\.m3u8",
                                    os.path.basename(e["ruta"])):
            quedan[i] = e
        else:
            os.remove(ruta)
            log(f"  video playlist removed: {e['ruta']}")
    if quedan != mias:
        anotar()
    for i, (nombre, texto) in textos.items():
        if not texto:
            continue
        e, huella = quedan.get(i), _huella(texto)
        if e is None:
            ocupadas = {x["ruta"].lower() for x in quedan.values()}
            base = nombre_archivo(nombre)
            for n in range(1, 1000):
                rel = f"{CARPETA_LISTAS}/{base}{'' if n == 1 else f' ({n})'}.m3u8"
                if rel.lower() not in ocupadas and not os.path.lexists(core.dentro(montaje, rel) or montaje):
                    break
            else:
                raise ErrorVideo(_("too many videos with the same name"))
            antes = None
        else:
            rel = e["ruta"]
            with open(core.dentro(montaje, rel), "rb") as f:
                antes = _huella(f.read())
            if antes == huella:
                continue                                      # (igual: no se escribe en el disco del reproductor)
        ruta = core.dentro(montaje, rel)
        if ruta is None:
            raise ErrorVideo(_("bad path on the player: {path}").format(path=rel))
        # Se anota antes de escribirla, con la huella de lo que hay y la de lo que va: si se corta entre las dos, la
        # que esté sigue siendo de Jellywheel
        quedan[i] = {"ruta": rel, "huellas": [huella, *([antes] if antes else [])]}
        anotar()
        _escribir(ruta, texto)
        log(f"  video playlist written: {rel}")
    if not quedan:
        with contextlib.suppress(OSError):
            os.rmdir(os.path.join(montaje, CARPETA_LISTAS))   # (solo si quedó vacía)


def sincronizar(r, c, avance=None, log=None, detener=None, solo_plan=False):
    """La sincronización de videos de un reproductor ya montado, después de la de music-sync. Devuelve
    (plan, hecho); con solo_plan, (plan, None) sin cambiar nada. ErrorVideo/OSError si no se puede ni empezar."""
    log = log or (lambda _t: None)
    if not r.get("montaje"):
        raise OSError(_("the player isn't mounted"))
    with candado(r["id"]):
        cfg = None
        datos = None
        try:
            cfg, _uid = _conexion()
            datos = datos_jellyfin()
        except Exception as e:  # noqa: BLE001
            raise ErrorVideo(_("couldn't read Jellyfin: {error}").format(error=e)) from None
        faltan = listas_faltantes(c, datos)
        if faltan:
            raise ErrorVideo(ngettext(
                "{n} of the chosen video playlists no longer exists in Jellyfin ({names}): nothing was changed in "
                "the videos",
                "{n} of the chosen video playlists no longer exist in Jellyfin ({names}): nothing was changed in "
                "the videos", len(faltan)).format(n=len(faltan), names=core.nombrar_faltantes(c, faltan)))
        elegidos = seleccion(c, datos)
        manifiesto = leer_manifiesto(r["montaje"])
        plan = planear(r, elegidos, manifiesto, apple=modo_apple(r, c))
        log(f"videos: {len(plan['agregar'])} to copy, {len(plan['reemplazar'])} to update, {len(plan['quitar'])} to "
            f"remove, {len(plan['iguales'])} already there, {len(plan['no_caben'])} don't fit")   # (el registro va en inglés)
        if solo_plan:
            return plan, None
        hecho = aplicar(r, plan, manifiesto, cfg, avance=avance, log=log, detener=detener)
        try:
            escribir_listas(r, c, datos, log)
            core.system.flush_to_disk()
        except core.OtroReproductor:
            raise
        except (ErrorVideo, OSError) as e:                    # (los videos ya quedaron bien)
            hecho["fallidos"].append((_("Video playlists"), str(e)))
            log(f"  video playlists not saved: {e}")
        conservar = [ruta_cache(v) for v in elegidos.values()]
        borrados = limpiar_cache(conservar)
        if borrados:
            log(f"  video cache: {borrados} old conversions removed")
        return plan, hecho


# ------------------------------------------------------------------ consola

def _buscar_reproductor(texto):
    for r in core.reproductores():
        if texto in (r["id"], r["nombre"]):
            return r
    raise SystemExit(_("no player called {name}").format(name=texto))


def main(argv=None):
    """python3 -m jellywheel.videos preview|sync REPRODUCTOR: lo mismo que hace el ícono después de music-sync."""
    import argparse
    import sys
    ap = argparse.ArgumentParser(prog="python3 -m jellywheel.videos",
                                 description=_("Music videos from Jellyfin on a player (after music-sync)."))
    ap.add_argument("accion", choices=("preview", "sync"))
    ap.add_argument("reproductor", help=_("the player's name or id"))
    a = ap.parse_args(argv)
    r = _buscar_reproductor(a.reproductor)
    if not r["conectado"]:
        raise SystemExit(_("{player} isn't connected").format(player=r["nombre"]))
    if not r["montaje"]:
        r = {**r, "montaje": core.montar(r) or ""}
    c = core.conf_de(core.cargar_conf(estricto=True), r["id"])
    if not activo(c):
        print(_("No videos are chosen for {player}.").format(player=r["nombre"]))
        return 0
    log = lambda t: core.registrar(f"{r['nombre']}: {t}")  # noqa: E731
    plan, hecho = sincronizar(r, c, log=log, solo_plan=a.accion == "preview",
                              avance=lambda n, total, titulo, fr: print(f"\r[{n + 1}/{total}] {titulo[:50]} "
                                                                        f"{fr * 100:3.0f}%", end="", flush=True))
    print("\r" + texto_plan(plan) + " " * 20)
    for v in plan["agregar"]:
        print("  + " + v["titulo"])
    for v in plan["reemplazar"]:
        print("  ~ " + v["titulo"])
    for _i, e in plan["quitar"]:
        print("  - " + e["ruta"])
    for v in plan["no_caben"]:
        print("  ! " + v["titulo"])
    if hecho:
        print()
        print(_("{copied} copied, {removed} removed, {failed} failed").format(
            copied=hecho["copiados"], removed=hecho["quitados"], failed=len(hecho["fallidos"])))
        for t, e in hecho["fallidos"]:
            print(f"  ✗ {t}: {e}", file=sys.stderr)
    return 1 if hecho and hecho["fallidos"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
