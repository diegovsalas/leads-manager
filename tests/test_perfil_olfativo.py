"""Perfil olfativo de aromatexbusiness.com.mx → CRM (FEAT-2026-12-14).

El cuestionario (brand-scent-advisor.js) manda JSON como text/plain y en modo
no-cors, dos veces con el mismo lead_id: stage "lead" (datos de contacto) y
stage "complete" (con el resultado). El CRM crea el lead una vez, le agrega el
resultado y reenvía cada envío a la Google Sheet de siempre.
"""
import json

import pytest

from extensions import db
from models import Lead, OrigenLead
from tests import fabricas as f


def _base(stage="lead", lead_id="bsa-1", **meta):
    m = {"source": "Aromatex Brand Scent Advisor", "version": "2.1.0",
         "page_url": "https://www.aromatexbusiness.com.mx/pages/perfil-olfativo",
         "utm_source": "", "utm_medium": "", "utm_campaign": ""}
    m.update(meta)
    return {"stage": stage, "lead_id": lead_id, "meta": m,
            "lead": {"name": "Ana Pérez", "company": "Clínica Sol",
                     "email": "ana@clinicasol.test", "whatsapp": "+52 55 1234 5678"}}


def _completo(lead_id="bsa-1"):
    p = _base("complete", lead_id)
    p["answers"] = {"industry": "Salud", "feelings": ["Calma", "Confianza"], "personality": ["Cálida"],
                    "mainGoal": "Experiencia del paciente", "branches": "2-5", "currentlyUsesScent": "No"}
    p["result"] = {"brand_archetype": {"key": "refugio", "name": "El Refugio"},
                   "compatibility_percent": 87, "recommended_intensity": "Media-baja",
                   "top_5_aromas": [{"rank": 1, "name": "Vainilla tostada"}, {"rank": 2, "name": "Té blanco"}],
                   "custom_fragrance_flag": False}
    return p


@pytest.fixture
def sheet(monkeypatch):
    enviados = []
    import perfil_olfativo
    monkeypatch.setattr(perfil_olfativo, "_reenviar_a_sheet", lambda cuerpo: enviados.append(cuerpo))
    return enviados


def _post(app, payload):
    # Igual que el navegador en no-cors: text/plain con el JSON.
    return app.test_client().post("/webhook/perfil-olfativo", data=json.dumps(payload),
                                  content_type="text/plain;charset=utf-8")


def test_lead_crea_lead_aromatex_asignado(app, sheet):
    with app.app_context():
        v = f.vendedor(nombre="Aro", marcas=("Aromatex",))
        assert _post(app, _base()).status_code == 200
        lead = Lead.query.filter_by(web_lead_id="bsa-1").one()
        assert lead.nombre == "Ana Pérez" and lead.empresa_nombre == "Clínica Sol"
        assert lead.email == "ana@clinicasol.test" and lead.telefono == "+52 55 1234 5678"
        assert lead.marca_interes == "Aromatex" and lead.marcas_interes == ["Aromatex"]
        assert lead.origen == OrigenLead.WEB and lead.usuario_asignado_id == v.id
        assert "Perfil olfativo" in lead.notas
        assert len(sheet) == 1


def test_complete_agrega_resultado_sin_duplicar(app, sheet):
    with app.app_context():
        _post(app, _base())
        assert _post(app, _completo()).status_code == 200
        assert Lead.query.filter_by(web_lead_id="bsa-1").count() == 1
        notas = Lead.query.filter_by(web_lead_id="bsa-1").one().notas
        for texto in ("El Refugio", "87%", "Media-baja", "Vainilla tostada", "Salud", "Calma, Confianza"):
            assert texto in notas
        assert notas.index("El Refugio") < notas.index("Salud")   # el diagnóstico va arriba
        assert len(sheet) == 2


def test_complete_sin_lead_previo_lo_crea(app, sheet):
    with app.app_context():
        assert _post(app, _completo("bsa-2")).status_code == 200
        assert "El Refugio" in Lead.query.filter_by(web_lead_id="bsa-2").one().notas


def test_repetido_no_duplica(app, sheet):
    with app.app_context():
        _post(app, _base())
        _post(app, _base())
        assert Lead.query.filter_by(web_lead_id="bsa-1").count() == 1


def test_viene_de_google_ads(app, sheet):
    with app.app_context():
        _post(app, _base(utm_source="google", utm_campaign="aromatex-busqueda"))
        lead = Lead.query.filter_by(web_lead_id="bsa-1").one()
        assert lead.origen == OrigenLead.GOOGLE_ADS
        assert "aromatex-busqueda" in lead.notas


def test_sin_contacto_o_mal_formado_no_crea(app, sheet):
    with app.app_context():
        p = _base()
        p["lead"] = {"name": "", "company": "", "email": "", "whatsapp": ""}
        assert _post(app, p).status_code == 400
        r = app.test_client().post("/webhook/perfil-olfativo", data="no es json",
                                   content_type="text/plain")
        assert r.status_code == 400
        assert Lead.query.count() == 0


def test_falla_de_la_sheet_no_afecta_el_lead(app, monkeypatch):
    with app.app_context():
        import perfil_olfativo
        def revienta(cuerpo):
            raise RuntimeError("Sheet caída")
        monkeypatch.setattr(perfil_olfativo, "_enviar_http", revienta)
        assert _post(app, _base()).status_code == 200
        assert Lead.query.filter_by(web_lead_id="bsa-1").count() == 1


def test_ip_del_visitante_detras_del_proxy(app):
    """El límite contra spam debe contar por visitante, no por el proxy de
    Render. La última IP de X-Forwarded-For es la que agrega Render; la primera
    la puede inventar el cliente."""
    from extensions import ip_cliente
    with app.test_request_context(headers={"X-Forwarded-For": "1.2.3.4, 200.10.10.10"},
                                  environ_base={"REMOTE_ADDR": "10.0.0.1"}):
        assert ip_cliente() == "200.10.10.10"
    with app.test_request_context(environ_base={"REMOTE_ADDR": "10.0.0.1"}):
        assert ip_cliente() == "10.0.0.1"
