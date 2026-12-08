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
