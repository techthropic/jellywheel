# SPDX-FileCopyrightText: 2026 Techthropic
# SPDX-License-Identifier: GPL-3.0-or-later
"""Windows, por ctypes y winreg (sin dependencias). Ver plataforma/__init__.py. Las bibliotecas se cargan dentro de las
funciones: así este archivo se importa en cualquier sistema y las pruebas pueden poner otras en su lugar.

El Python de MSYS2 usa «/» en os.path (os.sep incluido): lo que va al registro o a una API se pasa por _barras."""
import ctypes
import os
import re
import subprocess
import threading
import time

from . import comun
from .comun import leer_pid

__all__ = ["NOMBRE", "BETA", "carpetas", "bloquear", "desbloquear", "pid_vivo", "bandeja_viva", "arrancar_bandeja",
           "reiniciar_bandeja", "ELIGE_INICIO", "inicio_con_sesion", "poner_inicio_con_sesion", "abrir", "avisar",
           "impedir_suspension", "opciones_proceso", "fuera_del_servicio", "expulsar", "reemplazar_proceso",
           "nombre_de_archivo", "tamano_bloque", "idiomas"]

NOMBRE = "windows"
BETA = True
ELIGE_INICIO = True
CLAVE_RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
# Lo que el usuario apaga en el Administrador de tareas queda aquí, sin tocar la clave Run
CLAVE_APROBADOS = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"
VALOR_RUN = "Jellywheel"

CREATE_NO_WINDOW = 0x08000000
DETACHED_PROCESS = 0x00000008
CREATE_NEW_PROCESS_GROUP = 0x00000200
ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001
SYNCHRONIZE = 0x00100000
WAIT_TIMEOUT = 0x102
ERROR_ACCESS_DENIED = 5
BYTE_CANDADO = 1 << 30        # (pasado el final: un byte bloqueado en Windows tampoco lo puede leer nadie más)


def _k32():
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.restype = ctypes.c_void_p
    k.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
    k.WaitForSingleObject.restype = ctypes.c_uint32
    k.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    k.CloseHandle.argtypes = [ctypes.c_void_p]
    k.SetThreadExecutionState.restype = ctypes.c_uint32
    k.SetThreadExecutionState.argtypes = [ctypes.c_uint32]
    return k


def _barras(ruta):
    return ruta.replace("/", "\\")


def carpetas(app):
    # (normpath: el Python de MSYS2 une con «/» y las variables vienen con «\»; así queda una sola clase de barra)
    config = os.path.normpath(os.environ.get("APPDATA") or os.path.expanduser("~\\AppData\\Roaming"))
    local = os.path.join(os.path.normpath(os.environ.get("LOCALAPPDATA") or
                                          os.path.expanduser("~\\AppData\\Local")), app)
    return {"config": os.path.join(config, app), "estado": os.path.join(local, "state"),
            "datos": os.path.join(local, "data"), "cache": os.path.join(local, "cache")}


def bloquear(f, esperar=True):
    import msvcrt
    while True:
        os.lseek(f.fileno(), BYTE_CANDADO, os.SEEK_SET)
        try:
            return msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            # (LK_LOCK se rinde a los 10 s; el candado de la configuración espera lo que haga falta)
            if not esperar:
                raise BlockingIOError("locked by another process") from None
            time.sleep(0.05)


def desbloquear(f):
    import msvcrt
    os.lseek(f.fileno(), BYTE_CANDADO, os.SEEK_SET)
    msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)


def pid_vivo(pid):
    """Nunca os.kill(pid, 0): en Windows 0 es CTRL_C_EVENT y se lo manda de verdad."""
    k = _k32()
    h = k.OpenProcess(SYNCHRONIZE, False, pid)
    if not h:
        return ctypes.get_last_error() == ERROR_ACCESS_DENIED
    try:
        return k.WaitForSingleObject(h, 0) == WAIT_TIMEOUT
    finally:
        k.CloseHandle(h)


def bandeja_viva(ruta_pid):
    """El ícono tiene tomado un candado mientras vive (sincro.una_sola_vez): así no importa si Windows reusó su PID."""
    return leer_pid(ruta_pid) if comun.candado_tomado(ruta_pid + ".lock", bloquear, desbloquear) else None


def _abrir_suelto(cmd):
    """Un proceso que sigue vivo cuando este termina, sin consola."""
    return subprocess.Popen(cmd, env=comun.entorno(independiente=True), stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True,
                            creationflags=DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP)


