# ADR-04 · Lo que encontró la simulación del ensayo (10 de diciembre) y cómo lo arreglamos

`pruebas/ensayo.py` simula lo que hará el profesor y no cubrían las otras pruebas: latencia inyectada con un
proxy TCP lento, Identidad caída al reiniciar una réplica, tokens con `kid` inventado, la misma
`Idempotency-Key` desde 20 hilos a la vez, receptor de eventos devolviendo 500, trabajador muerto con cola,
50.000 filas y una sonda externa (otro proceso, conexión nueva cada 0,2 s). Resultado final: 18/18, dos veces.

| Hallazgo | Efecto si no se arregla | Arreglo | Dónde |
|---|---|---|---|
| Evento con `id`/`tipo` lista u objeto | 500 | validar tipos y tamaños → 400 | `app/main.py` (marcado P02) |
| Evento con `id: null` | SQLite admite NULL en una PK de texto: el repetido NO se deduplica | ídem | `app/main.py` |
| 404 de ruta y 405 | `{"detail": …}`, fuera del contrato | manejador de `StarletteHTTPException` | `app/main.py` |
| `DEFAULT unixepoch('subsec')` | con SQLite < 3.42 (Debian bookworm) devuelve NULL → **todos los POST 500** | la hora se pone desde Python | `app/dominio.py` |
| Formato de `ciudad.json` desconocido | si no lo entendemos, no encontramos Identidad → **401 a todo** | lectura flexible (plano, anidado, lista, P01…P08, sin `http://`) y nunca tumba el arranque | `app/config.py` |
| Réplica reiniciada con Identidad caída | sin claves → **401 a todo** | copia en disco de las últimas claves buenas | `app/comun/auth.py` |
| Caché de claves caducada con Identidad lenta | parones de 2 s para TODAS las peticiones (cerrojo) | servir lo viejo y refrescar en segundo plano | `app/comun/auth.py` |
| Tokens con `kid` inventado | cada uno obligaba a ir a Identidad | como mucho una recarga forzada cada 10 s | `app/comun/auth.py` |
| Outbox en los 4 procesos de la API, de uno en uno | 20 eventos/s y cada uno enviado hasta 4 veces: 7.200 pendientes | lo envía solo el trabajador (`ENVIO_EVENTOS=0` en la API), lotes de 100 en 8 hilos | `app/comun/eventos.py` |
| `httpx.request()` crea un cliente por llamada | ~10 eventos/s y frenazos de ~300 ms (certificados TLS + GIL) | un cliente HTTP compartido con conexiones reutilizadas | `app/comun/cliente.py`, `auth.py` |
| `/salud/listo` en el grupo de hilos | la sonda podría hacer cola detrás de los POST | `async def` (un `SELECT 1` en WAL no espera) | `app/main.py` |
| Redirección 307 de `/v1/notificaciones/` | detrás de nginx apuntaría a `http://api/…` | `proxy_set_header Host $host` | `nginx.conf` |
| Registros sin límite | una semana de ataques puede llenar el disco | rotación 5 × 20 MB por contenedor | `compose.yaml` |

**Falsas alarmas (artefactos del banco de pruebas, no del servicio):** el p99 de 2 s de la primera sonda
(compartía proceso y GIL con 30 hilos de carga; en otro proceso: p99 de 24–29 ms), los ~2 s al conectar con
una réplica muerta (Windows tarda 2 s en dar «conexión rechazada»; Linux y nginx, al instante) y el receptor
de pruebas a 13 eventos/s (abría una conexión SQLite por petición, como la plantilla antes del ADR-03).

**Cifras finales (portátil):** sonda bajo carga de 30 clientes: 100 %, p99 24 ms. Réplica muerta en plena carga:
100 % y ninguna petición perdida. 1.500 eventos entregados 0,2 s después del último aviso. Con 50.000 filas:
auditoría 76 ms, POST p99 81 ms.
