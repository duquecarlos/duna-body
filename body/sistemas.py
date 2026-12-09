"""BODY-GIRO-SISTEMAS-1: the systems the 3D spin lights with what the watch measures -- corazon
(heart), pulmones (aerobic capacity, never "lung health"), esqueleto (bone/joint load) and nervios
(nervous system, the brain included). Pure functions over rows the caller passes, plus ONE read
function (`leer`) that fetches what every window a caller might ask for needs, in a bounded number
of queries -- no per-day query, no query repeated once per window (BODY-GIRO-SISTEMAS-1-INV: every
input below is already stored, with zero new Garmin call).

piel (skin) carries no model here at all -- ruling 2's own word, "never lit" -- its fixed line
lives in body/giro.py beside the other t()-calling display helpers, the one place in this slice
that calls t().

No t() here, no request, no web import -- the same contract body/musculo.py and
body/esfuerzo_sesion.py already keep.

sistemas-v2 (BODY-GIRO-SISTEMAS-VENTANA-1): a window's own floor for `_parte_baseline` is no
longer the fixed `baselines.MIN_DAYS` regardless of the window's length -- a reading over most of
the window now qualifies (`MODELO_SISTEMAS["fraccion_floor"]`), so a 7-day window needs 5 of 7
valid days, not 7 of 7; 30/90-day windows are unchanged by construction (0.7 of either is already
higher than `baselines.MIN_DAYS`). When a window still falls under its own floor, the result also
names WHY on the field that asked for it ("motivo": "marcados" when the window stored enough days
to clear the floor but the person's own marked days -- injury, illness -- excluded enough of them;
None for a genuine gap in the watch data itself), read by body/giro.py's own `sin_datos_texto`.

sistemas-v3 (BODY-TENDENCIAS-COHERENCIA-1 ruling 3): `_parte_baseline` no longer compares a
window's own mean to `baselines.baselines()`'s fixed 30-days-before-TODAY baseline (which
overlapped the judged window itself on all but one day at the 30-day window, and read "same as
usual" almost by construction) -- it reads body/profile.py's own `ventana_referencia` instead,
the ONE reference every reader of this app's data now shares: the `max(dias, 30)` days strictly
BEFORE the judged window (never overlapping it), or, when `leer`'s caller asks for the figure's
History reading (Tendencias' own r=all/month view, `historia=True` on `calcular`/
`calcular_todas_ventanas`), the person's whole history before the last 30 days. `leer`'s own read
for the four baseline-compared metrics and for marked days widens accordingly (unbounded start,
never just the 90-day span `_zona_minutos_ventana`/`_actividades_en_ventana` still use) -- one
query each, same six total, just no longer capped at 90 days back.
"""
from __future__ import annotations

import json
import math
import statistics
from dataclasses import dataclass, field
from datetime import date, timedelta

from . import baselines, db, esfuerzo_sesion, garmin_adapter, profile

VERSION = "sistemas-v3"

# Mirrors body/giro.py's own VENTANAS (7/30/90) -- not imported from there, the same "no cross
# dependency between the pure model and the figure's own data module" choice body/musculo.py and
# body/giro.py already keep (musculo.py never imports giro.py either).
VENTANAS: tuple[int, ...] = (7, 30, 90)
_MAX_VENTANA = max(VENTANAS)

CAPAS: tuple[str, ...] = ("corazon", "pulmones", "esqueleto", "nervios")

# Ruling 3's own "the running family, hiking, stairs, jump rope, basketball, court sports" --
# checked against history.KNOWN_ACTIVITY_TYPES and body/demo.py's own seeded types: stairs, jump
# rope, basketball and court sports have no `type` value of their own anywhere in this app (Body's
# demo logs its basketball games as type "other", the generic bucket, never a distinct type) -- so
# only the running family and hiking actually exist as a type an impact session can carry. Never
# "other": that bucket also catches cycling/elliptical-adjacent sessions with no distinct type, far
# from all of them an impact.
IMPACTO_TIPOS: frozenset[str] = frozenset({
    "running", "trail_running", "treadmill_running", "track_running", "hiking",
})

