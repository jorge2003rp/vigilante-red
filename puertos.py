"""Comprueba qué puertos TCP tiene abiertos un equipo, intentando conectar a ellos."""

import socket
from concurrent.futures import ThreadPoolExecutor

# Puertos habituales en una red de casa.
COMUNES = {
    21: "FTP",
    22: "SSH",
    23: "Telnet",
    25: "correo",
    53: "DNS",
    80: "web",
    139: "NetBIOS",
    443: "web segura",
    445: "carpetas compartidas",
    515: "impresión",
    548: "carpetas de Apple",
    554: "vídeo de cámaras",
    631: "impresión",
    1883: "domótica (MQTT)",
    3306: "base de datos MySQL",
    3389: "escritorio remoto",
    5000: "panel web o UPnP",
    5555: "depuración de Android",
    5900: "control remoto VNC",
    8000: "web alternativa",
    8080: "web alternativa",
    8443: "web segura alternativa",
    9100: "impresora",
    32400: "Plex",
}

# Si están abiertos sin que tú lo hayas buscado, conviene mirarlos.
DELICADOS = {21, 23, 3389, 5555, 5900}


def esta_abierto(ip, puerto, espera=1.0):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(espera)
        try:
            return sock.connect_ex((ip, puerto)) == 0
        except OSError:
            return False


def abiertos(ips, puertos=COMUNES, espera=1.0):
    """Devuelve {ip: [puertos abiertos]} para cada IP."""
    resultado = {ip: [] for ip in ips}
    pruebas = [(ip, puerto) for ip in resultado for puerto in sorted(puertos)]
    with ThreadPoolExecutor(max_workers=32) as hilos:
        respuestas = hilos.map(lambda p: esta_abierto(p[0], p[1], espera), pruebas)
        for (ip, puerto), abierto in zip(pruebas, respuestas):
            if abierto:
                resultado[ip].append(puerto)
    return resultado


def nombre(puerto):
    aviso = ", revísalo" if puerto in DELICADOS else ""
    return f"{puerto} ({COMUNES.get(puerto, '?')}{aviso})"
