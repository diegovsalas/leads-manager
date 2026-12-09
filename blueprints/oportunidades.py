# blueprints/oportunidades.py
"""
Oportunidades (Deals) — entidad pre-cierre. Reemplaza Zoho Deals para que
leads-manager pueda operar sin Zoho.

Endpoints bajo /api/oportunidades/.
"""
from acceso_leads import con_acceso_a_lead
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from flask import Blueprint, request, jsonify, session
from sqlalchemy import func, or_, false

import cierre_evidencia as CE
from extensions import db
from models import (
    Oportunidad, EtapaOportunidad, PROBABILIDAD_OPORTUNIDAD,
    Lead, EtapaPipeline, Usuario, Contact, Account, Sale,
)

oportunidades_bp = Blueprint("oportunidades", __name__)


@oportunidades_bp.before_request
def enforce_opportunity_access():
    """Apply owner and unit access to every individual operation and payload."""
    from blueprints.auth import (is_commercial_read_role, allowed_units_for_role,
                                 rol_norm, es_lead_propio)
    from un_filter import normalizar_un
    uid = _current_user_id()
    if not is_commercial_read_role() and not uid:
        return jsonify({"error": "No autorizado"}), 403
    if request.method != "GET" and rol_norm() == "revision_comercial":
        return jsonify({"error": "Este perfil solo puede consultar"}), 403
    opp_id = (request.view_args or {}).get("opp_id")
    if opp_id and not _apply_role_un_scope(_apply_owner_scope(
            Oportunidad.query.filter(Oportunidad.id == opp_id))).first():
        return jsonify({"error": "Oportunidad no encontrada"}), 404
    lead_id = (request.view_args or {}).get("lead_id")
    data = (request.get_json(silent=True) or {}) if request.is_json else {}
    if not isinstance(data, dict):
        return jsonify({"error": "El cuerpo debe ser un objeto JSON"}), 400
    lead_id = lead_id or data.get("lead_id")
    allowed = allowed_units_for_role()
    if lead_id:
        lead = db.session.get(Lead, lead_id)
        if not lead or (not is_commercial_read_role() and str(lead.usuario_asignado_id) != str(uid)):
            return jsonify({"error": "Lead no encontrado"}), 404
        # FIX-2026-11-30: su propio lead lo trabaja aunque sea de otra unidad.
        if allowed and not es_lead_propio(lead) and normalizar_un(lead.marca_interes) not in allowed:
            return jsonify({"error": "No autorizado para esta unidad"}), 403
    if request.method in ("POST", "PATCH"):
        if "propietario_id" in data and not is_commercial_read_role() and str(data["propietario_id"]) != str(uid):
            return jsonify({"error": "No puedes cambiar el propietario"}), 403
        if allowed and "marca_interes" in data and normalizar_un(data["marca_interes"]) not in allowed:
            return jsonify({"error": "No autorizado para esta unidad"}), 403
        for field in ("valor", "monthly_amount"):
            if data.get(field) not in (None, ""):
                value = _to_decimal(data[field])
                if value is None or value < 0:
                    return jsonify({"error": f"{field} debe ser un monto válido mayor o igual a cero"}), 400
        if "sale_type" in data and data["sale_type"] not in (None, "suscripcion_nueva", "servicio_unico", "upsell"):
            return jsonify({"error": "Tipo de venta inválido"}), 400
        if _truthy(data.get("is_upsell")):
            if not data.get("account_id") or str(data["account_id"]) not in {str(a) for a in _account_ids_con_venta()}:
                return jsonify({"error": "El upsell debe vincularse a un cliente existente"}), 400


def _validate_close_amount(op):
    monthly = op.monthly_amount or Decimal("0")
    total = op.valor or Decimal("0")
    sale = Sale.query.filter(Sale.opportunity_id == op.id).first() if op.id else None
    sale_type = op.sale_type or (sale.sale_type if sale else _sale_type_por_defecto(op, float(monthly)))
    if total <= 0:
        return "Captura el valor adicional de la venta antes de cerrarla"
    if sale_type in ("upsell", "suscripcion_nueva") and monthly <= 0:
        return "Captura el ingreso mensual adicional antes de cerrar la venta recurrente"
    return None


# ── Helpers ────────────────────────────────────────────────────────


def _parse_date(s):
    if not s:
        return None
    try:
        return datetime.strptime(s[:10], "%Y-%m-%d").date()
    except (ValueError, TypeError):
        return None


def _parse_etapa(s):
    if not s:
        return None
    try:
        return EtapaOportunidad(s)
    except ValueError:
        return None


def _current_user_id():
    # Solo usuario_id (FK a tabla `usuarios`). user_id es FK a `users` y
    # rompe la FK violation cuando se usa como propietario_id (ver commit e71dd92).
    return session.get("usuario_id")


def _valid_user_id(uid):
    """Devuelve el uid si existe en la tabla usuarios. Si la sesión trae
    un UUID stale (usuario borrado, login por otro sistema, etc.) devuelve
    None para evitar FK violations."""
    if not uid:
        return None
    try:
        if db.session.get(Usuario, uid):
            return uid
    except Exception:
        pass
    return None


def _to_decimal(v):
    if v is None or v == "":
        return None
    try:
        value = Decimal(str(v))
        return value if value.is_finite() else None
    except (ValueError, TypeError, InvalidOperation):
        return None


def _truthy(v):
    return str(v).strip().lower() in ("1", "true", "yes", "si", "sí")


def _unit_from_marca(marca):
    raw = (marca or "").strip()
    if not raw:
        return "sin_un"
    low = raw.lower().replace(" ", "_")
    if low in ("aromatex_home", "aromatexhome"):
        return "aromatex"
    if low in ("aromatex", "pestex", "weldex", "nexo"):
        return low
    return low[:40]


