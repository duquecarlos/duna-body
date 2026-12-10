"""The training calendar (BODY-HISTORIA-ENTRENO-CALENDARIO-1): a month grid of done and planned
sessions, with night shifts underneath and each session's own muscles in their avatar state colour
-- Carlos's own words, relayed 30 Nov: "Body mock build as drawn and also connected with the 3d
avatar and its colours" (hub rule calendar-part-colour, posted 30 Nov).

Pure reads over a connection and a person id, no web imports, no `t()` -- the same split every
other data module here (body/history.py, body/horizonte.py) already follows; body/rutas/
entreno_calendario.py formats and renders. `mes()` reads each table ONCE for the whole padded grid
and `musculo.compute_ventana` ONCE for the whole month (never per day, never per session) -- the
SAME region states the page's own avatar figure shows, so a session's dots and the figure never
disagree. `dia()` is the day panel's own narrower read, scoped to one day.

Deviation from the spec's literal signature: both functions take an explicit `hoy` (defaulting to
`date.today()`) rather than reading the clock themselves -- this module has no access to a
person's timezone (that is `comun._today_local`, a web-layer helper), and "never today specially"
is this codebase's own rule for a pure data module; the route passes the person's own local today.

A done plan row (status='done', `ejercicios_json` not null) is folded into the day's own "done"
sessions only when that day carries NO watch/manual activity at all -- the same "linked once,
never twice" rule ruling 2 asks for, read here as "a day with an activity already has its own
record of what happened; a done plan row is only its own card when nothing else speaks for that
day." There is no column linking a specific plan row to a specific activity row, so this is a
day-level, not a session-level, match.
"""
from __future__ import annotations

import json
from datetime import date, timedelta

from . import anatomia, db, deportes, fechas, horizonte, musculo

_ORDEN_REGION = {r["clave"]: i for i, r in enumerate(anatomia.REGIONES)}


def _grid_range(anio: int, mes_n: int) -> tuple[date, date, date, date]:
    primero = date(anio, mes_n, 1)
    siguiente = date(anio + 1, 1, 1) if mes_n == 12 else date(anio, mes_n + 1, 1)
    ultimo = siguiente - timedelta(1)
    inicio_grid = fechas.lunes_de(primero)
    fin_grid = fechas.lunes_de(ultimo) + timedelta(6)
    return primero, ultimo, inicio_grid, fin_grid


def _familia(tipo: str | None, nombre: str | None, con_set: bool) -> str:
    """strength_training or a counted active set -> 'fuerza'; the SAME cardio recognition
    horizonte.py's own weekly-target reader uses (TIPOS_CARDIO, deportes.familia against
    FAMILIAS_CARDIO) -> 'cardio'; anything else (yoga, a sport outside both lists) -> 'otro'."""
    if tipo == "strength_training" or con_set:
        return "fuerza"
    if tipo in horizonte.TIPOS_CARDIO or deportes.familia(tipo, nombre) in horizonte.FAMILIAS_CARDIO:
        return "cardio"
    return "otro"


def _regiones_de_categorias(categorias) -> list[str]:
    vistas: set[str] = set()
    for c in categorias:
        if not c:
            continue
        mapa = anatomia.EJERCICIO_REGIONES.get(anatomia.normalizar_categoria(c), {})
        vistas |= {r for r, peso in mapa.items() if peso > 0}
    return sorted(vistas, key=lambda r: _ORDEN_REGION.get(r, len(_ORDEN_REGION)))


def _regiones_de_actividad(tipo: str | None) -> list[str]:
    grupos = musculo.ACTIVIDAD_GRUPOS.get(tipo, frozenset())
    return sorted(grupos, key=lambda r: _ORDEN_REGION.get(r, len(_ORDEN_REGION)))


def _con_estados(regiones: list[str], estados: dict) -> list[dict]:
    return [{"region": r, "estado": estados[r].estado if r in estados else "sin_datos"} for r in regiones]


