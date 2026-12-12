"""P02 · Notificaciones. Acepta rápido (202) y entrega después, de forma asíncrona y por prioridad.

  POST /v1/notificaciones          rol servicio (o inspector) · {destinatario, canal, texto, prioridad} → 202
  GET  /v1/notificaciones/{id}     el emisor (o inspector)     · estado, intentos…
  GET  /v1/buzon/{usuario}         el propio usuario (o inspector) · lo «entregado» (simula su móvil)
  GET  /v1/analitica               inspector · resultado del lote MapReduce (S12)
  GET  /metricas/cola              cualquiera · estado de la cola y alerta (R4)
  GET  /panel                      cualquiera · panel HTML que se refresca cada 2 s (R4)

La API SOLO encola (un INSERT). La entrega la hace app/trabajador.py, un proceso aparte (ficha: «cola
interna con trabajadores separada de la API»). Invariantes (auditoría):
  · aceptadas = entregadas + fallidas + en_cola
  · cada aviso, como mucho una vez en el buzón (PRIMARY KEY + misma transacción que el cambio de estado)
  · prioridad alta antes que normal (la cola se lee ORDER BY peso DESC, creado)
"""
import contextlib
import json
import logging
import os
import time
import uuid

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, ConfigDict, Field

from app import config
from app.comun import auth, eventos
from app.comun.db import lectura
from app.comun.idempotencia import ejecutar_idempotente

log = logging.getLogger("dominio")
router = APIRouter()           # main.py incluye solo este router: las rutas llevan su prefijo completo

DEPENDENCIAS = ["identidad"]

# Prioridades: el contrato solo dice «texto de 1 a 200». La ficha habla de «alta (112, fraude)» y «normales».
# Cualquier otro valor cuenta como normal (no damos 400: el contrato lo permite).
PESOS = {"alta": 2, "112": 2, "fraude": 2, "normal": 1, "baja": 0}
CANALES = {"sms", "correo", "email", "push", "app"}  # otro canal → «fallida» (no hay proveedor para él). «app» = push (P04)
UMBRAL_COLA = int(os.environ.get("ALERTA_COLA", "1000"))
UMBRAL_ESPERA_ALTA = float(os.environ.get("ALERTA_ESPERA_ALTA_S", "10"))
LATIDO = os.environ.get("LATIDO", os.path.join(os.path.dirname(config.DB_RUTA) or ".", "latido_trabajador"))

# Las horas se ponen desde Python (time.time()), NO con DEFAULT unixepoch('subsec'): ese modificador es de
# SQLite 3.42+ y con una SQLite anterior (Debian bookworm trae la 3.40) devuelve NULL → el INSERT fallaría.
ESQUEMA = """
CREATE TABLE IF NOT EXISTS turnos (nombre TEXT PRIMARY KEY, dueno TEXT NOT NULL, hasta REAL NOT NULL);
CREATE TABLE IF NOT EXISTS notificaciones (
  id TEXT PRIMARY KEY, emisor TEXT NOT NULL, destinatario TEXT NOT NULL, canal TEXT NOT NULL,
  texto TEXT NOT NULL, prioridad TEXT NOT NULL, peso INTEGER NOT NULL,
  estado TEXT NOT NULL DEFAULT 'en_cola' CHECK (estado IN ('en_cola', 'enviada', 'fallida')),
  intentos INTEGER NOT NULL DEFAULT 0, proximo REAL NOT NULL DEFAULT 0, motivo TEXT,
  origen_evento TEXT, creado REAL NOT NULL, entregado REAL);
CREATE INDEX IF NOT EXISTS ix_cola ON notificaciones (estado, peso DESC, creado);
CREATE INDEX IF NOT EXISTS ix_entregado ON notificaciones (estado, entregado);
CREATE TABLE IF NOT EXISTS buzon (
  notificacion_id TEXT PRIMARY KEY REFERENCES notificaciones(id),
  usuario TEXT NOT NULL, canal TEXT, texto TEXT, prioridad TEXT, emisor TEXT,
  entregado REAL NOT NULL);
CREATE INDEX IF NOT EXISTS ix_buzon_usuario ON buzon (usuario, entregado);
CREATE TABLE IF NOT EXISTS analitica (
  emisor TEXT, prioridad TEXT, total INTEGER, enviadas INTEGER, fallidas INTEGER, en_cola INTEGER,
  espera_p50_s REAL, espera_p99_s REAL, generado REAL, PRIMARY KEY (emisor, prioridad));
"""


def peso_de(prioridad: str) -> int:
    return PESOS.get(prioridad.strip().lower(), 1)


