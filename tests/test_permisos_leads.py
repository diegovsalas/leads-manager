"""SECURITY-2026-12-05: quién puede tocar un lead.

Antes:
- PUT /api/leads/<id> no revisaba nada: cualquier usuario con sesión
  editaba montos, facturas y reasignaba leads ajenos (la comisión cambia de
  dueño).
- Un rol que no es de dirección y no tenía vendedor vinculado en la sesión
  recibía "sin filtro" y veía, movía y cerraba los leads de todo el equipo.
- Mover, cerrar y borrar no respetaban la unidad de un Super Admin acotado.
- Chat (leer y enviar WhatsApp) y cotizaciones no revisaban de quién era el
  lead.
"""
import uuid

from extensions import db
from models import Cotizacion, EtapaPipeline, Lead, RolCRM
from tests import fabricas as f


def _cli(app, rol, usuario=None):
    client = app.test_client()
    with client.session_transaction() as session:
        session["user_id"] = str(uuid.uuid4())
        session["user_rol"] = rol
        if usuario:
            session["usuario_id"] = str(usuario.id)
    return client


def _vendedor(app, v):
    f.login(nombre=v.nombre, rol=RolCRM.VENDEDOR, usuario=v)
    return _cli(app, "vendedor", v)


# ── Editar (PUT) ──────────────────────────────────────────────────

def test_vendedor_no_edita_lead_ajeno(app):
    with app.app_context():
        yo, otro = f.vendedor(nombre="Yo"), f.vendedor(nombre="Otro")
        ajeno = f.lead(propietario=otro, valor=10000)
        r = _vendedor(app, yo).put(f"/api/leads/{ajeno.id}", json={"valor_estimado": 1})
        assert r.status_code == 403
        db.session.expire_all()
        assert float(db.session.get(Lead, ajeno.id).valor_estimado) == 10000


def test_vendedor_edita_lo_suyo(app):
    with app.app_context():
        yo = f.vendedor()
        mio = f.lead(propietario=yo)
        r = _vendedor(app, yo).put(f"/api/leads/{mio.id}", json={"notas": "llamar el lunes"})
        assert r.status_code == 200, r.get_data(as_text=True)


def test_vendedor_no_reasigna_ni_lo_suyo(app):
    with app.app_context():
        yo, otro = f.vendedor(nombre="Yo"), f.vendedor(nombre="Otro")
        mio = f.lead(propietario=yo)
        r = _vendedor(app, yo).put(f"/api/leads/{mio.id}",
                                   json={"usuario_asignado_id": str(otro.id)})
        assert r.status_code == 403
        db.session.expire_all()
        assert db.session.get(Lead, mio.id).usuario_asignado_id == yo.id


def test_mandar_el_mismo_dueno_no_es_reasignar(app):
    with app.app_context():
        yo = f.vendedor()
        mio = f.lead(propietario=yo)
        r = _vendedor(app, yo).put(f"/api/leads/{mio.id}",
                                   json={"usuario_asignado_id": str(yo.id), "notas": "x"})
        assert r.status_code == 200


def test_revision_comercial_no_reasigna(app):
    with app.app_context():
        a, b = f.vendedor(nombre="A"), f.vendedor(nombre="B")
        l = f.lead(propietario=a)
        r = _cli(app, "Revisión Comercial").put(f"/api/leads/{l.id}",
                                                 json={"usuario_asignado_id": str(b.id)})
        assert r.status_code == 403


def test_gerente_reasigna_y_valida_destino(app):
    with app.app_context():
        a, b = f.vendedor(nombre="A"), f.vendedor(nombre="B")
        l = f.lead(propietario=a)
        cli = _cli(app, "gerente_comercial_aromatex")
        assert cli.put(f"/api/leads/{l.id}",
                       json={"usuario_asignado_id": str(uuid.uuid4())}).status_code == 400
        assert cli.put(f"/api/leads/{l.id}",
                       json={"usuario_asignado_id": "no-es-uuid"}).status_code == 400
        r = cli.put(f"/api/leads/{l.id}", json={"usuario_asignado_id": str(b.id)})
        assert r.status_code == 200, r.get_data(as_text=True)
        db.session.expire_all()
        assert db.session.get(Lead, l.id).usuario_asignado_id == b.id


def test_admin_de_unidad_no_edita_otra_unidad(app):
    with app.app_context():
        l = f.lead(propietario=f.vendedor(marcas=("Aromatex",)), marca="Aromatex")
        r = _cli(app, "super_admin_pestex").put(f"/api/leads/{l.id}", json={"notas": "x"})
        assert r.status_code == 403


# ── Vendedor sin vendedor vinculado ───────────────────────────────

