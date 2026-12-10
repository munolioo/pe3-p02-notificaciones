"""Ataque de verdad contra los CONTENEDORES (lo que hará el profesor), no contra procesos sueltos.

Necesita la pila levantada con la identidad falsa:
    cp .env.example .env
    docker compose --profile dev up -d --build --wait
    python -m pruebas.ataque_docker            # desde la carpeta del proyecto (usa «docker compose»)

Solo contra NUESTRA pila: nunca contra otros grupos (reglas de PE3).

Escenarios (con carga suave por nginx y la sonda en otro proceso):
  1. docker kill de una réplica   → la sonda no lo nota; «docker compose up -d» la devuelve.
  2. kill -9 del proceso de una réplica (caída real) → Docker la reinicia sola.
  3. docker kill de UN trabajador → el otro sigue vaciando la cola y coge el turno del outbox.
  4. docker kill de LOS DOS trabajadores → la API sigue en 202 y salta la alerta; al volver, cola a 0.
  5. docker restart del balanceador → cuánto dura el corte.
  6. Identidad caída + réplica reiniciada → acepta los tokens ya emitidos (copia de claves en /data).
  7. Identidad reiniciada (claves nuevas) → los tokens nuevos valen enseguida.
  8. docker compose down + up (sin -v) → los datos siguen ahí.
  9. Copias de seguridad en el volumen, válidas (integrity_check).
 10. Integridad final.
"""
import json
import subprocess
import sys
import threading
import time
import uuid

import httpx

LB, ID = "http://localhost", "http://localhost:9000"
VEREDICTOS = []


def veredicto(nombre, ok, cifras=""):
    VEREDICTOS.append((nombre, bool(ok)))
    print(f"  [{'OK' if ok else 'FALLO'}] {nombre}  {cifras}", flush=True)


def sh(orden, comprobar=True):
    r = subprocess.run(orden, shell=True, capture_output=True, text=True)
    if comprobar and r.returncode:
        raise RuntimeError(f"{orden}: {r.stderr.strip()}")
    return r.stdout.strip()


def contenedores(servicio):
    return sh(f"docker compose ps -a --format '{{{{.Name}}}}' {servicio}").split()


def estado(nombre):
    return sh(f"docker inspect -f '{{{{.State.Status}}}} {{{{if .State.Health}}}}{{{{.State.Health.Status}}}}{{{{end}}}} "
              f"reinicios={{{{.RestartCount}}}}' {nombre}")


def esperar(cond, plazo, paso=0.5):
    fin = time.time() + plazo
    while time.time() < fin:
        try:
            if cond():
                return True
        except Exception:
            pass
        time.sleep(paso)
    return False


def token(usuario):
    return httpx.post(f"{ID}/v1/tokens", json={"usuario": usuario, "clave": "dev"}, timeout=5).json()["token"]


class Sonda:
    def __init__(self, segundos):
        self.p = subprocess.Popen([sys.executable, "-m", "pruebas.sonda", str(segundos), "80"],
                                  stdout=subprocess.PIPE, text=True)

    def informe(self):
        return json.loads(self.p.communicate(timeout=180)[0].strip().splitlines()[-1])


class Carga(threading.Thread):
    """Unos 25 POST/s por nginx (por debajo del límite de 50/s por IP), con reintento como un cliente serio."""

    def __init__(self, tok):
        super().__init__(daemon=True)
        self.tok, self.parar, self.codigos, self.perdidas = tok, False, {}, 0
        self.cli = httpx.Client(timeout=5)

    def run(self):
        while not self.parar:
            clave, ok = uuid.uuid4().hex, False
            for intento in range(6):
                try:
                    c = self.cli.post(f"{LB}/v1/notificaciones",
                                      json={"destinatario": "carga", "canal": "push", "texto": "x", "prioridad": "normal"},
                                      headers={"Authorization": f"Bearer {self.tok}", "Idempotency-Key": clave}).status_code
                except httpx.HTTPError:
                    c = "conexion"
                self.codigos[c] = self.codigos.get(c, 0) + 1
                if c == 202:
                    ok = True
                    break
                time.sleep(1.0 if c == 429 else 0.2 * (intento + 1))
            self.perdidas += not ok
            time.sleep(0.04)

    def fin(self):
        self.parar = True
        self.join()
        return self.codigos, self.perdidas