def _account_ids_con_venta():
    """Clientes existentes: alta manual, venta activa o cartera de CS.

    El alta manual permite registrar clientes históricos sin crear una
    venta ficticia ni exigir una segunda alta en Customer Success.
    """
    ids = {aid for (aid,) in db.session.query(Account.id).filter(Account.is_cliente.is_(True))}
    por_opp = (
        db.session.query(Oportunidad.account_id)
        .join(Sale, Sale.opportunity_id == Oportunidad.id)
        .filter(Oportunidad.account_id.isnot(None), Sale.status == "activa")
        .distinct()
    )
    por_lead = (
        db.session.query(Lead.account_id)
        .join(Sale, Sale.lead_id == Lead.id)
        .filter(Lead.account_id.isnot(None), Sale.status == "activa")
        .distinct()
    )
    for consulta in (por_opp, por_lead):
        ids.update(aid for (aid,) in consulta if aid)

    # FEAT-2026-09-30: tambien es cliente quien factura en CS.
    #
    # La definicion anterior era "tiene una venta cerrada en el modulo
    # comercial", y dejaba fuera a la cartera de Customer Success: Innova
    # Sport factura $1,206,906 al mes y para el buscador de upsell no
    # existia. Un cliente que paga es un cliente, se haya registrado la
    # venta por donde se haya registrado.
    #
    # Se empareja por nombre porque cs_accounts no tiene account_id —
    # vincular las dos tablas de verdad es un trabajo aparte, mas grande.
    # Mientras tanto esto no inventa clientes: exige MRR > 0 y que la
    # empresa ya exista.
    from models import CSAccount
    facturan = (
        db.session.query(Account.id)
        .join(CSAccount, or_(
            func.lower(func.regexp_replace(func.trim(CSAccount.nombre), r"\s+", " ", "g")) ==
            func.lower(func.regexp_replace(func.trim(Account.nombre), r"\s+", " ", "g")),
            func.lower(func.regexp_replace(func.trim(CSAccount.nombre), r"\s+", " ", "g")) ==
            func.lower(func.regexp_replace(func.trim(Account.nombre_comercial), r"\s+", " ", "g")),
        ))
        .filter(func.coalesce(CSAccount.mrr, 0) > 0)
        .distinct()
    )
    ids.update(aid for (aid,) in facturan if aid)
    return ids


def _apply_upsell_scope(query):
    """?solo_upsell=1 → solo tratos sobre cuentas que ya compraron.

    Con el conjunto vacío el filtro deja el tablero en blanco, que es lo
    correcto: significa que todavía no hay clientes a quienes expandir.
    """
    if not _truthy(request.args.get("solo_upsell")):
        return query
    return query.filter(Oportunidad.account_id.in_(_account_ids_con_venta()))


def _apply_owner_scope(query):
    """Un vendedor ve sus upsells; dirección ve todos.

    Quien detecta la expansión es quien atiende la cuenta, así que el
    tablero tiene que servirle a él y no solo a gerencia.
    """
    from blueprints.auth import get_vendedor_filter
    uid = get_vendedor_filter()
    if not uid:
        from blueprints.auth import is_commercial_read_role
        return query if is_commercial_read_role() else query.filter(false())
    return query.filter(Oportunidad.propietario_id == uid)


def _apply_role_un_scope(query):
    """Aplica alcance de UN del rol logueado a oportunidades."""
    from blueprints.auth import effective_un_from_request
    from un_filter import normalizar_un
    scoped_un = effective_un_from_request(request.args.get("marca") or request.args.get("un"))
    canon = normalizar_un(scoped_un)
    if not canon:
        return query
    aliases = {
        "Aromatex": ("aromatex", "aromatex home", "aromatex_home", "aromatexhome"),
        "Pestex": ("pestex",),
        "Weldex": ("weldex",),
        "Nexo": ("nexo",),
        "Café Origen": ("café origen", "cafe origen", "cafeorigen", "cafe_origen"),
    }.get(canon, ())
    # FEAT-2026-11-02: una oportunidad multi UN se ve en la vista de cada
    # una de sus unidades, igual que los leads.
    return query.filter(or_(
        Oportunidad.marca_interes.is_(None),
        Oportunidad.marca_interes == "",
        func.lower(Oportunidad.marca_interes).in_(aliases),
        Oportunidad.marcas_interes.any(canon),
    ))


def _filtro_marca(q, marca):
    """?marca= del listado y del kanban: dueña o cualquiera en juego."""
    from un_filter import normalizar_un
    canon = normalizar_un(marca) or marca
    return q.filter(or_(Oportunidad.marca_interes == marca,
                        Oportunidad.marcas_interes.any(canon)))


def _unidades_op(op):
    """Dueña + todas las unidades en juego (con repetidos; CE los quita)."""
    return [op.marca_interes] + list(op.marcas_interes or [])


def _fuera_del_lead(op):
    """Error si la oportunidad trae una unidad que su lead no tiene, o None.

    FEAT-2026-11-02: otra unidad al mismo cliente es otra venta, y va en un
    lead propio. Colgarla del lead de la primera las mezcla: cuando se cierra
    la última oportunidad abierta de un lead, el lead entero pasa a Cerrado
    Ganado (_propagate_close_to_lead), así que ganar Pestex daba por ganado
    el Aromatex que seguía estancado. La venta cruzada ya no necesita el
    mismo lead: se reconoce por cliente (comisiones.lead_es_multi_un).
    """
    if not op.lead_id:
        return None
    lead = db.session.get(Lead, op.lead_id)
    if not lead:
        return None
    from un_filter import normalizar_marcas
    del_lead = normalizar_marcas([lead.marca_interes] + list(lead.marcas_interes or []))
    if not del_lead:
        return None  # lead sin clasificar: la oportunidad le da la unidad
    fuera = [u for u in normalizar_marcas(_unidades_op(op)) if u not in del_lead]
    if not fuera:
        return None
    cliente = lead.empresa_nombre or lead.nombre or "este cliente"
    return (f"{' y '.join(fuera)} no está en el lead de {cliente} "
            f"({', '.join(del_lead)}). Si es otra venta al mismo cliente, crea un "
            "lead nuevo para esa unidad y elige la misma empresa: cada venta lleva "
            "su propia etapa, cierre y respaldo, y la venta cruzada se reconoce "
            "por cliente.")


