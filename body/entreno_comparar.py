"""Carlos, 2 Dec, relayed by the desk (ledger BODY-RONDA-2026-12-02 A1, corrected the same day): a
comparison of each workout like the one each night of sleep already gets -- similar sessions (same
muscles or same type), last week and last month, around a shift, real numbers, one pattern -- and a
desk tool like comparar_noche; then, verbatim, "it doesn't have to be nightly, it has to be after
each workout, just like after each night of sleep" (BODY-ENTRENO-COMPARAR-1, ruling 0): computed ON
READ, exactly like noche_rasgos.comparar -- no table, no pull hook, no backfill. A workout that
lands is comparable the moment it is read; the desk calls `comparar_entreno` right after each
workout the same way it already calls `comparar_noche` after each night.

Pure reads over a connection and a person id -- no web imports, no t() -- the same split
noche_rasgos.py and body/fuerza_descansos.py already use; body/rutas/entreno_sesion.py formats and
renders, body/agente/herramientas.py registers the desk tool.

`comparar(conn, person_id, a) -> dict` ranks ONE already-stored activity (`a`, the same row shape
entreno_sesion's own functions take) against this SAME person's own EARLIER sessions, over four
pools, all built from entreno_sesion.sesiones_anteriores' own "earlier" rule and capped the SAME way
every other earlier-session pool in this app already is (HISTORIAL_N newest qualifying, scanned over
at most HISTORIAL_CANDIDATAS raw candidates -- entreno_sesion.py's own named constants, read here
rather than redefined):

  - `similares`: for a session with active, categorised sets, the earlier sessions (of the SAME
    type) whose own zone groups intersect this session's DOMINANT zone group -- the exact rule
    body/fuerza_descansos.py's own `_grupo_dominante`/zone-pool already applies for its rest
    comparison (BODY-FUERZA-DESCANSOS-1 ruling 1); duplicated here as `_grupo_dominante` below
    since that module is not this slice's own to touch and its own function is private (the same
    split body/rutas/entreno_sesion.py already keeps for a different pair of functions, its own
    `_recovery_line` docstring). For a session with no sets (or no categorised ones) -- any non-
    strength sport, or a strength session logged with no categoria -- `similares` falls back to
    the plain "same type" pool entreno_sesion.sesiones_anteriores already gives (same folded name
    for Garmin's generic "other" bucket, ruling 4 there).
  - `semana`/`mes`: the SAME `similares` pool, restricted to candidates whose own day falls in the
    7/30 local days strictly BEFORE the session's own day (never the session's own day itself) --
    a pure date filter over the already-built `similares` pool, no further statement.
  - `turno`: the SAME `similares` pool, restricted to candidates whose own day's shift context
    (read from contexto_dia.contexto_dias, the SAME bulk reader noche_rasgos.rasgos_rango already
    uses for its own `grupo` matching, over this session's day and every pool candidate's day in
    ONE statement) matches this session's own: the same shift `tipo`, and -- only when this
    session's own day itself carries a `dias_desde_ultimo_turno_noche` (the post-night recovery
    window turnos_costo.py's own `_turno_por_dia` keys a day by, BODY-ENTRENO-COMPARAR-1's own
    surface measurement) OR falls inside a `bloque_noche` run itself -- the same BUCKET of that
    distance: 0 (a night-block day itself), 1, or 2+ (`_bucket_turno` below, MODELO's own
    "turno_bucket_*" keys). `None` outright, for the whole pool, when this person has never
    imported shift data at all (`db.trabaja_turnos_si`, the same predicate every Turnos screen
    already reads by) -- never an honestly-empty pool standing in for "this person has no shifts".

Every figure the session actually carries (`_rasgos_de`, read fresh per session: the activity row's
own duration/avg_hr/max_hr/calories, esfuerzo_sesion's own zone-high share and one-minute recovery
drop when activity_detail is stored, and -- for a strength session -- descanso_mediana_s/
ratio_trabajo_descanso/volumen_kg READ from `fuerza_descansos.resumen` (BODY-FUERZA-DESCANSOS-1),
never a second formula for them) gets, per pool, the SAME percentile shape noche_rasgos.py's own
`comparar` already gives each of ITS features (`_entrada_rasgo` below, duplicated for the same
reason `_grupo_dominante` is: that module's own version is private) -- `{n, p25, p50, p75,
percentil}` once the pool clears noche_rasgos.MIN_NOCHES_PERCENTIL candidates, else the honest
`{n, motivo}`.

`patron` names at most ONE figure: among every figure with a percentile in its own `turno` pool
(falling back to `similares` when `turno` is None or too thin), the one furthest from the
50th-percentile median, ties broken by MODELO's own figure order, kept only when that distance
clears `PATRON_BANDA` (25 points, the same p25/p75 band noche_rasgos' own bands live at) -- `None`
when nothing clears it. No free text here: the module returns `{rasgo, pool, direccion, percentil,
n}` only, the sentence itself built from i18n keys in the view and the agent tool
(body/rutas/entreno_sesion.py / body/agente/herramientas.py), never baked in here.

Every number here is an ESTIMATE against this person's OWN history, never a population norm, never
advice (docs/DESIGN.md rules 4, 5, 12) -- the exact promise noche_rasgos.py's own module docstring
already states for the night side of this same idea.
"""
from __future__ import annotations

