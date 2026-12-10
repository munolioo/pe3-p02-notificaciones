# ADR-01 · Datos: una sola base de datos, copias cada 5 minutos y elegimos A (hito S9)

**Contexto.** Las 2 réplicas y el trabajador comparten un fichero SQLite en un volumen de la máquina. Es un
punto único de fallo: si se pierde el disco o el fichero, se pierde todo.

**Decisión.**
- **Copias en caliente cada 5 minutos** (`app/copias.py`, desde el trabajador), con la API de backup de SQLite
  (copia consistente mientras se sigue escribiendo), escritura atómica (`os.replace`) y las últimas 12 (una hora),
  en **otro volumen** (`copias`). Restauración probada en `tests/test_eventos_analitica_copias.py`.
- **CAP: ante un problema, elegimos A (disponibilidad).** Siempre aceptamos con 202 y entregamos después:
  el estado de un aviso es *eventualmente* consistente (`en_cola` → `enviada`). Lo que sí es fuerte, dentro
  de la única base de datos y con transacciones, es «como mucho una vez en el buzón».
- **PACELC:** sin partición, preferimos **latencia**: el POST es un único INSERT y no espera a la entrega.

**¿Qué pasa si se pierde la base de datos?** Restauramos la última copia: se pierde **como mucho lo aceptado
en los últimos 5 minutos** (RPO = 5 min). Esos avisos tenían su 202, así que el emisor no los reenviará solo:
habría que pedirle que reenvíe (con la misma `Idempotency-Key`, lo que ya esté no se duplica). Los avisos
de la copia que estaban `en_cola` se entregan al volver.

**Por qué no replicar (líder/seguidores, quórum).** Con una sola máquina de 2 vCPU no hay otro nodo donde
replicar, y una réplica en la misma máquina no protege del fallo de la máquina. Para nota: PostgreSQL con
réplica en otra máquina (W + R > N).

**Coste.** Una copia de una base de datos de miles de avisos tarda milisegundos. Se hace en un solo paso
(una foto dentro de una transacción de lectura): en WAL no bloquea a los escritores, así que la API sigue
aceptando. (Al principio la hacíamos por trozos, `pages=256`, pero con escrituras continuas la copia se
reiniciaba en cada trozo y no terminaba: ADR-04, revisión del 10/12.)
