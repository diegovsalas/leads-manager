# blueprints/metas.py
"""
Metas mensuales por vendedor.
FEAT-2026-06-25: dos metas separadas por tipo_venta del lead (Recurrente / Eventual).
- Super Admin: CRUD + resumen del equipo
- Vendedor: solo lectura de su propio progreso
"""
from datetime import date
from flask import Blueprint, request, jsonify, session
from sqlalchemy import func
from actividad import log_actividad
from extensions import db
from models import MetaVendedor, Usuario, Lead, EtapaPipeline
from blueprints.auth import require_role, get_vendedor_filter

metas_bp = Blueprint("metas", __name__)


def _mes_actual():
    return date.today().strftime("%Y-%m")


def _calcular_ventas(usuario_id, mes, tipo_venta=None):
    """Revenue cerrado ganado de un vendedor en un mes, opcionalmente
    filtrado por tipo_venta del lead ('Recurrente' / 'Eventual' / None=todos).
    Prioriza factura_monto (monto real cobrado) sobre el cálculo estimado."""
    year, month = mes.split("-")
    inicio = date(int(year), int(month), 1)
    if inicio.month == 12:
        fin = inicio.replace(year=inicio.year + 1, month=1)
    else:
        fin = inicio.replace(month=inicio.month + 1)

    q = db.session.query(
        func.coalesce(func.sum(func.coalesce(
            Lead.factura_monto,
            Lead.cantidad_productos * Lead.precio_unitario,
            Lead.valor_estimado, 0,
        )), 0)
    ).filter(
        Lead.usuario_asignado_id == usuario_id,
        Lead.etapa_pipeline == EtapaPipeline.CIERRE_GANADO,
        # FIX-2026-09-09: el avance de la meta se mide por la fecha en que se
        # CERRO la venta, no por la fecha en que entro el lead. Con lo anterior
        # un vendedor que cerraba en septiembre tratos de julio veia su meta
        # casi vacia, y el numero no cuadraba con el de comisiones —que si usa
        # la fecha de cierre (Sale.closed_at)—.
        Lead.fecha_cierre >= inicio,
        Lead.fecha_cierre < fin,
    )
    if tipo_venta:
        q = q.filter(Lead.tipo_venta == tipo_venta)

    return float(q.scalar() or 0)


def _fmt_meta(v):
    return f"${float(v):,.0f}" if v else "sin meta"


_ETIQUETA_META = {"meta_recurrente_mxn": "recurrente",
                  "meta_eventual_mxn": "eventual",
                  "meta_mxn": "total"}


def _calc_pct(ventas, meta):
    return round((ventas / meta) * 100, 1) if meta and meta > 0 else 0


@metas_bp.route("/", methods=["GET"])
@require_role(["super_admin"])
def listar_metas():
    """Super Admin: todas las metas del mes (o mes especificado)."""
    mes = request.args.get("mes", _mes_actual())
    metas = MetaVendedor.query.filter_by(mes=mes).all()
    return jsonify([m.to_dict() for m in metas])


