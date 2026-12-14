"""Entradas incorrectas «como el profesor» (reglas de juego, punto 4): nunca un 500, siempre {error, detalle}."""
import uuid

import jwt
import pytest

from tests.conftest import CLAVE, cab

SERV = cab("servicio-x", "servicio")


def es_error(r, codigo):
    return r.status_code == codigo and {"error", "detalle"} <= r.json().keys()


@pytest.mark.parametrize("ev", [
    {"id": [1], "tipo": "x", "origen": "o", "datos": {}},
    {"id": "a", "tipo": ["x"], "origen": "o", "datos": {}},
    {"id": "a", "tipo": {"a": 1}, "origen": "o", "datos": {}},
    {"id": None, "tipo": "x", "origen": "o", "datos": {}},
    {"id": "", "tipo": "x", "origen": "o", "datos": {}},
    {"id": "x" * 201, "tipo": "x", "origen": "o", "datos": {}},
    {"id": 5, "tipo": "x", "origen": "o", "datos": {}},
    {"id": "a", "tipo": "x", "origen": None, "datos": {}},
    {"id": "a", "tipo": "x", "origen": "o", "datos": "texto"},
    {"id": "a", "tipo": "x", "origen": "o", "datos": [1]},
])
def test_evento_mal_formado_400(cli, ev):
    assert es_error(cli.post("/v1/eventos", json=ev, headers=SERV), 400)


def test_evento_json_anidado_no_rompe(cli):
    profundo = b"[" * 5000 + b"]" * 5000
    r = cli.post("/v1/eventos", content=b'{"id":"prof' + uuid.uuid4().hex.encode() + b'","tipo":"t","origen":"o","datos":{"a":' + profundo + b"}}",
                 headers=SERV | {"content-type": "application/json"})
    assert r.status_code in (200, 400)


def test_404_y_405_con_formato_del_contrato(cli):
    assert es_error(cli.get("/no/existe"), 404)
    assert es_error(cli.get("/v1/notificaciones", headers=SERV), 405)
    assert es_error(cli.put("/v1/notificaciones", headers=SERV, json={}), 405)


@pytest.mark.parametrize("cuerpo,ctype", [
    (b"null", "application/json"), (b"[]", "application/json"), (b"5", "application/json"),
    (b'{"destinatario":"a","canal":"sms","texto":"t","prioridad":"alta"}', "text/plain"),
    (b"", "application/json"), (b"\xff\xfe basura", "application/json"),
])
def test_post_cuerpos_raros_400(cli, cuerpo, ctype):
    r = cli.post("/v1/notificaciones", content=cuerpo,
                 headers=cab("servicio-x", "servicio", **{"Idempotency-Key": uuid.uuid4().hex, "content-type": ctype}))
    assert es_error(r, 400), r.text


def test_texto_raro_se_guarda_tal_cual(cli):
    raro = "x\'); DROP TABLE buzon;-- 🚑 ñ \u0000"
    r = cli.post("/v1/notificaciones", json={"destinatario": "ana", "canal": "sms", "texto": raro, "prioridad": "alta"},
                 headers=cab("servicio-x", "servicio", **{"Idempotency-Key": uuid.uuid4().hex}))
    assert r.status_code == 202
    e = cli.get(f"/v1/notificaciones/{r.json()['id']}", headers=cab("prof", "inspector"))
    assert e.status_code == 200


@pytest.mark.parametrize("claims", [
    {"sub": "x", "rol": "inspector"},                       # sin exp
    {"rol": "inspector", "exp": 2**31},                     # sin sub
    {"sub": 123, "rol": "inspector", "exp": 2**31},         # sub no es texto
])
def test_tokens_incompletos_401(cli, claims):
    t = jwt.encode(claims, CLAVE, algorithm="RS256", headers={"kid": "test"})
    assert es_error(cli.get("/v1/auditoria", headers={"Authorization": f"Bearer {t}"}), 401)


def test_rol_raro_403(cli):
    t = jwt.encode({"sub": "x", "rol": ["inspector"], "exp": 2**31}, CLAVE, algorithm="RS256", headers={"kid": "test"})
    assert es_error(cli.get("/v1/auditoria", headers={"Authorization": f"Bearer {t}"}), 403)


