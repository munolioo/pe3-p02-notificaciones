"""Eventos entre servicios con outbox (sesión 8): primero se guardan EN LA MISMA transacción que el
cambio de negocio; un hilo los envía después, con reintentos, hasta recibir 2xx. El receptor descarta repetidos."""
import json
import logging
import threading
import time
import uuid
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


def _enviar_pendientes():
    with db.lectura() as c:
        filas = c.execute("SELECT * FROM outbox WHERE enviado=0 AND proximo<=? ORDER BY rowid LIMIT 20",
                          (time.time(),)).fetchall()
    for f in filas:
        try:
            r = cliente.llamar(f["destino"], "POST", "/v1/eventos", json=json.loads(f["cuerpo"]),
                               clave=f["id"], intentos=1)
            ok = r.status_code < 300
        except Exception:
            ok = False
        with db.transaccion() as c:
            if ok:
                c.execute("UPDATE outbox SET enviado=1 WHERE id=?", (f["id"],))
            else:
                espera = min(60, 2 ** f["intentos"])
                c.execute("UPDATE outbox SET intentos=intentos+1, proximo=? WHERE id=?", (time.time() + espera, f["id"]))


def arrancar_envio(intervalo: float = 1.0):
    def bucle():
        while True:
            try:
                _enviar_pendientes()
            except Exception as e:                 # nunca dejar morir el hilo
                log.warning("outbox: %s", e)
            time.sleep(intervalo)
    threading.Thread(target=bucle, daemon=True, name="outbox").start()


def pendientes() -> int:
    with db.lectura() as c:
        return c.execute("SELECT COUNT(*) FROM outbox WHERE enviado=0").fetchone()[0]
