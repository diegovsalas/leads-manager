"""Conexiones de Google Ads para recibir leads del formulario del anuncio.

FEAT-2026-12-14. Un admin conecta una campaña: el CRM genera una clave que se
muestra completa UNA vez, junto con la URL del webhook, para pegarlas en
Google Ads (formulario del anuncio → Integración de webhook).
"""
import os

from flask import Blueprint, jsonify, request

from actividad import log_actividad
from blueprints.auth import guardia_admin
from extensions import db
from models import GoogleAdsConexion
import google_ads_leads as G

google_ads_bp = Blueprint("google_ads", __name__)
google_ads_bp.before_request(guardia_admin)


def _url_webhook():
    base = os.getenv("DOMAIN", "https://leads-manager-avantex.onrender.com").rstrip("/")
    return f"{base}/webhook/google-ads"


def _marca_valida(valor):
    from un_filter import normalizar_un
    m = normalizar_un(valor)
    return m if m and m != "Nexo" else None


@google_ads_bp.route("/conexiones", methods=["GET"])
def listar():
    filas = GoogleAdsConexion.query.order_by(GoogleAdsConexion.fecha_creacion.desc()).all()
    return jsonify({"url": _url_webhook(), "conexiones": [c.to_dict() for c in filas]})


@google_ads_bp.route("/conexiones", methods=["POST"])
def conectar():
    data = request.get_json() or {}
    nombre = (data.get("nombre") or "").strip()[:200]
    marca = _marca_valida(data.get("marca"))
    if not nombre or not marca:
        return jsonify({"error": "Falta el nombre o la unidad no es válida"}), 400
    clave = G.nueva_clave()
    con = GoogleAdsConexion(nombre=nombre, marca=marca,
                            clave_hash=G.hash_clave(clave), clave_fin=clave[-6:])
    db.session.add(con)
    db.session.commit()
    log_actividad("crear", "google_ads", con.id, f"Conexión Google Ads «{nombre}» ({marca})")
    return jsonify({**con.to_dict(), "clave": clave, "url": _url_webhook()}), 201


@google_ads_bp.route("/conexiones/<uuid:con_id>/regenerar", methods=["POST"])
def regenerar(con_id):
    con = db.session.get(GoogleAdsConexion, con_id)
    if not con:
        return jsonify({"error": "No existe"}), 404
    clave = G.nueva_clave()
    con.clave_hash, con.clave_fin = G.hash_clave(clave), clave[-6:]
    db.session.commit()
    log_actividad("editar", "google_ads", con.id, f"Nueva clave para «{con.nombre}»")
    return jsonify({**con.to_dict(), "clave": clave, "url": _url_webhook()})


@google_ads_bp.route("/conexiones/<uuid:con_id>", methods=["PATCH"])
def editar(con_id):
    con = db.session.get(GoogleAdsConexion, con_id)
    if not con:
        return jsonify({"error": "No existe"}), 404
    data = request.get_json() or {}
    if "activa" in data:
        con.activa = bool(data["activa"])
    if "marca" in data:
        marca = _marca_valida(data["marca"])
        if not marca:
            return jsonify({"error": "Unidad inválida"}), 400
        con.marca = marca
    db.session.commit()
    log_actividad("editar", "google_ads", con.id,
                  f"Conexión «{con.nombre}»: {'activa' if con.activa else 'desactivada'}, {con.marca}")
    return jsonify(con.to_dict())
