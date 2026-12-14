"""Mi día con acciones (2026-12-05): registrar y avanzar, respondió, posponer
y el motivo de "por vencer cadencia"."""
import uuid
from datetime import datetime, timedelta, timezone

from extensions import db
from models import ActividadLog, EtapaPipeline, Lead, LeadContacto, RolCRM
from seguimiento_fechas import fecha_mx, hoy_mx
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


def _en(dias):
    return (hoy_mx() + timedelta(days=dias)).isoformat()


def _body(**over):
    body = {"canal": "whatsapp", "resumen": "Le escribí, contestó que sí",
            "proximo_paso": "Mandar cotización", "proximo_contacto": _en(1)}
    body.update(over)
    return body


# ─── Registrar contacto con "avanzar" ───

def test_primer_contacto_pasa_a_1er_contacto(app):
    with app.app_context():
        lead = f.lead(etapa=EtapaPipeline.NUEVO_LEAD)
        r = _admin(app).post(f"/api/leads/{lead.id}/contactos", json=_body(avanzar=True))
        assert r.status_code == 201, r.get_data(as_text=True)
        assert r.get_json()["etapa_pipeline"] == "1er Contacto"
        db.session.expire_all()
        l = db.session.get(Lead, lead.id)
        assert l.etapa_pipeline == EtapaPipeline.CONTACTO_1
        assert l.proximo_paso == "Mandar cotización"
        assert LeadContacto.query.count() == 1
        assert ActividadLog.query.filter_by(accion="mover", entidad="lead").count() == 1


def test_sin_avanzar_se_queda_en_nuevo_lead(app):
    with app.app_context():
        lead = f.lead(etapa=EtapaPipeline.NUEVO_LEAD)
        r = _admin(app).post(f"/api/leads/{lead.id}/contactos", json=_body())
        assert r.status_code == 201
        db.session.expire_all()
        assert db.session.get(Lead, lead.id).etapa_pipeline == EtapaPipeline.NUEVO_LEAD


def test_avanzar_no_mueve_un_lead_que_ya_no_es_nuevo(app):
    # "avanzar" solo aplica a Nuevo Lead: nunca regresa ni brinca etapas.
    with app.app_context():
        lead = f.lead(etapa=EtapaPipeline.COTIZACION)
        r = _admin(app).post(f"/api/leads/{lead.id}/contactos", json=_body(avanzar=True))
        assert r.status_code == 201
        db.session.expire_all()
        assert db.session.get(Lead, lead.id).etapa_pipeline == EtapaPipeline.COTIZACION
        assert ActividadLog.query.filter_by(accion="mover").count() == 0


def test_avanzar_invalido_no_deja_nada(app):
    with app.app_context():
        lead = f.lead(etapa=EtapaPipeline.NUEVO_LEAD)
        r = _admin(app).post(f"/api/leads/{lead.id}/contactos",
                             json=_body(avanzar=True, resumen=""))
        assert r.status_code == 400
        db.session.expire_all()
        assert db.session.get(Lead, lead.id).etapa_pipeline == EtapaPipeline.NUEVO_LEAD
        assert LeadContacto.query.count() == 0


# ─── Respondió ───

def test_respondio_detiene_cadencia(app):
    with app.app_context():
        lead = f.lead(etapa=EtapaPipeline.CONTACTO_2, respondio_ultimo_contacto=False)
        r = _admin(app).post(f"/api/leads/{lead.id}/registrar_respuesta")
        assert r.status_code == 200
        db.session.expire_all()
        assert db.session.get(Lead, lead.id).respondio_ultimo_contacto is True
        assert ActividadLog.query.filter_by(accion="respondio").count() == 1