def test_kid_inventado_no_martillea_a_identidad(cli, monkeypatch):
    """Cada kid desconocido pedía las claves a Identidad. Ahora, como mucho una vez cada 10 s."""
    from app.comun import auth
    llamadas = []

    def caida():
        llamadas.append(1)
        raise OSError("caída")
    monkeypatch.setattr(auth, "_pedir_claves", caida)
    monkeypatch.setitem(auth._cache, "forzado", 0.0)
    for i in range(30):
        t = jwt.encode({"sub": "x", "rol": "inspector", "exp": 2**31}, CLAVE, algorithm="RS256", headers={"kid": f"falso{i}"})
        assert cli.get("/v1/auditoria", headers={"Authorization": f"Bearer {t}"}).status_code == 401
    assert len(llamadas) <= 1
    # y los tokens buenos siguen funcionando
    assert cli.get("/v1/auditoria", headers=cab("prof", "inspector")).status_code == 200


def test_arranque_en_frio_con_identidad_caida_usa_la_copia(tmp_path, monkeypatch):
    import json
    from app.comun import auth
    copia = tmp_path / "jwks.json"
    pub = jwt.algorithms.RSAAlgorithm.to_jwk(CLAVE.public_key(), as_dict=True) | {"kid": "frio"}
    copia.write_text(json.dumps({"keys": [pub]}), encoding="utf8")          # la dejó una ejecución anterior
    monkeypatch.setattr(auth, "COPIA", str(copia))
    monkeypatch.setattr(auth, "_cache", {"claves": {}, "hasta": 0.0, "forzado": 0.0})   # réplica recién arrancada
    monkeypatch.setattr(auth, "_pedir_claves", lambda: (_ for _ in ()).throw(OSError("Identidad caída")))
    t = jwt.encode({"sub": "x", "rol": "inspector", "exp": 2**31}, CLAVE, algorithm="RS256", headers={"kid": "frio"})
    assert auth.verificar(t)["sub"] == "x"


def test_cache_caducada_solo_espera_un_hilo(cli, monkeypatch):
    """Con la caché caducada e Identidad lenta, solo el hilo que va a Identidad espera; los demás no."""
    import threading
    import time
    from app.comun import auth

    def lenta():
        time.sleep(1.5)
        raise OSError("lenta")
    monkeypatch.setattr(auth, "_pedir_claves", lenta)
    monkeypatch.setitem(auth._cache, "hasta", 0.0)
    otro = threading.Thread(target=lambda: cli.get("/v1/auditoria", headers=cab("prof", "inspector")))
    otro.start()
    time.sleep(0.2)                           # el otro hilo ya está esperando a Identidad
    t = time.perf_counter()
    assert cli.get("/v1/auditoria", headers=cab("prof", "inspector")).status_code == 200
    assert time.perf_counter() - t < 0.5
    otro.join()
    assert auth._cache["hasta"] > time.time()  # tras el fallo, no se vuelve a intentar hasta dentro de 30 s



def test_arranque_en_frio_solo_un_hilo_va_a_identidad(monkeypatch):
    """Réplica recién arrancada (sin claves) e Identidad lenta: 8 peticiones a la vez → UNA sola descarga
    del JWKS. Antes cada hilo la repetía en fila al coger el cerrojo (lo vio el CI de GitHub, con 2 CPU)."""
    import threading
    import time
    from app.comun import auth

    import json
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(CLAVE.public_key())) | {"kid": "test"}
    jwks = {"keys": [jwk]}
    llamadas = []
    def lenta():
        llamadas.append(1)
        time.sleep(0.3)
        return jwks
    monkeypatch.setattr(auth, "_pedir_claves", lenta)
    monkeypatch.setattr(auth, "_cache", {"claves": {}, "hasta": 0.0, "forzado": 0.0})
    t = time.perf_counter()
    hilos = [threading.Thread(target=auth._cargar_jwks) for _ in range(8)]
    [h.start() for h in hilos]
    [h.join() for h in hilos]
    assert len(llamadas) == 1 and time.perf_counter() - t < 0.6    # antes: 8 llamadas y 2,4 s


