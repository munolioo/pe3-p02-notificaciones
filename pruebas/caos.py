"""Prueba de caos propia (hito R5). Sin Docker: procesos reales con pruebas/arnes.py.

    python -m pruebas.caos [N]            (N avisos lógicos; por defecto 2000)

Guion:
  · N avisos con clave única desde 6 servicios, 10 % de prioridad alta, 32 hilos, con un cliente «bueno»
    que reintenta con LA MISMA Idempotency-Key ante 429 (Retry-After), 5xx o conexión cortada;
  · el proveedor falla un 5 % de las veces (FALLO_PCT) y un 2 % de los avisos va a un canal que no existe;
  · durante la carga: kill -9 al receptor de eventos, a la réplica 1 y al trabajador; luego se relanzan;
  · al final, con todo en calma, se comprueban los invariantes.
Sale con código 0 si todo cuadra y 1 si no.
"""
import random
import sqlite3
import statistics
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

import httpx

from pruebas.arnes import Balanceador, Ciudad, esperar_cola_vacia

SERVICIOS = ["servicio-banco", "servicio-pagos", "servicio-hacienda", "servicio-hospital", "servicio-emergencias",
             "servicio-identidad"]


def main(n=2000):
    t0 = time.time()
    with Ciudad(FALLO_PCT=0.05, MAX_INTENTOS=4, LIMITE_RPS=20) as ciudad:
        lb = Balanceador()
        tokens = {s: ciudad.token(s) for s in SERVICIOS}
        insp = ciudad.token("inspector-caos")
        hechos = {"n": 0}
        lat, cod = [], {}
        lock = threading.Lock()
        resultado = {}

        def un_aviso(i):
            sub = SERVICIOS[i % len(SERVICIOS)]
            clave = f"caos-{i}-{uuid.uuid4().hex[:6]}"
            cuerpo = {"destinatario": f"ciudadano-{i % 97}", "canal": "fax" if i % 50 == 0 else random.choice(["sms", "correo", "push"]),
                      "texto": f"aviso {i}", "prioridad": "alta" if i % 10 == 0 else "normal"}
            for intento in range(40):
                t = time.perf_counter()
                try:
                    r = lb.post("/v1/notificaciones", json=cuerpo,
                                headers={"Authorization": f"Bearer {tokens[sub]}", "Idempotency-Key": clave})
                    c = r.status_code
                except httpx.HTTPError:
                    r, c = None, "conexion"
                with lock:
                    lat.append((time.perf_counter() - t) * 1000)
                    cod[c] = cod.get(c, 0) + 1
                if c == 202:
                    with lock:
                        resultado[i] = r.json()["id"]
                        hechos["n"] += 1
                    return
                if c == 429:
                    time.sleep(float(r.headers.get("Retry-After", 1)) * random.uniform(0.5, 1.0))
                else:
                    time.sleep(min(2, 0.05 * 2 ** intento) * random.uniform(0.5, 1.5))
            with lock:
                resultado[i] = None

        def guion():
            pasos = [(0.15, "matar receptor", lambda: ciudad.matar("receptor")),
                     (0.30, "matar api1 y trabajador", lambda: (ciudad.matar("api1"), ciudad.matar("trabajador"))),
                     (0.50, "relanzar api1", lambda: ciudad.arrancar("api1")),
                     (0.60, "relanzar trabajador", lambda: ciudad.arrancar("trabajador")),
                     (0.75, "matar api2", lambda: ciudad.matar("api2")),
                     (0.85, "relanzar api2 y receptor", lambda: (ciudad.arrancar("api2"), ciudad.arrancar("receptor")))]
            for umbral, que, accion in pasos:
                while hechos["n"] < umbral * n:
                    time.sleep(0.05)
                print(f"  [{time.time() - t0:5.1f} s] {hechos['n']:5d} aceptados → {que}", flush=True)
                accion()

        g = threading.Thread(target=guion)
        g.start()
        with ThreadPoolExecutor(32) as ex:
            list(ex.map(un_aviso, range(n)))
        g.join()
        t_carga = time.time() - t0
        print(f"  carga terminada en {t_carga:.1f} s; esperando a que se vacíe la cola y el outbox…", flush=True)
        final = esperar_cola_vacia(lb, insp, plazo=240)
        recibidos = ciudad.recibidos()

        con = sqlite3.connect(ciudad.env["DB_RUTA"])
        buzon_total, buzon_distintos = con.execute("SELECT COUNT(*), COUNT(DISTINCT notificacion_id) FROM buzon").fetchone()
        esperas = {p: [r[0] for r in con.execute("SELECT entregado-creado FROM notificaciones WHERE estado='enviada'"
                                                  " AND peso=?", (p,))] for p in (2, 1)}
        banco_final = con.execute("SELECT COUNT(*) FROM notificaciones WHERE emisor='servicio-banco'"
                                  " AND estado IN ('enviada','fallida')").fetchone()[0]
        # Inversión de prioridad: un aviso normal entregado DESPUÉS de que llegara un alto que aún esperaba,
        # y ANTES que él. Margen de 0,5 s (lo que ya iba en el lote en curso); se excluyen las altas que esperaban
        # un reintento (intentos > 1), que legítimamente no estaban listas.
        inversiones = con.execute("""SELECT COUNT(*) FROM notificaciones a JOIN notificaciones n
            ON n.peso < a.peso AND n.estado='enviada' AND n.entregado < a.entregado AND n.entregado > a.creado + 0.5
            WHERE a.peso = 2 AND a.estado='enviada' AND a.intentos = 1""").fetchone()[0]
        con_cola = con.execute("""SELECT COUNT(*) FROM notificaciones a WHERE a.peso=2 AND EXISTS (SELECT 1 FROM
            notificaciones n WHERE n.peso<2 AND n.creado < a.creado AND n.entregado > a.creado)""").fetchone()[0]
        reintentadas = con.execute("SELECT COUNT(*) FROM notificaciones WHERE intentos>1").fetchone()[0]
        con.close()
        errores_api = sum(ciudad.log(p).count('"nivel": "ERROR"') for p in ("api1", "api2"))

    lat.sort()
    p = lambda q: round(lat[min(len(lat) - 1, int(q * len(lat)))], 1)
    ids = [v for v in resultado.values() if v]
    med = {k: round(statistics.median(v), 3) if v else None for k, v in esperas.items()}
    comprobaciones = [
        ("todas las peticiones lógicas acabaron en 202", len(ids) == n),
        ("un id distinto por petición lógica (reintentos sin duplicar)", len(set(ids)) == n),
        ("auditoría: aceptadas == N", final["aceptadas"] == n),
        ("aceptadas = entregadas + fallidas + en_cola", final["aceptadas"] == final["entregadas"] + final["fallidas"] + final["en_cola"]),
        ("en_buzon == entregadas", final["en_buzon"] == final["entregadas"]),
        ("ningún aviso dos veces en el buzón", buzon_total == buzon_distintos),
        ("invariantes de la auditoría", all(final["invariantes"].values())),
        (f"prioridad: 0 normales entregadas antes que un aviso alto ya en cola ({con_cola} altas llegaron con cola)",
         inversiones == 0 and con_cola > 0),
        ("outbox: todos los eventos al banco llegaron", recibidos["unicos"] == banco_final),
        ("sin errores 5xx no controlados en las réplicas", errores_api == 0 and not any(isinstance(k, int) and k >= 500 for k in cod)),
    ]
    print(f"\nRESULTADO · {n} avisos · {time.time() - t0:.1f} s en total ({t_carga:.1f} s de carga)")
    print(f"  códigos HTTP vistos por el cliente: {dict(sorted(cod.items(), key=str))}")
    print(f"  latencia del POST (cliente): p50 {p(0.5)} ms · p99 {p(0.99)} ms · máx {round(lat[-1], 1)} ms")
    print(f"  auditoría final: { {k: final[k] for k in ('aceptadas', 'entregadas', 'fallidas', 'en_cola', 'en_buzon')} }")
    print(f"  avisos reintentados por el trabajador: {reintentadas}")
    print(f"  espera hasta la entrega (mediana, s): alta {med[2]} · normal {med[1]} · inversiones de prioridad: {inversiones}")
    print(f"  eventos al banco: {recibidos['unicos']} únicos en {recibidos['llamadas']} llamadas (esperados {banco_final})")
    ok = True
    for texto, bien in comprobaciones:
        print(f"  [{'OK' if bien else 'FALLO'}] {texto}")
        ok &= bien
    return ok


if __name__ == "__main__":
    sys.exit(0 if main(int(sys.argv[1]) if len(sys.argv) > 1 else 2000) else 1)
