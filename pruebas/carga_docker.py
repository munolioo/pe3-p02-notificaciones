"""Carga a través de nginx con la sonda en otro proceso (como el profesor). Necesita la identidad falsa:
    docker compose --profile dev up -d --wait
    python -m pruebas.carga_docker 5 20 50        # escalones de clientes, 15 s cada uno

Cada cliente usa su propio token (el límite de la API es por usuario). Desde una sola IP, nginx deja
pasar ~50 peticiones/s a /v1 (S10) y el resto recibe 429 en JSON; /salud y /metricas no tienen límite.
"""
import json
import subprocess
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

import httpx

LB, ID, SEGUNDOS = "http://localhost", "http://localhost:9000", 15


def escalon(n):
    toks = [httpx.post(f"{ID}/v1/tokens", json={"usuario": f"servicio-c{i}", "clave": "dev"}).json()["token"] for i in range(n)]
    sonda = subprocess.Popen([sys.executable, "-m", "pruebas.sonda", str(SEGUNDOS), "80"], stdout=subprocess.PIPE, text=True)
    lat, cod, lock, fin = [], {}, threading.Lock(), time.time() + SEGUNDOS

    def bucle(k):
        cli = httpx.Client(timeout=10)
        while time.time() < fin:
            t = time.perf_counter()
            try:
                s = cli.post(f"{LB}/v1/notificaciones", json={"destinatario": "u", "canal": "push", "texto": "x", "prioridad": "normal"},
                             headers={"Authorization": f"Bearer {toks[k]}", "Idempotency-Key": uuid.uuid4().hex}).status_code
            except httpx.HTTPError:
                s = "conexion"
            with lock:
                lat.append((time.perf_counter() - t) * 1000)
                cod[s] = cod.get(s, 0) + 1
    with ThreadPoolExecutor(n) as ex:
        list(ex.map(bucle, range(n)))
    lat.sort()
    s = json.loads(sonda.communicate(timeout=60)[0])
    print(f"{n:3} clientes: {sum(cod.values()) / SEGUNDOS:5.0f} pet/s · aceptadas {cod.get(202, 0) / SEGUNDOS:4.0f}/s · "
          f"p50 {lat[len(lat) // 2]:.0f} ms · p99 {lat[int(.99 * len(lat))]:.0f} ms · {cod} · "
          f"sonda {s['disponibilidad_%']} % (p99 {s['p99_ms']} ms)", flush=True)
    return s["disponibilidad_%"] == 100 and not any(k == "conexion" or (isinstance(k, int) and k >= 500) for k in cod)


if __name__ == "__main__":
    oks = [escalon(int(n)) for n in (sys.argv[1:] or ["5", "20", "50"])]
    sys.exit(0 if all(oks) else 1)
