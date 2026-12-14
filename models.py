# models.py
import enum
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal

from werkzeug.security import generate_password_hash, check_password_hash
from sqlalchemy import inspect
from sqlalchemy.orm.base import NO_VALUE
from sqlalchemy.dialects.postgresql import UUID, ARRAY, JSONB
from extensions import db


# ──────────────────────────────────────────────
# Enums
# ──────────────────────────────────────────────
class RolComercial(enum.Enum):
    GERENTE_VENTAS   = "Gerente de Ventas"
    LIDER_COMERCIAL  = "Líder Comercial"
    ASESOR_COMERCIAL = "Asesor Comercial"
    SDR              = "SDR"
    # FEAT-2026-10-16: persona de la empresa que recomienda desde campo. No
    # vende ni recibe leads (en_turno=False); existe como perfil para que
    # pueda cobrar la etapa "prospectar" de lo que recomienda. Se le
    # reconoce por su celular (telefono_whatsapp).
    TECNICO          = "Técnico"


class OrigenLead(enum.Enum):
    META_ADS          = "Meta Ads"
    WHATSAPP_ORGANICO = "WhatsApp Organico"
    WEB               = "Web"
    PROSPECCION       = "Prospeccion"
    UPSELLING         = "Upselling"
    CROSS_SELLING     = "Cross-selling"
    # FEAT-2026-10-16: un técnico detectó la necesidad en una visita.
    REFERIDO_OPERACIONES = "Referido operaciones"
    GOOGLE_ADS        = "Google Ads"       # FEAT-2026-12-14: formulario dentro del anuncio


class EtapaPipeline(enum.Enum):
    NUEVO_LEAD     = "Nuevo Lead"
    CONTACTO_1     = "1er Contacto"
    CONTACTO_2     = "2do Contacto"
    CONTACTO_3     = "3er Contacto"
    CONTACTO_4     = "4to Contacto"
    PRESENTACION   = "Presentación"
    COTIZACION     = "Cotización"
    DEMO           = "Demo"
    NEGOCIACION    = "Negociación"
    CIERRE_GANADO  = "Cerrado Ganado"
    CIERRE_PERDIDO = "Cerrado Perdido"


class EtapaOportunidad(enum.Enum):
    """Etapas de una oportunidad (deal pre-cierre). Cada etapa tiene una
    probabilidad implícita usada en forecasting (valor ponderado del pipe)."""
    CALIFICACION   = "Calificación"
    ANALISIS       = "Análisis"
    PROPUESTA      = "Propuesta"
    NEGOCIACION    = "Negociación"
    CIERRE_GANADO  = "Cerrado Ganado"
    CIERRE_PERDIDO = "Cerrado Perdido"


# Probabilidad default por etapa de oportunidad — usado en weighted pipeline.
PROBABILIDAD_OPORTUNIDAD = {
    EtapaOportunidad.CALIFICACION:   10,
    EtapaOportunidad.ANALISIS:       25,
    EtapaOportunidad.PROPUESTA:      50,
    EtapaOportunidad.NEGOCIACION:    75,
    EtapaOportunidad.CIERRE_GANADO:  100,
    EtapaOportunidad.CIERRE_PERDIDO: 0,
}


class DireccionMensaje(enum.Enum):
    ENTRANTE         = "Entrante"
    SALIENTE_VENDEDOR = "Saliente_Vendedor"
    SALIENTE_BOT     = "Saliente_Bot"


class PlataformaAds(enum.Enum):
    FACEBOOK  = "Facebook"
    INSTAGRAM = "Instagram"
    GOOGLE    = "Google"
    TIKTOK    = "TikTok"
    OTRO      = "Otro"


class RolCRM(enum.Enum):
    DEVELOPER = "Developer"
    SUPER_ADMIN = "Super Admin"
    SUPER_ADMIN_AROMATEX = "Super Admin Aromatex"
    SUPER_ADMIN_PESTEX = "Super Admin Pestex"
    SUPER_ADMIN_COMERCIAL = "Super Admin Comercial"
    SUPER_ADMIN_NEXO = "Super Admin Nexo"
    GERENTE_COMERCIAL_AROMATEX = "Gerente Comercial Aromatex"
    # FEAT-2026-09-02: análisis comercial. Reportes y pipe completo de todas
    # las unidades, sin acceso a comisiones.
    REVISION_COMERCIAL = "Revisión Comercial"
    VENDEDOR    = "Vendedor"
    KAM         = "KAM"


class TipoProyecto(enum.Enum):
    AVANCE = "avance"
    IDEA   = "idea"
    NOTA   = "nota"


# ──────────────────────────────────────────────
# Helpers
# ──────────────────────────────────────────────
def _utcnow():
    return datetime.now(timezone.utc)


def _genuuid():
    return uuid.uuid4()


# ──────────────────────────────────────────────
# Tabla: usuarios (perfil comercial de vendedores)
# ──────────────────────────────────────────────
class Usuario(db.Model):
    __tablename__ = "usuarios"

    id = db.Column(UUID(as_uuid=True), primary_key=True, default=_genuuid)
    nombre = db.Column(db.String(150), nullable=False)
    telefono_whatsapp = db.Column(db.String(30), nullable=True)
    rol_comercial = db.Column(
        db.Enum(RolComercial, name="rol_comercial_enum",
                values_callable=lambda e: [x.value for x in e]),
        nullable=False, default=RolComercial.ASESOR_COMERCIAL,
    )
    especialidad_marca = db.Column(
        ARRAY(db.String(80)), nullable=False, default=list, server_default="{}",
    )
    ultimo_lead_asignado = db.Column(db.DateTime(timezone=True), nullable=True)
    en_turno = db.Column(db.Boolean, default=True, nullable=False)
    # FEAT-2026-08-21: el tabulador de comisiones por etapa aplica solo a
    # quien tenga este perfil. Se asigna a mano, no se infiere de las marcas:
    # tener Aromatex + Aromatex Home no vuelve multi-UN a nadie.
    perfil_multi_un = db.Column(db.Boolean, default=False, nullable=False)
    baileys_session = db.Column(db.String(50), nullable=True)  # ej: "janeth", "azael" — para /scan/{session}
    zona_cobertura = db.Column(ARRAY(db.String(80)), nullable=False, default=list, server_default="{}")  # ej: {"Nuevo León", "Tamaulipas"}
    gmail_address = db.Column(db.String(200), nullable=True)  # Gmail corp para monitoreo (gmail_monitor.py)
    email_signature = db.Column(db.Text, nullable=True)
    gmail_backfilled_at = db.Column(db.DateTime(timezone=True), nullable=True)  # backfill de OUT (enviados)
    # FEAT-2026-07-07: backfill separado de recibidos (IN)
    gmail_backfilled_in_at = db.Column(db.DateTime(timezone=True), nullable=True)
    # FEAT-2026-07-08: privacidad de correos — si está seteado, SOLO ese
    # users_crm.id puede ver los correos de este vendedor. NULL = todos los
    # super_admin ven (comportamiento default).
    correos_visibles_para_user_id = db.Column(
        UUID(as_uuid=True), db.ForeignKey("users_crm.id"), nullable=True,
    )

    # Relaciones
    leads = db.relationship("Lead", back_populates="usuario_asignado", lazy="dynamic",
                            foreign_keys="Lead.usuario_asignado_id")
    estados_bot = db.relationship("EstadoBotInterno", back_populates="usuario", lazy="dynamic")
    metas = db.relationship("MetaVendedor", back_populates="usuario", lazy="dynamic")

    def __repr__(self):
        return f"<Usuario {self.nombre}>"

    def to_dict(self):
        return {
            "id": str(self.id),
            "nombre": self.nombre,
            "telefono_whatsapp": self.telefono_whatsapp,
            "rol_comercial": self.rol_comercial.value if self.rol_comercial else None,
            "especialidad_marca": self.especialidad_marca or [],
            "ultimo_lead_asignado": self.ultimo_lead_asignado.isoformat() if self.ultimo_lead_asignado else None,
            "en_turno": self.en_turno,
            "perfil_multi_un": bool(self.perfil_multi_un),
            "baileys_session": self.baileys_session,
            "zona_cobertura": self.zona_cobertura or [],
            "gmail_address": self.gmail_address,
            "email_signature": self.email_signature,
        }


# ──────────────────────────────────────────────
# Tabla: leads
# ──────────────────────────────────────────────
class Lead(db.Model):
    __tablename__ = "leads"

    id = db.Column(UUID(as_uuid=True), primary_key=True, default=_genuuid)
    # FEAT-2026-06-29: telefono ya NO es unique. Un cliente puede tener N
    # leads (recurrente + eventual + repetidas). Index para performance.
    # FEAT-2026-08-25: el teléfono deja de ser obligatorio. A veces solo se
    # tiene el correo (ferias, formularios web, listas compradas). Se exige
    # que venga al menos uno de los dos; eso se valida al crear, no aquí.
    telefono = db.Column(db.String(30), nullable=True, index=True)
    email = db.Column(db.String(200), nullable=True, index=True)
    nombre = db.Column(db.String(200), nullable=True)
    origen = db.Column(
        db.Enum(OrigenLead, name="origen_lead_enum",
                values_callable=lambda e: [x.value for x in e]),
        nullable=True,
    )
    # marca_interes = la unidad DUEÑA del trato. Es la que manda para comisión,
    # metas y reporteo, porque todo eso se calcula contra una sola unidad.
    marca_interes = db.Column(db.String(80), nullable=True)
    # FEAT-2026-08-25: leads multi UN. Todas las unidades en juego, incluida la
    # dueña. Un lead de Aromatex+Pestex aparece en las dos vistas del pipe.
    marcas_interes = db.Column(ARRAY(db.String(80)), nullable=False,
                               default=list, server_default="{}")
    etapa_pipeline = db.Column(
        db.Enum(EtapaPipeline, name="etapa_pipeline_enum",
                values_callable=lambda e: [x.value for x in e]),
        nullable=False, default=EtapaPipeline.NUEVO_LEAD,
    )

    # Cotizacion
    cantidad_productos = db.Column(db.Integer, nullable=True)
    precio_unitario = db.Column(db.Numeric(14, 2), nullable=True)
    valor_estimado = db.Column(db.Numeric(14, 2), nullable=True)
    motivo_perdida = db.Column(db.Text, nullable=True)

    # Seguimiento y clasificacion
    tipo_cliente = db.Column(
        db.Text, nullable=True,
        # FIX-2026-06-23: CHECK constraint que matchea la regla ya existente
        # en BD (leads_tipo_cliente_check). Declararla en el modelo evita
        # que un INSERT desde código no-Flask (script, otra app) pase un
        # valor inválido. Si en algún momento se borra de BD, se recrea
        # automáticamente desde el modelo.
    )
    __table_args__ = (
        db.CheckConstraint(
            "tipo_cliente IS NULL OR tipo_cliente IN ('Recurrente', 'Eventual')",
            name="leads_tipo_cliente_check",
        ),
    )
    tipo_venta = db.Column(db.String(40), nullable=True)  # Eventual / Recurrente
    fecha_ultimo_contacto = db.Column(db.DateTime(timezone=True), default=_utcnow)
    # FEAT-2026-12-04: qué sigue con este lead; la fecha es proximo_contacto.
    proximo_paso = db.Column(db.Text, nullable=True)
    proximo_contacto = db.Column(db.DateTime(timezone=True), nullable=True)
    en_nurturing = db.Column(db.Boolean, default=False, nullable=False)
    respondio_ultimo_contacto = db.Column(db.Boolean, default=False, nullable=False)

    # ICP (Ideal Customer Profile)
    icp_score = db.Column(db.Integer, nullable=True)
    icp_nivel = db.Column(db.Text, nullable=True)
    num_sucursales = db.Column(db.Integer, nullable=True)
    tipo_industria = db.Column(db.Text, nullable=True)
    tamano_empresa = db.Column(db.Text, nullable=True)
    estado_cliente = db.Column(db.String(100), nullable=True)  # Estado normalizado (ej: "Nuevo León")
    empresa_nombre = db.Column(db.String(200), nullable=True)  # Nombre de la empresa (del bot) — legacy, se reemplaza por account_id
    notas = db.Column(db.Text, nullable=True)  # Información importante / contexto libre del lead

    # Account + Contact (Fase 3)
    account_id = db.Column(UUID(as_uuid=True), db.ForeignKey("accounts.id", ondelete="SET NULL"), nullable=True, index=True)
    contact_id = db.Column(UUID(as_uuid=True), db.ForeignKey("contacts.id", ondelete="SET NULL"), nullable=True, index=True)

    # FK → usuarios
    usuario_asignado_id = db.Column(
        UUID(as_uuid=True), db.ForeignKey("usuarios.id"), nullable=True
    )
    usuario_asignado = db.relationship("Usuario", back_populates="leads",
                                       foreign_keys=[usuario_asignado_id])

    # FEAT-2026-10-16: quién recomendó la oportunidad desde /recomendar.
    # Nombre y celular tal como los escribió: puede ser cualquiera de la
    # empresa. referido_por_id se llena cuando ese celular es de alguien
    # registrado en Técnicos, al recomendar o al registrarlo después. Queda
    # aparte de la atribución de comisión, que dirección puede corregir.
    referido_nombre = db.Column(db.String(150), nullable=True)
    referido_telefono = db.Column(db.String(30), nullable=True)
    referido_por_id = db.Column(UUID(as_uuid=True), db.ForeignKey("usuarios.id"),
                                nullable=True, index=True)
    referido_por = db.relationship("Usuario", foreign_keys=[referido_por_id])

    # Cierre / Facturación (se llena cuando el vendedor mueve a Cerrado Ganado)
    factura_numero = db.Column(db.String(60), nullable=True)   # ej. "A-12345"
    factura_fecha  = db.Column(db.Date, nullable=True)
    factura_monto  = db.Column(db.Numeric(14, 2), nullable=True)  # monto real del cierre (puede diferir de valor_estimado)
    factura_notas  = db.Column(db.Text, nullable=True)         # forma de pago, condiciones, etc.
    factura_registrada_at = db.Column(db.DateTime(timezone=True), nullable=True)

    # FIX-2026-09-09: fecha en que el lead se cerró (ganado o perdido).
    #
    # No existía, y por eso Metas y Dashboard medían el mes con
    # fecha_creacion: la fecha en que ENTRÓ el lead, no en que se vendió. Un
    # trato que entra en julio y cierra en septiembre se contaba en julio, así
    # que el avance mensual que veía el vendedor no era el suyo. Comisiones no
    # tenía el problema porque usa Sale.closed_at.
    #
    # Se llena en las tres puertas de cierre y se rellenó hacia atrás desde
    # Sale.closed_at, que es la misma fecha que usa el cálculo de comisiones.
    fecha_cierre = db.Column(db.DateTime(timezone=True), nullable=True, index=True)

    # Metadatos Meta Ads
    meta_lead_id = db.Column(db.String(100), unique=True, nullable=True)
    # FEAT-2026-12-14: leads del formulario dentro de anuncios de Google Ads.
    google_lead_id = db.Column(db.String(100), unique=True, nullable=True)
    google_campaign_id = db.Column(db.String(40), nullable=True)
    # FEAT-2026-12-14: id del envío de un formulario web que manda en varias
    # partes (perfil olfativo: "lead" y luego "complete"), para no duplicar.
    web_lead_id = db.Column(db.String(100), unique=True, nullable=True)
    meta_form_id = db.Column(db.String(100), nullable=True)
    meta_ad_id = db.Column(db.String(100), nullable=True)
    meta_campaign = db.Column(db.String(200), nullable=True)

    # FEAT-2026-09-29: identificadores de Shopify (tienda Weldu -> UN Weldex).
    # Tres y no uno porque un mismo lead los va acumulando: primero abandona
    # un checkout, luego se da de alta como cliente y al final compra. Con un
    # solo campo, el segundo evento pisaria al primero y se perderia el rastro.
    shopify_customer_id = db.Column(db.String(64), nullable=True, index=True)
    shopify_checkout_id = db.Column(db.String(64), nullable=True, index=True)
    shopify_order_id    = db.Column(db.String(64), nullable=True, index=True)

    # Bot presales
    bot_step = db.Column(db.String(30), nullable=True)  # waiting_name, waiting_empresa, waiting_sucursales, waiting_servicio, transferred, None

    # Timestamps
    fecha_creacion = db.Column(db.DateTime(timezone=True), default=_utcnow, nullable=False)
    fecha_actualizacion = db.Column(db.DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False)

    # Relaciones
    mensajes = db.relationship("MensajeWhatsapp", back_populates="lead", order_by="MensajeWhatsapp.timestamp", lazy="dynamic")
    # Relación a Conversacion deshabilitada — la tabla `conversaciones` en
    # Supabase es legacy de otro sistema (chat externo) y no matchea este
    # modelo. Reactivar solo si se crea la tabla correcta o se renombra.
    # conversaciones = db.relationship("Conversacion", back_populates="lead", lazy="dynamic")
    cotizaciones_rel = db.relationship("Cotizacion", back_populates="lead", lazy="dynamic")

    def __repr__(self):
        return f"<Lead {self.nombre} | {self.telefono}>"

    @property
    def valor_calculado(self):
        # FIX-2026-06-30: priorizar factura_monto cuando exista. Antes el
        # kanban en Cerrado Ganado mostraba el valor_estimado (lo
        # proyectado) en vez de lo realmente facturado, causando que la
        # suma del pipeline no cuadrara con las metas Rec+Ev.
        if self.factura_monto:
            return self.factura_monto
        if self.cantidad_productos and self.precio_unitario:
            return self.cantidad_productos * self.precio_unitario
        return self.valor_estimado

    @property
    def meta_campaign_info(self):
        """Devuelve dict con nombre y unidad de la campaña Meta (resuelto via
        registry), o None si la campaña no está registrada."""
        if not self.meta_campaign:
            return None
        try:
            import meta_campaign_registry
            return meta_campaign_registry.lookup(self.meta_campaign)
        except Exception:
            return None

    def to_dict(self):
        vendedor = self.usuario_asignado.to_dict() if self.usuario_asignado else None
        ultimo_msg = self.mensajes.order_by(MensajeWhatsapp.timestamp.desc()).first()
        valor = self.valor_calculado

        # Resolver nombre + unidad de la campaña Meta desde el registry
        meta_campaign_nombre = None
        meta_campaign_unit = None
        if self.meta_campaign:
            try:
                import meta_campaign_registry
                _meta = meta_campaign_registry.lookup(self.meta_campaign)
                if _meta:
                    meta_campaign_nombre = _meta.get("nombre")
                    meta_campaign_unit = _meta.get("unidad")
            except Exception:
                pass

        return {
            "id": str(self.id),
            "telefono": self.telefono,
            "email": self.email,
            "nombre": self.nombre,
            "origen": self.origen.value if self.origen else None,
            "marca_interes": self.marca_interes,
            # Siempre trae al menos la unidad dueña, aunque la columna esté vacía
            # (leads creados antes de que existieran los multi UN).
            "marcas_interes": list(self.marcas_interes or
                                   ([self.marca_interes] if self.marca_interes else [])),
            "es_multi_un": len(self.marcas_interes or []) > 1,
            "etapa_pipeline": self.etapa_pipeline.value,
            "cantidad_productos": self.cantidad_productos,
            "precio_unitario": float(self.precio_unitario) if self.precio_unitario else None,
            "valor_estimado": float(valor) if valor else None,
            "motivo_perdida": self.motivo_perdida,
            "tipo_cliente": self.tipo_cliente,
            "fecha_ultimo_contacto": self.fecha_ultimo_contacto.isoformat() if self.fecha_ultimo_contacto else None,
            "proximo_contacto": self.proximo_contacto.isoformat() if self.proximo_contacto else None,
            "proximo_paso": self.proximo_paso,
            "en_nurturing": self.en_nurturing,
            "respondio_ultimo_contacto": self.respondio_ultimo_contacto,
            "icp_score": self.icp_score,
            "icp_nivel": self.icp_nivel,
            "num_sucursales": self.num_sucursales,
            "tipo_industria": self.tipo_industria,
            "tamano_empresa": self.tamano_empresa,
            "notas": self.notas,
            "tipo_venta": self.tipo_venta,
            "empresa_nombre": self.empresa_nombre,
            "account_id": str(self.account_id) if self.account_id else None,
            "contact_id": str(self.contact_id) if self.contact_id else None,
            "factura_numero":        self.factura_numero,
            "factura_fecha":         self.factura_fecha.isoformat() if self.factura_fecha else None,
            "factura_monto":         float(self.factura_monto) if self.factura_monto is not None else None,
            "factura_notas":         self.factura_notas,
            "factura_registrada_at": self.factura_registrada_at.isoformat() if self.factura_registrada_at else None,
            "meta_lead_id": self.meta_lead_id,
            "meta_form_id": self.meta_form_id,
            "meta_ad_id": self.meta_ad_id,
            "meta_campaign": self.meta_campaign,
            "meta_campaign_nombre": meta_campaign_nombre,
            "meta_campaign_unit": meta_campaign_unit,
            "usuario_asignado": vendedor,
            "referido_por": self.referido_nombre or (self.referido_por.nombre if self.referido_por else None),
            "fecha_creacion": self.fecha_creacion.isoformat(),
            "fecha_cierre": self.fecha_cierre.isoformat() if self.fecha_cierre else None,
            "fecha_actualizacion": self.fecha_actualizacion.isoformat(),
            "ultimo_mensaje": ultimo_msg.to_dict() if ultimo_msg else None,
        }


