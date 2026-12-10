#!/bin/sh
# Actualiza P02 SIN CORTES (la sonda mira cada 2 s). Úsalo en vez de «docker compose up -d --build»
# cuando el servicio ya está en marcha:
#
#   sh desplegar.sh
#
# 1. Construye la imagen nueva.
# 2. Arranca 2 réplicas NUEVAS de la API junto a las 2 viejas (4 en total) y espera a que estén sanas.
#    Si no lo consiguen en 2 minutos, las quita y deja las viejas: no se rompe nada.
# 3. Para las viejas con SIGTERM (terminan lo que tienen entre manos) y recarga nginx en seguida: al
#    recargar vuelve a preguntar al DNS y deja de intentar las IP viejas (si no, tardaría hasta 5 s,
#    resolver valid=5s, y cada intento esperaría 300 ms). La recarga tampoco corta conexiones, y de paso
#    aplica nginx.conf si ha cambiado.
# 4. Recrea los trabajadores (no los mira la sonda; la cola está en la base de datos y no se pierde).
set -eu
cd "$(dirname "$0")"
exec 9>/tmp/p02-despliegue.lock
flock 9                                   # que no coincida con vigilar.sh (cron) ni con otro despliegue

docker compose build api
viejas=$(docker compose ps -q api)
docker compose up -d --no-deps --no-recreate --scale api=4 api

sanas=0
for _ in $(seq 60); do
  sanas=$(docker compose ps api --format '{{.Health}}' | grep -c '^healthy$' || true)
  [ "$sanas" -ge 4 ] && break
  sleep 2
done
if [ "$sanas" -lt 4 ]; then
  echo "Las réplicas nuevas no están sanas: las quito y dejo las viejas." >&2
  docker compose up -d --no-deps --no-recreate --scale api=2 api   # Compose quita las de número más alto (las nuevas)
  exit 1
fi

docker stop -t 10 $viejas >/dev/null
docker compose exec -T lb nginx -s reload
docker rm $viejas >/dev/null
docker compose up -d --no-deps --no-recreate --scale api=2 api     # vuelve a 2 (las nuevas)
docker compose up -d --no-deps trabajador
docker compose ps
