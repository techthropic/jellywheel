# SPDX-FileCopyrightText: 2026 Techthropic
# SPDX-License-Identifier: GPL-3.0-or-later
"""Linux: systemd (el ícono es un servicio de usuario), logind, UDisks y las carpetas XDG. Ver plataforma/__init__.py."""
import os
import shutil
import subprocess
import sys

from .comun import leer_pid

__all__ = ["NOMBRE", "BETA", "carpetas", "bloquear", "desbloquear", "pid_vivo", "bandeja_viva", "arrancar_bandeja",
           "reiniciar_bandeja", "ELIGE_INICIO", "inicio_con_sesion", "poner_inicio_con_sesion", "abrir", "avisar",
           "impedir_suspension", "opciones_proceso", "fuera_del_servicio", "expulsar", "reemplazar_proceso",
           "nombre_de_archivo", "tamano_bloque", "idiomas"]

NOMBRE = "linux"
BETA = False
SERVICIO = "jellywheel.service"


def carpetas(app):
    def xdg(variable, por_defecto):
        return os.path.join(os.environ.get(variable) or os.path.expanduser(por_defecto), app)
    return {"config": xdg("XDG_CONFIG_HOME", "~/.config"), "estado": xdg("XDG_STATE_HOME", "~/.local/state"),
            "datos": xdg("XDG_DATA_HOME", "~/.local/share"), "cache": xdg("XDG_CACHE_HOME", "~/.cache")}


def bloquear(f, esperar=True):
    import fcntl
    fcntl.flock(f, fcntl.LOCK_EX | (0 if esperar else fcntl.LOCK_NB))


def desbloquear(f):
    import fcntl
    fcntl.flock(f, fcntl.LOCK_UN)


def pid_vivo(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def bandeja_viva(ruta_pid):
    pid = leer_pid(ruta_pid)
    if pid is None:
        return None
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            linea = f.read()
        if b"jellywheel.tray" not in linea and b"jellywheel\0tray" not in linea:     # (-m jellywheel tray)
            return None
    except OSError:
        return None
    return pid if pid_vivo(pid) else None


def arrancar_bandeja():
    try:
        return subprocess.run(["systemctl", "--user", "start", SERVICIO], capture_output=True, text=True,
                              timeout=30).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def reiniciar_bandeja(_ruta_pid, _pedir_salir):
    subprocess.run(["systemctl", "--user", "restart", SERVICIO], check=False)


ELIGE_INICIO = False          # (install.sh habilita el servicio)


def inicio_con_sesion():
    return subprocess.run(["systemctl", "--user", "is-enabled", "--quiet", SERVICIO], check=False).returncode == 0


def poner_inicio_con_sesion(si):
    subprocess.run(["systemctl", "--user", "enable" if si else "disable", SERVICIO], check=True)


def abrir(que):
    subprocess.Popen(["xdg-open", que])


def avisar(titulo, texto):
    if shutil.which("notify-send"):
        subprocess.run(["notify-send", "--app-name=Jellywheel", "--", titulo, texto], check=False)


def impedir_suspension(motivo):
    """Le pide a logind que no apague ni suspenda el computador (bloqueo, como un instalador de paquetes). Al apagar, el
    gestor de usuario de systemd solo espera unos segundos (TimeoutStopSec de user@.service), no los 15 minutos del
    servicio."""
    from gi.repository import Gio, GLib
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
        res, fds = bus.call_with_unix_fd_list_sync(
            "org.freedesktop.login1", "/org/freedesktop/login1", "org.freedesktop.login1.Manager", "Inhibit",
            GLib.Variant("(ssss)", ("shutdown:sleep", "Jellywheel", motivo, "block")),
            GLib.VariantType("(h)"), Gio.DBusCallFlags.NONE, -1, None, None)
        fd = fds.get(res.unpack()[0])
    except GLib.Error as e:
        raise OSError(e.message) from None
    return lambda: os.close(fd)


def opciones_proceso():
    return {"text": True}


def fuera_del_servicio(cmd):
    """music-sync en un scope de systemd propio. Si el ícono muere (p. ej. se pierde la pantalla al cerrar sesión),
    KillMode=mixed mataría con SIGKILL todo lo que queda en el servicio, music-sync a mitad de escribir incluido;
    fuera del servicio, music-sync se entera por la tubería cerrada y se detiene solo."""
    if os.environ.get("INVOCATION_ID") and shutil.which("systemd-run"):
        return ["systemd-run", "--user", "--scope", "--collect", "--quiet",
                "--description=Jellywheel: music-sync", "--", *cmd]
    return cmd


def expulsar(system, vol):
    """Desmonta y le manda al reproductor la orden de expulsión (UDisks Drive.Eject, el «Expulsar» del escritorio).
    No apaga el puerto USB: así el firmware de Apple recibe la orden, muestra «OK to disconnect», vuelve al menú y
    sigue cargando. El «--eject» de music-sync solo desmonta y apaga el puerto (Drive.PowerOff): el iPod nunca recibe la
    orden y se queda en «Eject before disconnecting»."""
    with system._dbus() as conn:  # (las funciones de D-Bus de music-sync)
        if vol.mountpoint:
            try:
                system._call(conn, vol.object_path, system._FS, "Unmount", "a{sv}", ({},))
            except OSError as e:
                if "notmounted" not in str(e).lower().replace(" ", ""):
                    return False, str(e)
        if vol.drive_path and vol.drive_path != "/":
            system._call(conn, vol.drive_path, system._DRIVE, "Eject", "a{sv}", ({},))
    return True, ""


def reemplazar_proceso(cmd, entorno):
    if sys.stdout:
        sys.stdout.flush()
    os.execve(cmd[0], cmd, entorno)


def nombre_de_archivo(nombre):
    return nombre


def tamano_bloque(_ruta):
    return 512


def idiomas():
    return []        # (los dicen las variables de entorno, que gettext ya mira)
