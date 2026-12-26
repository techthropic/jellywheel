# SPDX-FileCopyrightText: 2026 Techthropic
# SPDX-License-Identifier: GPL-3.0-or-later
"""Outside Linux, a player's first sync needs its preview seen and confirmed in the window (core.falta_confirmar): it
can't start on its own when plugged in, nor from the tray icon's menu. The sync logic (sincro.py) runs here with a
stand-in for the icon and for music-sync."""
import os
import sys
import tempfile
import time
import unittest
from unittest import mock

from entorno import TMP, core

from jellywheel import plataforma, sincro

ELEGIDO = {"configurado": True, "listas": ["l1"], "auto": True, "expulsar": False}
# (what music-sync says through its pipe, up to a good summary)
MOTOR = """
import json
print(json.dumps({"event": "phase", "phase": "syncing"}))
print(json.dumps({"event": "summary", "phase": "finished", "written": 1, "on_player": 1}))
"""


class Pantalla(sincro.Interfaz):
    """An icon that draws nothing: what's asked for the main thread runs when the test says so."""
    def __init__(self):
        self.cola, self.avisos, self.menu, self.fin = [], [], [], False

    def en_principal(self, f, *args):
        self.cola.append((f, args))

    def cada(self, _segundos, f):
        self.cola.append((f, ()))

    def vigilar_pedidos(self, f):
        pass

    def avisar(self, titulo, texto, r=None):
        self.avisos.append(titulo)

    def poner_menu(self, items, estado):
        self.menu = items

    def poner_linea(self, pid, texto):
        pass

    def confirmar_salida(self, titulo, texto, al_aceptar):
        al_aceptar()

    def terminar(self):
        self.fin = True

    def correr(self, hasta, segundos=20):
        fin = time.monotonic() + segundos
        while not hasta() and time.monotonic() < fin:
            if self.cola:
                f, args = self.cola.pop(0)
                if f(*args):
                    self.cola.append((f, args))
            else:
                time.sleep(0.01)


class Base(unittest.TestCase):
    beta = True

    def setUp(self):
        self.pid = "p-" + os.path.basename(tempfile.mkdtemp(dir=TMP))
        self.r = {"id": self.pid, "nombre": "iPod", "ipod": True, "conectado": True, "montaje": TMP, "volumen": None,
                  "perfil": None, "tamano_disco": 0}
        core.cambiar(self.pid, **ELEGIDO)
        self.motor = mock.Mock(return_value=[sys.executable, "-c", MOTOR])
        self.ventana = mock.Mock()
        self.codigo = 0
        for p in (mock.patch.object(plataforma, "BETA", self.beta),
                  mock.patch.object(core, "reproductores", lambda: [self.r]),
                  mock.patch.object(core, "listas_jellyfin", lambda con_tamano=True: [{"id": "l1", "nombre": "L"}]),
                  mock.patch.object(core, "aplicar_seleccion", lambda r, c: False),
                  mock.patch.object(core, "medir", lambda r: None),
                  mock.patch.object(core, "comando", self.motor),
                  mock.patch.object(core, "icono_de", lambda r: "x"),
                  mock.patch.object(core.system, "watch_drives", lambda f: True),
                  mock.patch.object(plataforma, "impedir_suspension", lambda m: lambda: None),
                  mock.patch.object(plataforma, "fuera_del_servicio", lambda cmd: cmd),
                  mock.patch.object(sincro, "abrir_ventana", self.ventana)):
            p.start()
            self.addCleanup(p.stop)
        self.ui = Pantalla()
        self.sinc = sincro.Sincronizador(self.ui)
        self.sinc.refrescar()

    def conf(self):
        return core.conf_de(core.cargar_conf(), self.pid)

    def confirmar(self):
        core.confirmar_primera(self.pid, core.huella(self.conf()))

    def terminar(self):
        self.ui.correr(lambda: not self.sinc.ocupados)
        self.assertFalse(self.sinc.ocupados)


class Primera(Base):
    def test_not_when_plugged_in(self):
        self.sinc.al_conectar(self.r)
        self.assertFalse(self.sinc.ocupados)
        self.assertEqual(len(self.ui.avisos), 1)

    def test_not_from_the_menu(self):
        item = next(i for i in self.ui.menu if i is not sincro.SEPARADOR and i.texto == core._("Sync Now"))
        item.accion()
        self.assertFalse(self.sinc.ocupados)
        self.motor.assert_not_called()
        self.ventana.assert_called_once_with()

    def test_not_by_a_request_without_confirming(self):
        os.makedirs(core.PEDIDOS, exist_ok=True)
        core.pedir_sincronizar(self.pid)
        self.sinc._pedidos()
        self.motor.assert_not_called()

    def test_confirmed_runs_once_and_then_on_its_own(self):
        self.confirmar()
        self.sinc.sincronizar(self.r)
        self.assertIsNone(self.conf()["confirmada"])
        self.terminar()
        self.motor.assert_called_once()
        self.assertTrue(self.conf()["primera_ok"])
        self.sinc.al_conectar(self.r)
        self.terminar()
        self.assertEqual(self.motor.call_count, 2)

    def test_a_failed_first_sync_is_reviewed_again(self):
        self.motor.return_value = [sys.executable, "-c", "import sys; sys.exit(2)"]
        self.confirmar()
        self.sinc.sincronizar(self.r)
        self.terminar()
        self.assertFalse(self.conf().get("primera_ok"))
        self.sinc.sincronizar(self.r)
        self.assertFalse(self.sinc.ocupados)
        self.motor.assert_called_once()

    def test_confirming_something_else_does_not_count(self):
        self.confirmar()
        core.cambiar(self.pid, listas=["l1", "l2"])           # (the choice changed after the preview)
        self.sinc.sincronizar(self.r)
        self.assertFalse(self.sinc.ocupados)

    def test_options_that_change_nothing_on_the_player_do_not_matter(self):
        self.confirmar()
        core.cambiar(self.pid, expulsar=False, auto=False, medida={"fecha": "x"})
        self.assertTrue(core.gastar_confirmacion(self.pid))

    def test_it_expires(self):
        self.confirmar()
        with mock.patch.object(core.time, "time", return_value=time.time() + core.CONFIRMACION_VALE + 5):
            self.assertFalse(core.gastar_confirmacion(self.pid))

    def test_damaged_confirmation(self):
        for mala in ("yes", {"huella": core.huella(self.conf())}, {"huella": 1, "cuando": "x"}, [1]):
            core.cambiar(self.pid, confirmada=mala)
            self.assertFalse(core.gastar_confirmacion(self.pid), mala)

    def test_given_back_players_start_over(self):
        core.cambiar(self.pid, primera_ok=True)
        core.soltar(self.r)
        self.assertTrue(core.falta_confirmar(self.conf()))


class EnLinux(Base):
    beta = False

    def test_nothing_to_confirm(self):
        self.sinc.al_conectar(self.r)
        self.terminar()
        self.motor.assert_called_once()
        self.assertNotIn("primera_ok", self.conf())


class Salir(Base):
    def test_asked_to_quit(self):
        os.makedirs(core.PEDIDOS, exist_ok=True)
        core.pedir_salir()
        self.sinc._pedidos()
        self.ui.correr(lambda: self.ui.fin)
        self.assertTrue(self.ui.fin)

    def test_an_old_request_is_not_for_this_icon(self):
        os.makedirs(core.PEDIDOS, exist_ok=True)
        core.pedir_salir()
        self.sinc.empezar()
        self.assertEqual(os.listdir(core.PEDIDOS), [])


if __name__ == "__main__":
    unittest.main()
