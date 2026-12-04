"""SQLite compartido por las réplicas de la misma máquina (sesión 7): WAL + BEGIN IMMEDIATE.
Para nota: cambiadlo por PostgreSQL (una base de datos de red, sesión 9)."""
import contextlib
import os
import sqlite3

from app import config

ESQUEMA_COMUN = """
CREATE TABLE IF NOT EXISTS idempotencia (
  sub TEXT, clave TEXT, ruta TEXT, huella TEXT, estado TEXT, codigo INTEGER, cuerpo TEXT,
  creado REAL DEFAULT (unixepoch('subsec')), PRIMARY KEY (sub, clave));
CREATE TABLE IF NOT EXISTS outbox (
  id TEXT PRIMARY KEY, destino TEXT, tipo TEXT, cuerpo TEXT, intentos INTEGER DEFAULT 0,
  proximo REAL DEFAULT 0, enviado INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS eventos_recibidos (id TEXT PRIMARY KEY, tipo TEXT, origen TEXT,
  recibido REAL DEFAULT (unixepoch('subsec')));
"""


def conectar() -> sqlite3.Connection:
    os.makedirs(os.path.dirname(config.DB_RUTA) or ".", exist_ok=True)
    c = sqlite3.connect(config.DB_RUTA, timeout=10, isolation_level=None, check_same_thread=False)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA busy_timeout=10000")
    return c


@contextlib.contextmanager
def transaccion():
    """Todo lo de dentro, o nada. BEGIN IMMEDIATE: una escritura cada vez, sin carreras (sesión 7)."""
    c = conectar()
    try:
        c.execute("BEGIN IMMEDIATE")
        yield c
        c.execute("COMMIT")
    except BaseException:
        c.execute("ROLLBACK")
        raise
    finally:
        c.close()


def lectura():
    return contextlib.closing(conectar())


def crear_esquema(extra: str = ""):
    with contextlib.closing(conectar()) as c:
        c.executescript(ESQUEMA_COMUN + extra)
