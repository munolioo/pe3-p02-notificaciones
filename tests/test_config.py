"""Configuración: una variable vacía en .env no debe tapar ciudad.json (lo que pasará en la máquina de la ciudad)."""
from app import config


def test_url_de_variable_vacia_usa_ciudad_json(monkeypatch):
    monkeypatch.setattr(config, "CIUDAD", {"banco": "http://banco.ciudad:80"})
    monkeypatch.setenv("URL_BANCO", "")
    assert config.url_de("banco") == "http://banco.ciudad:80"
    monkeypatch.setenv("URL_BANCO", "http://otro:1")
    assert config.url_de("banco") == "http://otro:1"
    assert config.url_de("hospital") == ""


def test_ciudad_json_en_varias_formas():
    esperado = {"identidad": "http://10.0.0.1:80", "banco": "http://10.0.0.4"}
    formas = [
        {"identidad": "http://10.0.0.1:80", "banco": "http://10.0.0.4/"},
        {"P01": {"url": "http://10.0.0.1:80"}, "P04": "10.0.0.4"},
        {"servicios": {"P01_identidad": "10.0.0.1:80", "p04-banco": {"host": "10.0.0.4"}}},
        [{"servicio": "identidad", "url": "http://10.0.0.1:80"}, {"nombre": "P04", "host": "10.0.0.4"}],
        {"ciudad": [{"grupo": "P01", "url": "http://10.0.0.1:80"}, {"grupo": "P04", "url": "http://10.0.0.4"}]},
        {"Identidad Digital": {"ip": "10.0.0.1", "puerto": 80}, "BANCO": "http://10.0.0.4"},
    ]
    for f in formas:
        assert config.normalizar_ciudad(f) == esperado, f
    todos = config.normalizar_ciudad({f"P0{i}": f"h{i}" for i in range(1, 9)})
    assert sorted(todos) == sorted(config.NOMBRES.values())
    assert config.normalizar_ciudad({"pagos": "x", "112": "y", "aseguradora": "z"}) == \
        {"pagos": "http://x", "emergencias": "http://y", "aseguradora": "http://z"}


def test_ciudad_json_roto_no_tumba(tmp_path):
    malo = tmp_path / "ciudad.json"
    malo.write_text("{esto no es json", encoding="utf8")
    assert config._leer_ciudad(str(malo)) == {}
    assert config._leer_ciudad(str(tmp_path)) == {}          # un directorio (montaje vacío)
    assert config._leer_ciudad("") == {}
    bom = tmp_path / "bom.json"
    bom.write_text('\ufeff{"identidad": "http://i"}', encoding="utf8")
    assert config._leer_ciudad(str(bom)) == {"identidad": "http://i"}