def _calc_commission(sale_type: str, commission_type: str | None,
                     monthly_amount: float, total_amount: float) -> tuple[float, float]:
    rate = 1.0 if commission_type == "autogenerado" else 0.5
    if sale_type in ("suscripcion_nueva", "upsell"):
        return rate, (monthly_amount or 0) * rate
    return rate, (total_amount or 0) * 0.08


def _find_duplicate_open_opportunity(account_id=None, lead_id=None, marca=None, empresa=None,
                                     sitio=None, exclude_id=None):
    """Evita duplicar el mismo deal abierto para una empresa/UN/sucursal.

    Se permite tener varias oportunidades para la misma empresa si son de
    distinta UN, de distinta sucursal, o si el caller manda allow_duplicate.

    FEAT-2026-09-08: el sitio entra a la clave. Clientes como Quick Learning
    se venden sucursal por sucursal — N deals abiertos, misma empresa, misma
    UN — y antes el segundo rebotaba con 409. La salida era mandar
    allow_duplicate=true siempre, lo que apagaba el guardia también para el
    caso que sí importa: dos vendedores trabajando la misma plaza sin saberlo.
    """
    empresa_norm = (empresa or "").strip().lower()
    sitio_norm = (sitio or "").strip().lower()
    if not account_id and not lead_id and not empresa_norm:
        return None

    q = Oportunidad.query.filter(
        Oportunidad.etapa.notin_([
            EtapaOportunidad.CIERRE_GANADO,
            EtapaOportunidad.CIERRE_PERDIDO,
        ])
    )
    if exclude_id:
        q = q.filter(Oportunidad.id != exclude_id)
    if account_id and empresa_norm:
        q = q.filter(or_(
            Oportunidad.account_id == account_id,
            func.lower(Oportunidad.empresa) == empresa_norm,
        ))
    elif account_id:
        q = q.filter(Oportunidad.account_id == account_id)
    else:
        filters = []
        if lead_id:
            filters.append(Oportunidad.lead_id == lead_id)
        if empresa_norm:
            filters.append(func.lower(Oportunidad.empresa) == empresa_norm)
        q = q.filter(or_(*filters))
    if marca:
        q = q.filter(func.lower(Oportunidad.marca_interes) == str(marca).lower())
    else:
        q = q.filter(or_(Oportunidad.marca_interes.is_(None), Oportunidad.marca_interes == ""))
    # Sin sitio en ninguno de los dos lados = el comportamiento de siempre.
    # Con sitio, solo choca contra la MISMA sucursal.
    if sitio_norm:
        q = q.filter(func.lower(func.coalesce(Oportunidad.sitio, "")) == sitio_norm)
    else:
        q = q.filter(or_(Oportunidad.sitio.is_(None), Oportunidad.sitio == ""))
    return q.order_by(Oportunidad.fecha_actualizacion.desc()).first()


def _sale_type_por_defecto(op, monthly):
    """Una venta recurrente a un cliente existente es expansión.

    La misma definición de cliente alimenta el buscador y la clasificación:
    alta manual como cliente, ventas activas o cartera de CS con MRR positivo.
    """
    if monthly <= 0:
        return "servicio_unico"
    if not op.account_id:
        return "suscripcion_nueva"
    return "upsell" if str(op.account_id) in {str(a) for a in _account_ids_con_venta()} else "suscripcion_nueva"


def _sync_sale_from_oportunidad(op):
    """Cierre ganado: refleja la oportunidad en Sales de forma idempotente."""
    if op.etapa != EtapaOportunidad.CIERRE_GANADO:
        sale = Sale.query.filter(Sale.opportunity_id == op.id).first() if op.id else None
        if sale and sale.status == "activa":
            sale.status = "cancelada"
            sale.canceled_at = datetime.now(timezone.utc)
            sale.cancel_reason = f"Oportunidad movida a {op.etapa.value}"
            if sale.commission_status != "pagada":
                sale.commission_status = "cancelada"
        return sale
    if not op.id:
        db.session.flush()

    monthly = float(op.monthly_amount or 0)
    total = float(op.valor or 0)
    sale = Sale.query.filter(Sale.opportunity_id == op.id).first()
    sale_type = op.sale_type or (sale.sale_type if sale else _sale_type_por_defecto(op, monthly))
    op.sale_type = sale_type  # Preserve the classification of this sale on later edits.
    sale_category = "recurrente" if sale_type in ("suscripcion_nueva", "upsell") else "eventual"
    commission_type = "lead_otorgado" if op.lead_id else "autogenerado"
    rate, amount = _calc_commission(sale_type, commission_type, monthly, total)

    if not sale:
        sale = Sale(opportunity_id=op.id)
        db.session.add(sale)

    sale.lead_id = op.lead_id
    sale.user_id = op.propietario_id
    sale.unit = _unit_from_marca(op.marca_interes)
    sale.sale_type = sale_type
    sale.sale_category = sale_category
    sale.uen = op.marca_interes
    sale.monthly_amount = Decimal(str(monthly))
    sale.total_amount = Decimal(str(total))
    sale.commission_type = commission_type
    sale.commission_rate = Decimal(str(rate))
    sale.commission_amount = Decimal(str(amount))
    if sale.status == "cancelada":
        sale.closed_at = datetime.now(timezone.utc)
        if sale.commission_status == "cancelada":
            sale.commission_status = "pendiente"
    sale.status = "activa"
    sale.canceled_at = None
    sale.cancel_reason = None

    if op.lead and op.lead.origen:
        sale.lead_source = op.lead.origen.value

    if op.account_id:
        acc = db.session.get(Account, op.account_id)
        if acc:
            acc.is_cliente = True

    if op.lead:
        _propagate_close_to_lead(op)
        if op.valor and not op.lead.valor_estimado:
            op.lead.valor_estimado = op.valor

    return sale


