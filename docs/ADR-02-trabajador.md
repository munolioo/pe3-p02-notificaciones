# ADR-02 · La entrega la hace un proceso aparte, leyendo la cola de la base de datos (hitos S5/S6, S8, S10)

**Contexto.** La ficha pide «absorber picos de miles de avisos sin que la API se ralentice, con prioridades»
y que cada aviso llegue al buzón como mucho una vez, con las altas antes que las normales.

**Decisión.**
- La API **solo encola** (un INSERT dentro de la transacción de la idempotencia) y responde 202.
- Un contenedor `trabajador` (misma imagen, `python -m app.trabajador`) vacía la cola: en **una transacción
  `BEGIN IMMEDIATE`** coge hasta 50 avisos `ORDER BY peso DESC, creado`, los entrega (INSERT en el buzón +
  estado `enviada` + evento `notificacion.enviada` en el outbox) y hace COMMIT.
- Fallo del proveedor: reintento con espera exponencial y jitter (las altas, antes); al quinto, `fallida`.
  Canal sin proveedor: `fallida` a la primera (es la «cola de mensajes muertos» de S8: no se reintenta lo que
  fallará siempre).

**Por qué así.**
- *Como mucho una vez:* entregar y marcar van en la misma transacción. Si el proceso muere antes del COMMIT,
  no ha pasado nada; después, ya está `enviada` y nadie lo vuelve a coger. Además, el buzón tiene
  `PRIMARY KEY (notificacion_id)`. Lo probamos con 6 hilos compitiendo (`test_una_vez_aunque_dos_trabajadores_compitan`)
  y con `kill -9` en `pruebas/caos.py`.
- *Prioridad:* cada vuelta coge lo mejor que hay en ese momento. Una alta que llega con 3.000 normales en cola
  sale en la siguiente vuelta (`test_prioridad_alta_adelanta_con_cola_llena`).
- *Proceso aparte y no un hilo en la API:* hay 2 réplicas × 2 procesos de uvicorn; un hilo en cada uno serían
  4 trabajadores compitiendo por la misma cola y robando CPU a la API. Separado, se puede matar y reiniciar
  sin tocar la API, y si cae, la API sigue aceptando (la cola crece y la alerta salta).
- *Dos trabajadores, pero no por velocidad:* el cuello de botella es la escritura en SQLite (una cada vez); más
  trabajadores no vaciarían la cola más rápido (S10: Amdahl). Hay dos porque `docker kill` no reinicia el
  contenedor (ADR-04): si uno muere, el otro sigue. Las tareas únicas las hace el que tiene el turno (tabla `turnos`). Medido: ~18.000 avisos por segundo él solo (20.000 avisos en 1,1 s), muy por encima de lo que acepta la API.

**Alternativas descartadas.** Una cola en memoria (se pierde al reiniciar y no se comparte entre réplicas);
Redis o RabbitMQ (otra pieza que puede caer en una máquina de 2 vCPU, cuando la base de datos ya nos da
transacciones y orden).
