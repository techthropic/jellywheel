# SPDX-FileCopyrightText: 2026 Techthropic
# SPDX-License-Identifier: GPL-3.0-or-later
"""Lo que sirve en todos los sistemas: cómo se vuelve a llamar Jellywheel a sí mismo (desde el código o empaquetado con
PyInstaller), el entorno de esos procesos, y leer y reemplazar un archivo que otro proceso también usa."""
import os
import random
import sys
import time

WINDOWS = sys.platform == "win32"
EMPAQUETADO = bool(getattr(sys, "frozen", False))
# La carpeta de Jellywheel: la de install.sh o, empaquetado, donde PyInstaller deja los datos (sys._MEIPASS)
RAIZ = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
VENDOR = os.path.join(RAIZ, "vendor", "music-sync")
MODULOS = {"tray": "jellywheel.tray", "window": "jellywheel.window"}


def interprete(con_consola=True):
    """El Python de los procesos que se abren. En Windows, python.exe abre una consola: para lo que no la necesita
    está pythonw.exe, al lado."""
    if WINDOWS and not con_consola:
        sin = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
        if os.path.exists(sin):
            return sin
    return sys.executable


def comando_propio(que, *args):
    """La línea para correr una parte de Jellywheel en otro proceso: «tray», «window» o «musicsync». Empaquetado no hay
    un Python al que decirle -m: el ejecutable recibe el nombre como subcomando (__main__.py)."""
    if EMPAQUETADO:
        return [sys.executable, que, *args]
    if que == "musicsync":
        return [sys.executable, "-m", "musicsync", *args]
    return [interprete(con_consola=False), "-m", MODULOS[que], *args]


def entorno(independiente=False):
    """El entorno de esos procesos. independiente: va a vivir más que este (el ícono que enciende la ventana);
    PyInstaller necesita saberlo (PYINSTALLER_RESET_ENVIRONMENT, desde la 6.9)."""
    e = dict(os.environ)
    if EMPAQUETADO:
        if independiente:
            e["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    else:
        e["PYTHONPATH"] = RAIZ + os.pathsep + e.get("PYTHONPATH", "")
    return e


def preparar_ruta(extra=()):
    """Agrega al PATH la carpeta bin/ del paquete (ffmpeg, ffprobe), por delante, y las carpetas extra que existan,
    por detrás. Se puede llamar varias veces."""
    actual = [p for p in os.environ.get("PATH", "").split(os.pathsep) if p]
    propia = os.path.join(RAIZ, "bin")
    delante = [propia] if EMPAQUETADO and os.path.isdir(propia) and propia not in actual else []
    detras = [p for p in extra if os.path.isdir(p) and p not in actual]
    if delante or detras:
        os.environ["PATH"] = os.pathsep.join(delante + actual + detras)


INSISTIR = 3


def _insistir(hacer):
    """En Windows, abrir un archivo mientras otro proceso lo reemplaza, o reemplazarlo mientras otro lo lee, da
    PermissionError (medido en Windows 11): dura un instante, así que se reintenta seguido, con tope de INSISTIR s."""
    hasta = time.monotonic() + INSISTIR
    while WINDOWS and time.monotonic() < hasta:
        try:
            return hacer()
        except PermissionError:
            time.sleep(random.uniform(0.001, 0.03))
    return hacer()


def reemplazar(origen, destino):
    """os.replace, para un archivo que otro proceso puede estar leyendo."""
    return _insistir(lambda: os.replace(origen, destino))


def leer_texto(ruta):
    """El contenido (UTF-8) de un archivo que otro proceso puede estar reemplazando."""
    def leer():
        with open(ruta, encoding="utf-8") as f:
            return f.read()
    return _insistir(leer)


def leer_pid(ruta):
    try:
        return int(leer_texto(ruta).strip())
    except (OSError, ValueError):
        return None


def candado_tomado(ruta, bloquear, desbloquear):
    """Si otro proceso tiene el candado de ruta (el sistema lo suelta cuando ese proceso muere, como sea)."""
    try:
        with open(ruta, "a") as f:
            try:
                bloquear(f, esperar=False)
            except BlockingIOError:
                return True
            desbloquear(f)
    except OSError:
        pass
    return False


def esperar_a_que_salga(viva, segundos=20):
    """Espera a que viva() deje de ser cierto. True si pasó."""
    fin = time.monotonic() + segundos
    while time.monotonic() < fin:
        if not viva():
            return True
        time.sleep(0.2)
    return not viva()
