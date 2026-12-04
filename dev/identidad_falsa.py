"""Identidad FALSA para desarrollar sin depender de la pareja 1. Mismo contrato: POST /v1/tokens y JWKS.
Acepta cualquier usuario con clave «dev». El rol sale del nombre:
  inspector* → inspector · servicio-* → servicio · medico-*, farmacia-* → profesional · resto → ciudadano
Uso: python dev/identidad_falsa.py   (puerto 9000)"""
import time
import uuid

import jwt
import uvicorn
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

CLAVE = rsa.generate_private_key(public_exponent=65537, key_size=2048)
KID = uuid.uuid4().hex[:8]
app = FastAPI(title="identidad falsa (solo desarrollo)")


def rol_de(usuario: str) -> str:
    if usuario.startswith("inspector"):
        return "inspector"
    if usuario.startswith("servicio-"):
        return "servicio"
    if usuario.startswith(("medico-", "farmacia-")):
        return "profesional"
    return "ciudadano"


class Credencial(BaseModel):
    usuario: str
    clave: str


@app.post("/v1/tokens")
def tokens(c: Credencial):
    if c.clave != "dev":
        raise HTTPException(401, {"error": "credenciales", "detalle": "clave incorrecta"})
    ahora = int(time.time())
    tok = jwt.encode({"sub": c.usuario, "rol": rol_de(c.usuario), "iat": ahora, "exp": ahora + 900},
                     CLAVE, algorithm="RS256", headers={"kid": KID})
    return {"token": tok, "expira_en": 900}


@app.get("/.well-known/jwks.json")
def jwks():
    pub = jwt.algorithms.RSAAlgorithm.to_jwk(CLAVE.public_key(), as_dict=True)
    return {"keys": [pub | {"kid": KID, "alg": "RS256", "use": "sig"}]}


@app.get("/salud/listo")
def listo():
    return {"estado": "listo"}


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=9000)
