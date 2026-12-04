"""Servicio de la ciudad. Lo común (salud, info, métricas, auditoría, eventos) está aquí y NO se toca;
lo vuestro va en app/dominio.py (sustituid el ejemplo por los endpoints de vuestra ficha)."""
import logging
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app import config, dominio
from app.comun import auth, cliente, db, eventos, registro
from app.comun.proteccion import METRICAS, Proteccion

registro.configurar()
log = logging.getLogger("app")



@asynccontextmanager
async def ciclo_de_vida(app):
    db.crear_esquema(dominio.ESQUEMA)
    eventos.arrancar_envio()
    log.info("arrancado")
    yield


app = FastAPI(title=f"{config.SERVICIO} · {config.PAREJA}", version=config.VERSION, lifespan=ciclo_de_vida)
app.add_middleware(Proteccion)


@app.exception_handler(HTTPException)
async def _http(request: Request, e: HTTPException):
    cuerpo = e.detail if isinstance(e.detail, dict) else {"error": "error", "detalle": str(e.detail)}
    return JSONResponse(cuerpo, status_code=e.status_code, headers=getattr(e, "headers", None))


@app.exception_handler(RequestValidationError)
async def _validacion(request: Request, e: RequestValidationError):
    return JSONResponse({"error": "entrada_no_valida", "detalle": str(e.errors()[:3])}, status_code=400)


@app.exception_handler(cliente.CircuitoAbierto)
async def _circuito(request: Request, e):
    return JSONResponse({"error": "dependencia_no_disponible", "detalle": "cortacircuitos abierto"}, 503,
                        headers={"Retry-After": "30"})


@app.exception_handler(Exception)
async def _otro(request: Request, e: Exception):
    log.exception("error no controlado")
    return JSONResponse({"error": "interno", "detalle": "error interno"}, status_code=500)


# ───────────── contrato común (no se toca)
@app.get("/salud/vivo")
def vivo():
    return {"estado": "vivo"}


@app.get("/salud/listo")
def listo():
    try:
        with db.lectura() as c:
            c.execute("SELECT 1").fetchone()
    except Exception as e:
        raise HTTPException(503, {"error": "no_listo", "detalle": f"base de datos: {e}"}, headers={"Retry-After": "5"})
    return {"estado": "listo", "dependencias": {d: cliente.circuito(d).estado for d in dominio.DEPENDENCIAS}}


@app.get("/info")
def info():
    return {"servicio": config.SERVICIO, "pareja": config.PAREJA, "version": config.VERSION,
            "dependencias": dominio.DEPENDENCIAS}


@app.get("/metricas")
def metricas():
    return METRICAS.foto() | {"eventos_pendientes": eventos.pendientes()}


@app.get("/v1/auditoria")
def auditoria(u: dict = Depends(auth.con_rol("inspector"))):
    with db.lectura() as c:
        return {"servicio": config.SERVICIO, **dominio.auditoria(c)}


@app.post("/v1/eventos")
def recibir_evento(evento: dict, u: dict = Depends(auth.con_rol("servicio", "inspector"))):
    for campo in ("id", "tipo", "origen", "datos"):
        if campo not in evento:
            raise HTTPException(400, {"error": "evento_no_valido", "detalle": f"falta {campo}"})
    with db.transaccion() as c:
        if not eventos.registrar_recibido(c, evento):
            return {"estado": "repetido"}          # ya procesado: 200 sin repetir el efecto
        dominio.al_recibir_evento(c, evento)
    return {"estado": "procesado"}


app.include_router(dominio.router)
