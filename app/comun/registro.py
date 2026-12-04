"""Registros en JSON por la salida estándar, con el id de petición (se propaga a las llamadas salientes)."""
import contextvars
import json
import logging
import sys
import time

from app import config

_id = contextvars.ContextVar("id_peticion", default=None)


def id_peticion():
    return _id.get()


def fijar_id(valor):
    return _id.set(valor)


class FormatoJSON(logging.Formatter):
    def format(self, r):
        d = {"ts": round(time.time(), 3), "nivel": r.levelname, "servicio": config.SERVICIO,
             "version": config.VERSION, "id_peticion": _id.get(), "msg": r.getMessage()}
        d.update(getattr(r, "extra_json", {}))
        return json.dumps(d, ensure_ascii=False)


def configurar():
    h = logging.StreamHandler(sys.stdout)
    h.setFormatter(FormatoJSON())
    raiz = logging.getLogger()
    raiz.handlers[:] = [h]
    raiz.setLevel(logging.INFO)
    logging.getLogger("uvicorn.access").disabled = True
    logging.getLogger("httpx").setLevel(logging.WARNING)
