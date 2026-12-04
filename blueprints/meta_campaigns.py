"""
CRUD admin para el registry de campañas Meta Ads.

Rutas bajo /api/meta-campaigns. Solo lectura sin auth especial (cualquier
sesión); writes requieren rol Super Admin.
"""
from datetime import datetime, timezone
from flask import Blueprint, request, jsonify, session
from sqlalchemy import func

from extensions import db
from models import MetaCampaign, Lead
import meta_campaign_registry

meta_campaigns_bp = Blueprint("meta_campaigns", __name__)

# FEAT-2026-09-09: guardia real. Campanas y presupuesto de Meta Ads.
# El menu ocultaba el enlace con display:none, pero el endpoint
# respondia 200 a cualquiera con sesion iniciada. Va como
# before_request para que una ruta nueva nazca protegida.
from blueprints.auth import guardia_admin  # noqa: E402
meta_campaigns_bp.before_request(guardia_admin)


def _is_admin():
    return (session.get("user_rol", "") or "").lower().replace(" ", "_") == "super_admin"


# ── Listar ──────────────────────────────────────────────────────────


@meta_campaigns_bp.route("", methods=["GET"])
@meta_campaigns_bp.route("/", methods=["GET"])
def list_campaigns():
    """Lista campañas + conteo de leads matcheados (todos los Lead con ese campaign_id)."""
    rows = MetaCampaign.query.order_by(MetaCampaign.activa.desc(), MetaCampaign.nombre.asc()).all()
    # Leads count por campaign_id (un único query agrupada para evitar N+1)
    leads_rows = (
        db.session.query(Lead.meta_campaign, func.count(Lead.id))
        .filter(Lead.meta_campaign.isnot(None))
        .group_by(Lead.meta_campaign)
        .all()
    )
    leads_map = {cid: cnt for cid, cnt in leads_rows}
    out = []
    for r in rows:
        d = r.to_dict()
        d["leads_count"] = int(leads_map.get(r.campaign_id, 0))
        out.append(d)
    return jsonify({
        "campaigns": out,
        "presets": meta_campaign_registry.ZONA_PRESETS,
    })


# ── Crear ───────────────────────────────────────────────────────────


@meta_campaigns_bp.route("", methods=["POST"])
@meta_campaigns_bp.route("/", methods=["POST"])
def create_campaign():
    if not _is_admin():
        return jsonify({"error": "Solo Super Admin puede modificar el registry"}), 403
    data = request.get_json() or {}
    cid = (data.get("campaign_id") or "").strip()
    nombre = (data.get("nombre") or "").strip()
    marca = (data.get("marca") or "").strip()
    unidad = (data.get("unidad") or "").strip()
    if not cid or not nombre or not marca or not unidad:
        return jsonify({"error": "campaign_id, nombre, marca y unidad son requeridos"}), 400
    if MetaCampaign.query.get(cid):
        return jsonify({"error": f"Ya existe una campaña con campaign_id={cid}"}), 409

    row = MetaCampaign(
        campaign_id=cid,
        nombre=nombre,
        marca=marca,
        unidad=unidad,
        estado_default=(data.get("estado_default") or None) or None,
        zonas=list(data.get("zonas") or []),
        activa=bool(data.get("activa", True)),
    )
    try:
        db.session.add(row)
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        return jsonify({"error": str(e)}), 500

    meta_campaign_registry.invalidate()
    return jsonify(row.to_dict()), 201


# ── Editar ──────────────────────────────────────────────────────────


@meta_campaigns_bp.route("/<campaign_id>", methods=["PUT"])
def update_campaign(campaign_id):
    if not _is_admin():
        return jsonify({"error": "Solo Super Admin puede modificar el registry"}), 403
    row = MetaCampaign.query.get(campaign_id)
    if not row:
        return jsonify({"error": "Campaña no encontrada"}), 404
    data = request.get_json() or {}

    if "nombre" in data and data["nombre"]:         row.nombre = data["nombre"].strip()
    if "marca" in data and data["marca"]:           row.marca = data["marca"].strip()
    if "unidad" in data and data["unidad"]:         row.unidad = data["unidad"].strip()
    if "estado_default" in data:                    row.estado_default = (data["estado_default"] or None) or None
    if "zonas" in data and isinstance(data["zonas"], list): row.zonas = list(data["zonas"])
    if "activa" in data:                            row.activa = bool(data["activa"])

    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        return jsonify({"error": str(e)}), 500

    meta_campaign_registry.invalidate()
    return jsonify(row.to_dict())


