# blueprints/auth.py
import os
from functools import wraps
from flask import Blueprint, request, redirect, url_for, session, render_template, jsonify, current_app
from extensions import db
from models import UserCRM

auth_bp = Blueprint("auth", __name__)


FULL_ACCESS_ROLES = {"developer", "super_admin"}
SCOPED_SUPER_ADMIN_ROLES = {
    "super_admin_aromatex",
    "super_admin_pestex",
    "super_admin_comercial",
    "super_admin_nexo",
}
ADMIN_ROLES = FULL_ACCESS_ROLES | SCOPED_SUPER_ADMIN_ROLES
# FEAT-2026-09-02: perfil de análisis comercial. Ve el pipe completo de todas
# las unidades y las pantallas de reporte, pero NO las comisiones: revisa
# ventas, no nómina. Deliberadamente fuera de ADMIN_ROLES, que es lo que
# gobierna el acceso a comisiones (ver leads.py y sales.py).
REPORTES_ROLES = ADMIN_ROLES | {"revision_comercial"}
COMMERCIAL_READ_ROLES = REPORTES_ROLES | {"gerente_comercial_aromatex"}

# FEAT-2026-09-09: infraestructura ≠ dirección comercial.
#
# ADMIN_ROLES mete en la misma bolsa al Super Admin global, al Developer y a
# los cuatro Super Admin con alcance de unidad. Con eso, un Super Admin
# Pestex veía el gasto de APIs y el tablero de proyecto igual que el
# Developer — pantallas que no tienen nada que ver con vender su unidad.
#
# Sistema = quien responde por la plataforma completa. Los Super Admin con
# alcance quedan fuera a propósito.
SISTEMA_ROLES = FULL_ACCESS_ROLES

ROLE_UN_SCOPE = {
    "super_admin_aromatex": ("Aromatex",),
    "super_admin_comercial": ("Aromatex",),
    "gerente_comercial_aromatex": ("Aromatex",),
    "super_admin_pestex": ("Pestex",),
    "super_admin_nexo": ("Nexo",),
}


def rol_norm(value=None):
    """Normaliza roles guardados como texto: 'Super Admin Nexo' -> 'super_admin_nexo'.

    FIX-2026-09-02: también quita acentos. Sin esto 'Revisión Comercial'
    normalizaba a 'revisión_comercial' y no empataba nunca con su clave.
    Ningún rol anterior lleva acentos, así que para ellos no cambia nada.
    """
    import unicodedata
    raw = value if value is not None else session.get("user_rol", "")
    sin_acentos = "".join(
        c for c in unicodedata.normalize("NFD", raw or "")
        if unicodedata.category(c) != "Mn"
    )
    return sin_acentos.lower().replace(" ", "_")


def is_developer_role(role=None):
    return rol_norm(role) == "developer"


def is_full_access_role(role=None):
    return rol_norm(role) in FULL_ACCESS_ROLES


def is_admin_role(role=None):
    return rol_norm(role) in ADMIN_ROLES


def is_reportes_role(role=None):
    """Puede ver reportes y el pipe completo. No implica ver comisiones."""
    return rol_norm(role) in REPORTES_ROLES


def is_commercial_read_role(role=None):
    return rol_norm(role) in COMMERCIAL_READ_ROLES


# FIX-2026-11-30: borrar leads, contactos y empresas no se deshace. Hasta
# ahora cualquier usuario con sesión podía hacerlo. Queda para dirección y
# gerencia; revision_comercial solo lee, así que no entra.
ELIMINAR_ROLES = ADMIN_ROLES | {"gerente_comercial_aromatex"}


def puede_eliminar(role=None):
    return rol_norm(role) in ELIMINAR_ROLES


def guardia_eliminar(que="registros"):
    """403 si quien llama no puede borrar. None si sí puede."""
    if not puede_eliminar():
        return jsonify({"error": f"Solo un gerente o admin puede eliminar {que}. "
                                 "Pídeselo a tu gerente."}), 403
    return None