# Every reference value and weight, in one versioned dict, each with its own source comment
# (ruling 2's own rule) -- data, never a constant buried in a function.
MODELO_SISTEMAS: dict = {
    "version": VERSION,
    # BODY-GIRO-SISTEMAS-VENTANA-1 ruling 1: a window needs a reading over MOST of itself, not a
    # fixed minimum regardless of its length -- for 7 days, 5 of 7 (ceil(0.7*7)); 30 and 90 days
    # stay at baselines.MIN_DAYS=7 since 0.7 of either is already higher than that (`_floor_ventana`
    # takes the smaller of the two either way).
    "fraccion_floor": 0.7,
    "corazon": {
        # WHO 2020 physical activity guideline: at least 150-300 min/week of moderate-to-vigorous
        # activity -- the lower bound, read here as zone 2-5 minutes/week (ruling 2).
        "zona_semanal_min": 150.0,
        "peso_zonas": 0.7,
        "peso_resting": 0.3,
    },
    "pulmones": {
        # No change in the estimated VO2 max over the window -- the steady, "as usual" level.
        "vo2_estable": 0.6,
        # How many ml/kg/min of change saturates the 0..1 scale either side of "estable" -- a
        # modelling choice (sistemas-v1's own calibration, not a cited reference), versioned here
        # so a later version can widen it from what the demo and real use show.
        "vo2_rango_ml_kg_min": 3.0,
        # Zone-2 minutes/week -- the aerobic-base reference, lower than corazon's all-zone figure
        # since this one names only the base-building zone.
        "zona2_semanal_min": 90.0,
    },
    "esqueleto": {
        "fuerza_semanal_ref": 2.0,
        "impacto_semanal_ref": 3.0,
    },
}

# readiness.py's own z-score-to-0..1 shape (_vs_baseline: 70 +/- 20*z on a 0..100 scale), halved
# onto this model's own 0..1 scale: 0.5 is "your usual", +/-0.2 per standard deviation.
_NIVEL01_CENTRO = 0.5
_NIVEL01_POR_SD = 0.2
# sistemas-v3: `_parte_baseline` no longer has a population SD to divide by (ruling 1's own
# Referencia carries only a mean and a p25/p75 spread) -- a normal distribution's IQR is ~1.349
# standard deviations (two standard normal quartiles, scipy's own `norm.ppf(0.75) * 2`), so
# `spread / _IQR_A_SD` estimates the SAME "one standard deviation" unit `_NIVEL01_POR_SD` above
# was always calibrated against, keeping the figure's painted intensity continuous with sistemas-
# v2's own, rather than inventing a new, unmeasured constant for this version.
_IQR_A_SD = 1.349

# The four baseline-compared inputs, each read through body.baselines (WINDOW_DAYS=30, MIN_DAYS=7).
BASELINE_KEYS: tuple[str, ...] = ("resting_hr", "hrv_last_night", "stress_avg", "sleep_minutes")


@dataclass
class Datos:
    """Everything `calcular` needs for any of VENTANAS, read once by `leer` over the widest window
    (90 days) -- never refetched per window, never per day."""
    day: str
    actividades: list[dict]
    zonas_por_actividad: dict[tuple[str, str], dict]  # (source, source_id) -> esfuerzo_sesion.zonas()
    vo2max_series: dict[str, float]
    marcados: frozenset[str]  # unbounded start -- wide enough for ventana_referencia's own reference span
    valores_ventana: dict[str, dict[str, float]]  # metric -> {day: value}, unbounded start (sistemas-v3)


def _ventana(day: str, dias: int) -> tuple[str, str]:
    d = date.fromisoformat(day)
    return (d - timedelta(dias - 1)).isoformat(), day


