"""How far the confirmed schedule reaches (ORCH-CARLOS-DELEGATES-TIER-1-1): moved out of
body/agente/herramientas.py so a web route can read the same answer without importing from
body/agente/ (BODY-LEER-TURNOS-ALCANCE-1-M's own `_reach_confirmados`, unchanged).
"""
from __future__ import annotations

import sqlite3

# Kinds that do not make a day a work day (body/db.py SHIFT_KINDS: "morning", "afternoon", "night",
# "day", "off", "other" -- only 'off' is excluded here).
_RETIRO_KINDS = ("off",)


def alcance_confirmados(conn: sqlite3.Connection, person_id: int, desde: str | None = None) -> dict | None:
    """Every confirmed shift in `shift` (any source: imported, manual, pattern-expanded), not just
    the newest imported file -- `desde`, when given, keeps only days from that day on, for the
    'desde_hoy' half of the answer. `primer_dia`/`ultimo_dia` span every kind, days off included:
    the schedule is known through that day. `dias` counts only days with a work shift (not only
    'off'); `libres` counts days whose only shifts are 'off'."""
    where = "person_id = ?"
    args: list = [person_id]
    if desde is not None:
        where += " AND day >= ?"
        args.append(desde)
    rows = conn.execute(
        f"SELECT day, kind FROM shift WHERE {where}", args
    ).fetchall()
    if not rows:
        return None
    all_days = {r["day"] for r in rows}
    work_days = {r["day"] for r in rows if r["kind"] not in _RETIRO_KINDS}
    free_days = all_days - work_days
    nights = {r["day"] for r in rows if r["kind"] == "night"}
    return {
        "primer_dia": min(all_days),
        "ultimo_dia": max(all_days),
        "dias": len(work_days),
        "noches": len(nights),
        "libres": len(free_days),
    }
