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
#    resolver valid=5s, y cada intento esperaría hasta 1 s). La recarga no corta conexiones.
# 4. Recrea los trabajadores (no los mira la sonda; la cola está en la base de datos y no se pierde).
# 5. Si nginx.conf ha cambiado, reinicia el balanceador (~1,5 s sin servicio, medido). La recarga NO basta:
#    nginx.conf está montado como fichero suelto y «git pull» lo sustituye por otro, así que el contenedor
#    sigue viendo el viejo hasta que se reinicia. Antes se comprueba con «nginx -t»: si falla, no se toca.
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

if ! docker compose exec -T lb cat /etc/nginx/nginx.conf | cmp -s - nginx.conf; then
  if docker run --rm --add-host api:127.0.0.1 -v "$PWD/nginx.conf:/etc/nginx/nginx.conf:ro" nginx:1.27-alpine nginx -t >/dev/null 2>&1; then
    echo "nginx.conf ha cambiado: reinicio el balanceador (~1,5 s sin servicio)."
    docker compose restart lb
  else
    echo "nginx.conf nuevo NO es válido (nginx -t): el balanceador sigue con el anterior." >&2
  fi
fi
docker compose ps
