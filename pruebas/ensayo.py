"""Simulación del ensayo del profesor: lo que NO cubren conformidad.py ni caos.py.

    python -m pruebas.ensayo

Escenarios (cada uno con su veredicto):
  1. Sonda cada 0,2 s durante carga de 30 clientes: disponibilidad y p99 de /salud/listo.
  2. Latencia de 800 ms en Identidad y en el receptor de eventos: la API no se entera.
  3. Identidad MUY lenta (3 s) con la caché de claves caducada: solo espera quien refresca las claves.
  4. Identidad caída + réplica reiniciada en frío: sigue aceptando los tokens ya emitidos.
  5. Avalancha de tokens con kid inventado: 401 rápido y los tokens buenos no se resienten.
  6. La misma Idempotency-Key enviada a la vez por 20 hilos: un solo aviso; con cuerpos distintos, 409.
  7. El receptor de eventos devuelve 500 un rato: el outbox reintenta y, al arreglarse, llega todo.
  8. Trabajador muerto con cola: salta la alerta; al volver, la cola se vacía y la alerta se apaga.
  9. Volumen: 50.000 avisos en la base de datos; auditoría, cola, analítica y copia mientras llegan POST.
 10. Integridad final.
"""
import asyncio
import os
import sqlite3
import statistics
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

from pruebas.arnes import PUERTOS, Balanceador, Ciudad, esperar_cola_vacia

VEREDICTOS = []


def veredicto(nombre, ok, cifras=""):
    VEREDICTOS.append((nombre, bool(ok)))
    print(f"  [{'OK' if ok else 'FALLO'}] {nombre}  {cifras}", flush=True)


def pct(xs, q):
    xs = sorted(xs)
    return round(xs[min(len(xs) - 1, int(q * len(xs)))], 1) if xs else None


class ProxyLento:
    """Proxy TCP que añade latencia (como «tc netem» del profesor) o corta conexiones."""

    def __init__(self, escucha, destino):
        self.escucha, self.destino, self.retardo = escucha, destino, 0.0
        self.loop = asyncio.new_event_loop()
        threading.Thread(target=self._arrancar, daemon=True).start()
        time.sleep(0.3)

    def _arrancar(self):
        asyncio.set_event_loop(self.loop)
        self.loop.run_until_complete(asyncio.start_server(self._cliente, "127.0.0.1", self.escucha))
        self.loop.run_forever()

    async def _tubo(self, r, w):
        try:
            while datos := await r.read(65536):
                if self.retardo:
                    await asyncio.sleep(self.retardo)
                w.write(datos)
                await w.drain()
        except Exception:
            pass
        finally:
            w.close()

    async def _cliente(self, r, w):
        try:
            r2, w2 = await asyncio.open_connection("127.0.0.1", self.destino)
        except OSError:
            w.close()
            return
        await asyncio.gather(self._tubo(r, w2), self._tubo(r2, w))


class Sonda:
    """La sonda en otro proceso (pruebas/sonda.py): conexión nueva cada 0,2 s, como la del profesor."""

    def __init__(self, segundos):
        import subprocess
        self.p = subprocess.Popen([sys.executable, "-m", "pruebas.sonda", str(segundos), str(PUERTOS["api1"]),
                                   str(PUERTOS["api2"])], stdout=subprocess.PIPE, text=True)

    def informe(self):
        import json
        return json.loads(self.p.communicate(timeout=120)[0].strip().splitlines()[-1])


def carga(lb, token, segundos, clientes, prioridad="normal"):
    lat, cod, lock, fin = [], {}, threading.Lock(), time.time() + segundos

    def bucle(k):
        while time.time() < fin:
            t = time.perf_counter()
            try:
                c = lb.post("/v1/notificaciones", json={"destinatario": f"v{k}", "canal": "push", "texto": "carga",
                                                        "prioridad": prioridad},
                            headers={"Authorization": f"Bearer {token}", "Idempotency-Key": uuid.uuid4().hex}).status_code
            except httpx.HTTPError as e:
                c = type(e).__name__            # p. ej. ReadTimeout: sin el tipo no se sabe qué ha pasado
            with lock:
                lat.append((time.perf_counter() - t) * 1000)
                cod[c] = cod.get(c, 0) + 1
    with ThreadPoolExecutor(clientes) as ex:
        list(ex.map(bucle, range(clientes)))
    return lat, cod


