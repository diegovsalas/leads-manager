"""SECURITY-2026-12-09: toda ruta que recibe un lead pasa por acceso_leads.

Las fallas de permisos de este CRM no venían de una regla mal escrita, sino
de rutas que no la llamaban. Esta prueba recorre la app entera: si alguien
agrega una ruta con <lead_id> y olvida @con_acceso_a_lead, falla aquí y no
en producción.
"""
import uuid

from tests import fabricas as f

# Rutas con <lead_id> que no usan la sesión del CRM, con el porqué. Agregar
# algo aquí debe ser una decisión, no la salida fácil de una prueba roja.
EXENTAS = {
    # API pública: la autoriza la API key (require_api_key), no la sesión.
    "api_v1.obtener_lead",
    "api_v1.mover_lead",
    "api_v1.registrar_respuesta",
}


def test_toda_ruta_con_lead_revisa_acceso(app):
    sin_guardia = []
    for regla in app.url_map.iter_rules():
        if regla.endpoint in EXENTAS:
            continue
        recibe_lead = "lead_id" in regla.arguments or "/leads/<" in regla.rule
        if not recibe_lead:
            continue
        vista = app.view_functions[regla.endpoint]
        if not getattr(vista, "acceso_lead", False):
            sin_guardia.append(f"{regla.endpoint}  {regla.rule}")
    assert not sin_guardia, (
        "Rutas que reciben un lead sin @con_acceso_a_lead "
        "(o agrégalas a EXENTAS con el porqué):\n  " + "\n  ".join(sorted(sin_guardia)))


def test_las_exentas_existen(app):
    """Una excepción que ya no corresponde a ninguna ruta se borra."""
    assert EXENTAS <= set(app.view_functions)


def _cli(app, rol):
    client = app.test_client()
    with client.session_transaction() as session:
        session["user_id"] = str(uuid.uuid4())
        session["user_rol"] = rol
    return client


# ── El hueco que destapó la prueba de arriba: comisiones de otra unidad ──

def test_admin_de_unidad_no_ve_comision_de_otra_unidad(app):
    with app.app_context():
        l = f.lead(propietario=f.vendedor(marcas=("Aromatex",)), marca="Aromatex")
        r = _cli(app, "super_admin_pestex").get(f"/api/leads/{l.id}/comision")
        assert r.status_code == 403


def test_admin_de_unidad_no_cambia_a_quien_se_paga_en_otra_unidad(app):
    with app.app_context():
        l = f.lead(propietario=f.vendedor(marcas=("Aromatex",)), marca="Aromatex")
        r = _cli(app, "super_admin_pestex").post(
            f"/api/leads/{l.id}/comision/atribucion",
            json={"etapa": "cierre", "usuario_id": ""})
        assert r.status_code == 403


def test_admin_de_unidad_no_simula_cierre_de_otra_unidad(app):
    with app.app_context():
        l = f.lead(propietario=f.vendedor(marcas=("Aromatex",)), marca="Aromatex")
        r = _cli(app, "super_admin_pestex").post(f"/api/leads/{l.id}/cierre/preview", json={})
        assert r.status_code == 403


def test_admin_de_unidad_si_ve_comision_de_su_unidad(app):
    with app.app_context():
        l = f.lead(propietario=f.vendedor(marcas=("Pestex",)), marca="Pestex")
        r = _cli(app, "super_admin_pestex").get(f"/api/leads/{l.id}/comision")
        assert r.status_code == 200, r.get_data(as_text=True)


def test_lead_inexistente_es_404(app):
    with app.app_context():
        r = _cli(app, "super_admin").get(f"/api/leads/{uuid.uuid4()}/comision")
        assert r.status_code == 404