# ──────────────────────────────────────────────
# Tabla: mensajes_whatsapp (historial viejo)
# ──────────────────────────────────────────────
@db.event.listens_for(Lead.etapa_pipeline, "set")
def _sella_fecha_cierre(target, value, oldvalue, initiator):
    """Sella fecha_cierre cuando el lead entra a una etapa cerrada.

    Va como listener del atributo y no dentro de cada endpoint porque hay
    CUATRO puertas al cierre —/mover, PUT, /cerrar y el arrastre desde una
    Oportunidad ganada— y una quinta que se agregue mañana nacería sin fecha.
    Aquí es imposible olvidarla.

    Solo sella la PRIMERA vez: reabrir y volver a cerrar no reescribe la fecha
    original, que es la que ya se usó para pagar comisión.
    """
    cerradas = (EtapaPipeline.CIERRE_GANADO, EtapaPipeline.CIERRE_PERDIDO)
    era_cerrada = oldvalue in cerradas if oldvalue not in (None, NO_VALUE) else False
    if value in cerradas and not era_cerrada and not getattr(target, "fecha_cierre", None):
        target.fecha_cierre = _utcnow()


# FEAT-2026-12-04: canales con los que un vendedor registra un contacto.
CANALES_CONTACTO = ("llamada", "whatsapp", "correo", "visita", "otro")


class LeadContacto(db.Model):
    """Un contacto con el cliente que el vendedor registró (cualquier canal).

    Es el historial del lead: lo lee el panel, la ayuda de IA y los correos
    de seguimiento. Se borra junto con el lead.
    """
    __tablename__ = "lead_contactos"
    __table_args__ = (
        db.CheckConstraint(
            "canal in ('llamada','whatsapp','correo','visita','otro')",
            name="lead_contactos_canal_check"),
        db.Index("ix_lead_contactos_lead_fecha", "lead_id", db.text("fecha desc")),
    )

    id = db.Column(UUID(as_uuid=True), primary_key=True, default=_genuuid)
    lead_id = db.Column(UUID(as_uuid=True), db.ForeignKey("leads.id", ondelete="CASCADE"),
                        nullable=False)
    usuario_id = db.Column(UUID(as_uuid=True), db.ForeignKey("usuarios.id"), nullable=True)
    canal = db.Column(db.String(20), nullable=False)
    resumen = db.Column(db.Text, nullable=False)
    proximo_paso = db.Column(db.Text, nullable=True)
    proximo_contacto = db.Column(db.DateTime(timezone=True), nullable=True)
    fecha = db.Column(db.DateTime(timezone=True), default=_utcnow, nullable=False,
                      server_default=db.func.now())

    usuario = db.relationship("Usuario", foreign_keys=[usuario_id])

    def to_dict(self):
        return {
            "id": str(self.id),
            "lead_id": str(self.lead_id),
            "usuario_id": str(self.usuario_id) if self.usuario_id else None,
            "usuario_nombre": self.usuario.nombre if self.usuario else None,
            "canal": self.canal,
            "resumen": self.resumen,
            "proximo_paso": self.proximo_paso,
            "proximo_contacto": self.proximo_contacto.isoformat() if self.proximo_contacto else None,
            "fecha": self.fecha.isoformat() if self.fecha else None,
        }



class GoogleAdsConexion(db.Model):
    """FEAT-2026-12-14: una conexión = una clave que se pega en el formulario de
    un anuncio de Google Ads. Define la unidad de los leads que llegan con ella.
    La clave se guarda con hash: se muestra completa una sola vez."""
    __tablename__ = "google_ads_conexiones"

    id = db.Column(UUID(as_uuid=True), primary_key=True, default=_genuuid)
    nombre = db.Column(db.String(200), nullable=False)
    marca = db.Column(db.String(80), nullable=False)
    clave_hash = db.Column(db.String(64), nullable=False, unique=True)
    clave_fin = db.Column(db.String(8), nullable=False)          # últimos caracteres, para reconocerla
    activa = db.Column(db.Boolean, nullable=False, default=True, server_default="true")
    leads_recibidos = db.Column(db.Integer, nullable=False, default=0, server_default="0")
    ultimo_lead_at = db.Column(db.DateTime(timezone=True), nullable=True)
    ultima_prueba_at = db.Column(db.DateTime(timezone=True), nullable=True)
    fecha_creacion = db.Column(db.DateTime(timezone=True), default=_utcnow, nullable=False,
                               server_default=db.func.now())

    def to_dict(self):
        iso = lambda d: d.isoformat() if d else None
        return {"id": str(self.id), "nombre": self.nombre, "marca": self.marca,
                "clave_fin": self.clave_fin, "activa": self.activa,
                "leads_recibidos": self.leads_recibidos,
                "ultimo_lead_at": iso(self.ultimo_lead_at),
                "ultima_prueba_at": iso(self.ultima_prueba_at),
                "fecha_creacion": iso(self.fecha_creacion)}

class MetaFormulario(db.Model):
    """FIX-2026-12-04: unidad de cada formulario de Meta Lead Ads.

    Meta no manda el ID de campaña en los leads, así que el registro de
    campañas (meta_campaigns) no aplicaba y los leads entraban sin unidad.
    El formulario sí llega siempre: con esto cada lead toma su unidad.
    """
    __tablename__ = "meta_formularios"

    form_id = db.Column(db.String(40), primary_key=True)
    marca = db.Column(db.String(80), nullable=False)
    fecha_creacion = db.Column(db.DateTime(timezone=True), default=_utcnow, nullable=False,
                               server_default=db.func.now())

    def to_dict(self):
        return {"form_id": self.form_id, "marca": self.marca}

class MensajeWhatsapp(db.Model):
    __tablename__ = "mensajes_whatsapp"

    id = db.Column(UUID(as_uuid=True), primary_key=True, default=_genuuid)
    lead_id = db.Column(UUID(as_uuid=True), db.ForeignKey("leads.id"), nullable=False)
    lead = db.relationship("Lead", back_populates="mensajes")
    direccion = db.Column(
        db.Enum(DireccionMensaje, name="direccion_mensaje_enum",
                values_callable=lambda e: [x.value for x in e]),
        nullable=False,
    )
    contenido = db.Column(db.Text, nullable=False)
    meta_message_id = db.Column(db.String(100), unique=True, nullable=True)
    timestamp = db.Column(db.DateTime(timezone=True), default=_utcnow, nullable=False)

    def __repr__(self):
        return f"<Mensaje [{self.direccion.value}] lead={self.lead_id}>"

    def to_dict(self):
        return {
            "id": str(self.id),
            "lead_id": str(self.lead_id),
            "direccion": self.direccion.value,
            "contenido": self.contenido,
            "meta_message_id": self.meta_message_id,
            "timestamp": self.timestamp.isoformat(),
        }


# ──────────────────────────────────────────────
# NOTA: clase Conversacion eliminada.
#
# La tabla `conversaciones` en la DB de Supabase pertenece a un sistema
# legacy (Baileys / chat externo) con schema completamente distinto:
#   telefono, modo, agente, nombre_cliente, empresa_cliente,
#   etiqueta, agente_asignado, prioridad_cliente, folio_activo, updated_at
# No tiene `id` ni `lead_id`, así que el modelo SQLAlchemy original
# nunca pudo funcionar — y rompía el delete de leads porque el ORM
# walke la relación Lead.conversaciones al hacer cascade-check.
#
# Si en el futuro se quiere historial de chat propio del CRM, crear
# una tabla nueva (ej. `crm_conversaciones`) con otro nombre y declarar
# el modelo acá.
# ──────────────────────────────────────────────


# ──────────────────────────────────────────────
# Tabla: cotizaciones
# ──────────────────────────────────────────────
class Cotizacion(db.Model):
    __tablename__ = "cotizaciones"

    id = db.Column(UUID(as_uuid=True), primary_key=True, default=_genuuid)
    lead_id = db.Column(UUID(as_uuid=True), db.ForeignKey("leads.id"), nullable=False)
    lead = db.relationship("Lead", back_populates="cotizaciones_rel")
    contenido = db.Column(db.Text, nullable=False)
    generado_por = db.Column(db.Text, default="bot")
    fecha = db.Column(db.DateTime(timezone=True), default=_utcnow, nullable=False)
    enviada_whatsapp = db.Column(db.Boolean, default=False, nullable=False)

    # Campos extendidos para PDF
    folio = db.Column(db.String(20), unique=True, nullable=True)
    nombre_cliente = db.Column(db.String(200), nullable=True)
    empresa_cliente = db.Column(db.String(200), nullable=True)
    direccion_cliente = db.Column(db.Text, nullable=True)
    telefono_cliente = db.Column(db.String(30), nullable=True)
    correo_cliente = db.Column(db.String(200), nullable=True)
    marca = db.Column(db.String(80), nullable=True)
    items = db.Column(db.JSON, nullable=True, default=list)
    subtotal = db.Column(db.Numeric(14, 2), nullable=True)
    descuento_pct = db.Column(db.Numeric(5, 2), default=0)
    descuento_monto = db.Column(db.Numeric(14, 2), default=0)
    iva = db.Column(db.Numeric(14, 2), nullable=True)
    total = db.Column(db.Numeric(14, 2), nullable=True)
    condiciones_pago = db.Column(db.String(100), default="PUE")
    vigencia_dias = db.Column(db.Integer, default=15)
    vendedor_nombre = db.Column(db.String(150), nullable=True)
    enviada_correo = db.Column(db.Boolean, default=False, nullable=False)
    pdf_url = db.Column(db.Text, nullable=True)

    def to_dict(self):
        return {
            "id": str(self.id),
            "lead_id": str(self.lead_id),
            "folio": self.folio,
            "nombre_cliente": self.nombre_cliente,
            "empresa_cliente": self.empresa_cliente,
            "direccion_cliente": self.direccion_cliente,
            "telefono_cliente": self.telefono_cliente,
            "correo_cliente": self.correo_cliente,
            "marca": self.marca,
            "items": self.items or [],
            "subtotal": float(self.subtotal) if self.subtotal else 0,
            "descuento_pct": float(self.descuento_pct) if self.descuento_pct else 0,
            "descuento_monto": float(self.descuento_monto) if self.descuento_monto else 0,
            "iva": float(self.iva) if self.iva else 0,
            "total": float(self.total) if self.total else 0,
            "condiciones_pago": self.condiciones_pago,
            "vigencia_dias": self.vigencia_dias,
            "vendedor_nombre": self.vendedor_nombre,
            "generado_por": self.generado_por,
            "fecha": self.fecha.isoformat(),
            "enviada_whatsapp": self.enviada_whatsapp,
            "enviada_correo": self.enviada_correo,
        }


# ──────────────────────────────────────────────
# Tabla: estado_bot_interno
# ──────────────────────────────────────────────
class EstadoBotInterno(db.Model):
    __tablename__ = "estado_bot_interno"

    id = db.Column(UUID(as_uuid=True), primary_key=True, default=_genuuid)
    usuario_id = db.Column(UUID(as_uuid=True), db.ForeignKey("usuarios.id"), nullable=False)
    usuario = db.relationship("Usuario", back_populates="estados_bot")
    lead_contexto_id = db.Column(UUID(as_uuid=True), db.ForeignKey("leads.id"), nullable=True)
    lead_contexto = db.relationship("Lead")
    esperando_input = db.Column(db.String(50), nullable=False, default="ninguno")

    def to_dict(self):
        return {
            "id": str(self.id),
            "usuario_id": str(self.usuario_id),
            "lead_contexto_id": str(self.lead_contexto_id) if self.lead_contexto_id else None,
            "esperando_input": self.esperando_input,
        }


# ──────────────────────────────────────────────
# Tabla: sales_emails — correos salientes de vendedores (monitoreo Gmail)
# ──────────────────────────────────────────────
class SalesEmail(db.Model):
    """Correo del buzón de un vendedor.

    FEAT-2026-07-07: ahora captura AMBAS direcciones:
      - direccion='OUT': enviado por el vendedor a un cliente externo
      - direccion='IN':  recibido por el vendedor de un cliente externo

    Externo = no @grupoavantex.com. Populado por gmail_monitor.poll() cada 5 min.
    """
    __tablename__ = "sales_emails"

    id               = db.Column(UUID(as_uuid=True), primary_key=True, default=_genuuid)
    vendedor_id      = db.Column(UUID(as_uuid=True), db.ForeignKey("usuarios.id", ondelete="CASCADE"),
                                 nullable=False, index=True)
    gmail_message_id = db.Column(db.Text, nullable=False, unique=True)
    gmail_thread_id  = db.Column(db.Text, nullable=True, index=True)
    sent_at          = db.Column(db.DateTime(timezone=True), nullable=False, index=True)
    # FEAT-2026-07-07: dirección del correo
    direccion        = db.Column(db.String(4), nullable=False, default="OUT",
                                 server_default="OUT", index=True)  # 'IN' | 'OUT'
    from_email       = db.Column(db.Text, nullable=False)
    to_emails        = db.Column(ARRAY(db.Text), nullable=False, default=list, server_default="{}")
    cc_emails        = db.Column(ARRAY(db.Text), nullable=False, default=list, server_default="{}")
    subject          = db.Column(db.Text, nullable=True)
    snippet          = db.Column(db.Text, nullable=True)  # primeros 200 chars del body
    body_text        = db.Column(db.Text, nullable=True)  # cuerpo del correo en texto plano
    body_html        = db.Column(db.Text, nullable=True)  # cuerpo en HTML (renderiza en iframe sandbox)
    attachments      = db.Column(JSONB, nullable=False, default=list, server_default="[]")
    has_attachment   = db.Column(db.Boolean, nullable=False, default=False, server_default="false")
    created_at       = db.Column(db.DateTime(timezone=True), default=_utcnow, nullable=False)

    vendedor = db.relationship("Usuario", foreign_keys=[vendedor_id])

    def to_dict(self, include_body: bool = False):
        d = {
            "id":              str(self.id),
            "vendedor_id":     str(self.vendedor_id),
            "vendedor_nombre": self.vendedor.nombre if self.vendedor else None,
            "gmail_message_id": self.gmail_message_id,
            "gmail_thread_id": self.gmail_thread_id,
            "sent_at":         self.sent_at.isoformat() if self.sent_at else None,
            "direccion":       self.direccion or "OUT",  # FEAT-2026-07-07
            "from_email":      self.from_email,
            "to_emails":       list(self.to_emails or []),
            "cc_emails":       list(self.cc_emails or []),
            "subject":         self.subject,
            "snippet":         self.snippet,
            "has_attachment":  self.has_attachment,
            "attachments":     self.attachments or [],
            # Deep-link al hilo en Gmail para que el admin abra el correo completo
            "gmail_url":       (f"https://mail.google.com/mail/u/0/#all/{self.gmail_thread_id}"
                                if self.gmail_thread_id else None),
        }
        if include_body:
            d["body_text"] = self.body_text
            d["body_html"] = self.body_html
        return d


# ──────────────────────────────────────────────
# Tabla: meta_campaigns — registry editable de campañas Meta Ads
# ──────────────────────────────────────────────
class MetaCampaign(db.Model):
    """Registry de campañas Meta Ads con metadata de enrutamiento.

    Cuando llega un lead vía meta_lead_polling, se consulta esta tabla por
    campaign_id para resolver marca/unidad/zona y dirigir la asignación.
    Editable vía /api/meta-campaigns (UI admin).
    """
    __tablename__ = "meta_campaigns"

    campaign_id    = db.Column(db.String(40), primary_key=True)  # ID de Meta Graph API
    nombre         = db.Column(db.String(300), nullable=False)
    marca          = db.Column(db.String(80), nullable=False)    # Aromatex / Pestex / Weldex
    unidad         = db.Column(db.String(60), nullable=False)    # aromatex_b2c / aromatex_b2b / weldex
    estado_default = db.Column(db.String(80), nullable=True)     # estado a usar si el form no trae
    zonas          = db.Column(ARRAY(db.String(80)), nullable=False, default=list, server_default="{}")
    activa         = db.Column(db.Boolean, nullable=False, default=True, server_default="true")
    fecha_creacion      = db.Column(db.DateTime(timezone=True), default=_utcnow, nullable=False)
    fecha_actualizacion = db.Column(db.DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False)

    def to_dict(self):
        return {
            "campaign_id":    self.campaign_id,
            "nombre":         self.nombre,
            "marca":          self.marca,
            "unidad":         self.unidad,
            "estado_default": self.estado_default,
            "zonas":          list(self.zonas or []),
            "activa":         bool(self.activa),
            "fecha_creacion":      self.fecha_creacion.isoformat() if self.fecha_creacion else None,
            "fecha_actualizacion": self.fecha_actualizacion.isoformat() if self.fecha_actualizacion else None,
        }


# ──────────────────────────────────────────────
# Tabla: gastos_publicidad
# ──────────────────────────────────────────────
class GastoPublicidad(db.Model):
    __tablename__ = "gastos_publicidad"

    id = db.Column(UUID(as_uuid=True), primary_key=True, default=_genuuid)
    plataforma = db.Column(
        db.Enum(PlataformaAds, name="plataforma_ads_enum",
                values_callable=lambda e: [x.value for x in e]),
        nullable=False,
    )
    marca = db.Column(db.String(80), nullable=True)
    campana = db.Column(db.String(200), nullable=True)
    monto = db.Column(db.Numeric(14, 2), nullable=False)
    fecha = db.Column(db.Date, nullable=False)
    notas = db.Column(db.String(300), nullable=True)
    fecha_registro = db.Column(db.DateTime(timezone=True), default=_utcnow, nullable=False)

    def to_dict(self):
        return {
            "id": str(self.id),
            "plataforma": self.plataforma.value,
            "marca": self.marca,
            "campana": self.campana,
            "monto": float(self.monto),
            "fecha": self.fecha.isoformat(),
            "notas": self.notas,
        }