def leer(conn, person_id: int, day: str) -> Datos:
    """ONE bounded read, over the widest window any caller's `calcular`/`calcular_todas_ventanas`
    call might slice: the activities and their stored HR-zone detail, the VO2 max series, the four
    baseline-compared metrics' own daily values and which days are marked (illness/travel/
    injury/...) -- six queries total (activity, activity_detail, vo2max's own daily_metric_efectiva
    read, the four-metric batched daily_metric_efectiva read, and dias_marcados' own two queries),
    none of them repeated per window and none of them per day.

    sistemas-v3: the four-metric read and the marked-days read have no lower date bound any more
    (unbounded start, `day` the only upper bound) -- `_parte_baseline` now compares a window to
    `profile.ventana_referencia`'s own reference, which can reach up to `max(90, 30)` = 90 days
    before a 90-day window, or the person's WHOLE history before a History reading, neither of
    which the old 90-day-back `span_start` below would have covered. The activities/vo2max reads
    stay bounded to that same `span_start`: `_zona_minutos_ventana`/`_actividades_en_ventana`/the
    pulmones vo2 comparison never read outside the window itself, no reference needed there."""
    span_start = (date.fromisoformat(day) - timedelta(_MAX_VENTANA - 1)).isoformat()

    rows = conn.execute(
        "SELECT source, source_id, day, type FROM activity WHERE person_id = ? AND day BETWEEN ? AND ? "
        "AND estado_sesion = 'completa'",
        (person_id, span_start, day)).fetchall()
    actividades = [dict(r) for r in rows]

    por_fuente: dict[str, list[str]] = {}
    for a in actividades:
        por_fuente.setdefault(a["source"], []).append(a["source_id"])
    zonas_por_actividad: dict[tuple[str, str], dict] = {}
    for source, ids in por_fuente.items():
        placeholders = ",".join("?" * len(ids))
        filas = conn.execute(
            f"SELECT activity_source_id AS source_id, payload FROM activity_detail WHERE "
            f"person_id = ? AND activity_source = ? AND kind = 'zonas' AND "
            f"activity_source_id IN ({placeholders})",
            (person_id, source, *ids)).fetchall()
        for f in filas:
            z = esfuerzo_sesion.zonas(garmin_adapter.parse_hr_zones(json.loads(f["payload"])))
            if z is not None:
                zonas_por_actividad[(source, f["source_id"])] = z

    vo2max_series = db.series(conn, "vo2max", span_start, day, person_id)

    placeholders = ",".join("?" * len(BASELINE_KEYS))
    filas_m = conn.execute(
        f"SELECT metric_key, day, value FROM daily_metric_efectiva WHERE person_id = ? AND "
        f"metric_key IN ({placeholders}) AND day <= ?",
        (person_id, *BASELINE_KEYS, day)).fetchall()
    valores_ventana: dict[str, dict[str, float]] = {k: {} for k in BASELINE_KEYS}
    for f in filas_m:
        valores_ventana[f["metric_key"]][f["day"]] = f["value"]

    marcados = frozenset(db.dias_marcados(conn, person_id, "0001-01-01", day))

    return Datos(day=day, actividades=actividades, zonas_por_actividad=zonas_por_actividad,
                 vo2max_series=vo2max_series, marcados=marcados, valores_ventana=valores_ventana)


def _promedio_semanal(total: float, dias: int) -> float:
    return total / (dias / 7)


def _nivel01_ratio(valor: float, referencia: float) -> float:
    return min(1.0, valor / referencia) if referencia else 0.0


def _actividades_en_ventana(datos: Datos, dias: int) -> list[dict]:
    inicio, fin = _ventana(datos.day, dias)
    return [a for a in datos.actividades if inicio <= a["day"] <= fin]


