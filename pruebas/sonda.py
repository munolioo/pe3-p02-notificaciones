"""Sonda como la del profesor, en un PROCESO aparte (si comparte proceso con el generador de carga, el GIL
de Python falsea las cifras: medimos 2 s de p99 que en realidad eran 30 ms). Cada 0,2 s abre una conexión
nueva, pide GET /salud/listo y anota si fue 200 y cuánto tardó. Si una réplica no acepta la conexión,
prueba la otra (como nginx). Al terminar escribe un JSON con disponibilidad, p99 y peor caída.

    python -m pruebas.sonda <segundos> <puerto1> [<puerto2> …]
"""
import json
import socket
import sys
import time


def pedir(puerto):
    s = socket.create_connection(("127.0.0.1", puerto), timeout=5)
    s.settimeout(5)
    s.sendall(b"GET /salud/listo HTTP/1.1\r\nHost: sonda\r\nConnection: close\r\n\r\n")
    datos = b""
    while (b := s.recv(4096)):
        datos += b
    s.close()
    return b" 200 " in datos[:20]


def main(segundos, puertos):
    muestras, fin, turno = [], time.time() + segundos, 0
    while time.time() < fin:
        t, ok = time.perf_counter(), False
        for k in range(len(puertos)):
            try:
                ok = pedir(puertos[(turno + k) % len(puertos)])
                break
            except OSError:
                continue
        turno += 1
        muestras.append((time.time(), ok, (time.perf_counter() - t) * 1000))
        time.sleep(0.2)
    lat = sorted(m[2] for m in muestras if m[1])
    peor, inicio = 0.0, None
    for ts, ok, _ in muestras + [(time.time(), True, 0)]:
        if not ok and inicio is None:
            inicio = ts
        if ok and inicio is not None:
            peor, inicio = max(peor, ts - inicio), None
    print(json.dumps({"muestras": len(muestras),
                      "disponibilidad_%": round(100 * len(lat) / max(1, len(muestras)), 2),
                      "p50_ms": round(lat[len(lat) // 2], 1) if lat else None,
                      "p99_ms": round(lat[min(len(lat) - 1, int(0.99 * len(lat)))], 1) if lat else None,
                      "peor_caida_s": round(peor, 1)}), flush=True)


if __name__ == "__main__":
    main(float(sys.argv[1]), [int(p) for p in sys.argv[2:]])
