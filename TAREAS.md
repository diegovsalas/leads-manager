# Tareas programadas

Las tareas periódicas del CRM se pueden correr de tres formas. **Solo una
a la vez** — con dos activas, cada tarea correría duplicada: dos
sincronizaciones de Savio, dos tandas de correos.

| Modo | Quién dispara | Web lleva |
|---|---|---|
| **Worker propio** (recomendado) | `worker_tareas.py`, un Background Worker de Render | `SCHEDULER_EN_PROCESO=0` |
| Scheduler interno | el mismo proceso web | `SCHEDULER_EN_PROCESO=1` (o sin la variable) |
| Programador externo | un cron externo, por HTTP | `SCHEDULER_EN_PROCESO=0` |

Las dos leen la misma lista, el diccionario `TAREAS` de `tareas.py`. Ahí está
qué hace cada tarea, cada cuánto, qué variables de entorno necesita y si está
pausada. Cambiar de modo cambia **quién dispara** las tareas, no cuáles: si
una está pausada o le falta su configuración, lo está en los dos modos.

## Worker propio (FEAT-2026-12-09)

El mismo APScheduler, con el mismo registro, pero en su propio proceso:

    python worker_tareas.py

En el scheduler interno, la interfaz, el chat en vivo, los webhooks y ~15
tareas compiten por el único worker web. Una sincronización lenta de Savio
o Zoho frena la pantalla, y si el proceso cae, cae todo. Con el worker
aparte, una tarea atorada no toca al web y viceversa.

### Avisos en vivo

