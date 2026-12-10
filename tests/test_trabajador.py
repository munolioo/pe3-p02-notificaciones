"""El trabajador: prioridad, como mucho una vez, reintentos y concurrencia (hito S5/S6)."""
import sqlite3
import threading
import time

import pytest

from app import config, dominio, trabajador
from app.comun import db
from tests.conftest import cab, post_aviso


def encolar_directo(n, prioridad="normal", destinatario="ana", canal="sms", emisor="servicio-banco"):
    with db.transaccion() as c:
        return [dominio.encolar(c, emisor, destinatario, canal, f"m{i}", prioridad) for i in range(n)]


def orden_entrega():
    with db.lectura() as c:
        return [r[0] for r in c.execute("SELECT n.prioridad FROM buzon b JOIN notificaciones n"
                                        " ON n.id=b.notificacion_id ORDER BY b.entregado, b.rowid")]


def test_prioridad_alta_adelanta_con_cola_llena(cli, cola_vacia):
    encolar_directo(300, "normal")
    time.sleep(0.01)
    encolar_directo(5, "alta")                         # llegan DESPUÉS de 300 normales
    encolar_directo(3, "baja")
    trabajador.una_vuelta(lote=10)
    primeras = orden_entrega()
    assert primeras[:5] == ["alta"] * 5                # las altas salen en la primera vuelta
    while trabajador.una_vuelta(lote=50):
        pass
    orden = orden_entrega()
    assert len(orden) == 308 and orden[-3:] == ["baja"] * 3


def test_prioridad_dentro_de_un_lote_que_ya_esta_en_marcha(cli, cola_vacia):
    """Una alta que llega mientras se vacía la cola sale en la siguiente vuelta, no al final."""
    encolar_directo(200, "normal")
    trabajador.una_vuelta(lote=20)
    encolar_directo(1, "alta")
    trabajador.una_vuelta(lote=20)
    assert orden_entrega()[20] == "alta"


def test_sinonimos_de_prioridad(cli, cola_vacia):
    for p in ("ALTA", " alta ", "112", "fraude"):
        assert dominio.peso_de(p) == 2
    assert dominio.peso_de("baja") == 0 and dominio.peso_de("lo-que-sea") == 1 == dominio.peso_de("normal")


def test_una_vez_aunque_dos_trabajadores_compitan(cli, cola_vacia):
    ids = encolar_directo(500, "normal") + encolar_directo(100, "alta")
    errores = []

    def trabaja():
        try:
            while trabajador.una_vuelta(lote=7):
                pass
        except Exception as e:           # pragma: no cover
            errores.append(e)
    hilos = [threading.Thread(target=trabaja) for _ in range(6)]
    [h.start() for h in hilos]
    [h.join() for h in hilos]
    assert not errores
    with db.lectura() as c:
        assert tuple(c.execute("SELECT COUNT(*), COUNT(DISTINCT notificacion_id) FROM buzon").fetchone()) == (600, 600)
        assert c.execute("SELECT COUNT(*) FROM notificaciones WHERE estado='enviada' AND intentos=1").fetchone()[0] == 600
    assert set(ids) == {r for (r,) in sqlite3.connect(config.DB_RUTA).execute("SELECT notificacion_id FROM buzon")}


def test_buzon_rechaza_duplicado_por_esquema(cli, cola_vacia):
    (nid,) = encolar_directo(1)
    trabajador.una_vuelta()
    with pytest.raises(sqlite3.IntegrityError):
        with db.transaccion() as c:
            c.execute("INSERT INTO buzon (notificacion_id, usuario, entregado) VALUES (?, 'ana', 0)", (nid,))


def test_muerte_a_mitad_de_lote_no_entrega_nada(cli, cola_vacia, monkeypatch):
    """Si el proceso muere en mitad de la transacción (excepción), ROLLBACK: nada en el buzón y todo sigue en cola."""
    encolar_directo(10)
    llamadas = {"n": 0}

    def envio_que_muere(f):
        llamadas["n"] += 1
        if llamadas["n"] == 6:
            raise SystemExit("kill -9 simulado")
    monkeypatch.setattr(trabajador, "enviar_simulado", envio_que_muere)
    with pytest.raises(SystemExit):
        trabajador.una_vuelta(lote=10)
    with db.lectura() as c:
        assert c.execute("SELECT COUNT(*) FROM buzon").fetchone()[0] == 0
        assert c.execute("SELECT COUNT(*) FROM notificaciones WHERE estado='en_cola'").fetchone()[0] == 10
    monkeypatch.undo()
    trabajador.una_vuelta(lote=10)
    with db.lectura() as c:
        assert c.execute("SELECT COUNT(*) FROM buzon").fetchone()[0] == 10


def test_reintentos_y_fallida(cli, cola_vacia, monkeypatch):
    monkeypatch.setattr(trabajador, "FALLO_PCT", 1.0)       # el proveedor falla siempre
    monkeypatch.setattr(trabajador, "MAX_INTENTOS", 3)
    monkeypatch.setattr(trabajador, "espera_reintento", lambda i, p: 0.0)
    (nid,) = encolar_directo(1)
    for esperado in (1, 2):
        trabajador.una_vuelta()
        e = cli.get(f"/v1/notificaciones/{nid}", headers=cab("prof", "inspector")).json()
        assert (e["estado"], e["intentos"]) == ("en_cola", esperado)
    trabajador.una_vuelta()
    e = cli.get(f"/v1/notificaciones/{nid}", headers=cab("prof", "inspector")).json()
    assert (e["estado"], e["intentos"]) == ("fallida", 3)


