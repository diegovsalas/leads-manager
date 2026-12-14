"""Leads de Google Ads (formulario dentro del anuncio) — FEAT-2026-12-14.

Un admin conecta una campaña desde Campañas: elige la unidad y el CRM le da
una URL y una clave para pegar en Google Ads. Google manda cada lead al
webhook con esa clave (google_key).
"""
import uuid

from extensions import db
from models import ActividadLog, GoogleAdsConexion, Lead, OrigenLead
from tests import fabricas as f


def _admin(app):
    c = app.test_client()
    with c.session_transaction() as s:
        s["user_id"] = str(uuid.uuid4())
        s["user_rol"] = "super_admin"
    return c


def _vendedor_cli(app):
    c = app.test_client()
    with c.session_transaction() as s:
        s["user_id"] = str(uuid.uuid4())
        s["user_rol"] = "vendedor"
    return c


def _conectar(app, marca="Aromatex", nombre="Aromatex búsqueda"):
    r = _admin(app).post("/api/google-ads/conexiones", json={"nombre": nombre, "marca": marca})
    assert r.status_code == 201, r.get_data(as_text=True)
    return r.get_json()


def _lead_google(clave, lead_id="GL-1", is_test=False, **extra):
    body = {
        "lead_id": lead_id, "api_version": "1.0", "form_id": 111, "campaign_id": 222,
        "google_key": clave, "is_test": is_test, "gcl_id": "GCL-abc",
        "user_column_data": [
            {"column_id": "FULL_NAME", "column_name": "Full Name", "string_value": "Ana Pérez"},
            {"column_id": "PHONE_NUMBER", "string_value": "+525512345678"},
            {"column_id": "EMAIL", "string_value": "Ana@Empresa.test"},
            {"column_id": "COMPANY_NAME", "string_value": "Clínica Sol"},
            {"column_id": "SERVICE", "column_name": "¿Qué espacio quieres aromatizar?", "string_value": "Recepción"},
        ],
    }
    body.update(extra)
    return body


def test_conectar_da_url_y_clave_una_sola_vez(app):
    with app.app_context():
        d = _conectar(app)
        assert d["url"].endswith("/webhook/google-ads")
        assert len(d["clave"]) >= 32
        listado = _admin(app).get("/api/google-ads/conexiones").get_json()["conexiones"]
        assert listado[0]["marca"] == "Aromatex" and "clave" not in listado[0]
        assert GoogleAdsConexion.query.one().clave_hash != d["clave"]   # no se guarda en claro
        assert ActividadLog.query.filter_by(entidad="google_ads").count() == 1


def test_solo_admin_conecta(app):
    with app.app_context():
        r = _vendedor_cli(app).post("/api/google-ads/conexiones", json={"nombre": "x", "marca": "Pestex"})
        assert r.status_code == 403


def test_conectar_valida_unidad(app):
    with app.app_context():
        r = _admin(app).post("/api/google-ads/conexiones", json={"nombre": "x", "marca": "Patito"})
        assert r.status_code == 400


def test_lead_crea_lead_con_unidad_y_vendedor(app):
    with app.app_context():
        v = f.vendedor(nombre="Aro", marcas=("Aromatex",))
        d = _conectar(app)
        r = app.test_client().post("/webhook/google-ads", json=_lead_google(d["clave"]))
        assert r.status_code == 200 and r.get_json() == {}
        lead = Lead.query.filter_by(google_lead_id="GL-1").one()
        assert lead.nombre == "Ana Pérez" and lead.telefono == "+525512345678"
        assert lead.email == "ana@empresa.test" and lead.empresa_nombre == "Clínica Sol"
        assert lead.marca_interes == "Aromatex" and lead.origen == OrigenLead.GOOGLE_ADS
        assert lead.marcas_interes == ["Aromatex"]
        assert lead.usuario_asignado_id == v.id
        assert lead.google_campaign_id == "222"
        assert "¿Qué espacio quieres aromatizar?: Recepción" in (lead.notas or "")
        con = GoogleAdsConexion.query.one()
        assert con.leads_recibidos == 1 and con.ultimo_lead_at is not None


def test_lead_repetido_no_duplica(app):
    with app.app_context():
        d = _conectar(app)
        cli = app.test_client()
        for _ in range(2):
            assert cli.post("/webhook/google-ads", json=_lead_google(d["clave"])).status_code == 200
        assert Lead.query.filter_by(google_lead_id="GL-1").count() == 1


def test_prueba_no_crea_lead_pero_se_registra(app):
    with app.app_context():
        d = _conectar(app)
        r = app.test_client().post("/webhook/google-ads", json=_lead_google(d["clave"], is_test=True))
        assert r.status_code == 200
        assert Lead.query.count() == 0
        assert GoogleAdsConexion.query.one().ultima_prueba_at is not None


def test_clave_invalida_o_conexion_apagada_se_rechaza(app):
    with app.app_context():
        d = _conectar(app)
        cli = app.test_client()
        assert cli.post("/webhook/google-ads", json=_lead_google("otra-clave")).status_code == 403
        assert cli.post("/webhook/google-ads", json={"lead_id": "x"}).status_code == 403
        con = GoogleAdsConexion.query.one()
        assert _admin(app).patch(f"/api/google-ads/conexiones/{con.id}", json={"activa": False}).status_code == 200
        assert cli.post("/webhook/google-ads", json=_lead_google(d["clave"])).status_code == 403
        assert Lead.query.count() == 0


def test_regenerar_clave_invalida_la_anterior(app):
    with app.app_context():
        d = _conectar(app)
        con = GoogleAdsConexion.query.one()
        nueva = _admin(app).post(f"/api/google-ads/conexiones/{con.id}/regenerar").get_json()["clave"]
        cli = app.test_client()
        assert cli.post("/webhook/google-ads", json=_lead_google(d["clave"])).status_code == 403
        assert cli.post("/webhook/google-ads", json=_lead_google(nueva)).status_code == 200


def test_nombre_por_partes_y_sin_telefono(app):
    with app.app_context():
        d = _conectar(app, marca="Pestex")
        body = _lead_google(d["clave"], lead_id="GL-2", user_column_data=[
            {"column_id": "FIRST_NAME", "string_value": "Luis"},
            {"column_id": "LAST_NAME", "string_value": "Gómez"},
            {"column_id": "EMAIL", "string_value": "luis@x.test"}])
        assert app.test_client().post("/webhook/google-ads", json=body).status_code == 200
        lead = Lead.query.filter_by(google_lead_id="GL-2").one()
        assert lead.nombre == "Luis Gómez" and lead.marca_interes == "Pestex"
        assert lead.telefono   # el CRM exige teléfono: queda un marcador
