#!/bin/sh
# Levanta lo que esté parado. «docker kill» NO dispara el reinicio automático (Docker lo trata como una
# parada manual), así que, si el profesor mata las dos réplicas, nadie las levantaría. Con cron:
#
#   crontab -e      →   * * * * * sh /ruta/al/repo/vigilar.sh >> /tmp/vigilar.log 2>&1
#
# cron solo llama una vez por minuto: el script mira 6 veces, cada 10 s (peor caso: ~10 s + arranque).
# --no-recreate: arranca los contenedores parados, pero NO toca los que funcionan.
# flock -n: si hay un despliegue en curso (desplegar.sh), no hace nada esa vez.
cd "$(dirname "$0")" || exit 1
for _ in 1 2 3 4 5 6; do
  (
    flock -n 9 || exit 0
    parados=$(docker compose ps -a --status exited --status dead --format '{{.Name}}' | tr '\n' ' ')
    if [ -n "$parados" ]; then
      echo "$(date -Is) levanto: $parados"
      docker compose up -d --no-build --no-recreate
    fi
  ) 9>/tmp/p02-despliegue.lock
  sleep 10
done
