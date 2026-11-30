"""Editar o borrar no se lleva información sin que nadie lo pida.

FIX-2026-11-30: el equipo reportó que no veía contactos y que se borraba
información. Causas:
- El modal de edición mandaba account_id=null cuando no lo precargaba, y el
  lead perdía su empresa (y con ella sus contactos).
- Cualquier usuario con sesión podía borrar leads, contactos y empresas, y
  la bitácora no guardaba qué se había borrado.
- Borrar un lead ganado se llevaba sus respaldos de cierre.
"""
import uuid

from extensions import db
from models import (ActividadLog, Contact, DireccionMensaje, EtapaPipeline, Lead,
                    MensajeWhatsapp)
from tests import fabricas as f


def _client(app, rol="super_admin"):
    client = app.test_client()
    with client.session_transaction() as session:
        session["user_id"] = str(uuid.uuid4())
        session["user_rol"] = rol
    return client


# ── Editar no desvincula la empresa ───────────────────────────────

def test_editar_con_account_id_null_no_desvincula(app):
    with app.app_context():
        emp = f.empresa("Heineken")
        l = f.lead(propietario=f.vendedor())
        l.account_id = emp.id
        db.session.commit()
        r = _client(app).put(f"/api/leads/{l.id}", json={
            "account_id": None, "empresa_nombre": None, "notas": "seguimiento"})
        assert r.status_code == 200
        db.session.refresh(l)
        assert l.account_id == emp.id
        assert l.notas == "seguimiento"


def test_desvincular_explicito_si_quita_la_empresa(app):
    with app.app_context():
        emp = f.empresa()
        l = f.lead(propietario=f.vendedor(), empresa_nombre=emp.nombre)
        l.account_id = emp.id
        db.session.commit()
        r = _client(app).put(f"/api/leads/{l.id}", json={
            "account_id": None, "empresa_nombre": None, "desvincular_empresa": True})
        assert r.status_code == 200
        db.session.refresh(l)
        assert l.account_id is None and l.empresa_nombre is None


def test_editar_puede_cambiar_de_empresa(app):
    with app.app_context():
        vieja, nueva = f.empresa("Vieja"), f.empresa("Nueva")
        l = f.lead(propietario=f.vendedor(), empresa_nombre="Vieja")
        l.account_id = vieja.id
        db.session.commit()
        r = _client(app).put(f"/api/leads/{l.id}", json={
            "account_id": str(nueva.id), "empresa_nombre": "Nueva"})
        assert r.status_code == 200
        db.session.refresh(l)
        assert l.account_id == nueva.id and l.empresa_nombre == "Nueva"


# ── Quién puede borrar ────────────────────────────────────────────

def test_vendedor_no_puede_borrar_lead_contacto_ni_empresa(app):
    with app.app_context():
        l = f.lead(propietario=f.vendedor())
        emp = f.empresa()
        c = Contact(nombre="Lorena", account_id=emp.id)
        db.session.add(c)
        db.session.commit()
        cli = _client(app, rol="vendedor")
        assert cli.delete(f"/api/leads/{l.id}").status_code == 403
        assert cli.delete(f"/api/contacts/{c.id}").status_code == 403
        assert cli.delete(f"/api/accounts/{emp.id}").status_code == 403
        assert db.session.get(Lead, l.id) is not None
        assert db.session.get(Contact, c.id) is not None


def test_revision_comercial_no_borra(app):
    with app.app_context():
        l = f.lead(propietario=f.vendedor())
        r = _client(app, rol="Revisión Comercial").delete(f"/api/leads/{l.id}")
        assert r.status_code == 403


def test_gerente_borra_lead_y_queda_en_bitacora_con_sus_datos(app):
    with app.app_context():
        l = f.lead(propietario=f.vendedor(nombre="Andrés"), nombre="Pastelerias Lety",
                   email="compras@lety.test", empresa_nombre="Lety")
        lid = l.id
        r = _client(app, rol="gerente_comercial_aromatex").delete(f"/api/leads/{lid}")
        assert r.status_code == 200, r.get_json()
        db.session.expire_all()
        assert db.session.get(Lead, lid) is None
        log = ActividadLog.query.filter_by(accion="eliminar", entidad="lead").one()
        assert log.entidad_id == lid
        for dato in ("Pastelerias Lety", "compras@lety.test", "Lety", "Andrés"):
            assert dato in log.detalle


def test_borrar_contacto_queda_en_bitacora(app):
    with app.app_context():
        emp = f.empresa("Heineken")
        c = Contact(nombre="Lorena", apellido="Sierra", email="lorena@h.test",
                    account_id=emp.id)
        db.session.add(c)
        db.session.commit()
        cid = c.id
        assert _client(app).delete(f"/api/contacts/{cid}").status_code == 200
        log = ActividadLog.query.filter_by(accion="eliminar", entidad="contacto").one()
        assert log.entidad_id == cid
        assert "Lorena Sierra" in log.detalle and "Heineken" in log.detalle


# ── Un trato ganado no se borra ───────────────────────────────────

def test_lead_ganado_no_se_borra_ni_por_gerente(app):
    with app.app_context():
        l = f.lead(propietario=f.vendedor(), etapa=EtapaPipeline.CIERRE_GANADO)
        r = _client(app, rol="super_admin_aromatex").delete(f"/api/leads/{l.id}")
        assert r.status_code == 409
        assert db.session.get(Lead, l.id) is not None


def test_borrado_fallido_no_deja_hijos_borrados(app):
    """Si el DELETE final falla, la limpieza previa se deshace también.

    Antes cada limpieza se confirmaba aparte: los mensajes de WhatsApp se
    borraban y el lead se quedaba, ya sin su historial.
    """
    with app.app_context():
        l = f.lead(propietario=f.vendedor())
        m = MensajeWhatsapp(lead_id=l.id, direccion=list(DireccionMensaje)[0],
                            contenido="Hola, me interesa")
        db.session.add(m)
        db.session.commit()
        lid, mid = l.id, m.id
        # Un trigger hace fallar el DELETE final del lead.
        db.session.execute(db.text("""
            CREATE OR REPLACE FUNCTION _falla() RETURNS trigger AS $$
            BEGIN RAISE EXCEPTION 'falla a propósito'; END $$ LANGUAGE plpgsql;
            CREATE TRIGGER _falla_borrado BEFORE DELETE ON leads
            FOR EACH ROW EXECUTE FUNCTION _falla();
        """))
        db.session.commit()
        try:
            r = _client(app).delete(f"/api/leads/{lid}")
            assert r.status_code >= 400
            db.session.expire_all()
            assert db.session.get(Lead, lid) is not None
            assert db.session.get(MensajeWhatsapp, mid) is not None
        finally:
            db.session.rollback()
            db.session.execute(db.text("DROP TRIGGER IF EXISTS _falla_borrado ON leads"))
            db.session.commit()
