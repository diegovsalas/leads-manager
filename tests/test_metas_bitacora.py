"""Las metas dejan rastro en la bitácora.

FIX-2026-12-03: un director reportó que sus metas "se borraban". Estaban
guardadas, pero sin bitácora no había forma de comprobar quién puso qué.
"""
from models import ActividadLog, MetaVendedor
from tests import fabricas as f


def _client(app):
    # Un login real: copiar guarda quién lo hizo (FK a users_crm).
    admin = f.login(nombre="Alan")
    client = app.test_client()
    with client.session_transaction() as session:
        session["user_id"] = str(admin.id)
        session["user_nombre"] = admin.nombre
        session["user_rol"] = "Super Admin Pestex"
    return client


def test_guardar_meta_queda_en_bitacora_con_antes_y_despues(app):
    with app.app_context():
        v = f.vendedor(nombre="Eduardo", marcas=("Pestex",))
        cli = _client(app)
        r = cli.post("/api/metas/", json={"usuario_id": str(v.id), "mes": "2026-12",
                                          "meta_recurrente_mxn": 15000})
        assert r.status_code == 201
        r = cli.post("/api/metas/", json={"usuario_id": str(v.id), "mes": "2026-12",
                                          "meta_recurrente_mxn": 20000})
        assert r.status_code == 201
        logs = (ActividadLog.query.filter_by(entidad="meta")
                .order_by(ActividadLog.fecha).all())
        assert [l.detalle for l in logs] == [
            "Meta 2026-12 de Eduardo: recurrente sin meta → $15,000",
            "Meta 2026-12 de Eduardo: recurrente $15,000 → $20,000",
        ]


def test_guardar_la_misma_meta_no_ensucia_la_bitacora(app):
    with app.app_context():
        v = f.vendedor(nombre="Ruben", marcas=("Pestex",))
        cli = _client(app)
        for _ in range(2):
            cli.post("/api/metas/", json={"usuario_id": str(v.id), "mes": "2026-12",
                                          "meta_eventual_mxn": 15000})
        assert ActividadLog.query.filter_by(entidad="meta").count() == 1


def test_copiar_metas_queda_en_bitacora(app):
    with app.app_context():
        from extensions import db
        v = f.vendedor(nombre="Nestor", marcas=("Pestex",))
        db.session.add(MetaVendedor(usuario_id=v.id, mes="2026-11",
                                    meta_recurrente_mxn=15000, meta_eventual_mxn=15000))
        db.session.commit()
        r = _client(app).post("/api/metas/copiar", json={"mes_destino": "2026-12"})
        assert r.status_code == 200, r.get_data(as_text=True)
        assert r.get_json()["copiadas"] == 1
        log = ActividadLog.query.filter_by(entidad="meta").one()
        assert log.detalle == "Metas copiadas de 2026-11 a 2026-12: 1 vendedores"