@metas_bp.route("/", methods=["POST"])
@require_role(["super_admin"])
def crear_o_actualizar_meta():
    """
    Super Admin: crear o actualizar meta. Acepta cualquier subset de:
      { usuario_id, mes, meta_mxn, meta_recurrente_mxn, meta_eventual_mxn }
    Solo aplica los campos enviados (deja los demás como estaban).
    HOTFIX-2026-06-25: tracking detallado del paso que falla y validación
    de FKs antes del commit para evitar errores opacos en el toast.
    """
    import logging
    log = logging.getLogger("metas")

    step = "parse_body"
    try:
        data = request.get_json() or {}
        usuario_id = data.get("usuario_id")
        mes = data.get("mes", _mes_actual())

        if not usuario_id:
            return jsonify({"error": "usuario_id requerido"}), 400

        # Validar que el usuario_id sea un UUID existente en `usuarios`
        step = "validate_usuario_fk"
        from models import Usuario, UserCRM
        usuario = db.session.get(Usuario, usuario_id)
        if not usuario:
            return jsonify({"error": f"Vendedor {usuario_id[:8]}... no existe en usuarios. ¿Está su perfil comercial creado?"}), 400

        montos_enviados = {
            k: data.get(k) for k in
            ("meta_mxn", "meta_recurrente_mxn", "meta_eventual_mxn")
            if k in data
        }
        if not montos_enviados:
            return jsonify({"error": "Envía al menos un monto (meta_mxn, meta_recurrente_mxn o meta_eventual_mxn)"}), 400

        step = "upsert_lookup"
        meta = MetaVendedor.query.filter_by(usuario_id=usuario_id, mes=mes).first()
        if not meta:
            # Validar created_by FK antes de incluirlo en el INSERT.
            # Si el user_id de la sesión no existe en users_crm (corner case),
            # dejamos created_by como NULL para no romper el INSERT.
            step = "validate_created_by_fk"
            sess_uid = session.get("user_id")
            created_by_valid = None
            if sess_uid:
                creator = db.session.get(UserCRM, sess_uid)
                if creator:
                    created_by_valid = sess_uid
                else:
                    log.warning(f"metas POST: session.user_id {sess_uid} no existe en users_crm; created_by=NULL")

            step = "insert_meta_row"
            # HOTFIX-2026-06-25: meta_mxn (legacy) nació NOT NULL en la DB de
            # prod aunque el modelo lo marca nullable. Si no viene en el body,
            # seteamos 0 explícitamente como fallback para que el INSERT no
            # explote con NotNullViolation antes de que el auto-migrate corra.
            meta = MetaVendedor(
                usuario_id=usuario_id,
                mes=mes,
                created_by=created_by_valid,
                meta_mxn=montos_enviados.get("meta_mxn", 0),
            )
            db.session.add(meta)

        step = "apply_montos"
        # FIX-2026-12-03: quién cambió qué meta queda en la bitácora. Antes no
        # quedaba rastro y "se borraron mis metas" no se podía revisar.
        antes = {k: getattr(meta, k) for k in montos_enviados}
        for k, v in montos_enviados.items():
            # Permitir limpiar la meta enviando 0/null
            if v in (None, "", 0, "0"):
                setattr(meta, k, None)
            else:
                try:
                    setattr(meta, k, float(v))
                except (ValueError, TypeError):
                    return jsonify({"error": f"{k} debe ser numérico"}), 400

        step = "commit"
        db.session.commit()
        cambios = [f"{_ETIQUETA_META[k]} {_fmt_meta(antes[k])} → {_fmt_meta(getattr(meta, k))}"
                   for k in montos_enviados
                   if (antes[k] or 0) != (getattr(meta, k) or 0)]
        if cambios:
            log_actividad("editar", "meta", meta.id,
                          f"Meta {mes} de {usuario.nombre}: " + ", ".join(cambios))
        return jsonify(meta.to_dict()), 201

    except Exception as e:
        db.session.rollback()
        log.exception(f"metas POST falló en paso '{step}' (usuario_id={data.get('usuario_id') if 'data' in locals() else '?'})")
        return jsonify({
            "error": f"Error en paso '{step}': {type(e).__name__}: {str(e)[:200]}",
            "step": step,
        }), 500


def _mes_anterior(mes):
    """'2026-10' -> '2026-09'."""
    year, month = (int(x) for x in mes.split("-"))
    return f"{year - 1}-12" if month == 1 else f"{year}-{month - 1:02d}"


@metas_bp.route("/copiar", methods=["POST"])
@require_role(["super_admin"])
def copiar_metas():
    """Copia las metas de un mes al siguiente.

    FEAT-2026-09-25: capturar doce vendedores por dos tipos, cada mes y a
    mano, es la razón práctica de que los meses salgan vacíos: septiembre
    2026 tenía 1 meta de 12 vendedores en turno, agosto 6. Copiar y ajustar
    lo que cambie es el flujo real.

    Body: { mes_destino, mes_origen?, sobrescribir? }
      mes_origen   — por omisión, el mes anterior a mes_destino.
      sobrescribir — false por omisión. Una meta ya capturada para el mes
                     destino se respeta: se copia para no volver a teclear,
                     no para pisar lo que alguien ya decidió.
    """
    data = request.get_json(silent=True) or {}
    mes_destino = (data.get("mes_destino") or _mes_actual()).strip()
    mes_origen = (data.get("mes_origen") or _mes_anterior(mes_destino)).strip()
    sobrescribir = bool(data.get("sobrescribir"))

    if mes_origen == mes_destino:
        return jsonify({"error": "El mes de origen y el de destino son el mismo"}), 400

    origen = {str(m.usuario_id): m
              for m in MetaVendedor.query.filter_by(mes=mes_origen).all()}
    if not origen:
        return jsonify({
            "error": f"No hay metas capturadas en {mes_origen}, no hay nada que copiar",
            "mes_origen": mes_origen,
        }), 404

    # Solo el equipo activo: copiar la meta de alguien que ya no está en turno
    # ensucia el % del equipo con una meta que nadie va a perseguir.
    en_turno = {str(v.id) for v in Usuario.query.filter(Usuario.en_turno.is_(True)).all()}
    ya_existen = {str(m.usuario_id): m
                  for m in MetaVendedor.query.filter_by(mes=mes_destino).all()}

    copiadas, omitidas, fuera_de_turno = 0, 0, 0
    for uid, m in origen.items():
        if uid not in en_turno:
            fuera_de_turno += 1
            continue
        destino = ya_existen.get(uid)
        if destino and not sobrescribir:
            omitidas += 1
            continue
        if destino is None:
            destino = MetaVendedor(usuario_id=uid, mes=mes_destino,
                                   created_by=session.get("user_id"))
            db.session.add(destino)
        destino.meta_mxn = m.meta_mxn
        destino.meta_recurrente_mxn = m.meta_recurrente_mxn
        destino.meta_eventual_mxn = m.meta_eventual_mxn
        copiadas += 1

    db.session.commit()
    if copiadas:
        log_actividad("crear", "meta", None,
                      f"Metas copiadas de {mes_origen} a {mes_destino}: {copiadas} vendedores"
                      + (" (sobrescribiendo)" if sobrescribir else ""))
    return jsonify({
        "ok": True,
        "mes_origen": mes_origen,
        "mes_destino": mes_destino,
        "copiadas": copiadas,
        "omitidas_por_existir": omitidas,
        "omitidas_fuera_de_turno": fuera_de_turno,
    })


