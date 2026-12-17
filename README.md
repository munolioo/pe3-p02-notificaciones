# P02 · Notificaciones · Ciudad crítica · PE3 · Sistemas Distribuidos · UDIT

[![CI](https://github.com/munolioo/pe3-p02-notificaciones/actions/workflows/ci.yml/badge.svg?branch=develop)](https://github.com/munolioo/pe3-p02-notificaciones/actions/workflows/ci.yml?query=branch%3Adevelop)

Enviamos avisos (SMS, correo y push simulados) en nombre de los demás servicios de la ciudad.
**Aceptamos rápido (202) y entregamos después**, de forma asíncrona y por prioridad: un aviso del 112 o de
fraude adelanta a miles de avisos normales. Contrato: [`contrato/P02_notificaciones.openapi.yaml`](contrato/P02_notificaciones.openapi.yaml).

```
 quien nos llama            nginx :80 ──┬── api réplica 1 ─┐
 (pagos, banco, 112…) ───►              └── api réplica 2 ─┼── SQLite (volumen datos)
   POST → 202 en_cola                       trabajador ────┘   notificaciones · buzón · outbox
                                            (entrega por prioridad, copias, analítica, alerta)
```

## Arrancar

Con Docker (igual que en la máquina de la ciudad):

```bash
cp .env.example .env
echo "IDENTIDAD_URL=http://identidad-falsa:9000" >> .env   # SOLO en local
docker compose --profile dev up -d --build      # nginx :80 + 2 réplicas + 2 trabajadores + identidad falsa :9000
python -m pruebas.humo                           # prueba de humo a través de nginx
```

Sin Docker (Windows, PowerShell):

```powershell
python -m venv .venv; .venv\Scripts\Activate.ps1; pip install -r requirements.txt
python -m pytest -q                  # 96 pruebas unitarias, de contrato y de entradas incorrectas
python -m pruebas.conformidad        # 40 comprobaciones contra procesos reales (2 réplicas, trabajador, identidad)
python -m pruebas.caos 2000          # prueba de caos propia: kill -9 durante la carga + invariantes
python -m pruebas.escalones 10       # carga por escalones: dónde está el techo
python -m pruebas.ensayo             # simulación del ensayo: latencia, Identidad caída, kid inventados, volumen…

# Con Docker (pila levantada con: docker compose --profile dev up -d --build --wait)
python -m pruebas.humo http://localhost http://localhost:9000
python -m pruebas.carga_docker 5 20 50   # carga por nginx con la sonda en otro proceso
python -m pruebas.ataque_docker          # docker kill, kill -9, trabajadores, Identidad, down/up, copias
```

Panel en vivo: `http://localhost/panel` · estado de la cola: `/metricas/cola` · métricas RED: `/metricas`.

## Endpoints

| Ruta | Quién | Qué |
|---|---|---|
| `POST /v1/notificaciones` | rol servicio (o inspector) | `{destinatario, canal, texto, prioridad}` → **202** `{id, estado: en_cola}`. Exige `Idempotency-Key` |
| `GET /v1/notificaciones/{id}` | el emisor (o inspector) | estado (`en_cola`, `enviada`, `fallida`), intentos, motivo |
| `GET /v1/buzon/{usuario}?limite=` | el propio usuario (o inspector) | lo entregado (simula su móvil), todo por defecto (hasta 1.000) |
| `GET /v1/analitica` | inspector | lote MapReduce (S12): por emisor y prioridad, totales y espera p50/p99 |
| `GET /metricas/cola` · `GET /panel` | cualquiera | cola, alerta y panel (R4) |
| contrato común | — | `/salud/vivo`, `/salud/listo`, `/info`, `/metricas`, `/v1/auditoria`, `/v1/eventos` (plantilla) |

**Prioridad:** `alta` (y `112`, `fraude`) > `normal` (y cualquier otro texto) > `baja`. Mayúsculas y espacios no importan.
**Canal:** `sms`, `correo`/`email`, `push`/`app`. Otro canal se acepta (202), pero acaba en `fallida`, sin reintentos.
**Eventos que consumimos:** `sesion.sospechosa` y `incidente.asignado` (prioridad alta), `pago.rechazado` y
`declaracion.resuelta` (normal). **Publicamos** `notificacion.enviada` y `notificacion.fallida` al servicio emisor
**solo si está en `EVENTOS_NOTIFICACION_A`** (vacía por defecto): ninguna ficha los consume, y enviarlos a todos
convertiría un aluvión de avisos en un aluvión de eventos hacia otros grupos. Si el destino responde 4xx (no 429),
el evento se descarta (queda en el outbox con `enviado=2` y en el registro): reintentarlo no lo arreglaría y la
cola de eventos no se vaciaría nunca.

## Invariantes (lo que mira el inspector en `/v1/auditoria`)

1. `aceptadas = entregadas + fallidas + en_cola`.
2. Cada aviso, **como mucho una vez** en el buzón: `en_buzon == entregadas` (y `PRIMARY KEY` en el buzón).
3. Las altas se entregan **antes** que las normales aunque haya cola (`ORDER BY peso DESC, creado`).

## Qué es nuestro y qué es de la plantilla

| Fichero | Qué | Hito |
|---|---|---|
| `app/dominio.py` | endpoints, esquema, eventos, auditoría, estado de la cola, panel | S3/S4/S7, R4 |
| `app/trabajador.py` | proceso aparte que vacía la cola por prioridad, una vez, con reintentos | S5/S6, S8, S10 |
| `app/analitica.py` | MapReduce por emisor y prioridad, escritura atómica | S12 |
| `app/copias.py` | copias en caliente de SQLite y restauración | S9 |
| `app/comun/db.py` | **cambiado:** conexión por hilo y cola de escritores (ADR-03) | S5, S7 |
| `app/config.py` | **cambiado (1 línea):** una variable vacía en `.env` no tapa `ciudad.json` | S11 |
| `app/main.py`, `app/comun/auth.py`, `cliente.py`, `eventos.py` | **cambiados** tras la simulación del ensayo (ADR-04), marcados con «P02» | S2, S8, S10 |
| `compose.yaml`, `Dockerfile`, `nginx.conf` | trabajador, volumen de copias, errores de nginx en JSON | S10, S11 |
| `tests/`, `pruebas/` | pruebas unitarias, arnés con procesos reales, caos, carga, conformidad, humo | R5 |
| `docs/` | decisiones de diseño (ADR), despliegue en AWS y seguimiento | — |
| `contrato/oficial/` | copia **sin tocar** del contrato del profesor: `tests/test_openapi.py` comprueba que el nuestro solo añade y que la API publica lo mismo | S4 |
| `app/comun/idempotencia.py`, `proteccion.py`, `registro.py` | de la plantilla, sin tocar | — |

## Acuerdos con otros grupos

Qué falta por acordar, preguntas pendientes y registro de cambios: [`docs/SEGUIMIENTO.md`](docs/SEGUIMIENTO.md).

Lo que cada grupo nos manda y cómo lo tratamos. El destinatario es siempre el `sub` de Identidad (así el
usuario puede abrir su buzón con su token). Un id de evento repetido → 200 `{"estado": "repetido"}`.

| Grupo | Vía | Campos de `datos` | Prioridad | Fecha |
|---|---|---|---|---|
| P01 Identidad | solo el evento `sesion.sospechosa`. Solo por evento. Además nos da los tokens: duran 15 min, `iat`/`exp` en segundos UNIX (renovamos 60 s antes de su `exp`) y rota las claves a menudo; las anteriores siguen publicadas en el JWKS 15 min más (un `kid` nuevo nos hace recargar el JWKS) | `usuario` (el id de Identidad = `sub`) | alta | 11/12 |
| P05 Hacienda | solo el evento `declaracion.resuelta` (outbox, reintenta hasta 2xx); sin `POST` | `destinatario` (sub; también en `contribuyente`), `declaracion` (id), `ejercicio`, `resultado` (`a_pagar`/`a_devolver`/`cero`), `importe_cent`; sin texto: lo ponemos nosotros. Si en 24 h no verifican el IBAN, llega otro evento de la misma declaración (con otro `id` de evento: siempre un uuid nuevo) con `cobro_estado: "rechazado"` y `motivo: "iban_no_verificado"` → aviso «no hemos podido cobrar ni devolver… la cuenta no está verificada» | normal | 11/12 |
| P08 Emergencias | evento `incidente.asignado` (outbox, reintentos); el `POST` directo solo para avisos distintos (nunca el mismo dos veces) | `llamante` (sub de quien registró el incidente), `incidente_id` | alta (en el evento y en el `POST`) | 11/12 |
| P04 Banco | solo `POST /v1/notificaciones` (cuenta `servicio-banco`); `Idempotency-Key` = `banco-{id_movimiento}-{entrada\|salida}`, la misma en los reintentos y con el mismo cuerpo | `destinatario` = titular (sub), `texto` < 200 (lo ponen ellos), canal `push` (o `app`) | normal | 11/12 |

## Desplegar en la máquina de la ciudad

No hay máquina del profesor: desplegamos en AWS. Paso a paso (máquina, puertos, Elastic IP, cron, avisar a la
ciudad): [`docs/DESPLIEGUE_AWS.md`](docs/DESPLIEGUE_AWS.md). Resumen:

```bash
ssh pareja@IP
git clone <repo> && cd <repo>
cp .env.example .env            # SERVICIO_CLAVE=<la del profesor>, CIUDAD_JSON=/ciudad/ciudad.json, IDENTIDAD_URL vacía
cp /ruta/ciudad.json ciudad/ciudad.json
docker compose up -d --build    # SIN --profile dev
docker compose ps               # api ×2 y trabajador ×2 «healthy» (lb no tiene healthcheck: «Up»)
crontab -e                      # * * * * * sh /ruta/al/repo/vigilar.sh >> /tmp/vigilar.log 2>&1
```

**Actualizar sin cortes** (con el servicio en marcha, la sonda mira): `git pull && sh desplegar.sh`, nunca
`docker compose up -d --build`. El script arranca 2 réplicas nuevas junto a las viejas, espera a que estén sanas,
para las viejas y recarga nginx; si las nuevas no arrancan, las quita y deja las viejas. Medido en Docker (WSL):
3 actualizaciones seguidas con la sonda cada 0,2 s → 100 % y p99 < 10 ms; con `up -d --build`, 3,2 s caído.

**Levantar lo que se pare** (`vigilar.sh`, con cron): `docker kill` no dispara el reinicio automático, así que si
matan las dos réplicas nadie las levantaría. El script mira cada 10 s y arranca lo parado sin tocar lo que funciona.
Medido: las dos réplicas muertas con `docker kill` → de vuelta en 9,5 s.

Nunca `docker compose down -v` (borra los datos). Restaurar una copia: `docker compose stop api trabajador`,
`docker compose run --rm trabajador python -m app.copias restaurar /copias/<fichero>`, `docker compose up -d`.
