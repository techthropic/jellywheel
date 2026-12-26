# SPDX-FileCopyrightText: 2026 Techthropic
# SPDX-License-Identifier: GPL-3.0-or-later
"""«jellywheel selftest CARPETA»: comprueba una instalación sin tocar ningún reproductor. En CARPETA (nueva o vacía) hace
tres canciones con ffmpeg, las sincroniza con un iPod de mentira y con una carpeta, y revisa lo que quedó. La usa
packaging/smoke.py con cada versión empaquetada. Escribe en inglés, como el registro."""
import os
import subprocess

from . import core

CANCIONES = (("Artist A/First/01 - One.mp3", ["-b:a", "128k"]), ("Artist A/First/02 - Two.flac", []),
             ("Artist B/Año/01 - Canción.m4a", ["-c:a", "aac"]))


def _ffmpeg(*args):
    r = subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", *args], stdin=subprocess.DEVNULL,
                       capture_output=True, check=False, **({"creationflags": 0x08000000} if os.name == "nt" else {}))
    if r.returncode:
        raise RuntimeError("ffmpeg: " + r.stderr.decode("utf-8", "replace").strip()[-400:])


def _biblioteca(base):
    portada = os.path.join(base, "cover.jpg")
    _ffmpeg("-f", "lavfi", "-i", "testsrc2=size=600x600", "-frames:v", "1", "-update", "1", portada)
    for i, (rel, opciones) in enumerate(CANCIONES):
        ruta = os.path.join(base, "library", *rel.split("/"))
        os.makedirs(os.path.dirname(ruta), exist_ok=True)
        artista, disco, titulo = rel.split("/")
        _ffmpeg("-f", "lavfi", "-i", f"sine=frequency={440 + 110 * i}:duration=2", *opciones,
                "-metadata", "title=" + titulo[5:].rpartition(".")[0], "-metadata", "artist=" + artista,
                "-metadata", "album=" + disco, "-metadata", f"track={i + 1}", ruta)
        with open(portada, "rb") as f, open(os.path.join(os.path.dirname(ruta), "cover.jpg"), "wb") as g:
            g.write(f.read())
    return os.path.join(base, "library")


def _sincronizar(biblioteca, destino, tipo):
    from musicsync import library, run
    os.makedirs(destino)
    prof = core.profiles.new_profile("Self-test", "ipod" if tipo == "ipod" else "plain")
    prof.scope, prof.playlists, prof.favourites, prof.reserve_mb = "all", False, False, 0
    if tipo == "ipod":
        prof.ipod_model = "MA146"
    core.profiles.save(destino, prof)
    eventos = []
    core.engine.configure(core.profiles.load(destino), destino, library.Folder(biblioteca), None)
    codigo = run.sync("sync", eventos.append)
    malos = [e.get("message") for e in eventos if e["event"] == "error"]
    malos += [f"{f.get('file')}: {f.get('error')}" for e in eventos if e["event"] == "summary" for f in e["failed"]]
    if codigo or malos:
        raise RuntimeError(f"the sync ended with {codigo}: {malos}")


def _revisar_ipod(destino):
    db = core.gpod.IpodDB(destino, "MA146", create=False)
    try:
        pistas = list(db.tracks())
        rutas = [os.path.join(destino, *t.path.split("/")) for t in pistas]
    finally:
        db.close()
    if len(rutas) != len(CANCIONES) or not all(os.path.getsize(r) > 1000 for r in rutas):
        raise RuntimeError(f"the iPod's database has {len(rutas)} songs: {rutas}")
    arte = os.path.join(destino, "iPod_Control", "Artwork", "ArtworkDB")
    imagenes = [os.path.getsize(os.path.join(os.path.dirname(arte), n)) for n in os.listdir(os.path.dirname(arte))
                if n.endswith(".ithmb")] if os.path.exists(arte) else []
    if len(imagenes) != 2 or min(imagenes) < 100 * 100 * 2:      # (las de 100×100 y 200×200 de un iPod Video)
        raise RuntimeError(f"the iPod got no cover art: {imagenes}")


def main(args):
    if len(args) != 1 or (os.path.isdir(args[0]) and os.listdir(args[0])):
        print("usage: jellywheel selftest NEW_FOLDER")
        return 2
    base = os.path.abspath(args[0])
    os.makedirs(base, exist_ok=True)
    try:
        problema = core.problema_music_sync()
        if problema:
            raise RuntimeError(problema)
        print("iPod library:", core.gpod.BACKEND)
        biblioteca = _biblioteca(base)
        print("made three songs")
        _sincronizar(biblioteca, os.path.join(base, "ipod"), "ipod")
        _revisar_ipod(os.path.join(base, "ipod"))
        print("synced an iPod's folder")
        _sincronizar(biblioteca, os.path.join(base, "player"), "plain")
        print("synced a plain folder")
        core.diagnostico()
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        print("FAILED:", e)
        return 1
    print("OK")
    return 0
