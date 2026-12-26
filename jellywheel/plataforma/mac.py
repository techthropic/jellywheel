# SPDX-FileCopyrightText: 2026 Techthropic
# SPDX-License-Identifier: GPL-3.0-or-later
"""macOS, con los programas que trae el sistema (open, osascript, caffeinate) y un LaunchAgent para arrancar con la
sesión. Ver plataforma/__init__.py."""
import os
import plistlib
import subprocess

from . import comun
from .comun import leer_pid
from .linux import bloquear, desbloquear, nombre_de_archivo, pid_vivo, reemplazar_proceso, tamano_bloque

__all__ = ["NOMBRE", "BETA", "carpetas", "bloquear", "desbloquear", "pid_vivo", "bandeja_viva", "arrancar_bandeja",
           "reiniciar_bandeja", "ELIGE_INICIO", "inicio_con_sesion", "poner_inicio_con_sesion", "abrir", "avisar",
           "impedir_suspension", "opciones_proceso", "fuera_del_servicio", "expulsar", "reemplazar_proceso",
           "nombre_de_archivo", "tamano_bloque", "idiomas"]

NOMBRE = "mac"
BETA = True
ELIGE_INICIO = True
ETIQUETA = "io.github.techthropic.Jellywheel.tray"


def carpetas(app):
    soporte = os.path.join(os.path.expanduser("~/Library/Application Support"), app)
    return {"config": soporte, "estado": os.path.join(soporte, "state"), "datos": os.path.join(soporte, "data"),
            "cache": os.path.join(os.path.expanduser("~/Library/Caches"), app)}


def bandeja_viva(ruta_pid):
    """El ícono tiene tomado un candado mientras vive (sincro.una_sola_vez): aquí no hay /proc para saber qué es un PID."""
    return leer_pid(ruta_pid) if comun.candado_tomado(ruta_pid + ".lock", bloquear, desbloquear) else None


def arrancar_bandeja():
    try:
        subprocess.Popen(comun.comando_propio("tray"), env=comun.entorno(independiente=True), stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        return True
    except OSError:
        return False


def reiniciar_bandeja(ruta_pid, pedir_salir):
    pedir_salir()
    if comun.esperar_a_que_salga(lambda: bandeja_viva(ruta_pid)):
        arrancar_bandeja()


def _agente():
    return os.path.join(os.path.expanduser("~/Library/LaunchAgents"), ETIQUETA + ".plist")


def inicio_con_sesion():
    return os.path.exists(_agente())


def poner_inicio_con_sesion(si):
    """El LaunchAgent se escribe o se borra, sin cargarlo ni descargarlo: launchd lo lee al iniciar sesión, y el ícono que
    ya está corriendo sigue como está."""
    ruta = _agente()
    if not si:
        try:
            os.remove(ruta)
        except FileNotFoundError:
            pass
        return
    d = {"Label": ETIQUETA, "ProgramArguments": comun.comando_propio("tray"), "RunAtLoad": True,
         "ProcessType": "Interactive", "LimitLoadToSessionType": "Aqua",
         # (al cerrar la sesión, lo que launchd espera antes de matarlo: guardar la base de un iPod puede tardar)
         "ExitTimeOut": 900}
    if not comun.EMPAQUETADO:
        d["EnvironmentVariables"] = {"PYTHONPATH": comun.RAIZ}
    os.makedirs(os.path.dirname(ruta), exist_ok=True)
    tmp = ruta + ".tmp"
    with open(tmp, "wb") as f:
        plistlib.dump(d, f)
    os.replace(tmp, ruta)


def abrir(que):
    subprocess.Popen(["/usr/bin/open", que])


def avisar(titulo, texto):
    # (el texto va como argumento, no dentro del guion: unas comillas en el nombre de una canción no lo rompen)
    subprocess.Popen(["/usr/bin/osascript", "-e", "on run argv", "-e",
                      "display notification (item 2 of argv) with title (item 1 of argv)", "-e", "end run",
                      titulo, texto], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def impedir_suspension(_motivo):
    """caffeinate -i: que no se suspenda solo por inactividad; -s: tampoco enchufado; -w: se acaba si el ícono muere.
    Cerrar la tapa lo suspende igual."""
    p = subprocess.Popen(["/usr/bin/caffeinate", "-i", "-s", "-w", str(os.getpid())])

    def soltar():
        p.terminate()
        p.wait()
    return soltar


def opciones_proceso():
    # (sesión propia: un Ctrl+C en la terminal del ícono no le llega a music-sync, que se detiene por su tubería)
    return {"encoding": "utf-8", "errors": "replace", "start_new_session": True}


def fuera_del_servicio(cmd):
    return cmd


def expulsar(system, vol):
    return system.eject(vol)


def idiomas():
    """[«es_CO», «en_US»…]: los idiomas de Ajustes del sistema, en su orden."""
    try:
        r = subprocess.run(["/usr/bin/defaults", "export", "-g", "-"], stdin=subprocess.DEVNULL, capture_output=True,
                           timeout=10, check=False)
        return [str(x).replace("-", "_") for x in plistlib.loads(r.stdout).get("AppleLanguages") or []]
    except Exception:  # noqa: BLE001 — (sin saberlo, queda en inglés)
        return []


# (una app abierta desde el Finder no recibe el PATH de la terminal: ahí están ffmpeg y ffprobe de Homebrew)
comun.preparar_ruta(("/opt/homebrew/bin", "/usr/local/bin"))
