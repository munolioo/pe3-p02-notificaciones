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
CIUDAD = json.loads(open(_CIUDAD).read()) if _CIUDAD and os.path.exists(_CIUDAD) else {}
# P02: «or» en vez del valor por defecto de get(): así una línea «IDENTIDAD_URL=» vacía en .env no tapa
# a ciudad.json (con get(), la cadena vacía SÍ cuenta como valor y todo daría 401).
IDENTIDAD_URL = os.environ.get("IDENTIDAD_URL") or CIUDAD.get("identidad", "http://localhost:9000")

# Cuenta de servicio con la que este servicio pide tokens para llamar a otros
SERVICIO_USUARIO = os.environ.get("SERVICIO_USUARIO", f"servicio-{SERVICIO}")
SERVICIO_CLAVE = os.environ.get("SERVICIO_CLAVE", "dev")


def url_de(servicio: str) -> str:
    """URL base de otro servicio: variable URL_<SERVICIO> o ciudad.json."""
    return os.environ.get("URL_" + servicio.upper().replace("-", "_")) or CIUDAD.get(servicio, "")
