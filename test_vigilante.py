import ipaddress
import socket
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import puertos as escaner
import red as redes
import vigilante

RUTAS_WINDOWS = """
===========================================================================
IPv4 Tabla de enrutamiento
===========================================================================
Rutas activas:
Destino de red        Máscara de red   Puerta de enlace   Interfaz  Métrica
          0.0.0.0          0.0.0.0      192.168.1.1     192.168.1.10     35
        127.0.0.0        255.0.0.0      En vínculo         127.0.0.1    331
      192.168.1.0    255.255.255.0      En vínculo      192.168.1.10    291
     192.168.1.10  255.255.255.255      En vínculo      192.168.1.10    291
     192.168.56.0    255.255.255.0      En vínculo      192.168.56.1    281
        224.0.0.0        240.0.0.0      En vínculo      192.168.1.10    291
"""

ARP_WINDOWS = """
Interfaz: 192.168.1.10 --- 0xc
  Dirección de Internet          Dirección física      Tipo
  192.168.1.1           a4-00-00-00-00-01     dinámico
  192.168.1.20          de-00-00-00-00-02     dinámico
  192.168.1.99          00-00-00-00-00-00     no válido
  192.168.1.255         ff-ff-ff-ff-ff-ff     estático
  224.0.0.22            01-00-5e-00-00-16     estático
"""

RED = redes.Red("192.168.1.10", "192.168.1.1", ipaddress.ip_network("192.168.1.0/24"))


class TestLectura(unittest.TestCase):
    def test_rutas_windows_en_espanol(self):
        self.assertEqual(redes.leer_rutas_windows(RUTAS_WINDOWS), RED)

    def test_rutas_windows_sin_conexion(self):
        with self.assertRaises(redes.ErrorDeRed):
            redes.leer_rutas_windows("Rutas activas:\n")

    def test_rutas_linux(self):
        red = redes.leer_rutas_linux(
            "default via 192.168.1.1 dev wlan0 proto dhcp",
            "1: lo    inet 127.0.0.1/8 scope host lo\n3: wlan0    inet 192.168.1.10/24 brd x",
        )
        self.assertEqual(red, RED)

    def test_arp_descarta_difusion_y_vacias(self):
        self.assertEqual(
            redes.leer_vecinos(ARP_WINDOWS, RED),
            {"A4:00:00:00:00:01": "192.168.1.1", "DE:00:00:00:00:02": "192.168.1.20"},
        )

    def test_vecinos_linux(self):
        texto = (
            "192.168.1.1 dev wlan0 lladdr a4:00:00:00:00:01 REACHABLE\n"
            "192.168.1.9 dev wlan0  FAILED\n"
        )
        self.assertEqual(redes.leer_vecinos(texto, RED), {"A4:00:00:00:00:01": "192.168.1.1"})

    def test_mac_privada(self):
        self.assertTrue(redes.es_mac_privada("DE:00:00:00:00:02"))
        self.assertFalse(redes.es_mac_privada("A4:00:00:00:00:01"))

    def test_no_escanea_redes_publicas_ni_enormes(self):
        for subred in ("8.8.8.0/24", "10.0.0.0/16"):
            with self.subTest(subred), self.assertRaises(redes.ErrorDeRed):
                redes.comprobar_escaneable(RED._replace(subred=ipaddress.ip_network(subred)))


