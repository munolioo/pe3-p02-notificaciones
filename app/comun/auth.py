"""Autenticación: tokens RS256 de Identidad verificados EN LOCAL con su clave pública (JWKS).
Las claves se guardan en caché: si Identidad cae, los tokens ya emitidos siguen valiendo."""
import json
import os
import threading
import time

import jwt
from fastapi import Depends, Header, HTTPException

from app import config

_cache = {"claves": {}, "hasta": 0.0, "forzado": 0.0, "refrescando": False}
_cerrojo = threading.Lock()
TTL = float(os.environ.get("JWKS_TTL", "600"))  # 10 minutos (configurable para las pruebas)
FORZAR_CADA = 10.0   # P02: como mucho una recarga forzada (kid desconocido) cada 10 s
# P02: copia en disco de las últimas claves buenas. Sin ella, una réplica que se reinicia mientras Identidad
# está caída no tiene claves y rechaza TODOS los tokens con 401 (lo vimos en pruebas/ensayo.py).
COPIA_JWKS = os.path.join(os.path.dirname(config.DB_RUTA) or ".", "jwks_cache.json")


def _get(url):
    """P02: con el cliente HTTP compartido de cliente.py: crear uno por llamada carga los certificados TLS,
    retiene el GIL y frenaba ~300 ms a las peticiones que estaban en marcha (lo vio pruebas/ensayo.py)."""
    from app.comun.cliente import _http
    return _http.get(url, timeout=2)


def _parsear(jwks: dict) -> dict:
    return {k["kid"]: jwt.algorithms.RSAAlgorithm.from_jwk(k) for k in jwks["keys"]}


def _guardar_copia(jwks: dict):
    try:
        tmp = COPIA_JWKS + ".tmp"
        with open(tmp, "w", encoding="utf8") as f:
            json.dump(jwks, f)
        os.replace(tmp, COPIA_JWKS)
    except OSError:
        pass


def _leer_copia() -> dict:
    try:
        with open(COPIA_JWKS, encoding="utf8") as f:
            return _parsear(json.load(f))
    except Exception:
        return {}


def _refrescar() -> bool:
    """Pide las claves a Identidad SIN tener el cerrojo (nadie espera a la red salvo quien no tiene claves)."""
    try:
        r = _get(f"{config.IDENTIDAD_URL}/.well-known/jwks.json")
        r.raise_for_status()
        jwks = r.json()
        claves = _parsear(jwks)
    except Exception:
        with _cerrojo:
            _cache["hasta"] = time.time() + 30          # Identidad no responde: reintentar en 30 s
        return False
    with _cerrojo:
        _cache.update(claves=claves, hasta=time.time() + TTL)
    _guardar_copia(jwks)
    return True


def _refrescar_en_segundo_plano():
    with _cerrojo:
        if _cache.get("refrescando"):
            return
        _cache["refrescando"] = True

    def tarea():
        try:
            _refrescar()
        finally:
            _cache["refrescando"] = False
    threading.Thread(target=tarea, daemon=True, name="jwks").start()


def _cargar_jwks(forzar=False):
    """P02: «servir lo viejo y refrescar detrás». Antes, al caducar la caché, una petición iba a Identidad
    (plazo 2 s) CON el cerrojo cogido y todas las demás esperaban: con Identidad lenta, parones de 2 s."""
    ahora = time.time()
    with _cerrojo:
        claves, vigente = _cache["claves"], ahora < _cache["hasta"]
        if forzar:
            if ahora - _cache["forzado"] < FORZAR_CADA:
                forzar = False          # un token con kid inventado no puede obligarnos a ir a Identidad cada vez
            else:
                _cache["forzado"] = ahora
    if claves and not forzar:
        if not vigente:
            _refrescar_en_segundo_plano()
        return claves
    if not _refrescar() and not _cache["claves"]:
        with _cerrojo:
            _cache["claves"] = _cache["claves"] or _leer_copia()   # arranque en frío con Identidad caída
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
