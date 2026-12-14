# acceso_leads.py
"""Quién puede ver y tocar un lead, en un solo lugar.  SECURITY-2026-12-09

Hasta ahora cada endpoint tenía que acordarse de llamar a puede_ver_lead, y
no todos lo hacían: PUT /api/leads/<id> no revisaba nada hasta el 5 de
diciembre, y las rutas de comisión de un lead (ver el reparto, corregir a
quién se le paga, simular el cierre) solo pedían "algún Super Admin", así
que un Super Admin de Pestex veía y cambiaba la atribución de un lead de
Aromatex.

La regla vive aquí (puede_ver_lead) y se aplica con @con_acceso_a_lead en
cada ruta que recibe <lead_id>. tests/test_acceso_leads.py recorre todas
las rutas de la app y falla si una nueva recibe un lead sin el decorador, o
sin estar en su lista de excepciones con el porqué.
"""
from functools import wraps

from flask import jsonify

from extensions import db
from models import Lead


def puede_ver_lead(lead) -> bool:
    """¿La sesión actual puede ver este lead? El dueño, o dirección dentro de
    su unidad. Ver y tocar usan la misma regla: lo que no puedes ver, no lo
    puedes cambiar."""
    from blueprints.auth import (get_vendedor_filter, is_commercial_read_role,
                                 allowed_units_for_role, es_lead_propio)
    from un_filter import normalizar_un
    owner = get_vendedor_filter()
    if not is_commercial_read_role() and (not owner or str(lead.usuario_asignado_id) != str(owner)):
        return False
    units = allowed_units_for_role()
    # FIX-2026-11-30: lo que tiene asignado lo abre aunque sea de otra unidad.
    if units and not es_lead_propio(lead) and not any(normalizar_un(m) in units for m in [lead.marca_interes] + list(lead.marcas_interes or [])):
        return False
    return True


def con_acceso_a_lead(codigo=404):
    """Decorador para rutas con <lead_id>: corta con 404 si el lead no
    existe y con `codigo` si existe pero la sesión no puede verlo.

    `codigo` conserva lo que cada ruta ya respondía: 404 donde no se debe
    delatar que el lead existe, 403 donde la pantalla muestra el mensaje de
    "sin permisos". Va debajo de @require_role, para que el rol se revise
    primero.

    La ruta sigue cargando el lead por su cuenta: db.session.get lo saca del
    mapa de identidad, sin otra consulta."""
    def decorador(f):
        @wraps(f)
        def envoltura(*args, **kwargs):
            lead = db.session.get(Lead, kwargs.get("lead_id"))
            if not lead:
                return jsonify({"error": "Lead no encontrado"}), 404
            if not puede_ver_lead(lead):
                if codigo == 404:
                    return jsonify({"error": "Lead no encontrado"}), 404
                return jsonify({"error": "No tienes permisos sobre este lead"}), codigo
            return f(*args, **kwargs)
        envoltura.acceso_lead = True
        return envoltura
    return decorador
