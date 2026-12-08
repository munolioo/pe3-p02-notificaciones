"""Configuración: una variable vacía en .env no debe tapar ciudad.json (lo que pasará en la máquina de la ciudad)."""
from app import config


def test_url_de_variable_vacia_usa_ciudad_json(monkeypatch):
    monkeypatch.setattr(config, "CIUDAD", {"banco": "http://banco.ciudad:80"})
    monkeypatch.setenv("URL_BANCO", "")
    assert config.url_de("banco") == "http://banco.ciudad:80"
    monkeypatch.setenv("URL_BANCO", "http://otro:1")
    assert config.url_de("banco") == "http://otro:1"
    assert config.url_de("hospital") == ""
