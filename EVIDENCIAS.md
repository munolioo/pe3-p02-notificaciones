# Evidencias · Pareja P02 · Notificaciones

Una fila por hito. Cada evidencia tiene que poder abrirse: un commit, una prueba que pasa, una captura o un vídeo corto.
Las pruebas se ejecutan con `python -m pytest -q` (unitarias) y `python -m pruebas.<nombre>` (procesos reales).
Las capturas están en `capturas/`; cada una dice de qué prueba o entorno sale.

| Hito | Sesión | Qué hemos hecho | Commit / etiqueta | Prueba | Captura |
|---|---|---|---|---|---|
| Plazos, reintentos e idempotencia | S2, S7 | POST con `Idempotency-Key` (misma clave → mismo id, otro cuerpo → 409, sin clave → 400). El cliente de caos reintenta con la misma clave tras `kill -9` y no hay duplicados. Reintentos del proveedor con espera exponencial y jitter | `hito-P02-api` | `tests/test_contrato.py::test_idempotencia`, `tests/test_notificaciones.py::test_post_repetido_no_duplica`, `pruebas/caos.py` («un id distinto por petición lógica») | [Captura](capturas/s2_idempotencia.png) |
| API según el contrato OpenAPI | S3, S4, S7 | 3 endpoints de la ficha + `/v1/analitica`, `/metricas/cola`, `/panel` (solo rutas nuevas). Errores `{error, detalle}` en todo, también en nginx. Sin estado en memoria | `hito-P02-api` | `tests/test_openapi.py`, `tests/test_contrato.py`, `pruebas/conformidad.py` (41/41) | [Captura](capturas/s3_s4_conformidad.png) (del 13/12, antes de la prueba nº 41: 40/40) y [41/41 el 18/12](capturas/conformidad_caidas.png) |
| Concurrencia sin carreras | S5, S6 | `BEGIN IMMEDIATE` en el trabajador y en la API; 6 hilos-trabajador a la vez sobre 600 avisos (dentro de un proceso; entre procesos, `pruebas/caos.py` y `pruebas/ataque_docker.py`) → 600 en el buzón, 0 duplicados; 200 POST simultáneos → ni uno más ni uno menos. Cola de escritores por proceso (ADR-03) | `hito-P02-concurrencia` | `tests/test_trabajador.py::test_una_vez_aunque_dos_trabajadores_compitan`, `::test_post_concurrente_200_hilos` | [Captura](capturas/s5_s6_concurrencia.png) |
| Eventos con outbox, sin perder ni duplicar | S8 | `notificacion.enviada/fallida` en la MISMA transacción que la entrega (solo a quien lo pida: `EVENTOS_NOTIFICACION_A`; un 4xx se descarta); consumimos 4 tipos de evento, el id repetido se ignora. Con el receptor muerto durante la carga, llegan todos | `hito-P02-outbox` | `tests/test_eventos_analitica_copias.py`, `tests/test_trabajador.py::test_trabajador_publica_evento…`, `pruebas/caos.py` («outbox: todos los eventos al banco llegaron») | [Captura](capturas/s8_outbox.png) |
| Datos: réplica o decisión CAP justificada | S9 | Copias en caliente cada 5 min a otro volumen, restauración probada; decisión CAP (A) y RPO de 5 min en `docs/ADR-01-datos-cap.md` | `hito-P02-datos` | `tests/test_eventos_analitica_copias.py::test_copia_y_restauracion` | [Captura](capturas/s9_copia_restauracion.png) |
| Dos réplicas tras balanceador, límite 429, cortacircuitos, modo degradado | S10 | 2 réplicas + nginx (errores en JSON); la cola es el modo degradado (202 aunque el trabajador esté caído); carga por escalones. Caída de una dependencia: con Identidad caída, los tokens ya emitidos siguen valiendo (claves en caché y copia en disco, también si una réplica arranca con Identidad caída) | `hito-P02-despliegue` | `pruebas/conformidad.py` («réplica 1 muerta: 30/30», «trabajador muerto: la API sigue dando 202», caída de Identidad), `pruebas/escalones.py`, `docs/ADR-04-hallazgos-ensayo.md` | Carga: [escalones](capturas/s10_escalones.png). Caída de una dependencia: [conformidad, bloque «Caídas»](capturas/conformidad_caidas.png) (18/12, 41/41) |
| Arranque con una orden, salud y reinicio | S11 | `docker compose up -d --build`: api ×2, trabajador (healthcheck por latido), lb; `restart: unless-stopped`; `vigilar.sh` (cron) levanta lo que `docker kill` deja parado; `desplegar.sh` actualiza sin cortes; CI levanta el compose y pasa la prueba de humo | `hito-P02-despliegue` | `.github/workflows/ci.yml` (job `docker`), `pruebas/humo.py` | [Captura](capturas/s11_compose_ps.png): `docker compose ps` en AWS (17/12), cinco contenedores en marcha, cuatro *healthy* y `lb` *Up* |
| Analítica o cómputo por lotes | S12 | MapReduce por emisor y prioridad (combinador, partición crc32, p99 no combinable, escritura atómica) cada 5 min → `GET /v1/analitica` | `hito-P02-analitica` | `tests/test_eventos_analitica_copias.py::test_analitica_mapreduce`, `::test_mapreduce_combinador_y_particiones_dan_lo_mismo` | [Captura](capturas/s12_analitica.png) y [JSON](capturas/s12_analitica.json): `GET /v1/analitica` como `inspector-2` en AWS (17/12), 5.807 enviadas, 0 fallidas y 0 en cola |
| Métricas, registros y alertas | R4 | RED en `/metricas` (plantilla), registros JSON con id de petición, `/metricas/cola` y `/panel`; alerta «ALERTA cola» si cola > 1.000, alta esperando > 10 s o trabajador sin latido | `hito-P02-observabilidad` | `tests/test_notificaciones.py::test_alerta_espera_alta`, `::test_metricas_cola_y_panel`, `pruebas/demo_panel.py` | Durante el ataque: [trabajadores parados](capturas/r4_panel_ataque.png) (18/12, nuestro ataque de prueba con `pruebas/demo_panel.py`: 1.205 en cola, las tres alertas, 0 errores 5xx) y [recuperado](capturas/r4_panel_recuperado.png) (cola 0, 1.205 entregadas en el último minuto). En reposo: [17/12](capturas/r4_panel_aws.png) |
| CI en verde y prueba de caos propia | R5 | CI: pytest + conformidad + caos (800 avisos) + simulación del ensayo + `nginx -t` + compose + humo. Caos propio: `kill -9` a réplicas, trabajador y receptor durante 2.000 avisos; 10/10 invariantes | `hito-P02-caos` | `pruebas/caos.py`, `.github/workflows/ci.yml` | [Insignia «ci passing» del README](capturas/r5_insignia_ci.png) (18/12) y [Actions en verde para `fbcdc11`](capturas/r5_github_actions.png) (13/12) |

