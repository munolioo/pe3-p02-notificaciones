"""Cuántos avisos por segundo vacía UN trabajador (sin red de por medio: el envío es simulado, como en el
servicio). Base de datos temporal; no toca nada más.

    python -m pruebas.velocidad_trabajador 20000
"""
import os
import sys
import tempfile
import time
import uuid

os.environ["DB_RUTA"] = os.path.join(tempfile.mkdtemp(), "velocidad.db")
os.environ.setdefault("FALLO_PCT", "0")

from app import dominio, trabajador  # noqa: E402  (después de fijar DB_RUTA)
from app.comun import db  # noqa: E402


def main(n):
    db.crear_esquema(dominio.ESQUEMA)
    ahora = time.time()
    with db.transaccion() as c:
        c.executemany("INSERT INTO notificaciones (id, emisor, destinatario, canal, texto, prioridad, peso, estado,"
                      " intentos, creado) VALUES (?,?,?,?,?,?,?,'en_cola',0,?)",
                      [(uuid.uuid4().hex, "servicio-banco", f"u{i % 500}", "sms", "x", "normal", 1 + (i % 10 == 0) - 0,
                        ahora + i * 1e-6) for i in range(n)])
    t = time.perf_counter()
    while trabajador.una_vuelta():
        pass
    dt = time.perf_counter() - t
    with db.lectura() as c:
        entregados = c.execute("SELECT COUNT(*) FROM buzon").fetchone()[0]
    print(f"{entregados} avisos entregados en {dt:.2f} s → {entregados / dt:,.0f} avisos/s (un trabajador, lote {trabajador.LOTE})")


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 20000)
