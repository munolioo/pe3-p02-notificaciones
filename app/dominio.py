"""LO VUESTRO. Este fichero es un EJEMPLO con todas las piezas: sustituidlo por los endpoints de vuestra ficha.

El ejemplo: «registros» de un ciudadano con un importe. Enseña
  · idempotencia (POST con Idempotency-Key, en la misma transacción que el efecto),
  · validación de entradas (pydantic → 400),
  · autorización por objeto (solo el dueño o un inspector → si no, 403),
  · publicar un evento con outbox y recibir eventos de otros,
  · llamar a otro servicio con plazo, reintentos y cortacircuitos, y un modo degradado.
"""
import uuid

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field

from app import config
from app.comun import auth, cliente, eventos
from app.comun.db import lectura
from app.comun.idempotencia import ejecutar_idempotente

router = APIRouter(prefix="/v1")

# Servicios a los que llamáis (de vuestra ficha). Salen en /info y en /salud/listo.
DEPENDENCIAS = ["identidad", "notificaciones"]

ESQUEMA = """
CREATE TABLE IF NOT EXISTS registros (id TEXT PRIMARY KEY, dueno TEXT, texto TEXT, importe_cent INTEGER,
  creado REAL DEFAULT (unixepoch('subsec')));
"""


class NuevoRegistro(BaseModel):
    texto: str = Field(min_length=1, max_length=200)
    importe_cent: int = Field(ge=0, le=10_000_000)        # nada de importes negativos


@router.post("/registros", status_code=201)
def crear(r: NuevoRegistro, idempotency_key: str | None = Header(default=None),
          u: dict = Depends(auth.con_rol("ciudadano", "servicio"))):
    def hacer(c):
        rid = uuid.uuid4().hex[:12]
        c.execute("INSERT INTO registros (id, dueno, texto, importe_cent) VALUES (?,?,?,?)",
                  (rid, u["sub"], r.texto, r.importe_cent))
        # evento para otro servicio: se guarda AQUÍ y se envía después (outbox)
        if config.url_de("notificaciones"):
            eventos.publicar(c, "notificaciones", "registro.creado", {"id": rid, "dueno": u["sub"]})
        return {"id": rid, "dueno": u["sub"], "texto": r.texto, "importe_cent": r.importe_cent}
    return ejecutar_idempotente(idempotency_key, u["sub"], "/v1/registros", r.model_dump(), hacer)


@router.get("/registros/{rid}")
def leer(rid: str, u: dict = Depends(auth.usuario_actual)):
    with lectura() as c:
        f = c.execute("SELECT * FROM registros WHERE id=?", (rid,)).fetchone()
    if not f:
        raise HTTPException(404, {"error": "no_existe", "detalle": rid})
    if f["dueno"] != u["sub"] and u.get("rol") != "inspector":     # autorización POR OBJETO
        raise HTTPException(403, {"error": "no_es_tuyo", "detalle": "solo el dueño o un inspector"})
    return dict(f)


@router.get("/ejemplo/dependencia")
def con_dependencia(u: dict = Depends(auth.usuario_actual)):
    """Llamada a otro servicio con modo degradado: si no responde, contestamos algo útil igualmente."""
    try:
        r = cliente.llamar("notificaciones", "GET", "/salud/listo")
        return {"notificaciones": r.json(), "degradado": False}
    except Exception:
        return {"notificaciones": None, "degradado": True}


def auditoria(c) -> dict:
    """Contadores de vuestra ficha («auditoría»): el profesor los usa para comprobar invariantes."""
    n, total = c.execute("SELECT COUNT(*), COALESCE(SUM(importe_cent),0) FROM registros").fetchone()
    return {"registros": n, "importe_total_cent": total, "eventos_pendientes": eventos.pendientes()}


def al_recibir_evento(c, evento: dict):
    """Se llama UNA vez por id de evento, dentro de una transacción. Haced aquí el efecto."""
    pass