## Cifras del laboratorio (portátil Windows, sin Docker; la buena será la de la máquina)

- Caos con 2.000 avisos, `kill -9` de las 2 réplicas (por turnos), del trabajador y del receptor: 10/10 invariantes OK.
  0 inversiones de prioridad (unas 200 altas llegaron con cola; cambiando a mano el `ORDER BY` por FIFO, la misma prueba contó 2.951). Dos rondas seguidas.
- Carga por escalones (80 % POST, 20 % buzón): ~375 peticiones/s con 5–10 clientes, p99 de 23–55 ms (portátil de Manu,
  08/12). En el portátil de Lucía (la captura de S10): 334–342 peticiones/s con 5–10 clientes, p99 de 51–103 ms. Desde 40
  clientes, el generador de carga y el servicio se pisan la CPU del portátil y Windows reintenta conexiones TCP
  (p99 de 3 s en el cliente, ~0,5 s en el servidor): esa parte no es representativa.
- Un trabajador solo: ~18.000 avisos entregados por segundo (`python -m pruebas.velocidad_trabajador 20000`).
- Hallazgo: con la plantilla tal cual, el POST llegaba a 5 s de p99 con 32 clientes → ADR-03.

## Simulación del ensayo (10 de diciembre, en local)

`python -m pruebas.ensayo`: 18/18 dos veces seguidas. Encontró 13 problemas reales antes del ensayo
(500 con eventos mal formados, 401 a todo si `ciudad.json` tiene otra forma o si una réplica arranca con
Identidad caída, outbox a 20 eventos/s, POST 500 con SQLite antigua…). Detalle y arreglos: `docs/ADR-04-hallazgos-ensayo.md`.

