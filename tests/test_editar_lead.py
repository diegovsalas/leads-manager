"""Editar un lead desde el modal guarda todo lo que el modal pide.

FIX-2026-11-19: el modal exige el estado de la república, pero el PUT no lo
guardaba. Cada edición —incluso para corregir el valor de un trato cerrado—
obligaba a volver a llenarlo.
"""
from extensions import db
from models import EtapaPipeline
from tests import fabricas as f


def _client(app):
    client = app.test_client()
    with client.session_transaction() as session:
        session["user_id"] = "pruebas"
        session["user_rol"] = "super_admin"
    return client


def test_editar_lead_cerrado_guarda_valor_estado_y_empresa(app):
    with app.app_context():
        l = f.lead(propietario=f.vendedor(), etapa=EtapaPipeline.CIERRE_GANADO)
        r = _client(app).put(f"/api/leads/{l.id}", json={
            "valor_estimado": 7440, "estado_cliente": "Nuevo León",
            "empresa_nombre": "Cab Medical", "tipo_industria": "Salud"})
        assert r.status_code == 200
        db.session.refresh(l)
        assert float(l.valor_estimado) == 7440
        assert l.estado_cliente == "Nuevo León"
        assert l.empresa_nombre == "Cab Medical"
        assert l.etapa_pipeline == EtapaPipeline.CIERRE_GANADO


# ── Corregir la fecha de cierre de un trato ganado ────────────────

def _cerrado(closed_at="2026-10-10"):
    from blueprints.leads import cerrar_lead_core
    l = f.lead(propietario=f.vendedor())
    salida, estado = cerrar_lead_core(l, {
        "unidad": "Aromatex", "sale_type": "servicio_unico",
        "sale_category": "eventual", "mensualidad_cerrada": 10000,
        "total_amount": 10000, "closed_at": closed_at},
        quien_cierra=str(l.usuario_asignado_id))
    assert estado == 201
    return l


def _mes(dt):
    return dt.strftime("%Y-%m")


def test_corregir_fecha_mueve_lead_y_venta(app):
    from models import Sale
    with app.app_context():
        l = _cerrado("2026-10-10")
        r = _client(app).put(f"/api/leads/{l.id}", json={
            "factura_fecha": "2026-09-28", "fecha_cierre": "2026-09-28"})
        assert r.status_code == 200
        db.session.expire_all()
        venta = Sale.query.filter_by(lead_id=l.id).one()
        assert _mes(l.fecha_cierre) == "2026-09"
        assert _mes(venta.closed_at) == "2026-09"
        assert l.fecha_cierre == venta.closed_at


def test_no_mueve_fecha_si_la_comision_ya_se_pago(app):
    from models import Sale
    with app.app_context():
        l = _cerrado("2026-10-10")
        venta = Sale.query.filter_by(lead_id=l.id).one()
        venta.commission_status = "pagada"
        db.session.commit()
        r = _client(app).put(f"/api/leads/{l.id}", json={"fecha_cierre": "2026-09-28"})
        assert r.status_code == 409
        db.session.expire_all()
        assert _mes(Sale.query.filter_by(lead_id=l.id).one().closed_at) == "2026-10"


def test_no_mueve_fecha_a_un_corte_autorizado(app):
    from models import Sale, ComisionCorte
    with app.app_context():
        l = _cerrado("2026-10-10")
        db.session.add(ComisionCorte(usuario_id=l.usuario_asignado_id,
                                     mes="2026-09", estado="autorizada"))
        db.session.commit()
        r = _client(app).put(f"/api/leads/{l.id}", json={"fecha_cierre": "2026-09-28"})
        assert r.status_code == 409
        assert "2026-09" in r.get_json()["error"]
        db.session.expire_all()
        assert _mes(l.fecha_cierre) == "2026-10"


def test_lead_abierto_no_acepta_fecha_de_cierre(app):
    with app.app_context():
        l = f.lead(propietario=f.vendedor())
        r = _client(app).put(f"/api/leads/{l.id}", json={"fecha_cierre": "2026-09-28"})
        assert r.status_code == 400
        db.session.refresh(l)
        assert l.fecha_cierre is None
