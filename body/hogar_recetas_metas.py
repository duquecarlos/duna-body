"""The Hogar-recipes card on Goals (BODY-METAS-HOGAR-RECETAS-1, ORCH-CARLOS-DELEGATES-TIER-1-1):
a read-only derivation over Body's own stored meals, intake and goals, for the mock's «De Hogar:
comidas que alimentaron el bloque» / "From Hogar: meals that fed the block" card. Pure reads over
a connection and a person id -- no web imports, no `t()` (body/rutas/metas.py builds the words).

A "Hogar meal" is a `comida` row with `origen = 'hogar'` (BODY-DESPENSA-EN-CASA-1 ruling 1b): that
column is set ONLY in the same transaction that applies a meal Hogar itself logged through POST
/api/hogar/registrar (body/rutas/dispositivos.py's `api_hogar_registrar`, always `auto_aplicar`),
so a `comida` row carrying it already IS the confirmed act -- there is no separate "pending Hogar
meal" state on this table to filter out. A meal still awaiting the person's own confirmation (an
unresolved `propuesta_agente` row, or an unapplied `comida_compartida_porcion` row the way a shared
meal stays 'pendiente' until its own eater applies it) never reaches `comida` at all, so querying
this table alone already excludes it -- "use only applied ones" is this module's whole filter.

NOTHING here is ever sent to Hogar: every function below only reads.
"""
from __future__ import annotations

import sqlite3
from datetime import date, timedelta

from . import db

# A versioned shape for this derivation (ruling 1): `dias` is the window this card summarises,
# `relacion_dias` is the longer window that decides whether the card exists at all.
MODELO = {"version": "hogar-recetas-v1", "dias": 7, "relacion_dias": 28}


def resumen(conn: sqlite3.Connection, person_id: int, hasta: date, dias: int = MODELO["dias"]) -> dict | None:
    """None when this person has had no Hogar meal in the last `MODELO["relacion_dias"]` days
    ending `hasta` (ruling 1): the card is then not shown at all, no relationship, no card.
    Otherwise {"comidas": int, "dias_con_hogar": int, "dias": [day, ...] (ascending, each a day
    with at least one Hogar meal inside the `dias`-day window ending `hasta`), "metas": [{
    "metric_key": str, "cumplida_en": int}, ...]} -- one entry per ACTIVE goal on an intake metric
    (metric_def.agregado = 'suma_ingesta') whose own direction is 'raise' or 'lower' (ruling 2's
    "at least"/"at most" -- a 'keep' direction has no honest at-least/at-most sentence, so it is
    left out of `metas` rather than guessed), naming on how many of `dias` the day's own intake
    total met that goal in its own direction."""
    hasta_iso = hasta.isoformat()
    desde_relacion = (hasta - timedelta(days=MODELO["relacion_dias"] - 1)).isoformat()
    tiene_relacion = conn.execute(
        "SELECT 1 FROM comida WHERE person_id = ? AND origen = 'hogar' AND day >= ? AND day <= ? LIMIT 1",
        (person_id, desde_relacion, hasta_iso),
    ).fetchone()
    if tiene_relacion is None:
        return None
    desde = (hasta - timedelta(days=dias - 1)).isoformat()
    filas_dia = conn.execute(
        "SELECT day FROM comida WHERE person_id = ? AND origen = 'hogar' AND day >= ? AND day <= ?",
        (person_id, desde, hasta_iso),
    ).fetchall()
    dias_hogar_todos = [r["day"] for r in filas_dia]
    dias_con_hogar = sorted(set(dias_hogar_todos))

    marcadores_claves = ",".join("?" * len(db.INGESTA_METRIC_KEYS))
    metas_filas = conn.execute(
        f"SELECT metric_key, direction, target_value FROM goal WHERE person_id = ? AND status = 'active' "
        f"AND kind = 'metric' AND direction IN ('raise', 'lower') AND target_value IS NOT NULL "
        f"AND metric_key IN ({marcadores_claves}) ORDER BY id",
        (person_id, *db.INGESTA_METRIC_KEYS),
    ).fetchall()

    totales: dict[tuple[str, str], float] = {}
    if metas_filas and dias_con_hogar:
        claves = tuple({f["metric_key"] for f in metas_filas})
        marcadores_dias = ",".join("?" * len(dias_con_hogar))
        marcadores_metas = ",".join("?" * len(claves))
        totales_filas = conn.execute(
            f"SELECT metric_key, day, value FROM daily_metric_efectiva WHERE person_id = ? "
            f"AND day IN ({marcadores_dias}) AND metric_key IN ({marcadores_metas})",
            (person_id, *dias_con_hogar, *claves),
        ).fetchall()
        totales = {(r["metric_key"], r["day"]): r["value"] for r in totales_filas}

    metas = []
    for fila in metas_filas:
        cumplida_en = 0
        for day in dias_con_hogar:
            total = totales.get((fila["metric_key"], day), 0.0)
            cumple = total >= fila["target_value"] if fila["direction"] == "raise" else total <= fila["target_value"]
            if cumple:
                cumplida_en += 1
        metas.append({"metric_key": fila["metric_key"], "cumplida_en": cumplida_en})

    return {"comidas": len(dias_hogar_todos), "dias_con_hogar": len(dias_con_hogar), "dias": dias_con_hogar,
            "metas": metas}


def metrica_para_meta_nueva(conn: sqlite3.Connection, person_id: int, hasta: date,
                             dias: int = MODELO["dias"]) -> str | None:
    """ORCH-CARLOS-DELEGATES-TIER-1-1 ruling 2: seeds `/goals/new?desde=hogar_recetas` -- the first
    key of `db.INGESTA_METRIC_KEYS`, in catalogue order, for which this person has a value in
    `daily_metric_efectiva` on any day of the `dias`-day window ending `hasta` (the card's own
    window). None when no such key has any data, so the form seeds no metric rather than guess one."""
    desde = (hasta - timedelta(days=dias - 1)).isoformat()
    hasta_iso = hasta.isoformat()
    marcadores = ",".join("?" * len(db.INGESTA_METRIC_KEYS))
    filas = conn.execute(
        f"SELECT DISTINCT metric_key FROM daily_metric_efectiva WHERE person_id = ? AND day >= ? "
        f"AND day <= ? AND metric_key IN ({marcadores})",
        (person_id, desde, hasta_iso, *db.INGESTA_METRIC_KEYS),
    ).fetchall()
    claves_con_datos = {r["metric_key"] for r in filas}
    for clave in db.INGESTA_METRIC_KEYS:
        if clave in claves_con_datos:
            return clave
    return None
