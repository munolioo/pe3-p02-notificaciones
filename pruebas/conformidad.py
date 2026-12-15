"""Conformidad «como el profesor» contra procesos reales (tokens de verdad, JWKS por red, 2 réplicas).
Es la lista 9.1 de la guía, más caídas de réplica, de Identidad y del trabajador.

    python -m pruebas.conformidad          (sale con 0 si todo pasa)
"""
import sys
import time
import uuid

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

from pruebas.arnes import Balanceador, Ciudad, PUERTOS

RESULTADOS = []


def comprobar(nombre, condicion, detalle=""):
    RESULTADOS.append((nombre, bool(condicion)))
    print(f"  [{'OK' if condicion else 'FALLO'}] {nombre}" + (f"  ({detalle})" if detalle and not condicion else ""), flush=True)


def es_error_json(r):
    try:
        return {"error", "detalle"} <= r.json().keys()
    except Exception:
        return False


def main():
    with Ciudad() as ciudad:
        lb = Balanceador()
        T = {u: ciudad.token(u) for u in ("servicio-banco", "servicio-pagos", "servicio-identidad", "ana", "luis", "inspector-1")}
        H = lambda u, **x: {"Authorization": f"Bearer {T[u]}", **x}
        cuerpo = {"destinatario": "ana", "canal": "sms", "texto": "Tu pago se ha cobrado", "prioridad": "normal"}

        print("Salud e info")
        comprobar("/salud/vivo 200", lb.get("/salud/vivo").status_code == 200)
        r = lb.get("/salud/listo")
        comprobar("/salud/listo 200 con dependencias", r.status_code == 200 and "identidad" in r.json()["dependencias"])
        i = lb.get("/info").json()
        comprobar("/info: notificaciones · P02 · [identidad]",
                  (i["servicio"], i["pareja"], i["dependencias"]) == ("notificaciones", "P02", ["identidad"]))
        comprobar("/metricas con p99_ms y eventos_pendientes", {"p99_ms", "eventos_pendientes"} <= lb.get("/metricas").json().keys())

        print("Autenticación y roles")
        r = lb.post("/v1/notificaciones", json=cuerpo, headers={"Idempotency-Key": "a"})
        comprobar("sin token → 401 JSON", r.status_code == 401 and es_error_json(r))
        comprobar("token basura → 401", lb.get("/v1/auditoria", headers={"Authorization": "Bearer xx.yy.zz"}).status_code == 401)
        kid = jwt.get_unverified_header(T["inspector-1"])["kid"]
        otra = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        falso = jwt.encode({"sub": "inspector-1", "rol": "inspector", "exp": int(time.time()) + 600}, otra,
                           algorithm="RS256", headers={"kid": kid})
        comprobar("firma falsa con el kid bueno → 401", lb.get("/v1/auditoria", headers={"Authorization": f"Bearer {falso}"}).status_code == 401)
        caducado = jwt.encode({"sub": "inspector-1", "rol": "inspector", "exp": int(time.time()) - 5}, otra,
                              algorithm="RS256", headers={"kid": kid})
        comprobar("token caducado → 401", lb.get("/v1/auditoria", headers={"Authorization": f"Bearer {caducado}"}).status_code == 401)
        r = lb.post("/v1/notificaciones", json=cuerpo, headers=H("ana", **{"Idempotency-Key": "b"}))
        comprobar("ciudadano en el POST → 403 JSON", r.status_code == 403 and es_error_json(r))
        comprobar("auditoría con rol servicio → 403", lb.get("/v1/auditoria", headers=H("servicio-banco")).status_code == 403)
        comprobar("auditoría con inspector → 200", lb.get("/v1/auditoria", headers=H("inspector-1")).status_code == 200)

        print("Idempotencia y validación")
        k = uuid.uuid4().hex
        r1 = lb.post("/v1/notificaciones", json=cuerpo, headers=H("servicio-banco", **{"Idempotency-Key": k}))
        r2 = lb.post("/v1/notificaciones", json=cuerpo, headers=H("servicio-banco", **{"Idempotency-Key": k}))
        comprobar("POST → 202 {id, estado: en_cola}", r1.status_code == 202 and r1.json()["estado"] == "en_cola")
        comprobar("misma clave y cuerpo (otra réplica) → misma respuesta", r2.status_code == 202 and r2.json() == r1.json())
        r = lb.post("/v1/notificaciones", json=cuerpo | {"texto": "otro"}, headers=H("servicio-banco", **{"Idempotency-Key": k}))
        comprobar("misma clave, otro cuerpo → 409 JSON", r.status_code == 409 and es_error_json(r))
        r = lb.post("/v1/notificaciones", json=cuerpo, headers=H("servicio-banco"))
        comprobar("sin Idempotency-Key → 400", r.status_code == 400 and es_error_json(r))
        hk = H("servicio-banco", **{"Idempotency-Key": uuid.uuid4().hex, "Content-Type": "application/json"})
        for nombre, datos in (("JSON roto", b'{"destinatario": "ana",'), ("campo de más", b'{"destinatario":"a","canal":"sms","texto":"t","prioridad":"alta","x":1}'),
                              ("texto de 201", ('{"destinatario":"a","canal":"sms","texto":"%s","prioridad":"alta"}' % ("x" * 201)).encode()),
                              ("texto vacío", b'{"destinatario":"a","canal":"sms","texto":"","prioridad":"alta"}'),
                              ("falta prioridad", b'{"destinatario":"a","canal":"sms","texto":"t"}')):
            r = lb.post("/v1/notificaciones", content=datos, headers=hk)
            comprobar(f"{nombre} → 400 JSON", r.status_code == 400 and es_error_json(r), r.status_code)
        r = lb.post("/v1/notificaciones", content=b"x" * 70_000, headers=hk)
        comprobar("cuerpo de 70 KB → 413 JSON", r.status_code == 413 and es_error_json(r))

        print("Autorización por objeto")
        nid = r1.json()["id"]
        comprobar("el emisor ve su aviso", lb.get(f"/v1/notificaciones/{nid}", headers=H("servicio-banco")).status_code == 200)
        comprobar("otro servicio → 403", lb.get(f"/v1/notificaciones/{nid}", headers=H("servicio-pagos")).status_code == 403)
        comprobar("aviso inexistente → 404 JSON", es_error_json(r := lb.get("/v1/notificaciones/nada", headers=H("servicio-banco"))) and r.status_code == 404)
        time.sleep(1.0)
        b = lb.get("/v1/buzon/ana", headers=H("ana"))
        comprobar("el trabajador lo entregó: buzón de ana con 1 aviso", b.status_code == 200 and b.json()["total"] == 1, b.text[:100])
        comprobar("buzón ajeno → 403", lb.get("/v1/buzon/ana", headers=H("luis")).status_code == 403)
        comprobar("inspector ve el buzón", lb.get("/v1/buzon/ana", headers=H("inspector-1")).status_code == 200)

        print("Eventos")
        ev = {"id": uuid.uuid4().hex, "tipo": "sesion.sospechosa", "origen": "identidad", "fecha": "2026-12-08T10:00:00Z",
              "datos": {"usuario": "luis"}}
        falso = lb.post("/v1/eventos", json=ev, headers=H("servicio-pagos"))           # Pagos haciéndose pasar por Identidad
        comprobar("evento con el origen de otro servicio → 403", falso.status_code == 403)
        e1 = lb.post("/v1/eventos", json=ev, headers=H("servicio-identidad")).json()
        e2 = lb.post("/v1/eventos", json=ev, headers=H("servicio-identidad")).json()
        comprobar("evento nuevo → procesado; repetido → repetido", (e1["estado"], e2["estado"]) == ("procesado", "repetido"))
        time.sleep(1.0)
        comprobar("el evento acabó en el buzón de luis (una vez)", lb.get("/v1/buzon/luis", headers=H("luis")).json()["total"] == 1)

        print("Límite 429")
        c = httpx.Client(base_url=f"http://127.0.0.1:{PUERTOS['api1']}")
        rs = [c.get("/v1/buzon/luis", headers=H("luis")) for _ in range(80)]
        r429 = [r for r in rs if r.status_code == 429]
        comprobar("ráfaga de 80 → 429 con Retry-After y JSON", r429 and r429[0].headers.get("Retry-After") and es_error_json(r429[0]))

        print("Caídas")
        ciudad.matar("api1")
        fallos = 0
        for _ in range(30):
            if lb.get("/salud/listo").status_code != 200:
                fallos += 1
        comprobar("réplica 1 muerta: 30/30 respuestas de la réplica 2", fallos == 0)
        ciudad.arrancar("api1")
        comprobar("réplica 1 relanzada y lista", httpx.get(f"http://127.0.0.1:{PUERTOS['api1']}/salud/listo").status_code == 200)

        for p in ("api1", "api2"):                      # que ambas tengan las claves de Identidad en caché
            httpx.get(f"http://127.0.0.1:{PUERTOS[p]}/v1/auditoria", headers=H("inspector-1"))
        ciudad.matar("identidad")
        ok = all(lb.post("/v1/notificaciones", json=cuerpo, headers=H("servicio-banco", **{"Idempotency-Key": uuid.uuid4().hex})).status_code == 202
                 for _ in range(10))
        comprobar("Identidad caída: los tokens ya emitidos siguen valiendo (JWKS en caché)", ok)
        comprobar("Identidad caída: /salud/listo sigue en 200", lb.get("/salud/listo").status_code == 200)
        ciudad.arrancar("identidad")

        ciudad.matar("trabajador")
        T.update({u: ciudad.token(u) for u in T})     # Identidad nueva → claves nuevas (rotación): kid desconocido → se recargan
        codigos = [lb.post("/v1/notificaciones", json=cuerpo | {"destinatario": "cola"},
                           headers=H("servicio-pagos", **{"Idempotency-Key": uuid.uuid4().hex})).status_code for _ in range(15)]
        q = lb.get("/metricas/cola").json()
        comprobar("trabajador muerto: la API sigue dando 202 y la cola crece", codigos.count(202) == 15 and q["en_cola"] >= 15, codigos)
        comprobar("rotación de claves de Identidad: tokens nuevos aceptados", codigos.count(202) == 15)
        ciudad.arrancar("trabajador")
        fin = time.time() + 20
        while time.time() < fin and lb.get("/metricas/cola").json()["en_cola"]:
            time.sleep(0.3)
        comprobar("trabajador relanzado: la cola se vacía", lb.get("/metricas/cola").json()["en_cola"] == 0)

        print("Integridad al final")
        a = lb.get("/v1/auditoria", headers=H("inspector-1")).json()
        comprobar("aceptadas = entregadas + fallidas + en_cola", a["aceptadas"] == a["entregadas"] + a["fallidas"] + a["en_cola"], a)
        comprobar("en_buzon == entregadas e invariantes OK", a["en_buzon"] == a["entregadas"] and all(a["invariantes"].values()), a)
        comprobar("/panel responde HTML", "text/html" in lb.get("/panel").headers["content-type"])

    malos = [n for n, ok in RESULTADOS if not ok]
    print(f"\n{len(RESULTADOS) - len(malos)}/{len(RESULTADOS)} comprobaciones superadas")
    return not malos


if __name__ == "__main__":
    sys.exit(0 if main() else 1)
