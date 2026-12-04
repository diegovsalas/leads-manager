"""Marcar Perdido guarda la etapa y el motivo en un solo paso.

FIX-2026-12-04: la pantalla mandaba dos peticiones (mover y luego el motivo)
sin revisar la primera; el motivo podía quedar en un lead que no se movió.
"""
import uuid

from extensions import db
from models import EtapaPipeline, Lead
from tests import fabricas as f


def _client(app):
    client = app.test_client()
    with client.session_transaction() as session:
        session["user_id"] = str(uuid.uuid4())
        session["user_rol"] = "super_admin"
    return client


def _mover(cli, lead, **body):
    return cli.patch(f"/api/leads/{lead.id}/mover", json=body)


def test_perdido_guarda_etapa_y_motivo(app):
    with app.app_context():
        lead = f.lead(etapa=EtapaPipeline.NEGOCIACION)
        r = _mover(_client(app), lead, etapa_pipeline="Cerrado Perdido",
                   motivo_perdida="Precio")
        assert r.status_code == 200, r.get_data(as_text=True)
        db.session.expire_all()
        guardado = db.session.get(Lead, lead.id)
        assert guardado.etapa_pipeline == EtapaPipeline.CIERRE_PERDIDO
        assert guardado.motivo_perdida == "Precio"


def test_perdido_sin_motivo_se_rechaza_y_no_cambia(app):
    with app.app_context():
        lead = f.lead(etapa=EtapaPipeline.NEGOCIACION)
        cli = _client(app)
        for body in ({}, {"motivo_perdida": "   "}):
            r = _mover(cli, lead, etapa_pipeline="Cerrado Perdido", **body)
            assert r.status_code == 400
            assert r.get_json()["error"] == "Falta el motivo de pérdida"
        db.session.expire_all()
        assert db.session.get(Lead, lead.id).etapa_pipeline == EtapaPipeline.NEGOCIACION


def test_otra_etapa_ignora_motivo(app):
    with app.app_context():
        lead = f.lead(etapa=EtapaPipeline.NEGOCIACION)
        from datetime import timedelta
        from seguimiento_fechas import hoy_mx
        r = _mover(_client(app), lead, etapa_pipeline="Cotización",
                   motivo_perdida="Precio", proximo_paso="Mandar precio",
                   proximo_contacto=(hoy_mx() + timedelta(days=1)).isoformat())
        assert r.status_code == 200, r.get_data(as_text=True)
        db.session.expire_all()
        assert db.session.get(Lead, lead.id).motivo_perdida is None