from datetime import date, timedelta

from . import anatomia, contexto_dia, db, entreno_sesion, esfuerzo_sesion, fuerza_descansos, noche_rasgos

VERSION = "entreno-comparar-v1"

MIN_PERCENTIL = noche_rasgos.MIN_NOCHES_PERCENTIL
HISTORIAL_N = entreno_sesion.HISTORIAL_N
HISTORIAL_CANDIDATAS = entreno_sesion.HISTORIAL_CANDIDATAS

VENTANA_SEMANA_DIAS = 7
VENTANA_MES_DIAS = 30

# The three `turno` buckets a day's own "distance since the last night shift" folds into (module
# docstring) -- 0 for a night-block day itself, 1 for the day right after, 2+ for anything further.
TURNO_BUCKET_0 = 0
TURNO_BUCKET_1 = 1
TURNO_BUCKET_2_MAS = 2

# How far from the 50th percentile (in points) a figure's own `turno`/`similares` rank must sit
# before `patron` names it -- the same p25/p75 band every other three-way comparison in this app
# (fuerza_descansos.MODELO, esfuerzo_sesion.MODELO) already uses, expressed here in percentile
# points since `_entrada_rasgo` ranks in percentiles, not in the figure's own unit.
PATRON_BANDA = 25

POOLES = ("similares", "semana", "mes", "turno")

# name -> (unit, source), in display AND tie-break order (ties in `patron` favour the figure that
# comes first here) -- a strength-only figure is still always present in this one fixed order, just
# never carrying a `valor` on a non-strength session (ruling 1's own "for each figure the session
# carries").
FIGURAS_FUERZA = ("descanso_mediana_s", "ratio_trabajo_descanso", "volumen_kg")
_FIGURAS_UNIDADES = {
    "duration_min": ("min", "activity"),
    "avg_hr": ("bpm", "activity"),
    "max_hr": ("bpm", "activity"),
    "calories": ("kcal", "activity"),
    "zona_alta_pct": ("%", "activity_detail:zonas"),
    "caida_1min_ppm": ("bpm", "activity_detail:detalle"),
    "descanso_mediana_s": ("s", "fuerza_descansos.resumen"),
    "ratio_trabajo_descanso": ("ratio", "fuerza_descansos.resumen"),
    "volumen_kg": ("kg", "fuerza_descansos.resumen"),
}
FIGURAS_ORDEN = tuple(_FIGURAS_UNIDADES)

MODELO = {
    "version": VERSION,
    "minimo_percentil": MIN_PERCENTIL,
    "historial_n": HISTORIAL_N,
    "historial_candidatas": HISTORIAL_CANDIDATAS,
    "ventana_semana_dias": VENTANA_SEMANA_DIAS,
    "ventana_mes_dias": VENTANA_MES_DIAS,
    "turno_bucket_0": TURNO_BUCKET_0,
    "turno_bucket_1": TURNO_BUCKET_1,
    "turno_bucket_2_mas": TURNO_BUCKET_2_MAS,
    "patron_banda_percentil": PATRON_BANDA,
    "figuras": dict(_FIGURAS_UNIDADES),
}


def _grupo_dominante(activos_reales: list[dict]) -> str | None:
    """Duplicated from body/fuerza_descansos.py's own `_grupo_dominante` (BODY-FUERZA-DESCANSOS-1
    ruling 1: the zone group with the most active sets, ties broken by anatomia.grupos_ordenados'
    own front-then-back order) -- see the module docstring for why this is a duplicate, not an
    import."""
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


def _activos_reales(conn, person_id: int, a: dict) -> list[dict]:
    sets = db.exercise_sets(conn, person_id, a["sets_source"], a["sets_source_id"])
    return [s for s in entreno_sesion.series_de_sets(sets) if not s["excluded_by_person"]]


