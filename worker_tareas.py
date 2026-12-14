# worker_tareas.py
"""Proceso aparte para las tareas periódicas.  FEAT-2026-12-09

Hasta ahora el APScheduler vivía dentro del único worker de gunicorn: el
chat en vivo, los webhooks de Meta y WhatsApp, la interfaz y ~15 tareas
(Savio, Zoho, Gmail, Meta, respaldos…) competían por el mismo proceso. Una
sincronización lenta frenaba la pantalla, y si el proceso caía, caía todo.

Este archivo corre las mismas tareas, del mismo registro (tareas.py), en
otro proceso:

    python worker_tareas.py

En Render es un Background Worker. El servicio web, entonces, lleva
SCHEDULER_EN_PROCESO=0 para no correr cada tarea dos veces.

Los avisos en vivo que emiten las tareas llegan al navegador solo si web y
worker comparten SOCKETIO_MESSAGE_QUEUE (Redis). Sin ella las tareas corren
igual; lo único que se pierde es la notificación instantánea de un lead
nuevo de Meta o LinkedIn, que aparece al recargar.
"""
import logging
import os
import time

# En el web los INFO se pierden entre el ruido; aquí son el registro de qué
# corrió y qué devolvió cada tarea, que es para lo que existe este proceso.
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

# Este proceso existe para correr el scheduler: se fuerza aunque el entorno
# compartido con el web diga lo contrario.
os.environ["SCHEDULER_EN_PROCESO"] = "1"

from avantex_crm import create_app  # noqa: E402  (después de fijar el entorno)


def main():
    app = create_app()   # arma y arranca el scheduler (avantex_crm._start_scheduler)
    app.logger.info("worker_tareas: scheduler corriendo en proceso propio")
    if not os.getenv("SOCKETIO_MESSAGE_QUEUE"):
        app.logger.warning("worker_tareas: sin SOCKETIO_MESSAGE_QUEUE, los avisos "
                           "en vivo de las tareas no llegan al navegador")
    while True:          # el scheduler corre en segundo plano; esto lo mantiene vivo
        time.sleep(3600)


if __name__ == "__main__":
    main()
