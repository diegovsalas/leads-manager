"""Un rol acotado por unidad siempre ve lo que tiene asignado.

FIX-2026-11-30: un Super Admin Aromatex editó un lead suyo, quedó como
Pestex y desapareció de su pipe. Lo volvió a dar de alta (Pestex) y tampoco
aparecía. El alcance por unidad sigue escondiendo el pipe de otras unidades,
pero no lo propio.
"""
import uuid

from tests import fabricas as f


def _client(app, rol, usuario):
    client = app.test_client()
    with client.session_transaction() as session:
        session["user_id"] = str(uuid.uuid4())
        session["user_rol"] = rol
        session["usuario_id"] = str(usuario.id)
    return client


def _escenario():
    yo = f.vendedor(nombre="Alejandro", marcas=("Aromatex",))
    otro = f.vendedor(nombre="Otro", marcas=("Pestex",))
    mio_pestex = f.lead(propietario=yo, marca="Pestex", nombre="Maja Sportswear")
    ajeno_pestex = f.lead(propietario=otro, marca="Pestex", nombre="Ajeno Pestex")
    mio_aromatex = f.lead(propietario=yo, marca="Aromatex", nombre="Mio Aromatex")
    return yo, mio_pestex, ajeno_pestex, mio_aromatex


def test_kanban_muestra_lo_propio_de_otra_unidad(app):
    with app.app_context():
        yo, mio, ajeno, aromatex = _escenario()
        html = _client(app, "Super Admin Aromatex", yo).get("/").get_data(as_text=True)
        assert str(mio.id) in html
        assert str(aromatex.id) in html
        assert str(ajeno.id) not in html


def test_lista_y_detalle_de_lo_propio(app):
    with app.app_context():
        yo, mio, ajeno, _ = _escenario()
        cli = _client(app, "super_admin_aromatex", yo)
        ids = {l["id"] for l in cli.get("/api/leads/").get_json()}
        assert str(mio.id) in ids and str(ajeno.id) not in ids
        assert cli.get(f"/api/leads/{mio.id}").status_code == 200
        assert cli.get(f"/api/leads/{ajeno.id}").status_code == 404


def test_rol_sin_alcance_con_filtro_elegido_sigue_filtrando(app):
    """Un filtro de UN que alguien elige a mano no tiene excepciones."""
    with app.app_context():
        yo, mio, _, aromatex = _escenario()
        cli = _client(app, "super_admin", yo)
        ids = {l["id"] for l in cli.get("/api/leads/?un=Aromatex").get_json()}
        assert str(aromatex.id) in ids and str(mio.id) not in ids
