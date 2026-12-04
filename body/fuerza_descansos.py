"""The desk, 2 Dec, relaying Carlos about his strength session that afternoon: "He asked for the
rest intervals and a comparison with his other leg days." (BODY-FUERZA-DESCANSOS-1). Pure reads
over a connection and a person id, no web imports, no t() -- the same split body/entreno_sesion.py
and body/esfuerzo_sesion.py already use; body/rutas/entreno_sesion.py formats and renders.

BODY-PARTIDO-1 ruling 6 stays untouched: strength sessions keep esfuerzo_sesion's heart-rate effort
card OFF (ruling 0 below). This module adds the strength view's OWN figures instead -- the rest
slots already stored in `workout_set` (set_type 'rest'), and entreno_sesion.curva's own per-rest
heart-rate drop (`caidas`), read here, never recomputed with a second formula.

ORCH-CARLOS-DELEGATES-TIER-1-1 ruling 1: the zone comparison pools the person's own EARLIER
strength sessions that share a BODY ZONE (anatomia.grupos_de_categorias) with this one's dominant
zone -- never a population norm, never advice, an estimate against the person's own history
(docs/DESIGN.md rules 4, 5, 12).

BODY-FUERZA-DESCANSOS-2 ruling 1: a session that stores no 'rest' rows at all (the watch recorded
only active sets, or a person logs one by hand) still has real rests -- the gaps `entreno_sesion.
series_de_sets` already computes between consecutive active sets, the SAME gaps the set list's own
"Rest: ..." line already prints (body/rutas/entreno_sesion.py's `_series_ctx`). Measured: on a
session WITH stored rest rows, those rows' own `duration_s` equals that gap exactly, by
construction (a rest row's own start is the preceding active set's end, and the next active set's
start is the rest's own start plus its duration) -- so a stored row is never a SECOND number next
to the gap, only the same one, read directly. Each rest now carries `origen`: "registrado" when
read from a stored row, "calculado" when derived from the gap because the session stores none."""
from __future__ import annotations

import statistics

from . import anatomia, db, entreno_sesion

TIPO_FUERZA = "strength_training"

VERSION = "descansos-v1"
MODELO = {
    "version": VERSION,
    # Three-way comparison bands (ruling 1's own "mas"/"igual"/"menos"): within the band is "as
    # usual", outside it is "more"/"less" (or, for the recovery drop, "faster"/"slower").
    "banda_descanso_s": 15,       # seconds, on the median rest
    "banda_ratio": 0.1,           # on the work:rest ratio
    "banda_caida_ppm": 3,         # bpm, on the median recovery drop
    "banda_volumen_pct": 10,      # percentage points, on the volume's own % difference
}

# Ruling 1: the SAME pool entreno_sesion.sesiones_anteriores already selects, and its own
# HISTORIAL_N/HISTORIAL_MIN -- read here rather than redefined, so one number still governs both
# (the same precedent body/esfuerzo_sesion.py already set).
HISTORIAL_N = entreno_sesion.HISTORIAL_N
HISTORIAL_MIN = entreno_sesion.HISTORIAL_MIN

_FIGURAS_COMPARABLES = ("descanso_mediana_s", "ratio_trabajo_descanso", "caida_mediana_ppm", "volumen_kg")

_SIN_COMPARACION = {
    "zona_comparada": None, "n_sesiones": 0,
    **{k: {"habitual": None, "n": 0, "codigo": None} for k in _FIGURAS_COMPARABLES},
}


def _descansos_de(sets: list[dict], curva_ctx: dict | None) -> list[dict]:
    """Ruling 1: one entry per rest slot actually stored (`set_type` 'rest') -- a slot the person
    excluded or corrected into a set is not a rest (`db.exercise_sets` already reads a corrected
    slot's own `set_type` as 'active', BODY-SERIES-ORDEN-1 ruling 1; `excluded_by_person` is
    checked here). `caida_ppm` is READ from `curva_ctx["caidas"]` -- entreno_sesion.curva's own
    per-rest heart-rate drop, keyed by the set_order of the active set right before it, the SAME
    key `series_de_sets`'s own `rest_after_s` pairing uses -- never recomputed with a second
    formula. `tras_ejercicio` tracks every 'active'-typed row in order (series_de_sets's own
    inclusion, excluded or not) so the key always matches the one curva_ctx was built from.
    BODY-FUERZA-DESCANSOS-2 ruling 1: `origen` is always "registrado" here -- this is the stored-
    row path, read only when the session has at least one such row (`_figuras_de_sets` below
    decides that, never this function)."""
    caidas = curva_ctx["caidas"] if curva_ctx is not None else {}
    out = []
    ultimo_activo = None
    for s in sets:
        if s["set_type"] == "active":
            ultimo_activo = s
        elif s["set_type"] == "rest" and not s["excluded_by_person"]:
            out.append({
                "orden": s["set_order"],
                "tras_ejercicio": ultimo_activo["exercise"] if ultimo_activo else None,
                "duracion_s": s["duration_s"],
                "caida_ppm": caidas.get(ultimo_activo["set_order"]) if ultimo_activo else None,
                "origen": "registrado",
            })
    return out


