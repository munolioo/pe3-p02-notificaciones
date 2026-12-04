# Ciudad crítica · plantilla de servicio · PE3 · Sistemas Distribuidos · UDIT

Punto de partida para vuestro servicio de la ciudad. **Lo común ya está hecho y probado**; vosotros
programáis vuestro dominio en `app/dominio.py` siguiendo vuestra ficha y vuestro contrato OpenAPI.

## Arrancar en local (5 minutos)

```bash
cp .env.example .env                 # y poned vuestro SERVICIO y PAREJA
docker compose --profile dev up -d --build   # 2 réplicas + nginx (puerto 80) + identidad falsa (9000)
curl localhost/salud/listo
TOKEN=$(curl -s -XPOST localhost:9000/v1/tokens -H 'content-type: application/json' \
        -d '{"usuario":"ana","clave":"dev"}' | python -c "import sys,json;print(json.load(sys.stdin)['token'])")
curl -XPOST localhost/v1/registros -H "Authorization: Bearer $TOKEN" -H "Idempotency-Key: k1" \
     -H 'content-type: application/json' -d '{"texto":"hola","importe_cent":100}'
```

Sin Docker: `pip install -r requirements.txt`, `python dev/identidad_falsa.py` y
`DB_RUTA=./datos.db uvicorn app.main:app --port 8000`.

Pruebas: `python -m pytest -q` (también en GitHub Actions en cada push).

## Qué hay

| Fichero | Qué hace | Sesión |
|---|---|---|
| `app/main.py` | Contrato común: `/salud/vivo`, `/salud/listo`, `/info`, `/metricas`, `/v1/auditoria`, `/v1/eventos`. **No se toca.** | S7, S11 |
| `app/dominio.py` | **Lo vuestro.** Trae un ejemplo con todas las piezas: sustituidlo | — |
| `app/comun/auth.py` | Tokens RS256 verificados en local con JWKS en caché (si Identidad cae, seguís) | S2 |
| `app/comun/idempotencia.py` | Idempotency-Key en la misma transacción que el efecto | S7 |
| `app/comun/cliente.py` | Llamadas a otros servicios: plazo, reintentos con jitter, cortacircuitos | S2, S10 |
| `app/comun/eventos.py` | Outbox: eventos que no se pierden aunque el destino esté caído | S8 |
| `app/comun/proteccion.py` | Id de petición, métricas RED, límite por cliente (429), cuerpo máximo (413) | S10, R4 |
| `app/comun/db.py` | SQLite compartido por las réplicas, WAL y BEGIN IMMEDIATE | S7, S9 |
| `compose.yaml`, `nginx.conf`, `Dockerfile` | 2 réplicas, balanceador con límites, salud y reinicio | S10, S11 |
| `dev/identidad_falsa.py` | Identidad de mentira para no depender de la pareja 1 al desarrollar | — |
| `.github/workflows/ci.yml` | Pruebas y build en cada push | R5 |
| `EVIDENCIAS.md` | Hito → commit → prueba → captura. Se rellena durante el proyecto | — |

## Desplegar en la máquina de la ciudad

El profesor os da una máquina, su IP y vuestro `ciudad.json` (dónde está cada servicio). Entrad por SSH
con vuestra clave, clonad el repositorio, copiad `ciudad.json` y vuestro `.env` (con `CIUDAD_JSON=/app/ciudad.json`
montado como volumen o las `URL_*` sueltas) y `docker compose up -d --build`.

## Para subir nota (opcionales)

PostgreSQL en lugar de SQLite · límite de peticiones compartido entre réplicas (Redis) · OpenTelemetry y
trazas · despliegue sin cortes (actualización rodante) · Kubernetes.
