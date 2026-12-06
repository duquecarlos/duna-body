"""Carlos's idea, relayed by the Personal desk 2026-11-22: "is basketball improving my cardio, and
what kind of game and preparation makes me play best?" -- BODY-PARTIDO-1, the session card. Pure
reads over a connection and a person id, no web imports, no t() -- body/rutas/entreno_sesion.py
formats and renders (the same split body/entreno_sesion.py and body/recuperacion.py already use).

BODY-PARTIDO-1-INV found: a session's own heart-rate curve, laps and heart-rate-zone breakdown are
already stored, per activity, in `activity_detail` (body/db.py's `detalle_actividad`,
DETALLE_KINDS) -- the parser truncates every 'detalle' sample to the minute on read
(garmin_adapter.py:874). Nothing here is specific to basketball or to one person: the same model
runs for any non-strength session that carries stored detail, against that same person's own
history of same-type (or, for Garmin's generic "other" bucket, same-name) sessions.

Every number below is an ESTIMATE, versioned (MODELO['version']), against the person's OWN
history, never a population table (docs/DESIGN.md rules 4, 5, 12).
"""
from __future__ import annotations

import json
import math
import statistics
from datetime import datetime, timedelta

from . import db, entreno_sesion, garmin_adapter

VERSION = "esfuerzo-v1"
MODELO = {
    "version": VERSION,
    # A minute counts as a hard effort only at or above this percentile of the session's own
    # per-minute heart rate (ruling 3).
    "percentil_pico": 80,
    # Two detected peaks closer together than this keep only the higher one (ruling 3).
    "separacion_min": 3,
    # The drop is HR(peak) - HR(peak + this many minutes) -- named so a later version can widen
    # the window without touching the code that reads it (ruling 3).
    "caida_minutos": 1,
    # Fewer measured drops than this and there is no honest recovery figure for the session
    # (ruling 3).
    "caidas_min": 3,
    # Fewer minutes of per-minute data than this and nothing is computed at all -- the honest gap
    # (ruling 3).
    "minutos_min": 10,
    # Below this fraction of the session's own minutes actually covered by stored samples, the
    # same honest gap applies (ruling 3).
    "cobertura_min": 0.6,
    # Three-way comparison bands, one per compared figure (ruling 5): within the band is "as
    # usual", outside it is "more"/"less" (or, for the recovery drop, "faster"/"slower").
    "banda_zona_alta_pts": 5,   # percentage points of the zones-4/5 share
    "banda_caida_ppm": 3,       # bpm, on the recovery drop
}

# Ruling 5: the SAME comparison pool entreno_sesion.comparaciones already selects. HISTORIAL_N/
# HISTORIAL_MIN are entreno_sesion.py's own named constants (entreno_sesion.py:22-23), read here
# rather than redefined, so one number still governs both.
HISTORIAL_N = entreno_sesion.HISTORIAL_N
HISTORIAL_MIN = entreno_sesion.HISTORIAL_MIN
HISTORIAL_CANDIDATAS = entreno_sesion.HISTORIAL_CANDIDATAS


def _contiguos(a: datetime, b: datetime) -> bool:
    """Ruling 2: two minutes are contiguous only when exactly one minute apart."""
    return b - a == timedelta(minutes=1)


def _percentil(valores: list[float], p: float) -> float:
    """Linear-interpolated percentile (the "inclusive" method) -- `valores` must be non-empty."""
    datos = sorted(valores)
    if len(datos) == 1:
        return datos[0]
    k = (len(datos) - 1) * p / 100
    f, c = math.floor(k), math.ceil(k)
    if f == c:
        return datos[int(k)]
    return datos[f] + (datos[c] - datos[f]) * (k - f)


def serie_por_minuto(muestras, start_local: str | None, duration_s: float | None) -> list[tuple[datetime, float]]:
    """Ruling 2: `muestras` (db.detalle_actividad's own 'detalle' tuples, already truncated to the
    minute on parse -- garmin_adapter.py:874) folded to one mean per minute, sorted by time,
    restricted to the activity's own window (start_local .. start_local + duration_s)."""
    if not muestras or not start_local or duration_s is None:
        return []
    inicio = datetime.fromisoformat(start_local)
    fin = inicio + timedelta(seconds=duration_s)
    por_minuto: dict[datetime, list[float]] = {}
    for t, v in muestras:
        dt = datetime.fromisoformat(t)
        if inicio <= dt <= fin:
            por_minuto.setdefault(dt, []).append(v)
    return sorted((dt, statistics.fmean(vs)) for dt, vs in por_minuto.items())