# ── List + filters ────────────────────────────────────────────────


@oportunidades_bp.route("/", methods=["GET"])
def list_oportunidades():
    """Filtros: ?etapa=&marca=&propietario=&search="""
    q = Oportunidad.query
    etapa = _parse_etapa(request.args.get("etapa"))
    marca = request.args.get("marca")
    propietario = request.args.get("propietario")
    search = (request.args.get("search") or "").strip()

    if etapa:
        q = q.filter(Oportunidad.etapa == etapa)
    if marca:
        q = _filtro_marca(q, marca)
    if propietario:
        q = q.filter(Oportunidad.propietario_id == propietario)
    q = _apply_owner_scope(q)
    q = _apply_upsell_scope(q)
    if search:
        like = f"%{search}%"
        q = q.filter(or_(
            Oportunidad.nombre.ilike(like),
            Oportunidad.empresa.ilike(like),
            Oportunidad.contacto_nombre.ilike(like),
        ))

    q = _apply_role_un_scope(q)
    rows = q.order_by(Oportunidad.fecha_actualizacion.desc()).all()
    return jsonify([r.to_dict() for r in rows])


@oportunidades_bp.route("/<uuid:opp_id>", methods=["GET"])
def get_oportunidad(opp_id):
    op = db.session.get(Oportunidad, opp_id)
    if not op:
        return jsonify({"error": "Oportunidad no encontrada"}), 404
    return jsonify(op.to_dict())


@oportunidades_bp.route("/cuentas-upsell", methods=["GET"])
def cuentas_upsell():
    """Clientes registrados o detectados, para el buscador del modal de upsell.

    Existe aparte de /api/accounts/search porque ese devuelve prospectos
    también: si el vendedor eligiera uno, el trato se crearía y no
    aparecería en el tablero —queda filtrado por no ser cliente— sin que
    nada le explique por qué. Mejor no ofrecérselos.
    """
    term = (request.args.get("q") or "").strip()
    if len(term) < 3:
        return jsonify([])
    ids = _account_ids_con_venta()
    if not ids:
        return jsonify([])
    like = f"%{term}%"
    rows = (
        Account.query
        .filter(
            Account.id.in_(ids),
            or_(Account.nombre.ilike(like),
                Account.nombre_comercial.ilike(like),
                Account.rfc.ilike(like),
                Account.client_id.ilike(like)),
        )
        .order_by(Account.nombre)
        .limit(20)
        .all()
    )
    return jsonify([{
        "id": str(a.id), "nombre": a.nombre,
        "client_id": a.client_id or "", "rfc": a.rfc or "",
    } for a in rows])


# ── Kanban view: agrupado por etapa ───────────────────────────────


@oportunidades_bp.route("/kanban", methods=["GET"])
def kanban():
    """Devuelve oportunidades agrupadas por etapa para vista Kanban.
    Filtros opcionales: ?marca=&propietario="""
    marca = request.args.get("marca")
    propietario = request.args.get("propietario")
    q = Oportunidad.query
    if marca:
        q = _filtro_marca(q, marca)
    if propietario:
        q = q.filter(Oportunidad.propietario_id == propietario)
    q = _apply_role_un_scope(q)
    q = _apply_owner_scope(q)
    q = _apply_upsell_scope(q)
    rows = q.order_by(Oportunidad.fecha_actualizacion.desc()).all()

    grouped = {}
    for et in EtapaOportunidad:
        grouped[et.value] = {
            "etapa": et.value,
            "probabilidad_default": PROBABILIDAD_OPORTUNIDAD.get(et, 0),
            "items": [],
            "valor_total": 0.0,
            "valor_ponderado_total": 0.0,
            "count": 0,
        }
    for op in rows:
        key = op.etapa.value if op.etapa else None
        if key and key in grouped:
            d = op.to_dict()
            grouped[key]["items"].append(d)
            grouped[key]["valor_total"] += d["valor"]
            grouped[key]["valor_ponderado_total"] += d["valor_ponderado"]
            grouped[key]["count"] += 1

    # Sumario global
    abiertas = [op for op in rows if op.etapa not in
                (EtapaOportunidad.CIERRE_GANADO, EtapaOportunidad.CIERRE_PERDIDO)]
    total_abierto = sum(float(o.valor or 0) for o in abiertas)
    total_ponderado = sum(o.valor_ponderado for o in abiertas)
    ganadas = [op for op in rows if op.etapa == EtapaOportunidad.CIERRE_GANADO]
    perdidas = [op for op in rows if op.etapa == EtapaOportunidad.CIERRE_PERDIDO]

    return jsonify({
        "etapas": [grouped[e.value] for e in EtapaOportunidad],
        "summary": {
            "abiertas_count": len(abiertas),
            "abiertas_valor": total_abierto,
            "abiertas_valor_ponderado": round(total_ponderado, 2),
            "ganadas_count": len(ganadas),
            "ganadas_valor": sum(float(o.valor or 0) for o in ganadas),
            "perdidas_count": len(perdidas),
            "perdidas_valor": sum(float(o.valor or 0) for o in perdidas),
        },
    })


