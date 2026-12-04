"""Pieza 1 (2026-12-04): mover a una etapa abierta exige el próximo paso."""
import uuid
from datetime import timedelta

from extensions import db
from models import EtapaPipeline, Lead
from seguimiento_fechas import fecha_mx, hoy_mx
from tests import fabricas as f


def _admin(app):
    client = app.test_client()
    with client.session_transaction() as session:
        session["user_id"] = str(uuid.uuid4())
        session["user_rol"] = "super_admin"
    return client


def _manana():
    return (hoy_mx() + timedelta(days=1)).isoformat()


def _recargar(lead):
    db.session.expire_all()
    return db.session.get(Lead, lead.id)


def test_mover_a_abierta_exige_proximo_paso(app):
    with app.app_context():
        lead = f.lead(etapa=EtapaPipeline.NEGOCIACION)
        cli = _admin(app)
        r = cli.patch(f"/api/leads/{lead.id}/mover", json={"etapa_pipeline": "Cotización"})
        assert r.status_code == 400
        assert r.get_json()["error"] == "Falta el próximo paso"
        r = cli.patch(f"/api/leads/{lead.id}/mover", json={
            "etapa_pipeline": "Cotización", "proximo_paso": "Mandar precio",
            "proximo_contacto": "2020-01-01"})
        assert r.status_code == 400
        assert r.get_json()["error"] == "La fecha no puede ser pasada"
        assert _recargar(lead).etapa_pipeline == EtapaPipeline.NEGOCIACION


def test_mover_guarda_proximo_paso(app):
    with app.app_context():
        lead = f.lead(etapa=EtapaPipeline.NEGOCIACION)
        r = _admin(app).patch(f"/api/leads/{lead.id}/mover", json={
            "etapa_pipeline": "Cotización", "proximo_paso": "Mandar precio",
            "proximo_contacto": _manana()})
        assert r.status_code == 200, r.get_data(as_text=True)
        l = _recargar(lead)
        assert l.etapa_pipeline == EtapaPipeline.COTIZACION
        assert l.proximo_paso == "Mandar precio"
        assert fecha_mx(l.proximo_contacto).isoformat() == _manana()


def test_mover_a_la_misma_etapa_no_exige(app):
    with app.app_context():
        lead = f.lead(etapa=EtapaPipeline.NEGOCIACION)
        r = _admin(app).patch(f"/api/leads/{lead.id}/mover", json={"etapa_pipeline": "Negociación"})
        assert r.status_code == 200, r.get_data(as_text=True)


def test_cerrar_limpia_proximo_paso(app):
    with app.app_context():
        lead = f.lead(etapa=EtapaPipeline.NEGOCIACION)
        lead.proximo_paso = "Llamar"
        db.session.commit()
        cli = _admin(app)
        cli.put(f"/api/leads/{lead.id}", json={"proximo_contacto": _manana()})
        r = cli.patch(f"/api/leads/{lead.id}/mover", json={
            "etapa_pipeline": "Cerrado Perdido", "motivo_perdida": "Precio"})
        assert r.status_code == 200, r.get_data(as_text=True)
        l = _recargar(lead)
        assert l.proximo_paso is None and l.proximo_contacto is None


def test_put_cambio_de_etapa_exige_proximo_paso(app):
    with app.app_context():
        lead = f.lead(etapa=EtapaPipeline.NEGOCIACION)
        cli = _admin(app)
        r = cli.put(f"/api/leads/{lead.id}", json={"etapa_pipeline": "Cotización"})
        assert r.status_code == 400
        assert r.get_json()["error"] == "Falta el próximo paso"
        assert _recargar(lead).etapa_pipeline == EtapaPipeline.NEGOCIACION
        r = cli.put(f"/api/leads/{lead.id}", json={
            "etapa_pipeline": "Cotización", "proximo_paso": "Mandar precio",
            "proximo_contacto": _manana()})
        assert r.status_code == 200, r.get_data(as_text=True)
        assert _recargar(lead).etapa_pipeline == EtapaPipeline.COTIZACION


def test_put_sin_cambio_de_etapa_no_exige(app):
    with app.app_context():
        lead = f.lead(etapa=EtapaPipeline.NEGOCIACION)
        r = _admin(app).put(f"/api/leads/{lead.id}", json={
            "etapa_pipeline": "Negociación", "notas": "algo"})
        assert r.status_code == 200, r.get_data(as_text=True)