## Prueba con Docker de verdad (10 de diciembre, WSL2 + Docker Engine)

`pruebas/ataque_docker.py`: 18/18 en tres rondas; `pruebas/carga_docker.py`: sonda al 100 % con 50 clientes.
Encontró que `docker kill` no reinicia (→ dos trabajadores con turnos), que las réplicas cambian de IP al
recrearlas (→ `resolve` en nginx) y que la sonda recibía 429 con carga desde su IP (→ `/salud` sin límite).
Detalle: `docs/ADR-04-hallazgos-ensayo.md`, segunda ronda.

## Ensayo del 11 de diciembre

El 11 no hubo ataque: el profesor estuvo en clase resolviendo dudas, sin sonda ni informe. Además, nuestro servicio aún no estaba publicado (en AWS desde el 12/12). Nos preparamos el día antes simulando lo que iba a hacer; esto es lo que encontramos y cambiamos:

| Qué nos hizo el profesor | Qué vimos en el panel | Qué falló | Qué cambiamos (commit) |
|---|---|---|---|
| Nada el 11 (sin ataque ni sonda). El 10/12 lo simulamos nosotros con `pruebas/ensayo.py`: conformidad, carga, Identidad caída y lenta, tokens con `kid` inventado, eventos mal formados y 50.000 filas | Tras los arreglos, 18/18 dos veces; sonda al 100 % con p99 de 24 ms | 13 fallos: 500 con eventos mal formados, 401 a todo si una réplica arrancaba con Identidad caída, todos los POST con 500 en SQLite < 3.42, outbox repetido en los 4 procesos de la API… | `9eb90bd` (detalle en `docs/ADR-04-hallazgos-ensayo.md`) |
| El 10/12, con Docker de verdad (WSL): `pruebas/ataque_docker.py` (`docker kill`, `kill -9`, trabajadores, Identidad, `down`/`up`) y carga con la sonda aparte | 18/18 en tres rondas; sonda al 100 % con 50 clientes | `docker kill` no reinicia el contenedor; las réplicas cambian de IP al recrearlas; la sonda recibía 429 con carga desde su IP (7–10 % de disponibilidad) | `f2c0ea9`: dos trabajadores con turnos, `resolve` en nginx y `/salud` sin límite |
| El 10/12, revisión contra el enunciado | — | La copia no terminaba con escrituras continuas; la auditoría mezclaba instantes distintos; `docker compose up -d --build` dejaba el servicio caído 3,2 s | `7bc576f` (copia en un paso), `91c33f7` (auditoría en una transacción, `desplegar.sh` y `vigilar.sh`) |

## Preguntas del profesor (13 de diciembre, medidas en la máquina de AWS)

Nos las hizo el profesor por Discord; salen de la ficha (reto, integridad y modo degradado), pero no están escritas así en ella.

Medido contra `http://16.16.148.126` con tokens reales de Identidad (P01): `servicio-notificaciones` para
enviar e `inspector-2` para leer. Script: `pruebas/preguntas_ficha.py` (se puede lanzar en la defensa).

**1. Si llegan 2.000 avisos en un minuto, ¿la API sigue respondiendo 202 en milisegundos? ¿Dónde se acumulan?**

Sí. 2.000 POST en 60 s (33/s, 8 conexiones), tres veces: dos el 13/12 (antes y después del arreglo de abajo) y otra el 18/12 con la versión desplegada hoy (06:32). [Captura del 18/12](capturas/preguntas_1_y_3_aws.png) (preguntas 1 y 3).

