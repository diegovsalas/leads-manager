"""Fechas del seguimiento de leads (FEAT-2026-12-04).

El negocio vive en hora de México: "hoy", "vencido" y la fecha que elige un
vendedor se calculan en esa zona. Una fecha de próximo contacto se guarda
como las 09:00 de ese día en México (en UTC en la base).
"""
from datetime import date, datetime, time, timezone
from zoneinfo import ZoneInfo

ZONA = ZoneInfo("America/Mexico_City")
HORA_PROXIMO = time(9, 0)


def hoy_mx(ahora: datetime | None = None) -> date:
    """La fecha de hoy en México."""
    ahora = ahora or datetime.now(timezone.utc)
    return ahora.astimezone(ZONA).date()


def fecha_mx(dt: datetime) -> date:
    """La fecha (en México) de un datetime guardado."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(ZONA).date()


def parse_fecha_proximo(valor) -> datetime:
    """'YYYY-MM-DD' → datetime UTC a las 09:00 de México.

    Lanza ValueError("Fecha inválida") o ValueError("La fecha no puede ser pasada").
    """
    try:
        dia = date.fromisoformat(str(valor).strip()) if valor else None
    except ValueError:
        dia = None
    if dia is None:
        raise ValueError("Fecha inválida")
    if dia < hoy_mx():
        raise ValueError("La fecha no puede ser pasada")
    return datetime.combine(dia, HORA_PROXIMO, tzinfo=ZONA).astimezone(timezone.utc)