def mes(conn, person_id: int, anio: int, mes_n: int, dias_ventana: int, *, hoy: date | None = None) -> dict:
    """One Monday-first grid for (anio, mes_n), padded with the adjacent months' own days -- each
    cell carrying its done sessions (watch/manual activities, deduplicated the same linked-pair way
    body/history.py's own `coverage()` already is), its still-open planned sessions, its night-shift
    flag, and the month's own counts (sessions, strength, cardio, planned) over the IN-MONTH days
    only. Bounded reads: one statement per table (activity, workout_set, plan, shift) for the WHOLE
    grid, plus one `musculo.compute_ventana` call for the whole figure -- never one per day."""
    hoy = hoy or date.today()
    primero, ultimo, inicio_grid, fin_grid = _grid_range(anio, mes_n)
    desde, hasta = inicio_grid.isoformat(), fin_grid.isoformat()

    filas_activity = conn.execute(
        "SELECT * FROM activity WHERE person_id = ? AND day BETWEEN ? AND ? AND estado_sesion = "
        "'completa' AND NOT (source = 'manual' AND source_id IN (SELECT vinculo_manual FROM activity "
        "WHERE person_id = ? AND vinculo_manual IS NOT NULL)) ORDER BY day, start_local",
        (person_id, desde, hasta, person_id),
    ).fetchall()
    por_dia_activity: dict[str, list] = {}
    for r in filas_activity:
        por_dia_activity.setdefault(r["day"], []).append(r)
    merged_por_dia: dict[str, list] = {}
    all_ids: list[str] = []
    for dia_iso, filas in por_dia_activity.items():
        merged = db.merge_linked_training(filas)
        merged_por_dia[dia_iso] = merged
        all_ids.extend(a["sets_source_id"] for a in merged)

    categorias_por_actividad: dict[str, list[str]] = {}
    con_set: dict[str, bool] = {}
    if all_ids:
        placeholders = ",".join("?" * len(all_ids))
        sets = conn.execute(
            f"SELECT activity_source_id, set_type, corrected_by_person, excluded_by_person, "
            f"garmin_category, person_category FROM workout_set WHERE person_id = ? AND "
            f"activity_source_id IN ({placeholders})",
            (person_id, *all_ids),
        ).fetchall()
        for s in sets:
            corrected = bool(s["corrected_by_person"])
            if (("active" if corrected else s["set_type"]) != "active") or bool(s["excluded_by_person"]):
                continue
            con_set[s["activity_source_id"]] = True
            cat = s["person_category"] if corrected else s["garmin_category"]
            if cat:
                categorias_por_actividad.setdefault(s["activity_source_id"], []).append(cat)

    por_dia_plan: dict[str, list] = {}
    for r in conn.execute(
        "SELECT * FROM plan WHERE person_id = ? AND day BETWEEN ? AND ? AND status != 'skipped' "
        "ORDER BY day, time", (person_id, desde, hasta),
    ):
        por_dia_plan.setdefault(r["day"], []).append(r)

    noche_por_dia: dict[str, bool] = {}
    for r in conn.execute(
        "SELECT day, kind FROM shift WHERE person_id = ? AND day BETWEEN ? AND ? ORDER BY day",
        (person_id, desde, hasta),
    ):
        noche_por_dia.setdefault(r["day"], r["kind"] == "night")  # first row of the day wins

    estados = musculo.compute_ventana(conn, hoy.isoformat(), person_id, dias_ventana)

    dias_out = []
    n_sesiones = n_fuerza = n_cardio = n_planeadas = 0
    d = inicio_grid
    while d <= fin_grid:
        day_iso = d.isoformat()
        en_mes = primero <= d <= ultimo
        sesiones = []
        for a in merged_por_dia.get(day_iso, []):
            cats = categorias_por_actividad.get(a["sets_source_id"], [])
            regiones = _regiones_de_categorias(cats) if cats else _regiones_de_actividad(a["type"])
            familia = _familia(a["type"], a["name"], con_set.get(a["sets_source_id"], False))
            # BODY-METAS-SEMANA-1: titulo/tipo stay split -- this module has no `t`, so a nameless
            # activity's raw type code is never folded into the display title here; the caller
            # (metas.py, rutas/entreno_calendario.py) labels it (known type -> translated label,
            # else the generic fallback), the same way hoy.py/entreno_sesion.py already do.
            sesiones.append({"kind": "done", "familia": familia, "titulo": a["name"], "tipo": a["type"],
                              "href": f"/day/{day_iso}/entreno/{a['source_id']}",
                              "regiones": _con_estados(regiones, estados)})
            if en_mes:
                n_sesiones += 1
                if familia == "fuerza":
                    n_fuerza += 1
                elif familia == "cardio":
                    n_cardio += 1

        planeadas = []
        tiene_actividad = bool(merged_por_dia.get(day_iso))
        for p in por_dia_plan.get(day_iso, []):
            if p["status"] == "done":
                if tiene_actividad or not p["ejercicios_json"]:
                    continue  # the day's own activity already speaks for it, or there is nothing to show
                cats = [e.get("categoria") for e in json.loads(p["ejercicios_json"])]
                sesiones.append({"kind": "done", "familia": "fuerza", "titulo": p["title"], "tipo": None,
                                  "href": None, "regiones": _con_estados(_regiones_de_categorias(cats), estados)})
                if en_mes:
                    n_sesiones += 1
                    n_fuerza += 1
                continue
            cats = [e.get("categoria") for e in json.loads(p["ejercicios_json"])] if p["ejercicios_json"] else []
            planeadas.append({"plan_id": p["id"], "titulo": p["title"], "time": p["time"], "status": p["status"],
                               "regiones": _con_estados(_regiones_de_categorias(cats), estados)})
            if en_mes:
                n_planeadas += 1

        dias_out.append({"day": day_iso, "en_mes": en_mes, "noche": noche_por_dia.get(day_iso, False),
                          "sesiones": sesiones, "planeadas": planeadas})
        d += timedelta(1)

    return {"anio": anio, "mes": mes_n, "dias": dias_out,
            "conteos": {"sesiones": n_sesiones, "fuerza": n_fuerza, "cardio": n_cardio, "planeadas": n_planeadas}}