# ── Create ────────────────────────────────────────────────────────


@oportunidades_bp.route("/", methods=["POST"])
def create_oportunidad():
    """Crea una oportunidad. Si no se pasa propietario_id, asigna al
    usuario en sesión."""
    data = request.get_json() or {}
    if not data.get("nombre"):
        return jsonify({"error": "nombre es requerido"}), 400
    etapa = _parse_etapa(data.get("etapa")) or EtapaOportunidad.CALIFICACION

    # Auto-vincular/crear Contact si vienen datos suficientes y no se pasó contact_id
    contact_id = data.get("contact_id")
    account_id = data.get("account_id")
    empresa_str = (data.get("empresa") or "").strip()
    if not account_id and empresa_str:
        existing_acc = Account.query.filter(func.lower(Account.nombre) == empresa_str.lower()).first()
        if existing_acc:
            account_id = existing_acc.id
        else:
            new_acc = Account(
                nombre=empresa_str,
                estado=data.get("estado_cliente"),
                num_sucursales=data.get("num_sucursales"),
                owner_id=_valid_user_id(data.get("propietario_id") or _current_user_id()),
            )
            db.session.add(new_acc)
            db.session.flush()
            account_id = new_acc.id

    marca_interes = data.get("marca_interes")
    from un_filter import cambio_de_marcas
    marcas_interes = cambio_de_marcas(marca_interes, [], data.get("marcas_interes") or [])[0]
    sitio_str = (data.get("sitio") or "").strip() or None
    if not _truthy(data.get("allow_duplicate")):
        dup = _find_duplicate_open_opportunity(
            account_id=account_id,
            lead_id=data.get("lead_id"),
            marca=marca_interes,
            empresa=empresa_str,
            sitio=sitio_str,
        )
        if dup:
            return jsonify({
                "error": ("Ya existe una oportunidad abierta para esta empresa/lead, "
                      "unidad de negocio y sucursal."),
                "duplicate": dup.to_dict(),
            }), 409

    contacto_nombre = (data.get("contacto_nombre") or "").strip()
    contacto_telefono = (data.get("contacto_telefono") or "").strip()
    contacto_email = (data.get("contacto_email") or "").strip().lower() or None
    if not contact_id and contacto_nombre and (contacto_telefono or contacto_email):
        # Dedup por email primero, después por teléfono dentro del mismo account
        existing_c = None
        if contacto_email:
            existing_c = Contact.query.filter(
                db.func.lower(Contact.email) == contacto_email
            ).first()
        if not existing_c and contacto_telefono:
            q_dup = Contact.query.filter(Contact.telefono == contacto_telefono)
            if account_id:
                q_dup = q_dup.filter(Contact.account_id == account_id)
            existing_c = q_dup.first()
        if existing_c:
            contact_id = existing_c.id
        else:
            new_c = Contact(
                nombre=contacto_nombre,
                telefono=contacto_telefono or None,
                email=contacto_email,
                account_id=account_id,
            )
            db.session.add(new_c)
            db.session.flush()
            contact_id = new_c.id

    op = Oportunidad(
        nombre=data["nombre"],
        empresa=empresa_str or data.get("empresa"),
        contacto_nombre=contacto_nombre or None,
        contacto_telefono=contacto_telefono or None,
        contacto_email=contacto_email,
        valor=_to_decimal(data.get("valor")) or Decimal("0"),
        moneda=data.get("moneda") or "MXN",
        fecha_cierre_esperada=_parse_date(data.get("fecha_cierre_esperada")),
        etapa=etapa,
        propietario_id=_valid_user_id(data.get("propietario_id") or _current_user_id()),
        marca_interes=marca_interes,
        marcas_interes=marcas_interes,
        estado_cliente=data.get("estado_cliente"),
        num_sucursales=data.get("num_sucursales"),
        sitio=sitio_str,
        monthly_amount=_to_decimal(data.get("monthly_amount")),
        sale_type=data.get("sale_type"),
        notas=data.get("notas"),
        lead_id=data.get("lead_id"),
        zoho_deal_id=data.get("zoho_deal_id"),
        account_id=account_id,
        contact_id=contact_id,
    )
    if "probabilidad" in data:
        try:
            op.probabilidad = max(0, min(100, int(data["probabilidad"])))
        except (ValueError, TypeError):
            pass
    if op.etapa == EtapaOportunidad.CIERRE_GANADO:
        err = _validate_close_amount(op)
        if err:
            db.session.rollback()
            return jsonify({"error": err}), 400
        err = _nace_cerrada_sin_respaldo(_unidades_op(op))
        if err:
            db.session.rollback()
            return jsonify({"error": err, "requiere_evidencia": True,
                            "tipos": CE.TIPOS, "max_tipos": CE.MAX_TIPOS}), 422
    db.session.add(op)
    err = _fuera_del_lead(op)
    if err:
        db.session.rollback()
        return jsonify({"error": err}), 400
    if op.etapa == EtapaOportunidad.CIERRE_GANADO:
        _sync_sale_from_oportunidad(op)
    db.session.commit()
    return jsonify(op.to_dict()), 201


# ── Update ────────────────────────────────────────────────────────


