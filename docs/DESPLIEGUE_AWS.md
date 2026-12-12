# Despliegue en AWS (EC2)

Al final no hay máquina del profesor: cada equipo despliega donde quiera. Nosotros, en AWS (crédito inicial
gratuito). El servicio tiene que estar en marcha **desde el lunes 14 a las 9:00 hasta el final de las
defensas del viernes 18**.

**Estado (12/12): desplegado en `http://16.16.148.126`** (`c7i-flex.large`, `eu-north-1`), con el cron de
`vigilar.sh` puesto. Comprobado desde fuera: `/salud/listo` 200; una réplica matada con `docker kill` vuelve
sana en 15 s.

## 1. La máquina

**Lo más fácil:** en la consola de AWS, elegir la región y pegar entero [`aws_crear_maquina.sh`](../aws_crear_maquina.sh)
en **CloudShell** (icono `>_`). Crea la clave, el grupo de seguridad (22 y 80), la máquina (instala Docker sola
al arrancar) y la Elastic IP, y al final escribe la IP. La tabla explica qué crea:

| Qué | Valor | Por qué |
|---|---|---|
| Región | la misma que la mayoría de grupos (p. ej. `eu-north-1`, Estocolmo) | menos latencia entre servicios |
| Imagen | Ubuntu Server 24.04 LTS | la que hemos probado (WSL) |
| Tipo | `t3.medium` o, si la cuenta está en el plan gratuito y no la deja, `c7i-flex.large` (los dos: 2 vCPU, 4 GB) | lo que pedía el enunciado; las réplicas, los trabajadores y nginx usan ~1,3 GB |
| Crédito de CPU | «Unlimited» (lo trae por defecto) | en «standard», con la carga del profesor se agota y la CPU baja al 20 % |
| Disco | 30 GB gp3 | base de datos, 12 copias de seguridad y registros |
| Par de claves | importar nuestra clave pública `id_ed25519.pub` | entramos con la misma clave de siempre |
| Grupo de seguridad | entrada **22** y **80** desde `0.0.0.0/0` (SSH solo admite clave, nunca contraseña) | solo se publica nginx; nunca el 9000 (identidad falsa) ni el 8000. El 22 abierto porque entramos desde casa y desde la universidad |
| IP | una **Elastic IP** asociada a la instancia | si no, la IP pública cambia al parar y arrancar, y está en `ciudad.json` de todos |

Coste aproximado: `t3.medium` ≈ 0,045 $/h + IP ≈ 0,005 $/h → unos 9 $ por semana. Poned una alerta en
**AWS Budgets** (p. ej. 20 $) y **terminad la instancia y liberad la Elastic IP después del 18**.

## 2. Preparar la máquina (una vez)

```bash
ssh -i ~/.ssh/id_ed25519 ubuntu@<IP>

# Docker y Compose (si la máquina se creó con aws_crear_maquina.sh, ya está instalado)
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker ubuntu && exit          # salir y volver a entrar para usar docker sin sudo

# Que Lucía también pueda entrar: añadir su clave pública
echo "ssh-ed25519 AAAA... lucia" >> ~/.ssh/authorized_keys

# Clave de solo lectura para clonar el repositorio privado (deploy key)
ssh-keygen -t ed25519 -f ~/.ssh/github_p02 -N ""
cat ~/.ssh/github_p02.pub    # → GitHub: Settings → Deploy keys → Add (sin permiso de escritura)
printf 'Host github.com\n  IdentityFile ~/.ssh/github_p02\n' >> ~/.ssh/config
```

## 3. Arrancar el servicio

```bash
git clone git@github.com:munolioo/pe3-p02-notificaciones.git p02 && cd p02     # rama main
cp .env.example .env
nano .env        # SERVICIO_CLAVE=<la nuestra, la que tiene P01>; CIUDAD_JSON=/ciudad/ciudad.json;
                 # IDENTIDAD_URL vacía (sale de ciudad.json); nada de la identidad falsa
# ciudad.json del repositorio de la clase, con nuestra IP ya puesta:
curl -fsSL https://raw.githubusercontent.com/gpfc-git/proyecto_sistemas_distribuidos/main/ciudad.json -o ciudad/ciudad.json
docker compose up -d --build                     # SIN --profile dev
docker compose ps                                # api ×2 y trabajador ×2 «healthy»; lb «Up»
```

Si `curl` no puede bajar `ciudad.json` (el repositorio de la clase es privado), copiadlo a mano con
`scp ciudad.json ubuntu@<IP>:p02/ciudad/`.

## 4. Comprobar desde fuera (desde vuestro portátil)

```bash
curl http://<IP>/salud/listo        # 200 {"estado":"listo", ...}
curl http://<IP>/info               # {"servicio":"notificaciones","pareja":"P02",...}
```

Y con Identidad de verdad: pedid nuestro token de servicio a `https://identidad.diegomartinezh.es/v1/tokens`
con `{usuario: "servicio-notificaciones", clave: ...}` y haced un `POST /v1/notificaciones` (con
`Idempotency-Key`) a `http://<IP>`: tiene que dar **202**. Si da 401, revisad `IDENTIDAD_URL` y `CIUDAD_JSON`.

## 5. Dejarlo vigilado

```bash
crontab -e
# * * * * * sh /home/ubuntu/p02/vigilar.sh >> /tmp/vigilar.log 2>&1
```

## 6. Avisar a la ciudad

1. PR al repositorio de la clase cambiando solo `"notificaciones": "http://<IP>"` en `ciudad.json`.
2. Mensaje a los grupos que nos llaman (P01, P03, P04, P05, P06, P08) con la URL.

## 7. Actualizar durante la semana

```bash
cd ~/p02 && git pull && sh desplegar.sh     # nunca «docker compose up -d --build» con el servicio en marcha
```

`desplegar.sh` arranca las réplicas nuevas junto a las viejas y no corta (medido: 100 % con la sonda).
Nunca `docker compose down -v`: borra la base de datos.

## 8. Evidencias (hito S11)

Captura de `docker compose ps` con todo «healthy», de `curl http://<IP>/salud/listo` desde fuera y del
panel `http://<IP>/panel`. Van a `EVIDENCIAS.md`.
