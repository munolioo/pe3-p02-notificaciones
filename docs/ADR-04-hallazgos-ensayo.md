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
| Validar `id`, `tipo`, `origen` (texto de 1–200), `fecha` (ISO 8601, obligatoria en el contrato) y `datos` (objeto) en `/v1/eventos` | `id` lista → **500**; `id: null` → el repetido no se deduplicaba; sin `fecha` se aceptaba | `tests/test_entradas_malas.py` |
| 404 y 405 con `{error, detalle}` | salían como `{"detail": …}`, fuera del contrato común | ídem |
| `/salud/listo` y `/salud/vivo` como `async` | la sonda hacía cola detrás de los POST en el grupo de hilos | `pruebas/ensayo.py` (1) |
| `origen` del evento = el servicio del token (403 `origen_no_permitido`; el inspector puede) | cualquiera con cuenta de servicio podía hacerse pasar por otro (p. ej. un `incidente.asignado` de prioridad alta como si fuera el 112). Es el arreglo común que la clase aprobó en su `main.py` (PR #75, 14/12): las líneas son las mismas | `tests/test_eventos_analitica_copias.py::test_origen_de_otro_servicio_403`, `pruebas/conformidad.py` |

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

## Auditoría contra los requisitos del profesor (10/12)

Repasamos punto por punto el enunciado, la ficha, el contrato y las reglas. Lo que cambiamos:

| Hallazgo | Arreglo | Prueba |
|---|---|---|
| Publicábamos `notificacion.*` al emisor de **cada** aviso, aunque ninguna ficha los consume: miles de `sesion.sospechosa` → miles de POST a Identidad | solo a los servicios de `EVENTOS_NOTIFICACION_A` (vacía por defecto) | `test_sin_lista_no_se_publica_a_nadie` |
| El outbox reintentaba **para siempre** un 4xx (400, 403, 404): `eventos_pendientes` no llegaba nunca a 0 «con la ciudad en calma» | un 4xx (no 429) se marca como descartado (`enviado=2`) y se registra; 429 y 5xx se siguen reintentando | `test_outbox_descarta_si_el_destino_lo_rechaza` |
| El buzón devolvía solo 50 avisos (máximo 100): quien los contara vería menos que `entregadas` | todos por defecto (hasta 1.000) | `test_buzon_limite` |
| `/v1/eventos` no exigía `fecha` (obligatoria en el contrato) | 400 si falta o no es ISO 8601 | `test_eventos_raros_no_rompen` |
| `/salud/listo` leía una tabla (`turnos`) para «detectar un disco roto»: lo comprobamos y **no lo detecta** (ni con `SELECT 1`, ni leyendo una tabla: con la conexión abierta, SQLite usa su caché) | vuelve a ser el `SELECT 1` de la plantilla: un cambio menos en `main.py` | experimento con el fichero estropeado |
| `limit_conn` de nginx respondía 503 «ninguna réplica responde» | `limit_conn_status 429` | `nginx -t` en el CI |
| `ENVIO_EVENTOS=0` dependía de editar `.env` a mano | fijo en `compose.yaml` para la API | — |
| `docker compose up -d --build` recrea las dos réplicas a la vez: **3,2 s caído** en cada actualización | `desplegar.sh`: réplicas nuevas junto a las viejas, quitar las viejas y recargar nginx. 3 de 3 al 100 % (p99 < 10 ms); con una versión rota deja las viejas | sonda en WSL |
| `docker kill` de las dos réplicas: nadie las levanta | `vigilar.sh` con cron (mira cada 10 s): de vuelta en 9,5 s | sonda en WSL |
| README y contrato anunciaban prioridades («urgente», «critica», «media») que quitamos al simplificar | documentación corregida | — |

## CI en GitHub (12/12): réplica recién arrancada e Identidad lenta

El CI falló desde la primera ejecución en el escenario 2 de `pruebas/ensayo.py`: 5 de unas 3.600 peticiones
agotaban el plazo de 5 s, todas en la réplica que el escenario anterior mata y vuelve a arrancar. Lo
reprodujimos en Linux con 2 CPU (como la máquina de GitHub para repositorios privados): las peticiones lentas
tardaban 1,6 s, 2,4 s, 3,2 s, 4,1 s… (una ida y vuelta a Identidad más cada una). La réplica arrancaba **sin
claves**, todos los hilos esperaban al cerrojo y **cada uno, al cogerlo, volvía a pedir el JWKS**. En nuestro
portátil (más CPU) no se veía. En la ciudad pasaría al reiniciarse una réplica con Identidad lenta.

| Arreglo | Prueba |
|---|---|
| al coger el cerrojo, si otro hilo ya trajo las claves, se usan (`auth.py`, punto 3) | `test_arranque_en_frio_solo_un_hilo_va_a_identidad` (falla con el código anterior: 8 descargas en fila) |
| `pruebas/ensayo.py` guarda el tipo de error (p. ej. `ReadTimeout`) en vez de «error» | el ensayo con 2 CPU: 18/18 dos veces |

El trabajo `docker` del CI no había llegado a ejecutarse nunca: lo simulamos igual (copia limpia, `.env` del
ejemplo) en WSL: `nginx -t`, arranque, humo, carga (sonda al 100 %) y ataque 18/18.

## nginx: latencia, réplicas congeladas y cómo se aplica `nginx.conf` (14/12, ya con nota)

Motivo: la PR #39 del `nginx.conf` común de la clase (límite propio para salud, plazo de 2 s). Nuestro
`nginx.conf` ya dejaba `/salud` y `/metricas` sin límite desde el 10/12. Antes de copiar nada, lo medimos en
WSL + Docker con una sonda cada 0,1 s (plazo de 2 s) y `tc netem` para meter latencia dentro de Docker.

**Hallazgo 1 (grave, de antes):** con `proxy_connect_timeout 300ms`, si la red de Docker va 300 ms o más lenta
(latencia en el balanceador o en las dos réplicas), nginx no conecta con ninguna y devuelve 503 a TODO.

| Escenario | 300 ms (antes) | 1 s (ahora) |
|---|---|---|
| +600 ms en el balanceador | 23/23 fallos | 8/11 bien (~1,2 s; 3 pasan de los 2 s de nuestra sonda) |
| +600 ms en las dos réplicas | según las conexiones abiertas: unas veces bien, otras todo 503 | 24/24 y 25/25 bien; los POST también (humo OK) |
| +1.500 ms en las dos réplicas | todo 503 | todo 503 (fuera de alcance) |
| `docker stop` / `docker kill` de una réplica | 0 fallos | 0 fallos (una respuesta tarda ~1 s) |
| `desplegar.sh` (3–4 veces) | 0–1 fallos | 0–1 fallos |

**Probado y descartado:** un plazo de lectura de 1 s solo para `/salud` e `/info`. Con una réplica congelada
(`docker pause`) baja los fallos de 4–6 a 0, pero junto con lo anterior daba 503 al parar réplicas (1, 1, 0) y en
los despliegues (8, 1, 5). Parar y matar réplicas está en las reglas; congelarlas, no.

**Hallazgo 2:** `nginx -s reload` NO aplica un `nginx.conf` nuevo. Está montado como fichero suelto y `git pull`
lo sustituye por otro, así que el contenedor sigue viendo el viejo (comprobado con `nginx -T`). El comentario de
`desplegar.sh` decía lo contrario. Ahora `desplegar.sh` compara el fichero con el del contenedor y, si cambió,
lo valida con `nginx -t` y reinicia el balanceador (corte medido: 0,6–2 s); si no es válido, no lo toca (probado).

Batería final con el cambio: humo OK; carga de 5 a 100 clientes con la sonda al 100 %; `ataque_docker` 18/18;
`desplegar.sh` sin fallos; `docker stop` y `docker kill` de una réplica sin fallos; pytest 96.

También: `/info` sin límite por IP, como `/salud` (la sonda lo usa para el panel).

## Compatibilidad con los arreglos comunes de la clase (14/12)

Comparamos el código común del repositorio de la clase con la plantilla del profesor. Hay dos arreglos comunes
y adoptamos los dos, con las mismas líneas:

| Arreglo de la clase | Aquí | Prueba |
|---|---|---|
| `main.py`: un servicio solo manda eventos con su propio nombre en `origen` (403) | `app/main.py` (tabla de arriba) | `test_origen_de_otro_servicio_403`, conformidad 41/41 |
| `cliente.py`: si un destino responde 401, se tira el token de servicio guardado | `app/comun/cliente.py` (hoy no llamamos a nadie con token, pero queda igual que el resto) | `test_401_de_otro_servicio_tira_el_token_guardado` (falla sin el arreglo) |

Las cuentas de servicio de Identidad (`semilla.json` de P01) son `servicio-<nombre de ciudad.json>`, así que la
regla encaja con todos. Hacienda, el único grupo que nos manda eventos de verdad, usa `origen: "hacienda"`.
Tras el cambio: pytest 98, conformidad 41/41, ensayo 18/18, caos OK.

