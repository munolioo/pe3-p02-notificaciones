"""Un «servicio de la ciudad» de mentira que recibe nuestros eventos (hace de banco en las pruebas).
Cuenta las llamadas y los ids distintos: así se ve que el outbox no pierde (todos llegan) y que el
receptor puede deduplicar (puede haber llamadas repetidas, pero los ids son los mismos)."""
import os
import sqlite3
import threading

from fastapi import FastAPI, Header, HTTPException

app = FastAPI()
RUTA = os.environ.get("RECEPTOR_DB", "receptor.db")


_cerrojo = threading.Lock()
_con = None


class _Con:
    """Una sola conexión compartida (con una por petición, en Windows no pasaba de 13 eventos/s y el banco de
    pruebas era el cuello de botella, no nuestro outbox)."""
    def __getattr__(self, nombre):
        global _con
        if _con is None:
            _con = sqlite3.connect(RUTA, timeout=10, isolation_level=None, check_same_thread=False)
            _con.execute("PRAGMA journal_mode=WAL")
            _con.execute("CREATE TABLE IF NOT EXISTS ev (id TEXT, tipo TEXT)")
        return getattr(_con, nombre)


def con():
    return _Con()


FALLAR = os.environ.get("RECEPTOR_FALLA", "")       # fichero: si existe, el receptor responde 500 (caos)


@app.post("/v1/eventos")
def recibir(evento: dict, authorization: str = Header(default="")):
    if FALLAR and os.path.exists(FALLAR):
        raise HTTPException(500, {"error": "caos", "detalle": "receptor roto a propósito"})
    if not authorization.startswith("Bearer "):
        raise HTTPException(401, {"error": "sin_token", "detalle": ""})
    with _cerrojo:
        con().execute("INSERT INTO ev VALUES (?,?)", (evento["id"], evento["tipo"]))
    return {"estado": "procesado"}


@app.get("/recibidos")
def recibidos():
    c = con()
    with _cerrojo:
        llamadas, unicos = c.execute("SELECT COUNT(*), COUNT(DISTINCT id) FROM ev").fetchone()
        por_tipo = dict(c.execute("SELECT tipo, COUNT(DISTINCT id) FROM ev GROUP BY tipo").fetchall())
    return {"llamadas": llamadas, "unicos": unicos, "por_tipo": por_tipo}
