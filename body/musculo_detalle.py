"""The muscle detail pop-up's own data (BODY-MUSCULO-DETALLE-1, ORCH-CARLOS-DELEGATES-TIER-1-1):
Carlos, 2 Dec morning, relayed by the desk (ledger BODY-RONDA-2026-12-02 A2) -- tap a muscle on the
figure and a centred pop-up shows its load, its history and recommendations (exercises, stretching).

BODY-MUSCULO-FOCO-1 (ORCH-CARLOS-DELEGATES-TIER-1-1): Carlos, 7 Dec, dictated to the desk --
"an additional animation and data shown when a specific muscle is selected, stats, metrics,
suggestions". `detalle()` now also answers "can I train it today" (`veredicto`), which OTHER
muscle groups are free to train right now (`libres_hoy`, read from every one of the figure's 19
regions at once), a 4-week trend, a recovery estimate and this week's training volume -- every one
of them a pure read over the same tables `_ejercicios`/`_historia` already read, or over
`musculo.compute_ventana`'s own result, never a second model.

Pure reads only, like body/musculo.py and body/sistemas.py: no web import, no `t()`. `detalle()` is
the one entry point; every number in its result is read from `musculo.compute`/`compute_ventana`
(never a second formula) or counted directly off `workout_set`/`activity`.
"""
from __future__ import annotations

import math
from datetime import date, datetime, time, timedelta

from . import anatomia, db, fechas, hogar_feed, musculo

# Every constant this module uses, together (the same promise musculo.MODELO already makes).
MODELO: dict[str, object] = {
    "version": "musculo-foco-v2",
    # The history chart's own span: this many rolling 7-day buckets, oldest first, the last one
    # always the 7 days ending on `dia` itself (BODY-MUSCULO-FOCO-2: every window on the panel
    # ends today, never a Monday-start calendar week that can sit partly in the future or leave a
    # just-trained day out of its own "this week"). `semanas4` is always this span's last 4.
    "semanas_historia": 8,
    # BODY-MUSCULO-FOCO-1: a 4-week block's own change against the 4 weeks before it reads as
    # "estable" (steady) inside +/- this percent, "sube"/"baja" (up/down) outside it.
    "tendencia_estable_pct": 10,
    # BODY-MUSCULO-FOCO-1 ruling 2 (the desk, 7 Dec): the cross-muscle "what else can I train today"
    # groups -- every one of anatomia.REGIONES' 19 muscles in exactly one group, front/back order
    # kept inside each group. A group is free when none of its own regions is recuperando/
    # sobrecargado (musculo_detalle._libres_hoy); the tapped region's own group is never offered.
    "grupos": {
        "empuje": ("pecho", "hombros", "triceps"),
        "tiron": ("dorsales", "espalda_alta", "deltoides_post", "biceps", "trapecio", "antebrazos", "cuello"),
        "core": ("abdomen", "oblicuos", "lumbares"),
        "piernas": ("gluteos", "cuadriceps", "aductores", "isquios", "gemelos", "tibiales"),
    },
}

# Ruling 1: one suggestion CODE per musculo.compute/compute_ventana state word -- data, never
# prose; the view turns it into a sentence through i18n (musculo.sugerencia.<code>). Kept exactly
# as BODY-MUSCULO-DETALLE-1 shipped it (ORCH-CARLOS-DELEGATES-TIER-1-1): the richer `sugerencias`
# list below is additive, read by the panel now; this single code stays for any other caller.
_SUGERENCIA_POR_ESTADO: dict[str, str] = {
    "subentrenado": "sumar_series",
    "en_rango": "mantener",
    "recuperando": "descansar",
    "sobrecargado": "descansar",
    "sin_datos": "registrar",
    "historial_corto": "registrar",
    "no_medido": "registrar",
}

# BODY-MUSCULO-FOCO-1: the three states a reading that answers nothing (never a real training
# judgement) -- `veredicto` reads "sin_lectura" for all three, `sugerencias` stops at "registrar"
# alone for all three, the SAME set _SUGERENCIA_POR_ESTADO already maps to "registrar".
_SIN_LECTURA: frozenset[str] = frozenset({"sin_datos", "historial_corto", "no_medido"})

_REGIONES_MUSCULO: frozenset[str] = frozenset(r["clave"] for r in anatomia.REGIONES if r["tipo"] == "musculo")