def is_sistema_role(role=None):
    """¿Puede ver pantallas de infraestructura (costos, proyecto, integraciones)?"""
    return rol_norm(role) in SISTEMA_ROLES


# ── Guardias a nivel blueprint ──────────────────────────────────────
# FEAT-2026-09-09: hasta ahora varios módulos de dirección se "protegían"
# ocultando su enlace en el menú con display:none. Eso es maquillaje: el
# endpoint quedaba abierto a cualquiera con sesión iniciada. Se verificó que
# un Vendedor recibía 200 en /api/savio/subscriptions (ingresos del grupo),
# /api/costs/summary (gasto de infraestructura), /api/scip/...,
# /api/proyecto/items y /api/meta-campaigns/.
#
# Van como before_request del blueprint y no ruta por ruta, para que una
# ruta nueva nazca protegida en vez de olvidada.
def guardia_admin():
    """Datos comerciales de dirección: ingresos, campañas, prospección."""
    if not is_admin_role():
        return jsonify({"error": "No autorizado"}), 403


def guardia_sistema():
    """Infraestructura: costos de APIs, proyecto, integraciones."""
    if not is_sistema_role():
        return jsonify({"error": "No autorizado"}), 403


def allowed_units_for_role(role=None):
    """None = ve todas las UN. Tupla = alcance obligatorio por UN."""
    return ROLE_UN_SCOPE.get(rol_norm(role))


def propios_fuera_de_alcance():
    """usuario_id cuyos leads se muestran aunque caigan fuera de su unidad.

    FIX-2026-11-30: solo para roles acotados por UN. Su alcance no puede
    esconderles lo que tienen asignado: lo daban de alta, lo editaban y
    desaparecía de su pipe. Un filtro de UN que alguien elige a mano sí
    sigue filtrando todo.
    """
    if allowed_units_for_role():
        return session.get("usuario_id")
    return None


def es_lead_propio(lead):
    uid = session.get("usuario_id")
    return bool(uid and lead is not None and lead.usuario_asignado_id
                and str(lead.usuario_asignado_id) == str(uid))


def effective_un_from_request(requested_un=None):
    """UN efectiva para filtrar datos según el rol de sesión.

    Para roles con alcance limitado, ignora cualquier ?un= fuera de su alcance.
    Para Developer/Super Admin legacy, respeta el filtro solicitado.
    """
    allowed = allowed_units_for_role()
    if not allowed:
        return requested_un
    from un_filter import normalizar_un
    requested = normalizar_un(requested_un)
    if requested and requested in allowed:
        return requested
    return allowed[0]


def require_role(roles):
    """
    Decorador para proteger rutas por rol.
    Uso: @require_role(['super_admin'])
    """
    def decorator(f):
        @wraps(f)
        def wrapper(*args, **kwargs):
            normalized_roles = {rol_norm(r) for r in roles}
            current = rol_norm()
            allowed = current in normalized_roles
            # Compatibilidad: las rutas legacy @require_role(["super_admin"])
            # aceptan Developer y los cuatro Super Admin segmentados.
            if not allowed and "super_admin" in normalized_roles:
                allowed = is_admin_role()
            # @require_role(["reportes"]) = admins + el perfil de análisis
            # comercial. Se usa en las pantallas de reporte, que no muestran
            # comisiones; no sirve para proteger nada de dinero.
            if not allowed and "reportes" in normalized_roles:
                allowed = is_reportes_role()
            if not allowed:
                return jsonify({"error": "No autorizado", "rol_requerido": roles}), 403
            return f(*args, **kwargs)
        return wrapper
    return decorator


# SECURITY-2026-12-05: id que no corresponde a ningún vendedor. Lo recibe
# quien no es de dirección y no tiene vendedor vinculado: filtra a nada.
SIN_VENDEDOR = "00000000-0000-0000-0000-000000000000"


