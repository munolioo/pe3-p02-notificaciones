"""Arnés de integración SIN Docker: levanta procesos reales en este ordenador.

    identidad falsa :9100 · receptor de eventos («banco») :9200 · api réplica 1 :8101 · api réplica 2 :8102 · trabajador

Las dos réplicas y el trabajador comparten el mismo fichero SQLite, como en la máquina de la ciudad.
`Balanceador` reparte por turnos y, si una réplica no contesta (conexión rechazada), prueba la otra:
lo mismo que hace nginx con `proxy_next_upstream error`.
"""
import itertools
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import httpx

RAIZ = Path(__file__).resolve().parent.parent
PY = sys.executable
PUERTOS = {"identidad": 9100, "receptor": 9200, "api1": 8101, "api2": 8102}


class Ciudad:
    def __init__(self, **entorno):
        self.dir = Path(tempfile.mkdtemp(prefix="p02-"))
        self.env = os.environ | {
            "SERVICIO": "notificaciones", "PAREJA": "P02", "VERSION": "lab",
            "DB_RUTA": str(self.dir / "servicio.db"), "COPIAS_DIR": str(self.dir / "copias"),
            "IDENTIDAD_URL": f"http://127.0.0.1:{PUERTOS['identidad']}",
            "URL_BANCO": f"http://127.0.0.1:{PUERTOS['receptor']}",
            "RECEPTOR_DB": str(self.dir / "receptor.db"),
            "SERVICIO_USUARIO": "servicio-notificaciones", "SERVICIO_CLAVE": "dev",
            "PYTHONUNBUFFERED": "1", "ENVIO_EVENTOS": "0", "EVENTOS_NOTIFICACION_A": "banco",
        } | {k: str(v) for k, v in entorno.items()}
        self.procs: dict[str, subprocess.Popen] = {}

    # ── procesos
    def _orden(self, nombre):
        if nombre == "identidad":
            return [PY, "-m", "uvicorn", "dev.identidad_falsa:app", "--port", str(PUERTOS["identidad"]), "--log-level", "warning"]
        if nombre == "receptor":
            return [PY, "-m", "uvicorn", "pruebas.receptor:app", "--port", str(PUERTOS["receptor"]), "--log-level", "warning"]
        if nombre in ("api1", "api2"):
            return [PY, "-m", "uvicorn", "app.main:app", "--port", str(PUERTOS[nombre]), "--log-level", "warning"]
        if nombre == "trabajador":
            return [PY, "-m", "app.trabajador"]
        raise ValueError(nombre)

    def arrancar(self, nombre, esperar=True):
        log = open(self.dir / f"{nombre}.log", "a", encoding="utf8")
        self.procs[nombre] = subprocess.Popen(self._orden(nombre), cwd=RAIZ, env=self.env, stdout=log,
                                              stderr=subprocess.STDOUT)
        if esperar and nombre in PUERTOS:
            ruta = "/salud/listo"
            if nombre == "receptor":
                ruta = "/recibidos"
            self._esperar(f"http://127.0.0.1:{PUERTOS[nombre]}{ruta}")

    def matar(self, nombre):
        """kill -9: sin avisar, a mitad de lo que esté haciendo."""
        p = self.procs.pop(nombre, None)
        if p:
            p.kill()
            p.wait()

    def _esperar(self, url, plazo=30):
        fin = time.time() + plazo
        while time.time() < fin:
            try:
                if httpx.get(url, timeout=1).status_code < 500:
                    return
            except httpx.HTTPError:
                pass
            time.sleep(0.2)
        raise RuntimeError(f"no arranca: {url}")

    def __enter__(self):
        for n in ("identidad", "receptor", "api1", "api2", "trabajador"):
            self.arrancar(n)
        return self

    def __exit__(self, *exc):
        for n in list(self.procs):
            self.matar(n)
        if os.environ.get("CONSERVAR_LOGS"):
            print("logs en", self.dir)
        else:
            shutil.rmtree(self.dir, ignore_errors=True)

    # ── utilidades
    def token(self, usuario):
        r = httpx.post(f"http://127.0.0.1:{PUERTOS['identidad']}/v1/tokens", json={"usuario": usuario, "clave": "dev"})
        return r.json()["token"]

    def recibidos(self):
        return httpx.get(f"http://127.0.0.1:{PUERTOS['receptor']}/recibidos", timeout=5).json()

    def log(self, nombre):
        return (self.dir / f"{nombre}.log").read_text(encoding="utf8", errors="replace")


class Balanceador:
    """Reparte por turnos entre las réplicas vivas; si la conexión falla, prueba la siguiente (como nginx)."""

    def __init__(self, puertos=(PUERTOS["api1"], PUERTOS["api2"]), plazo=5.0):
        self.bases = [f"http://127.0.0.1:{p}" for p in puertos]
        self.turno = itertools.cycle(range(len(self.bases)))
        self.lock = threading.Lock()
        self.local = threading.local()
        self.plazo = plazo
        self.caida_hasta = {b: 0.0 for b in self.bases}     # como max_fails/fail_timeout de nginx

    def _cliente(self):
        if not hasattr(self.local, "c"):
            self.local.c = httpx.Client(timeout=self.plazo)
        return self.local.c

    def pedir(self, metodo, ruta, **kw) -> httpx.Response:
        with self.lock:
            i = next(self.turno)
        orden = [self.bases[(i + k) % len(self.bases)] for k in range(len(self.bases))]
        ahora = time.time()
        orden.sort(key=lambda b: self.caida_hasta[b] > ahora)        # primero las que no están apartadas
        ultimo = None
        for base in orden:
            try:
                return self._cliente().request(metodo, base + ruta, **kw)
            except (httpx.ConnectError, httpx.RemoteProtocolError, httpx.ReadError) as e:
                ultimo = e          # réplica caída: la apartamos 5 s y probamos la siguiente (proxy_next_upstream)
                self.caida_hasta[base] = time.time() + 5
        raise ultimo

    def get(self, ruta, **kw):
        return self.pedir("GET", ruta, **kw)

    def post(self, ruta, **kw):
        return self.pedir("POST", ruta, **kw)


def esperar_cola_vacia(lb, tok_inspector, plazo=180):
    """Hasta que no quede nada en cola ni eventos por enviar. Devuelve la auditoría final."""
    fin = time.time() + plazo
    while time.time() < fin:
        a = lb.get("/v1/auditoria", headers={"Authorization": f"Bearer {tok_inspector}"}).json()
        if a.get("en_cola") == 0 and a.get("eventos_pendientes") == 0:
            return a
        time.sleep(0.5)
    raise TimeoutError(f"la cola no se vacía: {a}")
