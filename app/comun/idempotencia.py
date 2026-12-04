"""Idempotency-Key (sesión 7): la misma clave y el mismo cuerpo → la misma respuesta, sin repetir el efecto.
Uso dentro de un endpoint:

    return ejecutar_idempotente(request_key, u["sub"], "/v1/cuentas", cuerpo, lambda c: crear_cuenta(c, cuerpo))

`hacer(c)` recibe la conexión de la MISMA transacción: el efecto y el registro de la clave van juntos o no van."""
import hashlib
import json

from fastapi import HTTPException
from fastapi.responses import JSONResponse

from app.comun import db


def huella(cuerpo) -> str:
    return hashlib.sha256(json.dumps(cuerpo, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def ejecutar_idempotente(clave: str | None, sub: str, ruta: str, cuerpo: dict, hacer, codigo_ok: int = 201):
    if not clave:
        raise HTTPException(400, {"error": "falta_idempotency_key", "detalle": "este POST exige Idempotency-Key"})
    h = huella(cuerpo)
    with db.transaccion() as c:
        fila = c.execute("SELECT * FROM idempotencia WHERE sub=? AND clave=?", (sub, clave)).fetchone()
        if fila:
            if fila["huella"] != h or fila["ruta"] != ruta:
                raise HTTPException(409, {"error": "clave_reutilizada", "detalle": "misma clave, otra petición"})
            return JSONResponse(json.loads(fila["cuerpo"]), status_code=fila["codigo"],
                                headers={"Idempotent-Replayed": "true"})
        try:
            resultado = hacer(c)          # el efecto, en la misma transacción
            codigo = codigo_ok
        except HTTPException as e:
            if e.status_code >= 500:
                raise                     # los 5xx no se guardan: el cliente puede reintentar
            resultado, codigo = e.detail, e.status_code
        c.execute("INSERT INTO idempotencia (sub, clave, ruta, huella, estado, codigo, cuerpo) VALUES (?,?,?,?,?,?,?)",
                  (sub, clave, ruta, h, "hecho", codigo, json.dumps(resultado, ensure_ascii=False)))
    return JSONResponse(resultado, status_code=codigo)