# ──────────────────────────────────────────────
# Tabla: users_crm (login del sistema)
# ──────────────────────────────────────────────
class UserCRM(db.Model):
    __tablename__ = "users_crm"

    id = db.Column(UUID(as_uuid=True), primary_key=True, default=_genuuid)
    nombre = db.Column(db.String(150), nullable=False)
    correo = db.Column(db.String(200), unique=True, nullable=False)
    password_hash = db.Column(db.String(256), nullable=False)
    rol = db.Column(
        db.Enum(RolCRM, name="rol_crm_enum",
                values_callable=lambda e: [x.value for x in e]),
        nullable=False, default=RolCRM.VENDEDOR,
    )
    activo = db.Column(db.Boolean, default=True, nullable=False)
    foto_url = db.Column(db.String(500), nullable=True)
    fecha_creacion = db.Column(db.DateTime(timezone=True), default=_utcnow, nullable=False)

    # FK → usuarios (vincula login con perfil comercial)
    usuario_id = db.Column(UUID(as_uuid=True), db.ForeignKey("usuarios.id"), nullable=True)
    # FIX-2026-07-08: especificar foreign_keys explícitamente porque ahora hay
    # DOS FKs entre usuarios y users_crm (usuario_id ↑ y
    # Usuario.correos_visibles_para_user_id ↓ agregado en el commit anterior).
    usuario = db.relationship("Usuario", foreign_keys=[usuario_id])

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

    def to_dict(self):
        return {
            "id": str(self.id),
            "nombre": self.nombre,
            "correo": self.correo,
            "rol": self.rol.value,
            "activo": self.activo,
            "foto_url": self.foto_url,
            "usuario_id": str(self.usuario_id) if self.usuario_id else None,
        }


# ──────────────────────────────────────────────
# Tabla: metas_vendedor
# ──────────────────────────────────────────────
class MetaVendedor(db.Model):
    __tablename__ = "metas_vendedor"

    id = db.Column(UUID(as_uuid=True), primary_key=True, default=_genuuid)
    usuario_id = db.Column(UUID(as_uuid=True), db.ForeignKey("usuarios.id"), nullable=False)
    usuario = db.relationship("Usuario", back_populates="metas")
    mes = db.Column(db.Text, nullable=False)  # '2026-04'
    meta_mxn = db.Column(db.Numeric(12, 2), nullable=True)  # legacy: total combinado
    # FEAT-2026-06-25: dos metas separadas por tipo_venta del lead.
    meta_recurrente_mxn = db.Column(db.Numeric(12, 2), nullable=True)
    meta_eventual_mxn   = db.Column(db.Numeric(12, 2), nullable=True)
    created_by = db.Column(UUID(as_uuid=True), db.ForeignKey("users_crm.id"), nullable=True)
    created_at = db.Column(db.DateTime(timezone=True), default=_utcnow, nullable=False)

    __table_args__ = (db.UniqueConstraint('usuario_id', 'mes'),)

    def to_dict(self):
        return {
            "id": str(self.id),
            "usuario_id": str(self.usuario_id),
            "mes": self.mes,
            "meta_mxn": float(self.meta_mxn) if self.meta_mxn else None,
            "meta_recurrente_mxn": float(self.meta_recurrente_mxn) if self.meta_recurrente_mxn else None,
            "meta_eventual_mxn":   float(self.meta_eventual_mxn)   if self.meta_eventual_mxn   else None,
            "created_by": str(self.created_by) if self.created_by else None,
            "created_at": self.created_at.isoformat(),
        }


# ──────────────────────────────────────────────
# Tabla: proyecto_items (gestión colaborativa)
# ──────────────────────────────────────────────
class ProyectoItem(db.Model):
    __tablename__ = "proyecto_items"

    id = db.Column(UUID(as_uuid=True), primary_key=True, default=_genuuid)
    tipo = db.Column(db.String(20), nullable=False)
    titulo = db.Column(db.String(300), nullable=False)
    descripcion = db.Column(db.Text, nullable=True)
    autor = db.Column(db.String(150), nullable=False)
    prioridad = db.Column(db.String(50), nullable=True)
    votos = db.Column(db.Integer, nullable=False, default=0)
    prompt_dev = db.Column(db.Text, nullable=True)
    completado = db.Column(db.Boolean, nullable=False, default=False)
    parent_id = db.Column(UUID(as_uuid=True), nullable=True)
    fase_num = db.Column(db.Integer, nullable=True)
    fecha_creacion = db.Column(db.DateTime(timezone=True), default=_utcnow, nullable=False)

    def to_dict(self):
        return {
            "id": str(self.id),
            "tipo": self.tipo,
            "titulo": self.titulo,
            "descripcion": self.descripcion,
            "autor": self.autor,
            "prioridad": self.prioridad,
            "votos": self.votos,
            "prompt_dev": self.prompt_dev,
            "completado": self.completado,
            "parent_id": str(self.parent_id) if self.parent_id else None,
            "fase_num": self.fase_num,
            "fecha_creacion": self.fecha_creacion.isoformat(),
        }


# ──────────────────────────────────────────────
# Tabla: api_keys (acceso externo controlado)
# ──────────────────────────────────────────────
class ApiKey(db.Model):
    __tablename__ = "api_keys"

    id = db.Column(UUID(as_uuid=True), primary_key=True, default=_genuuid)
    nombre = db.Column(db.String(100), nullable=False)
    api_key = db.Column(db.String(64), unique=True, nullable=False)
    permisos = db.Column(db.JSON, nullable=False, default=lambda: ["leads:read", "leads:write"])
    activo = db.Column(db.Boolean, default=True, nullable=False)
    creado_por = db.Column(UUID(as_uuid=True), db.ForeignKey("users_crm.id"), nullable=True)
    ultimo_uso = db.Column(db.DateTime(timezone=True), nullable=True)
    usos = db.Column(db.Integer, default=0, nullable=False)
    fecha_creacion = db.Column(db.DateTime(timezone=True), default=_utcnow, nullable=False)

    def to_dict(self):
        return {
            "id": str(self.id),
            "nombre": self.nombre,
            "api_key": self.api_key[:8] + "..." + self.api_key[-4:],
            "permisos": self.permisos,
            "activo": self.activo,
            "ultimo_uso": self.ultimo_uso.isoformat() if self.ultimo_uso else None,
            "usos": self.usos,
            "fecha_creacion": self.fecha_creacion.isoformat(),
        }

    def to_dict_full(self):
        """Solo se usa al crear — muestra la key completa una vez."""
        d = self.to_dict()
        d["api_key"] = self.api_key
        return d


# ──────────────────────────────────────────────
# Tabla: actividad_log (auditoría)
# ──────────────────────────────────────────────
# ──────────────────────────────────────────────
# Tablas: CS Dashboard (Customer Success)
# ──────────────────────────────────────────────
class CSAccount(db.Model):
    """Cuenta (cliente) bajo gestión de Customer Success."""
    __tablename__ = "cs_accounts"

    id = db.Column(UUID(as_uuid=True), primary_key=True, default=_genuuid)
    client_id = db.Column(db.String(10), unique=True, nullable=True)  # AX-0001, AX-0002, ...
    nombre = db.Column(db.String(200), nullable=False, unique=True)
    # Vinculaciones de Analytics confirmadas; independientes del ID comercial.
    analytics_aliases = db.Column(db.JSON, nullable=True)
    # FEAT-2026-07-06: kam_id nullable para cuentas Due Diligence (aún sin KAM)
    kam_id = db.Column(UUID(as_uuid=True), db.ForeignKey("users_crm.id"), nullable=True)
    es_cuenta_nueva = db.Column(db.Boolean, default=False)
    # FEAT-2026-07-06: adquisiciones (Fugaci, futuros)
    en_due_diligence = db.Column(db.Boolean, default=False, index=True)
    origen_adquisicion = db.Column(db.String(80), nullable=True)  # 'Fugaci'
    dd_metadata = db.Column(db.JSON, nullable=True)  # precio, contrato, portal, etc.
    mrr = db.Column(db.Numeric(14, 2), default=0)            # MRR contratado (subs Savio activas)
    mrr_observado = db.Column(db.Numeric(14, 2), default=0)  # MRR real (promedio facturación recurrente últimos 5m)
    arr_proyectado = db.Column(db.Numeric(14, 2), default=0)
    sucursales = db.Column(db.Integer, default=0)
    unidades_contratadas = db.Column(db.String(100), default="")
    facturacion_q1 = db.Column(db.Numeric(14, 2), default=0)
    pagado_q1 = db.Column(db.Numeric(14, 2), default=0)
    pendiente_q1 = db.Column(db.Numeric(14, 2), default=0)
    num_facturas_q1 = db.Column(db.Integer, default=0)
    logo_url = db.Column(db.Text, default="")
    survey_token = db.Column(db.String(32))
    # FEAT-2026-07-21: token separado de survey_token — un link de encuesta
    # filtrado no debería poder levantar tickets, y viceversa.
    ticket_token = db.Column(db.String(32), unique=True, nullable=True, index=True)
    giro = db.Column(db.String(100), default="")
    tier = db.Column(db.String(20), default="")  # Gold, Silver, Bronze
    es_aaa = db.Column(db.Boolean, nullable=False, default=False, server_default="false")
    datos_por_validar = db.Column(db.Boolean, nullable=False, default=False, server_default="false")
    adjuntos = db.Column(db.JSON, default=list)  # [{nombre, url, tipo}]
    nps = db.Column(db.Float, nullable=True)
    pulso = db.Column(db.String(20), nullable=True)
    eficiencia_operativa = db.Column(db.Float, nullable=True)
    # FEAT-2026-08-14: renovación de contrato para el banner de Client View.
    # Captura manual: savio_subscriptions.contract_end_date solo está poblado
    # en subs 'ended' (registra cuándo terminó, no cuándo renueva).
    fecha_renovacion = db.Column(db.Date, nullable=True, index=True)
    valor_contrato = db.Column(db.Numeric(14, 2), nullable=True)

    @property
    def dias_para_renovacion(self):
        """Días hasta la renovación. Negativo si ya venció. None si no hay fecha."""
        if not self.fecha_renovacion:
            return None
        return (self.fecha_renovacion - date.today()).days

    # foreign_keys explicito: desde que existe ejecutivo_id hay DOS claves
    # foraneas a users_crm y SQLAlchemy no puede adivinar cual usa cada
    # relacion. Sin esto no arranca ningun mapper.
    kam = db.relationship("UserCRM", foreign_keys=[kam_id], backref="cs_accounts")

    # FEAT-2026-09-30: segundo responsable de la cuenta, por encima del KAM.
    # Direccion lleva la relacion comercial de las cuentas grandes —precio,
    # upsell, renovacion— mientras el KAM sigue con la operacion del dia a dia.
    # Se agrega en vez de reasignar kam_id porque cambiar el KAM le quita la
    # cuenta a quien la atiende: desaparece de sus pendientes y de su scorecard.
    ejecutivo_id = db.Column(UUID(as_uuid=True),
                             db.ForeignKey("users_crm.id", ondelete="SET NULL"),
                             nullable=True, index=True)
    ejecutivo = db.relationship("UserCRM", foreign_keys=[ejecutivo_id])
    invoices = db.relationship("CSInvoice", backref="account", lazy=True)
    appointments = db.relationship("CSAppointment", backref="account", lazy=True)
    notes = db.relationship("CSNote", backref="account", lazy=True, order_by="CSNote.created_at.desc()")
    tasks = db.relationship("CSTask", backref="account", lazy=True, order_by="CSTask.created_at.desc()")
    contactos = db.relationship("CSContacto", backref="account", lazy=True, order_by="CSContacto.is_owner.desc()")
    entregables = db.relationship("CSEntregable", backref="account", lazy=True, order_by="CSEntregable.orden")

    def to_dict(self):
        return {
            "id": str(self.id), "client_id": self.client_id or "",
            "nombre": self.nombre,
            "kam_id": str(self.kam_id), "mrr": float(self.mrr or 0),
            "sucursales": self.sucursales,
            "unidades_contratadas": self.unidades_contratadas,
        }


@db.event.listens_for(CSAccount, "before_insert")
def _auto_client_id(mapper, connection, target):
    """Auto-asigna client_id secuencial si no se proporcionó.

    FIX-2026-07-06: los client_ids legacy son números puros ('900', '3820')
    sin prefijo 'AX-'. El código anterior asumía siempre formato 'AX-XXXX'
    y explotaba con IndexError en el .split('-')[1]. Ahora tolera ambos.
    """
    # Cuentas en Due Diligence no reciben client_id automático — se
    # asignará cuando se promuevan a cuenta activa (con KAM).
    if getattr(target, "en_due_diligence", False):
        return
    if not target.client_id:
        # Escanear TODOS los client_ids, extraer números y tomar el mayor
        rows = connection.execute(
            db.text("SELECT client_id FROM cs_accounts WHERE client_id IS NOT NULL")
        ).fetchall()
        max_num = 0
        for (cid,) in rows:
            if not cid:
                continue
            # Formato AX-XXXX
            if "-" in cid:
                parts = cid.split("-")
                if len(parts) >= 2 and parts[-1].isdigit():
                    max_num = max(max_num, int(parts[-1]))
                    continue
            # Formato numérico puro (legacy)
            if cid.isdigit():
                max_num = max(max_num, int(cid))
        target.client_id = f"AX-{max_num + 1:04d}"


class CSWeeklyReport(db.Model):
    """Corte semanal confirmado por KAM; independiente del tier financiero."""
    __tablename__ = "cs_weekly_reports"
    id = db.Column(UUID(as_uuid=True), primary_key=True, default=_genuuid)
    account_id = db.Column(UUID(as_uuid=True), db.ForeignKey("cs_accounts.id", ondelete="CASCADE"), nullable=False)
    cut_date = db.Column(db.Date, nullable=False)
    payload = db.Column(db.JSON, nullable=False, default=dict)
    updated_by = db.Column(db.String(200), default="")
    updated_at = db.Column(db.DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)
    estado = db.Column(db.String(20), nullable=False, default="Borrador", server_default="Borrador")
    submitted_at = db.Column(db.DateTime(timezone=True), nullable=True)
    reviewed_by = db.Column(db.String(200), default="")
    reviewed_at = db.Column(db.DateTime(timezone=True), nullable=True)
    review_note = db.Column(db.Text, default="")
    __table_args__ = (db.UniqueConstraint("account_id", "cut_date", name="uq_cs_weekly_account_cut"),)
    account = db.relationship("CSAccount", backref=db.backref("weekly_reports", cascade="all, delete-orphan", passive_deletes=True))


class CSContrato(db.Model):
    """Versiones privadas del contrato o cartera de servicios de una cuenta."""
    __tablename__ = "cs_contratos"
    id = db.Column(UUID(as_uuid=True), primary_key=True, default=_genuuid)
    account_id = db.Column(UUID(as_uuid=True), db.ForeignKey("cs_accounts.id", ondelete="CASCADE"), nullable=False, index=True)
    nombre = db.Column(db.String(200), nullable=False)
    mimetype = db.Column(db.String(100), nullable=False)
    contenido = db.deferred(db.Column(db.LargeBinary, nullable=False))
    sha256 = db.Column(db.String(64), nullable=False)
    bytes = db.Column(db.Integer, nullable=False)
    activo = db.Column(db.Boolean, nullable=False, default=False, server_default="false")
    inicio = db.Column(db.Date, nullable=True)
    fin = db.Column(db.Date, nullable=True)
    resumen = db.Column(db.JSON, nullable=False, default=dict)
    created_by = db.Column(db.String(200), nullable=False)
    actor_id = db.Column(db.String(40), nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), default=_utcnow, nullable=False)
    account = db.relationship("CSAccount", backref="contratos")
    __table_args__ = (db.Index("uq_cs_contrato_activo", "account_id", unique=True,
                             postgresql_where=db.text("activo = true")),)


class CSInvoice(db.Model):
    __tablename__ = "cs_invoices"
    id = db.Column(UUID(as_uuid=True), primary_key=True, default=_genuuid)
    account_id = db.Column(UUID(as_uuid=True), db.ForeignKey("cs_accounts.id"), nullable=False)
    cs_import_key = db.Column(db.String(80), nullable=True, index=True)
    folio = db.Column(db.String(50), default="")
    serie = db.Column(db.String(20), default="")
    concepto = db.Column(db.String(300), default="")
    uen = db.Column(db.String(50), default="")
    subtotal = db.Column(db.Numeric(14, 2), default=0)
    impuestos = db.Column(db.Numeric(14, 2), default=0)
    total = db.Column(db.Numeric(14, 2), default=0)
    pendiente = db.Column(db.Numeric(14, 2), default=0)
    pagado = db.Column(db.Numeric(14, 2), default=0)
    fecha_cobro = db.Column(db.Date, nullable=True)
    fecha_vencimiento = db.Column(db.Date, nullable=True)
    fecha_pago = db.Column(db.Date, nullable=True)
    estatus = db.Column(db.String(30), default="")
    savio_invoice_id = db.Column(db.Integer, nullable=True, index=True, unique=False)  # link cuando viene de Savio

    # Los dos unicos parciales existian solo como CREATE UNIQUE INDEX dentro de
    # _run_pending_migrations, no en el modelo. Se declaran aqui porque son los
    # unicos que sostienen la regla: las columnas de arriba piden indice, no
    # unicidad. Mientras vivieran solo en el codigo de arranque, cualquier
    # herramienta que compare el modelo contra la base los lee como sobrantes
    # y propone borrarlos — y borrarlos reabre justo el bug que evitan.
    #
    # Parciales (WHERE ... IS NOT NULL) y no UniqueConstraint porque la mayoria
    # de las filas tienen estas columnas en NULL: una factura cargada a mano no
    # trae savio_invoice_id, y una de Savio no trae cs_import_key.
    __table_args__ = (
        # SECURITY-2026-06-24: una corrida con bug del sync duplicaba filas de
        # la misma factura de Savio y rompia el calculo de facturacion y MRR.
        db.Index("ux_cs_invoices_savio_invoice_id", "savio_invoice_id",
                 unique=True,
                 postgresql_where=db.text("savio_invoice_id IS NOT NULL")),
        # La carga manual de cobros no trae savio_invoice_id. Esta llave evita
        # duplicar facturas al re-subir el mismo CSV, y habilita el upsert.
        db.Index("ux_cs_invoices_import_key", "cs_import_key",
                 unique=True,
                 postgresql_where=db.text("cs_import_key IS NOT NULL")),
    )


class CSAppointment(db.Model):
    __tablename__ = "cs_appointments"
    id = db.Column(UUID(as_uuid=True), primary_key=True, default=_genuuid)
    account_id = db.Column(UUID(as_uuid=True), db.ForeignKey("cs_accounts.id"), nullable=False)
    propiedad = db.Column(db.String(300), default="")
    direccion = db.Column(db.String(500), default="")
    zona = db.Column(db.String(100), default="")
    tecnico = db.Column(db.String(120), default="")
    fecha_inicio = db.Column(db.DateTime(timezone=True), nullable=True)
    fecha_terminacion = db.Column(db.DateTime(timezone=True), nullable=True)
    estatus = db.Column(db.String(50), default="")
    titulo_servicio = db.Column(db.String(200), default="")
    cantidad = db.Column(db.Integer, default=1)
    precio_unitario = db.Column(db.Numeric(12, 2), nullable=True)
    zoho_appointment_id = db.Column(db.String(64), nullable=True, unique=False, index=True)