def _zona_minutos_ventana(datos: Datos, dias: int) -> dict[int, float] | None:
    """Total minutes per HR zone (1-5), summed over every activity in the window that carries
    stored zone detail. None when not one of them does -- the honest gap, never a dict of zeros."""
    total = {z: 0.0 for z in range(1, 6)}
    alguna = False
    for a in _actividades_en_ventana(datos, dias):
        z = datos.zonas_por_actividad.get((a["source"], a["source_id"]))
        if z is None:
            continue
        alguna = True
        for zn, mins in z["minutos"].items():
            total[zn] += mins
    return total if alguna else None


def _floor_ventana(dias: int) -> int:
    """BODY-GIRO-SISTEMAS-VENTANA-1 ruling 1: the ONE floor every `_parte_baseline` call uses --
    the smaller of baselines.MIN_DAYS and a reading over most (`fraccion_floor`) of the window
    itself, so a short window does not demand as many absolute days as a long one. The only other
    place in this module that reads a window's days (`_zona_minutos_ventana`, `_actividades_en_
    ventana`) never applies MIN_DAYS at all -- neither counts marked days as a gap -- so this is
    the only floor check sistemas.py has."""
    return min(baselines.MIN_DAYS, math.ceil(MODELO_SISTEMAS["fraccion_floor"] * dias))


def _dias_metric_ventana(datos: Datos, dias: int, metric: str) -> dict[str, float]:
    """`metric`'s own stored days inside the window, marked or not -- the raw set `_parte_baseline`
    filters down before comparing to `_floor_ventana`."""
    inicio, fin = _ventana(datos.day, dias)
    return {dia: v for dia, v in datos.valores_ventana.get(metric, {}).items() if inicio <= dia <= fin}


def _motivo_marcados(datos: Datos, dias: int, metric: str) -> str | None:
    """BODY-GIRO-SISTEMAS-VENTANA-1 ruling 2: "marcados" when the window stored enough days of
    `metric` to clear `_floor_ventana` but the person's own marked days (injury, illness) excluded
    enough of them to fall under it -- the honest reason, distinct from a genuine gap in the watch
    data itself (never marked at all)."""
    todos = _dias_metric_ventana(datos, dias, metric)
    piso = _floor_ventana(dias)
    if len(todos) < piso:
        return None
    valores = [v for dia, v in todos.items() if dia not in datos.marcados]
    return None if len(valores) >= piso else "marcados"


def _parte_baseline(datos: Datos, dias: int, metric: str, mejor_es_bajo: bool, *,
                     historia: bool = False) -> dict | None:
    """sistemas-v3 (BODY-TENDENCIAS-COHERENCIA-1 ruling 3): the window's own mean for `metric`
    compared to `profile.ventana_referencia`'s own reference -- the `max(dias, 30)` days strictly
    before the window (never baselines.baselines()'s fixed 30-days-before-TODAY, which overlapped
    the window itself), or, when `historia` (Tendencias' own r=all/month figure reading), the
    person's whole history before the last 30 days. None, honestly, when that reference itself
    reads None (too few judged or reference days -- the SAME floor `_floor_ventana(dias)` already
    gave sistemas-v2, now ruling 1's own shared rule) or with a reference spread of zero (no
    variation to compare against, as flat a gap as no baseline at all)."""
    ancla = date.fromisoformat(datos.day)
    ref = profile.ventana_referencia(datos.valores_ventana.get(metric, {}), ancla,
                                     None if historia else dias, datos.marcados)
    if ref is None:
        return None
    spread = ref.ref_high - ref.ref_low
    if spread <= 0:
        return None
    diff = ref.judged_mean - ref.ref_mean
    signo = (-diff if mejor_es_bajo else diff) / (spread / _IQR_A_SD)
    nivel01 = max(0.0, min(1.0, _NIVEL01_CENTRO + _NIVEL01_POR_SD * signo))
    return {"valor": ref.judged_mean, "base_media": ref.ref_mean, "diff": diff, "spread": spread,
            "nivel01": nivel01}


