"""Pieza 1 (2026-12-04): registrar contactos y editar el próximo paso."""
import uuid
from datetime import date, datetime, timedelta, timezone

import pytest

from extensions import db
from models import ActividadLog, Lead, LeadContacto, RolCRM
from seguimiento_fechas import fecha_mx, hoy_mx, parse_fecha_proximo
from tests import fabricas as f


def _admin(app):
    client = app.test_client()
    with client.session_transaction() as session:
        session["user_id"] = str(uuid.uuid4())
        session["user_rol"] = "super_admin"
    return client


def _vendedor_client(app, vendedor):
    cuenta = f.login(nombre=vendedor.nombre, rol=RolCRM.VENDEDOR, usuario=vendedor)
    client = app.test_client()
    with client.session_transaction() as session:
        session["user_id"] = str(cuenta.id)
        session["user_rol"] = "vendedor"
        session["usuario_id"] = str(vendedor.id)
    return client


def _manana():
    return (hoy_mx() + timedelta(days=1)).isoformat()


def _body(**over):
    body = {"canal": "llamada", "resumen": "Pidió precio para 3 sucursales",
            "proximo_paso": "Mandar cotización", "proximo_contacto": _manana()}
    body.update(over)
    return body


def test_hoy_mx_a_las_1330_utc():
    # 7:30 en México (UTC-6) sigue siendo el mismo día.
    ahora = datetime(2026, 12, 7, 13, 30, tzinfo=timezone.utc)
    assert hoy_mx(ahora) == date(2026, 12, 7)
    # 23:30 en México ya es el día siguiente en UTC; hoy_mx no.
    noche = datetime(2026, 12, 8, 5, 30, tzinfo=timezone.utc)
    assert hoy_mx(noche) == date(2026, 12, 7)


def test_parse_fecha_proximo_guarda_9am_mx():
    dt = parse_fecha_proximo(_manana())
    assert dt.tzinfo is not None
    assert fecha_mx(dt).isoformat() == _manana()
    with pytest.raises(ValueError, match="Fecha inválida"):
        parse_fecha_proximo("mañana")
    with pytest.raises(ValueError, match="La fecha no puede ser pasada"):
        parse_fecha_proximo("2020-01-01")


def test_registrar_contacto_actualiza_lead(app):
    with app.app_context():
        lead = f.lead()
        r = _admin(app).post(f"/api/leads/{lead.id}/contactos", json=_body())
        assert r.status_code == 201, r.get_data(as_text=True)
        assert r.get_json()["canal"] == "llamada"
        db.session.expire_all()
        l = db.session.get(Lead, lead.id)
        assert l.proximo_paso == "Mandar cotización"
        assert fecha_mx(l.proximo_contacto).isoformat() == _manana()
        assert datetime.now(timezone.utc) - l.fecha_ultimo_contacto < timedelta(minutes=1)
        log = ActividadLog.query.filter_by(accion="contacto", entidad="lead").one()
        assert log.detalle == "llamada: Pidió precio para 3 sucursales"


@pytest.mark.parametrize("over,error", [
    ({"canal": "fax"}, "Canal inválido"),
    ({"resumen": "  "}, "Falta resumen"),
    ({"proximo_paso": ""}, "Falta proximo_paso"),
    ({"proximo_contacto": "2020-01-01"}, "La fecha no puede ser pasada"),
    ({"proximo_contacto": "mañana"}, "Fecha inválida"),
    ({"proximo_contacto": None}, "Fecha inválida"),
])
def test_registrar_contacto_valida(app, over, error):
    with app.app_context():
        lead = f.lead()
        r = _admin(app).post(f"/api/leads/{lead.id}/contactos", json=_body(**over))
        assert r.status_code == 400
        assert r.get_json()["error"] == error
        assert LeadContacto.query.count() == 0


def test_vendedor_no_registra_en_lead_ajeno(app):
    with app.app_context():
        yo = f.vendedor(nombre="Yo")
        otro = f.vendedor(nombre="Otro")
        ajeno = f.lead(propietario=otro)
        r = _vendedor_client(app, yo).post(f"/api/leads/{ajeno.id}/contactos", json=_body())
        assert r.status_code == 404
        assert LeadContacto.query.count() == 0


def test_listar_contactos_orden(app):
    with app.app_context():
        lead = f.lead()
        viejo = datetime.now(timezone.utc) - timedelta(days=2)
        db.session.add(LeadContacto(lead_id=lead.id, canal="correo", resumen="viejo", fecha=viejo))
        db.session.add(LeadContacto(lead_id=lead.id, canal="visita", resumen="nuevo"))
        db.session.commit()
        r = _admin(app).get(f"/api/leads/{lead.id}/contactos")
        assert r.status_code == 200
        assert [c["resumen"] for c in r.get_json()] == ["nuevo", "viejo"]


def test_put_proximo_paso(app):
    with app.app_context():
        lead = f.lead()
        cli = _admin(app)
        r = cli.put(f"/api/leads/{lead.id}", json={"proximo_paso": "Visitar",
                                                   "proximo_contacto": _manana()})
        assert r.status_code == 200, r.get_data(as_text=True)
        db.session.expire_all()
        l = db.session.get(Lead, lead.id)
        assert l.proximo_paso == "Visitar" and fecha_mx(l.proximo_contacto).isoformat() == _manana()
        r = cli.put(f"/api/leads/{lead.id}", json={"proximo_contacto": "2020-01-01"})
        assert r.status_code == 400
        r = cli.put(f"/api/leads/{lead.id}", json={"proximo_paso": "", "proximo_contacto": ""})
        assert r.status_code == 200
        db.session.expire_all()
        l = db.session.get(Lead, lead.id)
        assert l.proximo_paso is None and l.proximo_contacto is None
