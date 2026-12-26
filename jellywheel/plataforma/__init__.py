# SPDX-FileCopyrightText: 2026 Techthropic
# SPDX-License-Identifier: GPL-3.0-or-later
"""Lo que cambia de un sistema a otro, detrás de los mismos nombres: el resto de Jellywheel llama a
plataforma.<función> y no pregunta en qué sistema está. Un módulo por sistema (linux, windows, mac) sobre lo común
(comun), y cada uno define todo lo de INTERFAZ (tests/test_plataforma.py lo comprueba).

Los discos (listarlos, montarlos, expulsarlos) no están aquí sino en music-sync (vendor/music-sync/musicsync/system.py);
la excepción es expulsar, que en Linux Jellywheel hace a su manera (ver linux.expulsar). Este paquete no importa core ni
GTK: core lo importa a él.
"""
import sys

INTERFAZ = {
    "NOMBRE": "linux, windows o mac",
    "BETA": "si la primera sincronización de cada reproductor pide vista previa y confirmación (core.falta_confirmar)",
    "carpetas": "carpetas(app) -> {config, estado, datos, cache}: dónde guarda sus archivos una aplicación",
    "bloquear": "bloquear(f, esperar=True): candado entre procesos sobre un archivo; BlockingIOError si está tomado",
    "desbloquear": "desbloquear(f)",
    "pid_vivo": "pid_vivo(pid): si hay un proceso con ese número",
    "bandeja_viva": "bandeja_viva(ruta_pid): el PID del ícono si está corriendo, o None",
    "arrancar_bandeja": "arrancar_bandeja(): enciende el ícono; True si se pudo",
    "reiniciar_bandeja": "reiniciar_bandeja(ruta_pid, pedir_salir): lo apaga y lo vuelve a encender",
    "ELIGE_INICIO": "si Jellywheel maneja el arranque con la sesión en Preferencias (en Linux lo hace install.sh)",
    "inicio_con_sesion": "inicio_con_sesion(): si el ícono arranca al iniciar sesión",
    "poner_inicio_con_sesion": "poner_inicio_con_sesion(si)",
    "abrir": "abrir(ruta_o_url) con el programa del sistema",
    "avisar": "avisar(titulo, texto): una notificación sin tener ícono de bandeja",
    "impedir_suspension": "impedir_suspension(motivo) -> una función que lo suelta; OSError si no se pudo",
    "opciones_proceso": "opciones_proceso(): argumentos de Popen para un hijo que habla por tuberías",
    "fuera_del_servicio": "fuera_del_servicio(cmd): la línea para que el hijo sobreviva al ícono",
    "expulsar": "expulsar(system, volumen) -> (ok, detalle)",
    "reemplazar_proceso": "reemplazar_proceso(cmd, entorno): cambia este proceso por otro",
    "nombre_de_archivo": "nombre_de_archivo(nombre): el mismo, o cambiado si aquí no puede ser un archivo",
    "tamano_bloque": "tamano_bloque(ruta): en qué unidades reparte el disco el espacio",
    "idiomas": "idiomas(): los del sistema («es_CO»), cuando las variables de entorno no lo dicen",
}

if sys.platform == "win32":
    from .windows import *  # noqa: F401,F403
elif sys.platform == "darwin":
    from .mac import *  # noqa: F401,F403
else:
    from .linux import *  # noqa: F401,F403
