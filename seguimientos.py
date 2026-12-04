"""Correos de seguimiento (FEAT-2026-12-04).

- Diario (L-V 7:30 México): a cada vendedor, sus leads de hoy, vencidos y
  sin próximo paso. Si no tiene nada, no se le manda.
- Semanal (lunes 8:00 México): ver enviar_semanal.

Se registran en tareas.py. `enviar` se inyecta en pruebas; por omisión es
resend.Emails.send.
"""
import logging
import os
from datetime import date
from html import escape

from extensions import db
from models import EtapaPipeline, Lead, UserCRM, Usuario
from seguimiento_fechas import fecha_mx, hoy_mx

log = logging.getLogger("seguimientos")

FROM_EMAIL = "CRM Avantex <crm@grupoavantex.com>"
CERRADAS = (EtapaPipeline.CIERRE_GANADO, EtapaPipeline.CIERRE_PERDIDO)
TOPE_SIN_PASO = 10
_MESES = ("ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic")


def _link(lead):
    base = os.getenv("DOMAIN", "https://leads-manager-avantex.onrender.com").rstrip("/")
    return f"{base}/?lead={lead.id}"


def _fecha_txt(d):
    return f"{d.day} {_MESES[d.month - 1]}"


def _abiertos(usuario_id):
    return (Lead.query
            .filter(Lead.usuario_asignado_id == usuario_id,
                    Lead.etapa_pipeline.notin_(CERRADAS))
            .all())


def _tiene_paso(l):
    """Próximo paso real: fecha y texto (fechas viejas de la cadencia no cuentan)."""
    return bool(l.proximo_contacto and (l.proximo_paso or "").strip())


def _pausa():
    """Resend permite ~2 envíos por segundo."""
    import time
    time.sleep(0.6)


def pendientes_de(usuario_id, hoy: date) -> dict:
    """Leads abiertos del vendedor: para hoy, vencidos y sin próximo paso
    (estos últimos, los 10 de mayor valor estimado)."""
    hoy_l, vencidos, sin_paso = [], [], []
    for l in _abiertos(usuario_id):
        if not _tiene_paso(l):
            sin_paso.append(l)
            continue
        dia = fecha_mx(l.proximo_contacto)
        if dia == hoy:
            hoy_l.append(l)
        elif dia < hoy:
            vencidos.append(l)
    vencidos.sort(key=lambda l: l.proximo_contacto)
    sin_paso.sort(key=lambda l: (l.valor_estimado is None, -(float(l.valor_estimado or 0))))
    return {"hoy": hoy_l, "vencidos": vencidos, "sin_paso": sin_paso[:TOPE_SIN_PASO]}


def _cuenta_de(usuario_id):
    """La cuenta activa con correo del vendedor, o None."""
    return (UserCRM.query
            .filter(UserCRM.usuario_id == usuario_id, UserCRM.activo.is_(True),
                    UserCRM.correo.isnot(None), UserCRM.correo != "")
            .first())


def _fila(l, con_fecha):
    quien = escape(l.empresa_nombre or l.nombre or "Sin nombre")
    if l.empresa_nombre and l.nombre and l.nombre.strip() != l.empresa_nombre.strip():
        quien += f" <span style='color:#787774'>· {escape(l.nombre)}</span>"
    paso = f" · {escape(l.proximo_paso)}" if l.proximo_paso else ""
    cuando = f" · {_fecha_txt(fecha_mx(l.proximo_contacto))}" if con_fecha and l.proximo_contacto else ""
    etapa = escape(l.etapa_pipeline.value if l.etapa_pipeline else "")
    return (f"<li style='margin:0 0 8px'><a href='{_link(l)}' style='color:#2383e2;font-weight:600;"
            f"text-decoration:none'>{quien}</a><br><span style='font-size:13px;color:#37352f'>"
            f"{etapa}{paso}{cuando}</span></li>")


def _seccion(titulo, color, leads, con_fecha=True):
    if not leads:
        return ""
    filas = "".join(_fila(l, con_fecha) for l in leads)
    return (f"<h2 style='font-size:15px;color:{color};margin:20px 0 8px'>{titulo} ({len(leads)})</h2>"
            f"<ul style='padding-left:18px;margin:0'>{filas}</ul>")


