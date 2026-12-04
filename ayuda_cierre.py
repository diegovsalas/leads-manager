"""Ayúdame a cerrar (FEAT-2026-12-04).

La IA lee el historial de un lead y propone el siguiente paso con un mensaje
listo para que el VENDEDOR lo copie y lo mande. Nunca guarda ni envía nada.

Solo entra lo que la persona que aprieta el botón podría ver: los correos de
vendedores respetan `correos_visibles_para_user_id` (mismo filtro que la
pantalla de correos).
"""
import json
import logging
import os
from datetime import datetime, timezone

from sqlalchemy import or_

from extensions import db
from models import (ActividadLog, Cotizacion, LeadContacto, MensajeWhatsapp,
                    SalesEmail)
from seguimiento_fechas import hoy_mx

log = logging.getLogger("ayuda_cierre")

MODELO = os.getenv("AYUDA_CIERRE_MODEL", "claude-sonnet-5-5")
# Precio por millón de tokens (entrada, salida) para api_costs. Sonnet 5.5.
PRECIO_MTOK = (2.0, 10.0)
MAX_TEXTO = 500
TIMEOUT_S = 40

CAMPOS = ("situacion", "riesgo", "siguiente_paso", "fecha_sugerida", "canal", "mensaje")
ESQUEMA = {
    "type": "object",
    "properties": {
        "situacion": {"type": "string", "description": "En qué punto va el lead, 1-2 frases."},
        "riesgo": {"type": "string", "description": "Qué puede hacer que se pierda."},
        "siguiente_paso": {"type": "string", "description": "Acción concreta y corta."},
        "fecha_sugerida": {"type": "string", "description": "YYYY-MM-DD, de hoy en adelante."},
        "canal": {"type": "string", "enum": ["whatsapp", "correo", "llamada"]},
        "mensaje": {"type": "string",
                    "description": "Mensaje listo para que el vendedor lo envíe; guion breve si es llamada."},
    },
    "required": list(CAMPOS),
    "additionalProperties": False,
}

SISTEMA = """Eres asesor comercial de Grupo Avantex (unidades Aromatex, Pestex, Weldex y Café Origen). \
Ayudas a un vendedor a avanzar un lead hacia el cierre.

Recibes en JSON el historial del lead: datos, notas, contactos que el vendedor registró, \
mensajes de WhatsApp, cotizaciones, correos y movimientos de etapa.

Responde en español de México, breve y concreto:
- situacion: en qué punto real va el lead según la evidencia.
- riesgo: lo que puede hacer que se pierda (silencio, objeción de precio, competencia, falta de decisor...).
- siguiente_paso: una sola acción concreta que el vendedor puede hacer.
- fecha_sugerida: cuándo hacerla, desde la fecha de hoy que se te indica.
- canal y mensaje: el mensaje listo para copiar, en tono profesional y cercano. \
Si el canal es llamada, el mensaje es un guion corto.

No inventes precios, descuentos, fechas acordadas ni datos que no estén en el historial. \
Si falta información, dilo en situacion y propone obtenerla. \
El vendedor revisa y envía el mensaje él mismo."""


class AyudaError(Exception):
    """La IA no pudo dar una propuesta válida."""


def _cliente():
    import anthropic
    return anthropic.Anthropic(timeout=TIMEOUT_S, max_retries=1)


def _corta(texto, n=MAX_TEXTO):
    texto = (texto or "").strip()
    return texto if len(texto) <= n else texto[:n] + "…"


def _iso(dt):
    return dt.isoformat() if dt else None


