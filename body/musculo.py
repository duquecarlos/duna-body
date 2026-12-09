"""Body's own per-muscle-region training state (BODY-CUERPO-ESTADO-MUSCULO-1, following
BODY-CUERPO-ESTADO-INV's lead). Version 1, 2026-11-26; musculo-v2 (BODY-ENTRENO-BLOQUE-MUSCULO-1,
ORCH-CARLOS-DELEGATES-TIER-1-1) judges a region against its own training-block target
(horizonte_meta_musculo, read through db.objetivo_musculo_por_region) when one applies on `day`,
instead of its 28-day baseline -- a region with no target keeps v1's behaviour, byte for byte.
musculo-v3 (BODY-ENTRENO-BLOQUE-TIPO-1): the meaning of "a region's target" changed -- when the
block carries a bloque_tipo, db.objetivo_musculo_por_region's own number already has that type's
week/phase factor applied, so the SAME branching below now follows the type with no code change
of its own.

Carlos's own direction, relayed: each muscle on the (hidden) 3D avatar lights on its own from his
history -- undertrained, well trained, overtrained, recovering -- not today's glow alone.

The unit is effective sets per region (training-science's usual count, so bodyweight, weighted and
timed sets add up the same way), read the same corrected/excluded way `_entrenado_hoy_categorias`
(body/rutas/hoy.py) already reads a day's workout_set rows.

musculo-v4 (BODY-MUSCULO-19-1, BODY-MUSCULO-INDIVIDUAL-1-INV): series_por_dia now weighs each set
through the ONE exercise->region table (anatomia.EJERCICIO_REGIONES, version ejercicio-regiones-v1)
instead of anatomia.CATEGORIA_GRUPOS's old direct lookup -- a set's category (normalized through
anatomia.normalizar_categoria) adds 1.0 to a region it is the primary mover for, 0.5 to a secondary
one, so a count can now be fractional. This also fixes BODY-MUSCULO-INDIVIDUAL-1-INV's own bug: a
watch set's raw `garmin_category` (Garmin's FIT vocabulary, e.g. `BENCH_PRESS`) never matched
CATEGORIA_GRUPOS at all (keyed only by the ten CATEGORIA_ENUM words), so a watch strength set lit
no muscle; EJERCICIO_REGIONES carries both vocabularies, so it does now. All 19 of anatomia.REGIONES'
muscles are judged -- the 9 the 3D spin always named but this model never tracked before are no
longer a special case.

v1's stated assumption (ruling 3): a watch activity with no active sets of its own (a run, a ride,
a swim) still loads the muscles it clearly works -- ACTIVIDAD_GRUPOS below -- worth
`series_equivalentes_actividad` sets per region it maps to, SKIPPED entirely when that same
activity already has its own counted sets (those sets, and only those, count then).

musculo-v5 (BODY-MUSCULO-LISTO-2 ruling 3): "walking" leaves ACTIVIDAD_GRUPOS -- a walk is
everyday movement, counted in Body's own steps/activity figures, never a leg TRAINING session; it
neither loads a set of its own nor earns the 48h recovery window every other mapped activity gets.
Hiking, running and cycling (all of them still real cardio training, not errand-walking) stay
exactly as they were.

Pure and as-of a `day` parameter -- never "today" specially -- so a past day, or a future time
slider, calls the same function. compute() is the one entry point; series_por_dia is the one other
public symbol (reused by horizonte.series_por_musculo_semana); everything else here is data or a
private helper.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, timedelta

from . import anatomia, db

VERSION = "musculo-v5"
# BODY-GIRO-PERIODO-1: the figure's own colours now follow a chosen window (Carlos's own words,
# relayed 29 Nov -- "show the muscles in different colors depending on the week ... or the month").
# compute_ventana's own version, separate from VERSION above since dias==7 still returns compute()'s
# own Estado objects (version=VERSION) byte for byte -- only 30/90 ever carry this one.
# musculo-ventana-v3 (BODY-GIRO-VENTANAS-COLOR-1, ORCH-CARLOS-DELEGATES-TIER-1-1): v2's fallback
# base (a 12-week span strictly BEFORE the window) starved a newer account -- the longer the window,
# the MORE of the figure went grey, which is the bug Carlos saw ("30 days, 90 days, there's no
# colors"). v3's fallback base is a CHRONIC span that ENDS at `day` and INCLUDES the window
# (VENTANA['span_cronico']), the same acute:chronic-load shape compute()'s own 7-day/28-day pair
# already is -- a region with no sets anywhere in that span is the only one still `sin_datos`.
# musculo-ventana-v4 (BODY-MUSCULO-LISTO-2 ruling 3): series_por_dia's own "walking" removal above
# changes compute_ventana's own series_por_dia read too (dias_counts), so this version moves in
# lockstep with VERSION even though no code in THIS function changed.
VERSION_VENTANA = "musculo-ventana-v4"

# Every constant the model uses, together, so a later version change changes data here, not code
# -- the same promise CATEGORIA_GRUPOS makes in anatomia.py.
MODELO: dict[str, float] = {
    "series_equivalentes_actividad": 3,
    "min_semanas_base": 2,
    "base_minima_series": 2,
    "ratio_sobrecarga": 1.5,
    "ratio_subentreno": 0.5,
    "horas_recuperacion": 48,
    # BODY-ENTRENO-BLOQUE-MUSCULO-1 ruling 2 (musculo-v2): a region with an active training-block
    # target is judged against IT instead of its own 28-day baseline -- under 80% of the week's
    # target is short, over 130% is over the plan. A region with no target keeps the ratios above,
    # byte for byte.
    "ratio_meta_corto": 0.8,
    "ratio_meta_pasado": 1.3,
}

# BODY-GIRO-PERIODO-1 ruling 1, widened by musculo-ventana-v3: compute_ventana's own data -- every
# ratio/gate it uses otherwise is MODELO's own (ratio_meta_pasado/ratio_meta_corto for a region with
# a window target, min_semanas_base/ratio_sobrecarga/ratio_subentreno for the chronic-base
# fallback), never duplicated.
VENTANA: dict[str, dict[int, int]] = {
    # musculo-ventana-v3: the chronic span (in days, ending at `day`, INCLUDING the window) a
    # region with no window target falls back to -- 3x the window for 30 days, 2x for 90, both
    # comfortably wide enough to clear min_semanas_base for anyone training at all.
    "span_cronico": {30: 90, 90: 180},
}

_DIAS_ACUTE = 7
_DIAS_BASE = 28

# Ruling 3: body/history.py's own KNOWN_ACTIVITY_TYPES, limited to the ones that clearly load a
# muscle group with no strength set of their own -- cardio, yoga and everything else map to
# nothing, never guessed.
ACTIVIDAD_GRUPOS: dict[str, frozenset[str]] = {
    "running": frozenset({"cuadriceps", "isquios", "gluteos"}),
    "trail_running": frozenset({"cuadriceps", "isquios", "gluteos"}),
    "treadmill_running": frozenset({"cuadriceps", "isquios", "gluteos"}),
    "track_running": frozenset({"cuadriceps", "isquios", "gluteos"}),
    # musculo-v5 (BODY-MUSCULO-LISTO-2 ruling 3): "walking" is deliberately absent -- a walk is
    # everyday movement, counted in Body's own steps/activity figures, never leg TRAINING; it earns
    # no sets and no 48h recovery window. Hiking stays: a hike is a deliberate, longer effort.
    "hiking": frozenset({"cuadriceps", "isquios", "gluteos"}),
    "cycling": frozenset({"cuadriceps", "gluteos"}),
    "indoor_cycling": frozenset({"cuadriceps", "gluteos"}),
    "mountain_biking": frozenset({"cuadriceps", "gluteos"}),
    "road_biking": frozenset({"cuadriceps", "gluteos"}),
    "swimming": frozenset({"dorsales", "hombros"}),
    "lap_swimming": frozenset({"dorsales", "hombros"}),
    "open_water_swimming": frozenset({"dorsales", "hombros"}),
    "elliptical": frozenset({"cuadriceps", "gluteos"}),
}


@dataclass
class Estado:
    estado: str
    series_7d: float
    base_semanal: float | None  # sets/week; None when fewer than MODELO["min_semanas_base"] weeks of history
    dias_desde_ultima: int | None  # None when this region has never had a counted set or mapped activity
    # BODY-ENTRENO-BLOQUE-MUSCULO-1 ruling 2: the active training-block target for this region on
    # `day`, or None when it has none (then `estado` above was judged against base_semanal, as v1
    # always did). `base_tipo` names which: 'meta' or 'historial'.
    objetivo_series: float | None = None
    base_tipo: str = "historial"
    version: str = VERSION


def _rango(desde: date, hasta: date):
    cur = desde
    while cur <= hasta:
        yield cur.isoformat()
        cur += timedelta(1)


def series_por_dia(conn, person_id: int, desde: date, hasta: date,
                    solo_series: bool = False) -> dict[str, dict[str, float]]:
    """Effective sets per region, per day, over [desde, hasta] -- two queries total (activities,
    then their sets), never one pair per day. Linking (db.merge_linked_training) only ever pairs
    rows from the SAME day, so rows are grouped by day before merging. Public (BODY-ENTRENO-
    BLOQUE-MUSCULO-1 ruling 3): horizonte.series_por_musculo_semana reuses this exact counting for
    the plan screen's own muscle card, rather than re-implementing it.
    `solo_series` (BODY-MUSCULO-LISTO-2 ruling 4): False (every caller today, byte for byte) keeps
    ACTIVIDAD_GRUPOS' own activity-equivalent sets; True leaves those out entirely -- for a reader
    that means "sets", like musculo_listo's own weekly count and balance, a run or a ride is not a
    set, whatever ACTIVIDAD_GRUPOS says it is worth for musculo.compute's own recovery/overload
    judgment."""
    rows = conn.execute(
        "SELECT * FROM activity WHERE person_id = ? AND day BETWEEN ? AND ? AND estado_sesion = "
        "'completa' ORDER BY day, start_local",
        (person_id, desde.isoformat(), hasta.isoformat())).fetchall()
    por_dia: dict[str, list] = {}
    for r in rows:
        por_dia.setdefault(r["day"], []).append(r)
    merged_por_dia: dict[str, list] = {}
    all_ids: list[str] = []
    for dia, filas in por_dia.items():
        merged = db.merge_linked_training(filas)
        merged_por_dia[dia] = merged
        all_ids.extend(a["sets_source_id"] for a in merged)

    categorias_por_actividad: dict[str, list[str]] = {}
    if all_ids:
        placeholders = ",".join("?" * len(all_ids))
        sets = conn.execute(
            f"SELECT activity_source_id, set_type, corrected_by_person, excluded_by_person, "
            f"garmin_category, person_category FROM workout_set WHERE person_id = ? AND "
            f"activity_source_id IN ({placeholders})",
            (person_id, *all_ids)).fetchall()
        for s in sets:
            corrected = bool(s["corrected_by_person"])
            if (("active" if corrected else s["set_type"]) != "active") or bool(s["excluded_by_person"]):
                continue
            cat = s["person_category"] if corrected else s["garmin_category"]
            if cat:
                categorias_por_actividad.setdefault(s["activity_source_id"], []).append(cat)

    out: dict[str, dict[str, float]] = {}
    for dia in _rango(desde, hasta):
        conteo: dict[str, float] = {}
        for a in merged_por_dia.get(dia, []):
            cats = categorias_por_actividad.get(a["sets_source_id"], [])
            if cats:
                for c in cats:
                    mapa = anatomia.EJERCICIO_REGIONES.get(anatomia.normalizar_categoria(c), {})
                    for region, peso in mapa.items():
                        conteo[region] = conteo.get(region, 0) + peso
            elif not solo_series:
                for region in ACTIVIDAD_GRUPOS.get(a["type"], frozenset()):
                    conteo[region] = conteo.get(region, 0) + MODELO["series_equivalentes_actividad"]
        out[dia] = conteo
    return out


def compute(conn, day: str, person_id: int) -> dict[str, "Estado"]:
    """One Estado per MUSCLE region of anatomia.REGIONES (organs are not this model's), as of
    `day` -- a past day is a parameter, never a special case."""
    d = date.fromisoformat(day)
    acute_start = d - timedelta(_DIAS_ACUTE - 1)
    base_end = acute_start - timedelta(1)
    base_start = base_end - timedelta(_DIAS_BASE - 1)

    dias_counts = series_por_dia(conn, person_id, base_start, d)
    marcados = db.dias_marcados(conn, person_id, base_start.isoformat(), base_end.isoformat())
    # BODY-ENTRENO-BLOQUE-MUSCULO-1 ruling 2: every region's applicable training-block target for
    # `day`, read ONCE here -- never once per region. BODY-ENTRENO-BLOQUE-TIPO-1 ruling 4: each
    # value is a dict (series_semana already carrying the block's own type factor, plus
    # semana_n/es_descarga/factor this function never needs) -- only "series_semana" is read
    # below, the same number v2 read directly when there was no type yet.
    objetivos = db.objetivo_musculo_por_region(conn, person_id, day)

    hay_datos = any(dias_counts[dia] for dia in dias_counts)
    ultima_fecha: dict[str, str] = {}
    for dia in _rango(base_start, d):
        for region in dias_counts.get(dia, {}):
            ultima_fecha[region] = dia  # walking forward in date order: last write wins

    resultados: dict[str, Estado] = {}
    for region in anatomia.REGIONES:
        if region["tipo"] != "musculo":
            continue
        clave = region["clave"]

        series_7d = sum(dias_counts[dia].get(clave, 0) for dia in _rango(acute_start, d))

        semanas: set[tuple[int, int]] = set()
        total_base = 0
        for dia in _rango(base_start, base_end):
            if dia in marcados:
                continue
            c = dias_counts[dia].get(clave, 0)
            if c:
                total_base += c
                semanas.add(date.fromisoformat(dia).isocalendar()[:2])
        base_semanal = (total_base / 4) if len(semanas) >= MODELO["min_semanas_base"] else None

        dias_desde_ultima = (d - date.fromisoformat(ultima_fecha[clave])).days if clave in ultima_fecha else None
        objetivo_info = objetivos.get(clave)
        objetivo = objetivo_info["series_semana"] if objetivo_info else None

        # BODY-ENTRENO-BLOQUE-MUSCULO-1 ruling 2: a region with an active target is judged
        # against IT, same precedence as v1 (sobrecarga/pasado first, then recovery, then
        # subentreno/corto, else en_rango). A region with no target keeps v1's own branch below,
        # byte for byte.
        if not hay_datos:
            estado = "sin_datos"
        elif objetivo is not None:
            if series_7d > MODELO["ratio_meta_pasado"] * objetivo:
                estado = "sobrecargado"
            elif dias_desde_ultima is not None and dias_desde_ultima < MODELO["horas_recuperacion"] / 24:
                estado = "recuperando"
            elif series_7d < MODELO["ratio_meta_corto"] * objetivo:
                estado = "subentrenado"
            else:
                estado = "en_rango"
        elif (base_semanal is not None and base_semanal >= MODELO["base_minima_series"]
              and series_7d > MODELO["ratio_sobrecarga"] * base_semanal):
            estado = "sobrecargado"
        elif dias_desde_ultima is not None and dias_desde_ultima < MODELO["horas_recuperacion"] / 24:
            estado = "recuperando"
        elif series_7d == 0 or (base_semanal is not None and series_7d < MODELO["ratio_subentreno"] * base_semanal):
            estado = "subentrenado"
        else:
            estado = "en_rango"

        base_tipo = "meta" if objetivo is not None else "historial"
        resultados[clave] = Estado(estado, series_7d, base_semanal, dias_desde_ultima, objetivo, base_tipo)
    return resultados


def _semanas_ventana(desde: date, hasta: date) -> list[tuple[int, int]]:
    """Every distinct ISO (year, week) the window [desde, hasta] touches, in no particular order --
    used only to find each week's own semana_n/phase for _objetivo_ventana below, never as a
    divisor (that stays the window's own fixed dias/7, the same fixed-divisor shape compute()'s
    base_semanal already uses for its 4-week base)."""
    vistas: set[tuple[int, int]] = set()
    for dia in _rango(desde, hasta):
        vistas.add(date.fromisoformat(dia).isocalendar()[:2])
    return sorted(vistas)


def _objetivo_ventana(conn, person_id: int, day: str, ventana_start: date,
                       semanas: list[tuple[int, int]], dias: int) -> dict[str, float]:
    """BODY-GIRO-PERIODO-1 ruling 1: the average weekly target per region over `semanas`, reading
    the active horizon goal and its metas/fases/type ONCE (never one query per week) -- the same
    goal objetivo_musculo_por_region would find for `day`, db.factor_bloque_tipo/semana_n_bloque
    (musculo.compute's own type interpreter) called once per week in Python instead. A goal that
    does not cover the window's own start, or a region missing a value for even one of `semanas`,
    has no window target at all for that region -- judged against history instead (ruling 1's own
    "no target in the window")."""
    goal = conn.execute(
        "SELECT id, start_day, bloque_tipo FROM goal WHERE person_id = ? AND kind = 'milestone' AND "
        "horizonte_goal_id IS NULL AND status = 'active' AND start_day <= ? AND deadline >= ? "
        "ORDER BY id DESC LIMIT 1", (person_id, day, day)).fetchone()
    if goal is None or date.fromisoformat(goal["start_day"]) > ventana_start:
        return {}
    fases = conn.execute(
        "SELECT id, orden, start_day, end_day FROM horizonte_fase WHERE horizonte_goal_id = ? "
        "ORDER BY start_day", (goal["id"],)).fetchall()
    por_region: dict[str, dict[int | None, float]] = {}
    for f in conn.execute(
        "SELECT region, fase_id, series_semana FROM horizonte_meta_musculo WHERE horizonte_goal_id = ? "
        "AND vigente = 1", (goal["id"],)):
        por_region.setdefault(f["region"], {})[f["fase_id"]] = f["series_semana"]
    progresion = None
    if goal["bloque_tipo"] is not None:
        tipo = conn.execute("SELECT progresion_json FROM bloque_tipo WHERE clave = ?",
                             (goal["bloque_tipo"],)).fetchone()
        progresion = json.loads(tipo["progresion_json"])

    objetivo_semanal: dict[str, float] = {}
    for region, mapa in por_region.items():
        total, contadas = 0.0, 0
        for anio, num in semanas:
            semana_dia = date.fromisocalendar(anio, num, 1).isoformat()  # the week's own Monday
            fase = next((f for f in fases if f["start_day"] <= semana_dia <= f["end_day"]), None)
            fase_id = fase["id"] if fase else None
            if fase_id in mapa:
                base = mapa[fase_id]
            elif None in mapa:
                base = mapa[None]
            else:
                continue
            factor = 1.0
            if progresion is not None:
                semana_n = db.semana_n_bloque(goal["start_day"], semana_dia)
                fase_orden = fase["orden"] if fase else None
                factor, _ = db.factor_bloque_tipo(progresion, semana_n, fase_orden)
            total += base * factor
            contadas += 1
        # Full coverage required (every one of `semanas` found a value) -- the SAME fixed divisor
        # _promedio_dias uses for the actual side, so both averages are "per week of the window",
        # never "per week that happened to have a target".
        if contadas == len(semanas) and contadas > 0:
            objetivo_semanal[region] = total / (dias / 7)
    return objetivo_semanal


def _promedio_dias(dias_counts: dict, marcados: set[str], desde: date, hasta: date, dias: int,
                    clave: str) -> float:
    """Average weekly load over [desde, hasta] -- marked days contribute nothing to the total
    (exactly as compute()'s own base loop skips them), divided by the window's own fixed dias/7,
    the same fixed-divisor shape compute() uses for its 4-week base (total_base / 4)."""
    total = sum(dias_counts[dia].get(clave, 0) for dia in _rango(desde, hasta) if dia not in marcados)
    return total / (dias / 7)


def compute_ventana(conn, day: str, person_id: int, dias: int) -> dict[str, "Estado"]:
    """musculo-ventana-v3 (BODY-GIRO-VENTANAS-COLOR-1, widening BODY-GIRO-PERIODO-1/
    BODY-MUSCULO-19-1): the SAME nineteen tracked regions compute() names, judged over a
    caller-chosen window instead of compute()'s fixed 7-day acute lookback -- Carlos's own
    request, relayed 29 Nov: colour the figure by the week or month he is looking at, like
    Tendencias' own range. dias == 7 returns compute()'s own states, unchanged, byte for byte --
    today's figure never moves. For dias in (30, 90): the window is the last `dias` days ending at
    `day`; each region's own average weekly load over it (_promedio_dias) is judged against the
    average weekly target the active training-block names for those same weeks (_objetivo_ventana,
    MODELO's own ratio_meta_pasado/ratio_meta_corto -- the SAME ratios compute() judges a single
    day's acute total against). A region with no window target at all falls back to the person's
    own base rate over a CHRONIC span that ENDS at `day` and INCLUDES the window
    (VENTANA['span_cronico'][dias], MODELO's own min_semanas_base/ratio_sobrecarga/
    ratio_subentreno) -- v2's own span sat strictly BEFORE the window instead, which starved a
    newer account the longer the window got (the bug this version fixes). A region with no sets in
    the window, while the person has sets anywhere in that span, is `subentrenado` -- the same word
    compute() already gives a region with no sets in its own 7-day acute total, independent of
    whether a base could be computed at all. `sin_datos` is only for a person with no strength sets
    anywhere in the span; `historial_corto` is only for a region that HAS sets in the window but
    the span still has fewer than min_semanas_base weeks with any data (a region that just started
    being trained). `recuperando` is a same-day recency state and is never judged over a multi-week
    window -- the precedence below never reaches it. Any other `dias` is a programming error, not
    a user choice -- ValueError, never a silent default."""
    if dias == 7:
        return compute(conn, day, person_id)
    if dias not in (30, 90):
        raise ValueError(f"dias: unknown window {dias!r}")

    d = date.fromisoformat(day)
    ventana_start = d - timedelta(dias - 1)
    span_dias = VENTANA["span_cronico"][dias]
    span_start = d - timedelta(span_dias - 1)

    dias_counts = series_por_dia(conn, person_id, span_start, d)
    marcados = db.dias_marcados(conn, person_id, span_start.isoformat(), d.isoformat())
    semanas = _semanas_ventana(ventana_start, d)
    objetivo_semanal = _objetivo_ventana(conn, person_id, day, ventana_start, semanas, dias)
    hay_datos = any(dias_counts[dia] for dia in dias_counts)

    resultados: dict[str, Estado] = {}
    for region in anatomia.REGIONES:
        if region["tipo"] != "musculo":
            continue
        clave = region["clave"]

        promedio_actual = _promedio_dias(dias_counts, marcados, ventana_start, d, dias, clave)
        base_semanal = None
        semanas_con_datos: set[tuple[int, int]] = set()
        total_span = 0
        for dia in _rango(span_start, d):
            if dia in marcados:
                continue
            c = dias_counts[dia].get(clave, 0)
            if c:
                total_span += c
                semanas_con_datos.add(date.fromisoformat(dia).isocalendar()[:2])
        if len(semanas_con_datos) >= MODELO["min_semanas_base"]:
            base_semanal = total_span / (span_dias / 7)
        objetivo = objetivo_semanal.get(clave)

        if not hay_datos:
            estado = "sin_datos"
        elif objetivo is not None:
            if promedio_actual > MODELO["ratio_meta_pasado"] * objetivo:
                estado = "sobrecargado"
            elif promedio_actual < MODELO["ratio_meta_corto"] * objetivo:
                estado = "subentrenado"
            else:
                estado = "en_rango"
        elif (base_semanal is not None and base_semanal >= MODELO["base_minima_series"]
              and promedio_actual > MODELO["ratio_sobrecarga"] * base_semanal):
            estado = "sobrecargado"
        elif promedio_actual == 0 or (base_semanal is not None
                                       and promedio_actual < MODELO["ratio_subentreno"] * base_semanal):
            # Ruling 1: a region untouched in the window is `subentrenado` whenever the person has
            # trained ANYTHING in the chronic span (hay_datos, checked above) -- the same shape
            # compute()'s own `series_7d == 0` branch already gives the 7-day figure, independent
            # of base_semanal existing at all.
            estado = "subentrenado"
        elif base_semanal is None:
            # BODY-DESPENSA-PULIDO-1 ruling 2: the region HAS sets in the window (promedio_actual >
            # 0, guaranteed here -- the branch above already caught promedio_actual == 0) -- Body
            # simply lacks the min_semanas_base weeks of history in the span to compare against.
            estado = "historial_corto"
        else:
            estado = "en_rango"

        base_tipo = "meta" if objetivo is not None else "historial"
        resultados[clave] = Estado(estado, promedio_actual, base_semanal, None, objetivo, base_tipo,
                                    VERSION_VENTANA)
    return resultados


def _categorias_con_conteo(conn, person_id: int, desde: date, hasta: date) -> dict[str, int]:
    """Every normalized categoria (anatomia.normalizar_categoria) on an active, not-excluded set in
    [desde, hasta], with its own set count -- the active/excluded/corrected-wins selection and
    linked-pair folding `categorias_sin_mapa` below exposes, shared with
    body/musculo_diagnostico.py (which also wants a MAPPED or known-empty category's own count,
    not only the unmapped ones). db.merge_linked_training works over a whole range, not only a
    single day (its own docstring), so this is one pair of statements regardless of the range."""
    rows = conn.execute(
        "SELECT * FROM activity WHERE person_id = ? AND day BETWEEN ? AND ? AND estado_sesion = 'completa'",
        (person_id, desde.isoformat(), hasta.isoformat())).fetchall()
    merged = db.merge_linked_training(rows)
    ids = [a["sets_source_id"] for a in merged]
    out: dict[str, int] = {}
    if not ids:
        return out
    placeholders = ",".join("?" * len(ids))
    sets = conn.execute(
        f"SELECT set_type, corrected_by_person, excluded_by_person, garmin_category, person_category "
        f"FROM workout_set WHERE person_id = ? AND activity_source_id IN ({placeholders})",
        (person_id, *ids)).fetchall()
    for s in sets:
        corrected = bool(s["corrected_by_person"])
        if (("active" if corrected else s["set_type"]) != "active") or bool(s["excluded_by_person"]):
            continue
        cat = s["person_category"] if corrected else s["garmin_category"]
        if not cat:
            continue
        norm = anatomia.normalizar_categoria(cat)
        out[norm] = out.get(norm, 0) + 1
    return out


def categorias_sin_mapa(conn, person_id: int, desde: date, hasta: date) -> dict[str, int]:
    """BODY-MUSCULO-19-1 ruling 4: every normalized categoria on an active, not-excluded set in
    [desde, hasta] that is NOT a key of anatomia.EJERCICIO_REGIONES -- its own set count, counted
    rather than guessed, so an exercise Body cannot place is visible (`python -m
    body.musculo_diagnostico` is its one reader beyond this module's own tests)."""
    return {c: n for c, n in _categorias_con_conteo(conn, person_id, desde, hasta).items()
            if c not in anatomia.EJERCICIO_REGIONES}
