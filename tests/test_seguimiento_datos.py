"""Pieza 1 (2026-12-04): próximo paso del lead y contactos registrados."""
import uuid

from extensions import db
from tests import fabricas as f


def _admin(app):
    client = app.test_client()
    with client.session_transaction() as session:
        session["user_id"] = str(uuid.uuid4())
        session["user_rol"] = "super_admin"
    return client


def test_lead_to_dict_trae_proximo_paso(app):
    with app.app_context():
        lead = f.lead()
        lead.proximo_paso = "Llamar"
        db.session.commit()
        d = lead.to_dict()
        assert d["proximo_paso"] == "Llamar"
        assert "proximo_contacto" in d


def test_borrar_lead_borra_sus_contactos(app):
    with app.app_context():
        from models import LeadContacto, ActividadLog
        lead = f.lead()
        db.session.add(LeadContacto(lead_id=lead.id, canal="llamada", resumen="Pidió precio"))
        db.session.commit()
        r = _admin(app).delete(f"/api/leads/{lead.id}")
        assert r.status_code == 200, r.get_data(as_text=True)
        assert LeadContacto.query.count() == 0
        log = ActividadLog.query.filter_by(accion="eliminar", entidad="lead").one()
        assert "contactos registrados: 1" in log.detalle


def test_tarjeta_con_fecha_sin_texto_es_sin_paso(app):
    with app.app_context():
        from datetime import date, datetime, timezone
        from avantex_crm import _estado_seguimiento
        lead = f.lead()
        lead.proximo_contacto = datetime(2026, 12, 1, 15, tzinfo=timezone.utc)
        lead.proximo_paso = None
        assert _estado_seguimiento(lead, date(2026, 12, 7))[0] == "sin_paso"
