"""Un «servicio de la ciudad» de mentira que recibe nuestros eventos (hace de banco en las pruebas).
Cuenta las llamadas y los ids distintos: así se ve que el outbox no pierde (todos llegan) y que el
receptor puede deduplicar (puede haber llamadas repetidas, pero los ids son los mismos)."""
import os
import sqlite3

from fastapi import FastAPI, Header, HTTPException

app = FastAPI()
RUTA = os.environ.get("RECEPTOR_DB", "receptor.db")


def con():
    c = sqlite3.connect(RUTA, timeout=10, isolation_level=None)
    c.execute("CREATE TABLE IF NOT EXISTS ev (id TEXT, tipo TEXT)")
    return c


@app.post("/v1/eventos")
def recibir(evento: dict, authorization: str = Header(default="")):
    if not authorization.startswith("Bearer "):
        raise HTTPException(401, {"error": "sin_token", "detalle": ""})
    c = con()
    c.execute("INSERT INTO ev VALUES (?,?)", (evento["id"], evento["tipo"]))
    c.close()
    return {"estado": "procesado"}


@app.get("/recibidos")
def recibidos():
    c = con()
    llamadas, unicos = c.execute("SELECT COUNT(*), COUNT(DISTINCT id) FROM ev").fetchone()
    por_tipo = dict(c.execute("SELECT tipo, COUNT(DISTINCT id) FROM ev GROUP BY tipo").fetchall())
    c.close()
    return {"llamadas": llamadas, "unicos": unicos, "por_tipo": por_tipo}
