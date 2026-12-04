"""El chat del CRM se puede apagar con CHAT_AI_ACTIVO (FIX-2026-12-04).

La cuenta de Anthropic se quedó sin saldo y el chat mostraba un error 400 a
todos. Apagado: no aparece el botón y el endpoint responde un aviso claro.
"""
import uuid


def _cliente(app):
    c = app.test_client()
    with c.session_transaction() as s:
        s["user_id"] = str(uuid.uuid4())
        s["user_rol"] = "super_admin"
    return c


def test_chat_apagado_no_aparece_y_avisa(app):
    with app.app_context():
        app.config["CHAT_AI_ACTIVO"] = False
        c = _cliente(app)
        assert 'id="ai-fab"' not in c.get("/").get_data(as_text=True)
        r = c.post("/api/chat-ai/message", json={"message": "hola"})
        assert r.status_code == 503
        assert r.get_json()["error"] == "El asistente de IA está pausado por ahora."


def test_chat_encendido_aparece(app):
    with app.app_context():
        app.config["CHAT_AI_ACTIVO"] = True
        try:
            assert 'id="ai-fab"' in _cliente(app).get("/").get_data(as_text=True)
        finally:
            app.config["CHAT_AI_ACTIVO"] = False


def test_por_omision_lee_la_variable(monkeypatch):
    from avantex_crm import _chat_ai_activo
    monkeypatch.delenv("CHAT_AI_ACTIVO", raising=False)
    assert _chat_ai_activo() is False
    monkeypatch.setenv("CHAT_AI_ACTIVO", "1")
    assert _chat_ai_activo() is True