@oportunidades_bp.route("/<uuid:opp_id>", methods=["PATCH"])
def update_oportunidad(opp_id):
    op = db.session.get(Oportunidad, opp_id)
    if not op:
        return jsonify({"error": "Oportunidad no encontrada"}), 404
    data = request.get_json() or {}
    cerrada = op.etapa in (EtapaOportunidad.CIERRE_GANADO, EtapaOportunidad.CIERRE_PERDIDO)
    marcas_antes = list(op.marcas_interes or [])

    for fld in ("nombre", "empresa", "contacto_nombre", "contacto_telefono",
                "contacto_email", "moneda", "marca_interes", "estado_cliente",
                "num_sucursales", "sitio", "sale_type", "notas", "motivo_perdida",
                "propietario_id", "account_id", "contact_id"):
        if fld in data:
            setattr(op, fld, data[fld])

    # FEAT-2026-11-02: unidades en juego. Mismas reglas que en leads: no se
    # cambian con la oportunidad cerrada y solo un gerente quita unidades.
    # La dueña siempre queda dentro, también cuando cambia en este request.
    cambio_unidades = None
    if "marcas_interes" in data:
        from blueprints.auth import is_commercial_read_role
        from un_filter import bloqueo_cambio_de_marcas, cambio_de_marcas
        nuevas, agregadas, quitadas = cambio_de_marcas(
            op.marca_interes, marcas_antes, data["marcas_interes"] or [])
        if agregadas or quitadas:
            bloqueo = bloqueo_cambio_de_marcas(
                cerrado=cerrada, quitadas=quitadas,
                puede_quitar=is_commercial_read_role())
            if bloqueo:
                db.session.rollback()
                return jsonify({"error": bloqueo[0]}), bloqueo[1]
            cambio_unidades = (marcas_antes, nuevas)
        op.marcas_interes = nuevas
    elif "marca_interes" in data:
        # Solo cambió la dueña: entra a la lista y la anterior sigue en juego.
        from un_filter import cambio_de_marcas
        nuevas, agregadas, _ = cambio_de_marcas(
            op.marca_interes, marcas_antes, marcas_antes + [op.marca_interes])
        if agregadas and cerrada and marcas_antes:
            db.session.rollback()
            return jsonify({"error": "Las unidades de un trato cerrado ya no se "
                                     "cambian: la comisión se calculó con ellas."}), 409
        op.marcas_interes = nuevas

    if "valor" in data:
        op.valor = _to_decimal(data["valor"]) or Decimal("0")
    if "monthly_amount" in data:
        op.monthly_amount = _to_decimal(data["monthly_amount"])
    if "fecha_cierre_esperada" in data:
        op.fecha_cierre_esperada = _parse_date(data["fecha_cierre_esperada"])
    if "etapa" in data:
        new_etapa = _parse_etapa(data["etapa"])
        if new_etapa:
            if new_etapa == EtapaOportunidad.CIERRE_GANADO:
                err = _validate_close_amount(op)
                if err:
                    db.session.rollback()
                    return jsonify({"error": err}), 400
                err = _falta_evidencia(op)
                if err:
                    db.session.rollback()
                    return jsonify({"error": err, "requiere_evidencia": True,
                                    "tipos": CE.TIPOS, "max_tipos": CE.MAX_TIPOS}), 422
            op.etapa = new_etapa
    if "probabilidad" in data:
        try:
            op.probabilidad = max(0, min(100, int(data["probabilidad"])))
        except (ValueError, TypeError):
            pass

    if (
        op.etapa not in (EtapaOportunidad.CIERRE_GANADO, EtapaOportunidad.CIERRE_PERDIDO)
        and not _truthy(data.get("allow_duplicate"))
    ):
        dup = _find_duplicate_open_opportunity(
            account_id=op.account_id,
            lead_id=op.lead_id,
            marca=op.marca_interes,
            empresa=op.empresa,
            sitio=op.sitio,
            exclude_id=op.id,
        )
        if dup:
            db.session.rollback()
            return jsonify({
                "error": "Ya existe otra oportunidad abierta para esta empresa/lead y unidad de negocio.",
                "duplicate": dup.to_dict(),
            }), 409

    if op.etapa == EtapaOportunidad.CIERRE_GANADO:
        err = _validate_close_amount(op)
        if err:
            db.session.rollback()
            return jsonify({"error": err}), 400
        err = _falta_evidencia(op)
        if err:
            db.session.rollback()
            return jsonify({"error": err, "requiere_evidencia": True,
                            "tipos": CE.TIPOS, "max_tipos": CE.MAX_TIPOS}), 422
    err = _fuera_del_lead(op)
    if err:
        db.session.rollback()
        return jsonify({"error": err}), 400
    _propagate_close_to_lead(op)
    _sync_sale_from_oportunidad(op)

    db.session.commit()
    if cambio_unidades:
        from actividad import log_actividad
        antes, nuevas = cambio_unidades
        log_actividad("editar", "oportunidad", op.id,
                      f"{op.nombre}: unidades {', '.join(antes) or '—'} → {', '.join(nuevas)}")
    return jsonify(op.to_dict())


def _nace_cerrada_sin_respaldo(marca):
    """Una oportunidad no puede nacer ya en Cerrado Ganado si su unidad exige
    respaldo: todavía no existe el id al que colgarle los archivos.

    Sin este corte, crear el deal directamente en Cerrado Ganado sería la
    forma de saltarse el gate por completo.
    """
    if not CE.requiere_evidencia(marca):
        return None
    tipo = ("Una venta cruzada" if len(CE.unidades_en_juego(marca)) > 1
            else "Una venta de Pestex")
    return (f"{tipo} no puede crearse ya cerrada: créala en otra "
            "etapa y ciérrala adjuntando el respaldo (orden de compra, "
            "contrato, correo, WhatsApp o cita en Operandium / iGeo).")