def _inversa_ejercicios(region: str) -> list[tuple[str, float]]:
    """Ruling 1: the inverse of anatomia.EJERCICIO_REGIONES for `region` -- every (clave, peso)
    whose map names it with a weight above zero, main (1.0) movers before secondary (0.5) ones;
    ties keep EJERCICIO_REGIONES' own dict order (a stable sort), never set-iteration order."""
    pares = [(clave, mapa[region]) for clave, mapa in anatomia.EJERCICIO_REGIONES.items()
             if mapa.get(region, 0) > 0]
    pares.sort(key=lambda par: -par[1])
    return pares


def _ultima_vez_por_categoria(conn, person_id: int) -> dict[str, str]:
    """The last day this person logged an active, not-excluded set of each categoria they have
    ever used -- ONE statement (a GROUP BY on the effective category), never one query per
    exercise. Raw category spellings are normalized and folded together (the later/newer of two
    spellings for the same normalized key wins, ISO dates compare correctly as strings)."""
    filas = conn.execute(
        "SELECT (CASE WHEN w.corrected_by_person THEN w.person_category ELSE w.garmin_category END) "
        "AS categoria, MAX(a.day) AS ultimo "
        "FROM workout_set w JOIN activity a ON a.person_id = w.person_id AND a.source = w.activity_source "
        "AND a.source_id = w.activity_source_id "
        "WHERE w.person_id = ? AND a.estado_sesion = 'completa' AND "
        "(CASE WHEN w.corrected_by_person THEN 'active' ELSE w.set_type END) = 'active' "
        "AND w.excluded_by_person = 0 "
        "GROUP BY categoria",
        (person_id,),
    ).fetchall()
    out: dict[str, str] = {}
    for f in filas:
        if not f["categoria"]:
            continue
        clave = anatomia.normalizar_categoria(f["categoria"])
        if clave not in out or f["ultimo"] > out[clave]:
            out[clave] = f["ultimo"]
    return out


def _ejercicios(conn, person_id: int, region: str) -> list[dict]:
    pares = _inversa_ejercicios(region)
    if not pares:
        return []
    ultimas = _ultima_vez_por_categoria(conn, person_id)
    return [{"clave": clave, "peso": peso, "ultima_vez": ultimas.get(clave)} for clave, peso in pares]


def _historia(conn, person_id: int, region: str, dia: date, objetivo_series: float | None) -> tuple[dict, str | None]:
    """Weekly effective sets for `region` over MODELO["semanas_historia"] rolling 7-day buckets,
    oldest first, the last one always d-6..d (BODY-MUSCULO-FOCO-2: every window on the panel ends
    today, never a Monday-start calendar week -- the SAME bucket shape `_tendencia`'s trend
    sentence and `_volumen`'s 4-week average now read too, so a session never falls on the wrong
    side of a calendar boundary a rolling window would have caught). A zero bucket is kept as 0 --
    one musculo.series_por_dia call over the whole span, never one per bucket. `objetivo` is the
    SAME weekly target the figure's own Estado already carries (musculo.compute/compute_ventana), a
    flat reference line, never a second read. BODY-MUSCULO-FOCO-1: also returns the last local day
    this span saw an effective set for `region` (None for none) -- walking the same span in date
    order, so "last write wins" is also "latest day wins", with no second read of `conteos`."""
    n = MODELO["semanas_historia"]
    inicio_total = dia - timedelta(days=7 * n - 1)
    conteos = musculo.series_por_dia(conn, person_id, inicio_total, dia)
    semanas = []
    ultima: str | None = None
    for i in range(n):
        fin_bucket = dia - timedelta(days=7 * (n - 1 - i))
        inicio_bucket = fin_bucket - timedelta(days=6)
        total = 0.0
        for offset in range(7):
            dia_iso = (inicio_bucket + timedelta(days=offset)).isoformat()
            c = conteos.get(dia_iso, {}).get(region, 0)
            total += c
            if c:
                ultima = dia_iso
        semanas.append({"semana": inicio_bucket.isoformat(), "series": total})
    return {"semanas": semanas, "objetivo": objetivo_series}, ultima


