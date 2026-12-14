"""Perfil olfativo de aromatexbusiness.com.mx → CRM (FEAT-2026-12-14).

El cuestionario del tema (assets/brand-scent-advisor.js) manda su JSON a la
URL de `data-lead-endpoint` como text/plain en modo no-cors, dos veces con el
mismo `lead_id`:
  - stage "lead":     datos de contacto (nombre, empresa, correo, whatsapp)
  - stage "complete": lo mismo + respuestas y resultado (arquetipo, aromas)

El CRM crea el lead una vez (Aromatex), le agrega el resultado al terminar y
reenvía cada envío a la Google Sheet que se usaba antes (decisión de Diego),
para que nadie pierda lo que ya usa.
"""
import json
import logging
import os

from extensions import db
from models import Lead, OrigenLead

log = logging.getLogger("perfil_olfativo")

MARCA = "Aromatex"
# Apps Script que recibía el cuestionario antes del CRM. Es público: está en
# el HTML de la página. Se puede cambiar o vaciar con la variable de entorno.
SHEET_URL_DEFAULT = ("https://script.google.com/macros/s/AKfycbzAq4b8xBzzQz1t-RlUzUv7IX4aDcG8D9"
                     "scvmAucqDIbvYF9qWWM5hScqiUt-MmzyBWmA/exec")
ENCABEZADO = "Perfil olfativo (Aromatex Business)."


def _enviar_http(cuerpo: bytes):
    import requests
    url = os.getenv("PERFIL_OLFATIVO_SHEET_URL", SHEET_URL_DEFAULT).strip()
    if url:
        requests.post(url, data=cuerpo, headers={"Content-Type": "text/plain;charset=utf-8"},
                      timeout=6)


def _reenviar_a_sheet(cuerpo: bytes):
    """Copia a la Google Sheet. Si falla, el lead del CRM no se ve afectado."""
    try:
        _enviar_http(cuerpo)
    except Exception as e:
        log.warning("perfil_olfativo: no se reenvió a la Sheet: %s", e)


def _lista(v):
    return ", ".join(str(x) for x in v) if isinstance(v, (list, tuple)) else str(v or "")


def _notas_resultado(p: dict) -> str:
    r, a = p.get("result") or {}, p.get("answers") or {}
    arq = r.get("brand_archetype") or {}
    lineas = ["Resultado del perfil olfativo:"]
    if arq:
        lineas.append(f"  Arquetipo: {arq.get('name') or arq.get('key') or ''}")
    if r.get("compatibility_percent") is not None:
        lineas.append(f"  Compatibilidad: {r['compatibility_percent']}%")
    if r.get("recommended_intensity"):
        lineas.append(f"  Intensidad recomendada: {r['recommended_intensity']}")
    for x in r.get("top_5_aromas") or []:
        lineas.append(f"  Aroma {x.get('rank', '')}: {x.get('name', '')}")
    if r.get("custom_fragrance_flag"):
        lineas.append("  Candidato a aroma exclusivo de marca")
    etiquetas = (("industry", "Industria"), ("feelings", "Qué quiere transmitir"),
                 ("personality", "Personalidad de marca"), ("mainGoal", "Objetivo principal"),
                 ("branches", "Sucursales"), ("currentlyUsesScent", "Ya usa aroma"))
    resp = [f"  {et}: {_lista(a.get(k))}" for k, et in etiquetas if a.get(k)]
    if resp:
        lineas += ["", "Respuestas:"] + resp
    return "\n".join(lineas)


def _origen_y_trafico(meta: dict):
    fuente = (meta.get("utm_source") or "").lower()
    google = "google" in fuente or "gclid=" in (meta.get("page_url") or "")
    trafico = [f"{k}: {meta[k]}" for k in ("utm_source", "utm_medium", "utm_campaign") if meta.get(k)]
    return (OrigenLead.GOOGLE_ADS if google else OrigenLead.WEB), trafico


def procesar(cuerpo: bytes):
    """Devuelve (respuesta, código). El navegador no la lee (no-cors)."""
    try:
        p = json.loads(cuerpo.decode("utf-8"))
        assert isinstance(p, dict)
    except Exception:
        return {"error": "JSON inválido"}, 400
    lead_id = str(p.get("lead_id") or "").strip()[:100]
    c = p.get("lead") or {}
    nombre = str(c.get("name") or "").strip()[:200]
    email = str(c.get("email") or "").strip().lower()[:200] or None
    tel = str(c.get("whatsapp") or "").strip()[:30]
    empresa = str(c.get("company") or "").strip()[:200] or None
    if not lead_id or not (nombre or email or tel):
        return {"error": "Faltan lead_id o datos de contacto"}, 400

    from blueprints.webhooks import _shopify_es_spam
    if email and _shopify_es_spam(email):
        return {"status": "ok"}, 200

    _reenviar_a_sheet(cuerpo)

    completo = p.get("stage") == "complete"
    lead = Lead.query.filter_by(web_lead_id=lead_id).first()
    if lead:
        if completo and "Resultado del perfil olfativo" not in (lead.notas or ""):
            lead.notas = ((lead.notas or "").rstrip() + "\n\n" + _notas_resultado(p)).strip()
            db.session.commit()
        return {"status": "ok"}, 200

    origen, trafico = _origen_y_trafico(p.get("meta") or {})
    notas = ENCABEZADO
    if completo:
        notas += "\n\n" + _notas_resultado(p)
    if trafico:
        notas += "\n\nTráfico: " + " · ".join(trafico)
    datos = {"telefono": tel or f"web-{lead_id[-10:]}", "nombre": nombre or (email or "").split("@")[0] or "Sin nombre",
             "email": email, "empresa_nombre": empresa, "origen": origen.value,
             "marca_interes": MARCA, "notas": notas}
    from asignacion import asignar_lead_comercial
    try:
        lead = asignar_lead_comercial(datos)
    except ValueError:
        lead = Lead(telefono=datos["telefono"], nombre=datos["nombre"], email=email,
                    empresa_nombre=empresa, origen=origen, marca_interes=MARCA, notas=notas)
        db.session.add(lead)
        log.warning("perfil_olfativo: lead %s sin asignar (nadie en turno)", lead_id)
    lead.marcas_interes = list({*(lead.marcas_interes or []), MARCA})
    lead.web_lead_id = lead_id
    db.session.commit()
    return {"status": "ok"}, 200
