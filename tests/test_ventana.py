# SPDX-FileCopyrightText: 2026 Techthropic
# SPDX-License-Identifier: GPL-3.0-or-later
"""The window (jellywheel/window.py): names that come from outside (playlists, libraries, disks) are shown as they
are. libadwaita rows and toasts read their title as markup, so a playlist called "Soul, R&B y reggae" showed up
with no name."""
import unittest
from unittest import mock

from entorno import core  # noqa: F401

try:
    from jellywheel import window
    from gi.repository import Pango
except (ImportError, ValueError):      # (sin GTK 4 / libadwaita no hay ventana que probar)
    window = None


@unittest.skipIf(window is None, "GTK 4 / libadwaita not available")
class TextoPlano(unittest.TestCase):
    def test_names_survive_markup(self):
        for nombre in ("Soul, R&B y reggae", "Rock <80s>", "Tom & Jerry's \"best\"", "Ánimo · Noche", ""):
            ok, _attrs, texto, _accel = Pango.parse_markup(window.plano(nombre), -1, "\0")
            self.assertTrue(ok, nombre)
            self.assertEqual(texto, nombre)

    def test_none_is_empty(self):
        self.assertEqual(window.plano(None), "")


class Inmediato:
    """threading.Thread que corre en el acto (para probar sin bucle de GTK)."""
    def __init__(self, target, daemon=None):
        self.target = target

    def start(self):
        self.target()


@unittest.skipIf(window is None, "GTK 4 / libadwaita not available")
class EncenderBandeja(unittest.TestCase):
    """Abrir la ventana enciende el ícono de la barra si está apagado (lo apaga «Salir»; sin él no se sincroniza)."""

    def correr(self, viva, codigo=0):
        ventana = mock.Mock()
        with mock.patch.object(window.core, "bandeja_viva", return_value=viva), \
                mock.patch.object(window.plataforma, "arrancar_bandeja", return_value=not codigo) as run, \
                mock.patch.object(window.threading, "Thread", Inmediato), \
                mock.patch.object(window.GLib, "idle_add", lambda f: f()):
            window.encender_bandeja(ventana)
        return run, ventana

    def test_apagado_se_enciende(self):
        run, ventana = self.correr(None)
        run.assert_called_once_with()
        ventana.toasts.add_toast.assert_called_once()

    def test_encendido_no_se_toca(self):
        run, ventana = self.correr(1234)
        run.assert_not_called()
        ventana.toasts.add_toast.assert_not_called()

    def test_si_no_arranca_lo_dice(self):
        _run, ventana = self.correr(None, codigo=5)
        ventana.toasts.add_toast.assert_called_once()


if __name__ == "__main__":
    unittest.main()