def esfuerzos(muestras, start_local: str | None, duration_s: float | None) -> dict:
    """Ruling 3: this session's own hard efforts (peaks) and the heart-rate drop in the minute(s)
    after each one. {"suficiente": False, ...} -- the honest gap, never a guess -- under
    MODELO['minutos_min'] minutes of data or under MODELO['cobertura_min'] coverage of the
    session's own span. Otherwise {"suficiente": True, "n_picos": int, "pico": float | None (the
    highest detected peak), "recuperacion": float | None (the median drop, only with at least
    MODELO['caidas_min'] measured ones)}."""
    serie = serie_por_minuto(muestras, start_local, duration_s)
    total_min = (duration_s or 0) / 60
    cobertura = len(serie) / total_min if total_min else 0.0
    if len(serie) < MODELO["minutos_min"] or cobertura < MODELO["cobertura_min"]:
        return {"suficiente": False, "n_picos": 0, "pico": None, "recuperacion": None}

    umbral = _percentil([v for _, v in serie], MODELO["percentil_pico"])
    candidatas = []
    for i, (t, v) in enumerate(serie):
        if v < umbral:
            continue
        if i > 0 and _contiguos(serie[i - 1][0], t) and not (v > serie[i - 1][1]):
            continue
        if i + 1 < len(serie) and _contiguos(t, serie[i + 1][0]) and not (v >= serie[i + 1][1]):
            continue
        candidatas.append(i)

    separacion = timedelta(minutes=MODELO["separacion_min"])
    picos: list[tuple[int, datetime, float]] = []
    for i in candidatas:
        t, v = serie[i]
        if picos and (t - picos[-1][1]) < separacion:
            if v > picos[-1][2]:
                picos[-1] = (i, t, v)
        else:
            picos.append((i, t, v))

    caidas = []
    for i, t, v in picos:
        if i + 1 < len(serie):
            t2, v2 = serie[i + 1]
            if t2 - t == timedelta(minutes=MODELO["caida_minutos"]):
                caidas.append(v - v2)

    recuperacion = statistics.median(caidas) if len(caidas) >= MODELO["caidas_min"] else None
    pico = max((v for _, _, v in picos), default=None)
    return {"suficiente": True, "n_picos": len(picos), "pico": pico, "recuperacion": recuperacion}


def zonas(filas) -> dict | None:
    """Ruling 4: minutes per zone 1-5 and the zones-4/5 share, from the activity's own stored
    'zonas' detail (db.detalle_actividad's own (zone_number, seconds_in_zone, zone_low_bpm)
    tuples). None for an empty/never-stored marker -- no zone row, never a dict of zeros."""
    if not filas:
        return None
    minutos = {z: 0.0 for z in range(1, 6)}
    for zona_n, segundos, _low in filas:
        if zona_n in minutos:
            minutos[zona_n] += segundos / 60.0
    total = sum(minutos.values())
    alta = minutos[4] + minutos[5]
    return {"minutos": minutos, "total_min": total, "alta_min": alta,
            "alta_share": (alta / total) if total else None}


def _sesiones_comparables(conn, person_id: int, a: dict) -> list:
    """ORCH-CARLOS-DELEGATES-TIER-1-1 ruling 1: the SAME pool entreno_sesion.sesiones_anteriores
    already selects -- up to HISTORIAL_CANDIDATAS same-kind (ruling 4: same folded name for the
    generic "other" bucket) sessions that started strictly before this one, newest first. Shared
    with entreno_sesion.comparaciones rather than replicated (entreno_sesion.py is in THIS slice's
    touches, unlike the one that first wrote this function) -- tests/test_esfuerzo_sesion.py still
    proves both read the identical pool."""
    return entreno_sesion.sesiones_anteriores(conn, person_id, a, "source, source_id, duration_s")


