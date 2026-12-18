# Seguimiento · P02 Notificaciones

Se actualiza **con cada cambio** (en la misma rama que el cambio) y cada vez que alguien contesta una pregunta.
Cómo trabajamos: una rama corta por cambio desde `develop` (p. ej. `acuerdo/p01-identidad`) → Pull Request a
`develop` → cuando toca desplegar o entregar, Pull Request de `develop` a `main`. Nunca directamente a `main`.

## Acuerdos con otros grupos

El detalle de cada acuerdo (campos, vía, prioridad) está en el README, sección «Acuerdos con otros grupos».

| Grupo | Qué nos manda | Estado | Rama / commit |
|---|---|---|---|
| P01 Identidad | evento `sesion.sospechosa`; además emite y firma los tokens | ✅ acordado 11/12 | `acuerdo/p01-identidad`, `acuerdo/p01-tokens` |
| P03 Pagos | evento `pago.rechazado` | ✅ acordado 14/12 (Gonzalo): solo por evento; añaden un campo opcional con el `sub` del pagador (`pagador` o `destinatario`, ya los leemos); prioridad normal. Su código ya publica (rama `e03/DEV-Branch`, 16/12; aún no en el `main` de la clase), pero **todavía sin el campo acordado**: solo `pagador_iban` → el aviso se descarta (200, «evento sin destinatario»). Pendiente recordárselo. `pago.completado`/`pago.reembolsado` los ignoramos con 200 | — |
| P04 Banco | solo `POST` | ✅ acordado 11/12. **Probado de verdad 13/12**: 32 avisos reales de `servicio-banco` (depósitos y transferencias a `prueba-banco-1`/`-2`), los 32 entregados. Pendiente: ¿esos usuarios existen en Identidad? (si no, nadie puede leer su buzón) | `acuerdo/p04-banco` · `2db5560` |
| P05 Hacienda | solo evento `declaracion.resuelta` (también con `motivo: "iban_no_verificado"`) | ✅ cerrado 11/12 (si añaden otro `motivo`, avisan antes con su texto). **Probado de verdad 12/12**: su `declaracion.resuelta` real llegó al buzón de `usuario-1` al primer intento. El segundo (IBAN no verificado) llegó el 13/12 a las 19:22 | `acuerdo/p05-p08` · `a05bcc5`, `acuerdo/p05-iban` |
| P06 Hospital | `POST` | ✅ acordado 15/12 (Andrea y Kevin): solo `POST /v1/notificaciones` (sin eventos) con token de `servicio-hospital` e `Idempotency-Key` `hospital-{id_ingreso}-ingreso` / `-alta`; `destinatario` = `sub` del paciente, canal `push`, prioridad normal. Les recordamos que `texto` es obligatorio: si falta, **400** `entrada_no_valida` (el 15/12 les dijimos 422 por error; corregido el 17/12). Pendiente su prueba con `usuario-1` | — |
| P07 Aseguradora | nada (no tenemos relación) | — | — |
| P08 Emergencias | evento `incidente.asignado` (y `POST` solo para avisos distintos) | ✅ acordado 11/12. Bloqueado el 14/12 (exigían HTTPS); **resuelto 15/12**: acordado HTTP como la plantilla (se usa la URL de `ciudad.json`) y ya aceptan los dos. Su envío: `origen` = `emergencias` con el token de `servicio-emergencias` (cumple la regla común), `llamante` = `sub` del ciudadano. Prueba de dos envíos del mismo evento a `usuario-1` prevista el 16/12. Sus `datos` (`incidente_id`, `gravedad` numérica, `llamante`, `prioridad`) son compatibles | `acuerdo/p05-p08` · `975f77d` |

## Repositorio de la clase (decidido el 12/12)

La clase tiene un repositorio compartido: <https://github.com/gpfc-git/proyecto_sistemas_distribuidos>. Cada equipo
pone su código en `app/src/<carpeta>/` y lo común no se toca sin una PR aprobada por Gonzalo (P03).
**Decisión: seguimos en nuestro repositorio** y desplegamos desde él. Los servicios se hablan por HTTP según el
contrato, así que no hace falta compartir código. Del repositorio de la clase solo usamos `ciudad.json`, donde
cada equipo pone su IP. No ponemos un `dominio.py` en `app/src/02-Notificaciones/`: su prueba
`test_cargar_dominio` comprueba que no está.

Lo que comprobamos en su código (12/12): su `ciudad.json` tiene los nombres que lee `config.url_de` (`identidad`
por HTTPS); P08 manda `incidente.asignado` con `{incidente_id, gravedad, llamante, prioridad}`, lo acordado; su
outbox pone `fecha`; P01 aún publica `registro.creado` (el ejemplo de la plantilla; lo ignoramos con 200).

