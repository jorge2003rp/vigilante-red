"""Vigilante de red: avisa de dispositivos nuevos y puertos que se abren en tu red de casa."""

import argparse
import http.client
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

import puertos as escaner
import red as redes

DATOS = Path(__file__).resolve().parent / "datos"
PLANTILLA_CONFIG = {"telegram_token": "", "telegram_chat_id": ""}
FORMATO = "%Y-%m-%d %H:%M:%S"
CADA_CUANTO_PUERTOS = timedelta(hours=24)


# ---------- Ficheros ----------

def leer_json(nombre, por_defecto):
    ruta = DATOS / nombre
    if not ruta.exists():
        return por_defecto
    try:
        return json.loads(ruta.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as error:
        sys.exit(f"El fichero {ruta} está mal escrito (línea {error.lineno}). Corrígelo o bórralo.")


def guardar_json(nombre, datos):
    DATOS.mkdir(exist_ok=True)
    temporal = DATOS / (nombre + ".tmp")
    temporal.write_text(json.dumps(datos, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(temporal, DATOS / nombre)


def leer_config():
    if not (DATOS / "config.json").exists():
        guardar_json("config.json", PLANTILLA_CONFIG)
    return {**PLANTILLA_CONFIG, **leer_json("config.json", {})}


def apuntar(mensaje):
    DATOS.mkdir(exist_ok=True)
    with open(DATOS / "avisos.log", "a", encoding="utf-8") as fichero:
        fichero.write(f"{ahora()}  {mensaje}\n")


def ahora():
    return datetime.now().strftime(FORMATO)


# ---------- Inventario ----------

def actualizar(inventario, equipos, momento):
    """Anota los equipos vistos y devuelve las MAC que no se conocían.

    La primera vez no hay nada con qué comparar: todo se toma como punto de partida.
    """
    primera_vez = not inventario
    nuevos = []
    for mac, ip in equipos.items():
        if mac not in inventario:
            inventario[mac] = {"nombre": "", "primera_vez": momento, "avisado": primera_vez}
            if not primera_vez:
                nuevos.append(mac)
        inventario[mac]["ip"] = ip
        inventario[mac]["ultima_vez"] = momento
    return nuevos


def describir(mac, ficha, router=None):
    etiquetas = []
    if ficha.get("nombre"):
        etiquetas.append(ficha["nombre"])
    if ficha.get("ip") == router:
        etiquetas.append("router")
    if redes.es_mac_privada(mac):
        etiquetas.append("MAC privada, típica de móviles")
    extra = f"  ({', '.join(etiquetas)})" if etiquetas else ""
    return f"{ficha.get('ip', '?'):<15}  {mac}{extra}"


def describir_puertos(lista):
    return "      abiertos: " + ", ".join(escaner.nombre(p) for p in lista)


def completo(mac, ficha, router=None):
    lineas = [describir(mac, ficha, router)]
    if ficha.get("puertos"):
        lineas.append(describir_puertos(ficha["puertos"]))
    return "\n".join(lineas)


# ---------- Puertos ----------

def toca_revisar(ficha, momento):
    ultima = ficha.get("puertos_revisados")
    if not ultima:
        return True
    return datetime.strptime(momento, FORMATO) - datetime.strptime(ultima, FORMATO) >= CADA_CUANTO_PUERTOS


def anotar_puertos(ficha, lista, momento):
    """Guarda el resultado. Lo que no se había visto abierto nunca queda pendiente de aviso.

    La primera revisión de un equipo es su punto de partida y no genera aviso.
    """
    if "puertos_vistos" in ficha:
        nuevos = [p for p in lista if p not in ficha["puertos_vistos"]]
        if nuevos:
            ficha["puertos_pendientes"] = sorted(set(ficha.get("puertos_pendientes", [])) | set(nuevos))
    ficha["puertos"] = lista
    ficha["puertos_vistos"] = sorted(set(ficha.get("puertos_vistos", [])) | set(lista))
    ficha["puertos_revisados"] = momento


def revisar_puertos(inventario, equipos, momento, todos=False):
    """Revisa los equipos presentes a los que les toca. Devuelve sus MAC."""
    macs = [mac for mac in equipos if todos or toca_revisar(inventario[mac], momento)]
    if macs:
        resultado = escaner.abiertos([equipos[mac] for mac in macs])
        for mac in macs:
            anotar_puertos(inventario[mac], resultado[equipos[mac]], momento)
    return macs


# ---------- Telegram ----------

def telegram(token, metodo, **parametros):
    url = f"https://api.telegram.org/bot{token}/{metodo}"
    datos = urllib.parse.urlencode(parametros).encode()
    try:
        with urllib.request.urlopen(url, data=datos, timeout=15) as respuesta:
            return json.load(respuesta)
    except (OSError, ValueError, http.client.HTTPException) as error:
        # Algunos errores incluyen la URL, que lleva el token: solo se muestra el motivo.
        print(f"No se pudo contactar con Telegram: {getattr(error, 'reason', type(error).__name__)}")
        return None


def avisar(inventario, config):
    """Avisa de lo pendiente. Lo que no se pueda enviar se reintenta luego."""
    nuevos = [mac for mac, ficha in inventario.items() if not ficha.get("avisado")]
    con_puertos = [
        mac for mac, ficha in inventario.items()
        if mac not in nuevos and ficha.get("puertos_pendientes")
    ]
    bloques = []
    if nuevos:
        bloques.append("Dispositivo nuevo en tu red:")
        bloques += [completo(mac, inventario[mac]) for mac in nuevos]
    if con_puertos:
        bloques.append("Puerto abierto que no estaba antes:")
        for mac in con_puertos:
            ficha = inventario[mac]
            bloques.append(describir(mac, ficha) + "\n" + describir_puertos(ficha["puertos_pendientes"]))
    if not bloques:
        return
    mensaje = "\n".join(bloques)
    print("\n*** " + mensaje + "\n")

    token, chat = config["telegram_token"], config["telegram_chat_id"]
    enviado = True
    if token and chat:
        respuesta = telegram(token, "sendMessage", chat_id=chat, text=mensaje[:4000])
        enviado = bool(respuesta and respuesta.get("ok"))
    if enviado:
        apuntar(mensaje.replace("\n", " | "))
        for mac in nuevos + con_puertos:
            inventario[mac]["avisado"] = True
            inventario[mac].pop("puertos_pendientes", None)


# ---------- Consumo ----------

def memoria_mb():
    """Memoria que está usando este programa, o None si no se puede medir."""
    try:
        if redes.WINDOWS:
            import ctypes
            from ctypes import wintypes

            class Contadores(ctypes.Structure):
                _fields_ = [("cb", wintypes.DWORD), ("fallos", wintypes.DWORD)] + [
                    (campo, ctypes.c_size_t)
                    for campo in ("pico", "actual", "a", "b", "c", "d", "e", "f")
                ]

            kernel = ctypes.WinDLL("kernel32")
            kernel.GetCurrentProcess.restype = wintypes.HANDLE
            kernel.K32GetProcessMemoryInfo.argtypes = [
                wintypes.HANDLE, ctypes.POINTER(Contadores), wintypes.DWORD,
            ]
            contadores = Contadores()
            contadores.cb = ctypes.sizeof(contadores)
            if not kernel.K32GetProcessMemoryInfo(
                kernel.GetCurrentProcess(), ctypes.byref(contadores), contadores.cb
            ):
                return None
            return contadores.actual / 1024 / 1024
        for linea in Path("/proc/self/status").read_text().splitlines():
            if linea.startswith("VmRSS:"):
                return int(linea.split()[1]) / 1024
    except (OSError, AttributeError, ValueError):
        return None
    return None


# ---------- Red de casa ----------

def comprobar_casa(red, preguntar=True):
    """True solo si el router es el que el usuario confirmó como suyo."""
    mac = redes.mac_del_router(red)
    guardada = leer_json("red.json", {}).get("router_mac")
    if guardada:
        if mac == guardada:
            return True
        print("Esta no es tu red de casa: no escaneo. (Si has cambiado de router: 'olvidar-red'.)")
        return False
    if not preguntar or not sys.stdin.isatty():
        print("Todavía no has indicado cuál es tu red de casa. Ejecuta: python vigilante.py escanear")
        return False
    print(f"Estás en la red {red.subred}, con router {red.router} ({mac}).")
    if input("¿Es tu red de casa y puedes escanearla? (s/n): ").strip().lower() not in ("s", "si", "sí"):
        print("No escaneo nada.")
        return False
    guardar_json("red.json", {"router_mac": mac})
    return True


def ronda(preguntar=True, todos_los_puertos=False):
    red = redes.red_actual()
    if not comprobar_casa(red, preguntar):
        return None
    inicio, cpu = time.perf_counter(), time.process_time()
    equipos = redes.buscar_equipos(red)
    inventario = leer_json("dispositivos.json", {})
    primera_vez = not inventario
    momento = ahora()
    nuevos = actualizar(inventario, equipos, momento)
    revisados = revisar_puertos(inventario, equipos, momento, todos_los_puertos)
    duracion, cpu = time.perf_counter() - inicio, time.process_time() - cpu
    avisar(inventario, leer_config())
    guardar_json("dispositivos.json", inventario)

    memoria = memoria_mb()
    consumo = f"{memoria:.0f} MB de memoria, " if memoria else ""
    print(
        f"[{ahora()}] {len(equipos)} equipos además de este, {len(nuevos)} nuevos. "
        f"Escaneo de {duracion:.1f} s ({consumo}{cpu:.2f} s de procesador)."
    )
    if primera_vez and equipos:
        print("Primer escaneo: todo lo encontrado queda como conocido. Revísalo:")
        for mac, ficha in ordenar(inventario):
            print("  " + completo(mac, ficha, red.router))
    elif revisados:
        print(f"Puertos revisados en {len(revisados)} equipos:")
        for mac, ficha in ordenar({mac: inventario[mac] for mac in revisados}):
            print("  " + completo(mac, ficha, red.router))
            if not ficha["puertos"]:
                print("      ningún puerto común abierto")
    return equipos


def ordenar(inventario):
    return sorted(
        inventario.items(),
        key=lambda par: tuple(int(n) for n in par[1].get("ip", "0.0.0.0").split(".")),
    )


# ---------- Órdenes ----------

def orden_vigilar(minutos):
    print(f"Vigilando cada {minutos} min. Para parar: Ctrl+C.")
    while True:
        try:
            ronda(preguntar=not (DATOS / "red.json").exists())
            if not (DATOS / "red.json").exists():
                return
        except redes.ErrorDeRed as error:
            print(f"[{ahora()}] {error}")
        time.sleep(minutos * 60)


def orden_lista():
    inventario = leer_json("dispositivos.json", {})
    if not inventario:
        print("Aún no hay nada. Ejecuta: python vigilante.py escanear")
    for mac, ficha in ordenar(inventario):
        print(f"{describir(mac, ficha)}  visto: {ficha.get('ultima_vez', '?')}")
        if ficha.get("puertos"):
            print(describir_puertos(ficha["puertos"]))


def orden_nombrar(mac, nombre):
    inventario = leer_json("dispositivos.json", {})
    try:
        mac = redes.normalizar_mac(mac)
    except ValueError as error:
        sys.exit(str(error))
    if mac not in inventario:
        sys.exit(f"No conozco ningún equipo con la MAC {mac}.")
    inventario[mac]["nombre"] = nombre
    guardar_json("dispositivos.json", inventario)
    print(f"{mac} ahora es '{nombre}'.")


def orden_telegram(solo_chat):
    config = leer_config()
    if not config["telegram_token"]:
        sys.exit(f"Pon primero el token de tu bot en {DATOS / 'config.json'} (ver README).")
    if solo_chat:
        respuesta = telegram(config["telegram_token"], "getUpdates")
        chats = {
            m["message"]["chat"]["id"]
            for m in (respuesta or {}).get("result", [])
            if "message" in m
        }
        if not chats:
            sys.exit("No veo mensajes. Escribe algo a tu bot en Telegram y repite.")
        print("Copia este número en telegram_chat_id:", ", ".join(map(str, chats)))
    elif not config["telegram_chat_id"]:
        sys.exit("Falta telegram_chat_id. Ejecuta: python vigilante.py telegram-chat")
    else:
        respuesta = telegram(
            config["telegram_token"], "sendMessage",
            chat_id=config["telegram_chat_id"], text="Prueba del vigilante de red: funciona.",
        )
        print("Enviado." if respuesta and respuesta.get("ok") else "No se ha enviado.")


def main(argumentos=None):
    parser = argparse.ArgumentParser(description=__doc__)
    ordenes = parser.add_subparsers(dest="orden", required=True)
    ordenes.add_parser("escanear", help="escanea una vez")
    vigilar = ordenes.add_parser("vigilar", help="escanea cada cierto tiempo")
    vigilar.add_argument("--cada", type=int, default=5, metavar="MIN", help="minutos (por defecto 5)")
    ordenes.add_parser("puertos", help="revisa ahora los puertos de los equipos conectados")
    ordenes.add_parser("lista", help="muestra los equipos conocidos")
    nombrar = ordenes.add_parser("nombrar", help="pone nombre a un equipo")
    nombrar.add_argument("mac")
    nombrar.add_argument("nombre")
    ordenes.add_parser("telegram-chat", help="averigua tu telegram_chat_id")
    ordenes.add_parser("telegram-prueba", help="envía un mensaje de prueba")
    ordenes.add_parser("olvidar-red", help="olvida cuál es tu red de casa")
    args = parser.parse_args(argumentos)

    try:
        if args.orden == "escanear":
            leer_config()
            ronda()
        elif args.orden == "vigilar":
            orden_vigilar(max(args.cada, 1))
        elif args.orden == "puertos":
            leer_config()
            ronda(todos_los_puertos=True)
        elif args.orden == "lista":
            orden_lista()
        elif args.orden == "nombrar":
            orden_nombrar(args.mac, args.nombre)
        elif args.orden == "olvidar-red":
            (DATOS / "red.json").unlink(missing_ok=True)
            print("Hecho. El próximo escaneo volverá a preguntar.")
        else:
            orden_telegram(args.orden == "telegram-chat")
    except redes.ErrorDeRed as error:
        sys.exit(str(error))
    except KeyboardInterrupt:
        print("\nParado.")


if __name__ == "__main__":
    main()
