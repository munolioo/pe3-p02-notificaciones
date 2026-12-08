"""Hito S12 · Cómputo por lotes sobre nuestros datos, con el esquema MapReduce de la sesión 12.

Pregunta: por emisor y prioridad, ¿cuántos avisos, cuántos enviados/fallidos/en cola y cuánto esperan
hasta la entrega (p50 y p99)? Sirve para demostrar que la prioridad funciona (las altas esperan menos).

  map:      fila → ((emisor, prioridad), (1, enviada, fallida, en_cola, [espera]))
  barajar:  partición por crc32(clave) % R  (estable entre procesos, a diferencia de hash())
  reduce:   suma de contadores (combinable: asociativa y conmutativa) y percentiles de la lista de esperas
            (el p99 NO es combinable: no se puede calcular a partir de p99 parciales; se juntan los valores)
  salida:   escritura atómica: DELETE + INSERT en UNA transacción (si el lote muere a mitad, queda el anterior)
"""
import time
import zlib

R = 4   # particiones de reduce


def mapear(fila) -> tuple:
    clave = (fila["emisor"], fila["prioridad"].strip().lower())
    espera = [fila["entregado"] - fila["creado"]] if fila["estado"] == "enviada" and fila["entregado"] else []
    return clave, (1, int(fila["estado"] == "enviada"), int(fila["estado"] == "fallida"),
                   int(fila["estado"] == "en_cola"), espera)


def combinar(a: tuple, b: tuple) -> tuple:
    """Combinador: también vale como reduce. Los contadores se suman; las esperas se concatenan."""
    return a[0] + b[0], a[1] + b[1], a[2] + b[2], a[3] + b[3], a[4] + b[4]


def particion(clave: tuple) -> int:
    return zlib.crc32("|".join(clave).encode()) % R


def percentil(valores: list, p: float):
    if not valores:
        return None
    v = sorted(valores)
    return round(v[min(len(v) - 1, int(p * len(v)))], 3)


def mapreduce(filas) -> list[dict]:
    particiones = [dict() for _ in range(R)]               # map + combinador local por partición
    for fila in filas:
        k, v = mapear(fila)
        p = particiones[particion(k)]
        p[k] = combinar(p[k], v) if k in p else v
    salida, ahora = [], time.time()
    for p in particiones:                                    # reduce: cada partición es independiente
        for (emisor, prioridad), (total, env, fall, cola, esperas) in sorted(p.items()):
            salida.append({"emisor": emisor, "prioridad": prioridad, "total": total, "enviadas": env,
                           "fallidas": fall, "en_cola": cola, "espera_p50_s": percentil(esperas, 0.5),
                           "espera_p99_s": percentil(esperas, 0.99), "generado": ahora})
    return sorted(salida, key=lambda f: (f["emisor"], f["prioridad"]))


def calcular(c) -> list[dict]:
    return mapreduce(c.execute("SELECT emisor, prioridad, estado, creado, entregado FROM notificaciones"))


def ejecutar_lote() -> int:
    """Lee con una conexión de lectura (no bloquea a la API) y escribe el resultado de forma atómica."""
    from app.comun import db
    with db.lectura() as c:
        filas = calcular(c)
    with db.transaccion() as c:
        c.execute("DELETE FROM analitica")
        c.executemany("INSERT INTO analitica VALUES (:emisor,:prioridad,:total,:enviadas,:fallidas,:en_cola,"
                      ":espera_p50_s,:espera_p99_s,:generado)", filas)
    return len(filas)
