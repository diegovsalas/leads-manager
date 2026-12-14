"""Leads de Google Ads: formulario dentro del anuncio (FEAT-2026-12-14).

Google manda cada lead por POST con `google_key` (la clave que generó el CRM
al conectar la campaña). Formato: developers.google.com/google-ads/webhook.
  - is_test=true  → "Enviar datos de prueba": se registra, no crea lead.
  - lead_id       → Google puede mandar el mismo lead más de una vez: se dedupe.
  - Respuesta     → 200 con {} si se aceptó; 4xx si no (Google no reintenta).
"""
import hashlib
import hmac
import logging
import secrets
from datetime import datetime, timezone

from extensions import db
from models import GoogleAdsConexion, Lead, OrigenLead

log = logging.getLogger("google_ads_leads")

# column_id de Google → campo del lead. Lo demás va a notas.
_NOMBRE = ("FULL_NAME",)
_TELEFONOS = ("PHONE_NUMBER", "WORK_PHONE", "PHONE_NUMBER_VERIFIED")
_CORREOS = ("EMAIL", "WORK_EMAIL")
_EMPRESA = ("COMPANY_NAME",)
_ESTADO = ("REGION",)
_INTERNOS = set(_NOMBRE + _TELEFONOS + _CORREOS + _EMPRESA + ("FIRST_NAME", "LAST_NAME"))


def hash_clave(clave: str) -> str:
    return hashlib.sha256((clave or "").encode("utf-8")).hexdigest()


def nueva_clave() -> str:
    return secrets.token_urlsafe(32)


def conexion_por_clave(clave):
    """La conexión activa cuya clave coincide, o None. Comparación de tiempo constante."""
    if not clave:
        return None
    buscado = hash_clave(clave)
    for c in GoogleAdsConexion.query.filter_by(activa=True).all():
        if hmac.compare_digest(c.clave_hash, buscado):
            return c
    return None


def _campos(payload):
    out, extras = {}, []
    for item in payload.get("user_column_data") or []:
        cid = str(item.get("column_id") or "").upper()
        val = str(item.get("string_value") or "").strip()
        if not val:
            continue
        out.setdefault(cid, val)
        if cid not in _INTERNOS:
            extras.append(f"{(item.get('column_name') or cid).strip()}: {val}")
    return out, extras


def _primero(campos, claves):
    return next((campos[k] for k in claves if campos.get(k)), "")


def procesar(payload: dict):
    """Devuelve (cuerpo, código) para responderle a Google."""
    con = conexion_por_clave(payload.get("google_key"))
    if not con:
        return {"error": "google_key inválida o conexión desactivada"}, 403
    ahora = datetime.now(timezone.utc)
    if payload.get("is_test"):
        con.ultima_prueba_at = ahora
        db.session.commit()
        return {}, 200

    lead_id = str(payload.get("lead_id") or "").strip()[:100]
    if not lead_id:
        return {"error": "falta lead_id"}, 400
    if Lead.query.filter_by(google_lead_id=lead_id).first():
        return {}, 200                                   # ya lo teníamos

    campos, extras = _campos(payload)
    nombre = _primero(campos, _NOMBRE) or " ".join(
        x for x in (campos.get("FIRST_NAME"), campos.get("LAST_NAME")) if x) or "Sin nombre"
    telefono = _primero(campos, _TELEFONOS)[:30] or f"google-{lead_id[-10:]}"
    email = _primero(campos, _CORREOS).lower() or None
    campana = str(payload.get("campaign_id") or "")[:40] or None
    notas = " | ".join([f"Google Ads · {con.nombre}"] + extras)

    datos = {
        "telefono": telefono, "nombre": nombre[:200], "email": email,
        "origen": OrigenLead.GOOGLE_ADS.value, "marca_interes": con.marca,
        "empresa_nombre": _primero(campos, _EMPRESA)[:200] or None,
        "estado_cliente": _primero(campos, _ESTADO)[:100] or None,
        "notas": notas,
    }
    from asignacion import asignar_lead_comercial
    try:
        lead = asignar_lead_comercial(datos)
    except ValueError:                                   # nadie en turno: sin asignar
        lead = Lead(telefono=telefono, nombre=datos["nombre"], email=email,
                    origen=OrigenLead.GOOGLE_ADS, marca_interes=con.marca,
                    marcas_interes=[con.marca], empresa_nombre=datos["empresa_nombre"],
                    estado_cliente=datos["estado_cliente"], notas=notas)
        db.session.add(lead)
        log.warning("google_ads: lead %s creado sin asignar (nadie en turno)", lead_id)
    lead.marcas_interes = list({*(lead.marcas_interes or []), con.marca})
    lead.google_lead_id = lead_id
    lead.google_campaign_id = campana
    con.leads_recibidos = (con.leads_recibidos or 0) + 1
    con.ultimo_lead_at = ahora
    db.session.commit()
    try:
        from extensions import socketio
        socketio.emit("nuevo_lead", lead.to_dict())
    except Exception:
        pass
    return {}, 200
