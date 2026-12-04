"""Middleware: id de petición, métricas RED, límite de peticiones por cliente y tamaño máximo del cuerpo."""
import logging
import threading
import time
import uuid
from collections import defaultdict, deque

import jwt
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

from app import config
from app.comun.registro import fijar_id

log = logging.getLogger("http")
MAX_CUERPO = 64 * 1024   # 64 KB: un cuerpo mayor es un error del cliente (413)


class Metricas:
    def __init__(self, ventana=2000):
        self.lock = threading.Lock()
        self.peticiones = self.errores = self.en_curso = 0
        self.lat = deque(maxlen=ventana)
        self.inicio = time.time()

    def foto(self):
        with self.lock:
            lat = sorted(self.lat)
        pct = lambda p: round(lat[min(len(lat) - 1, int(p * len(lat)))], 1) if lat else 0
        return {"servicio": config.SERVICIO, "version": config.VERSION, "peticiones": self.peticiones,
                "errores_5xx": self.errores, "en_curso": self.en_curso, "p50_ms": pct(0.5), "p99_ms": pct(0.99),
                "segundos_activo": round(time.time() - self.inicio)}


METRICAS = Metricas()


class Cubeta:
    """Cubeta de fichas por cliente: LIMITE_RPS por segundo, ráfagas de hasta 2 × LIMITE_RPS.
    OJO: es por réplica. Con N réplicas el límite real es N veces mayor (para nota: llevadlo a la base de datos o a Redis)."""

    def __init__(self, tasa):
        self.tasa, self.cap = tasa, 2 * tasa
        self.fichas = defaultdict(lambda: [self.cap, time.time()])
        self.lock = threading.Lock()

    def tomar(self, cliente) -> bool:
        with self.lock:
            f, t = self.fichas[cliente]
            ahora = time.time()
            f = min(self.cap, f + (ahora - t) * self.tasa)
            ok = f >= 1
            self.fichas[cliente] = [f - 1 if ok else f, ahora]
            return ok


CUBETA = Cubeta(config.LIMITE_RPS)


def _cliente(request):
    cab = request.headers.get("authorization", "")
    if cab.startswith("Bearer "):
        try:   # solo para repartir el límite; la firma se verifica en el endpoint
            return jwt.decode(cab[7:], options={"verify_signature": False}).get("sub", "anon")
        except jwt.PyJWTError:
            pass
    return request.client.host if request.client else "anon"


class Proteccion(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        rid = request.headers.get("x-request-id") or uuid.uuid4().hex
        fijar_id(rid)
        t0 = time.perf_counter()
        ruta = request.url.path
        if int(request.headers.get("content-length") or 0) > MAX_CUERPO:
            return JSONResponse({"error": "cuerpo_demasiado_grande", "detalle": f"máximo {MAX_CUERPO} bytes"}, 413)
        if ruta.startswith("/v1") and not CUBETA.tomar(_cliente(request)):
            return JSONResponse({"error": "demasiadas_peticiones", "detalle": "baja el ritmo"}, 429,
                                headers={"Retry-After": "1"})
        with METRICAS.lock:
            METRICAS.en_curso += 1
        codigo = 500
        try:
            resp = await call_next(request)
            codigo = resp.status_code
            resp.headers["X-Request-Id"] = rid
            return resp
        finally:
            ms = (time.perf_counter() - t0) * 1000
            with METRICAS.lock:
                METRICAS.en_curso -= 1
                METRICAS.peticiones += 1
                METRICAS.errores += codigo >= 500
                METRICAS.lat.append(ms)
            if not ruta.startswith("/salud"):
                log.info("peticion", extra={"extra_json": {"metodo": request.method, "ruta": ruta,
                                                            "codigo": codigo, "ms": round(ms, 1)}})