def encolar(c, emisor: str, destinatario: str, canal: str, texto: str, prioridad: str,
            origen_evento: str | None = None) -> str:
    """El efecto del POST (y de los eventos): un único INSERT. Rápido aunque haya miles en cola."""
    nid = uuid.uuid4().hex
    c.execute("INSERT INTO notificaciones (id, emisor, destinatario, canal, texto, prioridad, peso, origen_evento, creado)"
              " VALUES (?,?,?,?,?,?,?,?,?)",
              (nid, emisor, destinatario, canal, texto, prioridad, peso_de(prioridad), origen_evento, time.time()))
    return nid


# ───────────── POST /v1/notificaciones
class NuevaNotificacion(BaseModel):
    model_config = ConfigDict(extra="forbid")          # additionalProperties: false → 400
    destinatario: str = Field(min_length=1, max_length=200)
    canal: str = Field(min_length=1, max_length=200)
    texto: str = Field(min_length=1, max_length=200)
    prioridad: str = Field(min_length=1, max_length=200)


@router.post("/v1/notificaciones", status_code=202)
def crear(n: NuevaNotificacion,
          idempotency_key: str | None = Header(default=None, max_length=100),
          u: dict = Depends(auth.con_rol("servicio", "inspector"))):
    def hacer(c):
        nid = encolar(c, u["sub"], n.destinatario, n.canal, n.texto, n.prioridad)
        return {"id": nid, "estado": "en_cola"}
    return ejecutar_idempotente(idempotency_key, u["sub"], "/v1/notificaciones", n.model_dump(), hacer,
                                codigo_ok=202)


# ───────────── GET /v1/notificaciones/{id}
@router.get("/v1/notificaciones/{id}")                 # «id», como en el contrato (el OpenAPI publicado coincide)
def estado(id: str, u: dict = Depends(auth.usuario_actual)):
    with lectura() as c:
        f = c.execute("SELECT id, emisor, destinatario, canal, prioridad, estado, intentos, motivo, creado, entregado"
                      " FROM notificaciones WHERE id=?", (id,)).fetchone()
    if not f:
        raise HTTPException(404, {"error": "no_existe", "detalle": f"notificación {id}"})
    if f["emisor"] != u["sub"] and u.get("rol") != "inspector":           # autorización POR OBJETO
        raise HTTPException(403, {"error": "no_es_tuya", "detalle": "solo el emisor o un inspector"})
    return dict(f)


# ───────────── GET /v1/buzon/{usuario}
@router.get("/v1/buzon/{usuario}")
def buzon(usuario: str, limite: int = Query(default=1000, ge=1, le=10000), u: dict = Depends(auth.usuario_actual)):
    if usuario != u["sub"] and u.get("rol") != "inspector":
        raise HTTPException(403, {"error": "no_es_tu_buzon", "detalle": "solo el propio usuario o un inspector"})
    with lectura() as c:
        total = c.execute("SELECT COUNT(*) FROM buzon WHERE usuario=?", (usuario,)).fetchone()[0]
        filas = c.execute("SELECT notificacion_id AS id, canal, texto, prioridad, emisor, entregado FROM buzon"
                          " WHERE usuario=? ORDER BY entregado DESC LIMIT ?", (usuario, limite)).fetchall()
    return {"usuario": usuario, "total": total, "avisos": [dict(f) for f in filas]}


# ───────────── GET /v1/analitica (S12)
@router.get("/v1/analitica")
def ver_analitica(u: dict = Depends(auth.con_rol("inspector"))):
    from app import analitica
    with lectura() as c:
        filas = [dict(f) for f in c.execute("SELECT * FROM analitica ORDER BY emisor, prioridad")]
        if not filas:                       # aún no se ha ejecutado el lote: se calcula al vuelo (sin guardar)
            filas = analitica.calcular(c)
    return {"generado": max((f["generado"] for f in filas), default=None), "filas": filas}


# ───────────── auditoría (contrato común) e invariantes
@contextlib.contextmanager
def _foto(c):
    """Todas las consultas dentro de UNA transacción de lectura: en WAL ven la misma foto de la base de datos
    (en autocommit cada SELECT veía un momento distinto y, con el trabajador entregando, la auditoría podía
    salir descuadrada sin estarlo). No bloquea a los escritores."""
    c.execute("BEGIN")
    try:
        yield c
    finally:
        c.execute("COMMIT")