class CSNote(db.Model):
    __tablename__ = "cs_notes"
    id = db.Column(UUID(as_uuid=True), primary_key=True, default=_genuuid)
    account_id = db.Column(UUID(as_uuid=True), db.ForeignKey("cs_accounts.id"), nullable=False)
    autor = db.Column(db.String(120), default="")
    contenido = db.Column(db.Text, nullable=False)
    adjuntos = db.Column(db.JSON, default=list)  # [{nombre, url, tipo}]
    created_at = db.Column(db.DateTime(timezone=True), default=_utcnow)


class CSTask(db.Model):
    __tablename__ = "cs_tasks"
    id = db.Column(UUID(as_uuid=True), primary_key=True, default=_genuuid)
    account_id = db.Column(UUID(as_uuid=True), db.ForeignKey("cs_accounts.id"), nullable=False)
    tipo = db.Column(db.String(50), default="check-in")
    descripcion = db.Column(db.Text, nullable=False)
    responsable = db.Column(db.String(120), default="")
    fecha_limite = db.Column(db.Date, nullable=True)
    completada = db.Column(db.Boolean, default=False)
    adjuntos = db.Column(db.JSON, default=list)
    created_at = db.Column(db.DateTime(timezone=True), default=_utcnow)
    estado = db.Column(db.String(30), nullable=False, default="Pendiente", server_default="Pendiente")
    fecha_original = db.Column(db.Date, nullable=True)
    completed_at = db.Column(db.DateTime(timezone=True), nullable=True)
    updated_at = db.Column(db.DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)
    detalle = db.Column(db.JSON, nullable=False, default=dict, server_default="{}")


class CSGestion(db.Model):
    """Bitácora acumulativa de gestión y cambios en compromisos."""
    __tablename__ = "cs_gestiones"
    id = db.Column(UUID(as_uuid=True), primary_key=True, default=_genuuid)
    account_id = db.Column(UUID(as_uuid=True), db.ForeignKey("cs_accounts.id", ondelete="CASCADE"), nullable=False, index=True)
    task_id = db.Column(UUID(as_uuid=True), db.ForeignKey("cs_tasks.id", ondelete="SET NULL"), nullable=True, index=True)
    accion = db.Column(db.String(30), nullable=False)
    resultado = db.Column(db.Text, nullable=False)
    respaldo = db.Column(db.Text, default="")
    actor = db.Column(db.String(200), nullable=False)
    actor_id = db.Column(db.String(40), nullable=False)
    snapshot = db.Column(db.JSON, nullable=False, default=dict)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=_utcnow)
    task = db.relationship("CSTask")


class CSContacto(db.Model):
    """Contacto de un cliente (cuenta CS)."""
    __tablename__ = "cs_contactos"
    id = db.Column(UUID(as_uuid=True), primary_key=True, default=_genuuid)
    account_id = db.Column(UUID(as_uuid=True), db.ForeignKey("cs_accounts.id"), nullable=False)
    nombre = db.Column(db.String(200), nullable=False)
    puesto = db.Column(db.String(200), default="")
    telefono = db.Column(db.String(30), default="")
    correo = db.Column(db.String(200), default="")
    is_owner = db.Column(db.Boolean, default=False)
    notas = db.Column(db.Text, default="")
    created_at = db.Column(db.DateTime(timezone=True), default=_utcnow)

    def to_dict(self):
        return {
            "id": str(self.id), "account_id": str(self.account_id),
            "nombre": self.nombre, "puesto": self.puesto,
            "telefono": self.telefono, "correo": self.correo,
            "is_owner": self.is_owner, "notas": self.notas,
            "cuenta": self.account.nombre if self.account else "",
        }


class CSEncuesta(db.Model):
    """Respuesta de encuesta NPS+CSAT por cuenta."""
    __tablename__ = "cs_encuestas"
    id = db.Column(UUID(as_uuid=True), primary_key=True, default=_genuuid)
    account_id = db.Column(UUID(as_uuid=True), db.ForeignKey("cs_accounts.id"), nullable=False)
    token = db.Column(db.String(32), nullable=False)
    nombre_respondente = db.Column(db.String(200), default="")
    puesto_respondente = db.Column(db.String(200), default="")
    nps = db.Column(db.Integer)  # 0-10
    csat = db.Column(db.Integer)  # 1-5 Satisfacción general
    csat_calidad = db.Column(db.Integer)  # 1-5 Calidad del servicio
    csat_respuesta = db.Column(db.Integer)  # 1-5 Tiempo de respuesta
    csat_comunicacion = db.Column(db.Integer)  # 1-5 Comunicación con asesor
    csat_precio = db.Column(db.Integer)  # 1-5 Relación calidad-precio
    csat_tecnico = db.Column(db.Integer)  # 1-5 Equipo técnico
    # FEAT-2026-10-05: cuestionario v2 (cierre de año). Las preguntas nuevas
    # van en columnas propias en vez de reusar csat_calidad: "cumplimiento" se
    # parece a "calidad" pero no es la misma pregunta, y mezclarlas movería la
    # serie de Q1-Q3. Las respuestas v1 quedan con estas columnas en NULL.
    version = db.Column(db.Integer, nullable=False, default=1, server_default="1")
    csat_cumplimiento = db.Column(db.Integer)   # 1-5 Cumplimiento vs. lo acordado
    csat_gestion_kam = db.Column(db.Integer)    # 1-5 KAM gestiona tus necesidades
    csat_confianza_kam = db.Column(db.Integer)  # 1-5 Confianza en el KAM
    comentario = db.Column(db.Text, default="")
    created_at = db.Column(db.DateTime(timezone=True), default=_utcnow)

    # Todas las dimensiones 1-5 de ambas versiones. Cada respuesta solo llena
    # las de su versión; los promedios ignoran los NULL.
    CSAT_DIMENSIONES = ("csat", "csat_calidad", "csat_respuesta", "csat_comunicacion",
                        "csat_precio", "csat_tecnico", "csat_cumplimiento",
                        "csat_gestion_kam", "csat_confianza_kam")

    @property
    def csat_promedio(self):
        """Promedio de las dimensiones CSAT que contestó."""
        vals = [v for v in (getattr(self, d) for d in self.CSAT_DIMENSIONES) if v is not None]
        return round(sum(vals) / len(vals), 1) if vals else None


class CSDDSurvey(db.Model):
    """FEAT-2026-07-06: Encuesta NPS específica para cuentas en Due Diligence.

    Se envía a clientes que aún NO saben de la adquisición. El template público
    muestra look & feel 100% de Fugaci (verde oscuro), sin ninguna referencia
    a Avantex / Grupo Avantex / Pestex.

    Preguntas DD (distintas al CSEncuesta operativo):
      - NPS (0-10)
      - Satisfacción del servicio actual (1-5)
      - Continuidad a 12 meses (Sí / Sí con cambios / No)
      - Preocupaciones (texto abierto)
      - Áreas de mejora (texto abierto)
    """
    __tablename__ = "cs_dd_surveys"
    id                 = db.Column(UUID(as_uuid=True), primary_key=True, default=_genuuid)
    account_id         = db.Column(UUID(as_uuid=True), db.ForeignKey("cs_accounts.id"), nullable=False, index=True)
    token              = db.Column(db.String(48), unique=True, nullable=False, index=True)
    contacto_email     = db.Column(db.String(200), nullable=True)  # opcional al enviar
    enviado_at         = db.Column(db.DateTime(timezone=True), default=_utcnow)
    respondido_at      = db.Column(db.DateTime(timezone=True), nullable=True)
    # Respuestas
    nps                = db.Column(db.Integer, nullable=True)  # 0-10
    satisfaccion       = db.Column(db.Integer, nullable=True)  # 1-5
    continuidad        = db.Column(db.String(30), nullable=True)  # 'Si' / 'Si con cambios' / 'No'
    preocupaciones     = db.Column(db.Text, nullable=True)
    areas_mejora       = db.Column(db.Text, nullable=True)
    contacto_nombre    = db.Column(db.String(200), nullable=True)  # quien respondió
    contacto_puesto    = db.Column(db.String(120), nullable=True)

    account = db.relationship("CSAccount")


class CSPropiedad(db.Model):
    """Propiedad/sucursal de un cliente."""
    __tablename__ = "cs_propiedades"
    id = db.Column(UUID(as_uuid=True), primary_key=True, default=_genuuid)
    account_id = db.Column(UUID(as_uuid=True), db.ForeignKey("cs_accounts.id"), nullable=False)
    nombre = db.Column(db.String(300), nullable=False)
    direccion = db.Column(db.String(500), default="")
    zona = db.Column(db.String(100), default="")
    unidad_negocio = db.Column(db.String(30), default="")
    created_at = db.Column(db.DateTime(timezone=True), default=_utcnow)


class CSIncidencia(db.Model):
    """Incidencia de servicio reportada por KAM."""
    __tablename__ = "cs_incidencias"
    id = db.Column(UUID(as_uuid=True), primary_key=True, default=_genuuid)
    # FEAT-2026-07-21: folio consecutivo visible para el cliente (portal de
    # tickets) y para CS — sin esto no había forma de referenciar un ticket
    # por teléfono/email. Auto-asignado por el listener before_insert.
    folio = db.Column(db.String(20), unique=True, nullable=True, index=True)
    account_id = db.Column(UUID(as_uuid=True), db.ForeignKey("cs_accounts.id"), nullable=False)
    propiedad_id = db.Column(UUID(as_uuid=True), db.ForeignKey("cs_propiedades.id"), nullable=True)
    propiedad_nombre = db.Column(db.String(300), default="")
    servicio = db.Column(db.String(30), nullable=False, default="Aroma")  # Aroma / Fumigación
    tipo = db.Column(db.String(100), nullable=False)
    detalle = db.Column(db.Text, default="")
    status = db.Column(db.String(30), default="Abierta")  # Abierta / En proceso / Resuelta
    zona = db.Column(db.String(100), default="")
    quien_reporta = db.Column(db.String(200), default="")
    contacto_cliente = db.Column(db.String(200), default="")
    responsable = db.Column(db.String(200), default="")
    fecha_incidencia = db.Column(db.Date, nullable=True)
    fecha_compromiso = db.Column(db.Date, nullable=True)
    fecha_solucion = db.Column(db.Date, nullable=True)
    comentarios_operaciones = db.Column(db.Text, default="")
    evidencia = db.Column(db.Text, default="")
    tiempo_respuesta = db.Column(db.Integer, nullable=True)

    # FEAT-2026-09-04: cobro de la incidencia.
    #
    # cobrable es de tres estados a propósito, no un booleano: "sin definir"
    # no es lo mismo que "no se cobra". Lo primero es una decisión pendiente
    # que alguien debe tomar; lo segundo es una decisión ya tomada. Con un
    # booleano las dos se verían igual y las pendientes desaparecerían.
    cobrable = db.Column(db.String(20), default="Sin definir")   # Sin definir | Se cobra | No se cobra
    monto_cobro = db.Column(db.Numeric(14, 2), nullable=True)
    motivo_no_cobro = db.Column(db.Text, default="")
    factura_numero = db.Column(db.String(60), default="")
    factura_fecha = db.Column(db.Date, nullable=True)
    factura_url = db.Column(db.Text, default="")                 # PDF en Supabase Storage

    created_by = db.Column(db.String(200), default="")
    created_at = db.Column(db.DateTime(timezone=True), default=_utcnow)

    account = db.relationship("CSAccount", backref="incidencias")
    propiedad = db.relationship("CSPropiedad")
    seguimientos = db.relationship("CSIncidenciaSeguimiento", backref="incidencia",
                                   lazy=True, cascade="all, delete-orphan",
                                   order_by="CSIncidenciaSeguimiento.created_at.desc()")


class CSIncidenciaSeguimiento(db.Model):
    """FEAT-2026-10-05: bitácora de seguimiento de una incidencia.

    comentarios_operaciones guarda un solo texto y cada comentario nuevo
    pisaba el anterior: no quedaba rastro de qué se hizo ni cuándo. Aquí se
    acumulan; comentarios_operaciones se sigue llenando con el último para
    las vistas que ya lo leen.
    """
    __tablename__ = "cs_incidencia_seguimientos"
    id = db.Column(UUID(as_uuid=True), primary_key=True, default=_genuuid)
    incidencia_id = db.Column(UUID(as_uuid=True),
                              db.ForeignKey("cs_incidencias.id", ondelete="CASCADE"),
                              nullable=False, index=True)
    texto = db.Column(db.Text, nullable=False)
    autor = db.Column(db.String(200), default="")
    created_at = db.Column(db.DateTime(timezone=True), default=_utcnow)


@db.event.listens_for(CSIncidencia, "before_insert")
def _auto_folio_incidencia(mapper, connection, target):
    """Auto-asigna folio secuencial TK-XXXX si no se proporcionó."""
    if not target.folio:
        rows = connection.execute(
            db.text("SELECT folio FROM cs_incidencias WHERE folio IS NOT NULL")
        ).fetchall()
        max_num = 0
        for (folio,) in rows:
            if folio and "-" in folio:
                parts = folio.split("-")
                if len(parts) >= 2 and parts[-1].isdigit():
                    max_num = max(max_num, int(parts[-1]))
        target.folio = f"TK-{max_num + 1:04d}"


class CSEntregable(db.Model):
    """Entregable/flujo de servicio recurrente por cuenta."""
    __tablename__ = "cs_entregables"
    id = db.Column(UUID(as_uuid=True), primary_key=True, default=_genuuid)
    account_id = db.Column(UUID(as_uuid=True), db.ForeignKey("cs_accounts.id"), nullable=False)
    unidad_negocio = db.Column(db.String(30), default="")
    descripcion = db.Column(db.Text, nullable=False)
    fecha_entrega = db.Column(db.String(100), default="")  # "1 al 5 de cada mes"
    responsable = db.Column(db.String(120), default="")
    orden = db.Column(db.Integer, default=0)
    adjuntos = db.Column(db.JSON, default=list)
    created_at = db.Column(db.DateTime(timezone=True), default=_utcnow)


class CSWorkloadSurvey(db.Model):
    """Encuesta cerrada de carga operativa KAM por cuenta y periodo."""
    __tablename__ = "cs_workload_surveys"

    id = db.Column(UUID(as_uuid=True), primary_key=True, default=_genuuid)
    account_id = db.Column(UUID(as_uuid=True), db.ForeignKey("cs_accounts.id"), nullable=False, index=True)
    kam_id = db.Column(UUID(as_uuid=True), db.ForeignKey("users_crm.id"), nullable=True, index=True)
    periodo = db.Column(db.String(20), nullable=False, default="")

    horas_cliente = db.Column(db.String(30), default="")
    carga_esperada = db.Column(db.String(60), default="")
    motivo_carga = db.Column(db.String(100), default="")

    actividades_horas = db.Column(db.JSON, default=list)

    entregables_count = db.Column(db.String(60), default="")
    entregables_tipos = db.Column(db.JSON, default=list)
    frecuencia_entregable = db.Column(db.String(60), default="")
    horas_entregables = db.Column(db.String(30), default="")
    dependencia_externa = db.Column(db.String(80), default="")

    bloqueos_nivel = db.Column(db.String(40), default="")
    tipo_bloqueo = db.Column(db.String(100), default="")
    horas_bloqueos = db.Column(db.String(30), default="")
    recurrencia_bloqueo = db.Column(db.String(60), default="")

    reprogramaciones_count = db.Column(db.String(30), default="")
    incidencias_count = db.Column(db.String(30), default="")
    horas_incidencias = db.Column(db.String(30), default="")
    causa_incidencias = db.Column(db.String(100), default="")

    created_at = db.Column(db.DateTime(timezone=True), default=_utcnow)
    updated_at = db.Column(db.DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)

    account = db.relationship("CSAccount", backref="workload_surveys")
    kam = db.relationship("UserCRM", foreign_keys=[kam_id])


class CSOnboardingAccount(db.Model):
    __tablename__ = "cs_onboarding_accounts"
    id = db.Column(UUID(as_uuid=True), primary_key=True, default=_genuuid)
    nombre = db.Column(db.String(200), nullable=False)
    sucursales = db.Column(db.Integer, default=0)
    tarifa = db.Column(db.Numeric(14, 2), default=0)
    frecuencia = db.Column(db.String(30), default="mensual")
    mrr_proyectado = db.Column(db.Numeric(14, 2), default=0)
    kam_id = db.Column(UUID(as_uuid=True), db.ForeignKey("users_crm.id"), nullable=True)
    kam = db.relationship("UserCRM", foreign_keys=[kam_id])


class CSOpportunity(db.Model):
    __tablename__ = "cs_opportunities"
    id = db.Column(UUID(as_uuid=True), primary_key=True, default=_genuuid)
    account_id = db.Column(UUID(as_uuid=True), db.ForeignKey("cs_accounts.id"), nullable=True)
    prospecto_nombre = db.Column(db.String(200), default="")  # Empresa / prospecto (cuando no hay cuenta)
    contacto = db.Column(db.String(200), default="")  # Nombre de la persona
    contacto_telefono = db.Column(db.String(40), default="")
    contacto_email = db.Column(db.String(200), default="")
    tipo = db.Column(db.String(50), nullable=False)
    unidad_negocio = db.Column(db.String(30), default="")
    descripcion = db.Column(db.Text, default="")
    valor_estimado = db.Column(db.Numeric(14, 2), default=0)
    etapa = db.Column(db.String(30), default="prospeccion")
    kam_id = db.Column(UUID(as_uuid=True), db.ForeignKey("users_crm.id"), nullable=True)
    created_at = db.Column(db.DateTime(timezone=True), default=_utcnow)
    account = db.relationship("CSAccount", backref="opportunities")
    kam = db.relationship("UserCRM", foreign_keys=[kam_id])

    @property
    def cliente_nombre(self):
        if self.account:
            return self.account.nombre
        return self.prospecto_nombre or "Sin nombre"


class CSObjetivo(db.Model):
    """FEAT-2026-08-14: OKR / objetivo del cliente. Se muestra en el tab
    Overview del Client View.

    Es el objetivo que el CLIENTE quiere lograr (ej. "reducir incidencias
    de plaga a menos de 5 por trimestre"), no una meta comercial nuestra.
    """
    __tablename__ = "cs_objetivos"

    id = db.Column(UUID(as_uuid=True), primary_key=True, default=_genuuid)
    account_id = db.Column(UUID(as_uuid=True), db.ForeignKey("cs_accounts.id"), nullable=False, index=True)
    titulo = db.Column(db.String(300), nullable=False)
    descripcion = db.Column(db.Text, default="")
    metrica = db.Column(db.String(120), default="")       # "Incidencias por trimestre"
    valor_objetivo = db.Column(db.Numeric(14, 2), nullable=True)
    valor_actual = db.Column(db.Numeric(14, 2), nullable=True)
    unidad = db.Column(db.String(30), default="")          # "%", "hrs", "incidencias"
    fecha_objetivo = db.Column(db.Date, nullable=True)
    estatus = db.Column(db.String(30), default="En progreso")  # En progreso / Logrado / En riesgo
    # FIX-2026-08-14: 'bajar' para metas de reducción (bajar incidencias,
    # bajar tiempo de respuesta). Sin esto el avance salía invertido.
    direccion = db.Column(db.String(10), default="subir")      # subir / bajar
    orden = db.Column(db.Integer, default=0)
    created_by = db.Column(db.String(200), default="")
    created_at = db.Column(db.DateTime(timezone=True), default=_utcnow)
    updated_at = db.Column(db.DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)

    account = db.relationship("CSAccount", backref="objetivos")
    # Punto de partida para medir avance en metas de reducción.
    valor_inicial = db.Column(db.Numeric(14, 2), nullable=True)

    @property
    def progreso_pct(self):
        """% de avance hacia el objetivo, 0-100.

        'subir'  → avanzar es acercarse a un valor mayor (ventas, cobertura).
        'bajar'  → avanzar es reducir (incidencias, horas de respuesta). Se
                   mide contra valor_inicial; si no hay, se usa el actual como
                   punto de partida, lo que da 0% hasta que el valor baje.
        """
        if self.valor_objetivo is None or self.valor_actual is None:
            return None
        meta = float(self.valor_objetivo)
        actual = float(self.valor_actual)

        if (self.direccion or "subir") == "bajar":
            inicio = float(self.valor_inicial) if self.valor_inicial is not None else actual
            if inicio <= meta:                      # ya se partía en la meta o mejor
                return 100 if actual <= meta else 0
            avance = (inicio - actual) / (inicio - meta)
            return max(0, min(100, round(avance * 100)))

        if meta == 0:
            return None
        return max(0, min(100, round(actual / meta * 100)))


