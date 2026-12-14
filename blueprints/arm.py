# blueprints/arm.py
"""
ARM: Agent Relationship Management.  FEAT-2026-11-19

El CRM gira alrededor del lead; el ARM gira alrededor de quién lo trabaja.
Toda relación con un cliente tiene un agente al frente, y hay tres tipos:

  · Agentes de IA: chatbot de WhatsApp, SDR prospector, SDR directivo y
    director SCIP. Trabajan solos y le pasan resultados a los humanos.
  · Vendedores: clientes nuevos. Su cartera son leads y oportunidades.
  · KAMs: cartera actual. Su cartera son las cuentas de CS.

Primera versión de solo lectura y sin tablas nuevas: todo sale de lo que
ya existe, así que no hay migración que correr en producción.
"""
from datetime import date, datetime, timedelta, timezone
from uuid import UUID

from flask import Blueprint, render_template, session, abort, request
from sqlalchemy import func

from extensions import db
from models import (
    Usuario, UserCRM, RolComercial, RolCRM, Lead, EtapaPipeline,
    Oportunidad, EtapaOportunidad, CSAccount, CSTask, CSOpportunity,
    ChatbotConversation, SdrResult, SdrDirEngineRun, ScipDirectorRecommendation,
    ApiCost,
)
from blueprints.auth import is_reportes_role

arm_bp = Blueprint("arm", __name__, template_folder="../templates")

VENTANA_DIAS = 30
DIAS_SIN_TOCAR = 7
CERRADAS = (EtapaPipeline.CIERRE_GANADO, EtapaPipeline.CIERRE_PERDIDO)
OPPO_CERRADAS = (EtapaOportunidad.CIERRE_GANADO, EtapaOportunidad.CIERRE_PERDIDO)
ROLES_VENTA = (RolComercial.GERENTE_VENTAS, RolComercial.LIDER_COMERCIAL,
               RolComercial.ASESOR_COMERCIAL, RolComercial.SDR)


@arm_bp.before_request
def _guardia():
    # Ve el desempeño de todo el equipo: misma puerta que los reportes.
    if not is_reportes_role():
        abort(403)


def _ahora():
    return datetime.now(timezone.utc)


def _ctx():
    return {"user_nombre": session.get("user_nombre", ""),
            "user_rol": session.get("user_rol", "")}


def _f(x):
    return float(x or 0)


def _costo(filtro, desde):
    q = db.session.query(func.coalesce(func.sum(ApiCost.cost_usd), 0)).filter(
        ApiCost.created_at >= desde, filtro)
    return _f(q.scalar())


# ── Agentes de IA ────────────────────────────────────────────────