def historial(conn, person_id: int, a: dict) -> dict:
    """Ruling 2/3: the median, per figure, over the newest HISTORIAL_N EARLIER comparable sessions
    (_sesiones_comparables) that actually carry it -- zones-4/5 share, recovery drop -- None under
    HISTORIAL_MIN, plus `"n"`: how many backed each median (honest counts, returned rather than
    recomputed by a caller). ORCH-CARLOS-DELEGATES-TIER-1-1 ruling 1: the session peak-minute heart
    rate is no longer one of them (the page's own max-HR comparison already covers that ground,
    with the watch's own true max rather than this model's per-minute mean). Read in ONE query
    against activity_detail, grouped by `source` (normally one group, since every Garmin activity
    shares the same source) rather than through db.detalle_actividad per session (ruling 8: up to
    HISTORIAL_CANDIDATAS sessions x 2 kinds would otherwise be one query each) -- parsed with the
    adapter's own parsers (garmin_adapter.parse_activity_hr_series/parse_hr_zones), the same
    db.detalle_actividad precedent (db.py:3086) without its per-activity query."""
    sin_comparacion = {"zona_alta": None, "caida": None, "n": {"zona_alta": 0, "caida": 0}}
    filas = _sesiones_comparables(conn, person_id, a)
    if not filas:
        return sin_comparacion

    por_fuente: dict[str, list[str]] = {}
    for f in filas:
        por_fuente.setdefault(f["source"], []).append(f["source_id"])
    detalle_por_id: dict[tuple[str, str], list] = {}
    for source, ids in por_fuente.items():
        placeholders = ",".join("?" * len(ids))
        rows = conn.execute(
            f"SELECT activity_source_id AS source_id, kind, payload FROM activity_detail WHERE "
            f"person_id = ? AND activity_source = ? AND kind IN ('detalle', 'zonas') AND "
            f"activity_source_id IN ({placeholders})",
            (person_id, source, *ids)).fetchall()
        for r in rows:
            detalle_por_id.setdefault((source, r["source_id"]), []).append(r)

    if not detalle_por_id:
        return sin_comparacion
    zona_persona = db.person(conn, person_id)["timezone"]

    # Ruling 2: filas is newest-earlier-first (entreno_sesion.sesiones_anteriores) -- appending in
    # that same order, skipping a session that does not carry the figure, is what makes the first
    # HISTORIAL_N entries of each list below the newest HISTORIAL_N earlier sessions carrying it.
    alta_vals, caida_vals = [], []
    for f in filas:
        rows = detalle_por_id.get((f["source"], f["source_id"]))
        if not rows:
            continue
        muestras = zonas_filas = ()
        for r in rows:
            payload = json.loads(r["payload"])
            if r["kind"] == "detalle":
                muestras = garmin_adapter.parse_activity_hr_series(payload, zona_persona)
            else:
                zonas_filas = garmin_adapter.parse_hr_zones(payload)
        if muestras:
            esf = esfuerzos(muestras, f["start_local"], f["duration_s"])
            if esf["suficiente"] and esf["recuperacion"] is not None:
                caida_vals.append(esf["recuperacion"])
        if zonas_filas:
            z = zonas(zonas_filas)
            if z is not None and z["alta_share"] is not None:
                alta_vals.append(z["alta_share"])

    alta_vals, caida_vals = alta_vals[:HISTORIAL_N], caida_vals[:HISTORIAL_N]

    def _mediana(vals: list[float]) -> float | None:
        return statistics.median(vals) if len(vals) >= HISTORIAL_MIN else None

    return {"zona_alta": _mediana(alta_vals), "caida": _mediana(caida_vals),
            "n": {"zona_alta": len(alta_vals), "caida": len(caida_vals)}}


def clasifica(actual: dict, habituales: dict) -> dict:
    """Ruling 5: each figure's own three-way code against its own MODELO band -- "mas" (more/
    higher/faster), "menos" (less/lower/slower), "igual" inside the band, None when either side is
    missing."""
    def _codigo(valor, habitual, banda):
        if valor is None or habitual is None:
            return None
        diff = valor - habitual
        if diff > banda:
            return "mas"
        if diff < -banda:
            return "menos"
        return "igual"

    zona_alta_pct = actual.get("zona_alta") * 100 if actual.get("zona_alta") is not None else None
    zona_alta_habitual_pct = habituales["zona_alta"] * 100 if habituales["zona_alta"] is not None else None
    return {
        "zona_alta": _codigo(zona_alta_pct, zona_alta_habitual_pct, MODELO["banda_zona_alta_pts"]),
        "caida": _codigo(actual.get("caida"), habituales["caida"], MODELO["banda_caida_ppm"]),
    }


def tarjeta(conn, person_id: int, a: dict) -> dict | None:
    """Ruling 1/6: everything the per-session page's effort card needs, read through
    db.detalle_actividad only -- None when this activity has no stored 'detalle' or 'zonas' at
    all, the card's own presence gate (ruling 6): the page is then unchanged. Ruling 3: `n` carries
    `historial`'s own honest counts through, unrecomputed, for the page and the assistant alike."""
    muestras = db.detalle_actividad(conn, person_id, a["source"], a["source_id"], "detalle")
    zonas_filas = db.detalle_actividad(conn, person_id, a["source"], a["source_id"], "zonas")
    if not muestras and not zonas_filas:
        return None
    esf = esfuerzos(muestras, a["start_local"], a["duration_s"])
    zon = zonas(zonas_filas)
    actual = {
        "zona_alta": zon["alta_share"] if zon is not None else None,
        "caida": esf["recuperacion"] if esf["suficiente"] else None,
    }
    habituales = historial(conn, person_id, a)
    return {
        "tiene_detalle": bool(muestras), "esfuerzos": esf, "zonas": zon,
        "clasificacion": clasifica(actual, habituales), "n": habituales["n"],
    }


