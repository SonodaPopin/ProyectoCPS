# Broker seguro (Mosquitto)

Amenaza que se mitiga: con un broker anónimo, cualquier cliente de la red puede publicar en
`cps/motor1/planta/medicion` (mediciones falsas que hacen que el gemelo se recalibre mal o que
oculte una falla real) o en `cps/motor1/planta/inyeccion` (alterar la planta).

Contramedidas:

1. **Autenticación**: `allow_anonymous false` + un usuario por proceso.
2. **Autorización (ACL)**: `acl.conf` da a cada usuario sólo los tópicos que necesita.
3. **TLS** (puerto 8883) cuando los procesos corren en PCs distintos.
4. **Validación en el gemelo** (ya implementada en `cps/gemelo_core.py`): esquema, rango físico y
   coherencia `t = k·Ts` de cada mensaje; los mensajes inválidos se descartan y se registran.

## Puesta en marcha

```bash
mosquitto_passwd -c config/mosquitto/passwd planta
mosquitto_passwd config/mosquitto/passwd gemelo
mosquitto_passwd config/mosquitto/passwd operador
mosquitto -c config/mosquitto/mosquitto.conf -v
```

Cada proceso toma sus credenciales de variables de entorno (así la clave no queda en el historial):

```powershell
$env:MQTT_USUARIO = "planta";  $env:MQTT_CLAVE = "<clave>";  python planta.py
$env:MQTT_USUARIO = "gemelo";  $env:MQTT_CLAVE = "<clave>";  python gemelo.py
$env:MQTT_USUARIO = "operador"; $env:MQTT_CLAVE = "<clave>"; python dashboard.py
```

Con TLS se agrega `--port 8883 --tls-ca config/mosquitto/certs/ca.crt` (o la variable `MQTT_TLS_CA`).
Los certificados se generan con OpenSSL (CA propia + certificado del servidor cuyo CN sea el
nombre o IP del broker). Ni el archivo `passwd` ni las claves privadas se suben al repositorio
(ver `.gitignore`).

## Prueba con un cliente atacante (caso P10, actividad A9)

`atacar_broker.py` (raíz del proyecto) ejecuta la amenaza: un cliente anónimo, uno con clave
incorrecta y uno con credenciales válidas de `operador` publican mediciones falsas en
`planta/medicion`, y un `gemelo` comprometido publica en `planta/inyeccion`. Un observador suscrito
como el destinatario real comprueba que nada llegue; dos controles verifican que el tráfico
legítimo sí pasa.

```powershell
# Amenaza: Mosquitto sin esta configuración (o python broker_mini.py) -> los 4 ataques llegan
mosquitto -v
python atacar_broker.py --modo abierto

# Contramedida: Mosquitto con usuarios y ACL -> los 4 ataques se bloquean
mosquitto -c config/mosquitto/mosquitto.conf -v
$env:MQTT_CLAVE_PLANTA = "<clave>"; $env:MQTT_CLAVE_GEMELO = "<clave>"; $env:MQTT_CLAVE_OPERADOR = "<clave>"
python atacar_broker.py --modo seguro
```

La evidencia (`.log` con fecha y hora y `.json`) queda en `docs/evidencia/seguridad/`. Guardar
también la consola de `mosquitto -v`, que muestra los `Denied PUBLISH`.