def html_diario(nombre, p, hoy):
    return (f"<div style=\"font-family:-apple-system,Segoe UI,Helvetica,Arial,sans-serif;max-width:600px;color:#37352f\">"
            f"<p style='font-size:14px'>Hola {escape((nombre or '').split(' ')[0])}, esto toca hoy "
            f"({_fecha_txt(hoy)}):</p>"
            + _seccion("Para hoy", "#d9730d", p["hoy"])
            + _seccion("Vencidos", "#e03e3e", p["vencidos"])
            + _seccion("Sin próximo paso", "#787774", p["sin_paso"], con_fecha=False)
            + "<p style='font-size:12px;color:#9b9a97;margin-top:24px'>Abre cada lead para registrar "
              "el contacto o pedir ayuda a la IA con “Ayúdame a cerrar”.</p></div>")


def _enviador(enviar):
    if enviar:
        return enviar
    key = os.getenv("RESEND_API_KEY")
    if not key:
        return None
    import resend
    resend.api_key = key
    return resend.Emails.send


def enviar_diarios(hoy: date | None = None, enviar=None) -> int:
    """Manda el correo diario a cada vendedor con pendientes. Devuelve cuántos salieron."""
    hoy = hoy or hoy_mx()
    enviar = _enviador(enviar)
    if not enviar:
        log.warning("seguimientos: RESEND_API_KEY no configurada")
        return 0
    con_leads = [r[0] for r in (db.session.query(Lead.usuario_asignado_id)
                                .filter(Lead.usuario_asignado_id.isnot(None),
                                        Lead.etapa_pipeline.notin_(CERRADAS))
                                .distinct().all())]
    enviados = 0
    for usuario_id in con_leads:
        try:   # un vendedor con un dato raro no detiene a los demás
            cuenta = _cuenta_de(usuario_id)
            if not cuenta:
                continue
            p = pendientes_de(usuario_id, hoy)
            total = len(p["hoy"]) + len(p["vencidos"]) + len(p["sin_paso"])
            if not total:
                continue
            if enviados:
                _pausa()
            enviar({"from": FROM_EMAIL, "to": [cuenta.correo],
                    "subject": f"Tus seguimientos de hoy — {total} pendientes",
                    "html": html_diario(cuenta.nombre, p, hoy)})
            enviados += 1
        except Exception as e:
            db.session.rollback()
            log.warning("seguimientos: no se mandó a %s: %s", usuario_id, e)
    log.info("seguimientos: %d correos diarios", enviados)
    return enviados


# ─── Resumen semanal por unidad (lunes 8:00 México) ───
#
# Decidido por Diego (2026-12-04): cada unidad a sus responsables; nadie
# recibe todas juntas. Café Origen va a correos configurados por variable de
# entorno para no poner direcciones de personas en un repo público.
DESTINO_POR_UNIDAD = {
    "Aromatex": ("super_admin_aromatex", "super_admin_comercial", "gerente_comercial_aromatex"),
    "Pestex": ("super_admin_pestex",),
    "Weldex": ("super_admin",),
    "Café Origen": "env:RESUMEN_CAFE_ORIGEN_CORREOS",
}


def destinatarios_semanal() -> dict:
    """correo → unidades que le tocan (en el orden de DESTINO_POR_UNIDAD)."""
    from blueprints.auth import rol_norm
    cuentas = (UserCRM.query.filter(UserCRM.activo.is_(True), UserCRM.correo.isnot(None),
                                    UserCRM.correo != "").all())
    por_rol = {}
    for c in cuentas:
        rol = c.rol.value if hasattr(c.rol, "value") else str(c.rol or "")
        por_rol.setdefault(rol_norm(rol), []).append(c.correo)
    dest = {}
    for unidad, quien in DESTINO_POR_UNIDAD.items():
        if isinstance(quien, str) and quien.startswith("env:"):
            correos = [x.strip() for x in os.getenv(quien[4:], "").split(",") if x.strip()]
        else:
            correos = [c for rol in quien for c in por_rol.get(rol, [])]
        for correo in correos:
            if unidad not in dest.setdefault(correo, []):
                dest[correo].append(unidad)
    return dest


