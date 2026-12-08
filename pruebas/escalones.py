"""Carga por escalones (hito S10): ¿dónde está nuestro techo? Como hará el profesor: peticiones legítimas
con cada vez más clientes a la vez. Mezcla: 80 % POST /v1/notificaciones, 20 % GET /v1/buzon.

    python -m pruebas.escalones [segundos_por_escalón]

Se sube LIMITE_RPS para medir la capacidad (no el 429). Ley de Little (S10): en curso = λ · W.
OJO: se mide en Windows, con el cliente en la misma máquina; la cifra buena es la de la máquina de la ciudad.
"""
import random
import sys
import threading
import time
import uuid

import httpx

from pruebas.arnes import Balanceador, Ciudad, esperar_cola_vacia

ESCALONES = (5, 10, 20, 40, 80)


def escalon(lb, tokens, usuarios, clientes, segundos):
    lat, codigos, lock = [], {}, threading.Lock()
    fin = time.time() + segundos

    servicios = [s for s in tokens if s.startswith("servicio-")]

    def cliente(k):
        sub = servicios[k % len(servicios)]
        while time.time() < fin:
            t = time.perf_counter()
            try:
                if random.random() < 0.8:
                    r = lb.post("/v1/notificaciones", json={"destinatario": random.choice(usuarios), "canal": "push",
                                "texto": "carga", "prioridad": "alta" if random.random() < 0.1 else "normal"},
                                headers={"Authorization": f"Bearer {tokens[sub]}", "Idempotency-Key": uuid.uuid4().hex})
                else:
                    u = random.choice(usuarios)
                    r = lb.get(f"/v1/buzon/{u}", headers={"Authorization": f"Bearer {tokens[u]}"})
                c = r.status_code
            except httpx.HTTPError:
                c = "error"
            with lock:
                lat.append((time.perf_counter() - t) * 1000)
                codigos[c] = codigos.get(c, 0) + 1
    hilos = [threading.Thread(target=cliente, args=(k,)) for k in range(clientes)]
    [h.start() for h in hilos]
    [h.join() for h in hilos]
    lat.sort()
    p = lambda q: round(lat[min(len(lat) - 1, int(q * len(lat)))], 1)
    ok = sum(v for k, v in codigos.items() if isinstance(k, int) and k < 300)
    return {"clientes": clientes, "rps": round(len(lat) / segundos), "ok_rps": round(ok / segundos),
            "p50": p(0.5), "p99": p(0.99), "codigos": codigos}


def main(segundos=10):
    with Ciudad(LIMITE_RPS=100000) as ciudad:
        lb = Balanceador()
        servicios = [f"servicio-s{i}" for i in range(8)]
        usuarios = [f"vecino-{i}" for i in range(20)]
        tokens = {s: ciudad.token(s) for s in servicios + usuarios}
        insp = ciudad.token("inspector-carga")
        print(f"{'clientes':>8} {'pet/s':>7} {'2xx/s':>7} {'p50 ms':>8} {'p99 ms':>8}  códigos")
        filas = []
        for n in ESCALONES:
            r = escalon(lb, tokens, usuarios, n, segundos)
            filas.append(r)
            print(f"{r['clientes']:>8} {r['rps']:>7} {r['ok_rps']:>7} {r['p50']:>8} {r['p99']:>8}  {r['codigos']}", flush=True)
        t = time.time()
        a = esperar_cola_vacia(lb, insp, plazo=600)
        print(f"\ncola vaciada {time.time() - t:.1f} s después del último escalón · auditoría: "
              f"{ {k: a[k] for k in ('aceptadas', 'entregadas', 'fallidas', 'en_cola', 'en_buzon')} }")
        cuadra = a["aceptadas"] == a["entregadas"] + a["fallidas"] + a["en_cola"] and a["en_buzon"] == a["entregadas"]
        print("invariantes:", "OK" if cuadra else "FALLO")
        return cuadra


if __name__ == "__main__":
    sys.exit(0 if main(float(sys.argv[1]) if len(sys.argv) > 1 else 10) else 1)
