"""Autenticación: tokens RS256 de Identidad verificados EN LOCAL con su clave pública (JWKS).
Las claves se guardan en caché: si Identidad cae, los tokens ya emitidos siguen valiendo."""
import threading
import time

import httpx
import jwt
from fastapi import Depends, Header, HTTPException

from app import config

_cache = {"claves": {}, "hasta": 0.0}
_cerrojo = threading.Lock()
TTL = 600  # 10 minutos


def _cargar_jwks(forzar=False):
    with _cerrojo:
        if not forzar and time.time() < _cache["hasta"] and _cache["claves"]:
            return _cache["claves"]
        try:
            r = httpx.get(f"{config.IDENTIDAD_URL}/.well-known/jwks.json", timeout=2)
            r.raise_for_status()
            claves = {k["kid"]: jwt.algorithms.RSAAlgorithm.from_jwk(k) for k in r.json()["keys"]}
            _cache.update(claves=claves, hasta=time.time() + TTL)
        except Exception:
            # Identidad no responde: seguimos con las claves que teníamos (modo degradado)
            _cache["hasta"] = time.time() + 30
        return _cache["claves"]


def verificar(token: str) -> dict:
    try:
        kid = jwt.get_unverified_header(token).get("kid")
    except jwt.PyJWTError:
        raise HTTPException(401, {"error": "token_no_valido", "detalle": "cabecera ilegible"})
    claves = _cargar_jwks()
    if kid not in claves:                      # ¿clave rotada? (sesión: rotación de Identidad)
        claves = _cargar_jwks(forzar=True)
    if kid not in claves:
        raise HTTPException(401, {"error": "token_no_valido", "detalle": "clave desconocida"})
    try:
        return jwt.decode(token, claves[kid], algorithms=["RS256"], options={"require": ["exp", "sub"]})
    except jwt.ExpiredSignatureError:
        raise HTTPException(401, {"error": "token_caducado", "detalle": "pide otro a Identidad"})
    except jwt.PyJWTError as e:
        raise HTTPException(401, {"error": "token_no_valido", "detalle": str(e)})


def usuario_actual(authorization: str = Header(default="")) -> dict:
    if not authorization.startswith("Bearer "):
        raise HTTPException(401, {"error": "sin_token", "detalle": "falta Authorization: Bearer <token>"})
    return verificar(authorization[7:])


def con_rol(*roles):
    """Dependencia: exige uno de estos roles (ciudadano, profesional, servicio, inspector)."""
    def comprobar(u: dict = Depends(usuario_actual)):
        if roles and u.get("rol") not in roles:
            raise HTTPException(403, {"error": "rol_no_permitido", "detalle": f"hace falta {', '.join(roles)}"})
        return u
    return comprobar
