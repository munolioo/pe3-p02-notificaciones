"""Eventos consumidos (S8), analítica MapReduce (S12) y copias de seguridad (S9)."""
import sqlite3
import uuid

from app import analitica, config, copias, trabajador
from app.comun import db
from tests.conftest import cab, post_aviso

SERV = cab("servicio-identidad", "servicio")
INSPECTOR = cab("prof", "inspector")


def evento(tipo, datos, origen="identidad"):
    return {"id": uuid.uuid4().hex, "tipo": tipo, "origen": origen, "fecha": "2026-12-08T10:00:00Z", "datos": datos}


def avisos():
    with db.lectura() as c:
        return [dict(f) for f in c.execute("SELECT * FROM notificaciones ORDER BY creado")]


def test_cuatro_tipos_se_convierten_en_avisos(cli, cola_vacia):
    casos = [("sesion.sospechosa", {"usuario": "ana"}, "identidad", "alta"),
             ("incidente.asignado", {"id": "inc-7", "afectado": "luis", "hospital": "H. Norte"}, "emergencias", "alta"),
             ("pago.rechazado", {"id": "p-1", "pagador": "eva", "importe_cent": 1250}, "pagos", "normal"),
             ("declaracion.resuelta", {"id": "d-9", "contribuyente": "leo", "resultado": "a devolver"}, "hacienda", "normal")]
    for tipo, datos, origen, _ in casos:
        r = cli.post("/v1/eventos", json=evento(tipo, datos, origen), headers=SERV)
        assert r.json() == {"estado": "procesado"}
    av = avisos()
    assert [(a["destinatario"], a["prioridad"], a["emisor"]) for a in av] == \
           [("ana", "alta", "identidad"), ("luis", "alta", "emergencias"), ("eva", "normal", "pagos"), ("leo", "normal", "hacienda")]
    assert "12.50 €" in av[2]["texto"] and "H. Norte" in av[1]["texto"] and "a devolver" in av[3]["texto"]
    assert all(a["origen_evento"] for a in av) and all(len(a["texto"]) <= 200 for a in av)


def test_evento_repetido_un_solo_aviso(cli, cola_vacia):
    ev = evento("sesion.sospechosa", {"usuario": "ana"})
    for _ in range(4):
        cli.post("/v1/eventos", json=ev, headers=SERV)
    assert len(avisos()) == 1


def test_eventos_raros_no_rompen(cli, cola_vacia):
    raros = [evento("otro.tipo", {"usuario": "ana"}),
             evento("pago.rechazado", {"importe_cent": 5}),                 # sin destinatario
             evento("pago.rechazado", {"pagador": ""}),
             evento("pago.rechazado", {"pagador": {"no": "es texto"}}),
             evento("sesion.sospechosa", "no es un objeto"),
             evento("pago.rechazado", {"pagador": "x" * 500, "texto": "y" * 900})]
    for ev in raros:
        assert cli.post("/v1/eventos", json=ev, headers=SERV).status_code == 200
    av = avisos()
    assert len(av) == 1 and len(av[0]["destinatario"]) == 200 and len(av[0]["texto"]) == 200
    falta = {"id": "a", "tipo": "x", "origen": "y"}                         # sin «datos»
    assert cli.post("/v1/eventos", json=falta, headers=SERV).status_code == 400


def test_evento_alta_adelanta_a_la_cola(cli, cola_vacia):
    for _ in range(60):
        post_aviso(cli, sub="servicio-hacienda", destinatario="masivo")
    cli.post("/v1/eventos", json=evento("sesion.sospechosa", {"usuario": "victima"}), headers=SERV)
    trabajador.una_vuelta(lote=5)
    assert cli.get("/v1/buzon/victima", headers=cab("victima")).json()["total"] == 1


def test_analitica_mapreduce(cli, cola_vacia):
    for i in range(10):
        post_aviso(cli, sub="servicio-banco", prioridad="alta" if i < 3 else "normal", canal="fax" if i == 9 else "sms")
    post_aviso(cli, sub="servicio-pagos", prioridad="Alta")
    trabajador.una_vuelta(lote=6)
    filas = {(f["emisor"], f["prioridad"]): f for f in cli.get("/v1/analitica", headers=INSPECTOR).json()["filas"]}
    assert filas[("servicio-banco", "alta")]["total"] == 3 and filas[("servicio-banco", "alta")]["enviadas"] == 3
    assert filas[("servicio-pagos", "alta")]["total"] == 1              # «Alta» y «alta» son la misma clave
    normal = filas[("servicio-banco", "normal")]
    assert normal["total"] == 7 and normal["enviadas"] + normal["fallidas"] + normal["en_cola"] == 7
    assert analitica.ejecutar_lote() == 3
    guardado = cli.get("/v1/analitica", headers=INSPECTOR).json()
    assert guardado["generado"] and len(guardado["filas"]) == 3
    assert cli.get("/v1/analitica", headers=cab("servicio-banco", "servicio")).status_code == 403


def test_mapreduce_combinador_y_particiones_dan_lo_mismo():
    filas = [{"emisor": f"s{i % 3}", "prioridad": "alta" if i % 2 else "normal",
              "estado": ("enviada", "fallida", "en_cola")[i % 3], "creado": 0.0, "entregado": float(i)} for i in range(200)]
    a = analitica.mapreduce(filas)
    analitica.R = 1
    try:
        b = analitica.mapreduce(filas)
    finally:
        analitica.R = 4
    quita = lambda xs: [{k: v for k, v in x.items() if k != "generado"} for x in xs]
    assert quita(a) == quita(b)
    assert sum(f["total"] for f in a) == 200
    assert analitica.percentil([1, 2, 3, 4, 100], 0.99) == 100 and analitica.percentil([], 0.5) is None


def test_copia_y_restauracion(cli, cola_vacia, tmp_path):
    for i in range(25):
        post_aviso(cli, destinatario="copiada")
    trabajador.una_vuelta(lote=10)
    antes = cli.get("/v1/auditoria", headers=INSPECTOR).json()
    fichero = copias.hacer(str(tmp_path), conservar=2)
    copias.hacer(str(tmp_path), conservar=2)
    # la copia es una base de datos completa y consistente
    con = sqlite3.connect(fichero)
    assert con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert con.execute("SELECT COUNT(*) FROM notificaciones").fetchone()[0] == 25
    assert con.execute("SELECT COUNT(*) FROM buzon").fetchone()[0] == 10
    con.close()
    # restaurar sobre OTRO fichero (no tocamos la base de datos de las pruebas)
    destino = str(tmp_path / "restaurada.db")
    copias.restaurar(fichero, destino)
    con = sqlite3.connect(destino)
    assert con.execute("SELECT COUNT(*) FROM notificaciones WHERE estado='en_cola'").fetchone()[0] == antes["en_cola"]
    con.close()


def test_copias_rota_las_viejas(tmp_path, monkeypatch):
    import time as t
    nombres = iter(f"copia-2026120{i}-000000.db" for i in range(1, 9))
    monkeypatch.setattr(t, "strftime", lambda fmt: next(nombres))
    for _ in range(5):
        copias.hacer(str(tmp_path), conservar=3)
    assert [p.split("copia-")[1] for p in copias.listar(str(tmp_path))] == \
           ["20261203-000000.db", "20261204-000000.db", "20261205-000000.db"]
    assert config.DB_RUTA                     # la base de datos original sigue en su sitio