class CSDocumento(db.Model):
    """FEAT-2026-08-14: enlace a contrato, carpeta de Drive, Figma o acceso.

    Complementa CSAccount.adjuntos (archivos subidos): esto son LINKS a
    recursos que viven fuera del CRM.
    """
    __tablename__ = "cs_documentos"

    TIPOS = ["Contrato", "Drive", "Figma", "Acceso", "Propuesta", "Reporte", "Otro"]

    id = db.Column(UUID(as_uuid=True), primary_key=True, default=_genuuid)
    account_id = db.Column(UUID(as_uuid=True), db.ForeignKey("cs_accounts.id"), nullable=False, index=True)
    titulo = db.Column(db.String(300), nullable=False)
    tipo = db.Column(db.String(40), default="Otro")
    url = db.Column(db.Text, nullable=False)
    descripcion = db.Column(db.Text, default="")
    orden = db.Column(db.Integer, default=0)
    created_by = db.Column(db.String(200), default="")
    created_at = db.Column(db.DateTime(timezone=True), default=_utcnow)

    account = db.relationship("CSAccount", backref="documentos")


# ──────────────────────────────────────────────
# FEAT-2026-08-21: comisiones multi-UN por etapa
# La bolsa que cada UN ya paga se reparte entre 4 etapas y cada
# quien cobra las que hizo. No incrementa el costo de comisión.
# La lógica de cálculo vive en comisiones.py.
# ──────────────────────────────────────────────
class ComisionTasa(db.Model):
    """Tasa por UN. Un tramo con monto_hasta NULL es una tasa fija;
    varios tramos modelan un escalonado como el de Pestex."""
    __tablename__ = "comision_tasas"

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    unidad = db.Column(db.String(40), nullable=False, index=True)
    monto_desde = db.Column(db.Numeric(14, 2), nullable=False, default=0)
    monto_hasta = db.Column(db.Numeric(14, 2), nullable=True)   # NULL = sin tope
    tasa = db.Column(db.Numeric(6, 4), nullable=False)          # 0.4000 = 40%
    modalidad = db.Column(db.String(60), default="Pago único, mes 1")
    # FEAT-2026-08-26: tasa propia para ventas cruzadas. Cuando el lead tiene
    # dos o más unidades en juego se usa esta en vez de la de la unidad dueña,
    # para que vender cruzado no pague menos que vender solo.
    es_multi_un = db.Column(db.Boolean, nullable=False, default=False)
    regla_origen = db.Column(db.Text, default="")
    nota = db.Column(db.Text, default="")                       # candados y salvedades
    activo = db.Column(db.Boolean, default=True, nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), default=_utcnow)


class ComisionEtapa(db.Model):
    """Las 4 etapas del tabulador y su peso. Deben sumar 1.0000."""
    __tablename__ = "comision_etapas"

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    clave = db.Column(db.String(40), nullable=False, unique=True)
    nombre = db.Column(db.String(80), nullable=False)
    peso = db.Column(db.Numeric(6, 4), nullable=False)
    descripcion = db.Column(db.Text, default="")
    orden = db.Column(db.Integer, nullable=False, default=0)


class ComisionDescuento(db.Model):
    """Castigo por cerrar debajo de lista.

    descuento_desde es el PISO EXCLUSIVO del tramo. El precio de lista
    (descuento = 0) NO se resuelve aquí: comisiones.py le asigna factor
    1.0 antes de consultar esta tabla. En el tabulador original el tramo
    del 85% aparece con piso 0.0%, lo que haría que una venta sin
    descuento cobrara 85%.
    """
    __tablename__ = "comision_descuentos"

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    descuento_desde = db.Column(db.Numeric(6, 4), nullable=False)
    factor = db.Column(db.Numeric(6, 4), nullable=False)
    etiqueta = db.Column(db.String(120), default="")
    requiere_autorizacion = db.Column(db.Boolean, default=False, nullable=False)


class ComisionPolitica(db.Model):
    """Cuándo se autoriza el pago de las comisiones del mes. Una sola fila.

    FEAT-2026-08-26: la meta habilita el pago. Las comisiones se calculan y
    congelan al cerrar cada venta, como siempre; lo que decide esta política
    es si al cierre de mes se autorizan o se retienen.

    Deliberadamente NO define qué pasa con lo retenido. Que una comisión
    retenida se pierda o se arrastre al mes siguiente es una decisión de
    dirección con implicaciones laborales, y se toma mes con mes desde la
    pantalla del corte: liberar o cancelar. El sistema deja el estado, no
    la política.
    """
    __tablename__ = "comision_politica"

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    meta_habilita_pago = db.Column(db.Boolean, nullable=False, default=False)
    # 1.0000 = hay que llegar al 100% de la meta para que se autorice
    umbral = db.Column(db.Numeric(6, 4), nullable=False, default=1)
    # contra qué meta se mide: total | recurrente | eventual
    base = db.Column(db.String(20), nullable=False, default="total")
    nota = db.Column(db.Text, default="")
    actualizado_en = db.Column(db.DateTime(timezone=True), default=_utcnow,
                               onupdate=_utcnow)

    @staticmethod
    def vigente():
        """La política actual, creándola apagada si aún no existe."""
        p = ComisionPolitica.query.first()
        if not p:
            p = ComisionPolitica(meta_habilita_pago=False, umbral=1, base="total")
            db.session.add(p)
            db.session.flush()
        return p


class ComisionCorte(db.Model):
    """El corte de un vendedor en un mes: qué vendió, qué meta tenía, y en
    qué quedaron sus comisiones.

    Se guarda el resultado en vez de recalcularlo cada vez porque es la
    constancia de una decisión: quién autorizó o retuvo, y cuándo.
    """
    __tablename__ = "comision_cortes"
    __table_args__ = (db.UniqueConstraint("usuario_id", "mes", name="uq_corte_usuario_mes"),)

    id = db.Column(UUID(as_uuid=True), primary_key=True, default=_genuuid)
    usuario_id = db.Column(UUID(as_uuid=True), db.ForeignKey("usuarios.id"),
                           nullable=False, index=True)
    mes = db.Column(db.String(7), nullable=False, index=True)   # '2026-08'
    meta_mxn = db.Column(db.Numeric(14, 2), nullable=False, default=0)
    vendido_mxn = db.Column(db.Numeric(14, 2), nullable=False, default=0)
    cumplimiento = db.Column(db.Numeric(6, 4), nullable=False, default=0)  # 0.76 = 76%
    comision_mxn = db.Column(db.Numeric(14, 2), nullable=False, default=0)
    # autorizada | retenida | cancelada
    estado = db.Column(db.String(20), nullable=False, default="retenida")
    motivo = db.Column(db.Text, default="")
    decidido_por = db.Column(db.String(120), default="")
    decidido_en = db.Column(db.DateTime(timezone=True), default=_utcnow,
                            onupdate=_utcnow)

    usuario = db.relationship("Usuario")

    def to_dict(self):
        return {
            "id": str(self.id),
            "usuario_id": str(self.usuario_id),
            "vendedor": self.usuario.nombre if self.usuario else None,
            "mes": self.mes,
            "meta_mxn": float(self.meta_mxn or 0),
            "vendido_mxn": float(self.vendido_mxn or 0),
            "cumplimiento": float(self.cumplimiento or 0),
            "comision_mxn": float(self.comision_mxn or 0),
            "estado": self.estado,
            "motivo": self.motivo or "",
            "decidido_por": self.decidido_por or "",
            "decidido_en": self.decidido_en.isoformat() if self.decidido_en else None,
        }


class LeadAtribucion(db.Model):
    """Quién hizo cada etapa de un lead. Se propone automáticamente al
    mover el lead en el pipeline; el gerente puede corregirlo y entonces
    es_automatica queda en False para no volver a pisarlo."""
    __tablename__ = "lead_atribuciones"
    __table_args__ = (db.UniqueConstraint("lead_id", "etapa", name="uq_lead_etapa"),)

    id = db.Column(UUID(as_uuid=True), primary_key=True, default=_genuuid)
    lead_id = db.Column(UUID(as_uuid=True), db.ForeignKey("leads.id", ondelete="CASCADE"),
                        nullable=False, index=True)
    etapa = db.Column(db.String(40), nullable=False)
    usuario_id = db.Column(UUID(as_uuid=True), db.ForeignKey("usuarios.id"), nullable=True)
    es_automatica = db.Column(db.Boolean, default=True, nullable=False)
    definida_por = db.Column(db.String(200), default="")
    created_at = db.Column(db.DateTime(timezone=True), default=_utcnow)
    updated_at = db.Column(db.DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)

    usuario = db.relationship("Usuario")


class SaleParticipacion(db.Model):
    """Reparto congelado al cerrar la venta. No se recalcula: si mañana
    cambian los pesos, lo ya pagado no se mueve."""
    __tablename__ = "sale_participaciones"

    id = db.Column(UUID(as_uuid=True), primary_key=True, default=_genuuid)
    sale_id = db.Column(UUID(as_uuid=True), db.ForeignKey("sales.id", ondelete="CASCADE"),
                        nullable=False, index=True)
    usuario_id = db.Column(UUID(as_uuid=True), db.ForeignKey("usuarios.id"),
                           nullable=True, index=True)
    etapas = db.Column(db.Text, nullable=False, default="")     # "Prospectar, Cita"
    porcentaje = db.Column(db.Numeric(6, 4), nullable=False)    # 0.3000 = 30%
    monto = db.Column(db.Numeric(14, 2), nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), default=_utcnow)

    usuario = db.relationship("Usuario")


# ──────────────────────────────────────────────
# Tabla: actividad_log (auditoría)
# ──────────────────────────────────────────────
class ActividadLog(db.Model):
    __tablename__ = "actividad_log"

    id = db.Column(UUID(as_uuid=True), primary_key=True, default=_genuuid)
    usuario_nombre = db.Column(db.String(150), nullable=True)
    usuario_id = db.Column(UUID(as_uuid=True), nullable=True)
    accion = db.Column(db.String(50), nullable=False)
    entidad = db.Column(db.String(50), nullable=False)
    entidad_id = db.Column(UUID(as_uuid=True), nullable=True)
    detalle = db.Column(db.Text, nullable=True)
    fecha = db.Column(db.DateTime(timezone=True), default=_utcnow, nullable=False)

    def to_dict(self):
        return {
            "id": str(self.id),
            "usuario_nombre": self.usuario_nombre,
            "accion": self.accion,
            "entidad": self.entidad,
            "entidad_id": str(self.entidad_id) if self.entidad_id else None,
            "detalle": self.detalle,
            "fecha": self.fecha.isoformat(),
        }


# ──────────────────────────────────────────────
# SAVIO — Sincronización de cobranza y suscripciones
# Solo lectura desde la API de Savio. Nunca escribimos a Savio.
# Fuente de verdad para MRR del grupo.
# ──────────────────────────────────────────────

class SavioCustomer(db.Model):
    __tablename__ = "savio_customers"

    customer_id = db.Column(db.String(64), primary_key=True)  # ID nativo de Savio
    name = db.Column(db.String(255), nullable=True)
    legal_name = db.Column(db.String(255), nullable=True)
    tax_id = db.Column(db.String(20), nullable=True, index=True)  # RFC
    city = db.Column(db.String(120), nullable=True)
    state = db.Column(db.String(120), nullable=True)
    current_state = db.Column(db.String(60), nullable=True)  # active, paused, cancelled
    unit = db.Column(db.String(40), nullable=True)  # aromatex, pestex, weldex, weldu
    raw_data = db.Column(db.JSON, nullable=True)
    updated_at = db.Column(db.DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False)

    def to_dict(self):
        return {
            "customer_id": self.customer_id,
            "name": self.name,
            "legal_name": self.legal_name,
            "tax_id": self.tax_id,
            "city": self.city,
            "state": self.state,
            "current_state": self.current_state,
            "unit": self.unit,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }


class SavioSubscription(db.Model):
    __tablename__ = "savio_subscriptions"

    id = db.Column(db.String(64), primary_key=True)  # ID nativo de Savio
    customer_id = db.Column(db.String(64), nullable=True, index=True)  # sin FK: Savio mirror, ver SavioPayment
    description = db.Column(db.Text, nullable=True)
    mrr = db.Column(db.Numeric(14, 2), nullable=True)  # PRE-IVA. Fuente de verdad para MRR.
    amount = db.Column(db.Numeric(14, 2), nullable=True)
    status = db.Column(db.String(40), nullable=True)
    start_date = db.Column(db.Date, nullable=True)
    contract_end_date = db.Column(db.Date, nullable=True)
    uen = db.Column(db.String(120), nullable=True)  # UEN crudo de Savio (ej. "AROMATEX RECURRENTE")
    unit = db.Column(db.String(40), nullable=True, index=True)  # clasificado: aromatex/pestex/weldex/weldu
    type = db.Column(db.String(40), nullable=True)  # recurrente, eventual, poliza, refacturacion
    sum_mrr = db.Column(db.Boolean, default=False, nullable=False)  # ¿este registro suma al MRR?
    raw_data = db.Column(db.JSON, nullable=True)
    updated_at = db.Column(db.DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False)

    # Sin FK de DB pero relationship explicit para queries (customer.subscriptions, etc).
    customer = db.relationship(
        "SavioCustomer",
        primaryjoin="SavioSubscription.customer_id == SavioCustomer.customer_id",
        foreign_keys="SavioSubscription.customer_id",
        backref="subscriptions",
        lazy="joined",
        viewonly=True,
    )

    def to_dict(self):
        return {
            "id": self.id,
            "customer_id": self.customer_id,
            "description": self.description,
            "mrr": float(self.mrr) if self.mrr else 0,
            "amount": float(self.amount) if self.amount else 0,
            "status": self.status,
            "start_date": self.start_date.isoformat() if self.start_date else None,
            "contract_end_date": self.contract_end_date.isoformat() if self.contract_end_date else None,
            "uen": self.uen,
            "unit": self.unit,
            "type": self.type,
            "sum_mrr": self.sum_mrr,
        }


class SavioInvoice(db.Model):
    __tablename__ = "savio_invoices"

    id = db.Column(db.String(64), primary_key=True)
    customer_id = db.Column(db.String(64), nullable=True, index=True)  # sin FK: Savio mirror
    customer_name = db.Column(db.String(255), nullable=True)
    invoice_number = db.Column(db.String(80), nullable=True)
    amount = db.Column(db.Numeric(14, 2), nullable=True)  # CON IVA. NO usar para MRR.
    status = db.Column(db.String(40), nullable=True)
    date = db.Column(db.Date, nullable=True, index=True)
    uen = db.Column(db.String(120), nullable=True)
    unit = db.Column(db.String(40), nullable=True, index=True)
    type = db.Column(db.String(40), nullable=True)
    sum_mrr = db.Column(db.Boolean, default=False, nullable=False)
    sub = db.Column(db.String(40), nullable=True)  # intendencia / weldex_recurrente / weldex_eventual
    description = db.Column(db.Text, nullable=True)
    raw_data = db.Column(db.JSON, nullable=True)
    updated_at = db.Column(db.DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False)

    def to_dict(self):
        return {
            "id": self.id,
            "customer_id": self.customer_id,
            "customer_name": self.customer_name,
            "invoice_number": self.invoice_number,
            "amount": float(self.amount) if self.amount else 0,
            "status": self.status,
            "date": self.date.isoformat() if self.date else None,
            "uen": self.uen,
            "unit": self.unit,
            "type": self.type,
            "sub": self.sub,
        }


class SavioPayment(db.Model):
    __tablename__ = "savio_payments"

    id = db.Column(db.String(64), primary_key=True)
    # No FKs: Savio es source of truth, solo importamos slices (90d) — no garantizar
    # integridad referencial local. invoice_id/customer_id quedan indexed para joins.
    invoice_id = db.Column(db.String(64), nullable=True, index=True)
    customer_id = db.Column(db.String(64), nullable=True, index=True)
    amount = db.Column(db.Numeric(14, 2), nullable=True)
    date = db.Column(db.Date, nullable=True, index=True)
    method = db.Column(db.String(60), nullable=True)
    raw_data = db.Column(db.JSON, nullable=True)
    updated_at = db.Column(db.DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False)

    def to_dict(self):
        return {
            "id": self.id,
            "invoice_id": self.invoice_id,
            "customer_id": self.customer_id,
            "amount": float(self.amount) if self.amount else 0,
            "date": self.date.isoformat() if self.date else None,
            "method": self.method,
        }


class SavioSyncState(db.Model):
    """Watermark de última sincronización exitosa por recurso Savio
    (invoices/payments). FEAT-2026-07-22: permite sync incremental
    (start_date = último watermark) en vez de re-descargar el año
    completo en cada corrida — pedido de Savio (Nacho) por volumen de
    llamadas a su API."""
    __tablename__ = "savio_sync_state"

    resource = db.Column(db.String(40), primary_key=True)  # "invoices" / "payments"
    last_synced_at = db.Column(db.DateTime(timezone=True), nullable=True)
    updated_at = db.Column(db.DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False)


# ──────────────────────────────────────────────
# CUSTOMER MASTER — agrupa múltiples RFCs/customers (Savio + Zoho) bajo una
# misma entidad comercial. Foundation para el bridge Savio→CSAccount.
# ──────────────────────────────────────────────

class CustomerMaster(db.Model):
    __tablename__ = "customer_master"

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    master_name = db.Column(db.String(255), nullable=True)
    zoho_account_id = db.Column(db.String(64), nullable=True)
    savio_customer_ids = db.Column(db.Text, nullable=True)  # CSV de IDs (legacy compat)
    cs_account_id = db.Column(UUID(as_uuid=True), nullable=True)  # link al sistema CS local
    created_at = db.Column(db.DateTime(timezone=True), default=_utcnow, nullable=False)
    updated_at = db.Column(db.DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False)

    rfcs = db.relationship("CustomerRfc", backref="master", lazy="joined", cascade="all, delete-orphan")

    def to_dict(self):
        return {
            "id": self.id,
            "master_name": self.master_name,
            "zoho_account_id": self.zoho_account_id,
            "savio_customer_ids": self.savio_customer_ids,
            "cs_account_id": str(self.cs_account_id) if self.cs_account_id else None,
            "rfcs": [r.to_dict() for r in self.rfcs],
        }


