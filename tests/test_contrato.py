"""Contrato común (enunciado, sección 3). Añadid aquí las pruebas de vuestros endpoints."""
import uuid

from tests.conftest import cab, token


def test_salud_e_info(cli):
    assert cli.get("/salud/vivo").status_code == 200
    assert cli.get("/salud/listo").status_code == 200
    assert {"servicio", "pareja", "version", "dependencias"} <= cli.get("/info").json().keys()
    assert "p99_ms" in cli.get("/metricas").json()


def test_sin_token_401_y_token_caducado_401(cli):
    assert cli.get("/v1/auditoria").status_code == 401
    caducado = {"Authorization": f"Bearer {token(exp=-10)}"}
    assert cli.get("/v1/auditoria", headers=caducado).status_code == 401
    assert cli.get("/v1/auditoria", headers={"Authorization": "Bearer basura"}).status_code == 401


def test_auditoria_solo_inspector(cli):
    assert cli.get("/v1/auditoria", headers=cab()).status_code == 403
    assert cli.get("/v1/auditoria", headers=cab("prof", "inspector")).status_code == 200


def test_idempotencia(cli):
    clave = uuid.uuid4().hex
    cuerpo = {"texto": "hola", "importe_cent": 100}
    r1 = cli.post("/v1/registros", json=cuerpo, headers=cab(**{"Idempotency-Key": clave}))
    r2 = cli.post("/v1/registros", json=cuerpo, headers=cab(**{"Idempotency-Key": clave}))
    assert r1.status_code == r2.status_code == 201 and r1.json()["id"] == r2.json()["id"]
    otro = cli.post("/v1/registros", json={"texto": "otro", "importe_cent": 1}, headers=cab(**{"Idempotency-Key": clave}))
    assert otro.status_code == 409
    assert cli.post("/v1/registros", json=cuerpo, headers=cab()).status_code == 400   # sin clave


def test_validacion_400(cli):
    h = cab(**{"Idempotency-Key": uuid.uuid4().hex})
    assert cli.post("/v1/registros", json={"texto": "x", "importe_cent": -5}, headers=h).status_code == 400
    assert cli.post("/v1/registros", content=b"{roto", headers=h | {"Content-Type": "application/json"}).status_code == 400


def test_autorizacion_por_objeto_403(cli):
    r = cli.post("/v1/registros", json={"texto": "mio", "importe_cent": 1}, headers=cab("ana", **{"Idempotency-Key": uuid.uuid4().hex}))
    rid = r.json()["id"]
    assert cli.get(f"/v1/registros/{rid}", headers=cab("ana")).status_code == 200
    assert cli.get(f"/v1/registros/{rid}", headers=cab("luis")).status_code == 403


def test_evento_repetido_una_vez(cli):
    ev = {"id": uuid.uuid4().hex, "tipo": "prueba", "origen": "test", "datos": {}}
    h = cab("servicio-x", "servicio")
    assert cli.post("/v1/eventos", json=ev, headers=h).json()["estado"] == "procesado"
    assert cli.post("/v1/eventos", json=ev, headers=h).json()["estado"] == "repetido"


def test_limite_429(cli):
    h = cab("acaparador")
    codigos = [cli.get("/v1/registros/nada", headers=h).status_code for _ in range(60)]
    assert 429 in codigos