def _rasgos_de(conn, person_id: int, a: dict) -> dict[str, float]:
    """Every one of FIGURAS_ORDEN this ONE session (the focal session or a pool candidate alike --
    both carry the same minimal shape: type/source/source_id/sets_source/sets_source_id/day/
    start_local/duration_s/avg_hr/max_hr/calories) actually carries -- read fresh per session, the
    same per-candidate cost body/fuerza_descansos.py's own `_comparacion` already pays for its own,
    narrower figure set."""
    out: dict[str, float] = {}
    if a.get("duration_s") is not None:
        out["duration_min"] = a["duration_s"] / 60
    if a.get("avg_hr") is not None:
        out["avg_hr"] = a["avg_hr"]
    if a.get("max_hr") is not None:
        out["max_hr"] = a["max_hr"]
    if a.get("calories") is not None:
        out["calories"] = a["calories"]

    zonas_filas = db.detalle_actividad(conn, person_id, a["source"], a["source_id"], "zonas")
    zon = esfuerzo_sesion.zonas(zonas_filas)
    if zon is not None and zon["alta_share"] is not None:
        out["zona_alta_pct"] = zon["alta_share"] * 100

    muestras = db.detalle_actividad(conn, person_id, a["source"], a["source_id"], "detalle")
    esf = esfuerzo_sesion.esfuerzos(muestras, a.get("start_local"), a.get("duration_s"))
    if esf["suficiente"] and esf["recuperacion"] is not None:
        out["caida_1min_ppm"] = esf["recuperacion"]

    if a.get("type") == fuerza_descansos.TIPO_FUERZA:
        resumen_f = fuerza_descansos.resumen(conn, person_id, a)
        if resumen_f is not None:
            for k in FIGURAS_FUERZA:
                if resumen_f[k] is not None:
                    out[k] = resumen_f[k]
    return out


def _similares(conn, person_id: int, a: dict, dominante: str | None) -> list[dict]:
    """Ruling 1's own `similares` pool: the newest HISTORIAL_N earlier same-type sessions
    (entreno_sesion.sesiones_anteriores, scanned over at most HISTORIAL_CANDIDATAS raw rows) whose
    own zone groups intersect `dominante` -- or, when `dominante` is None (no categorised sets),
    every one of those same-type candidates, uncapped by zone. Each candidate is reduced to the
    minimal shape `_rasgos_de`/`_activos_reales` need -- `sets_source`/`sets_source_id` default to
    the row's own `source`/`source_id` (db.py's own fallback for an unlinked activity, body/
    fuerza_descansos.py's own `_comparacion` relies on the identical assumption for its candidates)."""
    columnas = "source, source_id, duration_s, avg_hr, max_hr, calories"
    candidatas = entreno_sesion.sesiones_anteriores(conn, person_id, a, columnas)
    pool: list[dict] = []
    for f in candidatas:
        if len(pool) >= HISTORIAL_N:
            break
        cand = {
            "type": a.get("type"), "source": f["source"], "source_id": f["source_id"],
            "sets_source": f["source"], "sets_source_id": f["source_id"],
            "day": f["day"], "start_local": f["start_local"], "duration_s": f["duration_s"],
            "avg_hr": f["avg_hr"], "max_hr": f["max_hr"], "calories": f["calories"],
        }
        if dominante is not None:
            grupos_f = anatomia.grupos_de_categorias(
                s["category"] for s in _activos_reales(conn, person_id, cand) if s["category"])
            if dominante not in grupos_f:
                continue
        pool.append(cand)
    return pool


def _en_ventana_dia(dia_candidata: str, dia_focal: str, dias: int) -> bool:
    desde = (date.fromisoformat(dia_focal) - timedelta(dias)).isoformat()
    return desde <= dia_candidata < dia_focal


def _distancia_turno_noche(turno: dict | None) -> int | None:
    """How many days this day sits from the last night-shift run, folded to a single axis:
    0 for a day that itself falls inside a `bloque_noche` run, `dias_desde_ultimo_turno_noche`
    (already 1 or more, turnos_costo.py's own `_turno_por_dia`) otherwise -- None when neither
    key is present (this day carries no post-night tracking at all)."""
    if not turno:
        return None
    if "bloque_noche" in turno:
        return 0
    if "dias_desde_ultimo_turno_noche" in turno:
        return turno["dias_desde_ultimo_turno_noche"]
    return None


def _bucket_turno(distancia: int | None) -> int | None:
    if distancia is None:
        return None
    if distancia <= 0:
        return TURNO_BUCKET_0
    if distancia == 1:
        return TURNO_BUCKET_1
    return TURNO_BUCKET_2_MAS


def _percentil_rango(ordenados: list[float], p: float) -> float:
    """Nearest-rank percentile, the SAME formula noche_rasgos.py's own `_percentil_rango` uses --
    duplicated here since that function is private there (module docstring)."""
    n = len(ordenados)
    idx = min(n - 1, max(0, round(p / 100 * (n - 1))))
    return ordenados[idx]