def _agentes_ia(desde):
    """Una tarjeta por agente: qué hizo en la ventana, qué le pasó a humanos
    y cuánto costó. Si la tabla no existe en esta instalación, la tarjeta
    sale vacía en lugar de tirar la página."""
    agentes = []

    def seguro(fn, default):
        try:
            return fn()
        except Exception:
            db.session.rollback()
            return default

    # Chatbot de WhatsApp
    def chatbot():
        base = ChatbotConversation.query.filter(ChatbotConversation.created_at >= desde)
        total = base.count()
        calificadas = base.filter(ChatbotConversation.outcome.in_(("cerrador", "asesor"))).count()
        traspasos = base.filter(ChatbotConversation.assigned_to.isnot(None)).count()
        ultima = db.session.query(func.max(ChatbotConversation.updated_at)).scalar()
        return {
            "clave": "chatbot", "nombre": "Chatbot de WhatsApp",
            "rol": "Califica conversaciones entrantes y las pasa al asesor",
            "metricas": [("Conversaciones", total), ("Calificadas", calificadas),
                         ("Traspasadas a humano", traspasos)],
            "conversion": (traspasos / total) if total else None,
            "ultima": ultima,
            "costo": _costo(ApiCost.action.like("chatbot%"), desde),
        }

    # SDR prospector (Google Places)
    def sdr():
        base = SdrResult.query.filter(SdrResult.created_at >= desde)
        total = base.count()
        asignados = base.filter(SdrResult.status == "asignado").count()
        descartados = base.filter(SdrResult.status == "descartado").count()
        ultima = db.session.query(func.max(SdrResult.created_at)).scalar()
        return {
            "clave": "sdr", "nombre": "SDR prospector",
            "rol": "Encuentra negocios en Maps y redes y los reparte a vendedores",
            "metricas": [("Prospectos encontrados", total), ("Asignados", asignados),
                         ("Descartados", descartados)],
            "conversion": (asignados / total) if total else None,
            "ultima": ultima,
            "costo": _costo(ApiCost.service == "google_places_api", desde),
        }

    # SDR directivo (Apollo / Lusha / Lemlist)
    def sdr_dir():
        base = SdrDirEngineRun.query.filter(SdrDirEngineRun.started_at >= desde)
        corridas = base.count()
        procesadas = _f(db.session.query(func.sum(SdrDirEngineRun.companies_processed))
                        .filter(SdrDirEngineRun.started_at >= desde).scalar())
        contactos = _f(db.session.query(func.sum(SdrDirEngineRun.contacts_pushed_to_lemlist))
                       .filter(SdrDirEngineRun.started_at >= desde).scalar())
        costo = _f(db.session.query(func.sum(SdrDirEngineRun.total_cost_usd))
                   .filter(SdrDirEngineRun.started_at >= desde).scalar())
        ultimo = SdrDirEngineRun.query.order_by(SdrDirEngineRun.started_at.desc()).first()
        return {
            "clave": "sdr_directivo", "nombre": "SDR directivo",
            "rol": "Busca directivos en empresas objetivo y arma secuencias de correo",
            "metricas": [("Corridas", corridas), ("Empresas procesadas", int(procesadas)),
                         ("Contactos a secuencia", int(contactos))],
            "conversion": (contactos / procesadas) if procesadas else None,
            "ultima": ultimo.started_at if ultimo else None,
            "estado": (ultimo.status if ultimo else None),
            "costo": costo,
        }

    # Director SCIP (campañas)
    def scip():
        base = ScipDirectorRecommendation.query.filter(ScipDirectorRecommendation.created_at >= desde)
        total = base.count()
        pendientes = base.filter(ScipDirectorRecommendation.status == "pending").count()
        ejecutadas = base.filter(ScipDirectorRecommendation.executed_at.isnot(None)).count()
        ultima = db.session.query(func.max(ScipDirectorRecommendation.executed_at)).scalar()
        return {
            "clave": "scip", "nombre": "Director SCIP",
            "rol": "Recomienda escalar, pausar o duplicar campañas de pauta",
            "metricas": [("Recomendaciones", total), ("Pendientes de decidir", pendientes),
                         ("Ejecutadas", ejecutadas)],
            "conversion": (ejecutadas / total) if total else None,
            "ultima": ultima,
            "costo": _costo(ApiCost.action.like("scip%"), desde),
        }

    for clave, nombre, fn in (("chatbot", "Chatbot de WhatsApp", chatbot),
                              ("sdr", "SDR prospector", sdr),
                              ("sdr_directivo", "SDR directivo", sdr_dir),
                              ("scip", "Director SCIP", scip)):
        agentes.append(seguro(fn, {"clave": clave, "nombre": nombre, "rol": "",
                                   "metricas": [], "conversion": None,
                                   "ultima": None, "costo": 0, "error": True}))
    for a in agentes:
        a["activo"] = bool(a.get("ultima") and a["ultima"] >= desde)
    return agentes


# ── Vendedores (clientes nuevos) ─────────────────────────────────

