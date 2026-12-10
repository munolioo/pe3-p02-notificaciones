"""Eventos entre servicios con outbox (sesión 8): primero se guardan EN LA MISMA transacción que el
cambio de negocio; un hilo los envía después, con reintentos, hasta recibir 2xx. El receptor descarta repetidos."""
import json
import logging
import os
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


def _enviar_pendientes() -> int:
    # P02: lotes de 100 (la plantilla, 20). Devuelve cuántos ha tratado para no dormir si quedan más.
    with db.lectura() as c:
        filas = c.execute("SELECT * FROM outbox WHERE enviado=0 AND proximo<=? ORDER BY rowid LIMIT 100",
                          (time.time(),)).fetchall()
    for f in filas:
        codigo = None
        try:
            r = cliente.llamar(f["destino"], "POST", "/v1/eventos", json=json.loads(f["cuerpo"]),
                               clave=f["id"], intentos=1)
            codigo = r.status_code
        except Exception:
            pass
        with db.transaccion() as c:
            if codigo is not None and codigo < 300:
                c.execute("UPDATE outbox SET enviado=1 WHERE id=?", (f["id"],))
            elif codigo is not None and 400 <= codigo < 500:
                # P02: el destino lo RECHAZA (400, 403, 404…): reintentar no lo arreglará y el outbox no
                # se vaciaría nunca. Se marca como descartado (2) y queda en el registro. (429 y 5xx sí
                # se reintentan: cliente.llamar los convierte en excepción.)
                c.execute("UPDATE outbox SET enviado=2 WHERE id=?", (f["id"],))
                log.warning("outbox: evento rechazado", extra={"extra_json": {"destino": f["destino"], "codigo": codigo,
                                                                              "evento": f["id"]}})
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
            time.sleep(0.05 if n == 100 else intervalo)    # P02: si quedan más, seguir
    threading.Thread(target=bucle, daemon=True, name="outbox").start()


def pendientes() -> int:
    with db.lectura() as c:
        return c.execute("SELECT COUNT(*) FROM outbox WHERE enviado=0").fetchone()[0]