def _entrada_rasgo(valores: list[float], propio: float) -> dict:
    """noche_rasgos.comparar's own per-feature shape (that module's own `_entrada_rasgo`,
    duplicated here for the same reason `_grupo_dominante` is -- see the module docstring): `valor`
    is NOT repeated here (the caller already carries it once per rasgo, not once per pool)."""
    n = len(valores)
    if n < MIN_PERCENTIL:
        return {"n": n, "motivo": "pocas_sesiones"}
    ordenados = sorted(valores)
    menor_o_igual = sum(1 for v in ordenados if v <= propio)
    return {
        "n": n, "p25": _percentil_rango(ordenados, 25), "p50": _percentil_rango(ordenados, 50),
        "p75": _percentil_rango(ordenados, 75),
        "percentil": round(100 * (menor_o_igual - 1) / (n - 1), 1),
    }


def _patron(rasgos: dict[str, dict]) -> dict | None:
    mejor: tuple[str, str, dict] | None = None
    mejor_diff = -1.0
    for nombre in FIGURAS_ORDEN:
        entrada = rasgos.get(nombre)
        if entrada is None:
            continue
        turno = entrada.get("turno")
        pool_nombre = "turno" if (turno is not None and "percentil" in turno) else "similares"
        bloque = entrada[pool_nombre]
        if "percentil" not in bloque:
            continue
        diff = abs(bloque["percentil"] - 50)
        if diff > mejor_diff:
            mejor_diff = diff
            mejor = (nombre, pool_nombre, bloque)
    if mejor is None or mejor_diff < PATRON_BANDA:
        return None
    nombre, pool_nombre, bloque = mejor
    direccion = "mas" if bloque["percentil"] > 50 else "menos"
    return {"rasgo": nombre, "pool": pool_nombre, "direccion": direccion,
            "percentil": bloque["percentil"], "n": bloque["n"]}


def comparar(conn, person_id: int, a: dict) -> dict:
    """ORCH-CARLOS-DELEGATES-TIER-1-1, BODY-ENTRENO-COMPARAR-1 ruling 0: this ONE already-stored
    activity (`a`, the same row shape entreno_sesion's own functions take), ranked against this
    person's own earlier sessions over the four pools the module docstring names -- computed on
    read, no table, no pull hook, no backfill, so a workout freshly stored is comparable on the
    very next call. See the module docstring for the full contract."""
    activos = _activos_reales(conn, person_id, a)
    zonas = anatomia.grupos_ordenados(anatomia.grupos_de_categorias(
        s["category"] for s in activos if s["category"]))
    dominante = _grupo_dominante(activos)

    pool_similares = _similares(conn, person_id, a, dominante)
    figuras_pool = [_rasgos_de(conn, person_id, c) for c in pool_similares]

    idx_semana = [i for i, c in enumerate(pool_similares)
                  if _en_ventana_dia(c["day"], a["day"], VENTANA_SEMANA_DIAS)]
    idx_mes = [i for i, c in enumerate(pool_similares)
               if _en_ventana_dia(c["day"], a["day"], VENTANA_MES_DIAS)]

    dias_rango = sorted({c["day"] for c in pool_similares} | {a["day"]})
    contexto_por_dia = contexto_dia.contexto_dias(conn, person_id, dias_rango[0], dias_rango[-1])
    turno_focal = contexto_por_dia.get(a["day"], {}).get("turno")

    idx_turno: list[int] | None = None
    if db.trabaja_turnos_si(conn, person_id):
        focal_tipo = (turno_focal or {}).get("tipo")
        focal_bucket = _bucket_turno(_distancia_turno_noche(turno_focal))
        idx_turno = []
        for i, c in enumerate(pool_similares):
            turno_c = contexto_por_dia.get(c["day"], {}).get("turno")
            if (turno_c or {}).get("tipo") != focal_tipo:
                continue
            if focal_bucket is not None and _bucket_turno(_distancia_turno_noche(turno_c)) != focal_bucket:
                continue
            idx_turno.append(i)

    propias = _rasgos_de(conn, person_id, a)
    rasgos: dict[str, dict] = {}
    for nombre in FIGURAS_ORDEN:
        if nombre not in propias:
            continue
        propio = propias[nombre]

        def _valores(indices) -> list[float]:
            return [figuras_pool[i][nombre] for i in indices if nombre in figuras_pool[i]]

        rasgos[nombre] = {
            "valor": propio,
            "similares": _entrada_rasgo(_valores(range(len(pool_similares))), propio),
            "semana": _entrada_rasgo(_valores(idx_semana), propio),
            "mes": _entrada_rasgo(_valores(idx_mes), propio),
            "turno": None if idx_turno is None else _entrada_rasgo(_valores(idx_turno), propio),
        }

    return {
        "sesion": {"dia": a["day"], "tipo": a.get("type"), "zonas": zonas, "turno": turno_focal},
        "rasgos": rasgos,
        "patron": _patron(rasgos),
    }
