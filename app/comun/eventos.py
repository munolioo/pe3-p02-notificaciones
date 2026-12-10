"""Eventos entre servicios con outbox (sesión 8): primero se guardan EN LA MISMA transacción que el
cambio de negocio; un hilo los envía después, con reintentos, hasta recibir 2xx. El receptor descarta repetidos."""
import json
import logging
import os
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from app import config
from app.comun import cliente, db

log = logging.getLogger("eventos")


def publicar(c, destino: str, tipo: str, datos: dict) -> str:
    """Llamar DENTRO de db.transaccion(), con la conexión del cambio de negocio."""
    eid = uuid.uuid4().hex
    cuerpo = {"id": eid, "tipo": tipo, "origen": config.SERVICIO,
              "fecha": datetime.now(timezone.utc).isoformat(), "datos": datos}
    c.execute("INSERT INTO outbox (id, destino, tipo, cuerpo) VALUES (?,?,?,?)",
              (eid, destino, tipo, json.dumps(cuerpo, ensure_ascii=False)))
    return eid


def registrar_recibido(c, evento: dict) -> bool:
    """True si es nuevo; False si ya lo habíamos procesado (se responde 200 igualmente)."""
    cur = c.execute("INSERT OR IGNORE INTO eventos_recibidos (id, tipo, origen) VALUES (?,?,?)",
                    (evento["id"], evento["tipo"], evento.get("origen", "")))
    return cur.rowcount == 1


LOTE_OUTBOX = int(os.environ.get("LOTE_OUTBOX", "100"))
_envios = ThreadPoolExecutor(8, thread_name_prefix="outbox")


def _enviar_uno(f) -> bool:
    try:
        r = cliente.llamar(f["destino"], "POST", "/v1/eventos", json=json.loads(f["cuerpo"]),
                           clave=f["id"], intentos=1)
        return r.status_code < 300
    except Exception:
        return False


def _enviar_pendientes() -> int:
    """P02: lotes de 100, 8 envíos en paralelo y UNA transacción para apuntar los resultados.
    Antes: 20 por segundo, de uno en uno (con 7.600 avisos quedaron 7.200 eventos pendientes en el ensayo)."""
    with db.lectura() as c:
        filas = c.execute("SELECT * FROM outbox WHERE enviado=0 AND proximo<=? ORDER BY rowid LIMIT ?",
                          (time.time(), LOTE_OUTBOX)).fetchall()
    if not filas:
        return 0
    resultados = list(_envios.map(_enviar_uno, filas))
    with db.transaccion() as c:
        for f, ok in zip(filas, resultados):
            if ok:
                c.execute("UPDATE outbox SET enviado=1 WHERE id=?", (f["id"],))
            else:
                espera = min(60, 2 ** f["intentos"])
                c.execute("UPDATE outbox SET intentos=intentos+1, proximo=? WHERE id=?", (time.time() + espera, f["id"]))
    return len(filas)


def arrancar_envio(intervalo: float = 1.0, forzar: bool = False, puede=None):
    """P02: con ENVIO_EVENTOS=0 (lo ponemos a las réplicas de la API) no se arranca: lo envía SOLO el trabajador
    (forzar=True). Si no, los 4 procesos de la API leían las mismas filas y enviaban cada evento hasta 4 veces."""
    if not forzar and os.environ.get("ENVIO_EVENTOS", "1") == "0":
        log.info("outbox: lo envía el trabajador")
        return

    def bucle():
        while True:
            n = 0
            try:
                if puede is None or puede():          # P02: con dos trabajadores, solo envía el del turno
                    n = _enviar_pendientes()
            except Exception as e:                 # nunca dejar morir el hilo
                log.warning("outbox: %s", e)
            time.sleep(0.05 if n >= LOTE_OUTBOX else intervalo)
    threading.Thread(target=bucle, daemon=True, name="outbox").start()


def pendientes() -> int:
    with db.lectura() as c:
        return c.execute("SELECT COUNT(*) FROM outbox WHERE enviado=0").fetchone()[0]
