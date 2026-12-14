"""Cliente para llamar a OTROS servicios de la ciudad (sesiones 2, 7 y 10):
plazo de 2 s, reintentos con espera exponencial y jitter SOLO si la llamada es idempotente,
cortacircuitos por dependencia y token de servicio en caché."""
import random
import threading
import time
import uuid

import httpx
import jwt

from app import config
from app.comun.registro import id_peticion

# P02: UN cliente HTTP compartido (seguro entre hilos) con conexiones reutilizadas. httpx.request() crea un
# cliente nuevo en cada llamada (carga los certificados TLS y abre otra conexión): el outbox no pasaba de
# ~10 eventos/s y, con miles de avisos, se quedaban miles de eventos pendientes (pruebas/ensayo.py).
_http = httpx.Client(limits=httpx.Limits(max_connections=64, max_keepalive_connections=16))

_token = {"valor": None, "hasta": 0.0}
_cerrojo = threading.Lock()


def token_servicio() -> str:
    with _cerrojo:
        if _token["valor"] and time.time() < _token["hasta"] - 60:
            return _token["valor"]
        r = _http.post(f"{config.IDENTIDAD_URL}/v1/tokens", timeout=2,
                       json={"usuario": config.SERVICIO_USUARIO, "clave": config.SERVICIO_CLAVE})
        r.raise_for_status()
        d = r.json()
        # P02: la caducidad se lee del propio token («exp», segundos UNIX, confirmado por P01). «expira_en»
        # no tiene formato fijado en el contrato: si fuera una fecha, no renovaríamos nunca el token.
        exp = jwt.decode(d["token"], options={"verify_signature": False}).get("exp")
        _token.update(valor=d["token"], hasta=float(exp) if exp else time.time() + 900)
        return _token["valor"]


class CircuitoAbierto(Exception):
    pass


class Cortacircuitos:
    """Cerrado → (5 fallos seguidos) → abierto 30 s → semiabierto (1 prueba) → cerrado o abierto."""

    def __init__(self, fallos=5, espera=30.0):
        self.fallos_max, self.espera = fallos, espera
        self.fallos, self.abierto_hasta, self.lock = 0, 0.0, threading.Lock()

    def permitir(self):
        with self.lock:
            if time.time() < self.abierto_hasta:
                raise CircuitoAbierto()

    def exito(self):
        with self.lock:
            self.fallos = 0

    def fallo(self):
        with self.lock:
            self.fallos += 1
            if self.fallos >= self.fallos_max:
                self.abierto_hasta = time.time() + self.espera
                self.fallos = self.fallos_max - 1   # semiabierto al vencer: un fallo más lo reabre

    @property
    def estado(self):
        return "abierto" if time.time() < self.abierto_hasta else "cerrado"


_circuitos: dict[str, Cortacircuitos] = {}


def circuito(servicio: str) -> Cortacircuitos:
    return _circuitos.setdefault(servicio, Cortacircuitos())


def llamar(servicio: str, metodo: str, ruta: str, json=None, clave: str | None = None, intentos: int = 3, plazo: float = 2.0):
    """Llama a otro servicio. Devuelve httpx.Response (también 4xx: es una respuesta válida).
    Lanza CircuitoAbierto o httpx.HTTPError si no se pudo hablar con él."""
    base = config.url_de(servicio)
    if not base:
        raise RuntimeError(f"sin URL para {servicio}: define URL_{servicio.upper().replace('-', '_')} o CIUDAD_JSON")
    idempotente = metodo.upper() in ("GET", "PUT", "DELETE") or clave is not None
    if metodo.upper() == "POST" and clave is None:
        intentos = 1                      # un POST sin clave NO se repite (sesión 10, TODO 4)
    cab = {"Authorization": f"Bearer {token_servicio()}", "X-Request-Id": id_peticion() or uuid.uuid4().hex}
    if clave:
        cab["Idempotency-Key"] = clave
    cc = circuito(servicio)
    ultimo = None
    for n in range(intentos):
        cc.permitir()
        try:
            r = _http.request(metodo, base + ruta, json=json, headers=cab, timeout=plazo)
            if r.status_code >= 500 or r.status_code == 429:
                raise httpx.HTTPStatusError("servidor", request=r.request, response=r)
            if r.status_code == 401:
                # P02 (arreglo común de la clase): el token guardado ya no vale (caducado o Identidad
                # reiniciada con otra clave): la próxima llamada pide otro
                _token["valor"] = None
            cc.exito()
            return r
        except httpx.HTTPError as e:
            cc.fallo()
            ultimo = e
            if not idempotente or n == intentos - 1:
                break
            time.sleep(min(2.0, 0.1 * 2 ** n) * random.uniform(0.5, 1.5))   # espera exponencial con jitter
    raise ultimo
