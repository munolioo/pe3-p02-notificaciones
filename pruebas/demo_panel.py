"""Ataque de prueba contra NUESTRA máquina para ver en /panel lo que verá la clase en el caos en directo (R4).
    printf '%s' "$SERVICIO_CLAVE" | python -m pruebas.demo_panel [http://16.16.148.126]
1. «docker compose pause trabajador» (como si el profesor parase los trabajadores; la API sigue atendiendo).
2. 1.200 avisos normales (40/s, por debajo del límite de nginx) y 5 altos: la cola pasa de 1.000 y los altos esperan.
3. A los 45 s sin trabajadores saltan las tres alertas → CAPTURA 1 del panel (hay 25 s).
4. «unpause»: la cola se vacía, las altas primero → CAPTURA 2 del panel (hay 25 s).
Solo contra nuestra máquina; los trabajadores se reanudan siempre (finally). Variables: SSH_CLAVE."""
import os, subprocess, sys, threading, time, uuid
import httpx

B = sys.argv[1] if len(sys.argv) > 1 else "http://16.16.148.126"
ID = "https://identidad.diegomartinezh.es"
SSH = ["ssh", "-i", os.path.expanduser(os.environ.get("SSH_CLAVE", "~/.ssh/id_ed25519")), "-o", "BatchMode=yes",
       "ubuntu@" + B.split("//")[1].split(":")[0]]
SERV = {"Authorization": "Bearer " + httpx.post(f"{ID}/v1/tokens", timeout=15, json={
    "usuario": "servicio-notificaciones", "clave": sys.stdin.read().strip()}).json()["token"]}
cola = lambda: httpx.get(B + "/metricas/cola", timeout=5).json()
ssh = lambda orden: subprocess.run(SSH + [f"cd ~/p02 && {orden} 2>&1 | tail -1"], capture_output=True, text=True).stdout.strip()


def enviar(n, segundos, prioridad, cod):
    def hilo(k):
        with httpx.Client(base_url=B, timeout=10) as c:
            for i in range(k, n, 8):
                time.sleep(max(0, t0 + i * segundos / n - time.time()))
                try:
                    cod.append(c.post("/v1/notificaciones", headers=SERV | {"Idempotency-Key": uuid.uuid4().hex},
                                      json={"destinatario": "demo-panel", "canal": "push", "texto": f"aviso {i}",
                                            "prioridad": prioridad}).status_code)
                except Exception as e:
                    cod.append(type(e).__name__)
    t0 = time.time()
    hs = [threading.Thread(target=hilo, args=(k,)) for k in range(8)]
    [h.start() for h in hs]; [h.join() for h in hs]


def cuenta_atras(segundos, texto):
    for s in range(segundos, 0, -5):
        c = cola()
        print(f"   {texto} · quedan {s:2d} s · en_cola {c['en_cola']} (alta {c['en_cola_alta']}) · alerta: "
              f"{' · '.join(c['motivos']) or 'no'}", flush=True)
        time.sleep(5)


assert cola()["en_cola"] == 0, "la cola no está vacía: espera a que se vacíe"
print(time.strftime("%H:%M:%S"), "· 1. paramos los trabajadores:", ssh("docker compose pause trabajador"), flush=True)
pausa, cod = time.time(), []
try:
    enviar(1200, 30, "normal", cod)
    enviar(5, 1, "alta", cod)
    print(f"   2. enviados: {{{', '.join(f'{k}: {cod.count(k)}' for k in sorted(set(cod), key=str))}}}", flush=True)
    while time.time() - pausa < 45:
        time.sleep(1)
    print("\n>>> CAPTURA 1 AHORA: /panel con la ALERTA (trabajadores parados)", flush=True)
    cuenta_atras(25, "captura 1")
finally:
    print(time.strftime("%H:%M:%S"), "· 3. reanudamos:", ssh("docker compose unpause trabajador"), flush=True)
t = time.time()
while cola()["en_cola"]:
    time.sleep(0.5)
print(f"   cola vacía {time.time() - t:.1f} s después de reanudar")
print("\n>>> CAPTURA 2 AHORA: /panel recuperado (cola 0, sin alerta)", flush=True)
cuenta_atras(25, "captura 2")
print(time.strftime("%H:%M:%S"), "· fin")