def main():
    t0 = time.time()
    proxy_id = ProxyLento(9101, PUERTOS["identidad"])
    proxy_rx = ProxyLento(9201, PUERTOS["receptor"])
    falla = os.path.join(os.environ.get("TEMP", "/tmp"), f"receptor_falla_{uuid.uuid4().hex[:6]}")
    with Ciudad(IDENTIDAD_URL="http://127.0.0.1:9101", URL_BANCO="http://127.0.0.1:9201", JWKS_TTL=3,
                LIMITE_RPS=100000, ALERTA_COLA=300, RECEPTOR_FALLA=falla) as ciudad:
        lb = Balanceador()
        SERV = ciudad.token("servicio-banco")
        INSP = ciudad.token("inspector-ensayo")
        H = lambda t, **x: {"Authorization": f"Bearer {t}", **x}
        aviso = lambda **c: {"destinatario": "ana", "canal": "sms", "texto": "x", "prioridad": "normal"} | c

        print("\n1. Sonda durante carga (30 clientes, 15 s)")
        sonda = Sonda(15)
        lat, cod = carga(lb, SERV, 15, 30)
        inf = sonda.informe()
        veredicto("sonda bajo carga: disponibilidad 100 % y p99 < 200 ms", inf["disponibilidad_%"] == 100 and inf["p99_ms"] < 200, inf)
        veredicto("sin 5xx ni errores de conexión en la carga", not any(not isinstance(k, int) or k >= 500 for k in cod),
                  f"{dict(cod)} · POST p50 {pct(lat, .5)} ms p99 {pct(lat, .99)} ms")

        print("\n1b. kill -9 de la réplica 1 en plena carga (y vuelve a los 5 s)")
        sonda = Sonda(14)
        threading.Timer(4, lambda: ciudad.matar("api1")).start()
        threading.Timer(9, lambda: ciudad.arrancar("api1")).start()
        lat, cod = carga(lb, SERV, 12, 20)
        inf = sonda.informe()
        veredicto("la sonda no ve la caída de una réplica (disponibilidad 100 %)", inf["disponibilidad_%"] == 100, inf)
        veredicto("ninguna petición de la carga se pierde (todas 202)", cod.get(202, 0) == sum(cod.values()), dict(cod))

        print("\n2. Latencia de 800 ms en Identidad y en el receptor")
        proxy_id.retardo = proxy_rx.retardo = 0.4            # 0,4 s por sentido ≈ 0,8 s por ida y vuelta
        time.sleep(4)                                        # que caduque la caché de claves (JWKS_TTL=3)
        lat, cod = carga(lb, SERV, 8, 10)
        veredicto("POST sin enterarse (p99 < 300 ms)", pct(lat, .99) < 300 and cod.get(202, 0) == sum(cod.values()),
                  f"p50 {pct(lat, .5)} ms · p99 {pct(lat, .99)} ms · {dict(cod)}")

        print("\n3. Identidad MUY lenta (3 s por sentido) con la caché caducada")
        proxy_id.retardo = 3.0
        time.sleep(4)
        lat = []
        for _ in range(60):
            t = time.perf_counter()
            r = lb.get("/v1/auditoria", headers=H(INSP))
            lat.append((time.perf_counter() - t) * 1000)
            assert r.status_code == 200, r.text
        lentas = sum(x > 300 for x in lat)
        # solo espera la petición que va a Identidad (una por réplica, como mucho 2 s); las demás, no
        veredicto("sin parones: como mucho 1 petición lenta por réplica (la que refresca las claves)",
                  lentas <= 2 and pct(lat, .5) < 100, f"lentas {lentas}/60 · p50 {pct(lat, .5)} ms · máx {round(max(lat))} ms")
        proxy_id.retardo = proxy_rx.retardo = 0.0

        print("\n4. Identidad caída + réplica reiniciada en frío")
        ciudad.matar("identidad")
        ciudad.matar("api1")
        ciudad.arrancar("api1")
        r = httpx.post(f"http://127.0.0.1:{PUERTOS['api1']}/v1/notificaciones", json=aviso(),
                       headers=H(SERV, **{"Idempotency-Key": uuid.uuid4().hex}), timeout=10)
        veredicto("la réplica nueva acepta tokens ya emitidos (copia de claves en disco)", r.status_code == 202, r.status_code)
        ciudad.arrancar("identidad")
        # La identidad (falsa) genera claves NUEVAS al reiniciarse: los tokens viejos dejan de valer.
        SERV, INSP = ciudad.token("servicio-banco"), ciudad.token("inspector-ensayo")
        t = time.time()
        while time.time() - t < 30:
            if all(httpx.get(f"http://127.0.0.1:{PUERTOS[p]}/v1/auditoria", headers=H(INSP)).status_code == 200 for p in ("api1", "api2")):
                break
            time.sleep(0.5)
        veredicto("tras reiniciar Identidad (claves nuevas), las réplicas aceptan los tokens nuevos", time.time() - t < 30,
                  f"en {time.time() - t:.1f} s")

        print("\n5. Avalancha de tokens con kid inventado")
        otra = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        malos = [jwt.encode({"sub": "x", "rol": "inspector", "exp": int(time.time()) + 600}, otra, algorithm="RS256",
                            headers={"kid": uuid.uuid4().hex}) for _ in range(300)]
        proxy_id.retardo = 1.0                                # Identidad lenta: lo peor para este ataque
        lat_malos, lat_buenos = [], []

        def malo(t):
            s = time.perf_counter()
            c = lb.get("/v1/auditoria", headers=H(t)).status_code
            lat_malos.append((time.perf_counter() - s) * 1000)
            return c
        hilo = threading.Thread(target=lambda: list(ThreadPoolExecutor(20).map(malo, malos)))
        hilo.start()
        while hilo.is_alive():
            s = time.perf_counter()
            assert lb.get("/v1/auditoria", headers=H(INSP)).status_code == 200
            lat_buenos.append((time.perf_counter() - s) * 1000)
        proxy_id.retardo = 0.0
        veredicto("tokens buenos sin resentirse (p99 < 300 ms)", pct(lat_buenos, .99) < 300,
                  f"buenos p99 {pct(lat_buenos, .99)} ms · malos p50 {pct(lat_malos, .5)} ms")

        print("\n6. Misma Idempotency-Key a la vez desde 20 hilos")
        clave = uuid.uuid4().hex
        with ThreadPoolExecutor(20) as ex:
            rs = list(ex.map(lambda _: lb.post("/v1/notificaciones", json=aviso(destinatario="gemelo"),
                                               headers=H(SERV, **{"Idempotency-Key": clave})), range(20)))
        ids = {r.json().get("id") for r in rs if r.status_code == 202}
        veredicto("20 × misma clave y cuerpo → 20 × 202 con UN solo id", len(ids) == 1 and all(r.status_code == 202 for r in rs),
                  [r.status_code for r in rs][:5])
        clave = uuid.uuid4().hex
        with ThreadPoolExecutor(20) as ex:
            rs = list(ex.map(lambda i: lb.post("/v1/notificaciones", json=aviso(texto=f"cuerpo {i}"),
                                               headers=H(SERV, **{"Idempotency-Key": clave})), range(20)))
        codigos = sorted(r.status_code for r in rs)
        veredicto("20 × misma clave, cuerpos distintos → 1 × 202 y 19 × 409", codigos.count(202) == 1 and codigos.count(409) == 19, codigos)

        print("\n7. El receptor de eventos devuelve 500 durante 10 s")
        open(falla, "w").close()
        antes = ciudad.recibidos()["unicos"]
        for _ in range(30):
            lb.post("/v1/notificaciones", json=aviso(destinatario="rx"), headers=H(SERV, **{"Idempotency-Key": uuid.uuid4().hex}))
        time.sleep(10)
        durante = ciudad.recibidos()["unicos"]
        os.remove(falla)
        a = esperar_cola_vacia(lb, INSP, plazo=150)
        despues = ciudad.recibidos()["unicos"]
        veredicto("con el receptor roto no llega nada; al arreglarse llegan todos", durante == antes and despues - antes >= 30,
                  f"antes {antes} · durante {durante} · después {despues} · pendientes {a['eventos_pendientes']}")

        print("\n8. Trabajador muerto con cola → alerta")
        ciudad.matar("trabajador")
        lat, cod = carga(lb, SERV, 4, 10)
        q = lb.get("/metricas/cola").json()
        veredicto("API sigue en 202 y salta la alerta de cola", cod.get(202, 0) == sum(cod.values()) and q["alerta"],
                  f"en_cola {q['en_cola']} · motivos {q['motivos']}")
        ciudad.arrancar("trabajador")
        fin = time.time() + 60
        while time.time() < fin and lb.get("/metricas/cola").json()["en_cola"]:
            time.sleep(0.5)
        q = lb.get("/metricas/cola").json()
        veredicto("al volver el trabajador, la cola se vacía y la alerta se apaga", q["en_cola"] == 0 and not q["alerta"], q["motivos"])

        print("\n9. Volumen: 50.000 avisos más en la base de datos")
        con = sqlite3.connect(ciudad.env["DB_RUTA"], timeout=30)
        ahora = time.time()
        con.executemany("INSERT INTO notificaciones (id, emisor, destinatario, canal, texto, prioridad, peso, estado, intentos,"
                        " creado, entregado) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                        [(uuid.uuid4().hex, f"servicio-s{i % 6}", f"u{i % 500}", "sms", "historico", "normal", 1, "fallida", 5,
                          ahora - 3600, None) for i in range(50_000)])
        con.commit(); con.close()
        sonda = Sonda(12)
        tiempos = {}
        for nombre, accion in (("auditoría", lambda: lb.get("/v1/auditoria", headers=H(INSP), timeout=30)),
                               ("metricas/cola", lambda: lb.get("/metricas/cola", timeout=30)),
                               ("analítica al vuelo", lambda: lb.get("/v1/analitica", headers=H(INSP), timeout=30))):
            s = time.perf_counter(); r = accion(); tiempos[nombre] = round((time.perf_counter() - s) * 1000)
            assert r.status_code == 200, (nombre, r.status_code)
        lat, cod = carga(lb, SERV, 6, 10)
        inf = sonda.informe()
        veredicto("con 50.000 filas: auditoría y cola < 1 s", max(tiempos["auditoría"], tiempos["metricas/cola"]) < 1000, tiempos)
        veredicto("con 50.000 filas: POST p99 < 300 ms y sonda al 100 %", pct(lat, .99) < 300 and inf["disponibilidad_%"] == 100,
                  f"POST p99 {pct(lat, .99)} ms · sonda {inf}")

        print("\n10. Integridad final")
        a = esperar_cola_vacia(lb, INSP, plazo=120)
        veredicto("aceptadas = entregadas + fallidas + en_cola · en_buzon = entregadas",
                  a["aceptadas"] == a["entregadas"] + a["fallidas"] + a["en_cola"] and a["en_buzon"] == a["entregadas"]
                  and all(a["invariantes"].values()), {k: a[k] for k in ("aceptadas", "entregadas", "fallidas", "en_buzon")})
        errores = sum(ciudad.log(p).count('"nivel": "ERROR"') for p in ("api1", "api2", "trabajador"))
        veredicto("ningún ERROR en los registros de réplicas y trabajador", errores == 0, errores)

    malos = [n for n, ok in VEREDICTOS if not ok]
    print(f"\nENSAYO: {len(VEREDICTOS) - len(malos)}/{len(VEREDICTOS)} superados en {time.time() - t0:.0f} s")
    return not malos


if __name__ == "__main__":
    sys.exit(0 if main() else 1)