def test_rotacion_de_claves_con_peticiones_a_la_vez(monkeypatch):
    """Identidad cambia de clave (P01 lo hace al reiniciar: «kid» nuevo) y llegan 8 peticiones a la vez con
    tokens firmados con ella. Antes: una iba a por la clave nueva y las demás se comprobaban con las viejas
    → 401 (5 de 2.000 en AWS el 13/12). Ahora esperan a esa descarga: todas válidas y UNA sola descarga."""
    import json
    import threading
    import time
    from cryptography.hazmat.primitives.asymmetric import rsa
    from app.comun import auth

    vieja = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(CLAVE.public_key())) | {"kid": "nueva"}
    llamadas = []
    def lenta():
        llamadas.append(1)
        time.sleep(0.3)
        return {"keys": [jwk]}
    monkeypatch.setattr(auth, "_pedir_claves", lenta)
    monkeypatch.setattr(auth, "_cache", {"claves": {"vieja": vieja.public_key()}, "hasta": time.time() + 600, "forzado": 0.0})
    tok = jwt.encode({"sub": "servicio-hacienda", "rol": "servicio", "exp": int(time.time()) + 900},
                     CLAVE, algorithm="RS256", headers={"kid": "nueva"})
    resultados = []
    def una():
        try:
            resultados.append(auth.verificar(tok)["sub"])
        except Exception as e:
            resultados.append(getattr(e, "status_code", e))
    hilos = [threading.Thread(target=una) for _ in range(8)]
    [h.start() for h in hilos]
    [h.join() for h in hilos]
    assert resultados == ["servicio-hacienda"] * 8, resultados
    assert len(llamadas) == 1


def test_kid_inventado_no_hace_esperar_ni_descargar_de_mas(monkeypatch):
    """Lo de antes no abre la puerta a un ataque: con un «kid» inventado sigue habiendo como mucho una
    descarga cada 10 s, y las peticiones con la clave buena no esperan nunca."""
    import json
    import time
    from app.comun import auth

    llamadas = []
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(CLAVE.public_key())) | {"kid": "buena"}
    monkeypatch.setattr(auth, "_pedir_claves", lambda: llamadas.append(1) or {"keys": [jwk]})
    monkeypatch.setattr(auth, "_cache", {"claves": {"buena": CLAVE.public_key()}, "hasta": time.time() + 600, "forzado": 0.0})
    falso = jwt.encode({"sub": "x", "exp": int(time.time()) + 900}, CLAVE, algorithm="RS256", headers={"kid": "inventado"})
    t = time.perf_counter()
    for _ in range(50):
        try:
            auth.verificar(falso)
        except Exception as e:
            assert e.status_code == 401
    assert len(llamadas) <= 1 and time.perf_counter() - t < 1

@pytest.mark.parametrize("expira_en", [900, None, "fecha"])
def test_token_de_servicio_caduca_segun_su_exp(monkeypatch, expira_en):
    """P01: «exp» del token en segundos UNIX. «expira_en» puede venir en segundos, como fecha o no venir:
    la renovación sigue al «exp» del propio token (antes, una fecha en «expira_en» = no renovar nunca)."""
    import time
    import jwt as pyjwt
    from app.comun import cliente

    exp = int(time.time()) + 900
    token = pyjwt.encode({"sub": "servicio-notificaciones", "exp": exp}, "x" * 32, algorithm="HS256")
    cuerpo = {"token": token} | ({} if expira_en is None else {"expira_en": exp if expira_en == "fecha" else expira_en})

    class Resp:
        def raise_for_status(self): pass
        def json(self): return cuerpo
    pedidos = []
    monkeypatch.setattr(cliente._http, "post", lambda *a, **k: pedidos.append(1) or Resp())
    monkeypatch.setattr(cliente, "_token", {"valor": None, "hasta": 0.0})
    assert cliente.token_servicio() == token and cliente._token["hasta"] == exp
    cliente.token_servicio()
    assert len(pedidos) == 1                                  # en caché mientras no caduque
    monkeypatch.setattr(time, "time", lambda: exp - 30)       # a 30 s de caducar → pide otro
    cliente.token_servicio()
    assert len(pedidos) == 2


def test_401_de_otro_servicio_tira_el_token_guardado(monkeypatch):
    """Arreglo común de la clase (14/12): si Identidad se reinicia con otra clave, el token que guardamos deja
    de valer y el destino responde 401. Antes lo seguíamos usando hasta que caducaba (15 min de 401)."""
    import httpx
    from app.comun import cliente

    monkeypatch.setattr(cliente.config, "url_de", lambda s: "http://destino")
    monkeypatch.setattr(cliente, "_token", {"valor": "viejo", "hasta": 9e12})
    codigos = iter([401, 200])
    monkeypatch.setattr(cliente._http, "request",
                        lambda m, url, **k: httpx.Response(next(codigos), request=httpx.Request(m, url)))
    pedidos = []
    monkeypatch.setattr(cliente, "token_servicio",
                        lambda: pedidos.append(1) or (cliente._token["valor"] or "nuevo"))
    assert cliente.llamar("banco", "GET", "/x").status_code == 401
    assert cliente._token["valor"] is None                    # el viejo, fuera
    assert cliente.llamar("banco", "GET", "/x").status_code == 200
