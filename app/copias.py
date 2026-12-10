"""Hito S9 · Copias de seguridad en caliente de SQLite (ver docs/ADR-01-datos-cap.md).

  python -m app.copias hacer                 → una copia ahora
  python -m app.copias listar
  python -m app.copias restaurar <fichero>   → PARAR antes api y trabajador (docker compose stop api trabajador)

La copia usa la API de backup de SQLite: es consistente aunque la API siga escribiendo (copia una foto
transaccional). Se escribe con otro nombre y se renombra con os.replace: nunca queda una copia a medias."""
import glob
import os
import shutil
import socket
import sqlite3
import sys
import time

from app import config

DIR = os.environ.get("COPIAS_DIR", os.path.join(os.path.dirname(config.DB_RUTA) or ".", "copias"))
CONSERVAR = int(os.environ.get("COPIAS_CONSERVAR", "12"))    # 12 × 5 min = la última hora


def hacer(directorio: str = None, conservar: int = None) -> str:
    directorio, conservar = directorio or DIR, conservar or CONSERVAR
    os.makedirs(directorio, exist_ok=True)
    final = os.path.join(directorio, time.strftime("copia-%Y%m%d-%H%M%S.db"))
    tmp = f"{final}.{socket.gethostname()}-{os.getpid()}.tmp"   # único aunque haya dos contenedores (pid 1 en ambos)
    origen = sqlite3.connect(config.DB_RUTA, timeout=10)
    destino = sqlite3.connect(tmp)
    try:
        # En UN paso (pages=-1): copia una foto dentro de una transacción de lectura (en WAL no bloquea a los
        # escritores). Por trozos, cada escritura de otra conexión REINICIABA la copia: con carga continua
        # no terminaba nunca y el trabajador que la hacía dejaba de entregar.
        origen.backup(destino)
    finally:
        destino.close()
        origen.close()
    os.replace(tmp, final)                                       # atómico
    for vieja in listar(directorio)[:-conservar]:
        try:
            os.remove(vieja)
        except FileNotFoundError:                                # otro proceso ya la borró
            pass
    return final


def listar(directorio: str = None) -> list[str]:
    return sorted(glob.glob(os.path.join(directorio or DIR, "copia-*.db")))


def restaurar(fichero: str, destino: str = None):
    destino = destino or config.DB_RUTA
    for sufijo in ("-wal", "-shm"):
        if os.path.exists(destino + sufijo):
            os.remove(destino + sufijo)
    shutil.copyfile(fichero, destino + ".tmp")
    os.replace(destino + ".tmp", destino)


if __name__ == "__main__":
    orden = sys.argv[1] if len(sys.argv) > 1 else "hacer"
    if orden == "hacer":
        print(hacer())
    elif orden == "listar":
        print("\n".join(listar()))
    elif orden == "restaurar":
        restaurar(sys.argv[2])
        print("restaurada", sys.argv[2])
