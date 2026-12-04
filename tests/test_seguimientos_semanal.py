"""Pieza 1 (2026-12-04): resumen semanal de seguimientos por unidad."""
from datetime import date, datetime, time, timedelta

from extensions import db
from models import EtapaPipeline, LeadContacto, RolCRM
from seguimiento_fechas import ZONA
from tests import fabricas as f

HOY = date(2026, 12, 7)  # lunes


class _Envios:
    def __init__(self):
        self.enviados = []

    def __call__(self, params):
        self.enviados.append(params)
        return {"id": "x"}


def _vendedor(nombre, unidades, vencidos=0, sin_paso=0):
    v = f.vendedor(nombre=nombre, marcas=tuple(unidades))
    for i in range(vencidos):
        l = f.lead(propietario=v, marca=unidades[0], nombre=f"{nombre} V{i}")
        l.proximo_paso = "Llamar"
        l.proximo_contacto = datetime.combine(HOY - timedelta(days=1), time(9), tzinfo=ZONA)
    for i in range(sin_paso):
        f.lead(propietario=v, marca=unidades[0], nombre=f"{nombre} S{i}")
    db.session.commit()
    return v


def test_semanal_aromatex_va_a_sus_roles(app, monkeypatch):
    with app.app_context():
        import seguimientos
        monkeypatch.delenv("RESUMEN_CAFE_ORIGEN_CORREOS", raising=False)
        gerente = f.login(nombre="Gerente A", rol=RolCRM.GERENTE_COMERCIAL_AROMATEX)
        sa = f.login(nombre="SA Aromatex", rol=RolCRM.SUPER_ADMIN_AROMATEX)
        pestex = f.login(nombre="SA Pestex", rol=RolCRM.SUPER_ADMIN_PESTEX)
        dest = seguimientos.destinatarios_semanal()
        assert dest[gerente.correo] == ["Aromatex"]
        assert dest[sa.correo] == ["Aromatex"]
        assert dest[pestex.correo] == ["Pestex"]


def test_semanal_weldex_va_a_super_admin(app, monkeypatch):
    with app.app_context():
        import seguimientos
        monkeypatch.delenv("RESUMEN_CAFE_ORIGEN_CORREOS", raising=False)
        sa = f.login(nombre="Super", rol=RolCRM.SUPER_ADMIN)
        inactivo = f.login(nombre="Ya no", rol=RolCRM.SUPER_ADMIN)
        inactivo.activo = False
        db.session.commit()
        dest = seguimientos.destinatarios_semanal()
        assert dest[sa.correo] == ["Weldex"]
        assert inactivo.correo not in dest


def test_semanal_cafe_origen_por_variable(app, monkeypatch):
    with app.app_context():
        import seguimientos
        monkeypatch.setenv("RESUMEN_CAFE_ORIGEN_CORREOS", "persona@pruebas.test, otra@pruebas.test")
        dest = seguimientos.destinatarios_semanal()
        assert dest["persona@pruebas.test"] == ["Café Origen"]
        assert dest["otra@pruebas.test"] == ["Café Origen"]


def test_semanal_sin_variable_no_rompe(app, monkeypatch):
    with app.app_context():
        import seguimientos
        monkeypatch.delenv("RESUMEN_CAFE_ORIGEN_CORREOS", raising=False)
        assert all("Café Origen" not in u for u in seguimientos.destinatarios_semanal().values())


def test_semanal_vendedor_en_dos_unidades_aparece_en_ambas(app, monkeypatch):
    with app.app_context():
        import seguimientos
        monkeypatch.delenv("RESUMEN_CAFE_ORIGEN_CORREOS", raising=False)
        aro = f.login(nombre="Gerente A", rol=RolCRM.GERENTE_COMERCIAL_AROMATEX)
        sa = f.login(nombre="Super", rol=RolCRM.SUPER_ADMIN)
        v = _vendedor("Doble", ["Aromatex", "Weldex"], vencidos=2, sin_paso=1)
        _vendedor("Solo Pestex", ["Pestex"], vencidos=1)
        lead = f.lead(propietario=v, nombre="Con contacto")
        lead.proximo_paso = "Visitar"
        lead.proximo_contacto = datetime.combine(HOY + timedelta(days=2), time(9), tzinfo=ZONA)
        db.session.add(LeadContacto(lead_id=lead.id, canal="llamada", resumen="ok"))
        db.session.commit()
        envios = _Envios()
        assert seguimientos.enviar_semanal(hoy=HOY, enviar=envios) == 2
        por_correo = {e["to"][0]: e for e in envios.enviados}
        for correo in (aro.correo, sa.correo):
            html = por_correo[correo]["html"]
            assert "Doble" in html and "Solo Pestex" not in html
            assert por_correo[correo]["subject"] == "Seguimientos de tu equipo — semana del 7 dic"
        fila = seguimientos.resumen_vendedor(v.id, HOY)
        assert fila == {"abiertos": 4, "vencidos": 2, "sin_paso": 1, "contactos_semana": 1}


def test_semanal_unidad_sin_vendedores_no_envia(app, monkeypatch):
    with app.app_context():
        import seguimientos
        monkeypatch.delenv("RESUMEN_CAFE_ORIGEN_CORREOS", raising=False)
        f.login(nombre="SA Pestex", rol=RolCRM.SUPER_ADMIN_PESTEX)
        envios = _Envios()
        assert seguimientos.enviar_semanal(hoy=HOY, enviar=envios) == 0


def test_tarea_semanal_registrada():
    from tareas import TAREAS
    t = TAREAS["seguimientos-semanal"]
    assert t.trigger == ("cron", {"day_of_week": "mon", "hour": 14, "minute": 0})