def avisar(tok, destinatario, prioridad="normal"):
    """Un POST como un cliente serio: si recibe 429, espera lo que dice Retry-After (el límite es por usuario)."""
    clave = uuid.uuid4().hex
    for _ in range(20):
        r = httpx.post(f"{LB}/v1/notificaciones", json={"destinatario": destinatario, "canal": "sms", "texto": "x",
                                                         "prioridad": prioridad},
                       headers={"Authorization": f"Bearer {tok}", "Idempotency-Key": clave}, timeout=5)
        if r.status_code != 429:
            return r
        time.sleep(float(r.headers.get("retry-after", 1)))
    return r


def auditoria(tok):
    return httpx.get(f"{LB}/v1/auditoria", headers={"Authorization": f"Bearer {tok}"}, timeout=10).json()


def cola():
    return httpx.get(f"{LB}/metricas/cola", timeout=5).json()


def main():
    t0 = time.time()
    SERV, INSP = token("servicio-banco"), token("inspector-ataque")
    api1, api2 = contenedores("api")[:2]
    trab = contenedores("trabajador")
    print(f"réplicas {api1} {api2} · trabajadores {' '.join(trab)}")
    veredicto("hay 2 réplicas y 2 trabajadores sanos", len(trab) == 2 and all("healthy" in estado(n) for n in (api1, api2, *trab)))

    print("\n1. docker kill de una réplica en plena carga")
    sonda, carga = Sonda(25), Carga(SERV); carga.start()
    time.sleep(5); sh(f"docker kill {api1}")
    time.sleep(10); quieta = estado(api1)
    time.sleep(10); cods, perd = carga.fin(); inf = sonda.informe()
    veredicto("la sonda no ve la caída (100 %)", inf["disponibilidad_%"] == 100, inf)
    veredicto("ninguna petición perdida (con reintento)", perd == 0, cods)
    veredicto("Docker NO la reinicia tras «docker kill» (parada manual) — por eso hay 2", "exited" in quieta, quieta)
    sh("docker compose up -d --no-recreate")
    veredicto("«docker compose up -d» la devuelve sana", esperar(lambda: "healthy" in estado(api1), 60), estado(api1))

    print("\n2. kill -9 del proceso de una réplica (caída real)")
    pid = sh(f"docker inspect -f '{{{{.State.Pid}}}}' {api2}")
    sonda, carga = Sonda(25), Carga(SERV); carga.start()
    time.sleep(4); sh(f"kill -9 {pid} 2>/dev/null || sudo -n kill -9 {pid}")   # en GitHub Actions hace falta sudo
    vuelve = esperar(lambda: "healthy" in estado(api2) and "reinicios=0" not in estado(api2), 60)
    time.sleep(3); cods, perd = carga.fin(); inf = sonda.informe()
    veredicto("Docker la reinicia sola y vuelve a estar sana", vuelve, estado(api2))
    veredicto("sonda al 100 % y ninguna petición perdida", inf["disponibilidad_%"] == 100 and perd == 0, f"{inf} · {cods}")

    print("\n3. docker kill de UN trabajador")
    sh(f"docker kill {trab[0]}")
    for i in range(300):
        avisar(SERV, "t3", "alta")
    vacia = esperar(lambda: cola()["en_cola"] == 0, 60)
    veredicto("el otro trabajador vacía la cola sin ayuda", vacia, cola())
    veredicto("sin alerta (el latido compartido sigue vivo)", not cola()["alerta"], cola()["motivos"])
    sh("docker compose up -d --no-recreate")
    esperar(lambda: "healthy" in estado(trab[0]), 60)

    print("\n4. docker kill de LOS DOS trabajadores")
    sh(f"docker kill {' '.join(trab)}")
    for i in range(200):
        r = avisar(SERV, "t4")
        assert r.status_code == 202, r.text
    alerta = esperar(lambda: cola()["alerta"], 45)
    veredicto("la API sigue aceptando (202) y salta la alerta", alerta, cola()["motivos"])
    sh("docker compose up -d --no-recreate")
    vacia = esperar(lambda: cola()["en_cola"] == 0 and not cola()["alerta"], 90)
    veredicto("al volver, la cola se vacía y la alerta se apaga", vacia, cola())

    print("\n5. docker restart del balanceador")
    sonda = Sonda(20)
    time.sleep(3); sh("docker compose restart lb")
    inf = sonda.informe()
    veredicto("el corte del balanceador dura menos de 3 s", inf["peor_caida_s"] < 3, inf)

    print("\n6. Identidad caída + réplica reiniciada")
    sh("docker compose stop identidad-falsa")
    sh(f"docker restart {api1}")
    esperar(lambda: "healthy" in estado(api1), 60)
    oks = sum(httpx.get(f"{LB}/v1/auditoria", headers={"Authorization": f"Bearer {INSP}"}, timeout=5).status_code == 200
              for _ in range(20))
    veredicto("con Identidad caída, las 2 réplicas aceptan los tokens ya emitidos", oks == 20, f"{oks}/20")

    print("\n7. Identidad vuelve (con claves NUEVAS)")
    sh("docker compose start identidad-falsa")
    esperar(lambda: httpx.get(f"{ID}/salud/listo", timeout=2).status_code == 200, 60)
    SERV, INSP = token("servicio-banco"), token("inspector-ataque")
    t = time.time()
    ok = esperar(lambda: all(httpx.get(f"{LB}/v1/auditoria", headers={"Authorization": f"Bearer {INSP}"},
                                       timeout=5).status_code == 200 for _ in range(10)), 30, 0.2)
    veredicto("los tokens nuevos valen en las 2 réplicas en < 15 s", ok and time.time() - t < 15, f"{time.time() - t:.1f} s")

    print("\n8. docker compose down + up (sin -v)")
    antes = auditoria(INSP)
    sh("docker compose --profile dev down")
    sh("docker compose --profile dev up -d --wait --wait-timeout 180")
    SERV, INSP = token("servicio-banco"), token("inspector-ataque")
    esperar(lambda: auditoria(INSP)["aceptadas"] >= 0, 30)
    despues = auditoria(INSP)
    veredicto("los datos sobreviven a down/up", despues["aceptadas"] == antes["aceptadas"],
              f"aceptadas {antes['aceptadas']} → {despues['aceptadas']}")

    print("\n9. Copias de seguridad")
    t = contenedores("trabajador")[0]
    lista = sh(f"docker exec {t} python -m app.copias listar").split()
    nueva = sh(f"docker exec {t} python -m app.copias hacer")
    integra = sh(f"docker exec {t} python -c \"import sqlite3;print(sqlite3.connect('{nueva}').execute('PRAGMA integrity_check').fetchone()[0])\"")
    veredicto("hay copias en el volumen y una copia nueva es íntegra", len(lista) >= 1 and integra == "ok",
              f"{len(lista)} copias · integrity_check={integra}")

    print("\n10. Integridad final")
    esperar(lambda: auditoria(INSP)["en_cola"] == 0, 60)
    a = auditoria(INSP)
    veredicto("aceptadas = entregadas + fallidas + en_cola · en_buzon = entregadas",
              a["aceptadas"] == a["entregadas"] + a["fallidas"] + a["en_cola"] and all(a["invariantes"].values()),
              {k: a[k] for k in ("aceptadas", "entregadas", "fallidas", "en_cola", "en_buzon")})
    errores = sh("docker compose logs api trabajador 2>&1 | grep -c '\"nivel\": \"ERROR\"'", comprobar=False) or "0"
    veredicto("ningún ERROR en los registros", errores == "0", errores)

    malos = [n for n, ok in VEREDICTOS if not ok]
    print(f"\nATAQUE DOCKER: {len(VEREDICTOS) - len(malos)}/{len(VEREDICTOS)} superados en {time.time() - t0:.0f} s")
    return not malos


if __name__ == "__main__":
    sys.exit(0 if main() else 1)
