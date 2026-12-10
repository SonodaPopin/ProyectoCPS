# Prueba con planta y gemelo en dos PCs

La pauta pide, para S4, "planta y gemelo en equipos separados por red", y la actividad A10 del
informe comprometió medir KPI6 (latencia p99 ≤ 25 ms) y KPI7 (pérdida ≤ 0,1 %) en esa condición.
Esta guía deja la planta en un PC y el broker y el gemelo en otro, conectados por Wi-Fi.

| Equipo | Corre | Usuarios MQTT |
| --- | --- | --- |
| PC1 (con Mosquitto instalado) | Mosquitto, gemelo, dashboard | `gemelo`, `operador` |
| PC2 | planta (y, al final, el atacante opcional) | `planta` |

**Latencia entre dos PCs.** Los relojes de dos equipos no coinciden, así que `lat_red_ms` y
`lat_total_ms` del gemelo (y la latencia que muestra el dashboard) quedan corridas por esa
diferencia. Por eso la planta mide el tiempo de ida y vuelta planta → broker → gemelo → broker →
planta con su propio reloj y lo guarda en `planta_rtt.csv`. `analisis.py` usa su p99 como KPI6. El
RTT es una cota superior de la latencia de ida: si el RTT cumple ≤ 25 ms, la ida también.

Las claves MQTT las escribe cada persona en su consola con `Read-Host`. No se pegan en el chat ni
en archivos.

## 0. Antes de la prueba

1. PC1: los cambios de este commit están en GitHub (`git push`).
2. PC2: Python 3.10 o superior y Git. En una consola:

   ```powershell
   git clone https://github.com/SonodaPopin/ProyectoCPS.git
   cd ProyectoCPS
   python -m pip install -r requirements.txt
   ```

   Si ya estaba clonado: `git pull`.
3. Ambos PCs en la misma red Wi-Fi. La red de la universidad puede aislar a los equipos entre sí;
   en ese caso, usar el hotspot de un teléfono.

## 1. PC1: IP y firewall

Ver la IP del PC1 (línea "Dirección IPv4" del adaptador Wi-Fi, por ejemplo `192.168.43.20`):

```powershell
ipconfig
```

Abrir el puerto 1883 solo para la red local (PowerShell **como administrador**):

```powershell
New-NetFirewallRule -DisplayName "Mosquitto prueba 2 PC" -Direction Inbound -Protocol TCP -LocalPort 1883 -RemoteAddress LocalSubnet -Action Allow
```

Si al iniciar Mosquitto Windows muestra el aviso del firewall, elegir **Permitir acceso**. Si se
cancela, Windows crea una regla que bloquea a Mosquitto y la de arriba no basta.

## 2. PC1: broker

Desde la carpeta del proyecto (las rutas del `.conf` son relativas a ella):

```powershell
& "J:\mosquitto\mosquitto.exe" -c config/mosquitto/mosquitto_2pc.conf
```

Debe decir `Opening ipv4 listen socket on port 1883`. El registro queda también en
`logs/mosquitto_2pc.log`, con la IP de cada cliente que se conecta. Usa el mismo `passwd` y la misma
ACL que la prueba de seguridad.

## 3. PC2: comprobar la conexión

```powershell
Test-NetConnection <IP_PC1> -Port 1883
```

Debe decir `TcpTestSucceeded : True`. Si dice `False`, revisar el firewall del PC1, que ambos estén
en la misma red, o cambiar al hotspot.

## 4. PC1: gemelo y dashboard

Cada uno en su consola, desde la carpeta del proyecto:

```powershell
$env:MQTT_USUARIO = "gemelo"; $env:MQTT_CLAVE = Read-Host "Clave de gemelo"
python gemelo.py --logdir logs/dos_pc
```

```powershell
$env:MQTT_USUARIO = "operador"; $env:MQTT_CLAVE = Read-Host "Clave de operador"
python dashboard.py
```

El gemelo debe decir `conectado a localhost:1883` y `esperando mediciones de la planta...`.

## 5. PC2: planta