def _tendencia(semanas: list[dict]) -> dict:
    """BODY-MUSCULO-FOCO-1: the last 4 weeks' own sum against the 4 weeks before them, read off the
    SAME 8-week `historia` span (never a second musculo.series_por_dia call). `cambio_pct` is None
    when the earlier block carries no series at all (nothing to compare a percent against)."""
    actual = sum(s["series"] for s in semanas[-4:])
    anterior = sum(s["series"] for s in semanas[-8:-4])
    if anterior == 0:
        return {"actual": actual, "anterior": anterior, "cambio_pct": None,
                "palabra": "estable" if actual == 0 else "sube"}
    cambio_pct = (actual - anterior) / anterior * 100
    if abs(cambio_pct) <= MODELO["tendencia_estable_pct"]:
        palabra = "estable"
    elif cambio_pct > 0:
        palabra = "sube"
    else:
        palabra = "baja"
    return {"actual": actual, "anterior": anterior, "cambio_pct": cambio_pct, "palabra": palabra}


def _recuperacion(conn, person_id: int, region: str, ultima: str | None, d: date) -> dict:
    """BODY-MUSCULO-FOCO-1 (desk review 7 Dec, item 3): the 48h recovery window ALONE, read off the
    last session that actually trained `region` -- never widened for the region being overloaded
    (that is `veredicto`'s own `solo_suave`, not a later recovery day). `desde` is the last such
    session's own END (start_local + duration_s, both read off the SAME `activity`/`workout_set`
    rows `musculo.series_por_dia` already reads) plus `musculo.MODELO["horas_recuperacion"]`; a
    session with no computable end -- or no activity at all on `ultima` carrying a counted set for
    this region -- falls back to `ultima`'s own local day end (23:59), so the whole day counts
    rather than a guessed hour. `lista` compares `desde` against `d`'s own local end of day (this
    module reads `dia` as "the day being viewed", never the wall clock -- the same as every other
    pure read here)."""
    horas = musculo.MODELO["horas_recuperacion"]
    if ultima is None:
        return {"lista": True, "desde": None}
    filas = conn.execute(
        "SELECT * FROM activity WHERE person_id = ? AND day = ? AND estado_sesion = 'completa'",
        (person_id, ultima)).fetchall()
    merged = db.merge_linked_training(filas)
    fin_sesion: datetime | None = None
    if merged:
        ids = [a["sets_source_id"] for a in merged]
        placeholders = ",".join("?" * len(ids))
        sets = conn.execute(
            f"SELECT activity_source_id, set_type, corrected_by_person, excluded_by_person, "
            f"garmin_category, person_category FROM workout_set WHERE person_id = ? AND "
            f"activity_source_id IN ({placeholders})", (person_id, *ids)).fetchall()
        con_region: set[str] = set()
        for s in sets:
            corrected = bool(s["corrected_by_person"])
            if (("active" if corrected else s["set_type"]) != "active") or bool(s["excluded_by_person"]):
                continue
            cat = s["person_category"] if corrected else s["garmin_category"]
            if not cat:
                continue
            mapa = anatomia.EJERCICIO_REGIONES.get(anatomia.normalizar_categoria(cat), {})
            if mapa.get(region, 0) > 0:
                con_region.add(s["activity_source_id"])
        for a in merged:
            if a["sets_source_id"] not in con_region:
                continue
            inicio = fechas.instante_local(a["start_local"]) if a["start_local"] else None
            if inicio is None or a["duration_s"] is None:
                continue
            fin = inicio + timedelta(seconds=a["duration_s"])
            if fin_sesion is None or fin > fin_sesion:
                fin_sesion = fin
    if fin_sesion is None:
        fin_sesion = datetime.combine(date.fromisoformat(ultima), time(23, 59))
    desde = fin_sesion + timedelta(hours=horas)
    tope = datetime.combine(d, time(23, 59, 59))
    return {"lista": desde <= tope, "desde": desde.isoformat()}


def _veredicto(estado_palabra: str, recuperacion: dict) -> dict:
    """BODY-MUSCULO-FOCO-1 (desk review 7 Dec, item 1): "can I train it today", in precedence
    order -- `recuperando`, or `sobrecargado` still inside the 48h recovery window, answers
    `descansar_hasta`; `sobrecargado` past that window answers `solo_suave` (light work only,
    never a later recovery day -- item 3); `subentrenado`/`en_rango` answer `listo`; a reading that
    judges nothing (sin_datos/historial_corto/no_medido) answers `sin_lectura`."""
    if estado_palabra == "recuperando" or (estado_palabra == "sobrecargado" and not recuperacion["lista"]):
        return {"codigo": "descansar_hasta", "desde": recuperacion["desde"]}
    if estado_palabra == "sobrecargado":
        return {"codigo": "solo_suave"}
    if estado_palabra in ("subentrenado", "en_rango"):
        return {"codigo": "listo"}
    return {"codigo": "sin_lectura"}


