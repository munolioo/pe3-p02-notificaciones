"""Prueba de humo contra el despliegue REAL con Docker (nginx :80 + 2 réplicas + trabajador).
La usa el CI después de «docker compose --profile dev up -d --build» y sirve igual en la máquina de la ciudad:

    python -m pruebas.humo [http://localhost] [http://localhost:9000]

En la ciudad, el segundo argumento es la URL de Identidad de ciudad.json y hace falta una cuenta de
servicio de verdad: HUMO_USUARIO / HUMO_CLAVE (por defecto, las de la identidad falsa).
"""
import os
import sys
import time
import uuid

import httpx

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://localhost"
IDENTIDAD = sys.argv[2] if len(sys.argv) > 2 else "http://localhost:9000"
fallos = []


def ok(nombre, cond, detalle=""):
    print(f"[{'OK' if cond else 'FALLO'}] {nombre}" + (f"  ({detalle})" if not cond and detalle else ""), flush=True)
    if not cond:
        fallos.append(nombre)


def token(usuario, clave="dev"):
    return httpx.post(f"{IDENTIDAD}/v1/tokens", json={"usuario": usuario, "clave": clave}, timeout=5).json()["token"]


def main():
    c = httpx.Client(base_url=BASE, timeout=5)
    fin = time.time() + 60
    while time.time() < fin:
        try:
            if c.get("/salud/listo").status_code == 200:
                break
        except httpx.HTTPError:
            pass
        time.sleep(1)
    ok("nginx → /salud/listo 200", c.get("/salud/listo").status_code == 200)
    ok("/info es P02", c.get("/info").json().get("pareja") == "P02")
    servicio = token(os.environ.get("HUMO_USUARIO", "servicio-humo"), os.environ.get("HUMO_CLAVE", "dev"))
    dest = f"humo-{uuid.uuid4().hex[:6]}"
    r = c.post("/v1/notificaciones", json={"destinatario": dest, "canal": "push", "texto": "prueba de humo", "prioridad": "alta"},
               headers={"Authorization": f"Bearer {servicio}", "Idempotency-Key": uuid.uuid4().hex})
    ok("POST /v1/notificaciones → 202", r.status_code == 202, r.text[:200])
    if os.environ.get("HUMO_USUARIO") is None:                 # en local: el destinatario es un usuario de la identidad falsa
        propio = token(dest)
        fin, total = time.time() + 20, 0
        while time.time() < fin and not total:
            total = c.get(f"/v1/buzon/{dest}", headers={"Authorization": f"Bearer {propio}"}).json().get("total", 0)
            time.sleep(0.5)
        ok("el trabajador (contenedor aparte) lo entregó en el buzón", total == 1)
        insp = token("inspector-humo")
        a = c.get("/v1/auditoria", headers={"Authorization": f"Bearer {insp}"}).json()
        ok("auditoría cuadra", a["aceptadas"] == a["entregadas"] + a["fallidas"] + a["en_cola"] and a["en_buzon"] == a["entregadas"], a)
    r = c.post("/v1/notificaciones", content=b"x" * 70_000,
               headers={"Authorization": f"Bearer {servicio}", "Idempotency-Key": "humo", "Content-Type": "application/json"})
    ok("70 KB → 413 en JSON (nginx o la API)", r.status_code == 413 and r.headers.get("content-type", "").startswith("application/json"),
       f"{r.status_code} {r.headers.get('content-type')}")
    q = c.get("/metricas/cola").json()
    ok("/metricas/cola: el trabajador late", q.get("latido_trabajador_s") is not None and q["latido_trabajador_s"] < 30, q)
    ok("/panel HTML", "text/html" in c.get("/panel").headers.get("content-type", ""))
    print("\nhumo:", "TODO OK" if not fallos else f"{len(fallos)} fallos")
    return not fallos


if __name__ == "__main__":
    sys.exit(0 if main() else 1)
