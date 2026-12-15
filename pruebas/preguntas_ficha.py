"""Las 3 preguntas del profesor (Discord, 13/12), medidas contra el despliegue REAL con tokens reales de Identidad (P01).
    printf '%s' "$SERVICIO_CLAVE" | python -m pruebas.preguntas_ficha [http://16.16.148.126]
1. 2.000 avisos en 60 s (33/s) con los trabajadores funcionando: códigos, latencia, cola y sonda.
3. Prioridad con la cola llena: «docker compose pause trabajador» (por SSH; la API sigue atendiendo),
   600 normales + 1 alta, «unpause» y en qué posición se entregó el alta (lo lee inspector-2).
(La 2, «como mucho una vez», la demuestra pruebas.caos: kill -9 del trabajador a mitad de lote.)
Solo contra NUESTRA máquina: es carga sobre nosotros mismos, nunca sobre otro grupo.
Variables: SSH_CLAVE (ruta de la clave SSH), INSPECTOR_CLAVE (la de inspector-2, en el README de P01; obligatoria, no se guarda en el repo)."""
import os, subprocess, sys, threading, time, uuid
import httpx

B = sys.argv[1] if len(sys.argv) > 1 else "http://16.16.148.126"
ID = "https://identidad.diegomartinezh.es"
SSH = ["ssh", "-i", os.path.expanduser(os.environ.get("SSH_CLAVE", "~/.ssh/id_ed25519")), "-o", "BatchMode=yes",
       "ubuntu@" + B.split("//")[1].split(":")[0]]


def token(u, k):
    return httpx.post(f"{ID}/v1/tokens", json={"usuario": u, "clave": k}, timeout=15).json()["token"]


SERV = {"Authorization": "Bearer " + token("servicio-notificaciones", sys.stdin.read())}
INSP = {"Authorization": "Bearer " + token("inspector-2", os.environ["INSPECTOR_CLAVE"])}
cola = lambda: httpx.get(B + "/metricas/cola", timeout=5).json()


def enviar(n, segundos, destinatario, prioridad="normal"):
    """n POST repartidos uniformemente en «segundos» (8 hilos, cada uno con su hueco en el calendario)."""
    lat, cod, ids = [], [], []
    t0 = time.time() + 0.5
    def hilo(k):
        with httpx.Client(base_url=B, timeout=10) as c:
            for i in range(k, n, 8):
                espera = t0 + i * segundos / n - time.time()
                if espera > 0:
                    time.sleep(espera)
                a = time.perf_counter()
                try:
                    r = c.post("/v1/notificaciones", headers=SERV | {"Idempotency-Key": uuid.uuid4().hex},
                               json={"destinatario": destinatario, "canal": "push", "texto": f"aviso {i}", "prioridad": prioridad})
                    cod.append(r.status_code)
                    if r.status_code == 202:
                        ids.append(r.json()["id"])
                except Exception as e:
                    cod.append(type(e).__name__)
                lat.append((time.perf_counter() - a) * 1000)
    hs = [threading.Thread(target=hilo, args=(k,)) for k in range(8)]
    [h.start() for h in hs]; [h.join() for h in hs]
    return lat, cod, ids


def p(xs, q):
    xs = sorted(xs); return xs[min(len(xs) - 1, int(q * len(xs)))]


def sonda(hasta, out):
    while time.time() < hasta:
        try:
            out.append(httpx.get(B + "/salud/listo", timeout=2).status_code == 200)
        except Exception:
            out.append(False)
        time.sleep(0.5)


def esperar_vacia(maximo=180):
    t = time.time()
    while time.time() - t < maximo:
        if cola()["en_cola"] == 0:
            return time.time() - t
        time.sleep(0.5)
    return None


# ─────────────────── PREGUNTA 1: 2.000 avisos en un minuto
print("== 1. 2.000 avisos en 60 s (33/s) con los trabajadores funcionando")
assert cola()["en_cola"] == 0
muestras, son = [], []
fin = time.time() + 62
def vigilar_cola():
    while time.time() < fin:
        muestras.append(cola()["en_cola"]); time.sleep(2)
hv = threading.Thread(target=vigilar_cola); hs = threading.Thread(target=sonda, args=(fin, son))
hv.start(); hs.start()
t = time.time()
lat, cod, ids = enviar(2000, 60, "demo-p1-" + uuid.uuid4().hex[:6])
dur = time.time() - t
hv.join(); hs.join()
cuenta = {x: cod.count(x) for x in set(cod)}
print(f"   enviados en {dur:.1f} s · respuestas {cuenta}")
print(f"   latencia del POST: p50 {p(lat, .5):.0f} ms · p95 {p(lat, .95):.0f} ms · p99 {p(lat, .99):.0f} ms · máx {max(lat):.0f} ms")
print(f"   cola (en_cola) muestreada cada 2 s: máximo {max(muestras)} · {muestras}")
print(f"   sonda /salud/listo: {100 * sum(son) / len(son):.0f} % de {len(son)}")
print(f"   cola vacía {esperar_vacia():.1f} s después del último POST")

# ─────────────────── PREGUNTA 3: prioridad alta con la cola llena
print("\n== 3. Prioridad: trabajadores en pausa, 600 normales en cola, luego 1 alta")
dest = "demo-p3-" + uuid.uuid4().hex[:6]
print("  ", subprocess.run(SSH + ["cd ~/p02 && docker compose pause trabajador 2>&1 | tail -1"], capture_output=True, text=True).stdout.strip())
try:
    _, cod_n, ids_n = enviar(600, 18, dest, "normal")
    _, cod_a, ids_a = enviar(1, 0.1, dest, "alta")
    c = cola()
    print(f"   cola llena: en_cola {c['en_cola']} (alta {c['en_cola_alta']}, normal {c['en_cola_normal']}) · 202: {cod_n.count(202)} normales + {cod_a.count(202)} alta")
finally:
    print("  ", subprocess.run(SSH + ["cd ~/p02 && docker compose unpause trabajador 2>&1 | tail -1"], capture_output=True, text=True).stdout.strip())
print(f"   cola vacía {esperar_vacia():.1f} s después de reanudar")
buzon = httpx.get(f"{B}/v1/buzon/{dest}", params={"limite": 2000}, headers=INSP, timeout=10).json()
avisos = buzon if isinstance(buzon, list) else buzon.get("avisos", buzon.get("items", []))
orden = sorted(avisos, key=lambda a: a["entregado"])
pos = [i for i, a in enumerate(orden) if a["id"] in ids_a]
alta = orden[pos[0]]
antes = sum(1 for a in orden if a["prioridad"] == "normal" and a["entregado"] < alta["entregado"])
print(f"   en el buzón: {len(orden)} avisos · el ALTA (el último en llegar) se entregó en la posición {pos[0] + 1} de {len(orden)}")
print(f"   normales entregadas antes que el alta: {antes} · después: {len(orden) - 1 - antes}")
r = httpx.get(f"{B}/v1/notificaciones/{ids_a[0]}", headers=INSP, timeout=10).json()
print(f"   GET del alta (inspector-2): estado {r['estado']}, creado {r['creado']:.2f}, entregado {r['entregado']:.2f}")
print(f"   primera normal entregada: {min(a['entregado'] for a in orden if a['prioridad'] == 'normal'):.2f}")