def _descansos_calculados_de(activos: list[dict], curva_ctx: dict | None) -> list[dict]:
    """BODY-FUERZA-DESCANSOS-2 ruling 1: the fallback path, read only when a session stores NO
    non-excluded rest row at all -- one entry per gap `entreno_sesion.series_de_sets` already
    computed between an active set and the next one (`rest_after_s`, non-None), over its FULL
    output (`activos`: every 'active'-typed row, excluded or not -- the same list the set view's
    own "Rest: ..." line is printed from, body/rutas/entreno_sesion.py's `_series_ctx`), so the
    block can never disagree with the list above it, excluded sets included. `caida_ppm` reads
    the SAME `curva_ctx["caidas"]` key `rest_after_s`'s own pairing uses -- never a second
    formula, same as the registered path above."""
    caidas = curva_ctx["caidas"] if curva_ctx is not None else {}
    out = []
    for s in activos:
        if s["rest_after_s"] is None:
            continue
        out.append({
            "orden": s["set_order"],
            "tras_ejercicio": s["exercise"],
            "duracion_s": s["rest_after_s"],
            "caida_ppm": caidas.get(s["set_order"]),
            "origen": "calculado",
        })
    return out


def _descansos_lista(sets: list[dict], activos: list[dict], curva_ctx: dict | None) -> list[dict]:
    """BODY-FUERZA-DESCANSOS-2 ruling 1: the ONE rest list every caller reads -- the stored rows
    when the session has at least one non-excluded one (`_descansos_de`, ruling 1 of -1 stands),
    the gap-derived fallback otherwise (`_descansos_calculados_de`), NEVER a mix of the two within
    one session. `activos` is `entreno_sesion.series_de_sets(sets)`'s own output, passed in rather
    than recomputed, since every caller already has it."""
    registrados = _descansos_de(sets, curva_ctx)
    if registrados:
        return registrados
    return _descansos_calculados_de(activos, curva_ctx)


def _figuras_de_sets(sets: list[dict], curva_ctx: dict | None) -> dict:
    """Ruling 1's four comparable figures plus the rest list and the session's own zone groups,
    for ANY one strength session's already-fetched `db.exercise_sets` rows and curva() context --
    shared by the current session (`resumen`) and every pool candidate (its own comparison), so
    the formula lives in exactly one place."""
    activos = entreno_sesion.series_de_sets(sets)
    activos_reales = [s for s in activos if not s["excluded_by_person"]]
    descansos_list = _descansos_lista(sets, activos, curva_ctx)

    duraciones_descanso = [d["duracion_s"] for d in descansos_list if d["duracion_s"] is not None]
    duraciones_activas = [s["duration_s"] for s in activos_reales if s["duration_s"] is not None]
    productos = [s["reps"] * s["weight_value"] for s in activos_reales
                 if s["reps"] is not None and s["weight_value"] is not None]
    caidas_validas = [d["caida_ppm"] for d in descansos_list if d["caida_ppm"] is not None]

    trabajo_s = sum(duraciones_activas) if duraciones_activas else None
    descanso_total_s = sum(duraciones_descanso) if duraciones_descanso else None
    # BODY-FUERZA-DESCANSOS-2 ruling 1: one `origen` for the whole list (never mixed within a
    # session, `_descansos_lista` above) -- None only when the list itself is empty (no rest at
    # all, registered or calculated), the one case `n_descansos == 0` still means "no rest".
    origen = descansos_list[0]["origen"] if descansos_list else None
    return {
        "descansos": descansos_list,
        "origen": origen,
        "n_descansos": len(descansos_list),
        "descanso_mediana_s": statistics.median(duraciones_descanso) if duraciones_descanso else None,
        "trabajo_s": trabajo_s,
        "descanso_total_s": descanso_total_s,
        "ratio_trabajo_descanso": (trabajo_s / descanso_total_s)
            if trabajo_s is not None and descanso_total_s else None,
        "caida_mediana_ppm": statistics.median(caidas_validas) if caidas_validas else None,
        "volumen_kg": sum(productos) if productos else None,
        "zonas": anatomia.grupos_ordenados(anatomia.grupos_de_categorias(
            s["category"] for s in activos_reales if s["category"])),
        "_activos_reales": activos_reales,
    }


