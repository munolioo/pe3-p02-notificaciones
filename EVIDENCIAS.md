# Evidencias · Pareja P02 · Notificaciones

Una fila por hito. Cada evidencia tiene que poder abrirse: un commit, una prueba que pasa, una captura o un vídeo corto.
Las pruebas se ejecutan con `python -m pytest -q` (unitarias) y `python -m pruebas.<nombre>` (procesos reales).
**Pendiente:** las capturas se hacen en la máquina de la ciudad (desde el 9 de diciembre) y en el ensayo del 11.

| Hito | Sesión | Qué hemos hecho | Commit / etiqueta | Prueba | Captura |
|---|---|---|---|---|---|
| Plazos, reintentos e idempotencia | S2, S7 | POST con `Idempotency-Key` (misma clave → mismo id, otro cuerpo → 409, sin clave → 400). El cliente de caos reintenta con la misma clave tras `kill -9` y no hay duplicados. Reintentos del proveedor con espera exponencial y jitter | `hito-P02-api` | `tests/test_contrato.py::test_idempotencia`, `tests/test_notificaciones.py::test_post_repetido_no_duplica`, `pruebas/caos.py` («un id distinto por petición lógica») | pendiente |
| API según el contrato OpenAPI | S3, S4, S7 | 3 endpoints de la ficha + `/v1/analitica`, `/metricas/cola`, `/panel` (solo rutas nuevas). Errores `{error, detalle}` en todo, también en nginx. Sin estado en memoria | `hito-P02-api` | `tests/test_openapi.py`, `tests/test_contrato.py`, `pruebas/conformidad.py` (40/40) | pendiente |
| Concurrencia sin carreras | S5, S6 | `BEGIN IMMEDIATE` en el trabajador y en la API; 6 hilos-trabajador a la vez sobre 600 avisos (dentro de un proceso; entre procesos, `pruebas/caos.py` y `pruebas/ataque_docker.py`) → 600 en el buzón, 0 duplicados; 200 POST simultáneos → ni uno más ni uno menos. Cola de escritores por proceso (ADR-03) | `hito-P02-concurrencia` | `tests/test_trabajador.py::test_una_vez_aunque_dos_trabajadores_compitan`, `::test_post_concurrente_200_hilos` | pendiente |
| Eventos con outbox, sin perder ni duplicar | S8 | `notificacion.enviada/fallida` en la MISMA transacción que la entrega (solo a quien lo pida: `EVENTOS_NOTIFICACION_A`; un 4xx se descarta); consumimos 4 tipos de evento, el id repetido se ignora. Con el receptor muerto durante la carga, llegan todos | `hito-P02-outbox` | `tests/test_eventos_analitica_copias.py`, `tests/test_trabajador.py::test_trabajador_publica_evento…`, `pruebas/caos.py` («outbox: todos los eventos al banco llegaron») | pendiente |
| Datos: réplica o decisión CAP justificada | S9 | Copias en caliente cada 5 min a otro volumen, restauración probada; decisión CAP (A) y RPO de 5 min en `docs/ADR-01-datos-cap.md` | `hito-P02-datos` | `tests/test_eventos_analitica_copias.py::test_copia_y_restauracion` | pendiente |
| Dos réplicas tras balanceador, límite 429, cortacircuitos, modo degradado | S10 | 2 réplicas + nginx (errores en JSON); la cola es el modo degradado (202 aunque el trabajador esté caído); carga por escalones | `hito-P02-despliegue` | `pruebas/conformidad.py` («réplica 1 muerta: 30/30», «trabajador muerto: la API sigue dando 202»), `pruebas/escalones.py` | pendiente |
| Arranque con una orden, salud y reinicio | S11 | `docker compose up -d --build`: api ×2, trabajador (healthcheck por latido), lb; `restart: unless-stopped`; `vigilar.sh` (cron) levanta lo que `docker kill` deja parado; `desplegar.sh` actualiza sin cortes; CI levanta el compose y pasa la prueba de humo | `hito-P02-despliegue` | `.github/workflows/ci.yml` (job `docker`), `pruebas/humo.py` | pendiente: `docker compose ps` en la máquina |
| Analítica o cómputo por lotes | S12 | MapReduce por emisor y prioridad (combinador, partición crc32, p99 no combinable, escritura atómica) cada 5 min → `GET /v1/analitica` | `hito-P02-analitica` | `tests/test_eventos_analitica_copias.py::test_analitica_mapreduce`, `::test_mapreduce_combinador_y_particiones_dan_lo_mismo` | pendiente |
| Métricas, registros y alertas | R4 | RED en `/metricas` (plantilla), registros JSON con id de petición, `/metricas/cola` y `/panel`; alerta «ALERTA cola» si cola > 1.000, alta esperando > 10 s o trabajador sin latido | `hito-P02-observabilidad` | `tests/test_notificaciones.py::test_alerta_espera_alta`, `::test_metricas_cola_y_panel` | pendiente: panel durante el ataque |
| CI en verde y prueba de caos propia | R5 | CI: pytest + conformidad + caos (800 avisos) + simulación del ensayo + `nginx -t` + compose + humo. Caos propio: `kill -9` a réplicas, trabajador y receptor durante 2.000 avisos; 10/10 invariantes | `hito-P02-caos` | `pruebas/caos.py`, `.github/workflows/ci.yml` | pendiente: insignia de Actions |

## Cifras del laboratorio (portátil Windows, sin Docker; la buena será la de la máquina)

- Caos con 2.000 avisos, `kill -9` de las 2 réplicas (por turnos), del trabajador y del receptor: 10/10 invariantes OK.
  0 inversiones de prioridad (unas 200 altas llegaron con cola; cambiando a mano el `ORDER BY` por FIFO, la misma prueba contó 2.951). Dos rondas seguidas.
- Carga por escalones (80 % POST, 20 % buzón): ~375 peticiones/s con 5–10 clientes, p99 de 23–55 ms. Desde 40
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

| Qué nos hizo el profesor | Qué vimos en el panel | Qué falló | Qué cambiamos (commit) |
|---|---|---|---|
| | | | |

## Ventana sin aviso (14–17 de diciembre)

| Cuándo (hora) | Qué nos hizo el profesor | Qué vimos en el panel | Qué falló | Qué cambiamos (commit) |
|---|---|---|---|---|
| | | | | |

## Día 18

Línea de tiempo del ataque, con capturas de nuestro panel.
