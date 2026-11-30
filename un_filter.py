# un_filter.py
"""
Filtro global por Unidad de Negocio (UN). FEAT-2026-06-29.

Centraliza la lógica de filtrado por UN para que cada endpoint la aplique
de forma consistente.

UN canónicas (5):
  - Aromatex      (agrupa Aromatex Home)
  - Pestex
  - Weldex
  - Nexo
  - Café Origen   (FEAT-2026-10-16)

Decisiones aprobadas por Diego (2026-06-29):
  - Aromatex Home cae dentro del filtro Aromatex.
  - Leads sin marca_interes son SIEMPRE visibles aunque haya filtro
    activo, para forzar al equipo a clasificarlos (UI los marca con
    badge rojo "Sin UN — clasificar").
  - CS Accounts con unidades_contratadas multi-UN (ej. "AROMATEX,PESTEX")
    aparecen en cualquier filtro que las contenga.
  - Usuarios cuya especialidad_marca contiene la UN buscada (incluido
    el caso Aromatex Home → Aromatex).
"""
from sqlalchemy import or_, func

UN_CANONICAS = ("Aromatex", "Pestex", "Weldex", "Nexo", "Café Origen")

# FEAT-2026-11-02: unidades que se OFRECEN en pantalla. Nexo ya no se
# ofrece, pero sigue siendo canónica: un lead que ya la tiene tiene que
# seguir filtrándose y no perderla al editarse.
UN_SELECCIONABLES = ("Aromatex", "Pestex", "Weldex", "Café Origen")

# Aliases que mapean a cada UN canónica (case-insensitive).
# Si un valor matchea cualquiera de estos aliases, se considera de esa UN.
_UN_ALIASES = {
    "Aromatex": ("aromatex", "aromatex home", "aromatex_home", "aromatexhome"),
    "Pestex":   ("pestex",),
    "Weldex":   ("weldex",),
    "Nexo":     ("nexo",),
    "Café Origen": ("café origen", "cafe origen", "cafeorigen", "cafe_origen"),
}


def normalizar_un(value):
    """Dado un string de marca/UN, retorna la UN canónica o None.
    Ej.: 'Aromatex Home' → 'Aromatex'; 'PESTEX' → 'Pestex'."""
    if not value:
        return None
    v = str(value).strip().lower()
    for canon, aliases in _UN_ALIASES.items():
        if v in aliases:
            return canon
    return None


def es_un_valida(un):
    """True si la UN pasada es una de las canónicas (case-insensitive).

    FIX-2026-10-16: antes comparaba un.capitalize(), que convierte
    "Café Origen" en "Café origen" y la daba por inválida."""
    return normalizar_un(un) is not None


def filtrar_leads_por_un(query, lead_model, un, propios_de=None):
    """Aplica filtro de UN a un query de Lead.

    Política: leads con marca_interes vacío/NULL siguen visibles
    (para forzar clasificación). Solo se OCULTAN los leads con
    marca_interes seteada que NO corresponde a la UN buscada.

    FEAT-2026-08-25: un lead puede tener varias unidades en juego
    (marcas_interes). Basta con que UNA de ellas caiga en la UN buscada
    para que aparezca: un lead de Aromatex+Pestex se ve en las dos vistas.

    FIX-2026-11-30: propios_de (usuario_id) hace que los leads asignados a
    esa persona se vean aunque sean de otra unidad. Un Super Admin Aromatex
    daba de alta un lead de Pestex y dejaba de verlo, aunque fuera suyo.
    """
    if not un or not es_un_valida(un):
        return query
    canon = normalizar_un(un)
    aliases = _UN_ALIASES[canon]
    # marcas_interes se guarda YA normalizado a UN canónicas (ver
    # normalizar_marcas), así que aquí basta una comparación exacta. Nada de
    # adivinar mayúsculas.
    condiciones = [
        lead_model.marca_interes.is_(None),
        lead_model.marca_interes == "",
        func.lower(lead_model.marca_interes).in_(aliases),
        lead_model.marcas_interes.any(canon),
    ]
    if propios_de:
        condiciones.append(lead_model.usuario_asignado_id == propios_de)
    return query.filter(or_(*condiciones))


def normalizar_marcas(valores):
    """Lista de marcas capturadas → UN canónicas, sin repetidos y en orden.

    'Aromatex Home' entra como 'Aromatex', igual que en el resto del filtro.
    Lo que no corresponde a ninguna UN conocida se descarta: guardar basura
    en el array rompería el filtro para ese lead.
    """
    out = []
    for v in (valores or []):
        canon = normalizar_un(v)
        if canon and canon not in out:
            out.append(canon)
    return out


