"""Unidad de negocio de un lead de Meta Lead Ads (FIX-2026-12-04).

Meta no manda el ID de campaña, así que la unidad se decide así:
  1. la pregunta `marca_interes` / `brand` del formulario,
  2. la campaña registrada (meta_campaigns; casi nunca aplica),
  3. el formulario registrado (meta_formularios),
  4. palabras clave en preguntas y respuestas (decisión de Diego):
     "aroma" (aromatizar, aromatización...) o "negocio" → Aromatex.

Un formulario registrado manda sobre las palabras clave: si una campaña de
otra unidad pregunta por el "negocio", se registra su formulario y listo.
"""
import unicodedata

PALABRAS = (("aroma", "Aromatex"), ("negocio", "Aromatex"))


def _plano(texto):
    t = unicodedata.normalize("NFD", str(texto or "").lower())
    return "".join(c for c in t if unicodedata.category(c) != "Mn")


def unidad_por_palabras(campos: dict):
    """Unidad según palabras clave en las preguntas y respuestas, o None."""
    texto = " ".join(_plano(k) + " " + _plano(v) for k, v in (campos or {}).items())
    for palabra, unidad in PALABRAS:
        if palabra in texto:
            return unidad
    return None


def unidad_de_formulario(form_id):
    if not form_id:
        return None
    from extensions import db
    from models import MetaFormulario
    fila = db.session.get(MetaFormulario, str(form_id))
    return fila.marca if fila else None


def detectar(marca_actual, form_id, campos) -> str:
    """La unidad final: la que ya traía (pregunta o campaña) o la deducida."""
    if (marca_actual or "").strip():
        return marca_actual
    return unidad_de_formulario(form_id) or unidad_por_palabras(campos) or ""