def resumen_vendedor(usuario_id, hoy: date) -> dict:
    """Abiertos, vencidos, sin próximo paso y contactos de los últimos 7 días."""
    from datetime import datetime, time, timedelta
    from models import LeadContacto
    from seguimiento_fechas import ZONA
    abiertos = _abiertos(usuario_id)
    vencidos = sum(1 for l in abiertos if _tiene_paso(l) and fecha_mx(l.proximo_contacto) < hoy)
    sin_paso = sum(1 for l in abiertos if not _tiene_paso(l))
    desde = datetime.combine(hoy - timedelta(days=7), time(0), tzinfo=ZONA)
    contactos = (LeadContacto.query.join(Lead, Lead.id == LeadContacto.lead_id)
                 .filter(Lead.usuario_asignado_id == usuario_id, LeadContacto.fecha >= desde)
                 .count())
    return {"abiertos": len(abiertos), "vencidos": vencidos, "sin_paso": sin_paso,
            "contactos_semana": contactos}


def _vendedores_de(unidad):
    """Vendedores de la unidad con al menos un lead abierto, por nombre."""
    from un_filter import usuario_pertenece_a_un
    con_leads = {r[0] for r in (db.session.query(Lead.usuario_asignado_id)
                                .filter(Lead.usuario_asignado_id.isnot(None),
                                        Lead.etapa_pipeline.notin_(CERRADAS))
                                .distinct().all())}
    vs = [v for v in Usuario.query.filter(Usuario.id.in_(con_leads)).all()
          if usuario_pertenece_a_un(v.especialidad_marca or [], unidad)] if con_leads else []
    return sorted(vs, key=lambda v: (v.nombre or "").lower())


def _tabla_unidad(unidad, filas):
    celdas = "".join(
        f"<tr><td style='padding:4px 8px'>{escape(v.nombre or '')}</td>"
        f"<td style='padding:4px 8px;text-align:right'>{r['abiertos']}</td>"
        f"<td style='padding:4px 8px;text-align:right;color:{'#e03e3e' if r['vencidos'] else '#37352f'}'>{r['vencidos']}</td>"
        f"<td style='padding:4px 8px;text-align:right'>{r['sin_paso']}</td>"
        f"<td style='padding:4px 8px;text-align:right'>{r['contactos_semana']}</td></tr>"
        for v, r in filas)
    return (f"<h2 style='font-size:15px;margin:20px 0 8px'>{escape(unidad)}</h2>"
            "<table style='border-collapse:collapse;font-size:13px'><tr style='color:#787774;text-align:left'>"
            "<th style='padding:4px 8px'>Vendedor</th><th style='padding:4px 8px'>Abiertos</th>"
            "<th style='padding:4px 8px'>Vencidos</th><th style='padding:4px 8px'>Sin próximo paso</th>"
            "<th style='padding:4px 8px'>Contactos (7 días)</th></tr>" + celdas + "</table>")


def enviar_semanal(hoy: date | None = None, enviar=None) -> int:
    """Un correo por destinatario con las unidades que le tocan. Devuelve cuántos salieron."""
    hoy = hoy or hoy_mx()
    enviar = _enviador(enviar)
    if not enviar:
        log.warning("seguimientos: RESEND_API_KEY no configurada")
        return 0
    cache = {}

    def filas_de(unidad):
        if unidad not in cache:
            cache[unidad] = [(v, resumen_vendedor(v.id, hoy)) for v in _vendedores_de(unidad)]
        return cache[unidad]

    enviados = 0
    for correo, unidades in destinatarios_semanal().items():
        try:
            tablas = "".join(_tabla_unidad(u, filas_de(u)) for u in unidades if filas_de(u))
        except Exception as e:
            db.session.rollback()
            log.warning("seguimientos: resumen semanal falló para %s: %s", correo, e)
            continue
        if not tablas:
            continue
        if enviados:
            _pausa()
        html = ("<div style=\"font-family:-apple-system,Segoe UI,Helvetica,Arial,sans-serif;max-width:640px;color:#37352f\">"
                f"<p style='font-size:14px'>Seguimientos de tu equipo, semana del {_fecha_txt(hoy)}.</p>"
                + tablas +
                "<p style='font-size:12px;color:#9b9a97;margin-top:24px'>Vencidos: el próximo contacto ya pasó. "
                "Sin próximo paso: nadie ha dicho qué sigue.</p></div>")
        try:
            enviar({"from": FROM_EMAIL, "to": [correo],
                    "subject": f"Seguimientos de tu equipo — semana del {_fecha_txt(hoy)}",
                    "html": html})
            enviados += 1
        except Exception as e:
            log.warning("seguimientos: resumen semanal no se mandó a %s: %s", correo, e)
    log.info("seguimientos: %d resúmenes semanales", enviados)
    return enviados