def _corazon(datos: Datos, dias: int, *, historia: bool = False) -> dict:
    cfg = MODELO_SISTEMAS["corazon"]
    zonas_tot = _zona_minutos_ventana(datos, dias)
    zona = None
    if zonas_tot is not None:
        minutos_2_a_5 = sum(zonas_tot[z] for z in (2, 3, 4, 5))
        zona = {"minutos_semana": _promedio_semanal(minutos_2_a_5, dias), "referencia": cfg["zona_semanal_min"]}
    resting = _parte_baseline(datos, dias, "resting_hr", mejor_es_bajo=True, historia=historia)

    motivo = None
    if zona is None and resting is None:
        nivel = None
        motivo = _motivo_marcados(datos, dias, "resting_hr")
    elif zona is not None and resting is not None:
        nivel = (cfg["peso_zonas"] * _nivel01_ratio(zona["minutos_semana"], cfg["zona_semanal_min"])
                 + cfg["peso_resting"] * resting["nivel01"])
    elif zona is not None:
        nivel = _nivel01_ratio(zona["minutos_semana"], cfg["zona_semanal_min"])
    else:
        nivel = resting["nivel01"]

    return {"clave": "corazon", "nivel": nivel, "estado": "sin_datos" if nivel is None else "con_datos",
            "zona": zona, "resting": resting, "motivo": motivo, "fuente_key": "sistemas.fuente.corazon"}


def _nivel01_vo2(cambio: float, cfg: dict) -> float:
    return max(0.0, min(1.0, cfg["vo2_estable"] + (cambio / cfg["vo2_rango_ml_kg_min"]) * (1 - cfg["vo2_estable"])))


def _pulmones(datos: Datos, dias: int, *, historia: bool = False) -> dict:
    cfg = MODELO_SISTEMAS["pulmones"]
    inicio, fin = _ventana(datos.day, dias)
    puntos = sorted((dia, v) for dia, v in datos.vo2max_series.items() if inicio <= dia <= fin)
    vo2 = None
    if len(puntos) >= 2:
        primero, ultimo = puntos[0][1], puntos[-1][1]
        vo2 = {"inicio": primero, "fin": ultimo, "cambio": ultimo - primero}

    zonas_tot = _zona_minutos_ventana(datos, dias)
    zona2 = None
    if zonas_tot is not None:
        zona2 = {"minutos_semana": _promedio_semanal(zonas_tot[2], dias), "referencia": cfg["zona2_semanal_min"]}

    if vo2 is None and zona2 is None:
        nivel = None
    else:
        partes = []
        if vo2 is not None:
            partes.append(_nivel01_vo2(vo2["cambio"], cfg))
        if zona2 is not None:
            partes.append(_nivel01_ratio(zona2["minutos_semana"], cfg["zona2_semanal_min"]))
        nivel = statistics.fmean(partes)

    return {"clave": "pulmones", "nivel": nivel, "estado": "sin_datos" if nivel is None else "con_datos",
            "vo2": vo2, "zona2": zona2, "fuente_key": "sistemas.fuente.pulmones"}


def _esqueleto(datos: Datos, dias: int, *, historia: bool = False) -> dict:
    """ruling 2's own two inputs: strength sessions/week and impact sessions/week. "No input" here
    means zero of EITHER kind in the window -- the honest gap for what this system tracks, never
    "zero activity rows of any kind" (a quiet week that still logged a swim is a real zero, not a
    missing read)."""
    cfg = MODELO_SISTEMAS["esqueleto"]
    acts = _actividades_en_ventana(datos, dias)
    fuerza_n = sum(1 for a in acts if a["type"] == "strength_training")
    impacto_n = sum(1 for a in acts if a["type"] in IMPACTO_TIPOS)

    if fuerza_n == 0 and impacto_n == 0:
        return {"clave": "esqueleto", "nivel": None, "estado": "sin_datos", "fuerza": None, "impacto": None,
                "fuente_key": "sistemas.fuente.esqueleto"}

    fuerza = {"semanal": _promedio_semanal(fuerza_n, dias), "referencia": cfg["fuerza_semanal_ref"]}
    impacto = {"semanal": _promedio_semanal(impacto_n, dias), "referencia": cfg["impacto_semanal_ref"]}
    nivel = statistics.fmean([_nivel01_ratio(fuerza["semanal"], cfg["fuerza_semanal_ref"]),
                              _nivel01_ratio(impacto["semanal"], cfg["impacto_semanal_ref"])])
    return {"clave": "esqueleto", "nivel": nivel, "estado": "con_datos", "fuerza": fuerza, "impacto": impacto,
            "fuente_key": "sistemas.fuente.esqueleto"}