def _vendedores(desde, un=None):
    ahora = _ahora()
    limite_toque = ahora - timedelta(days=DIAS_SIN_TOCAR)
    vendedores = (Usuario.query.filter(Usuario.rol_comercial.in_(ROLES_VENTA))
                  .order_by(Usuario.nombre).all())
    if not vendedores:
        return []
    ids = [v.id for v in vendedores]
    abierto = ~Lead.etapa_pipeline.in_(CERRADAS)

    def por_usuario(*filtros, col=None):
        sel = col if col is not None else func.count(Lead.id)
        rows = (db.session.query(Lead.usuario_asignado_id, sel)
                .filter(Lead.usuario_asignado_id.in_(ids), *filtros)
                .group_by(Lead.usuario_asignado_id).all())
        return {r[0]: r[1] for r in rows}

    abiertos = por_usuario(abierto)
    valor = por_usuario(abierto, col=func.coalesce(func.sum(Lead.valor_estimado), 0))
    nuevos = por_usuario(Lead.fecha_creacion >= desde)
    ganados = por_usuario(Lead.etapa_pipeline == EtapaPipeline.CIERRE_GANADO,
                          Lead.fecha_cierre >= desde)
    perdidos = por_usuario(Lead.etapa_pipeline == EtapaPipeline.CIERRE_PERDIDO,
                           Lead.fecha_cierre >= desde)
    sin_tocar = por_usuario(abierto, Lead.fecha_ultimo_contacto < limite_toque)
    vencidos = por_usuario(abierto, Lead.proximo_contacto < ahora)
    oppos = dict(db.session.query(Oportunidad.propietario_id, func.count(Oportunidad.id))
                 .filter(Oportunidad.propietario_id.in_(ids),
                         ~Oportunidad.etapa.in_(OPPO_CERRADAS))
                 .group_by(Oportunidad.propietario_id).all())

    filas = []
    for v in vendedores:
        g, p = ganados.get(v.id, 0), perdidos.get(v.id, 0)
        a = abiertos.get(v.id, 0)
        fila = {
            "id": str(v.id), "nombre": v.nombre,
            "rol": v.rol_comercial.value, "en_turno": v.en_turno,
            "marcas": v.especialidad_marca or [],
            "abiertos": a, "valor": _f(valor.get(v.id)),
            "nuevos": nuevos.get(v.id, 0), "ganados": g, "perdidos": p,
            "tasa_cierre": (g / (g + p)) if (g + p) else None,
            "sin_tocar": sin_tocar.get(v.id, 0), "vencidos": vencidos.get(v.id, 0),
            "oppos": oppos.get(v.id, 0),
        }
        fila["alerta"] = _alerta_vendedor(fila)
        if a or fila["nuevos"] or g or p or v.en_turno:
            filas.append(fila)
    filas.sort(key=lambda f: (-(f["sin_tocar"] + f["vencidos"]), -f["abiertos"]))
    return filas


def _alerta_vendedor(f):
    if f["abiertos"] and f["sin_tocar"] / f["abiertos"] >= 0.5:
        return "Más de la mitad de su cartera lleva una semana sin contacto"
    if f["vencidos"] >= 10:
        return f"{f['vencidos']} seguimientos vencidos"
    if f["en_turno"] and not f["abiertos"]:
        return "En turno pero sin leads abiertos"
    return None


# ── KAMs (cartera actual) ────────────────────────────────────────

def _kams():
    from cs_health_score import calcular_health_scores_batch
    kams = (UserCRM.query.filter(UserCRM.activo.is_(True))
            .filter(db.or_(UserCRM.rol == RolCRM.KAM,
                           UserCRM.id.in_(db.session.query(CSAccount.kam_id)
                                          .filter(CSAccount.kam_id.isnot(None)))))
            .order_by(UserCRM.nombre).all())
    if not kams:
        return []
    cuentas = CSAccount.query.filter(CSAccount.kam_id.in_([k.id for k in kams])).all()
    try:
        salud = calcular_health_scores_batch(cuentas) if cuentas else {}
    except Exception:
        db.session.rollback()
        salud = {}
    hoy = date.today()
    tareas = dict(db.session.query(CSAccount.kam_id, func.count(CSTask.id))
                  .join(CSTask, CSTask.account_id == CSAccount.id)
                  .filter(CSTask.completada.is_(False))
                  .group_by(CSAccount.kam_id).all())
    tareas_vencidas = dict(db.session.query(CSAccount.kam_id, func.count(CSTask.id))
                           .join(CSTask, CSTask.account_id == CSAccount.id)
                           .filter(CSTask.completada.is_(False), CSTask.fecha_limite < hoy)
                           .group_by(CSAccount.kam_id).all())
    upsell = dict(db.session.query(CSOpportunity.kam_id,
                                   func.coalesce(func.sum(CSOpportunity.valor_estimado), 0))
                  .filter(CSOpportunity.etapa.notin_(("ganada", "perdida")))
                  .group_by(CSOpportunity.kam_id).all())

    por_kam = {}
    for c in cuentas:
        por_kam.setdefault(c.kam_id, []).append(c)

    filas = []
    for k in kams:
        cs = por_kam.get(k.id, [])
        scores = [salud.get(str(c.id), {}) for c in cs]
        con_score = [s["score"] for s in scores if s.get("score") is not None]
        renov = [c for c in cs if c.fecha_renovacion and 0 <= (c.fecha_renovacion - hoy).days <= 60]
        fila = {
            "id": str(k.id), "nombre": k.nombre,
            "cuentas": len(cs), "mrr": sum(_f(c.mrr) for c in cs),
            "salud": (sum(con_score) / len(con_score)) if con_score else None,
            "en_riesgo": sum(1 for s in scores if s.get("categoria") == "Riesgo"),
            "renovaciones": len(renov),
            "tareas": tareas.get(k.id, 0), "tareas_vencidas": tareas_vencidas.get(k.id, 0),
            "upsell": _f(upsell.get(k.id)),
        }
        fila["alerta"] = ("Cuentas en riesgo con renovación próxima"
                          if fila["en_riesgo"] and fila["renovaciones"] else
                          f"{fila['tareas_vencidas']} tareas vencidas" if fila["tareas_vencidas"] >= 5
                          else None)
        filas.append(fila)
    filas.sort(key=lambda f: (-f["en_riesgo"], -f["mrr"]))
    return filas


