"""Pieza 1 (2026-12-04): "Ayúdame a cerrar". Claude se simula: no se gasta."""
import json
import secrets
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

import ayuda_cierre
from extensions import db
from models import ApiCost, Lead, LeadContacto, SalesEmail
from tests import fabricas as f

PROPUESTA = {
    "situacion": "Pidió precio y no ha respondido.",
    "riesgo": "Se enfría si no hay seguimiento esta semana.",
    "siguiente_paso": "Llamar para resolver dudas de la cotización",
    "fecha_sugerida": "2026-12-10",
    "canal": "whatsapp",
    "mensaje": "Hola, ¿pudiste revisar la cotización?",
}


class _Mensajes:
    def __init__(self, respuesta=None, error=None):
        self.respuesta, self.error, self.llamadas = respuesta, error, []

    def create(self, **kwargs):
        self.llamadas.append(kwargs)
        if self.error:
            raise self.error
        return self.respuesta


def _respuesta(datos=PROPUESTA, stop="end_turn"):
    return SimpleNamespace(
        content=[SimpleNamespace(type="text", text=json.dumps(datos))],
        stop_reason=stop, usage=SimpleNamespace(input_tokens=1000, output_tokens=200))


@pytest.fixture
def claude(monkeypatch):
    def usar(respuesta=None, error=None):
        mensajes = _Mensajes(respuesta if respuesta is not None else _respuesta(), error)
        monkeypatch.setattr(ayuda_cierre, "_cliente", lambda: SimpleNamespace(messages=mensajes))
        monkeypatch.setenv("ANTHROPIC_API_KEY", "prueba")
        return mensajes
    return usar


def _admin(app, user_id=None):
    client = app.test_client()
    with client.session_transaction() as session:
        session["user_id"] = str(user_id or uuid.uuid4())
        session["user_rol"] = "super_admin"
    return client


def test_ayuda_devuelve_propuesta(app, claude):
    with app.app_context():
        lead = f.lead(nombre="Cliente X")
        llamadas = claude()
        r = _admin(app).post(f"/api/leads/{lead.id}/ayuda-cierre")
        assert r.status_code == 200, r.get_data(as_text=True)
        assert r.get_json() == PROPUESTA
        kwargs = llamadas.llamadas[0]
        assert kwargs["model"] == ayuda_cierre.MODELO
        assert kwargs["output_config"]["format"]["type"] == "json_schema"


def test_ayuda_no_modifica_lead(app, claude):
    with app.app_context():
        lead = f.lead()
        antes = lead.to_dict()
        claude()
        _admin(app).post(f"/api/leads/{lead.id}/ayuda-cierre")
        db.session.expire_all()
        despues = db.session.get(Lead, lead.id).to_dict()
        assert {k: v for k, v in despues.items() if k != "fecha_actualizacion"} == \
               {k: v for k, v in antes.items() if k != "fecha_actualizacion"}
        assert LeadContacto.query.count() == 0


def test_contexto_sin_correo_ni_historial(app):
    with app.test_request_context():
        from flask import session
        session["user_id"] = str(uuid.uuid4())
        session["user_rol"] = "super_admin"
        lead = f.lead()
        lead.email = None
        db.session.commit()
        ctx = ayuda_cierre.armar_contexto(lead)
        assert ctx["correos"] == [] and ctx["contactos"] == []
        assert ctx["whatsapp"] == [] and ctx["cotizaciones"] == []
        assert ctx["lead"]["etapa"] == lead.etapa_pipeline.value


def _correo(vendedor, cliente, asunto):
    db.session.add(SalesEmail(
        vendedor_id=vendedor.id, gmail_message_id=secrets.token_hex(6),
        sent_at=datetime.now(timezone.utc), direccion="OUT",
        from_email=f"{secrets.token_hex(3)}@grupo.test", to_emails=[cliente],
        subject=asunto, snippet="..."))


def test_contexto_sin_correos_si_la_pantalla_de_correos_esta_apagada(app, monkeypatch):
    """Hoy nadie puede ver correos en el CRM: la IA tampoco."""
    import blueprints.sales_emails as SE
    monkeypatch.setattr(SE, "EMAIL_OUTBOX_ENABLED", False)
    monkeypatch.setattr(SE, "EMAIL_INBOX_ENABLED", False)
    with app.test_request_context():
        from flask import session
        v = f.vendedor(nombre="V")
        lead = f.lead(propietario=v)
        lead.email = "cliente@empresa.test"
        _correo(v, "cliente@empresa.test", "Oculto")
        db.session.commit()
        session["user_id"] = str(uuid.uuid4())
        session["user_rol"] = "developer"
        assert ayuda_cierre.armar_contexto(lead)["correos"] == []