def _libres_hoy(estados: dict[str, "musculo.Estado"], region: str) -> list[str]:
    """BODY-MUSCULO-FOCO-1 (desk review 7 Dec, item 2): the muscle GROUPS free to train today,
    read from every one of the figure's 19 regions at once (`estados`, the SAME
    musculo.compute_ventana result `detalle()` already computed for the tapped region alone) --
    never one region's own reading. A group is free when none of its regions is recuperando or
    sobrecargado; the tapped region's own group is never offered back."""
    grupos: dict[str, tuple[str, ...]] = MODELO["grupos"]
    grupo_de_region = next((g for g, miembros in grupos.items() if region in miembros), None)
    libres = []
    for g, miembros in grupos.items():
        if g == grupo_de_region:
            continue
        if all(estados[m].estado not in ("recuperando", "sobrecargado") for m in miembros):
            libres.append(g)
    return libres


def _sugerencias(conn, person_id: int, region: str, d: date, estado: dict, libres_hoy: list[str],
                  ejercicios: list[dict], recuperacion: dict, nunca_entrenado: bool = False) -> list[dict]:
    """BODY-MUSCULO-FOCO-1: 1-3 CODES with their own params, data never prose (ruling 1 of
    BODY-MUSCULO-DETALLE-1 stands) -- by state first (a region with no reading stops at
    `registrar` alone), then the longest-forgotten main-mover exercise, then a free shift day,
    then a stretch when the list is still short and the state calls for rest.

    BODY-MUSCULO-FOCO-2 (defect 4): a region with a reading (subentrenado/en_rango, since a global
    `hay_datos` can be true while THIS region's own exercises were never logged) but `nunca_
    entrenado` -- no exercise this region's own list names has ever been logged, by anyone's own
    unbounded history -- gets `empezar` instead of `ejercicio_olvidado`: naming the first one or two
    exercises `ejercicios` itself already orders main-movers-first, never "never logged" repeated
    once per row AND once more in this suggestion."""
    palabra = estado["estado"]
    if palabra in _SIN_LECTURA:
        return [{"codigo": "registrar"}]

    objetivo_efectivo = estado["objetivo_series"] if estado["objetivo_series"] is not None else estado["base_semanal"]
    out: list[dict] = []
    if palabra == "subentrenado":
        item = {"codigo": "sumar_series"}
        if objetivo_efectivo is not None:
            faltan = math.ceil(objetivo_efectivo - estado["series"])
            if faltan > 0:
                item["faltan"] = faltan
        out.append(item)
    elif palabra == "sobrecargado":
        item = {"codigo": "bajar_a"}
        if objetivo_efectivo is not None:
            item["objetivo"] = objetivo_efectivo
        out.append(item)
    elif palabra == "recuperando":
        if libres_hoy:
            out.append({"codigo": "entrenar_otro", "grupos": libres_hoy})
    elif palabra == "en_rango":
        item = {"codigo": "mantener"}
        if objetivo_efectivo is not None:
            faltan = math.ceil(objetivo_efectivo - estado["series"])
            if faltan > 0:
                item["faltan"] = faltan
        out.append(item)

    if palabra in ("subentrenado", "en_rango"):
        if nunca_entrenado and ejercicios:
            item = {"codigo": "empezar", "a": ejercicios[0]["clave"]}
            if len(ejercicios) > 1:
                item["b"] = ejercicios[1]["clave"]
            out.append(item)
        else:
            principales = [e for e in ejercicios if e["peso"] == 1.0]
            if principales:
                elegido = min(principales, key=lambda e: (e["ultima_vez"] is not None, e["ultima_vez"] or ""))
                item = {"codigo": "ejercicio_olvidado", "clave": elegido["clave"]}
                if elegido["ultima_vez"]:
                    item["dias"] = (d - date.fromisoformat(elegido["ultima_vez"])).days
                out.append(item)

    desde_dt = datetime.fromisoformat(recuperacion["desde"]) if recuperacion["desde"] else None
    dia_turno = _dia_turno(conn, person_id, d, desde_dt)
    if dia_turno is not None:
        out.append({"codigo": "dia_turno", "dia": dia_turno})

    if len(out) < 3 and palabra in ("sobrecargado", "recuperando"):
        estiramientos = anatomia.ESTIRAMIENTOS.get(region, ())
        if estiramientos:
            out.append({"codigo": "estiramiento", "clave": estiramientos[0]})

    return out


