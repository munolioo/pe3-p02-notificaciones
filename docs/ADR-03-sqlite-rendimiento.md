# ADR-03 · Conexión por hilo y cola de escritores en `app/comun/db.py` (medido con la prueba de caos)

**Contexto.** La primera versión de `pruebas/caos.py` (600 avisos, 32 clientes) mostró un p99 del POST de
**5,1 s** con la plantilla tal cual. En los registros, el tiempo estaba en el servidor, siempre en el POST.

**Qué medimos.**
1. Un COMMIT en WAL cuesta ~0,4 ms; **abrir una conexión nueva cuesta ~8 ms** (la plantilla abre una por
   petición y, al cerrar la última, SQLite vuelca y borra el WAL).
2. Con muchos hilos esperando a la vez el cerrojo de escritura, el manejador de espera de SQLite sondea con
   pausas crecientes (hasta 100 ms) y **no respeta el orden de llegada**: algunos esperaban segundos.

**Decisión.**
- Una conexión **por hilo**, reutilizada (`threading.local`).
- Un cerrojo de escritores **por proceso**: dentro de cada réplica solo un hilo compite por SQLite; el resto
  espera en el cerrojo de Python (se despierta al instante, sin sondear).
- `BEGIN IMMEDIATE` con espera propia de 1–2 ms (y plazo de 10 s) en lugar del manejador de SQLite.

**Resultado** (mismo portátil, 2.000 avisos y 32 clientes, con caos): p50 del POST en el servidor de ~300 ms a
**~20 ms**. Carga por escalones sin caos: ~375–420 peticiones/s con 5–10 clientes y p99 de 23–55 ms. Las pruebas de
integridad siguen en verde (las transacciones son las mismas: solo cambia cómo se espera el turno).

**Riesgos.** Una conexión rota se descarta y se abre otra (`_descartar`). Nunca se anida una transacción
dentro de otra en el mismo hilo (el cerrojo no es reentrante): lo comprobamos en el código.