class CustomerRfc(db.Model):
    __tablename__ = "customer_rfcs"

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    master_id = db.Column(db.Integer, db.ForeignKey("customer_master.id", ondelete="CASCADE"), nullable=False, index=True)
    # rfc NO es único: múltiples savio_customers comparten "XAXX010101000" (público en general MX)
    rfc = db.Column(db.String(20), nullable=False, index=True)
    legal_name = db.Column(db.String(255), nullable=True)
    # savio_customer_id sí es único: cada cliente Savio sólo aparece una vez
    savio_customer_id = db.Column(db.String(64), nullable=True, unique=True, index=True)

    def to_dict(self):
        return {
            "id": self.id,
            "master_id": self.master_id,
            "rfc": self.rfc,
            "legal_name": self.legal_name,
            "savio_customer_id": self.savio_customer_id,
        }


# ──────────────────────────────────────────────
# SDR — Sales Development Representative
# Port directo de vendedores.cloud (sdr*.js + sdr_*/sdr_dir_* tables).
# Dos sub-sistemas: SDR clásico (sdr_results) y SDR Directivo (sdr_dir_*).
# ──────────────────────────────────────────────


class SdrResult(db.Model):
    """Resultados scrapeados de Meta Ads / Google Maps. Cola de leads
    pre-asignación a vendedor. Status: nuevo/asignado/descartado/corporativo."""
    __tablename__ = "sdr_results"

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    business_name = db.Column(db.Text, nullable=False)
    instagram_handle = db.Column(db.Text, default="", nullable=True)
    whatsapp = db.Column(db.Text, default="", nullable=True)
    address = db.Column(db.Text, default="", nullable=True)
    state = db.Column(db.String(120), default="", nullable=True)
    city = db.Column(db.String(120), default="", nullable=True)
    rating = db.Column(db.Float, nullable=True)
    reviews = db.Column(db.Integer, default=0, nullable=False)
    branches = db.Column(db.Integer, default=1, nullable=False)
    source = db.Column(db.String(60), default="", nullable=True)
    unit = db.Column(db.String(40), nullable=False, index=True)
    status = db.Column(db.String(40), default="nuevo", nullable=False, index=True)  # nuevo/asignado/descartado/corporativo
    assigned_to = db.Column(db.Integer, nullable=True, index=True)  # ref to legacy users.id (int) — no FK to leads-manager Usuario (UUID)
    assigned_at = db.Column(db.DateTime(timezone=True), nullable=True)
    meta_ad_url = db.Column(db.Text, default="", nullable=True)
    facebook_url = db.Column(db.Text, default="", nullable=True)
    website = db.Column(db.Text, default="", nullable=True)
    maps_url = db.Column(db.Text, default="", nullable=True)
    wa_source = db.Column(db.Text, default="", nullable=True)
    created_at = db.Column(db.DateTime(timezone=True), default=_utcnow, nullable=False)

    def to_dict(self):
        return {
            "id": self.id, "business_name": self.business_name,
            "instagram_handle": self.instagram_handle, "whatsapp": self.whatsapp,
            "address": self.address, "state": self.state, "city": self.city,
            "rating": self.rating, "reviews": self.reviews, "branches": self.branches,
            "source": self.source, "unit": self.unit, "status": self.status,
            "assigned_to": self.assigned_to,
            "assigned_at": self.assigned_at.isoformat() if self.assigned_at else None,
            "meta_ad_url": self.meta_ad_url, "facebook_url": self.facebook_url,
            "website": self.website, "maps_url": self.maps_url, "wa_source": self.wa_source,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class SdrDirMasterCompany(db.Model):
    """Lista maestra de target accounts del SDR Directivo. El engine las procesa
    en priority_order. Apollo query es la base de búsqueda; Lusha enriquece
    contactos. tam = A/B/C (TAM tier)."""
    __tablename__ = "sdr_dir_master_companies"

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    priority_order = db.Column(db.Integer, nullable=False)
    company_name = db.Column(db.Text, nullable=False)
    apollo_query = db.Column(db.Text, nullable=False)
    sector = db.Column(db.Text, nullable=False)
    tam = db.Column(db.String(10), nullable=True)  # A / B / C
    origen = db.Column(db.String(60), nullable=True)
    sucursales = db.Column(db.Integer, nullable=True)
    estados = db.Column(db.Text, nullable=True)  # CSV de estados
    seniorities = db.Column(db.Text, nullable=True)  # CSV
    departments = db.Column(db.Text, nullable=True)  # CSV
    priority_titles = db.Column(db.Text, nullable=True)  # CSV
    requires_manual = db.Column(db.Boolean, default=False, nullable=False)
    notes = db.Column(db.Text, nullable=True)
    unit = db.Column(db.String(40), default="aromatex", nullable=False, index=True)
    status = db.Column(db.String(40), default="pending", nullable=False, index=True)
    contacts_found = db.Column(db.Integer, default=0, nullable=False)
    lusha_credits_used = db.Column(db.Integer, default=0, nullable=False)
    last_attempt_at = db.Column(db.DateTime(timezone=True), nullable=True)
    processed_at = db.Column(db.DateTime(timezone=True), nullable=True)
    skip_reason = db.Column(db.Text, nullable=True)
    apollo_alt_queries = db.Column(db.Text, nullable=True)
    apollo_industry = db.Column(db.Text, nullable=True)
    country = db.Column(db.String(40), default="Mexico", nullable=True)
    exclude_keywords = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime(timezone=True), default=_utcnow, nullable=False)
    updated_at = db.Column(db.DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False)

    __table_args__ = (
        db.Index("idx_sdr_master_status_priority", "status", "priority_order"),
        db.Index("idx_sdr_master_unit_status", "unit", "status"),
    )

    def to_dict(self):
        return {
            "id": self.id, "priority_order": self.priority_order,
            "company_name": self.company_name, "apollo_query": self.apollo_query,
            "sector": self.sector, "tam": self.tam, "origen": self.origen,
            "sucursales": self.sucursales, "estados": self.estados,
            "seniorities": self.seniorities, "departments": self.departments,
            "priority_titles": self.priority_titles,
            "requires_manual": self.requires_manual, "notes": self.notes,
            "unit": self.unit, "status": self.status,
            "contacts_found": self.contacts_found,
            "lusha_credits_used": self.lusha_credits_used,
            "last_attempt_at": self.last_attempt_at.isoformat() if self.last_attempt_at else None,
            "processed_at": self.processed_at.isoformat() if self.processed_at else None,
            "skip_reason": self.skip_reason,
            "apollo_alt_queries": self.apollo_alt_queries,
            "apollo_industry": self.apollo_industry, "country": self.country,
            "exclude_keywords": self.exclude_keywords,
        }


class SdrDirSuggestion(db.Model):
    """Sugerencias de empresas/contactos al directivo (pre-secuencia)."""
    __tablename__ = "sdr_dir_suggestions"

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    company_name = db.Column(db.Text, nullable=True)
    company_domain = db.Column(db.Text, nullable=True)
    company_industry = db.Column(db.Text, nullable=True)
    company_size = db.Column(db.String(40), nullable=True)
    company_country = db.Column(db.String(40), default="Mexico", nullable=True)
    unit = db.Column(db.String(40), nullable=True, index=True)
    suggested_to = db.Column(db.Integer, nullable=True, index=True)  # legacy users.id
    suggested_at = db.Column(db.DateTime(timezone=True), default=_utcnow, nullable=False)
    status = db.Column(db.String(40), default="pendiente", nullable=False, index=True)

    def to_dict(self):
        return {
            "id": self.id, "company_name": self.company_name,
            "company_domain": self.company_domain,
            "company_industry": self.company_industry,
            "company_size": self.company_size,
            "company_country": self.company_country, "unit": self.unit,
            "suggested_to": self.suggested_to,
            "suggested_at": self.suggested_at.isoformat() if self.suggested_at else None,
            "status": self.status,
        }


class SdrDirSequence(db.Model):
    """Secuencia de cold outreach activa. 1 contacto = 1 secuencia.
    Sincronizada con Lemlist (lemlist_campaign_id, lemlist_lead_id)."""
    __tablename__ = "sdr_dir_sequences"

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    company_name = db.Column(db.Text, nullable=True, index=True)
    company_domain = db.Column(db.Text, nullable=True)
    contact_name = db.Column(db.Text, nullable=True)
    contact_title = db.Column(db.Text, nullable=True)
    contact_email = db.Column(db.Text, nullable=True, index=True)
    contact_phone = db.Column(db.Text, nullable=True)
    contact_linkedin = db.Column(db.Text, nullable=True)
    whatsapp_verified = db.Column(db.Boolean, default=False, nullable=False)
    whatsapp_link = db.Column(db.Text, nullable=True)
    unit = db.Column(db.String(40), nullable=True, index=True)
    assigned_to = db.Column(db.Integer, nullable=True, index=True)
    status = db.Column(db.String(40), default="activa", nullable=False, index=True)
    current_step = db.Column(db.Integer, default=0, nullable=False)
    first_channel = db.Column(db.String(40), default="email", nullable=False)
    lemlist_campaign_id = db.Column(db.Text, nullable=True)
    lemlist_lead_id = db.Column(db.Text, nullable=True)
    last_action_at = db.Column(db.DateTime(timezone=True), nullable=True)
    next_action_at = db.Column(db.DateTime(timezone=True), nullable=True)
    paused_reason = db.Column(db.Text, nullable=True)
    notes = db.Column(db.Text, nullable=True)
    lead_state = db.Column(db.String(60), default="sin_respuesta", nullable=False, index=True)
    state_reason = db.Column(db.Text, nullable=True)
    state_changed_at = db.Column(db.DateTime(timezone=True), nullable=True)
    master_company_id = db.Column(db.Integer, db.ForeignKey("sdr_dir_master_companies.id"), nullable=True, index=True)
    created_at = db.Column(db.DateTime(timezone=True), default=_utcnow, nullable=False)

    history = db.relationship("SdrDirHistory", backref="sequence", lazy="dynamic", cascade="all, delete-orphan")

    def to_dict(self):
        return {
            "id": self.id, "company_name": self.company_name,
            "company_domain": self.company_domain,
            "contact_name": self.contact_name, "contact_title": self.contact_title,
            "contact_email": self.contact_email, "contact_phone": self.contact_phone,
            "contact_linkedin": self.contact_linkedin,
            "whatsapp_verified": self.whatsapp_verified,
            "whatsapp_link": self.whatsapp_link,
            "unit": self.unit, "assigned_to": self.assigned_to,
            "status": self.status, "current_step": self.current_step,
            "first_channel": self.first_channel,
            "lemlist_campaign_id": self.lemlist_campaign_id,
            "lemlist_lead_id": self.lemlist_lead_id,
            "last_action_at": self.last_action_at.isoformat() if self.last_action_at else None,
            "next_action_at": self.next_action_at.isoformat() if self.next_action_at else None,
            "paused_reason": self.paused_reason, "notes": self.notes,
            "lead_state": self.lead_state, "state_reason": self.state_reason,
            "state_changed_at": self.state_changed_at.isoformat() if self.state_changed_at else None,
            "master_company_id": self.master_company_id,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class SdrDirHistory(db.Model):
    """Per-step history de cada secuencia (envíos)."""
    __tablename__ = "sdr_dir_history"

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    sequence_id = db.Column(db.Integer, db.ForeignKey("sdr_dir_sequences.id", ondelete="CASCADE"), nullable=True, index=True)
    step_number = db.Column(db.Integer, nullable=True)
    channel = db.Column(db.String(40), nullable=True)
    message_preview = db.Column(db.Text, nullable=True)
    status = db.Column(db.String(40), default="enviado", nullable=False)
    sent_at = db.Column(db.DateTime(timezone=True), default=_utcnow, nullable=False)

    def to_dict(self):
        return {
            "id": self.id, "sequence_id": self.sequence_id,
            "step_number": self.step_number, "channel": self.channel,
            "message_preview": self.message_preview, "status": self.status,
            "sent_at": self.sent_at.isoformat() if self.sent_at else None,
        }


class SdrDirEngineConfig(db.Model):
    """Config del engine SDR por unidad de negocio. PK = unit."""
    __tablename__ = "sdr_dir_engine_config"

    unit = db.Column(db.String(40), primary_key=True)
    enabled = db.Column(db.Boolean, default=False, nullable=False)
    max_companies_per_day = db.Column(db.Integer, default=10, nullable=False)
    max_contacts_per_company = db.Column(db.Integer, default=2, nullable=False)
    max_lusha_credits_per_day = db.Column(db.Integer, default=25, nullable=False)
    min_lusha_balance_alert = db.Column(db.Integer, default=50, nullable=False)
    lemlist_master_campaign_id = db.Column(db.Text, nullable=True)
    cron_hour = db.Column(db.Integer, default=9, nullable=False)
    cron_minute = db.Column(db.Integer, default=0, nullable=False)
    last_run_at = db.Column(db.DateTime(timezone=True), nullable=True)
    last_run_summary = db.Column(db.Text, nullable=True)
    # TAM-aware enrichment policies
    tam_a_enrich_phone = db.Column(db.Boolean, default=True, nullable=False)
    tam_bc_enrich_phone = db.Column(db.Boolean, default=False, nullable=False)
    tam_a_phones_per_company = db.Column(db.Integer, default=2, nullable=False)
    tam_bc_phones_per_company = db.Column(db.Integer, default=0, nullable=False)
    # Lusha credit budget
    lusha_monthly_limit = db.Column(db.Integer, default=600, nullable=False)
    lusha_hard_cap = db.Column(db.Boolean, default=True, nullable=False)
    lusha_alert_threshold = db.Column(db.Float, default=0.8, nullable=False)
    updated_at = db.Column(db.DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False)

    def to_dict(self):
        return {
            "unit": self.unit, "enabled": self.enabled,
            "max_companies_per_day": self.max_companies_per_day,
            "max_contacts_per_company": self.max_contacts_per_company,
            "max_lusha_credits_per_day": self.max_lusha_credits_per_day,
            "min_lusha_balance_alert": self.min_lusha_balance_alert,
            "lemlist_master_campaign_id": self.lemlist_master_campaign_id,
            "cron_hour": self.cron_hour, "cron_minute": self.cron_minute,
            "last_run_at": self.last_run_at.isoformat() if self.last_run_at else None,
            "last_run_summary": self.last_run_summary,
            "tam_a_enrich_phone": self.tam_a_enrich_phone,
            "tam_bc_enrich_phone": self.tam_bc_enrich_phone,
            "tam_a_phones_per_company": self.tam_a_phones_per_company,
            "tam_bc_phones_per_company": self.tam_bc_phones_per_company,
            "lusha_monthly_limit": self.lusha_monthly_limit,
            "lusha_hard_cap": self.lusha_hard_cap,
            "lusha_alert_threshold": self.lusha_alert_threshold,
        }


class SdrDirEngineRun(db.Model):
    """Una fila por corrida del engine. Trackea resultados y errores."""
    __tablename__ = "sdr_dir_engine_runs"

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    unit = db.Column(db.String(40), nullable=False, index=True)
    started_at = db.Column(db.DateTime(timezone=True), default=_utcnow, nullable=False)
    finished_at = db.Column(db.DateTime(timezone=True), nullable=True)
    status = db.Column(db.String(40), nullable=True)
    companies_attempted = db.Column(db.Integer, default=0, nullable=False)
    companies_processed = db.Column(db.Integer, default=0, nullable=False)
    companies_no_contacts = db.Column(db.Integer, default=0, nullable=False)
    contacts_pushed_to_lemlist = db.Column(db.Integer, default=0, nullable=False)
    lusha_credits_used = db.Column(db.Integer, default=0, nullable=False)
    apollo_calls = db.Column(db.Integer, default=0, nullable=False)
    total_cost_usd = db.Column(db.Float, default=0, nullable=False)
    error_log = db.Column(db.Text, nullable=True)
    details_json = db.Column(db.JSON, nullable=True)

    def to_dict(self):
        return {
            "id": self.id, "unit": self.unit,
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "finished_at": self.finished_at.isoformat() if self.finished_at else None,
            "status": self.status,
            "companies_attempted": self.companies_attempted,
            "companies_processed": self.companies_processed,
            "companies_no_contacts": self.companies_no_contacts,
            "contacts_pushed_to_lemlist": self.contacts_pushed_to_lemlist,
            "lusha_credits_used": self.lusha_credits_used,
            "apollo_calls": self.apollo_calls,
            "total_cost_usd": self.total_cost_usd,
            "error_log": self.error_log,
        }


class ChatbotConfig(db.Model):
    """Config del chatbot por unidad. Single-row por unit (PK).
    Reemplazo del archivo legacy chatbot_config en SQLite."""
    __tablename__ = "chatbot_config"

    unit = db.Column(db.String(40), primary_key=True)
    phone_number_id = db.Column(db.String(80), nullable=True)
    wa_business_account_id = db.Column(db.String(80), nullable=True)
    wa_access_token = db.Column(db.Text, nullable=True)
    webhook_verify_token = db.Column(db.String(120), nullable=True, index=True)
    closer_user_id = db.Column(UUID(as_uuid=True), nullable=True)
    active = db.Column(db.Boolean, default=True, nullable=False)

    def to_dict(self):
        return {
            "unit": self.unit, "phone_number_id": self.phone_number_id,
            "wa_business_account_id": self.wa_business_account_id,
            "wa_access_token_set": bool(self.wa_access_token),
            "webhook_verify_token": self.webhook_verify_token,
            "closer_user_id": str(self.closer_user_id) if self.closer_user_id else None,
            "active": self.active,
        }


class ChatbotConversation(db.Model):
    """Conversación WhatsApp del bot Anthropic.
    NO confundir con Conversacion (clase del chat web/Baileys interno)."""
    __tablename__ = "chatbot_conversations"

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    wa_phone = db.Column(db.String(30), nullable=False, index=True)
    wa_name = db.Column(db.String(150), nullable=True)
    unit = db.Column(db.String(40), nullable=True, index=True)
    status = db.Column(db.String(40), default="activa", nullable=False, index=True)
    score = db.Column(db.Integer, default=0, nullable=False)
    lead_data = db.Column(db.JSON, nullable=True)  # business_type, locations, city, need, urgency
    assigned_to = db.Column(UUID(as_uuid=True), nullable=True)
    outcome = db.Column(db.String(40), nullable=True)  # cerrador/asesor/seguimiento/no_califica
    created_at = db.Column(db.DateTime(timezone=True), default=_utcnow, nullable=False)
    updated_at = db.Column(db.DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False)

    messages = db.relationship("ChatbotMessage", backref="conversation",
                                lazy="dynamic", cascade="all, delete-orphan",
                                order_by="ChatbotMessage.created_at")

    def to_dict(self):
        return {
            "id": self.id, "wa_phone": self.wa_phone, "wa_name": self.wa_name,
            "unit": self.unit, "status": self.status, "score": self.score,
            "lead_data": self.lead_data, "outcome": self.outcome,
            "assigned_to": str(self.assigned_to) if self.assigned_to else None,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }


class ChatbotMessage(db.Model):
    __tablename__ = "chatbot_messages"

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    conversation_id = db.Column(db.Integer, db.ForeignKey("chatbot_conversations.id", ondelete="CASCADE"), nullable=False, index=True)
    role = db.Column(db.String(20), nullable=False)  # user/assistant
    content = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), default=_utcnow, nullable=False)

    def to_dict(self):
        return {
            "id": self.id, "conversation_id": self.conversation_id,
            "role": self.role, "content": self.content,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class ScipDirectorRecommendation(db.Model):
    """SCIP — recomendaciones del Director sobre campañas Meta/Google Ads.
    Cada fila representa una decisión del director (escalar, pausar, ajustar
    creativo, etc) sobre una campaña/ad específico, ejecutable por Marketing.
    Status: pending → executed | dismissed."""
    __tablename__ = "scip_director_recommendations"

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    campaign_id = db.Column(db.String(120), nullable=False, index=True)
    campaign_name = db.Column(db.Text, nullable=False)
    campaign_platform = db.Column(db.String(40), nullable=True)  # meta / google
    campaign_unit = db.Column(db.String(40), nullable=True)
    director_user_id = db.Column(UUID(as_uuid=True), nullable=False)
    director_name = db.Column(db.String(150), nullable=False)
    decided_action = db.Column(db.String(80), nullable=False)  # scale_up / pause / duplicate_to / etc
    scale_to_campaign_id = db.Column(db.String(120), nullable=True)
    scale_to_campaign_name = db.Column(db.Text, nullable=True)
    rationale = db.Column(db.Text, nullable=True)
    data_snapshot_json = db.Column(db.JSON, nullable=True)
    options_snapshot_json = db.Column(db.JSON, nullable=True)
    status = db.Column(db.String(40), default="pending", nullable=False, index=True)
    executed_by_user_id = db.Column(UUID(as_uuid=True), nullable=True)
    executed_by_name = db.Column(db.String(150), nullable=True)
    executed_at = db.Column(db.DateTime(timezone=True), nullable=True)
    marketing_notes = db.Column(db.Text, nullable=True)
    # Ad-level overrides (cuando la decisión es sobre un ad específico, no la campaña entera)
    ad_id = db.Column(db.String(120), nullable=True)
    ad_name = db.Column(db.Text, nullable=True)
    seller_user_id = db.Column(UUID(as_uuid=True), nullable=True)
    seller_name = db.Column(db.String(150), nullable=True)
    scale_to_seller_id = db.Column(UUID(as_uuid=True), nullable=True)
    scale_to_seller_name = db.Column(db.String(150), nullable=True)
    created_at = db.Column(db.DateTime(timezone=True), default=_utcnow, nullable=False, index=True)

    def to_dict(self):
        return {
            "id": self.id, "campaign_id": self.campaign_id,
            "campaign_name": self.campaign_name,
            "campaign_platform": self.campaign_platform,
            "campaign_unit": self.campaign_unit,
            "director_user_id": str(self.director_user_id),
            "director_name": self.director_name,
            "decided_action": self.decided_action,
            "scale_to_campaign_id": self.scale_to_campaign_id,
            "scale_to_campaign_name": self.scale_to_campaign_name,
            "rationale": self.rationale,
            "data_snapshot": self.data_snapshot_json,
            "options_snapshot": self.options_snapshot_json,
            "status": self.status,
            "executed_by_user_id": str(self.executed_by_user_id) if self.executed_by_user_id else None,
            "executed_by_name": self.executed_by_name,
            "executed_at": self.executed_at.isoformat() if self.executed_at else None,
            "marketing_notes": self.marketing_notes,
            "ad_id": self.ad_id, "ad_name": self.ad_name,
            "seller_user_id": str(self.seller_user_id) if self.seller_user_id else None,
            "seller_name": self.seller_name,
            "scale_to_seller_id": str(self.scale_to_seller_id) if self.scale_to_seller_id else None,
            "scale_to_seller_name": self.scale_to_seller_name,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class Touchpoint(db.Model):
    """Touchpoints post-venta (llamadas, whatsapp, email, etc) por cliente.
    Day_number indica los hitos: día 1, 7, 15, 30, etc.
    Status: pendiente, completado, omitido."""
    __tablename__ = "touchpoints"

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    client_id = db.Column(UUID(as_uuid=True), db.ForeignKey("clients.id"), nullable=True, index=True)
    user_id = db.Column(UUID(as_uuid=True), db.ForeignKey("usuarios.id"), nullable=True, index=True)
    day_number = db.Column(db.Integer, nullable=False)
    type = db.Column(db.String(40), nullable=False)  # llamada/whatsapp/email/reporte/encuesta
    status = db.Column(db.String(40), default="pendiente", nullable=False, index=True)
    scheduled_at = db.Column(db.DateTime(timezone=True), nullable=True)
    completed_at = db.Column(db.DateTime(timezone=True), nullable=True)
    notes = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime(timezone=True), default=_utcnow, nullable=False)

    def to_dict(self):
        return {
            "id": self.id,
            "client_id": str(self.client_id) if self.client_id else None,
            "user_id": str(self.user_id) if self.user_id else None,
            "day_number": self.day_number, "type": self.type,
            "status": self.status,
            "scheduled_at": self.scheduled_at.isoformat() if self.scheduled_at else None,
            "completed_at": self.completed_at.isoformat() if self.completed_at else None,
            "notes": self.notes,
        }


class WeeklyKpi(db.Model):
    """KPIs semanales por vendedor con targets y compliance %."""
    __tablename__ = "weekly_kpis"

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    user_id = db.Column(UUID(as_uuid=True), db.ForeignKey("usuarios.id"), nullable=False, index=True)
    week_start = db.Column(db.Date, nullable=False)
    calls_made = db.Column(db.Integer, default=0, nullable=False)
    whatsapps_sent = db.Column(db.Integer, default=0, nullable=False)
    emails_sent = db.Column(db.Integer, default=0, nullable=False)
    quotes_sent = db.Column(db.Integer, default=0, nullable=False)
    visits_made = db.Column(db.Integer, default=0, nullable=False)
    leads_generated = db.Column(db.Integer, default=0, nullable=False)
    crm_compliance = db.Column(db.Float, default=0, nullable=False)  # porcentaje
    target_calls = db.Column(db.Integer, default=80, nullable=False)
    target_whatsapps = db.Column(db.Integer, default=60, nullable=False)
    target_emails = db.Column(db.Integer, default=40, nullable=False)
    target_quotes = db.Column(db.Integer, default=15, nullable=False)
    target_visits = db.Column(db.Integer, default=5, nullable=False)
    compliance_pct = db.Column(db.Float, default=0, nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), default=_utcnow, nullable=False)

    __table_args__ = (
        db.UniqueConstraint("user_id", "week_start", name="uq_weekly_kpis_user_week"),
    )

    def to_dict(self):
        return {
            "id": self.id, "user_id": str(self.user_id),
            "week_start": self.week_start.isoformat(),
            "calls_made": self.calls_made, "whatsapps_sent": self.whatsapps_sent,
            "emails_sent": self.emails_sent, "quotes_sent": self.quotes_sent,
            "visits_made": self.visits_made, "leads_generated": self.leads_generated,
            "crm_compliance": self.crm_compliance,
            "targets": {
                "calls": self.target_calls, "whatsapps": self.target_whatsapps,
                "emails": self.target_emails, "quotes": self.target_quotes,
                "visits": self.target_visits,
            },
            "compliance_pct": self.compliance_pct,
        }