def auditoria(c) -> dict:
    with _foto(c):
        total = c.execute("SELECT COUNT(*) FROM notificaciones").fetchone()[0]
        cuenta = dict(c.execute("SELECT estado, COUNT(*) FROM notificaciones GROUP BY estado").fetchall())
        en_buzon = c.execute("SELECT COUNT(*) FROM buzon").fetchone()[0]
        sin_buzon = c.execute("SELECT COUNT(*) FROM notificaciones n WHERE estado='enviada' AND NOT EXISTS"
                              " (SELECT 1 FROM buzon b WHERE b.notificacion_id=n.id)").fetchone()[0]
        buzon_sin_enviar = c.execute("SELECT COUNT(*) FROM buzon b JOIN notificaciones n ON n.id=b.notificacion_id"
                                     " WHERE n.estado<>'enviada'").fetchone()[0]
    en_cola, enviadas, fallidas = (cuenta.get(k, 0) for k in ("en_cola", "enviada", "fallida"))
    return {"aceptadas": total, "entregadas": enviadas, "fallidas": fallidas,
            "en_cola": en_cola, "en_buzon": en_buzon,
            # aceptadas = TODAS las filas; si apareciera un estado inesperado, esto saldría False
            "invariantes": {"aceptadas_cuadran": total == en_cola + enviadas + fallidas,
                            "buzon_igual_entregadas": en_buzon == enviadas and sin_buzon == 0 and buzon_sin_enviar == 0},
            "eventos_pendientes": eventos.pendientes()}


# ───────────── eventos que consumimos
# tipo → (prioridad, plantilla de texto). Los campos de «datos» se acuerdan con cada grupo (README, «Acuerdos
# con otros grupos»); mientras tanto buscamos el destinatario en los nombres más probables y nunca fallamos
# (un fallo haría reintentar al emisor).
EVENTOS = {
    "sesion.sospechosa": ("alta", "Inicio de sesión sospechoso en tu cuenta. Si no has sido tú, avisa."),
    "incidente.asignado": ("alta", "Emergencia 112: tu incidente {id} ya está asignado."),
    "pago.rechazado": ("normal", "Tu pago {id} ha sido rechazado."),
    "declaracion.resuelta": ("normal", "Tu declaración {id} está resuelta."),
}
# datos.motivo → otro texto (acordado con P05: el cobro o la devolución no se pudo hacer)
TEXTO_MOTIVO = {"iban_no_verificado": "No hemos podido cobrar ni devolver tu declaración {id}: "
                                      "la cuenta no está verificada. Revisa tu IBAN en Hacienda."}
CLAVES_DESTINATARIO = ("destinatario", "usuario", "sub", "ciudadano", "titular", "pagador", "paciente",
                       "contribuyente", "afectado", "llamante", "cliente")
CLAVES_REFERENCIA = ("id", "declaracion", "incidente_id")   # el id de lo avisado: P05 «declaracion», P08 «incidente_id»


def _destinatario(datos: dict) -> str | None:
    for k in CLAVES_DESTINATARIO:
        v = datos.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()[:200]
    return None


def al_recibir_evento(c, evento: dict):
    """Se llama UNA vez por id de evento, dentro de la transacción de main.py."""
    tipo, datos = evento.get("tipo"), evento.get("datos")
    if tipo not in EVENTOS:
        log.info("evento ignorado", extra={"extra_json": {"tipo": tipo, "evento": evento.get("id")}})
        return
    if not isinstance(datos, dict) or not (dest := _destinatario(datos)):
        log.warning("evento sin destinatario", extra={"extra_json": {"tipo": tipo, "evento": evento.get("id")}})
        return
    prioridad, plantilla = EVENTOS[tipo]
    motivo = datos.get("motivo")
    if isinstance(motivo, str) and motivo in TEXTO_MOTIVO:
        plantilla = TEXTO_MOTIVO[motivo]
    canal = datos.get("canal") if isinstance(datos.get("canal"), str) and datos["canal"] in CANALES else "push"
    ref = next((datos[k] for k in CLAVES_REFERENCIA if datos.get(k)), "")
    texto = plantilla.format(id=str(ref)[:40])
    encolar(c, str(evento.get("origen") or "desconocido")[:200], dest, canal, texto, prioridad,
            origen_evento=str(evento["id"]))