def _motivo_sin_descansos(activos_reales: list[dict], n_descansos: int) -> str | None:
    """ORCH-CARLOS-DELEGATES-TIER-1-1 ruling 1: why a session shows no rests at all, rather than
    the one "no recorded rest intervals" line standing in for two different causes -- "sin_tiempos"
    when NOT ONE active (non-excluded) set carries the watch's own `start_local` (spoken sets
    stored with no timing at all, the real 2 Dec surface this ruling answers), "sin_pausas" when at
    least one does but neither a stored rest row nor a positive gap exists, None once any rest is
    actually found (`n_descansos > 0`). Partial timing (some sets timed, some not) still reads
    "sin_pausas" here -- the same honest "measures what it can" rule ruling 1 states, never a third
    code for a case that is really just "sin_pausas" with incomplete coverage."""
    if n_descansos > 0:
        return None
    return "sin_tiempos" if not any(s["start_local"] for s in activos_reales) else "sin_pausas"


def _grupo_dominante(activos_reales: list[dict]) -> str | None:
    """Ruling 1: the zone group with the most active sets of this session (ties broken by
    anatomia.grupos_ordenados' own front-then-back order) -- None when no active set carries a
    categoria that maps to any zone group at all."""
    conteo: dict[str, int] = {}
    for s in activos_reales:
        if not s["category"]:
            continue
        for g in anatomia.grupos_de_categorias([s["category"]]):
            conteo[g] = conteo.get(g, 0) + 1
    if not conteo:
        return None
    maximo = max(conteo.values())
    ordenados = anatomia.grupos_ordenados([g for g, n in conteo.items() if n == maximo])
    return ordenados[0] if ordenados else None


def _codigo(figura: str, valor, habitual) -> str | None:
    """Ruling 1's own three-way code, one named band per figure (MODELO) -- volume's own band is
    a PERCENTAGE of the habitual value (ruling 1: "10%"), the other three are absolute (seconds,
    ratio points, bpm). None when either side is missing, or (volume only) the habitual is 0."""
    if valor is None or habitual is None:
        return None
    if figura == "volumen_kg":
        if habitual == 0:
            return None
        diff = (valor - habitual) / habitual * 100
        banda = MODELO["banda_volumen_pct"]
    else:
        diff = valor - habitual
        banda = {"descanso_mediana_s": MODELO["banda_descanso_s"],
                  "ratio_trabajo_descanso": MODELO["banda_ratio"],
                  "caida_mediana_ppm": MODELO["banda_caida_ppm"]}[figura]
    if diff > banda:
        return "mas"
    if diff < -banda:
        return "menos"
    return "igual"


def _comparacion(conn, person_id: int, a: dict, zona: str, dominante: str | None, propias: dict) -> dict:
    """Ruling 1: the newest HISTORIAL_N EARLIER strength sessions (entreno_sesion.sesiones_
    anteriores' own "earlier" rule, newest first) whose own zone groups intersect `dominante` --
    walked in that newest-first order, stopping as soon as HISTORIAL_N qualifying sessions are
    found, so a person with a long history never pays for candidates past the ones actually used.
    Each compared figure needs at least HISTORIAL_MIN of those qualifying sessions to carry it
    before a median is reported; fewer -> an honest None, never a guess."""
    if dominante is None:
        return dict(_SIN_COMPARACION)
    candidatas = entreno_sesion.sesiones_anteriores(conn, person_id, a, "source, source_id, duration_s")
    valores: dict[str, list[float]] = {k: [] for k in _FIGURAS_COMPARABLES}
    n_pool = 0
    for f in candidatas:
        if n_pool >= HISTORIAL_N:
            break
        sets_f = db.exercise_sets(conn, person_id, f["source"], f["source_id"])
        activos_f_reales = [s for s in entreno_sesion.series_de_sets(sets_f) if not s["excluded_by_person"]]
        grupos_f = anatomia.grupos_de_categorias(s["category"] for s in activos_f_reales if s["category"])
        if dominante not in grupos_f:
            continue
        curva_f = entreno_sesion.curva(conn, person_id, f["day"], zona, f["start_local"], f["duration_s"],
                                        entreno_sesion.series_de_sets(sets_f))
        figuras_f = _figuras_de_sets(sets_f, curva_f)
        n_pool += 1
        for k in _FIGURAS_COMPARABLES:
            if figuras_f[k] is not None:
                valores[k].append(figuras_f[k])

    out = {"zona_comparada": dominante, "n_sesiones": n_pool}
    for k in _FIGURAS_COMPARABLES:
        vals = valores[k]
        n = len(vals)
        habitual = statistics.median(vals) if n >= HISTORIAL_MIN else None
        out[k] = {"habitual": habitual, "n": n, "codigo": _codigo(k, propias[k], habitual)}
    return out