class CityAssignment(db.Model):
    """Routing por ciudad+unit. Round-robin order define orden de asignación."""
    __tablename__ = "city_assignments"

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    city = db.Column(db.String(120), nullable=False, index=True)
    unit = db.Column(db.String(40), nullable=False, index=True)  # aromatex/pestex/weldex
    user_id = db.Column(UUID(as_uuid=True), db.ForeignKey("usuarios.id"), nullable=True, index=True)
    round_robin_order = db.Column(db.Integer, default=0, nullable=False)
    active = db.Column(db.Boolean, default=True, nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), default=_utcnow, nullable=False)

    def to_dict(self):
        return {
            "id": self.id, "city": self.city, "unit": self.unit,
            "user_id": str(self.user_id) if self.user_id else None,
            "round_robin_order": self.round_robin_order,
            "active": self.active,
        }


class StateAssignment(db.Model):
    """Routing por estado+unit. Las dos pueden coexistir; state_assignments
    es lo que el SDR Prospector usa cuando hace assign con state."""
    __tablename__ = "state_assignments"

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    state = db.Column(db.String(120), nullable=False, index=True)
    unit = db.Column(db.String(40), nullable=False, index=True)
    user_id = db.Column(UUID(as_uuid=True), db.ForeignKey("usuarios.id"), nullable=True, index=True)
    created_at = db.Column(db.DateTime(timezone=True), default=_utcnow, nullable=False)

    __table_args__ = (
        db.UniqueConstraint("state", "unit", "user_id", name="uq_state_assignments"),
    )

    def to_dict(self):
        return {
            "id": self.id, "state": self.state, "unit": self.unit,
            "user_id": str(self.user_id) if self.user_id else None,
        }


class ZohoToken(db.Model):
    """Tokens OAuth de Zoho. Single-row (id=1) — replazo del archivo
    .zoho_tokens.json del legacy, persistente en DB para Render."""
    __tablename__ = "zoho_tokens"

    id = db.Column(db.Integer, primary_key=True, default=1)
    access_token = db.Column(db.Text, nullable=True)
    refresh_token = db.Column(db.Text, nullable=True)
    expires_at = db.Column(db.DateTime(timezone=True), nullable=True)
    updated_at = db.Column(db.DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False)

    def to_dict(self):
        return {
            "connected": bool(self.refresh_token),
            "expires_at": self.expires_at.isoformat() if self.expires_at else None,
            "last_refresh": self.updated_at.isoformat() if self.updated_at else None,
        }


class ApiCost(db.Model):
    """Una fila por llamada a API externa con costo. Power para reportes
    de spend por servicio/unidad/día."""
    __tablename__ = "api_costs"

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    service = db.Column(db.String(60), nullable=False, index=True)  # google_places_api/apollo_api/lusha_api/claude_api/etc.
    action = db.Column(db.String(80), nullable=True, index=True)
    unit = db.Column(db.String(40), nullable=True, index=True)  # aromatex/pestex/weldex
    user_id = db.Column(UUID(as_uuid=True), nullable=True)  # opcional, no FK estricto
    tokens_input = db.Column(db.Integer, default=0, nullable=False)
    tokens_output = db.Column(db.Integer, default=0, nullable=False)
    cost_usd = db.Column(db.Numeric(12, 6), default=0, nullable=False)
    cost_mxn = db.Column(db.Numeric(12, 4), default=0, nullable=False)
    api_metadata = db.Column(db.JSON, nullable=True)  # 'metadata' es palabra reservada de SQLAlchemy
    created_at = db.Column(db.DateTime(timezone=True), default=_utcnow, nullable=False, index=True)

    def to_dict(self):
        return {
            "id": self.id, "service": self.service, "action": self.action,
            "unit": self.unit,
            "user_id": str(self.user_id) if self.user_id else None,
            "tokens_input": self.tokens_input, "tokens_output": self.tokens_output,
            "cost_usd": float(self.cost_usd or 0),
            "cost_mxn": float(self.cost_mxn or 0),
            "metadata": self.api_metadata,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class Sale(db.Model):
    """Venta cerrada con cálculo de comisión.
    sale_type: suscripcion_nueva | servicio_unico | upsell
    commission_type: autogenerado (rate=1.0) | lead_otorgado (rate=0.5)
    Comisión: subs/upsell → monthly_amount * rate; servicio único → total_amount * 0.08
    """
    __tablename__ = "sales"

    id = db.Column(UUID(as_uuid=True), primary_key=True, default=_genuuid)
    lead_id = db.Column(UUID(as_uuid=True), db.ForeignKey("leads.id"), nullable=True, index=True)
    opportunity_id = db.Column(UUID(as_uuid=True), db.ForeignKey("oportunidades.id"), nullable=True, unique=True, index=True)
    user_id = db.Column(UUID(as_uuid=True), db.ForeignKey("usuarios.id"), nullable=True, index=True)  # vendedor
    unit = db.Column(db.String(40), nullable=False, index=True)  # aromatex/pestex/weldex
    sale_type = db.Column(db.String(40), nullable=False)  # suscripcion_nueva/servicio_unico/upsell
    sale_category = db.Column(db.String(40), default="recurrente", nullable=False)  # recurrente/eventual
    uen = db.Column(db.String(120), nullable=True)
    lead_source = db.Column(db.String(120), nullable=True)  # snapshot para reporteo
    monthly_amount = db.Column(db.Numeric(14, 2), default=0, nullable=False)
    total_amount = db.Column(db.Numeric(14, 2), default=0, nullable=False)
    closed_at = db.Column(db.DateTime(timezone=True), default=_utcnow, nullable=False)
    contract_signed_at = db.Column(db.DateTime(timezone=True), nullable=True)
    first_payment_at = db.Column(db.DateTime(timezone=True), nullable=True)
    service_start_at = db.Column(db.DateTime(timezone=True), nullable=True)
    commission_type = db.Column(db.String(40), nullable=True)  # autogenerado/lead_otorgado
    commission_rate = db.Column(db.Numeric(4, 2), nullable=True)  # 0.5 o 1.0
    commission_amount = db.Column(db.Numeric(14, 2), default=0, nullable=False)
    commission_status = db.Column(db.String(40), default="pendiente", nullable=False)  # pendiente/pagada/cancelada
    commission_pay_date = db.Column(db.DateTime(timezone=True), nullable=True)
    status = db.Column(db.String(40), default="activa", nullable=False)  # activa/cancelada
    canceled_at = db.Column(db.DateTime(timezone=True), nullable=True)
    cancel_reason = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime(timezone=True), default=_utcnow, nullable=False)

    def to_dict(self):
        return {
            "id": str(self.id),
            "lead_id": str(self.lead_id) if self.lead_id else None,
            "opportunity_id": str(self.opportunity_id) if self.opportunity_id else None,
            "user_id": str(self.user_id) if self.user_id else None,
            "unit": self.unit, "sale_type": self.sale_type,
            "sale_category": self.sale_category, "uen": self.uen,
            "lead_source": self.lead_source,
            "monthly_amount": float(self.monthly_amount or 0),
            "total_amount": float(self.total_amount or 0),
            "closed_at": self.closed_at.isoformat() if self.closed_at else None,
            "contract_signed_at": self.contract_signed_at.isoformat() if self.contract_signed_at else None,
            "first_payment_at": self.first_payment_at.isoformat() if self.first_payment_at else None,
            "service_start_at": self.service_start_at.isoformat() if self.service_start_at else None,
            "commission_type": self.commission_type,
            "commission_rate": float(self.commission_rate) if self.commission_rate else None,
            "commission_amount": float(self.commission_amount or 0),
            "commission_status": self.commission_status,
            "commission_pay_date": self.commission_pay_date.isoformat() if self.commission_pay_date else None,
            "status": self.status,
            "canceled_at": self.canceled_at.isoformat() if self.canceled_at else None,
            "cancel_reason": self.cancel_reason,
        }


class CierreEvidencia(db.Model):
    """FEAT-2026-09-08: prueba de que la venta existe, capturada al cerrar.

    Pestex no factura a mes corriente: mucho se vende con crédito a 30 días,
    así que al momento del cierre todavía no hay factura ni folio. El modal
    de cierre permitía cerrar igual ("puedes completar después"), lo que
    dejaba ventas ganadas sin ningún respaldo hasta que llegara el CFDI —
    o para siempre, si nunca llegaba.

    Esto no reemplaza a la factura: la sustituye COMO PRUEBA en el momento
    del cierre. El vendedor declara con qué confirma la venta (1 o 2 tipos)
    y sube el archivo de cada uno. Una fila por archivo.

    Cuelga de un lead o de una oportunidad, nunca de los dos: son las dos
    puertas por las que se llega a Cerrado Ganado.
    """
    __tablename__ = "cierre_evidencias"

    # Los cinco respaldos que dirección acepta como prueba de venta.
    TIPOS = {
        "orden_compra":        "Orden de compra",
        "contrato":            "Contrato",
        "correo_confirmacion": "Correo de confirmación",
        "whatsapp":            "Captura de WhatsApp",
        "cita_operandium":     "Cita en Operandium / iGeo",
    }
    MAX_TIPOS = 2

    id = db.Column(UUID(as_uuid=True), primary_key=True, default=_genuuid)
    lead_id = db.Column(UUID(as_uuid=True), db.ForeignKey("leads.id", ondelete="CASCADE"),
                        nullable=True, index=True)
    oportunidad_id = db.Column(UUID(as_uuid=True), db.ForeignKey("oportunidades.id", ondelete="CASCADE"),
                               nullable=True, index=True)
    tipo = db.Column(db.String(40), nullable=False)
    # FEAT-2026-11-02: unidad que respalda este archivo. En una venta cruzada
    # cada unidad sube el suyo; sin esto un solo archivo de Pestex
    # "respaldaba" también la parte de Aromatex. NULL = cierre de antes.
    unidad = db.Column(db.String(30), nullable=True)
    archivo_url = db.Column(db.Text, nullable=False)
    archivo_nombre = db.Column(db.String(300), default="")
    subido_por = db.Column(UUID(as_uuid=True), db.ForeignKey("usuarios.id"), nullable=True)
    created_at = db.Column(db.DateTime(timezone=True), default=_utcnow, nullable=False)

    __table_args__ = (
        # Exactamente un dueño. Sin esto una evidencia huérfana (o colgada de
        # los dos) pasaría desapercibida y rompería el conteo de la validación.
        db.CheckConstraint(
            "(lead_id IS NOT NULL)::int + (oportunidad_id IS NOT NULL)::int = 1",
            name="cierre_evidencias_un_solo_dueno",
        ),
        db.CheckConstraint(
            "tipo IN ('orden_compra','contrato','correo_confirmacion',"
            "'whatsapp','cita_operandium')",
            name="cierre_evidencias_tipo_check",
        ),
    )

    @property
    def tipo_label(self):
        return self.TIPOS.get(self.tipo, self.tipo)

    def to_dict(self):
        return {
            "id": str(self.id),
            "lead_id": str(self.lead_id) if self.lead_id else None,
            "oportunidad_id": str(self.oportunidad_id) if self.oportunidad_id else None,
            "tipo": self.tipo,
            "tipo_label": self.tipo_label,
            "unidad": self.unidad,
            "archivo_url": self.archivo_url,
            "archivo_nombre": self.archivo_nombre,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class Client(db.Model):
    """Cliente post-venta. Se crea cuando una Sale cierra. Tracks NPS y churn."""
    __tablename__ = "clients"

    id = db.Column(UUID(as_uuid=True), primary_key=True, default=_genuuid)
    sale_id = db.Column(UUID(as_uuid=True), db.ForeignKey("sales.id"), nullable=True, index=True)
    company = db.Column(db.String(255), nullable=False)
    trade_name = db.Column(db.String(255), nullable=True)
    rfc = db.Column(db.String(20), nullable=True, index=True)
    service_address = db.Column(db.Text, nullable=True)
    city = db.Column(db.String(120), nullable=True)
    unit = db.Column(db.String(40), nullable=False, index=True)
    service = db.Column(db.Text, nullable=True)  # descripción del servicio contratado
    frequency = db.Column(db.String(60), nullable=True)
    monthly_amount = db.Column(db.Numeric(14, 2), nullable=True)
    contract_start = db.Column(db.Date, nullable=True)
    contract_end = db.Column(db.Date, nullable=True)
    assigned_to = db.Column(UUID(as_uuid=True), db.ForeignKey("usuarios.id"), nullable=True, index=True)
    nps_score = db.Column(db.Integer, nullable=True)
    nps_date = db.Column(db.DateTime(timezone=True), nullable=True)
    status = db.Column(db.String(40), default="activo", nullable=False)  # activo/en_riesgo/cancelado
    cancel_reason = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime(timezone=True), default=_utcnow, nullable=False)
    updated_at = db.Column(db.DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False)

    def to_dict(self):
        return {
            "id": str(self.id),
            "sale_id": str(self.sale_id) if self.sale_id else None,
            "company": self.company, "trade_name": self.trade_name,
            "rfc": self.rfc, "service_address": self.service_address,
            "city": self.city, "unit": self.unit, "service": self.service,
            "frequency": self.frequency,
            "monthly_amount": float(self.monthly_amount) if self.monthly_amount else None,
            "contract_start": self.contract_start.isoformat() if self.contract_start else None,
            "contract_end": self.contract_end.isoformat() if self.contract_end else None,
            "assigned_to": str(self.assigned_to) if self.assigned_to else None,
            "nps_score": self.nps_score,
            "nps_date": self.nps_date.isoformat() if self.nps_date else None,
            "status": self.status, "cancel_reason": self.cancel_reason,
        }