def _dia_turno(conn, person_id: int, d: date, piso: datetime | None) -> str | None:
    """BODY-MUSCULO-FOCO-1: the first of the next 7 days with no night shift, not the day after
    one either (`entreno_calendario.py`'s own "first row of the day wins" reading of a shift's
    kind, same idiom), and on/after `piso` (`recuperacion`'s own `desde`, or `d` itself with none)
    -- None when the person logs no shift at all in that span (hogar_feed.turnos_rango, a pure
    read, never body/rutas/turnos.py)."""
    hasta = d + timedelta(7)
    filas = hogar_feed.turnos_rango(conn, person_id, (d + timedelta(1)).isoformat(), hasta.isoformat())
    if not filas:
        return None
    contexto = hogar_feed.turnos_rango(conn, person_id, d.isoformat(), hasta.isoformat())
    kind_por_dia: dict[str, str] = {}
    for f in contexto:
        kind_por_dia.setdefault(f["day"], f["kind"])  # first row of the day wins
    tope_piso = piso.date() if piso is not None else d
    for i in range(1, 8):
        candidato = d + timedelta(i)
        if candidato < tope_piso:
            continue
        if kind_por_dia.get(candidato.isoformat()) == "night":
            continue
        if kind_por_dia.get((candidato - timedelta(1)).isoformat()) == "night":
            continue
        return candidato.isoformat()
    return None


def _volumen(conn, person_id: int, region: str, d: date, dias: int) -> dict | None:
    """BODY-MUSCULO-FOCO-1: this window's and the 4-week average's training volume for `region` --
    weight_kg x reps x the exercise's own region weight, active/not-excluded sets, the person's
    own correction first (the same CASE pattern `_ultima_vez_por_categoria` already uses), a
    watch set's weight converted to kilograms by its unit (db._peso_kg_de_reloj, the SAME
    conversion `db.exercise_sets` already applies for display). None when nothing in the span
    carries a weight at all; a set missing weight or reps counts in `sets_sin_peso` only.

    BODY-MUSCULO-FOCO-1-M: `ventana` reads the SAME window the tile carries (the last `dias` days
    ending at `d`). At dias==7 it is the plain total; at 30/90 it is that total divided by dias/7,
    the SAME weekly-average divisor `musculo.compute_ventana` already uses for a region's own
    window reading.

    BODY-MUSCULO-FOCO-2: `promedio4` is now the SAME rolling 28 days ending at `d` `_historia`'s
    own last 4 buckets cover (d-27..d), divided by 4 -- never the Monday-start calendar weeks a
    rolling window could disagree with (a session on d-27 used to fall outside the calendar span
    the old grouping queried, reading 0 kg for a week that plainly had training). One query still
    serves both figures: it spans whichever of the two windows (the `dias` window or the 28 rolling
    days) reaches further back, and each row is tested against both inicio dates directly, never
    grouped by calendar week first."""
    pares = dict(_inversa_ejercicios(region))
    if not pares:
        return None
    ventana_inicio = d - timedelta(days=dias - 1)
    promedio4_inicio = d - timedelta(days=27)
    span_start = min(ventana_inicio, promedio4_inicio)
    rows = conn.execute(
        "SELECT a.day AS day, w.set_type, w.corrected_by_person, w.excluded_by_person, "
        "w.garmin_category, w.person_category, w.garmin_reps, w.person_reps, "
        "w.garmin_weight_value, w.garmin_weight_unit, w.person_weight_kg "
        "FROM workout_set w JOIN activity a ON a.person_id = w.person_id AND "
        "a.source = w.activity_source AND a.source_id = w.activity_source_id "
        "WHERE w.person_id = ? AND a.day BETWEEN ? AND ? AND a.estado_sesion = 'completa'",
        (person_id, span_start.isoformat(), d.isoformat())).fetchall()
    total_ventana = 0.0
    total_4sem = 0.0
    sets_sin_peso = 0
    tiene_peso = False
    for r in rows:
        corrected = bool(r["corrected_by_person"])
        if (("active" if corrected else r["set_type"]) != "active") or bool(r["excluded_by_person"]):
            continue
        cat_cruda = r["person_category"] if corrected else r["garmin_category"]
        if not cat_cruda:
            continue
        peso_region = pares.get(anatomia.normalizar_categoria(cat_cruda), 0)
        if peso_region <= 0:
            continue
        reps = r["person_reps"] if corrected else r["garmin_reps"]
        if corrected:
            peso_kg = r["person_weight_kg"]
        else:
            peso_kg, _ = db._peso_kg_de_reloj(r["garmin_weight_value"], r["garmin_weight_unit"])
        if peso_kg is None or reps is None:
            sets_sin_peso += 1
            continue
        tiene_peso = True
        carga = peso_kg * reps * peso_region
        dia_fila = date.fromisoformat(r["day"])
        if dia_fila >= ventana_inicio:
            total_ventana += carga
        if dia_fila >= promedio4_inicio:
            total_4sem += carga
    if not tiene_peso:
        return None
    return {
        "ventana": total_ventana if dias == 7 else total_ventana / (dias / 7),
        "promedio4": total_4sem / 4,
        "sets_sin_peso": sets_sin_peso,
    }