# ── Borrar ──────────────────────────────────────────────────────────


@meta_campaigns_bp.route("/<campaign_id>", methods=["DELETE"])
def delete_campaign(campaign_id):
    if not _is_admin():
        return jsonify({"error": "Solo Super Admin puede modificar el registry"}), 403
    row = MetaCampaign.query.get(campaign_id)
    if not row:
        return jsonify({"error": "Campaña no encontrada"}), 404
    try:
        db.session.delete(row)
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        return jsonify({"error": str(e)}), 500

    meta_campaign_registry.invalidate()
    return jsonify({"ok": True, "campaign_id": campaign_id})


# ── Detección de campañas no registradas (utilidad) ────────────────


@meta_campaigns_bp.route("/unregistered", methods=["GET"])
def list_unregistered():
    """Lista campaign_ids que aparecen en leads pero NO están en el registry.
    Útil para que el admin sepa qué campañas nuevas necesitan darse de alta."""
    registered = {r.campaign_id for r in MetaCampaign.query.all()}
    rows = (
        db.session.query(
            Lead.meta_campaign,
            func.count(Lead.id),
            func.max(Lead.fecha_creacion),
        )
        .filter(Lead.meta_campaign.isnot(None))
        .group_by(Lead.meta_campaign)
        .all()
    )
    out = []
    for cid, cnt, last in rows:
        if cid in registered:
            continue
        out.append({
            "campaign_id": cid,
            "leads_count": int(cnt),
            "ultimo_lead": last.isoformat() if last else None,
        })
    out.sort(key=lambda x: x["leads_count"], reverse=True)
    return jsonify({"unregistered": out})


# ── Formularios de Meta → unidad (FIX-2026-12-04) ───────────────────
#
# Meta no manda el ID de campaña en los leads; el formulario sí. Cada
# formulario se registra con su unidad y los leads toman la unidad de ahí.

@meta_campaigns_bp.route("/formularios", methods=["GET"])
def list_formularios():
    """Formularios que han traído leads, con su unidad y cuántos leads siguen sin unidad."""
    from models import MetaFormulario
    registrados = {r.form_id: r.marca for r in MetaFormulario.query.all()}
    sin_un = func.coalesce(Lead.marca_interes, "") == ""
    filas = (db.session.query(Lead.meta_form_id, func.count(Lead.id),
                              func.count(Lead.id).filter(sin_un),
                              func.max(Lead.fecha_creacion))
             .filter(Lead.meta_form_id.isnot(None))
             .group_by(Lead.meta_form_id).all())
    out = [{"form_id": fid, "marca": registrados.get(fid), "leads": int(n),
            "sin_unidad": int(s), "ultimo_lead": u.isoformat() if u else None}
           for fid, n, s, u in filas]
    vistos = {o["form_id"] for o in out}
    out += [{"form_id": fid, "marca": m, "leads": 0, "sin_unidad": 0, "ultimo_lead": None}
            for fid, m in registrados.items() if fid not in vistos]
    out.sort(key=lambda x: (x["marca"] is not None, -x["sin_unidad"], -x["leads"]))
    return jsonify({"formularios": out})


@meta_campaigns_bp.route("/formularios/<form_id>", methods=["PUT"])
def asignar_formulario(form_id):
    """Registra la unidad de un formulario y se la pone a sus leads sin unidad.
    No cambia vendedor (decisión de Diego: los viejos los reparte el gerente)."""
    from models import MetaFormulario
    from un_filter import normalizar_un
    from actividad import log_actividad
    marca = normalizar_un((request.get_json() or {}).get("marca"))
    if not marca or marca == "Nexo":
        return jsonify({"error": "Unidad inválida"}), 400
    form_id = str(form_id).strip()[:40]
    fila = db.session.get(MetaFormulario, form_id)
    antes = fila.marca if fila else None
    if fila:
        fila.marca = marca
    else:
        db.session.add(MetaFormulario(form_id=form_id, marca=marca))
    n = (Lead.query
         .filter(Lead.meta_form_id == form_id, func.coalesce(Lead.marca_interes, "") == "")
         .update({Lead.marca_interes: marca, Lead.marcas_interes: [marca]},
                 synchronize_session=False))
    db.session.commit()
    log_actividad("editar", "meta_formulario", None,
                  f"Formulario Meta {form_id}: {antes or 'sin unidad'} → {marca}; "
                  f"{n} leads sin unidad pasaron a {marca}")
    return jsonify({"form_id": form_id, "marca": marca, "actualizados": n})
