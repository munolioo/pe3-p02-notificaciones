"""Contrato común (enunciado, sección 3), con los endpoints de P02 en lugar del ejemplo «registros»."""
import uuid

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

from tests.conftest import cab, post_aviso, token


def test_salud_e_info(cli):
    assert cli.get("/salud/vivo").status_code == 200
    r = cli.get("/salud/listo")
    assert r.status_code == 200 and r.json()["dependencias"] == {"identidad": "cerrado"}
    info = cli.get("/info").json()
    assert {"servicio", "pareja", "version", "dependencias"} <= info.keys()
    assert info["dependencias"] == ["identidad"]
    assert "p99_ms" in cli.get("/metricas").json()


def test_sin_token_401_y_token_caducado_401(cli):
    assert cli.get("/v1/auditoria").status_code == 401
    caducado = {"Authorization": f"Bearer {token(exp=-10)}"}
    assert cli.get("/v1/auditoria", headers=caducado).status_code == 401
    assert cli.get("/v1/auditoria", headers={"Authorization": "Bearer basura"}).status_code == 401
    r = cli.post("/v1/notificaciones", json={}, headers={"Idempotency-Key": "x"})
    assert r.status_code == 401 and {"error", "detalle"} <= r.json().keys()


def test_firma_falsa_401(cli):
    """Un token con el kid bueno pero firmado con OTRA clave privada."""
    otra = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    falso = jwt.encode({"sub": "servicio-banco", "rol": "servicio", "exp": 2**31}, otra, algorithm="RS256",
                       headers={"kid": "test"})
    r = cli.post("/v1/notificaciones", headers={"Authorization": f"Bearer {falso}", "Idempotency-Key": "k"},
                 json={"destinatario": "ana", "canal": "sms", "texto": "x", "prioridad": "alta"})
    assert r.status_code == 401
    # algoritmo «none»: tampoco
    nada = jwt.encode({"sub": "inspector", "rol": "inspector", "exp": 2**31}, None, algorithm="none",
                      headers={"kid": "test"})
    assert cli.get("/v1/auditoria", headers={"Authorization": f"Bearer {nada}"}).status_code == 401


def test_auditoria_solo_inspector(cli):
    assert cli.get("/v1/auditoria", headers=cab()).status_code == 403
    assert cli.get("/v1/auditoria", headers=cab("servicio-banco", "servicio")).status_code == 403
    r = cli.get("/v1/auditoria", headers=cab("prof", "inspector"))
    assert r.status_code == 200
    assert {"aceptadas", "entregadas", "fallidas", "en_cola"} <= r.json().keys()


def test_idempotencia(cli):
    clave = uuid.uuid4().hex
    r1 = post_aviso(cli, clave=clave)
    r2 = post_aviso(cli, clave=clave)
    assert r1.status_code == r2.status_code == 202 and r1.json()["id"] == r2.json()["id"]
    assert r2.headers.get("Idempotent-Replayed") == "true"
    assert post_aviso(cli, clave=clave, texto="otro").status_code == 409
    sin = cli.post("/v1/notificaciones", json={"destinatario": "a", "canal": "sms", "texto": "t", "prioridad": "alta"},
                   headers=cab("servicio-banco", "servicio"))
    assert sin.status_code == 400 and sin.json()["error"] == "falta_idempotency_key"


def test_validacion_400(cli):
    h = cab("servicio-banco", "servicio", **{"Idempotency-Key": uuid.uuid4().hex})
    malos = [
        {"destinatario": "ana", "canal": "sms", "texto": "", "prioridad": "alta"},              # vacío
        {"destinatario": "ana", "canal": "sms", "texto": "x" * 201, "prioridad": "alta"},       # largo
        {"destinatario": "ana", "canal": "sms", "texto": "x"},                                  # falta campo
        {"destinatario": "ana", "canal": "sms", "texto": "x", "prioridad": "alta", "extra": 1},  # campo de más
        {"destinatario": 5, "canal": "sms", "texto": "x", "prioridad": "alta"},                  # tipo
        ["no", "es", "un", "objeto"],
    ]
    for cuerpo in malos:
        r = cli.post("/v1/notificaciones", json=cuerpo, headers=h)
        assert r.status_code == 400, cuerpo
        assert {"error", "detalle"} <= r.json().keys()
    roto = cli.post("/v1/notificaciones", content=b"{roto", headers=h | {"Content-Type": "application/json"})
    assert roto.status_code == 400
    larga = cab("servicio-banco", "servicio", **{"Idempotency-Key": "k" * 101})
    assert cli.post("/v1/notificaciones", headers=larga, json={
        "destinatario": "a", "canal": "sms", "texto": "t", "prioridad": "alta"}).status_code == 400


def test_cuerpo_70kb_413(cli):
    r = cli.post("/v1/notificaciones", content=b"x" * 70_000,
                 headers=cab("servicio-banco", "servicio", **{"Idempotency-Key": "g", "Content-Type": "application/json"}))
    assert r.status_code == 413 and r.json()["error"] == "cuerpo_demasiado_grande"


def test_autorizacion_por_objeto_403(cli):
    nid = post_aviso(cli, sub="servicio-banco").json()["id"]
    assert cli.get(f"/v1/notificaciones/{nid}", headers=cab("servicio-banco", "servicio")).status_code == 200
    assert cli.get(f"/v1/notificaciones/{nid}", headers=cab("servicio-hospital", "servicio")).status_code == 403
    assert cli.get(f"/v1/notificaciones/{nid}", headers=cab("ana")).status_code == 403
    assert cli.get(f"/v1/notificaciones/{nid}", headers=cab("prof", "inspector")).status_code == 200
    assert cli.get("/v1/buzon/ana", headers=cab("luis")).status_code == 403


def test_evento_repetido_una_vez(cli):
    ev = {"id": uuid.uuid4().hex, "tipo": "prueba", "origen": "test", "fecha": "2026-12-08T10:00:00Z", "datos": {}}
    h = cab("servicio-x", "servicio")
    assert cli.post("/v1/eventos", json=ev, headers=h).json()["estado"] == "procesado"
    assert cli.post("/v1/eventos", json=ev, headers=h).json()["estado"] == "repetido"
    assert cli.post("/v1/eventos", json=ev, headers=cab("ana")).status_code == 403


def test_limite_429(cli):
    h = cab("acaparador")
    respuestas = [cli.get("/v1/buzon/acaparador", headers=h) for _ in range(60)]
    con_429 = [r for r in respuestas if r.status_code == 429]
    assert con_429 and con_429[0].headers["Retry-After"] == "1"
    assert {"error", "detalle"} <= con_429[0].json().keys()


def test_errores_siempre_json(cli):
    for r in (cli.get("/v1/notificaciones/nada", headers=cab("prof", "inspector")),
              cli.get("/no/existe"),
              cli.get("/v1/buzon/ana?limite=0", headers=cab("ana"))):
        assert r.status_code in (400, 404)
        assert r.headers["content-type"].startswith("application/json")
