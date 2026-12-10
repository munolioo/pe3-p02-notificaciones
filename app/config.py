"""Configuración: SOLO por variables de entorno (Twelve-Factor, sesión 11)."""
import json
import os

SERVICIO = os.environ.get("SERVICIO", "ejemplo")             # identidad, banco, hospital…
PAREJA = os.environ.get("PAREJA", "P00")
VERSION = os.environ.get("VERSION", "v1")
DB_RUTA = os.environ.get("DB_RUTA", "/data/servicio.db")     # volumen compartido por las réplicas
LIMITE_RPS = float(os.environ.get("LIMITE_RPS", "20"))       # peticiones por segundo por cliente

# Dónde está cada servicio de la ciudad. En AWS lo da el profesor (ciudad.json); en local, la identidad falsa.
_CIUDAD = os.environ.get("CIUDAD_JSON", "")

# P02: no sabemos qué forma exacta tendrá el ciudad.json del profesor. Si no la entendiéramos, no
# encontraríamos a Identidad y TODO daría 401. Aceptamos las formas razonables y lo normalizamos a
# {"identidad": "http://…", "banco": "http://…", …}. Formas aceptadas (y combinaciones):
#   {"identidad": "http://ip:80"} · {"P01": {"url": "…"}} · {"servicios": {…}} · [{"servicio": "banco", "url": "…"}]
#   {"P04_banco": {"host": "10.0.0.4", "puerto": 80}} · URLs sin «http://» · barras finales
NOMBRES = {"p01": "identidad", "p02": "notificaciones", "p03": "pagos", "p04": "banco", "p05": "hacienda",
           "p06": "hospital", "p07": "aseguradora", "p08": "emergencias"}
SINONIMOS = {"identidad_digital": "identidad", "pasarela": "pagos", "pasarela_de_pagos": "pagos", "pago": "pagos",
             "agencia_tributaria": "hacienda", "aeat": "hacienda", "aseguradora_de_salud": "aseguradora",
             "112": "emergencias", "centro_de_emergencias": "emergencias", "emergencias_112": "emergencias",
             "notificacion": "notificaciones"}
_CLAVES_URL = ("url", "base_url", "base", "url_base", "direccion", "endpoint")
_CLAVES_NOMBRE = ("servicio", "nombre", "name", "service", "id", "grupo", "pareja")


def _nombre(clave) -> str | None:
    k = str(clave).strip().lower().replace("-", "_").replace(" ", "_")
    if k in NOMBRES.values():
        return k
    if k in SINONIMOS:
        return SINONIMOS[k]
    if k[:3] in NOMBRES and (len(k) == 3 or k[3] in "_."):
        return NOMBRES[k[:3]]
    for trozo in k.split("_"):
        if trozo in NOMBRES.values() or trozo in SINONIMOS:
            return SINONIMOS.get(trozo, trozo)
    return None


def _url(valor) -> str | None:
    if isinstance(valor, dict):
        for k in _CLAVES_URL:
            if isinstance(valor.get(k), str):
                return _url(valor[k])
        host = valor.get("host") or valor.get("ip")
        if isinstance(host, str):
            puerto = valor.get("puerto") or valor.get("port")
            return _url(f"{host}:{puerto}" if puerto else host)
        return None
    if isinstance(valor, str) and valor.strip():
        v = valor.strip().rstrip("/")
        return v if "://" in v else "http://" + v
    return None


def normalizar_ciudad(datos) -> dict:
    salida = {}
    if isinstance(datos, list):
        for item in datos:
            if isinstance(item, dict):
                nombre = next((_nombre(item[k]) for k in _CLAVES_NOMBRE if k in item and _nombre(item[k])), None)
                if nombre and (u := _url(item)):
                    salida.setdefault(nombre, u)
        return salida
    if not isinstance(datos, dict):
        return salida
    for clave, valor in datos.items():
        nombre = _nombre(clave)
        if nombre and (u := _url(valor)):
            salida.setdefault(nombre, u)
        elif isinstance(valor, (dict, list)) and not nombre:     # envoltorio: {"servicios": {…}}
            for n, u in normalizar_ciudad(valor).items():
                salida.setdefault(n, u)
    return salida


def _leer_ciudad(ruta: str) -> dict:
    if not ruta or not os.path.exists(ruta) or os.path.isdir(ruta):
        return {}
    try:
        with open(ruta, encoding="utf-8-sig") as f:
            return normalizar_ciudad(json.load(f))
    except Exception as e:                                      # nunca tumbar el arranque por esto
        print(json.dumps({"nivel": "ERROR", "msg": f"ciudad.json ilegible: {e}"}), flush=True)
        return {}


CIUDAD = _leer_ciudad(_CIUDAD)
# P02: «or» en vez de valor por defecto: una línea «IDENTIDAD_URL=» vacía en .env no debe tapar ciudad.json
IDENTIDAD_URL = os.environ.get("IDENTIDAD_URL") or CIUDAD.get("identidad") or "http://localhost:9000"

# Cuenta de servicio con la que este servicio pide tokens para llamar a otros
SERVICIO_USUARIO = os.environ.get("SERVICIO_USUARIO", f"servicio-{SERVICIO}")
SERVICIO_CLAVE = os.environ.get("SERVICIO_CLAVE", "dev")


def url_de(servicio: str) -> str:
    """URL base de otro servicio: variable URL_<SERVICIO> o ciudad.json."""
    return os.environ.get("URL_" + servicio.upper().replace("-", "_")) or CIUDAD.get(servicio, "")