def armar_contexto(lead) -> dict:
    """Todo lo que la IA necesita de ESTE lead. Usa la sesión actual para
    filtrar los correos que la persona puede ver."""
    movimientos = (ActividadLog.query
                   .filter(ActividadLog.entidad == "lead", ActividadLog.entidad_id == lead.id,
                           ActividadLog.accion == "mover")
                   .order_by(ActividadLog.fecha.asc()).all())
    desde = movimientos[-1].fecha if movimientos else lead.fecha_creacion
    dias_en_etapa = (datetime.now(timezone.utc) - desde).days if desde else None

    contactos = (LeadContacto.query.filter_by(lead_id=lead.id)
                 .order_by(LeadContacto.fecha.desc()).limit(15).all())
    whatsapp = (MensajeWhatsapp.query.filter_by(lead_id=lead.id)
                .order_by(MensajeWhatsapp.timestamp.desc()).limit(30).all())
    cotizaciones = (Cotizacion.query.filter_by(lead_id=lead.id)
                    .order_by(Cotizacion.fecha.desc()).limit(5).all())

    correos = []
    if lead.email:
        # Misma regla completa que la pantalla de correos: solo admins, solo
        # las direcciones habilitadas (hoy ninguna) y solo vendedores visibles.
        from blueprints.auth import is_admin_role
        from blueprints.sales_emails import _direcciones_visibles, _vendedor_ids_visibles
        direcciones = _direcciones_visibles() if is_admin_role() else []
        visibles = _vendedor_ids_visibles() if direcciones else []
        email = lead.email.strip().lower()
        if visibles:
            filas = (SalesEmail.query
                     .filter(SalesEmail.vendedor_id.in_(visibles),
                             SalesEmail.direccion.in_(direcciones),
                             or_(db.func.lower(SalesEmail.from_email) == email,
                                 SalesEmail.to_emails.any(email)))
                     .order_by(SalesEmail.sent_at.desc()).limit(10).all())
            correos = [{"fecha": _iso(c.sent_at), "direccion": c.direccion,
                        "asunto": c.subject, "texto": _corta(c.snippet)} for c in filas]

    return {
        "hoy": hoy_mx().isoformat(),
        "lead": {
            "nombre": lead.nombre,
            "empresa": lead.empresa_nombre,
            "unidad": lead.marca_interes,
            "unidades": list(lead.marcas_interes or []),
            "etapa": lead.etapa_pipeline.value if lead.etapa_pipeline else None,
            "dias_en_etapa": dias_en_etapa,
            "valor_estimado": float(lead.valor_estimado) if lead.valor_estimado else None,
            "sucursales": lead.num_sucursales,
            "industria": lead.tipo_industria,
            "notas": _corta(lead.notas, 1500),
            "proximo_paso": lead.proximo_paso,
            "proximo_contacto": _iso(lead.proximo_contacto),
            "ultimo_contacto": _iso(lead.fecha_ultimo_contacto),
        },
        "contactos": [{"fecha": _iso(c.fecha), "canal": c.canal, "resumen": _corta(c.resumen),
                       "proximo_paso": c.proximo_paso} for c in contactos],
        "whatsapp": [{"fecha": _iso(m.timestamp),
                      "de": m.direccion.value if hasattr(m.direccion, "value") else m.direccion,
                      "texto": _corta(m.contenido)} for m in reversed(whatsapp)],
        "cotizaciones": [{"folio": c.folio, "fecha": _iso(c.fecha),
                          "total": float(c.total) if c.total else None,
                          "enviada": bool(c.enviada_whatsapp or c.enviada_correo)}
                         for c in cotizaciones],
        "correos": correos,
        "movimientos": [{"fecha": _iso(m.fecha), "detalle": _corta(m.detalle, 200)}
                        for m in movimientos[-10:]],
    }


def pedir_ayuda(contexto: dict, unidad=None, user_id=None) -> dict:
    """Pide la propuesta a Claude. Lanza AyudaError si no hay una válida."""
    try:
        resp = _cliente().messages.create(
            model=MODELO,
            max_tokens=8000,
            system=SISTEMA,
            output_config={"effort": "medium",
                           "format": {"type": "json_schema", "schema": ESQUEMA}},
            messages=[{"role": "user",
                       "content": json.dumps(contexto, ensure_ascii=False, default=str)}],
        )
    except Exception as e:  # red, tiempo, API: al vendedor le basta "intenta de nuevo"
        log.warning("ayuda_cierre: falló la llamada: %s", e)
        raise AyudaError("no hubo respuesta") from e

    usage = getattr(resp, "usage", None)
    if usage:
        try:
            from api_costs import track_cost
            tin, tout = usage.input_tokens or 0, usage.output_tokens or 0
            track_cost(service="claude_api", action="ayuda_cierre",
                       unit=(unidad or "").lower() or None, user_id=user_id,
                       tokens_input=tin, tokens_output=tout,
                       cost_usd=(tin * PRECIO_MTOK[0] + tout * PRECIO_MTOK[1]) / 1_000_000,
                       metadata={"model": MODELO})
        except Exception as e:
            log.warning("ayuda_cierre: no se registró el costo: %s", e)

    if resp.stop_reason == "refusal":
        raise AyudaError("la IA no pudo procesar este lead")
    texto = next((b.text for b in resp.content if getattr(b, "type", None) == "text"), None)
    try:
        datos = json.loads(texto) if texto else None
    except ValueError:
        datos = None
    if not isinstance(datos, dict) or any(not str(datos.get(k) or "").strip() for k in CAMPOS):
        raise AyudaError("la respuesta llegó incompleta")
    return {k: datos[k] for k in CAMPOS}
