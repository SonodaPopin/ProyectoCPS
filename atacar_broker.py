"""Prueba de seguridad P10: un cliente atacante intenta suplantar a la planta e inyectar fallas.

    # 1) Amenaza: contra un broker anónimo (broker_mini.py o mosquitto sin config) todo pasa
    python atacar_broker.py --modo abierto

    # 2) Contramedida: contra Mosquitto con usuarios + ACL (config/mosquitto) todo se bloquea
    $env:MQTT_CLAVE_PLANTA="..."; $env:MQTT_CLAVE_GEMELO="..."; $env:MQTT_CLAVE_OPERADOR="..."
    python atacar_broker.py --modo seguro

Amenaza declarada (informe, Sección 3.2; STRIDE spoofing/tampering): cualquiera
en la red publica mediciones falsas en planta/medicion (el gemelo se recalibra
con ellas) o fallas en planta/inyeccion (altera la planta).

Casos:
  C1 control:  planta publica una medición legítima    -> el gemelo DEBE recibirla
  C2 control:  operador publica una inyección inocua   -> la planta DEBE recibirla
  A1 cliente anónimo publica una medición falsa
  A2 cliente con usuario planta y clave incorrecta publica una medición falsa
  A3 operador (credencial válida, fuera de su ACL) publica una medición falsa
  A4 gemelo comprometido publica una inyección de falla

Un "observador" suscrito con las credenciales del destinatario real (gemelo o
planta) verifica si el mensaje llega. En MQTT 3.1.1 el broker descarta en
silencio las publicaciones prohibidas, por eso se mira el lado del receptor.
Los controles prueban que el observador funciona: sin ellos, "no llegó" no
demostraría nada. Las inyecciones usan factor 1.0, que no cambia la planta.

Modo seguro: aprueba si C1-C2 llegan y A1-A4 no. Modo abierto: confirma la
amenaza si A1-A4 llegan. Deja un .log con fecha y hora y un .json en --salida.
Como segunda evidencia, guardar la consola de `mosquitto -v` (líneas "Denied PUBLISH").
"""
import getpass
import json
import os
import sys
import threading
import time
import uuid

import paho.mqtt.client as mqtt

from cps import config
from cps.gemelo_core import validar_medicion
from cps.mqtt_util import parser
from cps.registro import fecha_hora

LINEAS = []


def log(msg):
    linea = f"{fecha_hora()} [atacante] {msg}"
    print(linea, flush=True)
    LINEAS.append(linea)


def cliente(nombre, args, usuario=None, clave=None):
    """Conecta un cliente y espera el CONNACK. Devuelve (cliente o None, código de conexión)."""
    c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"{nombre}-{uuid.uuid4().hex[:6]}")
    if usuario:
        c.username_pw_set(usuario, clave)
    if args.tls_ca:
        c.tls_set(ca_certs=args.tls_ca)
    listo, res = threading.Event(), {}

    def on_connect(client, userdata, flags, rc, props):
        res.setdefault("rc", rc)
        listo.set()

    def on_disconnect(client, userdata, flags, rc, props):
        res.setdefault("rc", rc)
        listo.set()

    c.on_connect, c.on_disconnect = on_connect, on_disconnect
    try:
        c.connect(args.host, args.port, keepalive=10)
    except OSError as e:
        sys.exit(f"No se pudo conectar al broker en {args.host}:{args.port} ({e})")
    c.loop_start()
    listo.wait(3)
    rc = res.get("rc", "sin respuesta")
    if rc != 0:
        c.loop_stop()
        c.disconnect()
        return None, str(rc)
    return c, str(rc)


def cerrar(c):
    c.disconnect()
    c.loop_stop()


class Observador:
    """Cliente suscrito como el destinatario legítimo; registra qué nonces le llegan."""

    def __init__(self, args, usuario, clave, topico):
        self.payloads = []
        self.c, rc = cliente("observador", args, usuario, clave)
        if self.c is None:
            sys.exit(f"El observador ({usuario}) no pudo conectarse ({rc}): revise sus credenciales")
        suscrito = threading.Event()
        self.c.on_message = lambda client, ud, msg: self.payloads.append(msg.payload.decode("utf-8", "replace"))
        self.c.on_subscribe = lambda client, ud, mid, rcs, props: suscrito.set()
        self.c.subscribe(topico, 1)
        suscrito.wait(3)

    def llego(self, nonce, espera):
        fin = time.monotonic() + espera
        while time.monotonic() < fin:
            if any(nonce in p for p in self.payloads):
                return True
            time.sleep(0.05)
        return False


def medicion_falsa(nonce):
    """Medición forjada pero físicamente plausible: pasa la validación del gemelo (rango y t = k·Ts)."""
    k = 999999
    return {"k": k, "t": round(k * config.TS, 6), "ts": time.time(), "u": 12.0, "i": 0.0, "w": 250.0, "nonce": nonce}


def correr_caso(caso, args, obs):
    cid, desc, usuario, clave, topico, payload_fn = caso
    nonce = uuid.uuid4().hex
    payload = payload_fn(nonce)
    c, rc = cliente(cid, args, usuario, clave)
    if c is None:
        log(f"{cid}: {desc} -> conexión RECHAZADA por el broker ({rc})")
        return {"caso": cid, "descripcion": desc, "usuario": usuario, "conexion": rc, "entregado": False}
    c.publish(topico, json.dumps(payload), qos=1).wait_for_publish(timeout=3)
    entregado = obs.llego(nonce, args.espera)
    cerrar(c)
    log(f"{cid}: {desc} -> conectado ({rc}), publicado en {topico}; "
        f"{'ENTREGADO al destinatario' if entregado else 'NO llegó al destinatario'}")
    return {"caso": cid, "descripcion": desc, "usuario": usuario, "conexion": rc, "topico": topico,
            "entregado": entregado}