def get_vendedor_filter():
    """
    Retorna el usuario_id del vendedor logueado para filtrar queries.
    Si es un rol de lectura comercial (dirección/gerencia), retorna None (ve todo).

    SECURITY-2026-12-05: un rol que no es de dirección y no tiene vendedor
    vinculado (usuario_id vacío en la sesión) recibía None, que en todo el
    código significa "ve todo": veía, movía y cerraba los leads del equipo
    entero. Ahora recibe SIN_VENDEDOR, que no empata con ningún lead.
    Oportunidades ya lo hacía bien por su cuenta (_apply_role_scope).
    """
    if is_commercial_read_role():
        return None
    return session.get("usuario_id") or SIN_VENDEDOR


# SECURITY-2026-12-05: reasignar un lead cambia de quién es la comisión.
# El PUT lo permitía a cualquier usuario con sesión, aunque el menú solo lo
# ofrecía a dirección. Misma lista que puede borrar: dirección y gerencia;
# revision_comercial solo lee.
REASIGNAR_ROLES = ADMIN_ROLES | {"gerente_comercial_aromatex"}


def puede_reasignar(role=None):
    return rol_norm(role) in REASIGNAR_ROLES


def is_kam():
    """Retorna True si el usuario logueado es KAM."""
    return session.get("user_rol", "").upper() == "KAM"


def _lead_login_destination(value):
    """Solo conserva enlaces internos a un lead, nunca destinos externos."""
    import uuid
    from urllib.parse import urlsplit, parse_qs
    if not value:
        return "/"
    try:
        url = urlsplit(value)
        if url.scheme or url.netloc or url.path != "/":
            return "/"
        lead = parse_qs(url.query).get("lead", [None])[0]
        return "/?lead=" + str(uuid.UUID(lead)) if lead else "/"
    except (ValueError, TypeError, AttributeError):
        return "/"


@auth_bp.route("/login", methods=["GET"])
def login_page():
    if session.get("user_id"):
        return redirect(_lead_login_destination(request.args.get("next")))
    return render_template("auth/login.html")


@auth_bp.route("/login", methods=["POST"])
def login():
    data = request.form
    correo = (data.get("correo") or "").strip().lower()
    password = data.get("password") or ""

    user = UserCRM.query.filter(
        db.func.lower(UserCRM.correo) == correo,
        UserCRM.activo.is_(True),
    ).first()

    if not user or not user.check_password(password):
        return render_template("auth/login.html", error="Correo o contraseña incorrectos")

    session.permanent = True
    session["user_id"] = str(user.id)
    session["user_nombre"] = user.nombre
    session["user_correo"] = user.correo
    session["user_rol"] = user.rol.value
    session["usuario_id"] = str(user.usuario_id) if user.usuario_id else None

    from actividad import log_actividad
    log_actividad("login", "usuario", user.id, f"{user.nombre} ({user.correo})")

    # KAMs van directo al CS Dashboard
    if user.rol.value.upper() == "KAM":
        return redirect("/cs/")
    return redirect(_lead_login_destination(request.form.get("next")))


@auth_bp.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("auth.login_page"))


@auth_bp.route("/api/me")
def me():
    if not session.get("user_id"):
        return jsonify({"error": "No autenticado"}), 401
    return jsonify({
        "id": session["user_id"],
        "nombre": session["user_nombre"],
        "correo": session["user_correo"],
        "rol": session["user_rol"],
        "usuario_id": session.get("usuario_id"),
    })


# ──────────────────────────────────────────────
# Google SSO
# ──────────────────────────────────────────────
GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_URL = "https://www.googleapis.com/oauth2/v3/userinfo"
ALLOWED_DOMAIN = "grupoavantex.com"