# ── Rutas ────────────────────────────────────────────────────────

@arm_bp.route("/")
def index():
    dias = request.args.get("dias", type=int) or VENTANA_DIAS
    dias = max(7, min(dias, 180))
    desde = _ahora() - timedelta(days=dias)
    ia = _agentes_ia(desde)
    vendedores = _vendedores(desde)
    kams = _kams()
    resumen = {
        "agentes": len(ia) + len(vendedores) + len(kams),
        "ia_activos": sum(1 for a in ia if a["activo"]),
        "costo_ia": sum(a["costo"] for a in ia),
        "pipe": sum(v["valor"] for v in vendedores),
        "mrr": sum(k["mrr"] for k in kams),
        "alertas": sum(1 for x in vendedores + kams if x["alerta"]),
    }
    return render_template("arm/index.html", ia=ia, vendedores=vendedores, kams=kams,
                           resumen=resumen, dias=dias, **_ctx())


@arm_bp.route("/vendedor/<uuid:uid>")
def vendedor(uid: UUID):
    v = db.session.get(Usuario, uid) or abort(404)
    ahora = _ahora()
    leads = (Lead.query.filter(Lead.usuario_asignado_id == uid,
                               ~Lead.etapa_pipeline.in_(CERRADAS))
             .order_by(Lead.fecha_ultimo_contacto.asc().nullsfirst()).limit(200).all())
    filas = []
    for l in leads:
        toque = l.fecha_ultimo_contacto
        filas.append({
            "id": str(l.id), "nombre": l.empresa_nombre or l.nombre or l.telefono or "Sin nombre",
            "etapa": l.etapa_pipeline.value if l.etapa_pipeline else "",
            "marca": l.marca_interes or "", "valor": _f(l.valor_estimado),
            "dias_sin_toque": (ahora - toque).days if toque else None,
            "vencido": bool(l.proximo_contacto and l.proximo_contacto < ahora),
            "origen": l.origen.value if l.origen else "",
        })
    oppos = (Oportunidad.query.filter(Oportunidad.propietario_id == uid,
                                      ~Oportunidad.etapa.in_(OPPO_CERRADAS))
             .order_by(Oportunidad.fecha_actualizacion.desc()).limit(50).all())
    return render_template("arm/agente.html", tipo="vendedor", agente=v.nombre,
                           sub=v.rol_comercial.value, leads=filas, oppos=oppos,
                           cuentas=None, **_ctx())


@arm_bp.route("/kam/<uuid:uid>")
def kam(uid: UUID):
    from cs_health_score import calcular_health_scores_batch
    k = db.session.get(UserCRM, uid) or abort(404)
    cuentas = CSAccount.query.filter(CSAccount.kam_id == uid).order_by(CSAccount.nombre).all()
    try:
        salud = calcular_health_scores_batch(cuentas) if cuentas else {}
    except Exception:
        db.session.rollback()
        salud = {}
    hoy = date.today()
    pend = dict(db.session.query(CSTask.account_id, func.count(CSTask.id))
                .filter(CSTask.account_id.in_([c.id for c in cuentas]),
                        CSTask.completada.is_(False))
                .group_by(CSTask.account_id).all()) if cuentas else {}
    filas = []
    for c in cuentas:
        s = salud.get(str(c.id), {})
        filas.append({
            "id": str(c.id), "nombre": c.nombre, "mrr": _f(c.mrr),
            "score": s.get("score"), "categoria": s.get("categoria") or "Sin datos",
            "renovacion": c.fecha_renovacion,
            "dias_renovacion": (c.fecha_renovacion - hoy).days if c.fecha_renovacion else None,
            "unidades": c.unidades_contratadas or "", "tareas": pend.get(c.id, 0),
        })
    orden = {"Riesgo": 0, "Atención": 1, "Sin datos": 2, "Sana": 3}
    filas.sort(key=lambda f: (orden.get(f["categoria"], 9), -f["mrr"]))
    return render_template("arm/agente.html", tipo="kam", agente=k.nombre, sub="KAM",
                           cuentas=filas, leads=None, oppos=None, **_ctx())
