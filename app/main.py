"""Servicio de la ciudad. Lo común (salud, info, métricas, auditoría, eventos) está aquí y NO se toca
(P02: salvo los arreglos marcados con «P02», explicados en docs/ADR-04-hallazgos-ensayo.md);
lo vuestro va en app/dominio.py (sustituid el ejemplo por los endpoints de vuestra ficha)."""
import logging
from datetime import datetime
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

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


# P02: StarletteHTTPException (la clase madre) para que también 404 de ruta inexistente y 405 salgan como
# {error, detalle}; con HTTPException de FastAPI salían como {"detail": ...}, fuera del contrato común.
@app.exception_handler(StarletteHTTPException)
async def _http(request: Request, e: StarletteHTTPException):
    nombres = {404: "no_existe", 405: "metodo_no_permitido"}
    cuerpo = e.detail if isinstance(e.detail, dict) else {"error": nombres.get(e.status_code, "error"), "detalle": str(e.detail)}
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
async def vivo():
    return {"estado": "vivo"}


# P02: «async def» para que la sonda NO haga cola detrás de los POST en el grupo de hilos (con 30 clientes
# veía un p99 de 2 s). Un SELECT 1 en SQLite (WAL) no espera a nadie, así que no bloquea el bucle.
@app.get("/salud/listo")
async def listo():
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
    # P02: tipos y tamaños (antes, un id o tipo lista/objeto daba 500 y un id null no se deduplicaba)
    for campo in ("id", "tipo", "origen"):
        if not isinstance(evento[campo], str) or not 1 <= len(evento[campo]) <= 200:
            raise HTTPException(400, {"error": "evento_no_valido", "detalle": f"{campo}: texto de 1 a 200 caracteres"})
    try:                                          # P02: «fecha» es obligatoria en el contrato (date-time)
        datetime.fromisoformat(str(evento.get("fecha", "")).replace("Z", "+00:00"))
    except ValueError:
        raise HTTPException(400, {"error": "evento_no_valido", "detalle": "fecha: falta o no es ISO 8601"})
    if not isinstance(evento["datos"], dict):
        raise HTTPException(400, {"error": "evento_no_valido", "detalle": "datos: tiene que ser un objeto"})
    # P02: el origen lo escribe quien envía: un servicio solo puede mandar eventos con su propio nombre.
    # Es el arreglo común de la clase (PR #75, 14/12), igual que en su main.py: si no, cualquiera con cuenta
    # de servicio podría hacerse pasar por el 112 y colar avisos de prioridad alta.
    if u["rol"] == "servicio" and u["sub"] != f"servicio-{evento['origen']}":
        raise HTTPException(403, {"error": "origen_no_permitido", "detalle": f"{u['sub']} no puede enviar como {evento['origen']}"})
    with db.transaccion() as c:
        if not eventos.registrar_recibido(c, evento):
            return {"estado": "repetido"}          # ya procesado: 200 sin repetir el efecto
        dominio.al_recibir_evento(c, evento)
    return {"estado": "procesado"}


app.include_router(dominio.router)
