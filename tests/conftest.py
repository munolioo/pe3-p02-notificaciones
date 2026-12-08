"""Pruebas sin red: firmamos tokens con una clave de prueba y la metemos en la caché de JWKS."""
import os
import uuid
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


@pytest.fixture(autouse=True)
def _sin_limite():
    """Cada prueba empieza con la cubeta del 429 vacía (las pruebas no son un cliente abusón)."""
    from app.comun.proteccion import CUBETA
    CUBETA.fichas.clear()
    yield


@pytest.fixture
def cola_vacia(cli):
    """Base de datos de dominio vacía: para pruebas que miran el orden o los totales de la cola."""
    from app.comun import db
    with db.transaccion() as c:
        c.execute("DELETE FROM buzon")
        c.execute("DELETE FROM notificaciones")
        c.execute("DELETE FROM outbox")
    yield


def post_aviso(cli, sub="servicio-banco", clave=None, **campos):
    cuerpo = {"destinatario": "ana", "canal": "sms", "texto": "hola", "prioridad": "normal"} | campos
    return cli.post("/v1/notificaciones", json=cuerpo,
                    headers=cab(sub, "servicio", **{"Idempotency-Key": clave or uuid.uuid4().hex}))