def arrancar_bandeja():
    try:
        _abrir_suelto(comun.comando_propio("tray"))
        return True
    except OSError:
        return False


def reiniciar_bandeja(ruta_pid, pedir_salir):
    pedir_salir()
    if comun.esperar_a_que_salga(lambda: bandeja_viva(ruta_pid)):
        arrancar_bandeja()


def _linea_inicio():
    # (al iniciar sesión no hay PYTHONPATH: sin empaquetar, la carpeta va en -c)
    if comun.EMPAQUETADO:
        cmd = comun.comando_propio("tray")
        return subprocess.list2cmdline([_barras(cmd[0]), *cmd[1:]])
    codigo = f"import sys; sys.path.insert(0, {comun.RAIZ!r}); from jellywheel.tray import main; main()"
    return subprocess.list2cmdline([_barras(comun.interprete(con_consola=False)), "-c", codigo])


def inicio_con_sesion():
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, CLAVE_RUN) as k:
            winreg.QueryValueEx(k, VALOR_RUN)
    except OSError:
        return False
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, CLAVE_APROBADOS) as k:
            marca, _tipo = winreg.QueryValueEx(k, VALOR_RUN)
        return not (marca and marca[0] & 1)      # (primer byte impar: apagado en el Administrador de tareas)
    except (OSError, TypeError, IndexError):
        return True


def poner_inicio_con_sesion(si):
    import winreg

    def borrar(clave):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, clave, 0, winreg.KEY_SET_VALUE) as k:
                winreg.DeleteValue(k, VALOR_RUN)
        except FileNotFoundError:
            pass
    if si:
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, CLAVE_RUN, 0, winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, VALOR_RUN, 0, winreg.REG_SZ, _linea_inicio())
    else:
        borrar(CLAVE_RUN)
    borrar(CLAVE_APROBADOS)


def abrir(que):
    os.startfile(que if "://" in que else _barras(que))


def avisar(titulo, texto):
    """Sin ícono de bandeja no hay notificación: un cuadro de mensaje (solo para lo que impide arrancar)."""
    ctypes.WinDLL("user32").MessageBoxW(None, ctypes.c_wchar_p(texto), ctypes.c_wchar_p(titulo), 0x30)


def impedir_suspension(_motivo):
    """SetThreadExecutionState vale para el hilo que lo llama: lo pide y lo suelta un hilo propio, que espera en medio."""
    k = _k32()
    soltar, listo, bien = threading.Event(), threading.Event(), []

    def sostener():
        bien.append(k.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED) != 0)
        listo.set()
        soltar.wait()
        k.SetThreadExecutionState(ES_CONTINUOUS)
    threading.Thread(target=sostener, daemon=True).start()
    listo.wait(5)
    if not bien or not bien[0]:
        soltar.set()
        raise OSError("SetThreadExecutionState failed")
    return soltar.set


def opciones_proceso():
    return {"encoding": "utf-8", "errors": "replace", "creationflags": CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP}


def fuera_del_servicio(cmd):
    return cmd


def expulsar(system, vol):
    return system.eject(vol)


def reemplazar_proceso(cmd, _entorno):
    """(execve en Windows abre otro proceso y termina este, pero lo deja en la consola de este)"""
    _abrir_suelto(cmd)
    os._exit(0)


# Nombres que en Windows son dispositivos, con cualquier extensión: escribir en NUL.m4v no deja ningún archivo
_RESERVADOS = re.compile(r"(?i)^(con|prn|aux|nul|conin\$|conout\$|com[0-9¹²³]|lpt[0-9¹²³])\s*(\.|$)")


def nombre_de_archivo(nombre):
    return "_" + nombre if _RESERVADOS.match(nombre) else nombre


def tamano_bloque(ruta):
    from musicsync import winapi
    try:
        return winapi.cluster_size(os.path.splitdrive(os.path.abspath(ruta))[0]) or 4096
    except (OSError, AttributeError):
        return 4096


def idiomas():
    """[«es_CO», …]: el idioma en que el usuario ve Windows."""
    import locale
    try:
        nombre = locale.windows_locale.get(ctypes.WinDLL("kernel32").GetUserDefaultUILanguage() & 0xFFFF)
    except (OSError, AttributeError):
        return []
    return [nombre] if nombre else []


comun.preparar_ruta()
