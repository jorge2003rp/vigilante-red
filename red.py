"""Funciones de red: averiguar en qué red estás y qué equipos responden en ella."""

import ipaddress
import re
import socket
import subprocess
import sys
import time
from typing import NamedTuple

WINDOWS = sys.platform == "win32"
PREFIJO_MINIMO = 22  # no se escanean redes de más de 1022 equipos

_IP = r"(?:\d{1,3}\.){3}\d{1,3}"
_MAC = r"[0-9a-fA-F]{2}(?:[-:][0-9a-fA-F]{2}){5}"


class Red(NamedTuple):
    ip: str  # IP de este equipo
    router: str  # puerta de enlace
    subred: ipaddress.IPv4Network


class ErrorDeRed(Exception):
    pass


def ejecutar(orden):
    extra = {"creationflags": subprocess.CREATE_NO_WINDOW} if WINDOWS else {}
    try:
        salida = subprocess.run(orden, capture_output=True, timeout=30, **extra).stdout
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ErrorDeRed(f"No se pudo ejecutar '{orden[0]}': {error}")
    # Solo interesan números y direcciones, así que da igual la codificación de la consola.
    return salida.decode("latin-1")


def _es_ip(texto):
    return re.fullmatch(_IP, texto) is not None


def leer_rutas_windows(texto):
    """Interpreta 'route print -4' (en cualquier idioma) y devuelve la Red principal."""
    filas = [linea.split() for linea in texto.splitlines()]
    salidas = [
        (int(f[-1]), f[2], f[3])
        for f in filas
        if len(f) == 5 and f[0] == f[1] == "0.0.0.0" and _es_ip(f[2]) and f[-1].isdigit()
    ]
    if not salidas:
        raise ErrorDeRed("No hay conexión de red con puerta de enlace.")
    _, router, ip = min(salidas)

    direccion = ipaddress.ip_address(ip)
    candidatas = []
    for f in filas:
        if len(f) < 5 or f[-2] != ip or not (_es_ip(f[0]) and _es_ip(f[1])):
            continue
        if f[1] in ("0.0.0.0", "255.255.255.255"):
            continue
        subred = ipaddress.ip_network(f"{f[0]}/{f[1]}", strict=False)
        if direccion in subred and not subred.is_multicast:
            candidatas.append(subred)
    if not candidatas:
        raise ErrorDeRed("No se pudo averiguar la máscara de tu red.")
    return Red(ip, router, max(candidatas, key=lambda s: s.prefixlen))


def leer_rutas_linux(rutas, direcciones):
    """Interpreta 'ip -4 route show default' y 'ip -4 -o addr show'."""
    ruta = re.search(rf"default via ({_IP}) dev (\S+)", rutas)
    if not ruta:
        raise ErrorDeRed("No hay conexión de red con puerta de enlace.")
    router, interfaz = ruta.groups()
    direccion = re.search(
        rf"^\d+:\s+{re.escape(interfaz)}\s+inet ({_IP})/(\d+)", direcciones, re.MULTILINE
    )
    if not direccion:
        raise ErrorDeRed("No se pudo averiguar la máscara de tu red.")
    ip, prefijo = direccion.groups()
    return Red(ip, router, ipaddress.ip_network(f"{ip}/{prefijo}", strict=False))


def red_actual():
    if WINDOWS:
        red = leer_rutas_windows(ejecutar(["route", "print", "-4"]))
    else:
        red = leer_rutas_linux(
            ejecutar(["ip", "-4", "route", "show", "default"]),
            ejecutar(["ip", "-4", "-o", "addr", "show"]),
        )
    comprobar_escaneable(red)
    return red


def comprobar_escaneable(red):
    if not red.subred.is_private:
        raise ErrorDeRed(f"{red.subred} no es una red privada: no se escanea.")
    if red.subred.prefixlen < PREFIJO_MINIMO:
        raise ErrorDeRed(f"{red.subred} es demasiado grande para ser una red de casa: no se escanea.")


def normalizar_mac(mac):
    limpia = mac.strip().replace("-", ":").upper()
    if not re.fullmatch(_MAC, limpia):
        raise ValueError(f"'{mac}' no es una dirección MAC")
    return limpia


def es_mac_privada(mac):
    """MAC administrada localmente: la que usan muchos móviles para no identificarse."""
    return bool(int(mac[:2], 16) & 0x02)


def leer_vecinos(texto, red):
    """Extrae {mac: ip} de la salida de 'arp -a' (Windows) o 'ip neigh' (Linux)."""
    equipos = {}
    patron = rf"^\s*({_IP})\s+(?:dev\s+\S+\s+lladdr\s+)?({_MAC})\b"
    for ip, mac in re.findall(patron, texto, re.MULTILINE):
        direccion = ipaddress.ip_address(ip)
        if direccion not in red.subred:
            continue
        if direccion in (red.subred.network_address, red.subred.broadcast_address):
            continue
        mac = normalizar_mac(mac)
        # Se descartan las direcciones vacías y las de difusión o multidifusión.
        if mac == "00:00:00:00:00:00" or int(mac[:2], 16) & 0x01:
            continue
        equipos[mac] = ip
    return equipos


def tabla_vecinos(red):
    if WINDOWS:
        return leer_vecinos(ejecutar(["arp", "-a", "-N", red.ip]), red)
    return leer_vecinos(ejecutar(["ip", "-4", "neigh", "show"]), red)


def llamar(red, destinos, pausa=0.002):
    """Manda un datagrama vacío a cada destino.

    Para enviarlo, el sistema tiene que preguntar antes por ARP quién tiene esa IP,
    y los equipos encendidos contestan aunque ignoren el ping.
    """
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.bind((red.ip, 0))
        for destino in destinos:
            try:
                sock.sendto(b"", (str(destino), 9))
            except OSError:
                pass  # un equipo que no contesta no es un error
            time.sleep(pausa)


def mac_del_router(red):
    for _ in range(3):
        llamar(red, [red.router])
        time.sleep(0.5)
        for mac, ip in tabla_vecinos(red).items():
            if ip == red.router:
                return mac
    raise ErrorDeRed("El router no contesta, no puedo comprobar en qué red estás.")


def buscar_equipos(red, pasadas=2, espera=1.5):
    """Devuelve {mac: ip} de los equipos que contestan en la red."""
    destinos = [ip for ip in red.subred.hosts() if str(ip) != red.ip]
    equipos = {}
    for _ in range(pasadas):
        llamar(red, destinos)
        time.sleep(espera)
        equipos.update(tabla_vecinos(red))
    return equipos
