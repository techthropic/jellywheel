# SPDX-FileCopyrightText: 2026 Techthropic
# SPDX-License-Identifier: GPL-3.0-or-later
"""El programa del ícono en la barra: sincroniza los reproductores de music-sync al conectarlos y avisa.

    python3 -m jellywheel.tray

En Linux corre como servicio de usuario (jellywheel.service). La lógica está en sincro.py; el ícono lo dibuja
bandeja_gtk.py (Linux) o bandeja_pystray.py (Windows y macOS). Ver README.md.
"""
import atexit
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from jellywheel import core, plataforma  # noqa: E402
from jellywheel.core import _  # noqa: E402

_candado = None


def una_sola_vez():
    """Una sola bandeja a la vez (si no, dos íconos sincronizarían el mismo reproductor). Anota el PID para la
    ventana."""
    otro = core.bandeja_viva()
    if (otro and otro != os.getpid()) or not tomar_candado():
        print(_("The tray icon is already running (PID {pid}).").format(pid=otro or "?"), file=sys.stderr)
        sys.exit(0)
    core.escribir_atomico(core.PID_BANDEJA, str(os.getpid()))


def tomar_candado():
    """Fuera de Linux, lo que dice que el ícono está vivo es este candado (plataforma.bandeja_viva), tomado hasta que el
    proceso termine. Quien pregunta lo toma un instante: por eso se insiste."""
    global _candado
    if plataforma.NOMBRE == "linux":
        return True
    os.makedirs(core.ESTADO_DIR, exist_ok=True)
    _candado = open(core.PID_BANDEJA + ".lock", "a")  # noqa: SIM115
    for _i in range(10):
        try:
            plataforma.bloquear(_candado, esperar=False)
            atexit.register(quitar_pid)
            return True
        except BlockingIOError:
            time.sleep(0.1)
    return False


def quitar_pid():
    try:
        os.remove(core.PID_BANDEJA)
    except OSError:
        pass


def main():
    una_sola_vez()
    if plataforma.NOMBRE == "linux":
        from jellywheel import bandeja_gtk as bandeja
    else:
        from jellywheel import bandeja_pystray as bandeja
    problema = core.problema_music_sync()
    if problema:
        core.registrar(f"not syncing: {problema}")
        bandeja.avisar_sin_icono(_("Jellywheel can't sync"), problema)
        sys.exit(3)      # (el servicio no reinicia con este código: RestartPreventExitStatus=3)
    bandeja.correr()


if __name__ == "__main__":
    main()