class SdrDirCreditsMonthly(db.Model):
    """Monthly bucket de créditos consumidos por servicio (Lusha/Apollo).
    PK compuesta vía UNIQUE(unit, service, year_month)."""
    __tablename__ = "sdr_dir_credits_monthly"

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    unit = db.Column(db.String(40), nullable=False)
    service = db.Column(db.String(40), nullable=False)  # lusha / apollo / anthropic
    year_month = db.Column(db.String(7), nullable=False)  # YYYY-MM
    credits_used = db.Column(db.Integer, default=0, nullable=False)
    credits_limit = db.Column(db.Integer, nullable=False)
    hard_cap = db.Column(db.Boolean, default=True, nullable=False)
    alert_threshold = db.Column(db.Float, default=0.8, nullable=False)
    alerted_80 = db.Column(db.Boolean, default=False, nullable=False)
    alerted_95 = db.Column(db.Boolean, default=False, nullable=False)
    alerted_100 = db.Column(db.Boolean, default=False, nullable=False)
    last_sync_at = db.Column(db.DateTime(timezone=True), nullable=True)
    details_json = db.Column(db.JSON, nullable=True)
    created_at = db.Column(db.DateTime(timezone=True), default=_utcnow, nullable=False)
    updated_at = db.Column(db.DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False)

    __table_args__ = (
        db.UniqueConstraint("unit", "service", "year_month", name="uq_sdr_credits_unit_service_month"),
        db.Index("idx_sdr_credits_unit_service_month", "unit", "service", "year_month"),
    )

    def to_dict(self):
        return {
            "id": self.id, "unit": self.unit, "service": self.service,
            "year_month": self.year_month, "credits_used": self.credits_used,
            "credits_limit": self.credits_limit, "hard_cap": self.hard_cap,
            "alert_threshold": self.alert_threshold,
            "alerted_80": self.alerted_80, "alerted_95": self.alerted_95,
            "alerted_100": self.alerted_100,
            "last_sync_at": self.last_sync_at.isoformat() if self.last_sync_at else None,
        }


# ──────────────────────────────────────────────
# ACCOUNT (Empresa) y CONTACT (Persona) — entidades reutilizables
# tipo Zoho/HubSpot. Un Lead/Oportunidad puede referenciar una Account
# (la empresa) y un Contact (la persona) sin duplicar texto.
# CSAccount sigue separado por ahora; se vincula via Account.cs_account_id.
# ──────────────────────────────────────────────


class Account(db.Model):
    """Empresa cliente o prospecto. Una sola fila por empresa, varios leads
    y oportunidades pueden referenciarla. nombre y rfc tienen unique
    constraints separados."""
    __tablename__ = "accounts"

    id = db.Column(UUID(as_uuid=True), primary_key=True, default=_genuuid)
    client_id = db.Column(db.String(10), unique=True, nullable=True, index=True)  # EMP-0001, EMP-0002, ...
    nombre = db.Column(db.String(255), nullable=False, unique=True, index=True)
    nombre_comercial = db.Column(db.String(255), nullable=True)
    rfc = db.Column(db.String(20), nullable=True, unique=True, index=True)
    industria = db.Column(db.String(120), nullable=True)
    tamano = db.Column(db.String(60), nullable=True)  # micro/pequena/mediana/grande
    num_sucursales = db.Column(db.Integer, nullable=True)
    website = db.Column(db.String(255), nullable=True)
    telefono = db.Column(db.String(30), nullable=True)
    direccion = db.Column(db.Text, nullable=True)
    ciudad = db.Column(db.String(120), nullable=True)
    estado = db.Column(db.String(120), nullable=True, index=True)
    pais = db.Column(db.String(60), default="México", nullable=True)

    owner_id = db.Column(UUID(as_uuid=True), db.ForeignKey("usuarios.id"), nullable=True, index=True)
    is_cliente = db.Column(db.Boolean, default=False, nullable=False)  # ya cerró venta
    notas = db.Column(db.Text, nullable=True)

    # Trazabilidad cross-system
    cs_account_id = db.Column(UUID(as_uuid=True), nullable=True, index=True)  # opcional link a CSAccount
    zoho_account_id = db.Column(db.String(80), nullable=True, unique=True)  # para migración Zoho
    customer_master_id = db.Column(db.Integer, nullable=True, index=True)  # link a CustomerMaster (Savio)

    fecha_creacion = db.Column(db.DateTime(timezone=True), default=_utcnow, nullable=False)
    fecha_actualizacion = db.Column(db.DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False)

    owner = db.relationship("Usuario", foreign_keys=[owner_id])

    def to_dict(self):
        return {
            "id": str(self.id), "client_id": self.client_id or "",
            "nombre": self.nombre,
            "nombre_comercial": self.nombre_comercial,
            "rfc": self.rfc, "industria": self.industria,
            "tamano": self.tamano, "num_sucursales": self.num_sucursales,
            "website": self.website, "telefono": self.telefono,
            "direccion": self.direccion, "ciudad": self.ciudad,
            "estado": self.estado, "pais": self.pais,
            "owner_id": str(self.owner_id) if self.owner_id else None,
            "owner_nombre": self.owner.nombre if self.owner else None,
            "is_cliente": self.is_cliente, "notas": self.notas,
            "cs_account_id": str(self.cs_account_id) if self.cs_account_id else None,
            "zoho_account_id": self.zoho_account_id,
            "customer_master_id": self.customer_master_id,
            "fecha_creacion": self.fecha_creacion.isoformat() if self.fecha_creacion else None,
            "fecha_actualizacion": self.fecha_actualizacion.isoformat() if self.fecha_actualizacion else None,
        }


@db.event.listens_for(Account, "before_insert")
def _auto_account_client_id(mapper, connection, target):
    """Auto-asigna client_id secuencial EMP-XXXX si no se proporcionó."""
    if not target.client_id:
        result = connection.execute(
            db.text("SELECT MAX(client_id) FROM accounts WHERE client_id LIKE 'EMP-%'")
        ).scalar()
        if result:
            try:
                num = int(result.split("-")[1]) + 1
            except (IndexError, ValueError):
                num = 1
        else:
            num = 1
        target.client_id = f"EMP-{num:04d}"


class Contact(db.Model):
    """Persona vinculada a una Account. Un Account puede tener N contactos.
    NO confundir con CSContacto (CS-specific) — son tablas separadas hasta
    que se haga la merge de Fase 3.5."""
    __tablename__ = "contacts"

    id = db.Column(UUID(as_uuid=True), primary_key=True, default=_genuuid)
    nombre = db.Column(db.String(150), nullable=False)
    apellido = db.Column(db.String(150), nullable=True)
    email = db.Column(db.String(200), nullable=True, index=True)
    telefono = db.Column(db.String(30), nullable=True, index=True)
    whatsapp = db.Column(db.String(30), nullable=True)
    puesto = db.Column(db.String(150), nullable=True)
    departamento = db.Column(db.String(120), nullable=True)
    linkedin = db.Column(db.String(255), nullable=True)

    account_id = db.Column(UUID(as_uuid=True), db.ForeignKey("accounts.id", ondelete="SET NULL"), nullable=True, index=True)
    is_primary = db.Column(db.Boolean, default=False, nullable=False)  # contacto principal de la cuenta

    notas = db.Column(db.Text, nullable=True)
    fecha_creacion = db.Column(db.DateTime(timezone=True), default=_utcnow, nullable=False)
    fecha_actualizacion = db.Column(db.DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False)

    account = db.relationship("Account", foreign_keys=[account_id], backref="contacts")

    @property
    def nombre_completo(self):
        if self.apellido:
            return f"{self.nombre} {self.apellido}"
        return self.nombre

    def to_dict(self):
        return {
            "id": str(self.id), "nombre": self.nombre, "apellido": self.apellido,
            "nombre_completo": self.nombre_completo,
            "email": self.email, "telefono": self.telefono,
            "whatsapp": self.whatsapp, "puesto": self.puesto,
            "departamento": self.departamento, "linkedin": self.linkedin,
            "account_id": str(self.account_id) if self.account_id else None,
            "account_nombre": self.account.nombre if self.account else None,
            "is_primary": self.is_primary, "notas": self.notas,
            "fecha_creacion": self.fecha_creacion.isoformat() if self.fecha_creacion else None,
            "fecha_actualizacion": self.fecha_actualizacion.isoformat() if self.fecha_actualizacion else None,
        }


# ──────────────────────────────────────────────
# OPORTUNIDAD (Deal) — Pre-cierre, post-Lead. Equivalente a Zoho Deal.
# Una empresa puede tener múltiples oportunidades simultáneas. Lead →
# Oportunidad es el flow de conversión.
# ──────────────────────────────────────────────


class Oportunidad(db.Model):
    __tablename__ = "oportunidades"

    id = db.Column(UUID(as_uuid=True), primary_key=True, default=_genuuid)
    nombre = db.Column(db.String(255), nullable=False)  # "Aromatex - Walmart Norte 50 sucursales"
    empresa = db.Column(db.String(255), nullable=True, index=True)
    contacto_nombre = db.Column(db.String(150), nullable=True)
    contacto_telefono = db.Column(db.String(30), nullable=True)
    contacto_email = db.Column(db.String(200), nullable=True)
    valor = db.Column(db.Numeric(14, 2), default=0, nullable=False)  # USD o MXN según tu contexto
    moneda = db.Column(db.String(8), default="MXN", nullable=False)
    fecha_cierre_esperada = db.Column(db.Date, nullable=True, index=True)
    etapa = db.Column(
        db.Enum(EtapaOportunidad, name="etapa_oportunidad_enum",
                values_callable=lambda e: [x.value for x in e]),
        nullable=False, default=EtapaOportunidad.CALIFICACION, index=True,
    )
    probabilidad = db.Column(db.Integer, default=10, nullable=False)  # 0-100, auto-ajustada por etapa
    propietario_id = db.Column(UUID(as_uuid=True), db.ForeignKey("usuarios.id"), nullable=True, index=True)
    # marca_interes = la unidad DUEÑA: manda para la venta, el guardia de
    # duplicados y las estadísticas, igual que en Lead.
    marca_interes = db.Column(db.String(80), nullable=True, index=True)  # Aromatex/Pestex/Weldex
    # FEAT-2026-11-02: oportunidades multi UN. Todas las unidades en juego,
    # incluida la dueña. Una venta cruzada exige respaldo de cada una.
    marcas_interes = db.Column(ARRAY(db.String(80)), nullable=False,
                               default=list, server_default="{}")
    estado_cliente = db.Column(db.String(100), nullable=True)
    num_sucursales = db.Column(db.Integer, nullable=True)
    # FEAT-2026-09-08: sucursal/plaza concreta del trato.
    #
    # Un cliente como Quick Learning se vende sucursal por sucursal: N deals
    # abiertos, misma empresa, misma UN. Antes la sucursal solo vivía dentro
    # del texto libre de `nombre`, así que el guardia de duplicados no podía
    # distinguir Satélite de Polanco y rebotaba con 409 a partir del segundo.
    # Con el sitio como columna, la clave del duplicado pasa a ser
    # (empresa, UN, sitio) y `allow_duplicate` deja de ser el hábito diario.
    sitio = db.Column(db.String(200), nullable=True, index=True)
    monthly_amount = db.Column(db.Numeric(14, 2), nullable=True)  # si es subscription
    sale_type = db.Column(db.String(40), nullable=True)  # suscripcion_nueva/servicio_unico/upsell
    notas = db.Column(db.Text, nullable=True)
    motivo_perdida = db.Column(db.Text, nullable=True)

    # Trazabilidad y origen
    lead_id = db.Column(UUID(as_uuid=True), db.ForeignKey("leads.id"), nullable=True, index=True)
    zoho_deal_id = db.Column(db.String(80), nullable=True, unique=True, index=True)

    # Account + Contact (Fase 3)
    account_id = db.Column(UUID(as_uuid=True), db.ForeignKey("accounts.id", ondelete="SET NULL"), nullable=True, index=True)
    contact_id = db.Column(UUID(as_uuid=True), db.ForeignKey("contacts.id", ondelete="SET NULL"), nullable=True, index=True)

    fecha_creacion = db.Column(db.DateTime(timezone=True), default=_utcnow, nullable=False)
    fecha_actualizacion = db.Column(db.DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False)
    fecha_cierre_real = db.Column(db.DateTime(timezone=True), nullable=True)

    propietario = db.relationship("Usuario", foreign_keys=[propietario_id])
    lead = db.relationship("Lead", foreign_keys=[lead_id])
    account = db.relationship("Account", foreign_keys=[account_id])
    contact = db.relationship("Contact", foreign_keys=[contact_id])

    @property
    def valor_ponderado(self):
        """Valor × probabilidad/100 — útil para forecasting del pipe."""
        v = float(self.valor or 0)
        p = (self.probabilidad or 0) / 100.0
        return round(v * p, 2)

    def to_dict(self):
        return {
            "id": str(self.id),
            "nombre": self.nombre,
            "empresa": self.empresa,
            "contacto_nombre": self.contacto_nombre,
            "contacto_telefono": self.contacto_telefono,
            "contacto_email": self.contacto_email,
            "valor": float(self.valor or 0),
            "moneda": self.moneda,
            "fecha_cierre_esperada": self.fecha_cierre_esperada.isoformat() if self.fecha_cierre_esperada else None,
            "etapa": self.etapa.value if self.etapa else None,
            "probabilidad": self.probabilidad,
            "valor_ponderado": self.valor_ponderado,
            "propietario_id": str(self.propietario_id) if self.propietario_id else None,
            "propietario_nombre": self.propietario.nombre if self.propietario else None,
            "marca_interes": self.marca_interes,
            "marcas_interes": list(self.marcas_interes or
                                   ([self.marca_interes] if self.marca_interes else [])),
            "es_multi_un": len(self.marcas_interes or []) > 1,
            "estado_cliente": self.estado_cliente,
            "num_sucursales": self.num_sucursales,
            "sitio": self.sitio,
            "monthly_amount": float(self.monthly_amount) if self.monthly_amount else None,
            "sale_type": self.sale_type,
            "notas": self.notas,
            "motivo_perdida": self.motivo_perdida,
            "lead_id": str(self.lead_id) if self.lead_id else None,
            "zoho_deal_id": self.zoho_deal_id,
            "account_id": str(self.account_id) if self.account_id else None,
            "contact_id": str(self.contact_id) if self.contact_id else None,
            "fecha_creacion": self.fecha_creacion.isoformat() if self.fecha_creacion else None,
            "fecha_actualizacion": self.fecha_actualizacion.isoformat() if self.fecha_actualizacion else None,
            "fecha_cierre_real": self.fecha_cierre_real.isoformat() if self.fecha_cierre_real else None,
        }


class KAMEmailResponse(db.Model):
    """Tiempo de primera respuesta de un KAM a un email de cliente externo.

    Un registro por hilo (gmail_thread_id) — solo la primera respuesta del KAM.
    account_id se resuelve cuando client_email coincide con CSContacto.correo
    de alguna cuenta que el KAM atiende (heurística de correlación).
    Populado por gmail_monitor.poll_kam_responses() cada hora.
    """
    __tablename__ = "kam_email_responses"

    id              = db.Column(UUID(as_uuid=True), primary_key=True, default=_genuuid)
    kam_id          = db.Column(UUID(as_uuid=True), db.ForeignKey("users_crm.id", ondelete="CASCADE"),
                                nullable=False, index=True)
    account_id      = db.Column(UUID(as_uuid=True), db.ForeignKey("cs_accounts.id", ondelete="SET NULL"),
                                nullable=True, index=True)
    gmail_thread_id = db.Column(db.Text, nullable=False)
    subject         = db.Column(db.Text, nullable=True)
    client_email    = db.Column(db.Text, nullable=True)
    received_at     = db.Column(db.DateTime(timezone=True), nullable=False)
    replied_at      = db.Column(db.DateTime(timezone=True), nullable=False)
    response_hours  = db.Column(db.Float, nullable=False)
    synced_at       = db.Column(db.DateTime(timezone=True), default=_utcnow, nullable=False)

    kam     = db.relationship("UserCRM", foreign_keys=[kam_id])
    account = db.relationship("CSAccount", foreign_keys=[account_id])

    __table_args__ = (
        db.UniqueConstraint("kam_id", "gmail_thread_id", name="uq_kam_email_response"),
    )


@db.event.listens_for(Oportunidad, "before_insert")
@db.event.listens_for(Oportunidad, "before_update")
def _auto_probabilidad(mapper, connection, target):
    """Autoset probabilidad desde la etapa si el caller no la pasó
    explícitamente. Si fecha_cierre_real falta y etapa es ganada/perdida,
    setearla a now."""
    state = inspect(target)
    stage_changed = state.attrs.etapa.history.has_changes()
    explicit_probability = state.attrs.probabilidad.history.has_changes()
    closed = target.etapa in (EtapaOportunidad.CIERRE_GANADO, EtapaOportunidad.CIERRE_PERDIDO)
    if target.etapa and (closed or target.probabilidad is None or
                         (stage_changed and not explicit_probability)):
        target.probabilidad = PROBABILIDAD_OPORTUNIDAD.get(target.etapa, 10)
    if stage_changed and not closed:
        target.fecha_cierre_real = None
    if target.etapa in (EtapaOportunidad.CIERRE_GANADO, EtapaOportunidad.CIERRE_PERDIDO):
        if not target.fecha_cierre_real:
            target.fecha_cierre_real = datetime.now(timezone.utc)


class LeadAssignmentNotice(db.Model):
    """Aviso transaccional: solo se envía después de confirmar la asignación."""
    __tablename__ = "lead_assignment_notices"

    id = db.Column(UUID(as_uuid=True), primary_key=True, default=_genuuid)
    lead_id = db.Column(UUID(as_uuid=True), db.ForeignKey("leads.id", ondelete="CASCADE"), nullable=False, index=True)
    vendedor_id = db.Column(UUID(as_uuid=True), db.ForeignKey("usuarios.id", ondelete="CASCADE"), nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), default=_utcnow, nullable=False)
    snapshot = db.Column(JSONB, nullable=False)
    payload = db.Column(JSONB, nullable=True)
    status = db.Column(db.String(20), default="pendiente", nullable=False, index=True)
    attempts = db.Column(db.Integer, default=0, nullable=False)
    next_attempt_at = db.Column(db.DateTime(timezone=True), default=_utcnow, nullable=False, index=True)
    first_attempt_at = db.Column(db.DateTime(timezone=True), nullable=True)
    sent_at = db.Column(db.DateTime(timezone=True), nullable=True)
    provider_id = db.Column(db.String(120), nullable=True)
    last_error = db.Column(db.String(80), nullable=True)