Los números de equipo del repositorio no coinciden con los de las fichas:

| Ficha | Equipo · carpeta |
|---|---|
| P01 Identidad | 01 · `01-Identidad-digital` |
| P02 Notificaciones (nosotros) | 02 · `02-Notificaciones` |
| P03 Pagos | 03 · `03-Pasarela-de-pagos` |
| P04 Banco | 04 · `04-Banco` |
| P05 Hacienda | 05 · `07-Agencia-tributaria` |
| P06 Hospital | 08 · `08-Hospital` |
| P07 Aseguradora | 10 · `10-Aseguradore-de-salud` |
| P08 Emergencias | 12 · `11-Centro-de-emergencias-112` |

## Preguntas pendientes

### A otros grupos

- **P01 Identidad** (contestado el 11/12: usuario en `datos.usuario`, JWKS con `kid`, `POST /v1/tokens`, tokens de 15 min, claves rotadas a menudo)
  - ~~¿Pueden crear un usuario ciudadano de prueba?~~ Resuelto 12/12: `usuario-1`, `usuario-2`.
  - ¿Cuándo empiezan a mandar `sesion.sospechosa`? (acordado, aún no ha llegado ninguno)
  - Su `/info` dice `servicio: ejemplo`, `pareja: P00` (el panel del profesor los mostrará mal).
- ~~**P01 Identidad**: credenciales con 401~~ **Resuelto (12/12)**: la clave tenía otra `_` en medio que no habíamos copiado. Con la clave exacta, token real (RS256, `sub` = `servicio-notificaciones`, `rol` = `servicio`, 900 s) y prueba de punta a punta desde fuera contra `http://16.16.148.126`: 202, idempotencia, `enviada` en 1 intento, 401 sin token y con token falso.
- **P04 Banco**
  - ¿`prueba-banco-1`/`prueba-banco-2` existen en Identidad? Si usan `usuario-1`/`usuario-2`, el titular puede leer el aviso en su buzón.
  - ¿Han comprobado que repetir un movimiento con la misma `Idempotency-Key` les devuelve el mismo id?
- ~~**P03 Pagos**~~ Contestado (14/12): `sub` del pagador en un campo opcional, solo evento, prioridad normal («fraude» era por los inicios de sesión sospechosos de P01).
- ~~**P06 Hospital**~~ Contestado (15/12): `sub` de Identidad en `destinatario`, solo `POST`, prioridad normal, canal `push`.
- **Todos los que mandan eventos:** el evento necesita `id`, `tipo`, `origen`, `fecha` (ISO 8601) y `datos`; sin `fecha` damos 400.

### Al profesor

0. ~~¿Cuál es nuestra máquina?~~ Resuelta (12/12): no hay máquina del profesor, cada equipo despliega donde quiera. Nosotros, en AWS.
1. ~~Forma exacta de `ciudad.json`~~: resuelta (es la del repositorio de la clase).
11. ¿El repositorio compartido de la clase sustituye al repositorio privado por pareja que pide el enunciado?
2. ~~Nuestra cuenta de servicio~~: resuelta (12/12), la creó P01.
3. `integridad.py`: ¿cuenta los avisos del buzón o solo mira `/v1/auditoria`? ¿Espera más campos que `aceptadas`, `entregadas`, `fallidas`, `en_cola`?
4. ¿Con qué cuenta hace la carga? Con el límite de 20 peticiones/s por usuario, un solo emisor recibe 429. ¿Podemos subir `LIMITE_RPS` para el rol servicio?
5. La sonda: ¿solo `GET /salud/listo`? ¿Un 429 ahí cuenta como caída?
6. ¿La conformidad usa valores concretos de `prioridad` y `canal`?
7. `notificacion.enviada`/`fallida` no los consume ninguna ficha: ¿basta con no enviarlos (lo que hacemos por defecto)?
8. Tocamos `app/main.py` en cuatro sitios (ADR-04; el cuarto es el arreglo común del `origen`): ¿penaliza o lo explicamos en la defensa?
9. ¿Se puede completar la sección «Día 18» de EVIDENCIAS después de la entrega de las 9:00?
10. Su usuario de GitHub para invitarle.

## Tareas pendientes del equipo

