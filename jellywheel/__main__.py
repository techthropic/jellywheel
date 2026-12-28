# SPDX-FileCopyrightText: 2026 Techthropic
# SPDX-License-Identifier: GPL-3.0-or-later
"""La entrada única de Jellywheel, para el ejecutable empaquetado y para la consola:

    jellywheel                    la ventana (igual que «window»)
    jellywheel tray               el ícono de la barra, que es el que sincroniza
    jellywheel musicsync ...      el motor (music-sync), con sus propios argumentos
    jellywheel quit               cierra el ícono como con «Salir» y espera a que termine (para un instalador)
    jellywheel autostart on|off   que el ícono arranque con la sesión (Windows y macOS)
    jellywheel selftest CARPETA   comprueba la instalación con un iPod de mentira (autoprueba.py)
    jellywheel tour CARPETA       abre la ventana con datos inventados y comprueba que se ve (recorrido.py)
    jellywheel release-players    devuelve su configuración a los reproductores conectados (antes de desinstalar)

Desde el código: python3 -m jellywheel <subcomando>.
"""
import os
import sys

if __package__ in (None, ""):          # (PyInstaller corre este archivo suelto)
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

QUIT_ESPERA = 900                      # segundos: guardar la base de datos de un iPod puede tardar


def reponer_flujos():
    """En un ejecutable sin consola, PyInstaller deja stdin, stdout y stderr en None aunque quien lo abrió les haya puesto
    tuberías (el ícono habla así con music-sync): se vuelven a abrir. Donde no hay nada, se escribe al vacío."""
    for fd, nombre, modo in ((0, "stdin", "r"), (1, "stdout", "w"), (2, "stderr", "w")):
        if getattr(sys, nombre) is not None:
            continue
        try:
            os.fstat(fd)
            flujo = open(fd, modo, encoding="utf-8", errors="replace", closefd=False,  # noqa: SIM115
                         buffering=1)
        except OSError:
            flujo = open(os.devnull, modo, encoding="utf-8")  # noqa: SIM115
        setattr(sys, nombre, flujo)


def sin_msystem():
    """Abierto desde una consola de MSYS2, su Python une las rutas con «/» (por la variable MSYSTEM, que lee al arrancar),
    y Windows no acepta «/» en las rutas largas (\\\\?\\) con que se copia a los reproductores: se vuelve a abrir sin
    ella. Devuelve el código de salida, o None si no hacía falta."""
    if sys.platform != "win32" or os.sep == "\\" or not os.environ.pop("MSYSTEM", None):
        return None
    import subprocess
    cmd = [sys.executable] if getattr(sys, "frozen", False) else [sys.executable, "-m", "jellywheel"]
    return subprocess.call([*cmd, *sys.argv[1:]])


def musicsync(args):
    from jellywheel.plataforma import comun
    sys.path.insert(0, os.path.expanduser(os.environ.get("MUSIC_SYNC_DIR") or comun.VENDOR))
    from musicsync import cli
    sys.argv = ["music-sync", *args]
    return cli.main()


def salir():
    from jellywheel import core
    from jellywheel.plataforma import comun
    if core.plataforma.NOMBRE == "linux":
        print("On Linux: systemctl --user stop jellywheel.service", file=sys.stderr)
        return 2
    if not core.bandeja_viva():
        return 0
    core.pedir_salir()
    return 0 if comun.esperar_a_que_salga(core.bandeja_viva, QUIT_ESPERA) else 1


def inicio(args):
    from jellywheel import plataforma
    if args not in (["on"], ["off"]) or not plataforma.ELIGE_INICIO:
        print("usage: jellywheel autostart on|off (Windows and macOS)", file=sys.stderr)
        return 2
    plataforma.poner_inicio_con_sesion(args == ["on"])
    return 0


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    reponer_flujos()
    # (SetDllDirectory, que PyInstaller pone y los hijos heredan, se deja: el ffmpeg incluido toma de ahí sus DLL)
    if argv is None:
        codigo = sin_msystem()
        if codigo is not None:
            return codigo
    que = args.pop(0) if args else "window"
    if que == "musicsync":
        return musicsync(args)
    if que == "tray":
        from jellywheel import tray
        return tray.main()
    if que == "quit":
        return salir()
    if que == "selftest":
        from jellywheel import autoprueba
        return autoprueba.main(args)
    if que == "tour":
        from jellywheel import recorrido
        return recorrido.main(args)
    if que == "autostart":
        return inicio(args)
    if que == "release-players":
        from jellywheel import core
        print(core.soltar_todos())
        return 0
    if que == "window" or que.startswith("-psn_"):       # (-psn_…: lo agrega el Finder en macOS viejos)
        from jellywheel import window
        return window.main()
    print(__doc__.split("\n\n", 1)[1], file=sys.stderr)
    return 0 if que in ("-h", "--help", "help") else 2


if __name__ == "__main__":
    sys.exit(main())