class TestVigilante(unittest.TestCase):
    def setUp(self):
        carpeta = tempfile.TemporaryDirectory()
        self.addCleanup(carpeta.cleanup)
        parche = mock.patch.object(vigilante, "DATOS", Path(carpeta.name))
        parche.start()
        self.addCleanup(parche.stop)

    def test_el_primer_escaneo_no_avisa(self):
        inventario = {}
        self.assertEqual(vigilante.actualizar(inventario, {"A4:00:00:00:00:01": "1.1.1.1"}, "t1"), [])

    def test_avisa_solo_de_lo_nuevo(self):
        inventario = {}
        vigilante.actualizar(inventario, {"A4:00:00:00:00:01": "192.168.1.1"}, "t1")
        nuevos = vigilante.actualizar(
            inventario,
            {"A4:00:00:00:00:01": "192.168.1.1", "DE:00:00:00:00:02": "192.168.1.20"},
            "t2",
        )
        self.assertEqual(nuevos, ["DE:00:00:00:00:02"])
        self.assertEqual(inventario["A4:00:00:00:00:01"]["primera_vez"], "t1")
        self.assertEqual(inventario["A4:00:00:00:00:01"]["ultima_vez"], "t2")

    def test_si_telegram_falla_se_reintenta(self):
        inventario = {"DE:00:00:00:00:02": {"ip": "192.168.1.20", "avisado": False}}
        config = {"telegram_token": "x", "telegram_chat_id": "1"}
        with mock.patch.object(vigilante, "telegram", return_value=None), mock.patch("builtins.print"):
            vigilante.avisar(inventario, config)
        self.assertFalse(inventario["DE:00:00:00:00:02"]["avisado"])
        with mock.patch.object(vigilante, "telegram", return_value={"ok": True}), mock.patch("builtins.print"):
            vigilante.avisar(inventario, config)
        self.assertTrue(inventario["DE:00:00:00:00:02"]["avisado"])

    def test_no_escanea_fuera_de_casa(self):
        vigilante.guardar_json("red.json", {"router_mac": "A4:00:00:00:00:01"})
        with mock.patch.object(redes, "red_actual", return_value=RED), \
             mock.patch.object(redes, "mac_del_router", return_value="BB:00:00:00:00:09"), \
             mock.patch.object(redes, "buscar_equipos") as buscar, mock.patch("builtins.print"):
            self.assertIsNone(vigilante.ronda())
        buscar.assert_not_called()

    def test_la_primera_revision_de_puertos_no_avisa(self):
        ficha = {}
        vigilante.anotar_puertos(ficha, [80], "2027-01-01 10:00:00")
        self.assertNotIn("puertos_pendientes", ficha)

    def test_solo_avisa_de_puertos_que_no_habia_visto(self):
        ficha = {}
        vigilante.anotar_puertos(ficha, [80], "2027-01-01 10:00:00")
        vigilante.anotar_puertos(ficha, [], "2027-01-02 10:00:00")
        vigilante.anotar_puertos(ficha, [23, 80], "2027-01-03 10:00:00")
        self.assertEqual(ficha["puertos_pendientes"], [23])

    def test_los_puertos_se_revisan_una_vez_al_dia(self):
        ficha = {"puertos_revisados": "2027-01-01 10:00:00"}
        self.assertFalse(vigilante.toca_revisar(ficha, "2027-01-02 09:59:00"))
        self.assertTrue(vigilante.toca_revisar(ficha, "2027-01-02 10:00:00"))
        self.assertTrue(vigilante.toca_revisar({}, "2027-01-01 10:00:00"))

    def test_el_aviso_de_puerto_se_envia_una_vez(self):
        inventario = {"A4:00:00:00:00:01": {"ip": "192.168.1.1", "avisado": True, "puertos_pendientes": [23]}}
        config = {"telegram_token": "x", "telegram_chat_id": "1"}
        with mock.patch.object(vigilante, "telegram", return_value={"ok": True}) as enviar, \
             mock.patch("builtins.print"):
            vigilante.avisar(inventario, config)
            vigilante.avisar(inventario, config)
        enviar.assert_called_once()
        self.assertIn("23 (Telnet", enviar.call_args.kwargs["text"])


class TestPuertos(unittest.TestCase):
    def test_distingue_abierto_de_cerrado(self):
        with socket.socket() as servidor, socket.socket() as libre:
            servidor.bind(("127.0.0.1", 0))
            servidor.listen()
            libre.bind(("127.0.0.1", 0))  # reservado pero sin escuchar: cerrado
            abierto, cerrado = servidor.getsockname()[1], libre.getsockname()[1]
            resultado = escaner.abiertos(["127.0.0.1"], [abierto, cerrado])
        self.assertEqual(resultado, {"127.0.0.1": [abierto]})


if __name__ == "__main__":
    unittest.main()