def curva_actividad(conn, person_id: int, a: dict, sets: list[dict], zona: str) -> dict | None:
    """BODY-ENTRENO-MATCH-VENTANA-1 ruling 1: the activity's own per-minute series (ruling 2 of
    BODY-PARTIDO-1), in entreno_sesion.curva's own shape (puntos/inicio/fin/min/max) -- for the
    page's existing _curva_svg when the day-level series is absent. `sets` now gets the SAME
    per-set annotation entreno_sesion.curva gives the day-level series, through the SAME shared
    matcher (entreno_sesion.anota_ventanas) and the SAME clock check (entreno_sesion.ajusta_reloj)
    -- this fallback curve no longer discards it. `picos`/`caidas` stay empty, and `reloj` reads
    "incoherente", when that check fails; `sets` is [] for a non-strength session (nothing to
    annotate), the curve itself unaffected either way."""
    if not a["start_local"] or a["duration_s"] is None:
        return None
    muestras = db.detalle_actividad(conn, person_id, a["source"], a["source_id"], "detalle")
    serie = serie_por_minuto(muestras, a["start_local"], a["duration_s"])
    if not serie:
        return None
    reloj, sets_reloj = entreno_sesion.ajusta_reloj(sets, a["start_local"], a["duration_s"], zona)
    if reloj == "incoherente":
        anotado = {"picos": {}, "caidas": {}}
    else:
        anotado = entreno_sesion.anota_ventanas(serie, sets_reloj)
    inicio = datetime.fromisoformat(a["start_local"])
    return {
        "puntos": serie, "inicio": inicio, "fin": inicio + timedelta(seconds=a["duration_s"]),
        "min": min(v for _, v in serie), "max": max(v for _, v in serie),
        "picos": anotado["picos"], "caidas": anotado["caidas"], "reloj": reloj,
        "sets": entreno_sesion.sin_horas_ambiguas(sets) if reloj == "incoherente" else sets_reloj,
    }


def ventana_sets(conn, person_id: int, zona: str, a: dict, sets: list[dict]) -> dict:
    """BODY-ENTRENO-MATCH-VENTANA-1 ruling 1/2/5: the ONE call both the session page
    (body/rutas/entreno_sesion.py) and the assistant's leer_entreno
    (body/agente/herramientas.py) make to learn which stored curve backs this session's per-set
    window -- the day-level intradia_fc series when it covers the session, else the activity's
    own stored curve, never a second match of either. {"ventana_fuente":
    "intradia"|"actividad"|"ninguna", "reloj": "local"|"gmt"|"incoherente"|None, "curva": dict|
    None (entreno_sesion.curva's own shape), "sets": the sets safe to display (start_local
    corrected under "gmt", cleared under "incoherente" so no shading or clock text draws from an
    untrustworthy time)}. Ruling 2(c): "incoherente" always forces `ventana_fuente` to "ninguna",
    whichever source the curve itself came from -- a clock that cannot be trusted never backs a
    per-set window, even when the line itself still draws."""
    curva_ctx = entreno_sesion.curva(conn, person_id, a["day"], zona, a["start_local"], a["duration_s"], sets)
    fuente = "intradia" if curva_ctx is not None else None
    if curva_ctx is None:
        curva_ctx = curva_actividad(conn, person_id, a, sets, zona)
        if curva_ctx is not None:
            fuente = "actividad"
    if curva_ctx is not None:
        reloj, sets_mostradas = curva_ctx["reloj"], curva_ctx["sets"]
    elif a["start_local"] and a["duration_s"] is not None:
        reloj, sets_reloj = entreno_sesion.ajusta_reloj(sets, a["start_local"], a["duration_s"], zona)
        sets_mostradas = entreno_sesion.sin_horas_ambiguas(sets) if reloj == "incoherente" else sets_reloj
    else:
        reloj, sets_mostradas = None, sets
    if reloj == "incoherente":
        fuente = None
    return {"ventana_fuente": fuente or "ninguna", "reloj": reloj, "curva": curva_ctx, "sets": sets_mostradas}
