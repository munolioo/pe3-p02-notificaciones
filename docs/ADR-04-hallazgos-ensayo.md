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
| Formato de `ciudad.json` desconocido | si no lo entendemos, no encontramos Identidad → **401 a todo** | Al final, **no**: el formato lo define el `config.py` del profesor (`{"identidad": url, …}`), así que su `ciudad.json` encajará. Volvimos a su versión (10/12) | — |
| Réplica reiniciada con Identidad caída | sin claves → **401 a todo** | copia en disco de las últimas claves buenas | `app/comun/auth.py` |
| Caché de claves caducada con Identidad lenta | parones de 2 s para TODAS las peticiones (cerrojo) | solo un hilo va a Identidad; los demás siguen con las claves que hay (`acquire(blocking=False)`) | `app/comun/auth.py` |
| Tokens con `kid` inventado | cada uno obligaba a ir a Identidad | como mucho una recarga forzada cada 10 s | `app/comun/auth.py` |
| Outbox en los 4 procesos de la API, de uno en uno | 20 eventos/s y cada uno enviado hasta 4 veces: 7.200 pendientes | lo envía solo el trabajador (`ENVIO_EVENTOS=0` en la API), lotes de 100 y sin dormir si quedan más; el cuello de botella real era el de la fila siguiente | `app/comun/eventos.py` |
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

## Segunda ronda: con Docker de verdad (WSL2 + Docker Engine 29, 10 de diciembre)

Clonando el repositorio (solo lo que está en commits) y siguiendo los pasos del CI: `nginx -t` correcto,
las 5 piezas `healthy` en 32 s, prueba de humo correcta, SQLite 3.46.1 en la imagen y usuario `app` (no root).
`pruebas/ataque_docker.py` y `pruebas/carga_docker.py` atacan los contenedores. Lo que encontraron:

| Hallazgo | Efecto si no se arregla | Arreglo |
|---|---|---|
| `docker kill` **no** reinicia el contenedor, ni con `restart: always` (Docker lo trata como parada manual; `kill -9` del proceso sí reinicia) | con un solo trabajador, la cola crece sin parar hasta que alguien haga `docker compose up -d` | **dos trabajadores**; el envío del outbox, la copia y la analítica las hace solo el que tiene el **turno** (tabla `turnos`; si el dueño muere, caduca y lo coge el otro). Cada contenedor tiene su propio latido para su healthcheck |
| Al recrear las réplicas (nueva versión) **cambian de IP**, y nginx solo resolvía `api` al arrancar | nginx seguiría enviando a IP viejas | `resolver 127.0.0.11` + `server api:8000 resolve` (nginx ≥ 1.27.3) |
| `proxy_connect_timeout 1s` | cada petición que tocaba la réplica muerta tardaba 1 s | 300 ms (en la red de Docker conectar tarda < 1 ms) |
| El límite de nginx por IP (50/s) también se aplicaba a `/salud` | **con carga desde la misma IP que la sonda, la sonda veía un 7–10 % de disponibilidad**: nos daría por caídos | `/salud/` y `/metricas` sin límite (100 % con 50 clientes) |
| Registro de nginx sin la réplica | no se podía saber a qué réplica fue cada petición | formato `p02`: réplica, estado y tiempo de conexión de cada intento |

En el primer intento, al matar una réplica justo después de actualizar toda la pila (nginx, réplicas y
trabajadores a la vez), nginx dio 503 durante 20 s. No se ha vuelto a reproducir en 7 rondas (dos de ellas
desplegando desde cero y atacando enseguida); el nuevo registro de nginx diría qué ha pasado si vuelve a ocurrir.