def detalle(conn, person_id: int, region: str, dia: str, dias: int) -> dict | None:
    """The whole pop-up's data for `region` as of `dia` (a local YYYY-MM-DD), over the figure's own
    `dias` window (7/30/90) -- None for a region that is not one of anatomia.REGIONES' 19 muscle
    keys. `estado` is read whole from musculo.compute_ventana (which returns compute()'s own result
    byte for byte when dias == 7), never a second formula. `estados` (every one of the 19 regions'
    own Estado, the SAME call) backs `libres_hoy`'s cross-muscle reading (BODY-MUSCULO-FOCO-1)."""
    if region not in _REGIONES_MUSCULO:
        return None
    d = date.fromisoformat(dia)
    estados = musculo.compute_ventana(conn, dia, person_id, dias)
    estado = estados[region]
    estado_dict = {
        "estado": estado.estado,
        "series": estado.series_7d,
        "base_semanal": estado.base_semanal,
        "objetivo_series": estado.objetivo_series,
        "base_tipo": estado.base_tipo,
        "dias_desde_ultima": estado.dias_desde_ultima,
    }
    historia, ultima = _historia(conn, person_id, region, d, estado.objetivo_series)
    semanas4 = historia["semanas"][-4:]
    ejercicios = _ejercicios(conn, person_id, region)
    recuperacion = _recuperacion(conn, person_id, region, ultima, d)
    libres_hoy = _libres_hoy(estados, region)
    # BODY-MUSCULO-FOCO-2 (defect 4): no exercise this region's own list names has ever been
    # logged (unbounded history, `_ejercicios`' own ultima_vez), and this bounded span agrees --
    # never just one of the two, since a set older than this span but still real would show up in
    # `ejercicios` alone.
    nunca_entrenado = bool(ejercicios) and all(e["ultima_vez"] is None for e in ejercicios) and ultima is None

    return {
        "region": region,
        "estado": estado_dict,
        "historia": historia,
        "semanas4": semanas4,
        "tendencia": _tendencia(historia["semanas"]),
        "ultima": ultima,
        "dias_desde": estado.dias_desde_ultima,
        "recuperacion": recuperacion,
        "volumen": _volumen(conn, person_id, region, d, dias),
        "veredicto": _veredicto(estado.estado, recuperacion),
        "libres_hoy": libres_hoy,
        "ejercicios": ejercicios,
        "nunca_entrenado": nunca_entrenado,
        "estiramientos": list(anatomia.ESTIRAMIENTOS.get(region, ())),
        "sugerencia": _SUGERENCIA_POR_ESTADO[estado.estado],
        "sugerencias": _sugerencias(conn, person_id, region, d, estado_dict, libres_hoy, ejercicios, recuperacion,
                                     nunca_entrenado),
    }