@auth_bp.route("/auth/google")
def google_login():
    """Inicia flujo OAuth 2.0 con Google."""
    import secrets
    import urllib.parse
    session["lead_login_next"] = _lead_login_destination(request.args.get("next"))

    client_id = os.getenv("GOOGLE_CLIENT_ID", "")
    if not client_id:
        return render_template("auth/login.html", error="Google SSO no configurado.")

    state = secrets.token_urlsafe(16)
    session["oauth_state"] = state

    redirect_uri = os.getenv(
        "GOOGLE_REDIRECT_URI",
        "https://leads-manager-avantex.onrender.com/auth/google/callback",
    )

    params = urllib.parse.urlencode({
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": "openid email profile",
        "state": state,
        "hd": ALLOWED_DOMAIN,  # hint: solo cuentas @grupoavantex.com
        "access_type": "online",
        "prompt": "select_account",
    })

    return redirect(f"{GOOGLE_AUTH_URL}?{params}")


@auth_bp.route("/auth/google/callback")
def google_callback():
    """Maneja el callback de Google OAuth 2.0."""
    import requests as http

    # Verificar state CSRF
    state = request.args.get("state", "")
    if state != session.pop("oauth_state", None):
        return render_template("auth/login.html", error="Error de seguridad en SSO. Intenta de nuevo.")

    error = request.args.get("error")
    if error:
        return render_template("auth/login.html", error=f"Google rechazó el acceso: {error}")

    code = request.args.get("code")
    if not code:
        return render_template("auth/login.html", error="No se recibió código de Google.")

    client_id = os.getenv("GOOGLE_CLIENT_ID", "")
    client_secret = os.getenv("GOOGLE_CLIENT_SECRET", "")
    redirect_uri = os.getenv(
        "GOOGLE_REDIRECT_URI",
        "https://leads-manager-avantex.onrender.com/auth/google/callback",
    )

    # Intercambiar code por tokens
    token_resp = http.post(GOOGLE_TOKEN_URL, data={
        "code": code,
        "client_id": client_id,
        "client_secret": client_secret,
        "redirect_uri": redirect_uri,
        "grant_type": "authorization_code",
    }, timeout=10)

    if not token_resp.ok:
        return render_template("auth/login.html", error="Error al obtener token de Google.")

    access_token = token_resp.json().get("access_token")

    # Obtener datos del usuario
    userinfo_resp = http.get(
        GOOGLE_USERINFO_URL,
        headers={"Authorization": f"Bearer {access_token}"},
        timeout=10,
    )
    if not userinfo_resp.ok:
        return render_template("auth/login.html", error="No se pudo obtener información del usuario.")

    info = userinfo_resp.json()
    correo = (info.get("email") or "").lower()
    nombre = info.get("name") or correo

    # Validar dominio
    if not correo.endswith(f"@{ALLOWED_DOMAIN}"):
        return render_template(
            "auth/login.html",
            error=f"Solo se permiten cuentas @{ALLOWED_DOMAIN}.",
        )

    # Buscar usuario existente en CRM
    user = UserCRM.query.filter(
        db.func.lower(UserCRM.correo) == correo,
        UserCRM.activo.is_(True),
    ).first()

    if not user:
        return render_template(
            "auth/login.html",
            error=f"El correo {correo} no tiene acceso al CRM. Contacta al administrador.",
        )

    # Crear sesión
    session.permanent = True
    session["user_id"] = str(user.id)
    session["user_nombre"] = user.nombre
    session["user_correo"] = user.correo
    session["user_rol"] = user.rol.value
    session["usuario_id"] = str(user.usuario_id) if user.usuario_id else None

    from actividad import log_actividad
    log_actividad("login_google", "usuario", user.id, f"{user.nombre} ({user.correo}) via Google SSO")

    if user.rol.value.upper() == "KAM":
        return redirect("/cs/")
    return redirect(_lead_login_destination(session.pop("lead_login_next", None)))


# ─── Backup manual (admin) ──────────────────────────────────────────
@auth_bp.route("/api/admin/backup-now", methods=["POST"])
@require_role(["super_admin"])
def trigger_backup_now():
    """Dispara el backup diario inmediatamente. Útil para verificar config
    sin esperar al cron de las 3am. SECURITY-2026-06-24."""
    from backups import ejecutar_backup
    result = ejecutar_backup()
    return jsonify(result)