- [ ] Invitar al profesor al repositorio (falta su usuario de GitHub).
- [x] CI en verde en GitHub Actions (12/12).
- [x] Poner la insignia del CI en el README (13/12).
- [ ] Proteger `main` y `develop` (Settings → Branches), si GitHub lo permite en un repo privado gratuito.
- [x] Crear la máquina en AWS y desplegar (12/12): `http://16.16.148.126`, `c7i-flex.large`, `eu-north-1`. [`docs/DESPLIEGUE_AWS.md`](DESPLIEGUE_AWS.md).
- [ ] Alerta de gasto en AWS Budgets (20 $).
- [x] PR `develop` → `main` antes de desplegar (PR #1, 12/12).
- [ ] Después del 18: terminar la instancia y liberar la Elastic IP.
- [x] `vigilar.sh` en el cron de la máquina (12/12): una réplica matada con `docker kill` vuelve sana en 15 s.
- [x] Nuestra URL `http://16.16.148.126` en el `ciudad.json` de la clase (PR #44, 12/12). Hacienda ya nos llama.
- [x] Nuestra IP en el `ciudad.json` de la clase (PR #44, ver arriba).
- [x] En la máquina: `ciudad/ciudad.json` = el de la clase (actualizado el 13/12 a las 20:05 y el 14/12 con Pagos; comprobado igual el 15/12; solo usamos `identidad`). Si cambia, copiarlo otra vez; se lee al arrancar.
- [ ] (Opcional) README en `app/src/02-Notificaciones/` del repositorio de la clase con el enlace a nuestro repositorio.
- [x] Usuarios de prueba de P01 (12/12, compartidos por todos los grupos): `usuario-1` y `usuario-2` (ciudadanos) e `inspector-2` (inspector); las claves están en su README de la rama `Parte-01`. `inspector-1` es del profesor: no se usa.
- [x] Segundo `declaracion.resuelta` de P05 (`iban_no_verificado`) entregado a `usuario-1` (13/12, 19:22).
- [x] Capturas para EVIDENCIAS, una por hito (Lucía, 13/12 y 17/12; S11, S12 y R4 en AWS).
- [x] Lista de comprobación antes de la ventana con nota (13/12, 20:05): todo sano, 0 errores 5xx, copias cada 5 min, logs con límite (5 × 20 MB), disco al 12 %; Docker no se actualiza solo y `containerd` no se reinicia en actualizaciones automáticas (`/etc/needrestart/conf.d/p02.conf`); conformidad remota 21/21; `docker kill` de una réplica: sonda 150/150 y `vigilar.sh` la levantó.
- [ ] Rellenar «Ensayo del 11», «Ventana sin aviso» y «Día 18» en EVIDENCIAS.
- [ ] Decidir `LIMITE_RPS`: el límite se cuenta por proceso (2 réplicas × 2 procesos ≈ 80 peticiones/s por usuario). Bajarlo a 5 o explicarlo en un ADR.
- [x] Commits de Lucía de sus partes (capturas y evidencias, 17/12).
- [x] Desplegar `mejora/nginx-salud` y `compat/regla-origen` en AWS (PR #4 → `5190429`, 15/12 a las 15:27): 2 fallos de sonda en el reinicio del balanceador (~1,2 s), conformidad remota 22/22.
- [ ] Antes del 18 a las 9:00: PR `develop` → `main`, etiqueta `pe3-final`, PDF de las 20 diapositivas.

## Registro de cambios

| Fecha | Rama / commit | Qué |
|---|---|---|
| 08/12 | `593ca56` | Conexión SQLite por hilo y cola de escritores; una variable vacía en `.env` no tapa `ciudad.json` |
| 08/12 | `606d9f3` | Servicio de notificaciones completo (endpoints, trabajador, eventos, auditoría, analítica, panel) |
| 08/12 | `1a8c20a` | Trabajador en compose con healthcheck, volumen de copias, errores de nginx en JSON |
| 08/12 | `cc1b6e7` | Arnés de pruebas: conformidad, caos, carga por escalones, humo, CI |
| 08/12 | `84dd277` | README, ADR y EVIDENCIAS |
| 08/12 | `b9a426f` | Imagen Docker más ligera |
| 10/12 | `9eb90bd` | Simulación del ensayo y arreglos (ADR-04) |
| 10/12 | `f2c0ea9` | Prueba con Docker real: dos trabajadores con turnos, `resolve` en nginx, `/salud` sin límite |
| 10/12 | `7bc576f` | Copia de seguridad en un solo paso, `.env.example` seguro |
| 10/12 | `6afd38b` | Simplificación del código común para acercarlo a la plantilla |
| 10/12 | `91c33f7` | Auditoría contra los requisitos: `notificacion.*` solo a quien lo pida, outbox descarta 4xx, buzón completo, `fecha` obligatoria, `desplegar.sh` y `vigilar.sh` |
| 11/12 | — | Repositorio subido a GitHub (`main` y etiquetas `hito-P02-*`); creada `develop` |
| 11/12 | `acuerdo/p05-p08` → `develop` (`23d752b`) | `ciudad.json` fuera de Git; acuerdos con P05 (`declaracion.resuelta`) y P08 (`incidente.asignado`) |
| 11/12 | `acuerdo/p04-banco` → `develop` (`d880cd0`) | Acuerdo con P04: avisos por `POST`; se acepta el canal `app` como `push` |
| 11/12 | `docs/seguimiento` | Este fichero |
| 11/12 | `acuerdo/p01-identidad` | Acuerdo con P01: `sesion.sospechosa` con `datos.usuario`; tokens de 15 min y rotación de claves (sin cambios de código: ya lo cubríamos) |
| 11/12 | `acuerdo/p05-iban` | P05: el segundo `declaracion.resuelta` con `motivo: "iban_no_verificado"` lleva su propio texto (cuenta no verificada) |
| 11/12 | `acuerdo/p05-cobro` | P05 añade `cobro_estado: "rechazado"` al evento del IBAN no verificado y manda `contribuyente` = `destinatario`, sin texto (sin cambios de código; prueba actualizada) |
| 11/12 | `acuerdo/p01-tokens` | P01: solo por evento; las claves rotadas siguen 15 min en el JWKS; `iat`/`exp` en segundos UNIX → el token de servicio se renueva según su `exp` (antes dependía del formato de `expira_en`) |
| 11/12 | `acuerdo/p05-cerrado` | P05 cierra: cada evento con un uuid nuevo (el segundo no se descarta como repetido) y de momento solo el motivo `iban_no_verificado` |
| 12/12 | `docs/pendientes-url` | Tareas nuevas: pasar nuestra URL a los demás grupos al desplegar y usuario de prueba para mirar buzones (lo pidió P05) |
| 12/12 | `docs/repo-clase` | Revisado el repositorio de la clase: seguimos en el nuestro (opción A); equivalencia de números de equipo; tareas para la IP y `ciudad.json` |
| 12/12 | `arreglo/jwks-arranque-frio` | El CI fallaba siempre: una réplica recién arrancada con Identidad lenta descargaba el JWKS una vez por hilo, en fila (timeouts de 5 s). Arreglado y con prueba; el ensayo guarda el tipo de error (ADR-04) |
| 12/12 | `docs/despliegue-aws` | No hay máquina del profesor: guía de despliegue en AWS (EC2) y tareas actualizadas |
| 12/12 | `arreglo/contrato-y-clase` | Verificación antes de pasar a `main`: `GET /v1/notificaciones/{nid}` → `{id}`, como el contrato (el OpenAPI publicado no coincidía); pruebas contra el contrato oficial (`contrato/oficial/`); prueba con el formato exacto del outbox de la clase (P08, P05, P01). JWKS real de P01 comprobado: compatible (RS256, `kid`, `max-age=600`) |
| 12/12 | `docs/despliegue-hecho` | Desplegado en AWS (`http://16.16.148.126`, `c7i-flex.large`) con `aws_crear_maquina.sh` desde CloudShell; cron de `vigilar.sh`; `/salud/listo` 200 desde fuera. Las credenciales de P01 aún dan 401 |
| 12/12 | `docs/credenciales-p01` | Credenciales de P01 funcionando (la clave tenía una `_` en medio); puesta en el `.env` del servidor y aplicada con `desplegar.sh` sin cortes. Prueba de punta a punta con token real: OK. P01 rotó su clave de firma (`kid` nuevo) y el servicio la cogió solo |
| 12/12 | `docs/prueba-con-hacienda` | Primera prueba real entre grupos: el `declaracion.resuelta` de P05 llegó al buzón de `usuario-1`. Con los usuarios reales de P01, 10/10: cada ciudadano solo ve su buzón (403 en el ajeno), el ciudadano no crea avisos ni ve la analítica, el inspector lo ve todo. Conformidad contra la máquina con token real: humo 6/6 y 21/21 |
| 13/12 | `arreglo/rotacion-de-claves` | Preguntas de la ficha medidas en AWS (EVIDENCIAS): 2.000 avisos/min → 202 en 3 ms (p50 en el servidor), alta adelanta a 600 normales. Aparecieron 5 × 401 al rotar P01 su clave: arreglado (`auth.py`, punto 4) con prueba; pytest 96, conformidad 40/40, caos, ensayo 18/18, Docker 18/18. Desplegado (PR #2 → `fca82e0`) |
| 13/12 | `docs/preguntas-desplegado` | Arreglo desplegado en AWS (`fca82e0`, sin cortes). Preguntas medidas otra vez: 2.000/2.000 con 202 (p50 3 ms en el servidor), sonda 100 %, el alta se entrega la 1.ª de 601 |
| 13/12 | `docs/listo-para-nota` | Comprobación antes de la ventana con nota (ver tareas): `ciudad.json` del servidor al día, `containerd` protegido de reinicios automáticos, conformidad remota 21/21, réplica matada sin cortes. P04 probado de verdad (32 avisos) y segundo aviso de P05 recibido. EVIDENCIAS: S10 con caída de Identidad, sección «Preguntas del profesor». Insignia del CI. `preguntas_ficha.py` sin clave por defecto |
| 14/12 | `mejora/nginx-salud` | Medido a raíz de la PR #39 de la clase (ADR-04): con +300 ms de latencia dentro de Docker, el plazo de conexión de 300 ms daba 503 a todo → 1 s. `/info` sin límite. `desplegar.sh` ahora aplica de verdad un `nginx.conf` nuevo (antes la recarga seguía con el viejo) reiniciando el balanceador tras `nginx -t`. Batería: humo, carga hasta 100 clientes (sonda 100 %), ataque 18/18, despliegue, stop/kill de réplica: todo bien |
| 14/12 | `compat/regla-origen` | Compatibilidad con la clase: `ciudad.json` del servidor al día (IP nueva de Pagos). Adoptados sus dos arreglos comunes: `origen` del evento = servicio del token (403) y tirar el token guardado ante un 401. Revisados P03 (aún sin publicar), P08 (exige HTTPS: bloqueado) y P01 (sin `sesion.sospechosa`). pytest 98, conformidad 41/41, ensayo 18/18, caos OK |
| 15/12 | `docs/acuerdos-p03-p08` | Acuerdos: P03 (solo evento, `sub` del pagador en campo opcional, prioridad normal) y P08 (HTTP, como la plantilla; ya desbloqueado). `ciudad.json` del servidor igual al de la clase. Sin ataque del profesor visto hasta el 15/12 a las 14:46: 0 errores 5xx |
| 15/12 | `docs/acuerdo-p06` | Acuerdo con P06 (Hospital): solo `POST /v1/notificaciones` con `Idempotency-Key` por ingreso y alta, `push`, prioridad normal; encaja sin cambiar código |
| 16/12 | `docs/despliegue-15-12` | Desplegada en AWS la versión `5190429` (nginx con plazo de conexión de 1 s, `nginx.conf` aplicado, regla de `origen`, token tirado tras un 401): sonda interna 119/121 (los 2 fallos, en el reinicio del balanceador), conformidad remota 22/22, sin 5xx. Hasta el 16/12 a las 17:58: 27 h sin reinicios ni errores 5xx; aún sin ataque del profesor ni envíos de otros grupos. P03 publica eventos de pago, pero todavía sin el `sub` del pagador |
| 16/12 | `arreglo/mensaje-aws` | `aws_crear_maquina.sh`: si no se puede crear la máquina, el mensaje dice qué revisar (cuota, tipo de máquina o región) |
| 17/12 | `docs/correccion-p06` | P06: si falta `texto` la API responde 400 (la plantilla convierte el 422 de FastAPI en 400), no 422 como se les dijo |
| 18/12 | `docs/fusion-lucia` | Fusionada la rama de Lucía: las 10 capturas de los hitos enlazadas en EVIDENCIAS (S11, S12 y R4 tomadas en AWS el 17/12), todas en `capturas/`; fuera las capturas que no enlazaba nadie |
| 18/12 | `docs/ensayo-11` | EVIDENCIAS: tabla del ensayo del 11 (no hubo ataque; lo que preparamos el 10/12 y lo que cambiamos) |
| 18/12 | `docs/preguntas-18` | Las 3 preguntas del profesor repetidas el 18/12 con capturas: 1 y 3 contra AWS (`5190429`: 2.000 × 202, p99 de 11 ms en el servidor; el alta, la 1.ª de 601) y 2 con la prueba de caos local (2.000 avisos, 10/10). Corregido el límite real (50/s por IP en nginx), las cifras de escalones de la captura de S10 y el README (41 comprobaciones) |
| 18/12 | `docs/ventana` | EVIDENCIAS: ventana sin aviso (no vimos ataque; 0 errores 5xx) y tabla de los ataques posibles con la prueba que demuestra cómo aguantamos |
| 18/12 | `docs/capturas-r4-r5` | Capturas que pide el enunciado: panel durante un ataque de prueba (R4, `pruebas/demo_panel.py`), insignia de CI (R5) y caída de dependencias con conformidad 41/41 (S10) |