def _nervios(datos: Datos, dias: int, *, historia: bool = False) -> dict:
    """ruling 2's own three inputs -- sleep duration, overnight HRV, stress, each against the
    person's own baseline. Breathwork is NOT an input in v1 (BODY-GIRO-SISTEMAS-1-INV: it exists
    nowhere in this app yet) -- BODY-GIRO-SISTEMA-NERVIOS-RESPIRACION-1 names it as a follow-up."""
    sueno = _parte_baseline(datos, dias, "sleep_minutes", mejor_es_bajo=False, historia=historia)
    hrv = _parte_baseline(datos, dias, "hrv_last_night", mejor_es_bajo=False, historia=historia)
    estres = _parte_baseline(datos, dias, "stress_avg", mejor_es_bajo=True, historia=historia)
    partes = [p["nivel01"] for p in (sueno, hrv, estres) if p is not None]
    nivel = statistics.fmean(partes) if partes else None
    motivo = None
    if nivel is None:
        for metric in ("sleep_minutes", "hrv_last_night", "stress_avg"):
            motivo = _motivo_marcados(datos, dias, metric)
            if motivo is not None:
                break
    return {"clave": "nervios", "nivel": nivel, "estado": "sin_datos" if nivel is None else "con_datos",
            "sueno": sueno, "hrv": hrv, "estres": estres, "motivo": motivo,
            "fuente_key": "sistemas.fuente.nervios"}


_CALCULADORAS = {"corazon": _corazon, "pulmones": _pulmones, "esqueleto": _esqueleto, "nervios": _nervios}


def calcular(datos: Datos, capa: str, dias: int, *, historia: bool = False) -> dict:
    """`historia=True` (BODY-TENDENCIAS-COHERENCIA-1 ruling 3) replaces the baseline-compared
    parts' own reference with History's (the person's whole history before the last 30 days)
    instead of the ranged `max(dias, 30)`-days-before one -- Tendencias' own call for its r=all/
    month figure reading, `dias` still 30 either way (the judged period's own length never
    changes). Never set by Hoy's or Turnos' own periodo control: the same window reads the same
    reference everywhere else."""
    if capa not in _CALCULADORAS:
        raise ValueError(f"capa: unknown system {capa!r}")
    if dias not in VENTANAS:
        raise ValueError(f"dias: unknown window {dias!r}")
    return _CALCULADORAS[capa](datos, dias, historia=historia)


def calcular_todas_ventanas(datos: Datos, capas, *, historia_en: int | None = None) -> dict[int, dict[str, dict]]:
    """{dias: {capa: resultado}} for every window in VENTANAS, restricted to `capas` -- pure
    slicing of the one read `leer` already did, no further query. `historia_en` (30, Tendencias'
    own r=all/month call), when given, computes THAT one window's baseline-compared parts with
    `calcular`'s own `historia=True` -- every other window, and every other caller (Hoy, Turnos,
    `historia_en` left None), stays the ranged reference."""
    return {dias: {capa: calcular(datos, capa, dias, historia=(dias == historia_en)) for capa in capas}
            for dias in VENTANAS}
