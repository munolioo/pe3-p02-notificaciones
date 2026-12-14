"""Eventos consumidos (S8), analítica MapReduce (S12) y copias de seguridad (S9)."""
import pytest
import sqlite3
import uuid

from app import analitica, config, copias, trabajador
from app.comun import db
from tests.conftest import cab, post_aviso

SERV = cab("servicio-identidad", "servicio")
INSPECTOR = cab("prof", "inspector")


def de(origen):
    """Token del servicio que manda el evento: el origen tiene que ser el suyo (regla común, PR #75)."""
    return cab(f"servicio-{origen}", "servicio")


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
        r = cli.post("/v1/eventos", json=evento(tipo, datos, origen), headers=de(origen))
        assert r.json() == {"estado": "procesado"}
    av = avisos()
    assert [(a["destinatario"], a["prioridad"], a["emisor"]) for a in av] == \
           [("ana", "alta", "identidad"), ("luis", "alta", "emergencias"), ("eva", "normal", "pagos"), ("leo", "normal", "hacienda")]
    assert "p-1" in av[2]["texto"] and "inc-7" in av[1]["texto"] and "d-9" in av[3]["texto"]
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
             evento("pago.rechazado", {"pagador": "x" * 500, "id": "y" * 900})]
    for ev in raros:
        assert cli.post("/v1/eventos", json=ev, headers=SERV).status_code == 200
    av = avisos()
    assert len(av) == 1 and len(av[0]["destinatario"]) == 200 and len(av[0]["texto"]) <= 200
    falta = {"id": "a", "tipo": "x", "origen": "y"}                         # sin «datos»
    assert cli.post("/v1/eventos", json=falta, headers=SERV).status_code == 400
    sin_fecha = {"id": "b", "tipo": "x", "origen": "y", "datos": {}}        # «fecha» es obligatoria
    assert cli.post("/v1/eventos", json=sin_fecha, headers=SERV).status_code == 400
    mala = {**sin_fecha, "fecha": "ayer"}
    assert cli.post("/v1/eventos", json=mala, headers=SERV).status_code == 400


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


# --- Arreglos de la revisión del 10/12 --------------------------------------------------------------------

def test_copia_termina_con_escrituras_continuas(cli, cola_vacia, tmp_path):
    """Por trozos (pages=256), cada escritura de otra conexión reiniciaba la copia: con carga no acababa nunca."""
    import threading
    import time
    con = sqlite3.connect(config.DB_RUTA, timeout=10)
    con.executemany("INSERT INTO notificaciones (id, emisor, destinatario, canal, texto, prioridad, peso, estado,"
                    " intentos, creado) VALUES (?,?,?,?,?,?,?,?,?,?)",
                    [(uuid.uuid4().hex, "servicio-x", "u", "sms", "x" * 200, "normal", 1, "fallida", 5, time.time())
                     for _ in range(30_000)])          # varios MB: muchos trozos de 256 páginas
    con.commit()
    parar = threading.Event()

    def escritor():
        w = sqlite3.connect(config.DB_RUTA, timeout=10)
        while not parar.is_set():
            w.execute("UPDATE turnos SET hasta=hasta WHERE 0")      # escritura real que no cambia nada
            w.execute("INSERT OR REPLACE INTO turnos (nombre, dueno, hasta) VALUES ('prueba', 'x', ?)", (time.time(),))
            w.commit()
            time.sleep(0.002)
        w.close()
    hilo = threading.Thread(target=escritor, daemon=True)
    hilo.start()
    resultado = {}
    copia = threading.Thread(target=lambda: resultado.update(f=copias.hacer(str(tmp_path), conservar=2)), daemon=True)
    t = time.time()
    copia.start()
    copia.join(timeout=20)
    parar.set()
    hilo.join()
    con.execute("DELETE FROM turnos WHERE nombre='prueba'"); con.commit(); con.close()
    assert "f" in resultado, "la copia no terminó en 20 s con escrituras continuas"
    assert time.time() - t < 20
    assert sqlite3.connect(resultado["f"]).execute("PRAGMA integrity_check").fetchone()[0] == "ok"