def test_vendedor_no_marca_respondio_en_lead_ajeno(app):
    with app.app_context():
        yo, otro = f.vendedor(nombre="Yo"), f.vendedor(nombre="Otro")
        ajeno = f.lead(propietario=otro, etapa=EtapaPipeline.CONTACTO_1,
                       respondio_ultimo_contacto=False)
        r = _vendedor_client(app, yo).post(f"/api/leads/{ajeno.id}/registrar_respuesta")
        assert r.status_code == 404
        db.session.expire_all()
        assert db.session.get(Lead, ajeno.id).respondio_ultimo_contacto is False


# ─── Posponer ───

def test_posponer_solo_mueve_la_fecha(app):
    with app.app_context():
        lead = f.lead(proximo_paso="Llamar al gerente",
                      proximo_contacto=datetime.now(timezone.utc) - timedelta(days=2))
        r = _admin(app).post(f"/api/leads/{lead.id}/posponer",
                             json={"proximo_contacto": _en(3), "proximo_paso": "otra cosa",
                                   "valor_estimado": 1})
        assert r.status_code == 200, r.get_data(as_text=True)
        db.session.expire_all()
        l = db.session.get(Lead, lead.id)
        assert fecha_mx(l.proximo_contacto).isoformat() == _en(3)
        assert l.proximo_paso == "Llamar al gerente"     # el qué sigue no se toca
        assert l.valor_estimado == 10000                 # ni ningún otro campo


def test_posponer_valida(app):
    with app.app_context():
        cli = _admin(app)
        lead = f.lead()
        assert cli.post(f"/api/leads/{lead.id}/posponer",
                        json={"proximo_contacto": "2020-01-01"}).status_code == 400
        cerrado = f.lead(etapa=EtapaPipeline.CIERRE_PERDIDO)
        r = cli.post(f"/api/leads/{cerrado.id}/posponer", json={"proximo_contacto": _en(1)})
        assert r.status_code == 400


def test_vendedor_no_pospone_lead_ajeno(app):
    with app.app_context():
        yo, otro = f.vendedor(nombre="Yo"), f.vendedor(nombre="Otro")
        ajeno = f.lead(propietario=otro)
        r = _vendedor_client(app, yo).post(f"/api/leads/{ajeno.id}/posponer",
                                           json={"proximo_contacto": _en(1)})
        assert r.status_code == 404


# ─── Motivo de "por vencer" ───

def test_por_vencer_trae_cuando_y_a_donde_avanza(app, monkeypatch):
    from tareas import TAREAS
    monkeypatch.setattr(TAREAS["cadencia"], "activa", True)
    with app.app_context():
        hace = datetime.now(timezone.utc) - timedelta(hours=30)
        f.lead(etapa=EtapaPipeline.CONTACTO_4, respondio_ultimo_contacto=False,
               fecha_ultimo_contacto=hace)
        r = _admin(app).get("/api/leads/mis-leads-hoy")
        assert r.status_code == 200
        assert r.get_json()["cadencia_activa"] is True
        fila = r.get_json()["por_vencer"][0]
        assert fila["cadencia_siguiente"] == "Cerrado Perdido"
        vence = datetime.fromisoformat(fila["cadencia_vence"])
        assert abs(vence - (hace + timedelta(hours=48))) < timedelta(seconds=1)


def test_por_vencer_sin_cuenta_regresiva_si_la_cadencia_esta_pausada(app, monkeypatch):
    """FIX-2026-12-09: con la tarea pausada, Mi día anunciaba "se cierra como
    perdido en 4 h" y nada lo cerraba. Pausada, no hay fecha que prometer."""
    from tareas import TAREAS
    monkeypatch.setattr(TAREAS["cadencia"], "activa", False)
    with app.app_context():
        hace = datetime.now(timezone.utc) - timedelta(hours=30)
        f.lead(etapa=EtapaPipeline.CONTACTO_4, respondio_ultimo_contacto=False,
               fecha_ultimo_contacto=hace)
        datos = _admin(app).get("/api/leads/mis-leads-hoy").get_json()
        assert datos["cadencia_activa"] is False
        fila = datos["por_vencer"][0]
        assert "cadencia_vence" not in fila
        assert "cadencia_siguiente" not in fila