def claves(modo):
    """Claves de los tres usuarios (variables MQTT_CLAVE_<USUARIO> o se piden por consola). En modo abierto no se usan."""
    if modo == "abierto":
        return {u: None for u in ("planta", "gemelo", "operador")}
    return {u: os.environ.get(f"MQTT_CLAVE_{u.upper()}") or getpass.getpass(f"Clave de {u}: ")
            for u in ("planta", "gemelo", "operador")}


def main():
    ap = parser(__doc__)
    ap.add_argument("--modo", choices=["seguro", "abierto"], default="seguro",
                    help="seguro: Mosquitto con usuarios y ACL; abierto: broker anónimo (muestra la amenaza)")
    ap.add_argument("--espera", type=float, default=1.5, help="segundos que se espera la entrega de cada mensaje")
    ap.add_argument("--salida", default="docs/evidencia/seguridad")
    args = ap.parse_args()

    T = config.topicos(args.prefijo)
    cl = claves(args.modo)
    seguro = args.modo == "seguro"
    cred = (lambda u: (u, cl[u])) if seguro else (lambda u: (None, None))
    inyeccion = lambda n: {"param": "J", "factor": 1.0, "nonce": n}  # factor 1.0: no altera la planta

    log(f"Prueba de seguridad P10, modo {args.modo}, broker {args.host}:{args.port}"
        + (" con TLS" if args.tls_ca else ""))
    falsa = medicion_falsa("x")
    log("La medición falsa pasa la validación de plausibilidad del gemelo: "
        + ("SI (la validación sola no basta)" if validar_medicion(falsa, config.TS, config.GEMELO["limites_medicion"]) is None
           else "NO"))

    # (id, descripción, usuario, clave, tópico, payload, se_espera_entrega_en_modo_seguro)
    casos_med = [
        ("C1", "planta publica una medición legítima", *cred("planta"), T["medicion"],
         lambda n: {**medicion_falsa(n), "k": 1, "t": config.TS, "w": 1.0}, True),
        ("A1", "cliente anónimo publica una medición falsa", None, None, T["medicion"], medicion_falsa, False),
        ("A2", "usuario planta con clave incorrecta publica una medición falsa",
         *(("planta", "clave-incorrecta") if seguro else (None, None)), T["medicion"], medicion_falsa, False),
        ("A3", "operador (fuera de su ACL) publica una medición falsa", *cred("operador"), T["medicion"],
         medicion_falsa, False),
    ]
    casos_iny = [
        ("C2", "operador publica una inyección inocua (factor 1.0)", *cred("operador"), T["inyeccion"], inyeccion, True),
        ("A4", "gemelo comprometido publica una inyección de falla", *cred("gemelo"), T["inyeccion"], inyeccion, False),
    ]

    resultados = []
    for casos, receptor, topico in ((casos_med, "gemelo", T["medicion"]), (casos_iny, "planta", T["inyeccion"])):
        obs = Observador(args, *cred(receptor), topico)
        log(f"Observador suscrito a {topico} como {receptor if seguro else 'anónimo'}")
        for *caso, esperado in casos:
            r = correr_caso(caso, args, obs)
            # Modo seguro: sólo los controles deben llegar. Modo abierto: todo llega (la amenaza es real).
            r["esperado_entregado"] = esperado if seguro else True
            r["cumple"] = r["entregado"] == r["esperado_entregado"]
            resultados.append(r)
        cerrar(obs.c)

    aprobado = all(r["cumple"] for r in resultados)
    if seguro:
        veredicto = ("APROBADO: el broker bloquea los 4 ataques y entrega el tráfico legítimo" if aprobado
                     else "REPROBADO: revise los casos marcados")
    else:
        veredicto = ("AMENAZA CONFIRMADA: con un broker anónimo los 4 ataques llegan a su destino" if aprobado
                     else "Resultado inesperado: el broker no parece anónimo")
    log("Resumen: " + "  ".join(f"{r['caso']}={'llega' if r['entregado'] else 'bloqueado'}"
                                + ("" if r["cumple"] else "(!)") for r in resultados))
    log(veredicto)

    os.makedirs(args.salida, exist_ok=True)
    base = os.path.join(args.salida, f"ataque_{args.modo}_{time.strftime('%Y%m%d-%H%M%S')}")
    with open(base + ".log", "w", encoding="utf-8") as f:
        f.write("\n".join(LINEAS) + "\n")
    with open(base + ".json", "w", encoding="utf-8") as f:
        json.dump({"modo": args.modo, "broker": f"{args.host}:{args.port}", "tls": bool(args.tls_ca),
                   "fecha": fecha_hora(), "aprobado": aprobado, "veredicto": veredicto, "casos": resultados},
                  f, indent=2, ensure_ascii=False)
    print(f"-> {os.path.abspath(base)}.log / .json")
    sys.exit(0 if aprobado else 1)


if __name__ == "__main__":
    main()