@pytest.mark.parametrize("canal", [["sms"], {"a": 1}, 7, None, "fax"])
def test_evento_con_canal_raro_no_da_500(cli, cola_vacia, canal):
    r = cli.post("/v1/eventos", json=evento("sesion.sospechosa", {"usuario": "ana", "canal": canal}), headers=SERV)
    assert r.status_code == 200, r.text
    assert avisos()[-1]["canal"] == "push"


def test_auditoria_cuadra_mientras_el_trabajador_entrega(cli, cola_vacia):
    """Antes cada SELECT veía un momento distinto: con entregas en marcha salía «descuadrada» sin estarlo."""
    import threading
    for _ in range(400):
        post_aviso(cli, destinatario="foto")
    malas, parar = [], threading.Event()

    def trabajar():
        while not parar.is_set() and trabajador.una_vuelta(lote=5):
            pass
    hilo = threading.Thread(target=trabajar, daemon=True)
    hilo.start()
    while hilo.is_alive():
        a = cli.get("/v1/auditoria", headers=INSPECTOR).json()
        if not all(a["invariantes"].values()) or a["aceptadas"] != a["entregadas"] + a["fallidas"] + a["en_cola"]:
            malas.append(a)
    parar.set()
    assert not malas, malas[:2]


def test_outbox_descarta_si_el_destino_lo_rechaza(cli, cola_vacia, monkeypatch):
    """Un 4xx (400, 403, 404…) no se arregla reintentando: se marca como descartado y el outbox se vacía.
    Un 429 o 5xx sí se reintenta."""
    import httpx
    from app.comun import cliente, eventos

    for codigo in (404, 429):
        with db.transaccion() as c:
            c.execute("DELETE FROM outbox")
            eventos.publicar(c, "banco", "notificacion.enviada", {"id": "x"})
        respuesta = httpx.Response(codigo, request=httpx.Request("POST", "http://banco/v1/eventos"))
        def falso(*a, **k):
            if codigo == 429:
                raise httpx.HTTPStatusError("x", request=respuesta.request, response=respuesta)
            return respuesta
        monkeypatch.setattr(cliente, "llamar", falso)
        eventos._enviar_pendientes()
        with db.lectura() as c:
            enviado, intentos = c.execute("SELECT enviado, intentos FROM outbox").fetchone()
        assert (enviado, intentos) == ((2, 0) if codigo == 404 else (0, 1))
    assert eventos.pendientes() == 1          # solo cuenta el 429 (pendiente de reintento)


def test_acuerdo_p05_declaracion_resuelta(cli, cola_vacia):
    """Formato acordado con P05 (README, «Acuerdos con otros grupos»)."""
    ev = evento("declaracion.resuelta", {"destinatario": "ciudadano-7", "declaracion": "dec-2026-42", "ejercicio": 2025,
                                         "resultado": "a_devolver", "importe_cent": 31250}, origen="hacienda")
    for _ in range(2):                                                  # el reintento de su outbox → 200
        assert cli.post("/v1/eventos", json=ev, headers=de("hacienda")).status_code == 200
    av = avisos()
    assert len(av) == 1 and av[0]["destinatario"] == "ciudadano-7" and av[0]["prioridad"] == "normal"
    assert "dec-2026-42" in av[0]["texto"]


def test_acuerdo_p08_incidente_asignado(cli, cola_vacia):
    """Formato acordado con P08 (README, «Acuerdos con otros grupos»)."""
    ev = evento("incidente.asignado", {"llamante": "ciudadano-3", "incidente_id": "inc-0815"}, origen="emergencias")
    assert cli.post("/v1/eventos", json=ev, headers=de("emergencias")).json() == {"estado": "procesado"}
    av = avisos()
    assert len(av) == 1 and av[0]["destinatario"] == "ciudadano-3" and av[0]["prioridad"] == "alta"
    assert "inc-0815" in av[0]["texto"]


def test_acuerdo_p01_sesion_sospechosa(cli, cola_vacia):
    """Formato acordado con P01 (README, «Acuerdos con otros grupos»)."""
    ev = evento("sesion.sospechosa", {"usuario": "ciudadano-9"}, origen="identidad")
    assert cli.post("/v1/eventos", json=ev, headers=SERV).json() == {"estado": "procesado"}
    av = avisos()
    assert len(av) == 1 and av[0]["destinatario"] == "ciudadano-9" and av[0]["prioridad"] == "alta"