def _falta_evidencia(op):
    """Mensaje de error si esta oportunidad no puede cerrarse como ganada
    por falta de respaldo, o None si puede.

    FEAT-2026-09-08: Pestex vende con crédito a 30 días, así que al cerrar
    todavía no hay factura. El respaldo la sustituye como prueba en ese
    momento — no la reemplaza después.
    """
    ok, err = CE.validar_para_cierre("oportunidad", op.id, _unidades_op(op))
    return None if ok else err


def _propagate_close_to_lead(op):
    """Cuando la Oportunidad pasa a Cerrado Ganado/Perdido, mueve el Lead
    linkeado a la misma etapa. Si el Lead ya está cerrado, no toca."""
    if not op.lead_id:
        return
    if op.etapa not in (EtapaOportunidad.CIERRE_GANADO, EtapaOportunidad.CIERRE_PERDIDO):
        return
    lead = db.session.get(Lead, op.lead_id)
    if not lead or not lead.etapa_pipeline:
        return
    if lead.etapa_pipeline in (EtapaPipeline.CIERRE_GANADO, EtapaPipeline.CIERRE_PERDIDO):
        return  # ya cerrado, no piso

    # FIX-2026-09-08: cuando se vende sucursal por sucursal, las N
    # oportunidades cuelgan del mismo lead. Cerrar la primera mandaba el lead
    # a Cerrado Ganado y las otras siete quedaban vivas colgando de un lead
    # que ya había desaparecido del pipe activo. El lead solo se cierra
    # cuando ya no queda ninguna oportunidad abierta.
    quedan_abiertas = (
        db.session.query(Oportunidad.id)
        .filter(
            Oportunidad.lead_id == lead.id,
            Oportunidad.id != op.id,
            Oportunidad.etapa.notin_([
                EtapaOportunidad.CIERRE_GANADO,
                EtapaOportunidad.CIERRE_PERDIDO,
            ]),
        )
        .first()
    )
    if quedan_abiertas:
        return

    lead.etapa_pipeline = (EtapaPipeline.CIERRE_GANADO
                            if op.etapa == EtapaOportunidad.CIERRE_GANADO
                            else EtapaPipeline.CIERRE_PERDIDO)


@oportunidades_bp.route("/<uuid:opp_id>/mover", methods=["PATCH"])
def mover_oportunidad(opp_id):
    """Atajo para drag&drop del Kanban: solo cambia etapa + probabilidad."""
    op = db.session.get(Oportunidad, opp_id)
    if not op:
        return jsonify({"error": "Oportunidad no encontrada"}), 404
    data = request.get_json() or {}
    nueva = _parse_etapa(data.get("etapa"))
    if not nueva:
        return jsonify({"error": "Etapa inválida"}), 400
    # El drag&drop del kanban es la vía más usada para cerrar, y era la única
    # sin ninguna validación. El gate va aquí o no sirve de nada.
    if nueva == EtapaOportunidad.CIERRE_GANADO:
        err = _validate_close_amount(op)
        if err:
            return jsonify({"error": err}), 400
        err = _falta_evidencia(op)
        if err:
            return jsonify({"error": err, "requiere_evidencia": True,
                            "tipos": CE.TIPOS, "max_tipos": CE.MAX_TIPOS}), 422
    op.etapa = nueva
    _propagate_close_to_lead(op)
    _sync_sale_from_oportunidad(op)
    db.session.commit()
    return jsonify(op.to_dict())


@oportunidades_bp.route("/<uuid:opp_id>/evidencia-cierre", methods=["GET", "POST"])
def evidencia_cierre(opp_id):
    """Respaldo de la venta. GET lista lo cargado; POST sube archivos.

    POST es multipart: `tipo` (1..MAX_TIPOS repeticiones) y un campo de
    archivo `evidencia_<tipo>` por cada tipo marcado. Se guarda ANTES de
    mover la etapa; el cierre valida contra lo persistido, así que subir y
    cerrar pueden ser dos pasos sin que se pierda nada en medio.
    """
    op = db.session.get(Oportunidad, opp_id)
    if not op:
        return jsonify({"error": "Oportunidad no encontrada"}), 404

    if request.method == "GET":
        return jsonify({
            "evidencias": [e.to_dict() for e in CE.evidencias_de("oportunidad", op.id)],
            "requerida": CE.requiere_evidencia(_unidades_op(op)),
            "unidades": CE.unidades_que_exigen(_unidades_op(op)),
            "tipos": CE.TIPOS, "max_tipos": CE.MAX_TIPOS,
        })

    unidad, err = CE.unidad_para_guardar(request.form.get("unidad"), _unidades_op(op))
    if err:
        return jsonify({"error": err}), 400
    tipos = request.form.getlist("tipo")
    creadas, err = CE.guardar("oportunidad", op.id, tipos, request.files,
                              subido_por=_valid_user_id(_current_user_id()),
                              unidad=unidad)
    if err:
        db.session.rollback()
        return jsonify({"error": err}), 400
    db.session.commit()
    return jsonify({"evidencias": [e.to_dict() for e in creadas]}), 201


@oportunidades_bp.route("/<uuid:opp_id>", methods=["DELETE"])
def delete_oportunidad(opp_id):
    op = db.session.get(Oportunidad, opp_id)
    if not op:
        return jsonify({"error": "Oportunidad no encontrada"}), 404
    if Sale.query.filter(Sale.opportunity_id == op.id).first():
        return jsonify({"error": "Esta oportunidad tiene una venta registrada; cambia su etapa para conservar el historial"}), 409
    db.session.delete(op)
    db.session.commit()
    return jsonify({"ok": True})


# ── Convertir Lead → Oportunidad ──────────────────────────────────