def test_contexto_sin_correos_para_quien_no_es_admin(app, monkeypatch):
    import blueprints.sales_emails as SE
    monkeypatch.setattr(SE, "EMAIL_OUTBOX_ENABLED", True)
    with app.test_request_context():
        from flask import session
        v = f.vendedor(nombre="V")
        lead = f.lead(propietario=v)
        lead.email = "cliente@empresa.test"
        _correo(v, "cliente@empresa.test", "Enviado")
        db.session.commit()
        session["user_id"] = str(uuid.uuid4())
        session["user_rol"] = "vendedor"
        session["usuario_id"] = str(v.id)
        assert ayuda_cierre.armar_contexto(lead)["correos"] == []


def test_contexto_respeta_correos_privados(app, monkeypatch):
    import blueprints.sales_emails as SE
    monkeypatch.setattr(SE, "EMAIL_OUTBOX_ENABLED", True)   # como si la pantalla mostrara enviados
    with app.test_request_context():
        from flask import session
        dueno = f.login(nombre="Dueño de correos")
        privado = f.vendedor(nombre="Privado")
        privado.correos_visibles_para_user_id = dueno.id
        publico = f.vendedor(nombre="Publico")
        lead = f.lead(propietario=publico)
        lead.email = "cliente@empresa.test"
        _correo(privado, "cliente@empresa.test", "Secreto")
        _correo(publico, "cliente@empresa.test", "Visible")
        db.session.commit()
        session["user_id"] = str(uuid.uuid4())       # no es el dueño
        session["user_rol"] = "super_admin"
        asuntos = [c["asunto"] for c in ayuda_cierre.armar_contexto(lead)["correos"]]
        assert asuntos == ["Visible"]
        session["user_id"] = str(dueno.id)             # el dueño ve los dos
        asuntos = {c["asunto"] for c in ayuda_cierre.armar_contexto(lead)["correos"]}
        assert asuntos == {"Visible", "Secreto"}


@pytest.mark.parametrize("respuesta", [
    _respuesta({k: v for k, v in PROPUESTA.items() if k != "mensaje"}),
    _respuesta(stop="refusal"),
    SimpleNamespace(content=[], stop_reason="end_turn",
                    usage=SimpleNamespace(input_tokens=1, output_tokens=1)),
])
def test_ayuda_respuesta_incompleta_502(app, claude, respuesta):
    with app.app_context():
        lead = f.lead()
        claude(respuesta)
        r = _admin(app).post(f"/api/leads/{lead.id}/ayuda-cierre")
        assert r.status_code == 502
        assert r.get_json()["error"].startswith("La IA no respondió")


def test_ayuda_excepcion_502(app, claude):
    with app.app_context():
        lead = f.lead()
        claude(error=TimeoutError("tardó demasiado"))
        r = _admin(app).post(f"/api/leads/{lead.id}/ayuda-cierre")
        assert r.status_code == 502
        assert "Intenta de nuevo" in r.get_json()["error"]


def test_ayuda_lead_ajeno_404(app, claude):
    with app.app_context():
        yo, otro = f.vendedor(nombre="Yo"), f.vendedor(nombre="Otro")
        ajeno = f.lead(propietario=otro)
        llamadas = claude()
        client = app.test_client()
        with client.session_transaction() as session:
            session["user_id"] = str(uuid.uuid4())
            session["user_rol"] = "vendedor"
            session["usuario_id"] = str(yo.id)
        r = client.post(f"/api/leads/{ajeno.id}/ayuda-cierre")
        assert r.status_code == 404
        assert llamadas.llamadas == []


def test_ayuda_registra_costo(app, claude):
    with app.app_context():
        lead = f.lead(marca="Pestex")
        claude()
        _admin(app).post(f"/api/leads/{lead.id}/ayuda-cierre")
        costo = ApiCost.query.filter_by(service="claude_api", action="ayuda_cierre").one()
        assert costo.tokens_input == 1000 and costo.tokens_output == 200
        assert float(costo.cost_usd) > 0
