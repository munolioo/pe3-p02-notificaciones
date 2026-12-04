"""Pruebas sin red: firmamos tokens con una clave de prueba y la metemos en la caché de JWKS."""
import os
import tempfile
import time

os.environ.setdefault("DB_RUTA", os.path.join(tempfile.mkdtemp(), "prueba.db"))

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from app.comun import auth
from app.main import app

CLAVE = rsa.generate_private_key(public_exponent=65537, key_size=2048)
auth._cache.update(claves={"test": CLAVE.public_key()}, hasta=time.time() + 10**6)


def token(sub="ana", rol="ciudadano", exp=900):
    ahora = int(time.time())
    return jwt.encode({"sub": sub, "rol": rol, "iat": ahora, "exp": ahora + exp}, CLAVE, algorithm="RS256",
                      headers={"kid": "test"})


def cab(sub="ana", rol="ciudadano", **extra):
    return {"Authorization": f"Bearer {token(sub, rol)}", **extra}


@pytest.fixture(scope="session")
def cli():
    with TestClient(app) as c:
        yield c