def test_acuerdo_p05_iban_no_verificado(cli, cola_vacia):
    """P05: si en 24 h no verifican el IBAN, llega otro evento de la misma declaración con un motivo."""
    base = {"destinatario": "ciudadano-7", "contribuyente": "ciudadano-7", "declaracion": "dec-2026-42",
            "ejercicio": 2025, "resultado": "a_devolver", "importe_cent": 31250}
    for datos in (base, base | {"cobro_estado": "rechazado", "motivo": "iban_no_verificado"}, base | {"motivo": ["raro"]}):
        assert cli.post("/v1/eventos", json=evento("declaracion.resuelta", datos, "hacienda"), headers=de("hacienda")).status_code == 200
    textos = [a["texto"] for a in avisos()]
    assert len(textos) == 3 and all("dec-2026-42" in t and len(t) <= 200 for t in textos)
    assert "no está verificada" in textos[1] and "no está verificada" not in textos[0] + textos[2]


def test_eventos_como_los_manda_el_repositorio_de_la_clase(cli, cola_vacia):
    """Sobre idéntico al de app/comun/eventos.publicar del repositorio de la clase (12/12): «fecha» con
    datetime.now(timezone.utc).isoformat() (microsegundos y +00:00) y «origen» = SERVICIO. Datos reales de
    su código: P08 (DatosAvisoAsignacion.model_dump()) y P01 (registro.creado, el ejemplo de la plantilla)."""
    from datetime import datetime, timezone

    def sobre(tipo, origen, datos):
        return {"id": uuid.uuid4().hex, "tipo": tipo, "origen": origen,
                "fecha": datetime.now(timezone.utc).isoformat(), "datos": datos}
    p08 = sobre("incidente.asignado", "emergencias",
                {"incidente_id": "inc-1", "gravedad": 5, "llamante": "ciudadano-4", "prioridad": "alta"})
    p05 = sobre("declaracion.resuelta", "hacienda",
                {"declaracion": "d-1", "destinatario": "ciudadano-5", "contribuyente": "ciudadano-5",
                 "ejercicio": 2025, "resultado": "a_pagar", "importe_cent": 1000})
    p01 = sobre("registro.creado", "identidad", {"id": "r-1", "dueno": "ciudadano-6"})
    for ev, esperado in ((p08, "procesado"), (p05, "procesado"), (p01, "procesado"), (p08, "repetido")):
        r = cli.post("/v1/eventos", json=ev, headers=de(ev["origen"]) | {"Idempotency-Key": ev["id"]})
        assert (r.status_code, r.json()) == (200, {"estado": esperado})
    av = {a["destinatario"]: a for a in avisos()}
    assert set(av) == {"ciudadano-4", "ciudadano-5"}                   # registro.creado no genera aviso
    assert av["ciudadano-4"]["prioridad"] == "alta" and "inc-1" in av["ciudadano-4"]["texto"]
    assert av["ciudadano-5"]["emisor"] == "hacienda" and "d-1" in av["ciudadano-5"]["texto"]


def test_origen_de_otro_servicio_403(cli, cola_vacia):
    """Regla común de la clase (PR #75, 14/12): un servicio solo manda eventos con su propio nombre.
    Si no, cualquiera con cuenta de servicio colaría un «incidente.asignado» (prioridad alta) como si fuera el 112."""
    falso = evento("incidente.asignado", {"llamante": "ciudadano-3", "incidente_id": "inc-1"}, origen="emergencias")
    r = cli.post("/v1/eventos", json=falso, headers=de("banco"))
    assert r.status_code == 403 and r.json()["error"] == "origen_no_permitido"
    assert avisos() == []
    assert cli.post("/v1/eventos", json=falso, headers=de("emergencias")).json() == {"estado": "procesado"}
    otro = evento("sesion.sospechosa", {"usuario": "ana"}, origen="identidad")
    assert cli.post("/v1/eventos", json=otro, headers=INSPECTOR).status_code == 200   # el inspector, sí
    assert cli.post("/v1/eventos", json=otro, headers=cab("ana")).status_code == 403  # un ciudadano, no (rol)