# ───────────── estado de la cola, alerta y panel (R4)
def estado_cola(c) -> dict:
    ahora = time.time()
    with _foto(c):
        por_peso = dict(c.execute("SELECT peso, COUNT(*) FROM notificaciones WHERE estado='en_cola' GROUP BY peso"))
        vieja_alta = c.execute("SELECT MIN(creado) FROM notificaciones WHERE estado='en_cola' AND peso=2").fetchone()[0]
        vieja = c.execute("SELECT MIN(creado) FROM notificaciones WHERE estado='en_cola'").fetchone()[0]
        ultimo_min = c.execute("SELECT COUNT(*) FROM notificaciones WHERE estado='enviada' AND entregado>?",
                               (ahora - 60,)).fetchone()[0]
    en_cola = sum(por_peso.values())
    espera_alta = round(ahora - vieja_alta, 1) if vieja_alta else 0.0
    motivos = []
    if en_cola > UMBRAL_COLA:
        motivos.append(f"cola {en_cola} > {UMBRAL_COLA}")
    if espera_alta > UMBRAL_ESPERA_ALTA:
        motivos.append(f"aviso de prioridad alta esperando {espera_alta} s > {UMBRAL_ESPERA_ALTA} s")
    try:
        latido = round(ahora - os.path.getmtime(LATIDO), 1)
    except OSError:
        latido = None
    if en_cola and (latido is None or latido > 30):
        motivos.append("el trabajador no da señales de vida")
    return {"en_cola": en_cola, "en_cola_alta": por_peso.get(2, 0), "en_cola_normal": por_peso.get(1, 0),
            "en_cola_baja": por_peso.get(0, 0), "espera_max_s": round(ahora - vieja, 1) if vieja else 0.0,
            "espera_max_alta_s": espera_alta, "entregadas_ultimo_minuto": ultimo_min,
            "latido_trabajador_s": latido, "alerta": bool(motivos), "motivos": motivos}


@router.get("/metricas/cola")
def metricas_cola():
    with lectura() as c:
        return estado_cola(c) | {"eventos_pendientes": eventos.pendientes()}


@router.get("/panel", response_class=HTMLResponse)
def panel():
    return _PANEL.replace("{{SERVICIO}}", f"{config.SERVICIO} · {config.PAREJA}")


_PANEL = """<!doctype html><html lang="es"><meta charset="utf-8"><title>Panel {{SERVICIO}}</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>
 body{font:15px system-ui,sans-serif;background:#16181d;color:#e4e6ea;margin:24px}
 h1{font-size:20px;margin:0 0 4px} .sub{color:#9aa0aa;margin-bottom:18px}
 .rej{display:grid;grid-template-columns:repeat(auto-fill,minmax(170px,1fr));gap:12px}
 .t{background:#21242b;border-radius:10px;padding:12px 14px} .t b{display:block;font-size:26px;margin-top:4px}
 .t span{color:#9aa0aa;font-size:13px} .mal{background:#5a2323} .ok{color:#7fd492}
 #alerta{margin:14px 0;padding:10px 14px;border-radius:10px;display:none;background:#7a2a1a}
</style>
<h1>{{SERVICIO}}</h1><div class="sub">Se refresca cada 2 s · /metricas (de la réplica que responda) y /metricas/cola</div>
<div id="alerta"></div><div class="rej" id="rej"></div>
<script>
// Cada 2 s pide /metricas y /metricas/cola y pinta una casilla por cifra (roja si está mal)
function tile(n,v,mal){return `<div class="t ${mal?'mal':''}"><span>${n}</span><b>${v}</b></div>`}
async function tic(){
 try{
  const [m,q]=await Promise.all([fetch('/metricas').then(r=>r.json()),fetch('/metricas/cola').then(r=>r.json())]);
  document.getElementById('rej').innerHTML=
   tile('Peticiones (réplica)',m.peticiones)+tile('Errores 5xx',m.errores_5xx,m.errores_5xx>0)+
   tile('p50 / p99 ms',m.p50_ms+' / '+m.p99_ms,m.p99_ms>1000)+tile('En curso',m.en_curso)+
   tile('En cola',q.en_cola,q.en_cola>1000)+tile('Alta en cola',q.en_cola_alta)+
   tile('Espera máx. alta (s)',q.espera_max_alta_s,q.espera_max_alta_s>10)+
   tile('Entregadas último min',q.entregadas_ultimo_minuto)+
   tile('Latido trabajador (s)',q.latido_trabajador_s??'—',q.latido_trabajador_s==null||q.latido_trabajador_s>30)+
   tile('Eventos pendientes',q.eventos_pendientes);
  const a=document.getElementById('alerta');
  a.style.display=q.alerta?'block':'none'; a.textContent='ALERTA: '+q.motivos.join(' · ');
 }catch(e){document.getElementById('alerta').style.display='block';
  document.getElementById('alerta').textContent='Sin respuesta del servicio: '+e}
}
tic(); setInterval(tic,2000);
</script></html>"""
