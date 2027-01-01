# Vigilante de red

Programa en Python que revisa tu red de casa y avisa cuando aparece un dispositivo que no conocía o un equipo abre un puerto nuevo. Sin librerías externas y sin permisos de administrador.

## Uso

Necesita Python 3.8 o posterior. La primera vez:

```
python vigilante.py escanear
```

Pregunta si la red es la tuya, guarda el router como «casa» y apunta todo lo que encuentra como punto de partida. Después:

```
python vigilante.py vigilar            # cada 5 minutos (o doble clic en vigilar.bat)
python vigilante.py vigilar --cada 10
python vigilante.py lista
python vigilante.py puertos            # revisa ahora los puertos
python vigilante.py nombrar AA:BB:CC:DD:EE:FF "Tele del salón"
```

## Avisos al móvil (opcional)

1. En Telegram, habla con `@BotFather`, crea un bot con `/newbot` y copia el token.
2. Pégalo en `datos/config.json`, en `telegram_token`.
3. Escribe cualquier cosa a tu bot y ejecuta `python vigilante.py telegram-chat`.
4. Copia el número en `telegram_chat_id` y prueba con `python vigilante.py telegram-prueba`.

El token es una contraseña: la carpeta `datos/` está en `.gitignore` y no se debe publicar.

## Cómo funciona

1. Lee la tabla de rutas para saber la IP, la máscara y el router.
2. Comprueba que la MAC del router es la de casa. Si no, no escanea.
3. Manda un datagrama UDP vacío a cada IP. El sistema tiene que resolverla antes por ARP, y los equipos encendidos contestan aunque ignoren el ping.
4. Lee la tabla ARP y la compara con lo que ya conocía.
5. Una vez al día, y cuando aparece un equipo, intenta conectar a 24 puertos TCP habituales (`puertos.py`). Avisa si hay uno abierto que nunca había visto en ese equipo.

## Limitaciones

- Solo vigila mientras el ordenador está encendido y en tu red.
- Un móvil en reposo puede no contestar en un escaneo.
- Un equipo puede seguir apareciendo unos minutos después de irse.
- Muchos móviles usan una MAC privada; si cambia, se verá como un equipo nuevo.
- La MAC se puede falsificar: esto detecta visitas, no a un atacante que se esfuerce en esconderse.
- Solo se prueban puertos TCP comunes: un servicio en otro puerto, o por UDP, no se ve.
- Un puerto que se abre puede tardar hasta un día en detectarse.
- El consumo que muestra es el del propio programa, sin contar las órdenes `route` y `arp` que lanza.

Úsalo solo en redes tuyas o con permiso de quien las administra.

## Tests

```
python -m unittest -v
```

## Siguientes pasos

- Auditor de reglas `nftables` / `iptables`.