def test_reintento_respeta_la_espera(cli, cola_vacia, monkeypatch):
    monkeypatch.setattr(trabajador, "FALLO_PCT", 1.0)
    encolar_directo(1)
    assert trabajador.una_vuelta() == 1
    assert trabajador.una_vuelta() == 0                       # aún no toca: proximo está en el futuro
    assert 0.08 < trabajador.espera_reintento(1, 2) < 0.13    # las altas se reintentan antes
    assert trabajador.espera_reintento(10, 1) <= 36


def test_sin_lista_no_se_publica_a_nadie(cli, cola_vacia, monkeypatch):
    monkeypatch.setenv("URL_BANCO", "http://127.0.0.1:1")
    monkeypatch.setattr(trabajador, "AVISAR_A", set())          # por defecto: nadie consume notificacion.*
    encolar_directo(3, emisor="servicio-banco")
    trabajador.una_vuelta()
    with db.lectura() as c:
        assert c.execute("SELECT COUNT(*) FROM outbox").fetchone()[0] == 0


def test_trabajador_publica_evento_al_emisor_si_esta_en_la_ciudad(cli, cola_vacia, monkeypatch):
    monkeypatch.setenv("URL_BANCO", "http://127.0.0.1:1")       # hay URL (aunque no conteste)
    monkeypatch.setattr(trabajador, "AVISAR_A", {"banco", "hospital", "notificaciones"})
    encolar_directo(2, emisor="servicio-banco")
    encolar_directo(1, emisor="servicio-hospital")             # sin URL: no se publica (se quedaría para siempre)
    encolar_directo(1, emisor="servicio-banco", canal="fax")
    trabajador.una_vuelta()
    with db.lectura() as c:
        tipos = sorted(r[0] for r in c.execute("SELECT tipo FROM outbox WHERE destino='banco'"))
        assert tipos == ["notificacion.enviada", "notificacion.enviada", "notificacion.fallida"]
        assert c.execute("SELECT COUNT(*) FROM outbox WHERE destino<>'banco'").fetchone()[0] == 0
    assert trabajador.destino_evento("servicio-notificaciones") is None
    assert trabajador.destino_evento("inspector") is None


def test_latido(tmp_path, monkeypatch):
    monkeypatch.setattr(dominio, "LATIDO", str(tmp_path / "latido"))
    trabajador.latir()
    assert (tmp_path / "latido").exists()


def test_post_concurrente_200_hilos(cli, cola_vacia):
    """200 POST a la vez desde 8 servicios: 200 aceptadas, ni una más ni una menos (BEGIN IMMEDIATE)."""
    resultados = []

    def lanza(i):
        r = post_aviso(cli, sub=f"servicio-c{i % 8}", clave=f"conc-{i}")
        resultados.append(r.status_code)
    hilos = [threading.Thread(target=lanza, args=(i,)) for i in range(200)]
    [h.start() for h in hilos]
    [h.join() for h in hilos]
    assert resultados.count(202) + resultados.count(429) == 200
    aceptadas = cli.get("/v1/auditoria", headers=cab("prof", "inspector")).json()["aceptadas"]
    assert aceptadas == resultados.count(202)


# --- P02: dos trabajadores (docker kill no reinicia) y tareas únicas por turno ---------------------------

def test_turno_uno_solo_y_relevo(cola_vacia, monkeypatch):
    monkeypatch.setattr(trabajador, "YO", "trabajador-A")
    assert trabajador.turno("outbox", 0.3, renovar=True)            # A coge el turno
    assert trabajador.turno("outbox", 0.3, renovar=True)            # y lo renueva mientras vive
    monkeypatch.setattr(trabajador, "YO", "trabajador-B")
    assert not trabajador.turno("outbox", 0.3, renovar=True)        # B no puede mientras A lo tenga
    time.sleep(0.35)                                                # A muere: su turno caduca
    assert trabajador.turno("outbox", 0.3, renovar=True)            # B releva a A
    monkeypatch.setattr(trabajador, "YO", "trabajador-A")
    assert not trabajador.turno("outbox", 0.3, renovar=True)        # A, si resucita, ya no lo tiene


def test_turno_sin_renovar_ni_el_propio_repite(cola_vacia, monkeypatch):
    monkeypatch.setattr(trabajador, "YO", "trabajador-A")
    assert trabajador.turno("copia", 60)
    assert not trabajador.turno("copia", 60)                        # nadie (ni A) repite la copia antes de tiempo


def test_turno_con_hilos_a_la_vez(cola_vacia, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    ganan = []

    def intento(i):
        # cada hilo se hace pasar por un trabajador distinto
        ahora = time.time()
        with db.transaccion() as c:
            c.execute("INSERT OR IGNORE INTO turnos (nombre, dueno, hasta) VALUES ('copia2', '', 0)")
            if c.execute("UPDATE turnos SET dueno=?, hasta=? WHERE nombre='copia2' AND hasta < ?",
                         (f"t{i}", ahora + 60, ahora)).rowcount == 1:
                ganan.append(i)
    with ThreadPoolExecutor(16) as ex:
        list(ex.map(intento, range(64)))
    assert len(ganan) == 1


def test_latido_propio(tmp_path, monkeypatch):
    monkeypatch.setattr(dominio, "LATIDO", str(tmp_path / "compartido"))
    monkeypatch.setattr(trabajador, "LATIDO_PROPIO", str(tmp_path / "propio"))
    trabajador.latir()
    assert (tmp_path / "compartido").exists() and (tmp_path / "propio").exists()