def descansos(conn, person_id: int, a: dict) -> list[dict]:
    """Ruling 1: one entry per rest of a strength session, in order: `orden`, `tras_ejercicio` (the
    effective exercise name of the active set just before it, or None), `duracion_s` (None when
    the watch stored no duration for it, never dropped), `caida_ppm` (entreno_sesion.curva's own
    per-rest drop, None under 2 samples), and `origen` ("registrado" when read from a stored
    'rest' row, "calculado" when derived from the gap because the session stores none -- BODY-
    FUERZA-DESCANSOS-2 ruling 1, `_descansos_lista`). [] outright for a non-strength session."""
    if a.get("type") != TIPO_FUERZA:
        return []
    sets = db.exercise_sets(conn, person_id, a["sets_source"], a["sets_source_id"])
    activos = entreno_sesion.series_de_sets(sets)
    zona = db.person(conn, person_id)["timezone"]
    curva_ctx = entreno_sesion.curva(conn, person_id, a["day"], zona, a.get("start_local"),
                                      a.get("duration_s"), activos)
    return _descansos_lista(sets, activos, curva_ctx)


def resumen(conn, person_id: int, a: dict) -> dict | None:
    """Ruling 1: `n_descansos`, `origen` ("registrado"/"calculado"/None -- BODY-FUERZA-DESCANSOS-2
    ruling 1, the same one `descansos()`'s own entries carry), `descanso_mediana_s`, `trabajo_s`,
    `descanso_total_s`, `ratio_trabajo_descanso`, `caida_mediana_ppm`, `volumen_kg`, `zonas` and
    `comparacion` (the same-zone pool against the person's own earlier sessions, `_comparacion`).
    ORCH-CARLOS-DELEGATES-TIER-1-1 ruling 1 adds `series_con_hora` (how many active, non-excluded
    sets carry the watch's own `start_local`) and `motivo_sin_descansos` (`_motivo_sin_descansos`
    above) -- both additive, counts/flags only, no time value. None outright for a non-strength
    session."""
    if a.get("type") != TIPO_FUERZA:
        return None
    sets = db.exercise_sets(conn, person_id, a["sets_source"], a["sets_source_id"])
    zona = db.person(conn, person_id)["timezone"]
    curva_ctx = entreno_sesion.curva(conn, person_id, a["day"], zona, a.get("start_local"),
                                      a.get("duration_s"), entreno_sesion.series_de_sets(sets))
    propias = _figuras_de_sets(sets, curva_ctx)
    dominante = _grupo_dominante(propias["_activos_reales"])
    comparacion = _comparacion(conn, person_id, a, zona, dominante, propias)
    return {
        "n_descansos": propias["n_descansos"],
        "origen": propias["origen"],
        "descanso_mediana_s": propias["descanso_mediana_s"],
        "trabajo_s": propias["trabajo_s"],
        "descanso_total_s": propias["descanso_total_s"],
        "ratio_trabajo_descanso": propias["ratio_trabajo_descanso"],
        "caida_mediana_ppm": propias["caida_mediana_ppm"],
        "volumen_kg": propias["volumen_kg"],
        "zonas": propias["zonas"],
        "comparacion": comparacion,
        "series_con_hora": sum(1 for s in propias["_activos_reales"] if s["start_local"]),
        "motivo_sin_descansos": _motivo_sin_descansos(propias["_activos_reales"], propias["n_descansos"]),
    }