@metas_bp.route("/mi-progreso", methods=["GET"])
def mi_progreso():
    """Vendedor: sus DOS metas (Recurrente / Eventual) + ventas + % del mes actual."""
    usuario_id = session.get("usuario_id")
    if not usuario_id:
        return jsonify({"error": "Sin vendedor vinculado"}), 400

    mes = request.args.get("mes", _mes_actual())
    meta = MetaVendedor.query.filter_by(usuario_id=usuario_id, mes=mes).first()

    meta_rec = float(meta.meta_recurrente_mxn) if meta and meta.meta_recurrente_mxn else 0
    meta_ev  = float(meta.meta_eventual_mxn)   if meta and meta.meta_eventual_mxn   else 0
    meta_legacy = float(meta.meta_mxn) if meta and meta.meta_mxn else 0

    ventas_rec = _calcular_ventas(usuario_id, mes, tipo_venta="Recurrente")
    ventas_ev  = _calcular_ventas(usuario_id, mes, tipo_venta="Eventual")
    ventas_total = _calcular_ventas(usuario_id, mes, tipo_venta=None)

    return jsonify({
        "usuario_id": usuario_id,
        "mes": mes,
        # Nuevo formato (FEAT-2026-06-25)
        "meta_recurrente_mxn": meta_rec,
        "ventas_recurrente":   ventas_rec,
        "pct_recurrente":      _calc_pct(ventas_rec, meta_rec),
        "meta_eventual_mxn":   meta_ev,
        "ventas_eventual":     ventas_ev,
        "pct_eventual":        _calc_pct(ventas_ev, meta_ev),
        # Legacy (backward-compat con UI viejo)
        "meta_mxn":            meta_legacy or (meta_rec + meta_ev),
        "ventas_actual":       ventas_total,
        "porcentaje":          _calc_pct(ventas_total, meta_legacy or (meta_rec + meta_ev)),
        "tiene_meta":          bool(meta and (meta_rec or meta_ev or meta_legacy)),
        "tiene_meta_recurrente": bool(meta_rec),
        "tiene_meta_eventual":   bool(meta_ev),
    })


@metas_bp.route("/resumen-equipo", methods=["GET"])
@require_role(["super_admin"])
def resumen_equipo():
    """Super Admin: tabla comparativa de todos los vendedores con DOS metas y DOS avances.
    FEAT-2026-06-29: filtro global ?un= por especialidad_marca."""
    from un_filter import usuario_pertenece_a_un
    mes = request.args.get("mes", _mes_actual())
    un = request.args.get("un")

    vendedores_all = Usuario.query.filter(Usuario.en_turno.is_(True)).order_by(Usuario.nombre).all()
    if un:
        vendedores = [v for v in vendedores_all
                      if usuario_pertenece_a_un(v.especialidad_marca, un)]
    else:
        vendedores = vendedores_all
    resultado = []

    for v in vendedores:
        meta = MetaVendedor.query.filter_by(usuario_id=v.id, mes=mes).first()

        meta_rec    = float(meta.meta_recurrente_mxn) if meta and meta.meta_recurrente_mxn else 0
        meta_ev     = float(meta.meta_eventual_mxn)   if meta and meta.meta_eventual_mxn   else 0
        meta_legacy = float(meta.meta_mxn) if meta and meta.meta_mxn else 0

        ventas_rec = _calcular_ventas(v.id, mes, tipo_venta="Recurrente")
        ventas_ev  = _calcular_ventas(v.id, mes, tipo_venta="Eventual")
        ventas_total = _calcular_ventas(v.id, mes, tipo_venta=None)

        leads_activos = Lead.query.filter(
            Lead.usuario_asignado_id == v.id,
            Lead.etapa_pipeline.notin_([EtapaPipeline.CIERRE_GANADO, EtapaPipeline.CIERRE_PERDIDO]),
        ).count()

        resultado.append({
            "usuario_id": str(v.id),
            "nombre": v.nombre,
            "meta_recurrente_mxn": meta_rec,
            "ventas_recurrente":   ventas_rec,
            "pct_recurrente":      _calc_pct(ventas_rec, meta_rec),
            "meta_eventual_mxn":   meta_ev,
            "ventas_eventual":     ventas_ev,
            "pct_eventual":        _calc_pct(ventas_ev, meta_ev),
            # Legacy
            "meta_mxn":      meta_legacy or (meta_rec + meta_ev),
            "ventas_actual": ventas_total,
            "porcentaje":    _calc_pct(ventas_total, meta_legacy or (meta_rec + meta_ev)),
            "leads_activos": leads_activos,
            "tiene_meta":    bool(meta and (meta_rec or meta_ev or meta_legacy)),
        })

    return jsonify(resultado)