| Medida | 13/12, versión `ef50643` | 13/12, versión `fca82e0` (con el arreglo) | 18/12, versión `5190429` |
|---|---|---|---|
| Respuestas | 1.995 × 202 y 5 × 401 (ver abajo) | **2.000 × 202** | **2.000 × 202** |
| Latencia **dentro del servidor** (registros de la API) | p50 3 ms · p95 5 ms · p99 8,3 ms · máx 198 ms | p50 **3 ms** · p95 4,2 ms · p99 **8,8 ms** · máx 223 ms | p50 **3 ms** · p95 4,9 ms · p99 **11 ms** · máx 154 ms |
| Latencia vista desde el cliente (Madrid → Estocolmo) | p50 57 ms · p99 87 ms | p50 57 ms · p99 91 ms (casi todo es red) | p50 57 ms · p95 70 ms · p99 87 ms · máx 263 ms |
| Sonda `/salud/listo` durante la prueba | 100 % (73 de 73) | 100 % (73 de 73) | 100 % (74 de 74) |
| Cola máxima | 2 avisos | 2 avisos: los 2 trabajadores vacían más deprisa de lo que llegan | 2 avisos; vacía 0,3 s después del último POST |

El POST solo hace **un INSERT** en la tabla `notificaciones` (SQLite en modo WAL, en el volumen `datos`) con
`estado='en_cola'`, y responde 202: no espera a la entrega (`app/dominio.py`, `encolar`). Ahí se acumulan:
en esa tabla, en disco, así que sobreviven a que se caiga una réplica o el trabajador. Los dos trabajadores
la vacían por lotes. Lo que se acumula se ve en `/metricas/cola` y en `/panel` (cuántos hay en cola por
prioridad y cuánto lleva esperando el más antiguo). Con los trabajadores parados (pregunta 3) la API siguió
dando 202 y se acumularon 601 en la tabla: la cola crece, la API no se frena.

Límite: desde una misma IP, nginx deja pasar unos 50 avisos/s (ráfagas de hasta 100); además, la API limita
cada emisor a 20/s en cada proceso (2 réplicas × 2 procesos). Por encima, 429 con `Retry-After` para que el
emisor reintente con la misma clave. 2.000 por minuto (33/s) cabe sin un solo 429.

*Las 5 respuestas 401* fueron las 5 primeras peticiones, a la vez: P01 había cambiado su clave de firma
(«kid» nuevo al reiniciar) y, mientras un hilo traía la clave nueva, los demás comprobaban con la vieja.
Arreglado el 13/12 (`app/comun/auth.py`, punto 4): ahora esperan a esa descarga. Prueba nueva:
`test_rotacion_de_claves_con_peticiones_a_la_vez` (fallaba antes del arreglo con 401, pasa después).
Ojo: la segunda medida sale limpia porque el arreglo está desplegado, pero en ella P01 **no** cambió de
clave (mismo `kid` durante toda la prueba); lo que demuestra el arreglo es esa prueba automática.

**2. ¿Cómo garantizáis que una notificación llega al buzón como mucho una vez si el trabajador cae a mitad?**

Con dos cosas (`app/trabajador.py`, `una_vuelta`):

1. **Una sola transacción** (`BEGIN IMMEDIATE`) por lote: el INSERT en `buzon`, el cambio a
   `estado='enviada'` y el evento del outbox se confirman juntos con un solo COMMIT. Si el trabajador muere
   antes del COMMIT, SQLite deshace todo: el aviso sigue `en_cola` y otro trabajador lo entrega después
   (no se pierde). Si muere después, ya está `enviada` y nadie lo vuelve a coger (no se repite).
2. **`notificacion_id` es la PRIMARY KEY de `buzon`**: aunque hubiera un fallo en el código, la base de datos
   no deja guardar dos copias del mismo aviso.

Además, el `UPDATE … WHERE estado='en_cola'` y el `BEGIN IMMEDIATE` evitan que los dos trabajadores cojan el
mismo aviso, y el POST con la misma `Idempotency-Key` devuelve el mismo id, así que un reintento del emisor
tampoco crea un segundo aviso.

