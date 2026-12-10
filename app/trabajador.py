"""El trabajador: un proceso APARTE de la API que vacía la cola (ficha P02, modo degradado).

    python -m app.trabajador          (en compose.yaml es el servicio «trabajador»)

Cada vuelta, en UNA transacción BEGIN IMMEDIATE:
  1. coge hasta LOTE avisos «en_cola» listos, ORDER BY peso DESC, creado (primero la prioridad, luego el más antiguo);
  2. «envía» cada uno (simulado); si sale bien: INSERT en buzón + estado «enviada» + evento notificacion.enviada
     (outbox) en la MISMA transacción; si falla: intentos+1 y espera creciente, o «fallida» al agotar intentos;
  3. COMMIT.
Si el proceso muere antes del COMMIT no ha pasado nada (el aviso sigue en cola); si muere después, ya está
entregado y nadie lo vuelve a coger: como mucho una vez (S8, problema resuelto 1). Además, el buzón tiene
PRIMARY KEY (notificacion_id): ni con un fallo de código podría haber dos copias.
"""
import logging
import os
import random
import signal
import time

from app import analitica, config, copias, dominio
from app.comun import db, eventos, registro

log = logging.getLogger("trabajador")

LOTE = int(os.environ.get("LOTE", "50"))
MAX_INTENTOS = int(os.environ.get("MAX_INTENTOS", "5"))
FALLO_PCT = float(os.environ.get("FALLO_PCT", "0"))          # fallos transitorios simulados (0–1), para el caos
ANALITICA_CADA = float(os.environ.get("ANALITICA_CADA_S", "300"))
COPIA_CADA = float(os.environ.get("COPIA_CADA_S", "300"))
ALERTA_CADA = 5.0
_parar = False


class FalloPermanente(Exception):
    pass


class FalloTransitorio(Exception):
    pass


def enviar_simulado(f):
    """El «proveedor» de SMS/correo/push. Un canal que no existe es un fallo permanente (no se reintenta)."""
    if f["canal"].strip().lower() not in dominio.CANALES:
        raise FalloPermanente(f"canal desconocido: {f['canal'][:40]}")
    if FALLO_PCT and random.random() < FALLO_PCT:
        raise FalloTransitorio("proveedor no disponible (simulado)")


def espera_reintento(intentos: int, peso: int) -> float:
    base = 0.1 if peso == 2 else 0.5           # las altas se reintentan antes
    return min(30.0, base * 2 ** (intentos - 1)) * random.uniform(0.8, 1.2)


def destino_evento(emisor: str) -> str | None:
    """A quién mandar notificacion.enviada/fallida: al servicio que pidió el aviso, si está en la ciudad."""
    nombre = emisor.removeprefix("servicio-")
    if nombre and nombre != config.SERVICIO and config.url_de(nombre):
        return nombre
    return None


def _publicar(c, f, tipo, intentos, motivo=None):
    destino = destino_evento(f["emisor"])
    if destino:
        datos = {"id": f["id"], "destinatario": f["destinatario"], "canal": f["canal"],
                 "prioridad": f["prioridad"], "intentos": intentos}
        if motivo:
            datos["motivo"] = motivo
        eventos.publicar(c, destino, tipo, datos)


def una_vuelta(lote: int = None) -> int:
    """Procesa un lote. Devuelve cuántos avisos ha tocado (0 = no había nada listo)."""
    ahora = time.time()
    with db.transaccion() as c:
        filas = c.execute("SELECT * FROM notificaciones WHERE estado='en_cola' AND proximo<=?"
                          " ORDER BY peso DESC, creado LIMIT ?", (ahora, lote or LOTE)).fetchall()
        for f in filas:
            intentos = f["intentos"] + 1
            try:
                enviar_simulado(f)
            except FalloPermanente as e:
                _marcar_fallida(c, f, intentos, str(e))
            except FalloTransitorio as e:
                if intentos >= MAX_INTENTOS:
                    _marcar_fallida(c, f, intentos, str(e))
                else:
                    c.execute("UPDATE notificaciones SET intentos=?, proximo=?, motivo=? WHERE id=? AND estado='en_cola'",
                              (intentos, time.time() + espera_reintento(intentos, f["peso"]), str(e), f["id"]))
            else:
                t = time.time()
                c.execute("INSERT INTO buzon (notificacion_id, usuario, canal, texto, prioridad, emisor, entregado)"
                          " VALUES (?,?,?,?,?,?,?)",
                          (f["id"], f["destinatario"], f["canal"], f["texto"], f["prioridad"], f["emisor"], t))
                c.execute("UPDATE notificaciones SET estado='enviada', intentos=?, entregado=?, motivo=NULL"
                          " WHERE id=? AND estado='en_cola'", (intentos, t, f["id"]))
                _publicar(c, f, "notificacion.enviada", intentos)
    return len(filas)


def _marcar_fallida(c, f, intentos, motivo):
    c.execute("UPDATE notificaciones SET estado='fallida', intentos=?, motivo=?, entregado=NULL"
              " WHERE id=? AND estado='en_cola'", (intentos, motivo[:200], f["id"]))
    _publicar(c, f, "notificacion.fallida", intentos, motivo[:200])


def latir():
    os.makedirs(os.path.dirname(dominio.LATIDO) or ".", exist_ok=True)
    with open(dominio.LATIDO, "w") as fh:
        fh.write(str(time.time()))


def comprobar_alerta():
    with db.lectura() as c:
        e = dominio.estado_cola(c)
    if e["alerta"]:
        log.warning("ALERTA cola", extra={"extra_json": {"alerta": "cola", **{k: e[k] for k in
                    ("en_cola", "en_cola_alta", "espera_max_alta_s", "motivos")}}})


def _parada(*_):
    global _parar
    _parar = True


def bucle():
    registro.configurar()
    db.crear_esquema(dominio.ESQUEMA)
    eventos.arrancar_envio(forzar=True)     # el outbox lo envía este proceso (las réplicas tienen ENVIO_EVENTOS=0)
    signal.signal(signal.SIGTERM, _parada)
    signal.signal(signal.SIGINT, _parada)
    log.info("trabajador arrancado", extra={"extra_json": {"lote": LOTE, "fallo_pct": FALLO_PCT}})
    prox = {"analitica": time.time() + 10, "copia": time.time() + 30, "alerta": 0.0, "latido": 0.0}
    while not _parar:
        try:
            ahora = time.time()
            if ahora >= prox["latido"]:
                latir(); prox["latido"] = ahora + 2
            if ahora >= prox["alerta"]:
                comprobar_alerta(); prox["alerta"] = ahora + ALERTA_CADA
            if ahora >= prox["analitica"]:
                n = analitica.ejecutar_lote(); prox["analitica"] = ahora + ANALITICA_CADA
                log.info("analitica", extra={"extra_json": {"filas": n}})
            if ahora >= prox["copia"]:
                prox["copia"] = ahora + COPIA_CADA
                log.info("copia", extra={"extra_json": {"fichero": copias.hacer()}})
            if una_vuelta() == 0:
                time.sleep(0.05)               # cola vacía: no machacar la base de datos
        except Exception:
            log.exception("error en el trabajador")   # nunca dejar morir el bucle
            time.sleep(0.5)
    log.info("trabajador parado")


if __name__ == "__main__":
    bucle()
