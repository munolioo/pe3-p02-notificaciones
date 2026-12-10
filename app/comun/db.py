"""SQLite compartido por las réplicas de la misma máquina (sesión 7): WAL + BEGIN IMMEDIATE.
Para nota: cambiadlo por PostgreSQL (una base de datos de red, sesión 9)."""
import contextlib
import os
import sqlite3
import threading
import time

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


# P02 · dos cambios medidos con pruebas/caos.py (ver docs/ADR-03-sqlite-rendimiento.md):
#  1. Una conexión por hilo, reutilizada. Abrir una conexión por petición costaba ~8 ms (y, al cerrar la última,
#     SQLite vuelca y borra el WAL, que hay que volver a crear). Con 32 clientes a la vez, el POST pasaba de 300 ms.
#  2. Cola de escritores DENTRO de cada proceso. Sin ella, todos los hilos compiten por el cerrojo de SQLite, cuyo
#     manejador de espera sondea con pausas crecientes y no respeta el orden: algunos POST esperaban 4-5 s. Con el
#     cerrojo, en SQLite solo compite un hilo por proceso (2 réplicas + trabajador) y el resto espera aquí, sin sondear.
_escritores = threading.Lock()
_por_hilo = threading.local()


def _conexion() -> sqlite3.Connection:
    c = getattr(_por_hilo, "c", None)
    if c is None or getattr(_por_hilo, "ruta", None) != config.DB_RUTA:
        c = _por_hilo.c = conectar()
        _por_hilo.ruta = config.DB_RUTA
    return c


def _descartar():
    """Si la conexión queda en mal estado (p. ej. error de E/S), se tira y el siguiente uso abre otra."""
    c = getattr(_por_hilo, "c", None)
    _por_hilo.c = None
    if c is not None:
        try:
            c.close()
        except Exception:
            pass


@contextlib.contextmanager
def transaccion():
    """Todo lo de dentro, o nada. BEGIN IMMEDIATE: una escritura cada vez, sin carreras (sesión 7)."""
    with _escritores:
        c = _conexion()
        try:
            c.execute("BEGIN IMMEDIATE")
        except sqlite3.Error:
            _descartar()
            raise
        try:
            yield c
            c.execute("COMMIT")
        except BaseException:
            try:
                c.execute("ROLLBACK")
            except sqlite3.Error:
                _descartar()
            raise


@contextlib.contextmanager
def lectura():
    """Lecturas en modo autocommit: cada consulta ve lo último confirmado (WAL: no bloquea a los escritores)."""
    try:
        yield _conexion()
    except sqlite3.OperationalError:
        _descartar()
        raise


def crear_esquema(extra: str = ""):
    with contextlib.closing(conectar()) as c:
        c.executescript(ESQUEMA_COMUN + extra)