```powershell
$env:MQTT_USUARIO = "planta"; $env:MQTT_CLAVE = Read-Host "Clave de planta"
python planta.py --host <IP_PC1> --duracion 420 --logdir logs/dos_pc
```

420 s cubren los cuatro cambios del escenario `demo` (60 s, rampa de 120 a 180 s, 240 s y 300 s) y
sus recalibraciones. La planta se detiene sola; después, Ctrl+C en el gemelo y en el dashboard.

Conviene grabar esta corrida como video de respaldo de la demo, con la fecha visible en pantalla.

## 6. PC1: juntar registros y analizar

Copiar del PC2 al PC1, en `logs/dos_pc/`, los tres archivos de la planta: `planta.csv`,
`planta_eventos.jsonl` y `planta_rtt.csv` (pendrive, OneDrive o similar). Luego, en el PC1:

```powershell
python analisis.py logs/dos_pc
```

Revisar en la salida:

- `Latencia RTT [ms]`: el p99 es el KPI6 y debe quedar ≤ 25 ms.
- `Muestras publicadas / procesadas` y la pérdida: KPI7 ≤ 0,1 %.
- Las líneas `Latencia red` y `Latencia total` no sirven entre dos PCs (dependen de los relojes).

## 7. Guardar la evidencia

Copiar a `docs/evidencia/dos_pc/` el contenido de `logs/dos_pc/` (CSV, JSONL, `metricas.json` y
`figuras/`) y `logs/mosquitto_2pc.log`. Ese registro muestra a la planta conectándose desde la IP del
PC2. Agregar fotos o capturas de ambas pantallas.

## 8. Opcional: ataque desde el PC2

Con la corrida ya terminada (gemelo y planta detenidos, Mosquitto todavía corriendo), lanzar el
cliente atacante desde el otro equipo. No hacerlo durante la corrida: sus mensajes de control
legítimos llegarían al gemelo.

```powershell
$env:MQTT_CLAVE_PLANTA = Read-Host "Clave de planta"
$env:MQTT_CLAVE_GEMELO = Read-Host "Clave de gemelo"
$env:MQTT_CLAVE_OPERADOR = Read-Host "Clave de operador"
python atacar_broker.py --modo seguro --host <IP_PC1>
```

La evidencia queda en `docs/evidencia/seguridad/` del PC2; copiarla también.

## 9. Al terminar

1. Ctrl+C en Mosquitto.
2. Cerrar el puerto (PowerShell como administrador):

   ```powershell
   Remove-NetFirewallRule -DisplayName "Mosquitto prueba 2 PC"
   ```

3. Actualizar las diapositivas 6 (KPI6 y KPI7 medidos en 2 PCs, KPI6 como RTT p99) y 10 (quitar la
   limitación "KPI6–7 medidos en un solo PC").

## Problemas comunes

| Síntoma | Causa probable | Qué hacer |
| --- | --- | --- |
| Planta: `No se pudo conectar al broker` | IP equivocada, firewall del PC1 o red que aísla equipos | Paso 3; usar el hotspot |
| `conexión rechazada por el broker: Not authorized` o `Bad user name or password` | Usuario o clave incorrectos | Volver a escribir la clave con `Read-Host` |
| `planta_rtt.csv` vacío | Gemelo detenido, o Mosquitto iniciado con una ACL anterior a este commit | Iniciar el gemelo antes que la planta; `git pull` y reiniciar Mosquitto |
| El dashboard muestra latencias negativas o de cientos de ms | Relojes de los PCs distintos | Normal entre dos PCs; KPI6 sale del RTT |
| RTT con mediana de pocos ms pero p99 de cientos, en ráfagas (cada muestra 50 ms menos que la anterior) | Algoritmo de Nagle de TCP: los mensajes esperan el ACK del anterior | Ya desactivado (`TCP_NODELAY` en los clientes y `set_tcp_nodelay true` en Mosquitto); si sigue, conectar el PC2 al cargador y quitar el ahorro de energía del Wi-Fi |