def cambio_de_marcas(dueña, actuales, nuevas):
    """(lista_final, agregadas, quitadas) al editar las unidades en juego.

    FEAT-2026-11-02: lo usan leads y oportunidades. La unidad dueña siempre
    queda dentro: si se saca, el trato desaparecería de su propia vista del
    pipe. Saber qué se agregó y qué se quitó es lo que permite bloquear
    cambios en tratos cerrados y que un vendedor quite unidades.
    """
    lista = normalizar_marcas(nuevas)
    canon_dueña = normalizar_un(dueña)
    if canon_dueña and canon_dueña not in lista:
        lista.insert(0, canon_dueña)
    antes = normalizar_marcas(list(actuales or []) + ([dueña] if dueña else []))
    agregadas = [m for m in lista if m not in antes]
    quitadas = [m for m in antes if m not in lista]
    return lista, agregadas, quitadas


def bloqueo_cambio_de_marcas(cerrado, quitadas, puede_quitar):
    """(mensaje, status HTTP) si el cambio de unidades no procede, o None.

    - Trato cerrado: la comisión ya se calculó con esas unidades. Cambiarlas
      después movería la tasa de una venta pendiente de monto, que se
      recalcula al llegar la factura.
    - Quitar una unidad solo lo hace un gerente: quitar Pestex, por ejemplo,
      es saltarse el respaldo que Pestex exige al cerrar.
    """
    if cerrado:
        return ("Las unidades de un trato cerrado ya no se cambian: la "
                "comisión se calculó con ellas.", 409)
    if quitadas and not puede_quitar:
        return ("Solo un gerente puede quitar una unidad de negocio "
                f"({', '.join(quitadas)}).", 403)
    return None


def filtrar_cs_accounts_por_un(query, account_model, un):
    """Aplica filtro de UN a CSAccount.

    CS Accounts tienen unidades_contratadas como string (ej.
    'AROMATEX,PESTEX'). Filtramos por substring de la UN canónica
    (case-insensitive). Cuentas sin unidades_contratadas se ocultan
    cuando hay filtro (a diferencia de leads — en CS no esperamos
    cuentas sin UN seteada).
    """
    if not un or not es_un_valida(un):
        return query
    canon = normalizar_un(un)
    aliases = _UN_ALIASES[canon]
    # OR de LIKEs: marca_interes ilike '%aromatex%' OR '%aromatex home%' etc.
    ors = [func.lower(account_model.unidades_contratadas).like(f"%{a}%") for a in aliases]
    return query.filter(or_(*ors))


def usuario_pertenece_a_un(especialidad_marca_list, un):
    """True si el usuario tiene la UN buscada (o un alias) en su
    especialidad_marca. especialidad_marca es lista JSONB.
    Si la lista está vacía, no pertenece a ninguna UN específica."""
    if not un or not es_un_valida(un):
        return True  # sin filtro → todos pasan
    if not especialidad_marca_list:
        return False
    canon = normalizar_un(un)
    aliases = _UN_ALIASES[canon]
    for marca in especialidad_marca_list:
        if normalizar_un(marca) == canon:
            return True
        if str(marca or "").strip().lower() in aliases:
            return True
    return False


def filtrar_usuarios_por_un(query, usuario_model, un):
    """Filtra Usuario.query por especialidad_marca que contenga la UN.
    Como especialidad_marca es JSONB ARRAY, hacemos un OR de LIKEs
    sobre la representación texto para no requerir extensión jsonb_path."""
    if not un or not es_un_valida(un):
        return query
    aliases = _UN_ALIASES[normalizar_un(un)]
    # Cast JSONB → text y LIKE (Postgres permite jsonb::text directamente)
    ors = [
        func.lower(func.cast(usuario_model.especialidad_marca, db_text_type()))
        .like(f"%{a}%") for a in aliases
    ]
    return query.filter(or_(*ors))


def db_text_type():
    """Helper para evitar import circular con extensions."""
    from sqlalchemy import Text
    return Text


def default_un_para_usuario(especialidad_marca_list, rol=None):
    """Default del filtro UN al iniciar sesión, por rol + especialidad.

    - Super Admin / KAM → 'Todas' (None)
    - Vendedor con 1 sola UN canónica en su especialidad → esa UN
    - Vendedor multi-UN → 'Todas' (None)
    - Vendedor sin especialidad → 'Todas' (None)
    """
    if rol and rol.lower().replace(" ", "_") in ("super_admin", "kam"):
        return None
    if not especialidad_marca_list:
        return None
    uns_canon = set()
    for m in especialidad_marca_list:
        c = normalizar_un(m)
        if c:
            uns_canon.add(c)
    if len(uns_canon) == 1:
        return uns_canon.pop()
    return None
