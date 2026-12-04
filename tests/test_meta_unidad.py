"""Unidad de los leads de Meta (FIX-2026-12-04).

Meta no manda el ID de campaña, así que el registro de campañas nunca
aplicaba y ~800 leads entraron sin unidad (y ~400 sin vendedor). La unidad
sale ahora de: pregunta marca_interes > campaña registrada > formulario
registrado > palabras clave ("aroma", "negocio" → Aromatex).
"""
import uuid

import pytest

from extensions import db
from models import ActividadLog, Lead, MetaFormulario
from tests import fabricas as f


def _admin(app):
    client = app.test_client()
    with client.session_transaction() as session:
        session["user_id"] = str(uuid.uuid4())
        session["user_rol"] = "super_admin"
    return client


@pytest.mark.parametrize("campos,esperada", [
    ({"¿qué_espacio_quieres_aromatizar?": "Recepción"}, "Aromatex"),
    ({"pregunta": "Busco un AROMA para mi tienda"}, "Aromatex"),
    ({"¿cuál_es_el_giro_de_tu_negocio?": "Restaurante"}, "Aromatex"),
    ({"¿cuántas_sucursales_tienes?": "3"}, None),
    ({}, None),
])
def test_unidad_por_palabras(campos, esperada):
    import meta_unidad
    assert meta_unidad.unidad_por_palabras(campos) == esperada


def test_orden_de_prioridad(app):
    with app.app_context():
        import meta_unidad
        db.session.add(MetaFormulario(form_id="F-PESTEX", marca="Pestex"))
        db.session.commit()
        aroma = {"¿qué_espacio_quieres_aromatizar?": "Oficina"}
        # La pregunta explícita manda sobre todo.
        assert meta_unidad.detectar("Weldex", "F-PESTEX", aroma) == "Weldex"
        # El formulario registrado manda sobre las palabras clave.
        assert meta_unidad.detectar("", "F-PESTEX", aroma) == "Pestex"
        # Sin formulario registrado, las palabras clave.
        assert meta_unidad.detectar("", "F-OTRO", aroma) == "Aromatex"
        assert meta_unidad.detectar("", None, {"x": "y"}) == ""


def test_polling_pone_unidad_por_formulario(app, monkeypatch):
    with app.app_context():
        import meta_lead_polling
        f.vendedor(nombre="Aro", marcas=("Aromatex",))
        db.session.add(MetaFormulario(form_id="F1", marca="Aromatex"))
        db.session.commit()
        meta_lead_polling._create_lead_from_api({
            "id": "ML-1", "form_id": "F1", "ad_id": "A1", "campaign_id": None,
            "field_data": [{"name": "full_name", "values": ["Cliente"]},
                           {"name": "phone_number", "values": ["+525511112222"]},
                           {"name": "¿cuántas_sucursales_tienes?", "values": ["2"]}],
        })
        lead = Lead.query.filter_by(meta_lead_id="ML-1").one()
        assert lead.marca_interes == "Aromatex"
        assert lead.usuario_asignado_id is not None


def test_webhook_pone_unidad_por_palabras(app):
    with app.app_context():
        from blueprints.webhooks import _procesar_lead_meta
        f.vendedor(nombre="Aro", marcas=("Aromatex",))
        _procesar_lead_meta({
            "leadgen_id": "ML-2", "form_id": "F-NUEVO",
            "field_data": [{"name": "full_name", "values": ["Cliente"]},
                           {"name": "phone_number", "values": ["+525533334444"]},
                           {"name": "¿qué_espacio_quieres_aromatizar?", "values": ["Lobby"]}],
        })
        lead = Lead.query.filter_by(meta_lead_id="ML-2").one()
        assert lead.marca_interes == "Aromatex"
        assert lead.usuario_asignado_id is not None


def test_listar_formularios(app):
    with app.app_context():
        f.lead(marca="", meta_form_id="F1", origen=f.OrigenLead.META_ADS, nombre="a")
        f.lead(marca="", meta_form_id="F1", origen=f.OrigenLead.META_ADS, nombre="b")
        db.session.add(MetaFormulario(form_id="F2", marca="Pestex"))
        f.lead(marca="Pestex", meta_form_id="F2", origen=f.OrigenLead.META_ADS, nombre="c")
        db.session.commit()
        r = _admin(app).get("/api/meta-campaigns/formularios")
        assert r.status_code == 200, r.get_data(as_text=True)
        filas = {x["form_id"]: x for x in r.get_json()["formularios"]}
        assert filas["F1"] == {"form_id": "F1", "marca": None, "leads": 2, "sin_unidad": 2,
                               "ultimo_lead": filas["F1"]["ultimo_lead"]}
        assert filas["F2"]["marca"] == "Pestex" and filas["F2"]["sin_unidad"] == 0


def test_asignar_formulario_actualiza_leads_sin_unidad(app):
    with app.app_context():
        sin = f.lead(marca="", meta_form_id="F1", origen=f.OrigenLead.META_ADS, nombre="sin")
        sin.marcas_interes = []
        con = f.lead(marca="Pestex", meta_form_id="F1", origen=f.OrigenLead.META_ADS, nombre="con")
        otro = f.lead(marca="", meta_form_id="F9", origen=f.OrigenLead.META_ADS, nombre="otro")
        db.session.commit()
        r = _admin(app).put("/api/meta-campaigns/formularios/F1", json={"marca": "Aromatex"})
        assert r.status_code == 200, r.get_data(as_text=True)
        assert r.get_json()["actualizados"] == 1
        db.session.expire_all()
        s = db.session.get(Lead, sin.id)
        assert s.marca_interes == "Aromatex" and s.marcas_interes == ["Aromatex"]
        assert s.usuario_asignado_id is None          # solo unidad, sin vendedor
        assert db.session.get(Lead, con.id).marca_interes == "Pestex"
        assert db.session.get(Lead, otro.id).marca_interes == ""
        assert MetaFormulario.query.get("F1").marca == "Aromatex"
        assert ActividadLog.query.filter_by(entidad="meta_formulario").count() == 1


def test_asignar_formulario_valida_unidad(app):
    with app.app_context():
        r = _admin(app).put("/api/meta-campaigns/formularios/F1", json={"marca": "Patito"})
        assert r.status_code == 400
