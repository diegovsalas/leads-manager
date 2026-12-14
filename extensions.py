# extensions.py
# Instancias compartidas para evitar importaciones circulares

from flask_sqlalchemy import SQLAlchemy
from flask_socketio import SocketIO
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address

db = SQLAlchemy()
socketio = SocketIO()
# Almacenamiento en memoria: suficiente para el único worker gevent actual
# (gunicorn -w 1). Si se escala a más workers, cambiar a un storage_uri con Redis.


def ip_cliente():
    """IP del visitante para los límites contra spam (FIX-2026-12-14).

    En Render la app está detrás de un proxy: remote_addr es la IP del proxy
    y todos los visitantes contaban como uno solo (el límite de 10/hora del
    formulario web era para todo el sitio). Render agrega la IP real al final
    de X-Forwarded-For; se toma la ÚLTIMA porque la primera la puede inventar
    el propio cliente para saltarse el límite.
    """
    from flask import request
    xff = request.headers.get("X-Forwarded-For", "")
    partes = [x.strip() for x in xff.split(",") if x.strip()]
    return partes[-1] if partes else get_remote_address()


limiter = Limiter(key_func=ip_cliente)