def dia(conn, person_id: int, dia_iso: str) -> dict:
    """The day panel's own figures: each done session's duration, set count, volume (kg, the same
    reps*weight sum fuerza_descansos.resumen already uses), average heart rate, training effect
    (always None -- never stored by this app, an honest gap, not a guess) and its own session-note
    (`plan.nota_sesion`, read once for the day and attached to every session that day, since no
    column ties a specific note to a specific activity), plus the day's still-open planned
    sessions. `training_effect` stays in the shape for the template's own honest-gap line, should a
    later pull ever store it."""
    filas = conn.execute(
        "SELECT * FROM activity WHERE person_id = ? AND day = ? AND estado_sesion = 'completa' AND NOT "
        "(source = 'manual' AND source_id IN (SELECT vinculo_manual FROM activity WHERE "
        "person_id = ? AND vinculo_manual IS NOT NULL)) ORDER BY start_local",
        (person_id, dia_iso, person_id),
    ).fetchall()
    merged = db.merge_linked_training(filas)

    nota_row = conn.execute(
        "SELECT nota_sesion FROM plan WHERE person_id = ? AND day = ? AND nota_sesion IS NOT NULL "
        "ORDER BY id LIMIT 1", (person_id, dia_iso),
    ).fetchone()
    nota_sesion = nota_row["nota_sesion"] if nota_row else None

    sesiones = []
    for a in merged:
        sets = db.exercise_sets(conn, person_id, a["sets_source"], a["sets_source_id"])
        activos = [s for s in sets if s["set_type"] == "active" and not s["excluded_by_person"]]
        productos = [s["reps"] * s["weight_value"] for s in activos
                     if s["reps"] is not None and s["weight_value"] is not None]
        sesiones.append({
            "titulo": a["name"], "tipo": a["type"], "duration_s": a["duration_s"],
            "n_sets": len(activos) or None, "volumen_kg": sum(productos) if productos else None,
            "avg_hr": a["avg_hr"], "training_effect": None, "nota_sesion": nota_sesion,
            "href": f"/day/{dia_iso}/entreno/{a['source_id']}",
        })

    if not merged:
        for p in conn.execute(
            "SELECT title, nota_sesion FROM plan WHERE person_id = ? AND day = ? AND status = 'done' "
            "AND ejercicios_json IS NOT NULL", (person_id, dia_iso),
        ):
            sesiones.append({"titulo": p["title"], "tipo": None, "duration_s": None, "n_sets": None,
                              "volumen_kg": None, "avg_hr": None, "training_effect": None,
                              "nota_sesion": p["nota_sesion"], "href": None})

    planeadas = [dict(p) for p in conn.execute(
        "SELECT id, title, time, status FROM plan WHERE person_id = ? AND day = ? AND status IN "
        "('proposed', 'accepted') ORDER BY time", (person_id, dia_iso),
    )]

    return {"day": dia_iso, "sesiones": sesiones, "planeadas": planeadas}
