"""Endpoints de P02: POST (202), estado, buzón y auditoría."""
import uuid

from app import trabajador
from tests.conftest import cab, post_aviso

INSPECTOR = cab("prof", "inspector")


def auditoria(cli):
    return cli.get("/v1/auditoria", headers=INSPECTOR).json()


def test_post_202_en_cola(cli, cola_vacia):
    r = post_aviso(cli, prioridad="alta")
    assert r.status_code == 202
    assert r.json()["estado"] == "en_cola" and len(r.json()["id"]) == 32
    a = auditoria(cli)
    assert (a["aceptadas"], a["en_cola"], a["entregadas"]) == (1, 1, 0)


def test_post_roles(cli):
    cuerpo = {"destinatario": "ana", "canal": "sms", "texto": "x", "prioridad": "alta"}
    for rol, esperado in (("ciudadano", 403), ("profesional", 403), ("servicio", 202), ("inspector", 202)):
        r = cli.post("/v1/notificaciones", json=cuerpo, headers=cab(f"u-{rol}", rol, **{"Idempotency-Key": uuid.uuid4().hex}))
        assert r.status_code == esperado, rol


def test_post_repetido_no_duplica(cli, cola_vacia):
    clave = uuid.uuid4().hex
    ids = {post_aviso(cli, clave=clave).json()["id"] for _ in range(5)}
    assert len(ids) == 1 and auditoria(cli)["aceptadas"] == 1


def test_misma_clave_distinto_servicio_son_dos(cli, cola_vacia):
    """La clave es por cliente (sub): dos servicios pueden usar la misma sin pisarse."""
    a = post_aviso(cli, sub="servicio-banco", clave="k-comun").json()["id"]
    b = post_aviso(cli, sub="servicio-pagos", clave="k-comun").json()["id"]
    assert a != b and auditoria(cli)["aceptadas"] == 2


def test_estado_y_buzon_tras_entrega(cli, cola_vacia):
    nid = post_aviso(cli, destinatario="eva", texto="tu cita es mañana").json()["id"]
    e = cli.get(f"/v1/notificaciones/{nid}", headers=cab("servicio-banco", "servicio")).json()
    assert e["estado"] == "en_cola" and e["intentos"] == 0
    assert cli.get("/v1/buzon/eva", headers=cab("eva")).json() == {"usuario": "eva", "total": 0, "avisos": []}
    trabajador.una_vuelta()
    e = cli.get(f"/v1/notificaciones/{nid}", headers=cab("servicio-banco", "servicio")).json()
    assert e["estado"] == "enviada" and e["intentos"] == 1 and e["entregado"] >= e["creado"]
    b = cli.get("/v1/buzon/eva", headers=cab("eva")).json()
    assert b["total"] == 1 and b["avisos"][0]["texto"] == "tu cita es mañana" and b["avisos"][0]["id"] == nid
    assert cli.get("/v1/buzon/eva", headers=INSPECTOR).json()["total"] == 1
    a = auditoria(cli)
    assert (a["entregadas"], a["en_buzon"], a["en_cola"]) == (1, 1, 0)
    assert a["invariantes"]["buzon_igual_entregadas"]


def test_buzon_limite(cli, cola_vacia):
    for i in range(120):
        post_aviso(cli, sub=f"servicio-s{i % 7}", destinatario="lote", texto=f"aviso {i}")
    trabajador.una_vuelta(lote=500)
    r = cli.get("/v1/buzon/lote", headers=cab("lote")).json()
    assert r["total"] == 120 and len(r["avisos"]) == 120                # por defecto, todos (hasta 1000)
    assert len(cli.get("/v1/buzon/lote?limite=100", headers=cab("lote")).json()["avisos"]) == 100
    assert cli.get("/v1/buzon/lote?limite=10001", headers=cab("lote")).status_code == 400
    assert cli.get("/v1/buzon/lote?limite=abc", headers=cab("lote")).status_code == 400


def test_canal_desconocido_fallida_sin_reintentos(cli, cola_vacia):
    nid = post_aviso(cli, canal="paloma-mensajera").json()["id"]        # válido según el contrato → 202
    trabajador.una_vuelta()
    e = cli.get(f"/v1/notificaciones/{nid}", headers=INSPECTOR).json()
    assert e["estado"] == "fallida" and e["intentos"] == 1 and "canal" in e["motivo"]
    a = auditoria(cli)
    assert (a["fallidas"], a["en_buzon"]) == (1, 0)


def test_metricas_cola_y_panel(cli, cola_vacia):
    post_aviso(cli, prioridad="alta"); post_aviso(cli, prioridad="baja"); post_aviso(cli)
    q = cli.get("/metricas/cola").json()
    assert (q["en_cola"], q["en_cola_alta"], q["en_cola_normal"], q["en_cola_baja"]) == (3, 1, 1, 1)
    assert "alerta" in q and "eventos_pendientes" in q
    p = cli.get("/panel")
    assert p.status_code == 200 and "text/html" in p.headers["content-type"] and "/metricas/cola" in p.text


def test_alerta_espera_alta(cli, cola_vacia):
    from app.comun import db
    post_aviso(cli, prioridad="alta")
    with db.transaccion() as c:                       # simulamos que lleva 60 s esperando
        c.execute("UPDATE notificaciones SET creado=creado-60")
    q = cli.get("/metricas/cola").json()
    assert q["alerta"] and any("prioridad alta" in m for m in q["motivos"])


def test_auditoria_cuadra_tras_mezcla(cli, cola_vacia):
    for i in range(30):
        post_aviso(cli, canal="fax" if i % 10 == 0 else "push")
    trabajador.una_vuelta(lote=20)
    a = auditoria(cli)
    assert a["aceptadas"] == 30 == a["entregadas"] + a["fallidas"] + a["en_cola"]
    assert a["en_cola"] > 0 and a["en_buzon"] == a["entregadas"]


def test_acuerdo_p04_banco(cli, cola_vacia):
    """Formato acordado con P04 (README, «Acuerdos con otros grupos»): una transferencia = dos avisos."""
    for sentido, titular in (("salida", "ciudadano-1"), ("entrada", "ciudadano-2")):
        campos = dict(destinatario=titular, canal="app", prioridad="normal",
                      texto="Transferencia: 10,00 € (ES00BANC…)")
        r1 = post_aviso(cli, sub="servicio-banco", clave=f"banco-mov-77-{sentido}", **campos)
        r2 = post_aviso(cli, sub="servicio-banco", clave=f"banco-mov-77-{sentido}", **campos)   # reintento
        assert r1.status_code == r2.status_code == 202 and r1.json()["id"] == r2.json()["id"]
    trabajador.una_vuelta()
    for titular in ("ciudadano-1", "ciudadano-2"):
        assert cli.get(f"/v1/buzon/{titular}", headers=cab(titular)).json()["total"] == 1   # «app» se entrega