**Resultado:** `ataque_docker` 18/18 en tres rondas seguidas. `docker kill` de una réplica en carga: sonda al 100 %
y ninguna petición perdida; `kill -9`: Docker la reinicia en ~10 s; un trabajador muerto: el otro vacía la cola;
los dos: la API sigue en 202 y salta la alerta; reinicio de nginx: 0,4–0,6 s de corte; Identidad caída + réplica
reiniciada: 20/20 tokens aceptados; `down`/`up`: datos intactos; copia `integrity_check=ok`.

**Desde una sola IP, nginx deja pasar ~50 peticiones/s a `/v1`** (límite S10 de la plantilla) y el resto recibe
429 en JSON con `Retry-After`. Es un rechazo controlado, no una caída: CPU de las réplicas < 1 %.

## Por qué tocamos `app/main.py` (la plantilla dice «no se toca»)

Lo sabemos y lo dejamos dicho aquí para que el profesor lo vea sin buscarlo. Son cuatro cambios, marcados con
«P02» en el código, y cada uno corrige un fallo que medimos; ninguno cambia el contrato común:

| Cambio | Fallo que corrige (con la plantilla tal cual) | Prueba |
|---|---|---|
| Validar `id`, `tipo`, `origen` (texto de 1–200) y `datos` (objeto) en `/v1/eventos` | `id` lista → **500**; `id: null` → el repetido no se deduplicaba | `tests/test_entradas_malas.py` |
| 404 y 405 con `{error, detalle}` | salían como `{"detail": …}`, fuera del contrato común | ídem |
| `/salud/listo` y `/salud/vivo` como `async` | la sonda hacía cola detrás de los POST en el grupo de hilos | `pruebas/ensayo.py` (1) |
| `/salud/listo` lee una tabla (`turnos`) en vez de `SELECT 1` | con la conexión reutilizada, `SELECT 1` no tocaba el fichero: un disco roto seguía en 200 | revisión del 10/12 |

## Revisión del 10/12 (auditoría independiente del código)

| Hallazgo | Arreglo | Prueba |
|---|---|---|
| La copia por trozos (`pages=256`) se reiniciaba con cada escritura de otra conexión: con carga continua **no terminaba** (comprobado: > 20 s sin acabar) y el trabajador dejaba de entregar | copia en un solo paso (foto dentro de una transacción de lectura; en WAL no bloquea a los escritores) | `test_copia_termina_con_escrituras_continuas` (falla con el código anterior) |
| La auditoría hacía varios SELECT en autocommit: cada uno veía un momento distinto | todas dentro de una transacción de lectura (una sola foto); `aceptadas_cuadran` se calcula (total de filas = suma de estados) en vez de ser `True` fijo | `test_auditoria_cuadra_mientras_el_trabajador_entrega` (no reproduce el fallo antiguo: la ventana es muy pequeña en un solo proceso) |
| Evento con `canal` lista u objeto → 500 (y el emisor lo reintentaba siempre) | `canal` solo si es texto | `test_evento_con_canal_raro_no_da_500` (falla con el código anterior) |
| `.env.example` traía `IDENTIDAD_URL` de la identidad falsa: copiado tal cual en la ciudad, **401 a todo** | vacía por defecto; el CI y el README la añaden solo en local | — |
| Turno del outbox (10 s) más corto que un lote lento (~26 s) | 30 s | — |

## Simplificación (10/12): que el código se entienda como el de la plantilla

Tras la revisión quitamos lo que no podíamos justificar frente a su complejidad (líneas de código sin comentarios,
plantilla → nuestro): `config.py` 78 → **16** (igual que la plantilla salvo una línea), `auth.py` 107 → 84 (sin hilo
en segundo plano), `db.py` 91 → 72 (sin espera propia, ver ADR-03), `eventos.py` 71 → 62 (sin grupo de 8 hilos),
`dominio.py` 242 → 222 (sin sinónimos de prioridad, textos de evento fijos, panel sin gráfica). Todo sigue en verde:
80 pruebas, conformidad 40/40, caos 10/10, ensayo 18/18 y, con Docker, humo, carga y ataque 18/18.