@oportunidades_bp.route("/from-lead/<uuid:lead_id>", methods=["POST"])
@con_acceso_a_lead()
def from_lead(lead_id):
    """Crea una Oportunidad pre-rellenada con datos del Lead. El body puede
    sobrescribir cualquier campo. Mantiene FK lead_id → traza el origen."""
    from blueprints.leads import puede_ver_lead
    lead = db.session.get(Lead, lead_id)
    # SECURITY-2026-12-05: solo desde un lead que la sesión puede ver.
    if not lead or not puede_ver_lead(lead):
        return jsonify({"error": "Lead no encontrado"}), 404
    data = request.get_json() or {}
    account_id = data.get("account_id") or lead.account_id
    contact_id = data.get("contact_id") or lead.contact_id
    marca_interes = data.get("marca_interes") or lead.marca_interes
    from un_filter import cambio_de_marcas
    marcas_interes = cambio_de_marcas(
        marca_interes, [], data.get("marcas_interes") or list(lead.marcas_interes or []))[0]

    if not _truthy(data.get("allow_duplicate")):
        dup = _find_duplicate_open_opportunity(
            account_id=account_id,
            lead_id=lead.id,
            marca=marca_interes,
            empresa=data.get("empresa") or lead.empresa_nombre,
            sitio=(data.get("sitio") or "").strip() or None,
        )
        if dup:
            return jsonify({
                "error": ("Ya existe una oportunidad abierta para este lead/empresa, "
                          "unidad de negocio y sucursal."),
                "duplicate": dup.to_dict(),
            }), 409

    # Defaults desde el Lead
    valor_inicial = (
        _to_decimal(data.get("valor")) or
        (lead.valor_estimado and Decimal(str(lead.valor_estimado))) or
        Decimal("0")
    )
    monthly = (
        _to_decimal(data.get("monthly_amount")) or
        (lead.precio_unitario and Decimal(str(lead.precio_unitario))) or
        None
    )
    op = Oportunidad(
        nombre=data.get("nombre") or f"{lead.empresa_nombre or lead.nombre} — {lead.marca_interes or ''}".strip(" —"),
        empresa=data.get("empresa") or lead.empresa_nombre,
        contacto_nombre=data.get("contacto_nombre") or lead.nombre,
        contacto_telefono=data.get("contacto_telefono") or lead.telefono,
        contacto_email=data.get("contacto_email"),
        valor=valor_inicial,
        moneda=data.get("moneda") or "MXN",
        fecha_cierre_esperada=_parse_date(data.get("fecha_cierre_esperada")),
        etapa=_parse_etapa(data.get("etapa")) or EtapaOportunidad.CALIFICACION,
        propietario_id=_valid_user_id(
            data.get("propietario_id")
            or (str(lead.usuario_asignado_id) if lead.usuario_asignado_id else None)
            or _current_user_id()
        ),
        marca_interes=marca_interes,
        marcas_interes=marcas_interes,
        estado_cliente=data.get("estado_cliente") or lead.estado_cliente,
        num_sucursales=data.get("num_sucursales") or lead.num_sucursales,
        sitio=(data.get("sitio") or "").strip() or None,
        monthly_amount=monthly,
        sale_type=data.get("sale_type"),
        notas=data.get("notas") or lead.notas,
        lead_id=lead.id,
        account_id=account_id,
        contact_id=contact_id,
    )
    if op.etapa == EtapaOportunidad.CIERRE_GANADO:
        err = _validate_close_amount(op)
        if err:
            db.session.rollback()
            return jsonify({"error": err}), 400
        err = _nace_cerrada_sin_respaldo(_unidades_op(op))
        if err:
            db.session.rollback()
            return jsonify({"error": err, "requiere_evidencia": True,
                            "tipos": CE.TIPOS, "max_tipos": CE.MAX_TIPOS}), 422
    db.session.add(op)
    err = _fuera_del_lead(op)
    if err:
        db.session.rollback()
        return jsonify({"error": err}), 400
    if op.etapa == EtapaOportunidad.CIERRE_GANADO:
        _sync_sale_from_oportunidad(op)
    # Marca lead como convertido subiéndolo de etapa si todavía no llegó
    if lead.etapa_pipeline and lead.etapa_pipeline.value not in ("Cerrado Ganado", "Cerrado Perdido"):
        if lead.etapa_pipeline not in (EtapaPipeline.NEGOCIACION, EtapaPipeline.COTIZACION,
                                         EtapaPipeline.DEMO):
            lead.etapa_pipeline = EtapaPipeline.COTIZACION
    db.session.commit()
    return jsonify(op.to_dict()), 201


# ── Stats ─────────────────────────────────────────────────────────


@oportunidades_bp.route("/stats", methods=["GET"])
def stats():
    base = _apply_upsell_scope(_apply_role_un_scope(_apply_owner_scope(Oportunidad.query)))
    rows = (
        base.with_entities(Oportunidad.etapa, func.count(),
                           func.coalesce(func.sum(Oportunidad.valor), 0))
        .group_by(Oportunidad.etapa).all()
    )
    by_etapa = []
    total_count = 0
    total_valor = 0.0
    for et, c, v in rows:
        by_etapa.append({
            "etapa": et.value if et else "—",
            "count": int(c), "valor": float(v or 0),
            "probabilidad": PROBABILIDAD_OPORTUNIDAD.get(et, 0),
        })
        total_count += int(c)
        total_valor += float(v or 0)

    by_marca = (
        base.with_entities(Oportunidad.marca_interes, func.count(),
                           func.coalesce(func.sum(Oportunidad.valor), 0))
        .filter(Oportunidad.marca_interes.isnot(None))
        .group_by(Oportunidad.marca_interes).all()
    )
    return jsonify({
        "total_count": total_count, "total_valor": total_valor,
        "by_etapa": by_etapa,
        "by_marca": [{"marca": m, "count": int(c), "valor": float(v or 0)}
                      for m, c, v in by_marca],
    })