Prueba: `pruebas/caos.py` mata con `kill -9` al trabajador (y a las réplicas) en mitad de 1.500 avisos y
comprueba «ningún aviso dos veces en el buzón», «en_buzon == entregadas» y «aceptadas = entregadas +
fallidas + en_cola». Última ejecución: 18/12, con 2.000 avisos: 10/10 comprobaciones OK, 1.960 en el buzón
y 1.960 entregadas, ninguna repetida ([captura](capturas/pregunta_2_caos.png)). Además pasan las pruebas ([captura](capturas/pregunta_2_tests.png))
`test_muerte_a_mitad_de_lote_no_entrega_nada` (el proceso muere en el 6.º aviso de un lote de 10: nada en el buzón y los 10 siguen en cola; la vuelta siguiente entrega los 10) y
`test_una_vez_aunque_dos_trabajadores_compitan` (6 trabajadores a la vez sobre 600 avisos).

**3. Enseñad que un aviso de prioridad alta adelanta a los normales con la cola llena.**

En AWS: `docker compose pause trabajador` (la API sigue atendiendo), 600 avisos normales y **después** 1 alto
al mismo destinatario, `docker compose unpause trabajador`:

| Medida | Resultado |
|---|---|
| Cola antes de reanudar | 601 (600 normales + 1 alta), todos aceptados con 202 (igual las tres veces) |
| Posición en la que se entregó el alta (lo lee `inspector-2` en el buzón) | **1 de 601** (las tres veces: dos el 13/12 y una el 18/12, [captura](capturas/preguntas_1_y_3_aws.png)) |
| Normales entregadas antes que el alta | **0** |
| Cola vacía tras reanudar | 0,3 s |

Por qué: al encolar se guarda un `peso` (alta = 2, normal = 1, baja = 0) y el trabajador coge cada lote con
`ORDER BY peso DESC, creado`: primero la prioridad y, dentro de la misma prioridad, el más antiguo. Hay un
índice para esa consulta, así que no se ralentiza con la cola llena. Los reintentos de un aviso alto también
esperan menos (`espera_reintento`).

## Ventana sin aviso (14–17 de diciembre)

| Cuándo (hora) | Qué nos hizo el profesor | Qué vimos en el panel | Qué falló | Qué cambiamos (commit) |
|---|---|---|---|---|
| 14/12 9:00 – 17/12 21:00 | No vimos ningún ataque en nuestros registros (nginx, API, `docker` y `vigilar.sh`) | Cola a 0, 0 errores 5xx; contenedores sin reinicios desde el despliegue del 15/12 | Nada | — (informe de la sonda no recibido) |

Lo que podía hacernos (reglas 4 y 5) y cómo aguantamos, con la prueba que lo demuestra:

| Ataque | Cómo aguanta | Prueba |
|---|---|---|
| Matar o parar una réplica | nginx reintenta en la otra (`proxy_next_upstream`); `vigilar.sh` la levanta en ≤ 10 s | `conformidad.py` «réplica 1 muerta: 30/30»; `ataque_docker.py` en el CI |
| Matar los trabajadores | La API sigue dando 202 y la cola crece en disco; el otro trabajador o `vigilar.sh` la vacían | `conformidad.py` «trabajador muerto: la API sigue dando 202»; `caos.py` (`kill -9`, 10/10) |
| Parar Identidad | Claves en memoria y copia en disco: los tokens ya emitidos siguen valiendo | `conformidad.py` «Identidad caída»; `test_arranque_en_frio_con_identidad_caida_usa_la_copia` |
| Latencia | nginx espera 1 s para conectar; con Identidad lenta solo espera un hilo | `ensayo.py` (Identidad a 3 s); `test_cache_caducada_solo_espera_un_hilo`; medida con `tc netem` (ADR-04) |
| Carga | Un INSERT por aviso; por encima del límite, 429 con `Retry-After` | Pregunta 1 (2.000 × 202, p99 de 11 ms); `conformidad.py` «ráfaga de 80 → 429» |
| Entradas incorrectas | 400/401/403/409/413 en JSON, nunca 500 | `tests/test_entradas_malas.py`; `conformidad.py` (token falso o caducado → 401, otro cuerpo → 409, 70 KB → 413) |

## Día 18

Línea de tiempo del ataque, con capturas de nuestro panel.