def test_vendedor_sin_vinculo_no_ve_ni_mueve_nada(app):
    with app.app_context():
        l = f.lead(propietario=f.vendedor(), etapa=EtapaPipeline.CONTACTO_1)
        cli = _cli(app, "vendedor")             # sin usuario_id en la sesión
        assert cli.get("/api/leads/").get_json() == []
        hoy = cli.get("/api/leads/mis-leads-hoy").get_json()
        assert hoy["resumen"]["total_accion"] == 0 and hoy["resumen"]["en_negociacion"] == 0
        assert cli.get(f"/api/leads/{l.id}").status_code == 404
        r = cli.patch(f"/api/leads/{l.id}/mover", json={"etapa_pipeline": "Cerrado Perdido",
                                                       "motivo_perdida": "x"})
        assert r.status_code == 403
        db.session.expire_all()
        assert db.session.get(Lead, l.id).etapa_pipeline == EtapaPipeline.CONTACTO_1


def test_kanban_de_vendedor_sin_vinculo_sale_vacio(app):
    with app.app_context():
        l = f.lead(propietario=f.vendedor(), nombre="Cliente Secreto")
        html = _cli(app, "Vendedor").get("/").get_data(as_text=True)
        assert str(l.id) not in html


# ── Mover / cerrar / borrar respetan la unidad ────────────────────

def test_admin_de_unidad_no_mueve_otra_unidad(app):
    with app.app_context():
        l = f.lead(propietario=f.vendedor(), marca="Aromatex", etapa=EtapaPipeline.NEGOCIACION)
        r = _cli(app, "super_admin_pestex").patch(
            f"/api/leads/{l.id}/mover",
            json={"etapa_pipeline": "Cerrado Perdido", "motivo_perdida": "x"})
        assert r.status_code == 403


def test_admin_de_unidad_no_cierra_otra_unidad(app):
    with app.app_context():
        l = f.lead(propietario=f.vendedor(), marca="Aromatex")
        r = _cli(app, "super_admin_pestex").post(f"/api/leads/{l.id}/cerrar", json={})
        assert r.status_code == 403


def test_admin_de_unidad_no_borra_otra_unidad(app):
    with app.app_context():
        l = f.lead(propietario=f.vendedor(), marca="Aromatex")
        r = _cli(app, "super_admin_pestex").delete(f"/api/leads/{l.id}")
        assert r.status_code == 403
        assert db.session.get(Lead, l.id) is not None


def test_mi_dia_respeta_la_unidad(app):
    with app.app_context():
        f.lead(propietario=f.vendedor(), marca="Aromatex", etapa=EtapaPipeline.NEGOCIACION)
        hoy = _cli(app, "super_admin_pestex").get("/api/leads/mis-leads-hoy").get_json()
        assert hoy["resumen"]["en_negociacion"] == 0


# ── Chat y cotizaciones ───────────────────────────────────────────

def test_vendedor_no_lee_ni_escribe_whatsapp_de_lead_ajeno(app):
    with app.app_context():
        yo, otro = f.vendedor(nombre="Yo"), f.vendedor(nombre="Otro")
        ajeno = f.lead(propietario=otro)
        cli = _vendedor(app, yo)
        assert cli.get(f"/api/chat/{ajeno.id}/mensajes").status_code == 404
        r = cli.post(f"/api/chat/{ajeno.id}/enviar", json={"contenido": "hola"})
        assert r.status_code == 404


def test_vendedor_no_ve_cotizaciones_de_lead_ajeno(app):
    with app.app_context():
        yo, otro = f.vendedor(nombre="Yo"), f.vendedor(nombre="Otro")
        ajeno = f.lead(propietario=otro)
        cot = Cotizacion(lead_id=ajeno.id, folio="COT-PRUEBA-1", contenido="x",
                         nombre_cliente="Cliente", items=[], subtotal=0, iva=0, total=0)
        db.session.add(cot)
        db.session.commit()
        cli = _vendedor(app, yo)
        assert cli.get(f"/api/cotizaciones/lead/{ajeno.id}").status_code == 404
        assert cli.get(f"/api/cotizaciones/preview/{ajeno.id}").status_code == 404
        assert cli.get(f"/api/cotizaciones/{cot.id}/pdf").status_code == 404
        r = cli.post("/api/cotizaciones/generar",
                     json={"lead_id": str(ajeno.id), "items": [{"precio_unitario": 1}]})
        assert r.status_code == 404
        assert Cotizacion.query.count() == 1


def test_vendedor_ve_sus_cotizaciones(app):
    with app.app_context():
        yo = f.vendedor()
        mio = f.lead(propietario=yo)
        assert _vendedor(app, yo).get(f"/api/cotizaciones/lead/{mio.id}").status_code == 200


def test_no_crea_oportunidad_desde_lead_ajeno(app):
    with app.app_context():
        yo, otro = f.vendedor(nombre="Yo"), f.vendedor(nombre="Otro")
        ajeno = f.lead(propietario=otro)
        r = _vendedor(app, yo).post(f"/api/oportunidades/from-lead/{ajeno.id}", json={})
        assert r.status_code == 404
