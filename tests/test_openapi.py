"""El contrato manda (S4): todas las rutas y métodos del OpenAPI existen en la app, y el oficial no se ha roto."""
import re
from pathlib import Path

import yaml

from app.main import app

RAIZ = Path(__file__).resolve().parent.parent
norm = lambda ruta: re.sub(r"\{[^}]+\}", "{}", ruta)


def rutas_app():
    """Las rutas que sirve la app de verdad, según el OpenAPI que genera FastAPI a partir del código."""
    return {(norm(p), m) for p, ops in app.openapi()["paths"].items() for m in ops}


def test_todas_las_rutas_del_contrato_existen():
    contrato = yaml.safe_load((RAIZ / "contrato" / "P02_notificaciones.openapi.yaml").read_text(encoding="utf8"))
    faltan = [(p, m) for p, ops in contrato["paths"].items() for m in ops if (norm(p), m) not in rutas_app()]
    assert not faltan, faltan


def test_post_declara_202_y_campos_obligatorios():
    contrato = yaml.safe_load((RAIZ / "contrato" / "P02_notificaciones.openapi.yaml").read_text(encoding="utf8"))
    post = contrato["paths"]["/v1/notificaciones"]["post"]
    esquema = post["requestBody"]["content"]["application/json"]["schema"]
    assert "202" in post["responses"]
    assert esquema["required"] == ["destinatario", "canal", "texto", "prioridad"]
    assert esquema["additionalProperties"] is False


# ───────────── contra el contrato OFICIAL del profesor (copia sin tocar en contrato/oficial/)
OFICIAL = yaml.safe_load((RAIZ / "contrato" / "oficial" / "P02_notificaciones.openapi.yaml").read_text(encoding="utf8"))
NUESTRO = yaml.safe_load((RAIZ / "contrato" / "P02_notificaciones.openapi.yaml").read_text(encoding="utf8"))


def _resolver(doc, s):
    while isinstance(s, dict) and "$ref" in s:
        r, s = s["$ref"], doc
        for k in r.split("/")[1:]:
            s = s[k]
    return s


def _cuerpo(doc, op):
    esquema = _resolver(doc, op.get("requestBody", {})).get("content", {}).get("application/json", {}).get("schema")
    return _resolver(doc, esquema) if esquema else None


def _operaciones(doc):
    return {(ruta, m): op for ruta, ops in doc["paths"].items() for m, op in ops.items() if m in ("get", "post")}


def test_nuestro_contrato_solo_anade_al_oficial():
    """Regla del profesor: «no se cambian rutas, métodos ni campos obligatorios; se pueden añadir»."""
    nuestras = _operaciones(NUESTRO)
    for clave, op in _operaciones(OFICIAL).items():
        assert clave in nuestras, f"falta {clave}"
        mio = nuestras[clave]
        obligatorios = lambda d, o: {(p["in"], p["name"]) for p in (_resolver(d, x) for x in o.get("parameters", [])) if p.get("required")}
        assert obligatorios(OFICIAL, op) <= obligatorios(NUESTRO, mio), clave
        assert {c for c in op["responses"]} <= {c for c in mio["responses"]}, clave
        c1, c2 = _cuerpo(OFICIAL, op), _cuerpo(NUESTRO, mio)
        if c1:
            assert c2 and c1.get("required") == c2.get("required"), clave
            for campo, p1 in c1.get("properties", {}).items():
                p2 = _resolver(NUESTRO, c2["properties"][campo])
                assert all(p2.get(k) == p1[k] for k in ("type", "minLength", "maxLength") if k in p1), (clave, campo)


def test_la_api_publica_las_rutas_y_codigos_del_oficial():
    """Lo que SIRVE la app (OpenAPI generado por FastAPI): mismas rutas, con el mismo nombre de parámetro."""
    vivo = _operaciones(app.openapi())
    for (ruta, m), op in _operaciones(OFICIAL).items():
        assert (ruta, m) in vivo, f"la API no publica {m.upper()} {ruta}"
        exito = {c for c in op["responses"] if c.startswith("2")}
        assert exito & set(vivo[(ruta, m)]["responses"]), (ruta, m, exito)
        c1, c2 = _cuerpo(OFICIAL, op), _cuerpo(app.openapi(), vivo[(ruta, m)])
        if c1 and ruta != "/v1/eventos":          # /v1/eventos es de main.py (plantilla): lo valida a mano
            assert set(c1["required"]) == set(c2["required"]), ruta
            assert c2.get("additionalProperties") is False, ruta
