"""Pieza 1 (2026-12-04): correo diario de seguimientos. Resend se simula."""
from datetime import date, datetime, time, timedelta

from extensions import db
from models import EtapaPipeline, RolCRM
from seguimiento_fechas import ZONA
from tests import fabricas as f

HOY = date(2026, 12, 7)


def _cuando(dia):
    return datetime.combine(dia, time(9), tzinfo=ZONA)


def _lead(v, nombre, dia=None, etapa=EtapaPipeline.NEGOCIACION, valor=10000):
    l = f.lead(propietario=v, nombre=nombre, etapa=etapa, valor=valor)
    if dia:
        l.proximo_paso = f"Paso de {nombre}"
        l.proximo_contacto = _cuando(dia)
    db.session.commit()
    return l


class _Envios:
    def __init__(self, falla_para=()):
        self.enviados, self.falla_para = [], set(falla_para)

    def __call__(self, params):
        if set(params["to"]) & self.falla_para:
            raise RuntimeError("Resend caído")
        self.enviados.append(params)
        return {"id": "x"}


def _con_cuenta(nombre, activo=True, correo=True):
    v = f.vendedor(nombre=nombre)
    cuenta = f.login(nombre=nombre, rol=RolCRM.VENDEDOR, usuario=v)
    cuenta.activo = activo
    if not correo:
        cuenta.correo = ""
    db.session.commit()
    return v, cuenta


def test_diario_agrupa_hoy_vencidos_sin_paso(app):
    with app.app_context():
        import seguimientos
        v, cuenta = _con_cuenta("Vendedora")
        _lead(v, "Lead Hoy", HOY)
        _lead(v, "Lead Vencido", HOY - timedelta(days=2))
        _lead(v, "Lead Futuro", HOY + timedelta(days=3))
        _lead(v, "Lead Sin Paso")
        _lead(v, "Lead Cerrado", etapa=EtapaPipeline.CIERRE_PERDIDO)
        p = seguimientos.pendientes_de(v.id, HOY)
        assert [l.nombre for l in p["hoy"]] == ["Lead Hoy"]
        assert [l.nombre for l in p["vencidos"]] == ["Lead Vencido"]
        assert [l.nombre for l in p["sin_paso"]] == ["Lead Sin Paso"]
        envios = _Envios()
        assert seguimientos.enviar_diarios(hoy=HOY, enviar=envios) == 1
        params = envios.enviados[0]
        assert params["to"] == [cuenta.correo]
        assert params["subject"] == "Tus seguimientos de hoy — 3 pendientes"
        for nombre in ("Lead Hoy", "Lead Vencido", "Lead Sin Paso"):
            assert nombre in params["html"]
        assert "Lead Futuro" not in params["html"] and "Lead Cerrado" not in params["html"]
        assert "/?lead=" in params["html"]


def test_sin_paso_son_los_10_de_mayor_valor(app):
    with app.app_context():
        import seguimientos
        v, _ = _con_cuenta("Muchos")
        for i in range(12):
            _lead(v, f"L{i:02d}", valor=1000 * (i + 1))
        nombres = [l.nombre for l in seguimientos.pendientes_de(v.id, HOY)["sin_paso"]]
        assert nombres == [f"L{i:02d}" for i in range(11, 1, -1)]


def test_diario_no_envia_si_no_hay_pendientes(app):
    with app.app_context():
        import seguimientos
        v, _ = _con_cuenta("Al día")
        _lead(v, "Solo futuro", HOY + timedelta(days=1))
        envios = _Envios()
        assert seguimientos.enviar_diarios(hoy=HOY, enviar=envios) == 0
        assert envios.enviados == []


def test_diario_salta_sin_cuenta_o_inactivo(app):
    with app.app_context():
        import seguimientos
        sin_cuenta = f.vendedor(nombre="Sin cuenta")
        _lead(sin_cuenta, "A", HOY)
        inactivo, _ = _con_cuenta("Inactivo", activo=False)
        _lead(inactivo, "B", HOY)
        sin_correo, _ = _con_cuenta("Sin correo", correo=False)
        _lead(sin_correo, "C", HOY)
        envios = _Envios()
        assert seguimientos.enviar_diarios(hoy=HOY, enviar=envios) == 0


def test_diario_error_de_uno_no_detiene_a_otros(app):
    with app.app_context():
        import seguimientos
        v1, c1 = _con_cuenta("Uno")
        v2, c2 = _con_cuenta("Dos")
        _lead(v1, "A", HOY)
        _lead(v2, "B", HOY)
        envios = _Envios(falla_para={c1.correo})
        assert seguimientos.enviar_diarios(hoy=HOY, enviar=envios) == 1
        assert envios.enviados[0]["to"] == [c2.correo]


def test_tarea_registrada():
    from tareas import TAREAS
    t = TAREAS["seguimientos-diarios"]
    assert t.trigger == ("cron", {"day_of_week": "mon-fri", "hour": 13, "minute": 30})
    assert t.requiere == ("RESEND_API_KEY",)


def test_fecha_sin_texto_cuenta_como_sin_paso(app):
    """Fechas viejas de la cadencia sin texto: no hay un próximo paso real."""
    with app.app_context():
        import seguimientos
        v, _ = _con_cuenta("Vieja cadencia")
        l = _lead(v, "Solo fecha", HOY - timedelta(days=3))
        l.proximo_paso = None
        db.session.commit()
        p = seguimientos.pendientes_de(v.id, HOY)
        assert [x.nombre for x in p["sin_paso"]] == ["Solo fecha"] and p["vencidos"] == []


def test_un_vendedor_con_error_no_detiene_a_los_demas(app, monkeypatch):
    with app.app_context():
        import seguimientos
        v1, _ = _con_cuenta("Roto")
        v2, c2 = _con_cuenta("Bien")
        _lead(v1, "A", HOY)
        _lead(v2, "B", HOY)
        real = seguimientos.pendientes_de
        def falla(uid, hoy):
            if uid == v1.id:
                raise ValueError("dato raro")
            return real(uid, hoy)
        monkeypatch.setattr(seguimientos, "pendientes_de", falla)
        envios = _Envios()
        assert seguimientos.enviar_diarios(hoy=HOY, enviar=envios) == 1
        assert envios.enviados[0]["to"] == [c2.correo]


def test_pausa_entre_envios_por_limite_de_resend(app, monkeypatch):
    with app.app_context():
        import seguimientos
        pausas = []
        monkeypatch.setattr(seguimientos, "_pausa", lambda: pausas.append(1))
        for n in ("Uno", "Dos", "Tres"):
            v, _ = _con_cuenta(n)
            _lead(v, n, HOY)
        assert seguimientos.enviar_diarios(hoy=HOY, enviar=_Envios()) == 3
        assert len(pausas) >= 2
