"""Autenticación: tokens RS256 de Identidad verificados EN LOCAL con su clave pública (JWKS).
Las claves se guardan en caché: si Identidad cae, los tokens ya emitidos siguen valiendo."""
import json
import os
import threading
import time
import uuid

import jwt
from fastapi import Depends, Header, HTTPException

from app import config
from app.comun.cliente import _http

_cache = {"claves": {}, "hasta": 0.0, "forzado": 0.0}
_cerrojo = threading.Lock()
TTL = float(os.environ.get("JWKS_TTL", "600"))  # 10 minutos (las pruebas lo acortan)

# P02 · tres cambios sobre la plantilla (los vio pruebas/ensayo.py):
#  1. Copia en disco de las últimas claves buenas. Sin ella, una réplica que arranca con Identidad caída
#     no tiene claves y da 401 a TODOS los tokens.
#  2. Un token con «kid» inventado obliga a recargar; como mucho una recarga así cada 10 s.
#  3. Si las claves han caducado, SOLO un hilo va a Identidad; los demás siguen con las que hay (antes
#     esperaban todos al cerrojo: con Identidad lenta, parones de 2 s para todas las peticiones).
#     Sin claves (réplica recién arrancada) sí esperan, pero al entrar miran si otro hilo ya las trajo:
#     si no, cada uno volvía a pedirlas en fila (con Identidad a 0,8 s, el sexto esperaba más de 5 s).
COPIA = os.path.join(os.path.dirname(config.DB_RUTA) or ".", "jwks_cache.json")
FORZAR_CADA = 10.0


def _pedir_claves():
    r = _http.get(f"{config.IDENTIDAD_URL}/.well-known/jwks.json", timeout=2)
    r.raise_for_status()
    jwks = r.json()
    try:                                                                    # (1) guardar la copia
        tmp = f"{COPIA}.{uuid.uuid4().hex}.tmp"     # nombre único: escriben varias réplicas a la vez
        with open(tmp, "w", encoding="utf8") as f:
            json.dump(jwks, f)
        os.replace(tmp, COPIA)                      # atómico: nadie lee una copia a medias
    except OSError:
        pass
    return jwks


def _cargar_jwks(forzar=False):
    ahora = time.time()
    if forzar and ahora - _cache["forzado"] < FORZAR_CADA:                  # (2)
        forzar = False
    if not forzar and _cache["claves"] and ahora < _cache["hasta"]:
        return _cache["claves"]
    if _cache["claves"] and not _cerrojo.acquire(blocking=False):           # (3) otro hilo ya está en ello
        return _cache["claves"]
    if not _cache["claves"]:
        _cerrojo.acquire()                                                  # sin claves no queda otra que esperar
    try:
        if not forzar and _cache["claves"] and time.time() < _cache["hasta"]:
            return _cache["claves"]                                         # (3) otro hilo ya las trajo
        if forzar:
            _cache["forzado"] = ahora
        try:
            jwks = _pedir_claves()
        except Exception:
            # Identidad no responde: seguimos con las claves que teníamos (modo degradado) o con la copia (1)
            _cache["hasta"] = time.time() + 30
            if _cache["claves"]:
                return _cache["claves"]
            try:
                with open(COPIA, encoding="utf8") as f:
                    jwks = json.load(f)
            except (OSError, ValueError):
                return {}
        claves = {k["kid"]: jwt.algorithms.RSAAlgorithm.from_jwk(k) for k in jwks["keys"]}
        _cache.update(claves=claves, hasta=time.time() + TTL)
        return claves
    finally:
        _cerrojo.release()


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