Meta, LinkedIn y la cadencia avisan al navegador por Socket.IO ("nuevo
lead", "cambió de etapa"). Desde otro proceso esos avisos solo llegan si
web y worker comparten una cola de Redis en `SOCKETIO_MESSAGE_QUEUE`. Sin
ella las tareas corren igual; lo que se pierde es la notificación
instantánea: el lead aparece al recargar.

### Cómo activarlo en Render

`render.yaml` ya describe los tres servicios: el worker
(`crm-avantex-tareas`, plan Starter), la cola (`crm-avantex-socketio`, Key
Value gratuito) y el ajuste del web. Si el servicio no se administra con el
Blueprint, se crean igual a mano en el panel, en este orden:

1. **Grupo de variables.** Environment Groups → New: `crm-avantex-comun`.
   Copia ahí las variables del servicio web (base, Meta, Savio, Zoho, Gmail,
   Resend, Supabase, `SECRET_KEY`, `META_VERIFY_TOKEN`…). El worker las
   necesita todas: cada tarea usa las de su integración. Después liga el
   grupo también al web y borra del web las copias, para que cada secreto
   viva en un solo lugar.
2. **Key Value** `crm-avantex-socketio`, plan Free, **en la misma región
   que el web**, sin acceso externo.
3. **Background Worker** `crm-avantex-tareas`: mismo repo y rama, runtime
   Python, build `pip install -r requirements.txt`, start
   `python worker_tareas.py`, plan Starter. Liga el grupo
   `crm-avantex-comun` y agrega `SOCKETIO_MESSAGE_QUEUE` = la *Internal
   URL* del Key Value.
4. **En el web**, en el mismo momento: `SCHEDULER_EN_PROCESO=0` y la misma
   `SOCKETIO_MESSAGE_QUEUE`. Guarda; el web se reinicia sin scheduler.

Para comprobarlo, el log del worker debe decir:

    Scheduler interno: N jobs — meta-leads, gmail-poll, …
    worker_tareas: scheduler corriendo en proceso propio

y el del web: `Scheduler interno APAGADO`. Si el worker avisa
`sin SOCKETIO_MESSAGE_QUEUE`, falta la cola en el worker.

**Para volver atrás:** suspende el worker y quita
`SCHEDULER_EN_PROCESO` del web (o ponla en 1).

## Scheduler interno

Era el modo hasta diciembre de 2026. Un APScheduler dentro del proceso web
dispara todo.

Funciona mientras el servicio esté siempre despierto, y es la razón por la
que corre con `-w 1`: dos workers duplicarían cada tarea.

## Modo plan gratuito: programador externo

En el plan gratuito de Render el servicio **se apaga tras 15 minutos sin
tráfico**. Un proceso dormido no consulta Meta, no sincroniza Savio y no
respalda nada — sin error, simplemente no ocurre.

### Cómo cambiar

1. En Render, agrega dos variables de entorno:

       SCHEDULER_EN_PROCESO = 0
       TAREAS_SECRET        = <una cadena larga y aleatoria>

2. Reinicia el servicio. En el log debe aparecer:

       Scheduler interno APAGADO — las tareas las dispara un programador externo

3. Da de alta los llamados en un programador externo gratuito
   (cron-job.org, EasyCron, GitHub Actions...). Cada uno es un GET a:

       https://TU-DOMINIO/tareas/<nombre>?secret=<TAREAS_SECRET>

### Qué programar

| Tarea | Cadencia | Qué hace |
|---|---|---|
| `meta-leads` | cada 5 min | Trae los leads nuevos de Meta Lead Ads |
| `linkedin-leads` | cada 5 min | Trae los leads nuevos de LinkedIn |
| `gmail-poll` | cada 5 min | Lee los correos nuevos de los vendedores |
| `cadencia` | — | **Pausada**, ver abajo. No la programes |
| `savio-horario` | cada hora | Facturas y pagos de Savio |
| `kam-respuestas` | cada hora | Respuestas de clientes a los KAM |
| `savio-6h` | cada 6 horas | Suscripciones, clientes y MRR |
| `notificaciones` | 9:00 CST | Correo diario a cada vendedor |
| `seguimientos-diarios` | L-V 7:30 CST | Seguimientos de hoy, vencidos y sin próximo paso de cada vendedor |
| `seguimientos-semanal` | lunes 8:00 CST | Resumen de seguimientos por unidad para gerencia (Café Origen: `RESUMEN_CAFE_ORIGEN_CORREOS`) |
| `backup` | 3:00 CST | Respaldo de la base |
| `gmail-purge` | 4:00 CST | Borra correos viejos |
| `zoho-citas` | 4:30 CST | Citas de Zoho Analytics |
| `sdr-engine` | diaria | Lote diario del SDR directivo, todas las unidades |
| `savio-reconcilia` | semanal | Barrido completo, por si el incremental saltó algo |

Las horas son de México (UTC−6). La mayoría de programadores piden UTC:
súmale 6 horas.

En el modo interno, `sdr-engine` corre una vez por unidad, a la hora que cada
una tiene en `sdr_dir_engine_config`. Por HTTP es una sola llamada que las
recorre todas, así que basta programarla una vez al día.

### Tareas pausadas

`cadencia` avanza las etapas de los leads sin respuesta y, al cuarto contacto,
los cierra como perdidos. Está **pausada a propósito** hasta que estén listos
los mappings `campaign→marca/zona`.

La pausa vive en el registro, así que vale para los dos modos: el endpoint
responde `omitida` y no ejecuta nada. Si la programas de todos modos, no pasa
nada — es una llamada sin efecto.

Para probarla a mano antes de reactivarla, agrégale `&forzar=1`. Eso salta la
pausa, pero nunca la falta de configuración: sin sus variables, una tarea se
omite igual. Reactivarla de verdad es poner `activa=True` en `tareas.py`.

Para ver el estado sin ejecutar nada:

    GET https://TU-DOMINIO/tareas/?secret=<TAREAS_SECRET>

### Efecto secundario útil

Las llamadas de cada 5 minutos **mantienen el servicio despierto**, así que
en la práctica casi nunca duerme. Eso también protege los webhooks.

## Lo que el plan gratuito NO resuelve

**Los webhooks siguen expuestos.** Meta, WhatsApp y Baileys mandan avisos a
`/webhook/...`. Si llegan con el servicio dormido, el primero espera el
arranque y el emisor corta antes. Meta reintenta un par de veces y descarta.

Las tareas de 5 minutos reducen mucho el riesgo, pero no lo eliminan: una
madrugada tranquila puede dejar una ventana.

**512 MB de RAM.** Esta aplicación carga gevent, SQLAlchemy con 65 modelos,
Socket.IO y una docena de integraciones. Puede quedar justo.

**Socket.IO.** El chat en tiempo real necesita conexión persistente. Cada
apagado la corta.

## Respuestas del endpoint

- `200 {"ok": true, ...}` — corrió bien
- `200 {"omitida": true}` — no corrió, y no es error. El campo `motivo` dice
  si fue por una pausa deliberada o porque falta alguna variable de entorno
- `403` — secreto ausente o inválido
- `404` — no existe esa tarea
- `500` — la tarea falló. **A propósito**: así el programador externo lo
  detecta y avisa. Una tarea que falla en silencio es justo el problema que
  esto viene a resolver.
