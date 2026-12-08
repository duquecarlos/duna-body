"""The durable proposal record (agent-capabilities-v1 section 2 + amendment 1, BODY-ASISTENTE-
PROPUESTAS-1): a `propuesta`-kind tool in body/agente/herramientas.py calls `crear` -- nothing on
the target changes until the person taps Aplicar in the chat, which calls `aplicar` here.

Applying and undoing call the SAME write functions the screens already use: body/goals.py's
`propose` and `drop`, body/db.py's `update_goal_target`, `set_language`, `create_manual_session` and
`correct_exercise_set`, body/shift_import.py's `confirm_all`. `planear_entreno` is the one
exception (BODY-ENTRENO-TOOLS-1): no screen writes the `plan` table yet, so this module inserts and
deletes that one row directly. `registrar_entreno`'s `deshacer`, when it corrected an existing
Garmin set, is a second, narrower exception: restoring a set's exact pre-correction state --
including turning `corrected_by_person` back to 0 -- is not expressible through
`correct_exercise_set` (which only ever moves a set INTO "corrected"), so that one restoration is a
direct UPDATE/DELETE on `workout_set` here. `registrar_medida` (BODY-ENTRENO-MEDIDA-1) calls
`db.set_metric` directly, with `source='self'` -- the same writer body/demo.py's self-measured
seeding and body/readiness.py's own score already use; no screen writes a self-measured figure yet.

Only a `propuesta`-kind tool function may import this module (the static guard in
tests/test_agente_registro.py): a `lectura` tool never reaches a writer, and this is the one route
a proposal tool has to one. `marcar_habito` (BODY-ENTRENO-HABITO-AUTO-1) calls `goals.check_habit`
directly, the same writer body/rutas/metas.py's own habit-check route uses; its `deshacer`, when
there was no prior habit_check row, is a narrow exception like `registrar_entreno`'s own:
restoring "no row at all" is not expressible through `check_habit` (which only ever upserts), so
that one restoration is a direct DELETE on `habit_check` here.

`aplicar`'s conditional UPDATE and the write it triggers share ONE transaction: the UPDATE opens it
(sqlite3's implicit-transaction mode) and the write function's own `with conn:` commits it, so a
crash between them leaves nothing applied. The one exception is `proponer_meta`'s `objetivo_id`
bookkeeping (recording the goal `propose` just created, so a later `deshacer` knows what to
remove), which happens in a short follow-up write after that commit -- a narrow, documented gap:
undo becomes unavailable for that one proposal if the process crashes in that exact instant, never
silent data loss.

BODY-PROPUESTAS-TABLA-1: each action is declared once, in TABLA below, as an `_Accion` naming its
four callables (drift-on-apply, drift-on-undo, apply writer, undo writer). `aplicar` / `descartar`
/ `deshacer` look an action up in TABLA instead of walking four parallel if-chains, so every
action's four answers sit together and a missing one cannot compile silently.

`proponer_experimento` (BODY-EXPERIMENTOS-REGISTRO-1) is insert-shaped like `planear_entreno`: this
module is the one writer of `experimento`, through `db.crear_experimento` and, on undo,
`db.borrar_experimento` -- refused (by both the drift check and the writer itself) once any day
has been marked against it. `marcar_experimento` calls `db.registrar_dia_experimento` directly,
the same upsert-only writer shape as `marcar_habito`'s `goals.check_habit`: its undo, when there
was no prior `experimento_registro` row, is the same "restore no row at all" exception as
`marcar_habito`'s own undo, a direct DELETE on `experimento_registro`.

`marcar_periodo` (BODY-PERIODO-1) is insert-shaped like `registrar_ingesta`: this module is the
one writer of `period`, through `db.crear_periodo`/`db.borrar_periodo`. `cerrar_periodo` and
`corregir_periodo` call `db.actualizar_periodo` directly, the same update-only writer shape
`registrar_medida` uses on `daily_metric`. `borrar_periodo`'s undo re-inserts through
`db.crear_periodo` -- a new row with the same values, not the same id, the same "functionally
equivalent" restoration `borrar_ingesta`'s own undo uses.

`descartar_series` (BODY-SERIES-ORDEN-1) calls `db.set_series_excluida` directly, toggling
`workout_set.excluded_by_person` -- `correct_exercise_set` has no equivalent, since it only ever
moves a slot INTO "corrected". `registrar_entreno`'s own apply/undo (ruling 3) call the same
writer, for the watch's own active slots its spoken series left unmatched.

`separar_sesion` and `unir_sesiones` (BODY-ENTRENO-VINCULO-1 rulings 4, 5) call `db.set_vinculo_manual`
directly, the one writer of `activity`'s own `vinculo_manual`/`vinculo_separado` columns -- the pair
the automatic sync-time link (`db.save_day`) also writes through a narrower helper of its own.
`separar_sesion`'s apply clears the link and sets `vinculo_separado`, so a later sync never re-guesses
the same match; its undo restores the link and clears that flag. `unir_sesiones`'s apply sets the
link (clearing `vinculo_separado`, overriding any earlier split); its undo clears it back to plain
unlinked -- never `vinculo_separado`, since joining was never the same as a person-made split.

`emparejar_tiempos_reloj` (BODY-SERIES-REEMPAREJAR-1) calls `db.aplicar_emparejamiento`/
`db.deshacer_emparejamiento` directly -- the one writers of `workout_set`'s own seven `garmin_*`
timing columns for this tool, a conditional UPDATE/UPDATE pair guarded by the row's own
`garmin_start_local` (apply: must still be NULL; undo: must still hold what apply wrote), never a
direct write here. `despues_json`'s own `pares` carries each changed row's exact `antes`/`despues`,
so drift and undo both read it back rather than re-deriving anything.

`importar_desplazamiento` (BODY-DESPLAZAMIENTO-ASISTENTE-1) calls `desplazamiento_import.importar`
directly -- the SAME function the device route (POST /api/desplazamiento) already calls, one
import path, two doors. Its `antes_json` snapshots the `fuente_importacion` row and every (day,
key) value the file touches, so `deshacer` can restore exactly what was there through a direct
write -- `desplazamiento_import.importar` only ever writes forward, with no writer of its own that
undoes one whole import."""
from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from .. import comida_compartida, compartir, db, desplazamiento_import, fechas, goals, household, practicas, \
    productos, readiness, shift_import
from ..i18n import T
from . import conversacion as agente_conversacion

EXPIRA_MINUTOS = 15
# ORCH-CARLOS-DELEGATES-TIER-1-1 ruling 1: a body.mcp proposal is relayed by the person's own
# personal assistant and often answered an hour or more later -- the 15-minute window that fits an
# in-app chat turn would silently lose it. It survives through the END of the person's own NEXT
# local day (the day it was made, plus the following one), never a fixed span of minutes.
# body/mcp.py reads this name instead of restating its own number.
EXPIRA_MCP_DIAS_SIGUIENTES = 1

_DriftFn = Callable[[sqlite3.Connection, sqlite3.Row], bool]
_AplicarFn = Callable[[sqlite3.Connection, sqlite3.Row], dict | None]
_DeshacerFn = Callable[[sqlite3.Connection, sqlite3.Row], None]


class PropuestaAjena(Exception):
    """A propuesta_id that exists but belongs to another person, or does not exist at all."""


def _ahora() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.isoformat(timespec="seconds")


def _fin_siguiente_dia_local(ahora: datetime, person: dict) -> datetime:
    """The UTC instant of local midnight at the START of the local day AFTER the one
    EXPIRA_MCP_DIAS_SIGUIENTES names (ruling 1): the end of the person's own NEXT local day,
    counted from `ahora`'s own local date in their timezone -- so a proposal made at any local
    time on day D stays applicable through all of day D+1, expiring only at the start of D+2."""
    tz = ZoneInfo(person.get("timezone") or "America/Bogota")
    hoy = ahora.astimezone(tz).date()
    limite_local = datetime.combine(hoy + timedelta(days=EXPIRA_MCP_DIAS_SIGUIENTES + 1), time.min, tzinfo=tz)
    return limite_local.astimezone(timezone.utc)


def _row_a_dict(row: sqlite3.Row) -> dict:
    d = dict(row)
    d["antes_json"] = json.loads(d["antes_json"]) if d["antes_json"] is not None else None
    d["despues_json"] = json.loads(d["despues_json"])
    return d


def crear(conn: sqlite3.Connection, person_id: int, conversacion_id: int, accion: str, despues: dict, *,
          objetivo_id: int | None = None, antes: dict | None = None) -> dict:
    ahora = _ahora()
    if agente_conversacion.origen_de(conn, conversacion_id) == "mcp":
        expira = _fin_siguiente_dia_local(ahora, db.person(conn, person_id))
    else:
        expira = ahora + timedelta(minutes=EXPIRA_MINUTOS)
    with conn:
        cur = conn.execute(
            "INSERT INTO propuesta_agente (person_id, conversacion_id, accion, objetivo_id, antes_json, "
            "despues_json, estado, creada_en, expira_en) VALUES (?, ?, ?, ?, ?, ?, 'propuesta', ?, ?)",
            (person_id, conversacion_id, accion, objetivo_id,
             json.dumps(antes, ensure_ascii=False) if antes is not None else None,
             json.dumps(despues, ensure_ascii=False), _iso(ahora), _iso(expira)),
        )
    row = conn.execute("SELECT * FROM propuesta_agente WHERE id = ?", (cur.lastrowid,)).fetchone()
    return _row_a_dict(row)


def _fila_o_ajena(conn: sqlite3.Connection, person_id: int, propuesta_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM propuesta_agente WHERE id = ?", (propuesta_id,)).fetchone()
    if row is None or row["person_id"] != person_id:
        raise PropuestaAjena()
    return row


def _vencida(row: sqlite3.Row, ahora_iso: str) -> bool:
    return ahora_iso > row["expira_en"]


def _marcar(conn: sqlite3.Connection, propuesta_id: int, person_id: int, desde: str, hasta: str,
            ahora_iso: str) -> bool:
    """The conditional update that makes approval single-use durably: True iff exactly one row
    moved desde -> hasta."""
    cur = conn.execute(
        "UPDATE propuesta_agente SET estado = ?, resuelta_en = ? WHERE id = ? AND person_id = ? AND estado = ?",
        (hasta, ahora_iso, propuesta_id, person_id, desde),
    )
    return cur.rowcount == 1


def _sin_drift(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    """The explicit no-op drift check, named rather than a missing branch: `proponer_meta` and
    `planear_entreno` are insert-shaped and have no value before (amendment 1a), so their
    drift-on-apply never fires."""
    return False


def _sin_escritura_deshacer(conn: sqlite3.Connection, row: sqlite3.Row) -> None:
    """The explicit marker for an action with no undo writer. `deshacer` never calls this --
    `_Accion.tiene_deshacer` is False for any entry that names it as its undo writer, and
    `deshacer` returns "sin_deshacer" before reaching the call. BODY-TURNOS-DESHACER-LOTE-3-R:
    `proponer_confirmar_turnos` (ex-SIN_DESHACER, the only entry that ever named this) gained a
    real undo writer below -- no TABLA entry names this marker any more, kept for the next
    one-way action that needs it."""
    return None


@dataclass(frozen=True)
class _Accion:
    """One action's four answers: whether the target drifted since the proposal was made (on
    apply, on undo), and the writer that applies or undoes it. An apply writer that creates a new
    row returns `{"goal_id": ...}`, `{"plan_id": ...}` or `{"source_id": ...}` for `aplicar` to
    record back onto the proposal (so a later `deshacer` can find what it must remove); any other
    writer returns None."""
    drift_aplicar: _DriftFn
    drift_deshacer: _DriftFn
    escribir_aplicacion: _AplicarFn
    escribir_deshacer: _DeshacerFn

    @property
    def tiene_deshacer(self) -> bool:
        return self.escribir_deshacer is not _sin_escritura_deshacer


# -- proponer_meta ------------------------------------------------------------------------------

def _aplicar_meta(conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
    """BODY-PLAN-PROPUESTAS-1 ruling 2: `tipo`/`habitos`/`horizonte_goal_id` are additive -- a
    pre-slice row carries none of them, so `.get()` here reproduces exactly today's metric-only
    write. `goals.propose` already accepts `kind='milestone'` (BODY-PLAN-ESQUEMA-1); this is still
    the one path that creates a goal, never a hand-written INSERT. `horizonte_goal_id` is set by a
    direct UPDATE after creation: `goals.propose` has no such parameter (goals.py is not this
    slice's to widen), the same kind of narrow exception `separar_sesion`'s own direct write on
    `activity` already takes above. Each habit's own id is returned (merged into despues_json by
    `aplicar`'s generic handling) so `_deshacer_meta` can deactivate exactly those, never every
    habit of the goal."""
    despues = json.loads(row["despues_json"])
    goal_id = goals.propose(conn, row["person_id"], despues["titulo"], despues["start_day"],
                             kind=despues.get("tipo", "metric"), metric_key=despues.get("metric_key"),
                             direction=despues.get("direction"), target_value=despues.get("target_value"),
                             deadline=despues["deadline"])
    horizonte_goal_id = despues.get("horizonte_goal_id")
    if horizonte_goal_id is not None:
        with conn:
            conn.execute("UPDATE goal SET horizonte_goal_id = ? WHERE id = ?", (horizonte_goal_id, goal_id))
    habito_ids = [goals.add_habit(conn, goal_id, h["titulo"], h["cadencia"], practica_id=h.get("practica_id"))
                  for h in despues.get("habitos") or []]
    resultado = {"goal_id": goal_id}
    if habito_ids:
        resultado["habito_ids"] = habito_ids
    return resultado


def _deshacer_meta(conn: sqlite3.Connection, row: sqlite3.Row) -> None:
    despues = json.loads(row["despues_json"])
    goals.drop(conn, row["objetivo_id"])
    habito_ids = despues.get("habito_ids") or []
    if habito_ids:
        placeholders = ",".join("?" * len(habito_ids))
        with conn:
            conn.execute(f"UPDATE habit SET active = 0 WHERE id IN ({placeholders})", habito_ids)


# -- proponer_meta / proponer_cambio_meta share one drift-on-undo check: both leave a `goal` row
# whose target_value/deadline must still match what was applied. proponer_meta's own habits
# (ruling 2) add a second condition: none of them may carry a habit_check yet, the same drift
# rule ruling 1's own undo uses for a plan's horizon-level habits -- proponer_cambio_meta's own
# despues_json never has "habito_ids", so this is a no-op for it.

def _drift_deshacer_meta(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    despues = json.loads(row["despues_json"])
    g = conn.execute("SELECT target_value, deadline FROM goal WHERE id = ? AND person_id = ?",
                     (row["objetivo_id"], row["person_id"])).fetchone()
    if g is None or g["target_value"] != despues["target_value"] or g["deadline"] != despues["deadline"]:
        return True
    habito_ids = despues.get("habito_ids") or []
    if habito_ids:
        placeholders = ",".join("?" * len(habito_ids))
        if conn.execute(f"SELECT 1 FROM habit_check WHERE habit_id IN ({placeholders})",
                        habito_ids).fetchone() is not None:
            return True
    return False


# -- proponer_cambio_meta -----------------------------------------------------------------------

def _drift_aplicar_cambio_meta(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    antes = json.loads(row["antes_json"])
    g = conn.execute("SELECT target_value, deadline FROM goal WHERE id = ? AND person_id = ?",
                     (row["objetivo_id"], row["person_id"])).fetchone()
    return g is None or g["target_value"] != antes.get("target_value") or g["deadline"] != antes.get("deadline")


def _aplicar_cambio_meta(conn: sqlite3.Connection, row: sqlite3.Row) -> None:
    despues = json.loads(row["despues_json"])
    db.update_goal_target(conn, row["objetivo_id"], row["person_id"], target_value=despues["target_value"],
                           deadline=despues["deadline"])


def _deshacer_cambio_meta(conn: sqlite3.Connection, row: sqlite3.Row) -> None:
    antes = json.loads(row["antes_json"])
    db.update_goal_target(conn, row["objetivo_id"], row["person_id"], target_value=antes["target_value"],
                           deadline=antes["deadline"])


# -- proponer_confirmar_turnos (BODY-TURNOS-DESHACER-LOTE-3-R, ORCH-CARLOS-DELEGATES-TIER-1-1
# ruling 3: gained a real undo writer. `_aplicar_confirmar_turnos` records which batch ids
# confirm_all() confirmed -- every batch 'proposed' right before it ran, in the same (received,
# extracted_at, id) order confirm_all() itself applies them in -- as `batch_ids` in its own
# return dict, the same mechanism `_aplicar_meta`'s own `habito_ids` uses (aplicar's generic
# `resto` merge into despues_json) so `deshacer` later knows exactly which batches to reverse.) --

def _drift_aplicar_confirmar_turnos(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    antes = json.loads(row["antes_json"]) if row["antes_json"] is not None else {}
    return shift_import.summary_proposed(conn, row["person_id"]) != antes.get("resumen")


def _aplicar_confirmar_turnos(conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
    person_id = row["person_id"]
    batch_ids = [
        r["id"] for r in conn.execute(
            "SELECT id FROM shift_batch WHERE person_id = ? AND status = 'proposed' "
            "ORDER BY received, extracted_at, id", (person_id,),
        ).fetchall()
    ]
    shift_import.confirm_all(conn, person_id)
    return {"batch_ids": batch_ids}


def _drift_deshacer_confirmar_turnos(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    """Drifted when any batch this apply confirmed is no longer 'confirmed'/'superseded', or when
    a batch NONE of these ids name was itself confirmed or superseded after this apply's own
    latest `decided_at` -- ruling 3's own two conditions, read straight off shift_batch rather
    than re-derived from shift rows."""
    despues = json.loads(row["despues_json"])
    ids = despues.get("batch_ids") or []
    if not ids:
        return False
    placeholders = ",".join("?" * len(ids))
    rows = conn.execute(
        f"SELECT id, status, decided_at FROM shift_batch WHERE id IN ({placeholders}) AND person_id = ?",
        (*ids, row["person_id"]),
    ).fetchall()
    por_id = {r["id"]: r for r in rows}
    if len(por_id) != len(ids) or any(por_id[i]["status"] not in ("confirmed", "superseded") for i in ids):
        return True
    ultimo_decided = max(por_id[i]["decided_at"] for i in ids)
    otra = conn.execute(
        f"SELECT 1 FROM shift_batch WHERE person_id = ? AND id NOT IN ({placeholders}) "
        "AND status IN ('confirmed', 'superseded') AND decided_at > ? LIMIT 1",
        (row["person_id"], *ids, ultimo_decided),
    ).fetchone()
    return otra is not None


def _deshacer_confirmar_turnos(conn: sqlite3.Connection, row: sqlite3.Row) -> None:
    """Reverses confirm_all()'s own apply order: shift_import.undo(), newest batch first -- the
    mirror of confirm_all()'s own oldest-first (received, extracted_at) application, and the same
    one-transaction-per-batch shape confirm_all() itself already carries (its own docstring's
    "One transaction PER BATCH, not one for the whole set")."""
    despues = json.loads(row["despues_json"])
    ids = despues.get("batch_ids") or []
    if not ids:
        return
    placeholders = ",".join("?" * len(ids))
    ordenados = conn.execute(
        f"SELECT id FROM shift_batch WHERE id IN ({placeholders}) AND person_id = ? "
        "ORDER BY received DESC, extracted_at DESC, id DESC",
        (*ids, row["person_id"]),
    ).fetchall()
    for r in ordenados:
        shift_import.undo(conn, row["person_id"], r["id"])


# -- proponer_idioma -----------------------------------------------------------------------------

def _drift_aplicar_idioma(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    antes = json.loads(row["antes_json"]) if row["antes_json"] is not None else {}
    return db.person(conn, row["person_id"])["language"] != antes.get("lang")


def _drift_deshacer_idioma(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    despues = json.loads(row["despues_json"])
    return db.person(conn, row["person_id"])["language"] != despues["lang"]


def _aplicar_idioma(conn: sqlite3.Connection, row: sqlite3.Row) -> None:
    despues = json.loads(row["despues_json"])
    db.set_language(conn, despues["lang"], row["person_id"])


def _deshacer_idioma(conn: sqlite3.Connection, row: sqlite3.Row) -> None:
    antes = json.loads(row["antes_json"])
    db.set_language(conn, antes["lang"], row["person_id"])


# -- planear_entreno (BODY-ENTRENO-TOOLS-1: this module is the one writer of `plan`) ------------

def _drift_deshacer_planear_entreno(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    despues = json.loads(row["despues_json"])
    plan_id = despues.get("plan_id")
    p = conn.execute("SELECT ejercicios_json FROM plan WHERE id = ? AND person_id = ?",
                     (plan_id, row["person_id"])).fetchone()
    return p is None or p["ejercicios_json"] != json.dumps(despues["ejercicios"], ensure_ascii=False)


def _aplicar_planear_entreno(conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
    despues = json.loads(row["despues_json"])
    with conn:
        cur = conn.execute(
            "INSERT INTO plan (person_id, goal_id, day, time, title, status, ejercicios_json) "
            "VALUES (?, ?, ?, ?, ?, 'proposed', ?)",
            (row["person_id"], despues.get("goal_id"), despues["day"], despues.get("time"), despues["titulo"],
             json.dumps(despues["ejercicios"], ensure_ascii=False)),
        )
    return {"plan_id": cur.lastrowid}


def _deshacer_planear_entreno(conn: sqlite3.Connection, row: sqlite3.Row) -> None:
    despues = json.loads(row["despues_json"])
    plan_id = despues.get("plan_id")
    if plan_id is not None:
        with conn:
            conn.execute("DELETE FROM plan WHERE id = ? AND person_id = ?", (plan_id, row["person_id"]))


# -- registrar_entreno (manual session, or a correction of an existing Garmin-matched one) ------

def _entreno_series_invalida(despues: dict) -> bool:
    """True when `despues['series']` holds a `reps`/`peso_kg` the door validation added by
    BODY-ENTRENO-NUMEROS-1 (ruling 2, `herramientas._numero_entreno`) would now refuse -- only
    possible on a row stored before this slice, since `_registrar_entreno` itself coerces or
    refuses every value before a proposal is ever created. Treated as drift so `aplicar` refuses
    it the same way it refuses any other out-of-date proposal: state stays `propuesta`, no write,
    no 500 (ruling 3)."""
    for s in despues["series"]:
        reps, peso = s.get("reps"), s.get("peso_kg")
        if reps is not None and (isinstance(reps, bool) or not isinstance(reps, int)):
            return True
        if peso is not None and (isinstance(peso, bool) or not isinstance(peso, (int, float))):
            return True
    return False


def _drift_aplicar_registrar_entreno(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    """The manual case is insert-shaped and never drifts. The Garmin-matched case drifts when a
    later `pull`/`traer_series` changed the watch's own reading for a touched set. Either case
    drifts first when the stored series itself is no longer valid (`_entreno_series_invalida`)."""
    antes = json.loads(row["antes_json"]) if row["antes_json"] is not None else {}
    despues = json.loads(row["despues_json"])
    if _entreno_series_invalida(despues):
        return True
    if despues["manual"]:
        return False
    source, source_id = despues["source"], despues["source_id"]
    actuales = {s["set_order"]: s for s in db.exercise_sets(conn, row["person_id"], source, source_id)}
    for snap in antes["sets_antes"]:
        actual = actuales.get(snap["set_order"])
        if snap["existia"]:
            if actual is None:
                return True
            if (actual["garmin"]["exercise"] != snap["garmin_exercise"]
                    or actual["garmin"]["reps"] != snap["garmin_reps"]
                    or actual["garmin"]["weight_value"] != snap["garmin_weight_value"]
                    or actual["garmin"]["category"] != snap["garmin_category"]
                    or ("garmin_weight_unit" in snap
                        and actual["garmin"]["weight_unit"] != snap["garmin_weight_unit"])):
                return True
        elif actual is not None:
            return True
    # BODY-SERIES-ORDEN-1 rulings 3, 4: the watch's own active slots left unmatched at propose
    # time must still be active, still uncorrected and still carry the excluded_by_person value
    # this proposal captured, or something changed them since.
    for ne in despues.get("no_emparejadas", ()):
        actual = actuales.get(ne["set_order"])
        if (actual is None or actual["corrected_by_person"] or actual["set_type"] != "active"
                or actual["excluded_by_person"] != ne["excluded_antes"]):
            return True
    return False


def _drift_deshacer_registrar_entreno(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    despues = json.loads(row["despues_json"])
    person_id = row["person_id"]
    if despues["manual"]:
        source_id = despues.get("source_id")
        if source_id is None:
            return True
        actuales = db.exercise_sets(conn, person_id, "manual", source_id)
        if len(actuales) != len(despues["series"]):
            return True
        for i, s in enumerate(despues["series"], start=1):
            actual = next((a for a in actuales if a["set_order"] == i), None)
            if actual is None or actual["exercise"] != s.get("ejercicio") or actual["reps"] != s.get("reps"):
                return True
        return False
    source, source_id = despues["source"], despues["source_id"]
    actuales = db.exercise_sets(conn, person_id, source, source_id)
    for m in despues["mapeo"]:
        actual = next((a for a in actuales if a["set_order"] == m["set_order"]), None)
        s = m["tu"]
        if (actual is None or not actual["corrected_by_person"]
                or actual["exercise"] != s.get("ejercicio") or actual["reps"] != s.get("reps")):
            return True
    for ne in despues.get("no_emparejadas", ()):
        actual = next((a for a in actuales if a["set_order"] == ne["set_order"]), None)
        if actual is None or not actual["excluded_by_person"]:
            return True
    return False


def _aplicar_registrar_entreno(conn: sqlite3.Connection, row: sqlite3.Row) -> dict | None:
    despues = json.loads(row["despues_json"])
    person_id = row["person_id"]
    if despues["manual"]:
        titulo = despues.get("titulo")
        if titulo is None:
            lang = db.person(conn, person_id)["language"]
            titulo = T(lang)("entreno.titulo_por_defecto")
        source_id = db.create_manual_session(
            conn, person_id, despues["day"],
            f"{despues['day']}T{despues['time']}:00" if despues.get("time") else None,
            titulo,
        )
        for i, s in enumerate(despues["series"], start=1):
            db.correct_exercise_set(conn, person_id, "manual", source_id, i, exercise=s.get("ejercicio"),
                                     category=s.get("categoria"), reps=s.get("reps"),
                                     weight_kg=s.get("peso_kg"), note=s.get("nota"))
        return {"source_id": source_id}
    for m in despues["mapeo"]:
        s = m["tu"]
        db.correct_exercise_set(conn, person_id, despues["source"], despues["source_id"], m["set_order"],
                                 exercise=s.get("ejercicio"), category=s.get("categoria"),
                                 reps=s.get("reps"), weight_kg=s.get("peso_kg"), note=s.get("nota"))
    # BODY-SERIES-ORDEN-1 rulings 3, 4: the watch's own active slots this call never reached are
    # excluded alongside the correction -- never left to look like a missed set forever.
    for ne in despues.get("no_emparejadas", ()):
        db.set_series_excluida(conn, person_id, despues["source"], despues["source_id"], ne["set_order"], True)
    return None


def _deshacer_registrar_entreno(conn: sqlite3.Connection, row: sqlite3.Row) -> None:
    """The manual case deletes the session it created -- and, first, every row DERIVED from it
    (BODY-DESHACER-DERIVADOS-1 ruling 1): its own `recuperacion_actividad` row (the hosted pull's
    recompute, never the person's own write -- recomputable, so simply gone, never a reason to
    refuse) and any watch activity's `vinculo_manual` that happened to point at this session
    (sync-time auto-link or a person's `unir_sesiones`) -- UNLINKED, never deleted: that activity
    is the watch's own and stays. Without this, `activity`'s own FOREIGN KEY from
    `recuperacion_actividad` (person_id, source, source_id) refuses the DELETE below outright. The
    Garmin-matched case restores each touched set's exact pre-correction state -- including
    turning `corrected_by_person` back to 0 -- which `correct_exercise_set` cannot express (it
    only ever moves a set INTO "corrected"), so this is a direct UPDATE/DELETE on `workout_set`.
    The unmatched active slots `aplicar` excluded are restored to their own pre-propose
    `excluded_by_person` value the same way."""
    antes = json.loads(row["antes_json"]) if row["antes_json"] is not None else {}
    despues = json.loads(row["despues_json"])
    person_id = row["person_id"]
    if despues["manual"]:
        source_id = despues.get("source_id")
        if source_id is not None:
            with conn:
                conn.execute(
                    "DELETE FROM recuperacion_actividad WHERE person_id = ? AND activity_source = 'manual' "
                    "AND activity_source_id = ?", (person_id, source_id))
                conn.execute(
                    "UPDATE activity SET vinculo_manual = NULL WHERE person_id = ? AND vinculo_manual = ?",
                    (person_id, source_id))
                conn.execute(
                    "DELETE FROM workout_set WHERE person_id = ? AND activity_source = 'manual' "
                    "AND activity_source_id = ?", (person_id, source_id))
                conn.execute(
                    "DELETE FROM activity WHERE person_id = ? AND source = 'manual' AND source_id = ?",
                    (person_id, source_id))
        return
    source, source_id = despues["source"], despues["source_id"]
    with conn:
        for s in antes["sets_antes"]:
            if s["existia"]:
                conn.execute(
                    "UPDATE workout_set SET person_category = ?, person_exercise = ?, person_reps = ?, "
                    "person_weight_kg = ?, person_note = ?, corrected_by_person = ? "
                    "WHERE person_id = ? AND activity_source = ? AND activity_source_id = ? "
                    "AND set_order = ?",
                    (s["person_category"], s["person_exercise"], s["person_reps"], s["person_weight_kg"],
                     s["person_note"], int(s["corrected_by_person"]), person_id, source, source_id,
                     s["set_order"]),
                )
            else:
                conn.execute(
                    "DELETE FROM workout_set WHERE person_id = ? AND activity_source = ? AND "
                    "activity_source_id = ? AND set_order = ?",
                    (person_id, source, source_id, s["set_order"]),
                )
        for ne in despues.get("no_emparejadas", ()):
            conn.execute(
                "UPDATE workout_set SET excluded_by_person = ? WHERE person_id = ? AND activity_source = ? "
                "AND activity_source_id = ? AND set_order = ?",
                (int(ne["excluded_antes"]), person_id, source, source_id, ne["set_order"]),
            )


# -- corregir_entreno (BODY-CORREGIR-MEDIDA-ENTRENO-1-W ruling B: writes through the SAME
# db.correct_exercise_set registrar_entreno's own Garmin-matched path uses; undo is the same direct
# UPDATE on workout_set that path's own undo already uses, since correct_exercise_set only ever
# moves a slot INTO "corrected", never back out of it. NOT in ACCIONES_REEMPLAZABLES, like every
# corregir_* -- a second correction of the same slot is its own, separate pending proposal) --------

def _drift_aplicar_corregir_entreno(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    antes = json.loads(row["antes_json"])
    despues = json.loads(row["despues_json"])
    actuales = db.exercise_sets(conn, row["person_id"], despues["source"], despues["source_id"])
    actual = next((s for s in actuales if s["set_order"] == despues["set_order"]), None)
    if actual is None:
        return True
    return (actual["person"]["category"] != antes["person_category"]
            or actual["person"]["exercise"] != antes["person_exercise"]
            or actual["person"]["reps"] != antes["person_reps"]
            or actual["person"]["weight_kg"] != antes["person_weight_kg"]
            or actual["person"]["note"] != antes["person_note"]
            or actual["corrected_by_person"] != antes["corrected_by_person"])


def _drift_deshacer_corregir_entreno(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    despues = json.loads(row["despues_json"])
    actuales = db.exercise_sets(conn, row["person_id"], despues["source"], despues["source_id"])
    actual = next((s for s in actuales if s["set_order"] == despues["set_order"]), None)
    if actual is None or not actual["corrected_by_person"]:
        return True
    if despues.get("ejercicio") is not None and actual["person"]["exercise"] != despues["ejercicio"]:
        return True
    if despues.get("reps") is not None and actual["person"]["reps"] != despues["reps"]:
        return True
    if despues.get("peso_kg") is not None and actual["person"]["weight_kg"] != despues["peso_kg"]:
        return True
    return False


def _aplicar_corregir_entreno(conn: sqlite3.Connection, row: sqlite3.Row) -> None:
    despues = json.loads(row["despues_json"])
    db.correct_exercise_set(conn, row["person_id"], despues["source"], despues["source_id"], despues["set_order"],
                             exercise=despues.get("ejercicio"), reps=despues.get("reps"),
                             weight_kg=despues.get("peso_kg"))


def _deshacer_corregir_entreno(conn: sqlite3.Connection, row: sqlite3.Row) -> None:
    antes = json.loads(row["antes_json"])
    despues = json.loads(row["despues_json"])
    with conn:
        conn.execute(
            "UPDATE workout_set SET person_category = ?, person_exercise = ?, person_reps = ?, "
            "person_weight_kg = ?, person_note = ?, corrected_by_person = ? "
            "WHERE person_id = ? AND activity_source = ? AND activity_source_id = ? AND set_order = ?",
            (antes["person_category"], antes["person_exercise"], antes["person_reps"], antes["person_weight_kg"],
             antes["person_note"], int(antes["corrected_by_person"]), row["person_id"], despues["source"],
             despues["source_id"], despues["set_order"]),
        )


# -- anotar_sesion (BODY-HOGAR-ESCRIBE-1 ruling 4: update-shaped, like corregir_comida -- this
# module calls db.anotar_sesion_plan directly, the one writer of plan.nota_sesion/nota_sesion_en,
# apply writes `despues`'s resolved note/status, undo restores `antes`'s exactly) ----------------

def _plan_sesion_estado(conn: sqlite3.Connection, person_id: int, plan_id: int) -> dict | None:
    fila = conn.execute(
        "SELECT status, nota_sesion, nota_sesion_en, nota_sesion_origen FROM plan WHERE id = ? AND person_id = ?",
        (plan_id, person_id),
    ).fetchone()
    if fila is None:
        return None
    return {"status": fila["status"], "nota_sesion": fila["nota_sesion"], "nota_sesion_en": fila["nota_sesion_en"],
            "nota_sesion_origen": fila["nota_sesion_origen"]}


def _drift_aplicar_anotar_sesion(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    antes = json.loads(row["antes_json"])
    despues = json.loads(row["despues_json"])
    actual = _plan_sesion_estado(conn, row["person_id"], despues["plan_id"])
    esperado = {"status": antes["status"], "nota_sesion": antes["nota_sesion"],
                "nota_sesion_en": antes["nota_sesion_en"], "nota_sesion_origen": antes.get("nota_sesion_origen")}
    return actual != esperado


def _drift_deshacer_anotar_sesion(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    despues = json.loads(row["despues_json"])
    actual = _plan_sesion_estado(conn, row["person_id"], despues["plan_id"])
    esperado = {"status": despues["status"], "nota_sesion": despues["nota"],
                "nota_sesion_en": despues.get("nota_sesion_en"),
                "nota_sesion_origen": despues.get("nota_sesion_origen")}
    return actual != esperado


def _aplicar_anotar_sesion(conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
    despues = json.loads(row["despues_json"])
    ahora_iso = _iso(_ahora())
    db.anotar_sesion_plan(conn, row["person_id"], despues["plan_id"], despues["nota"], ahora_iso,
                          despues["status"], despues.get("nota_sesion_origen"))
    return {"nota_sesion_en": ahora_iso}


def _deshacer_anotar_sesion(conn: sqlite3.Connection, row: sqlite3.Row) -> None:
    antes = json.loads(row["antes_json"])
    despues = json.loads(row["despues_json"])
    db.anotar_sesion_plan(conn, row["person_id"], despues["plan_id"], antes["nota_sesion"],
                          antes["nota_sesion_en"], antes["status"], antes.get("nota_sesion_origen"))


# -- mover_sesion / cancelar_sesion / cambiar_sesion (BODY-PLAN-MOVER-1: update-shaped like
# anotar_sesion above -- this module calls db.mover_sesion_plan/cancelar_sesion_plan/
# cambiar_sesion_plan directly, the one writers of their own plan columns; each undo here is a
# direct UPDATE restoring the FULL pre-apply row state these writers themselves snapshotted into
# antes, the same documented exception `registrar_entreno`'s own deshacer already uses, since
# none of the three writers exposes a "restore to this exact prior state" call of its own) --------

def _plan_mover_estado(conn: sqlite3.Connection, person_id: int, plan_id: int) -> dict | None:
    fila = conn.execute(
        "SELECT day, time, status, movido_desde_day, movido_desde_time, movido_en, movido_origen "
        "FROM plan WHERE id = ? AND person_id = ?", (plan_id, person_id),
    ).fetchone()
    return dict(fila) if fila is not None else None


def _drift_aplicar_mover_sesion(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    antes = json.loads(row["antes_json"])
    despues = json.loads(row["despues_json"])
    actual = _plan_mover_estado(conn, row["person_id"], despues["plan_id"])
    if actual is None:
        return True
    esperado = {"day": antes["day"], "time": antes["time"], "status": antes["status"],
                "movido_desde_day": antes["movido_desde_day"], "movido_desde_time": antes["movido_desde_time"],
                "movido_en": antes["movido_en"], "movido_origen": antes["movido_origen"]}
    if actual != esperado:
        return True
    hoy = fechas.hoy_local(db.person(conn, row["person_id"])).isoformat()
    if despues["day"] < hoy:
        return True
    choque = conn.execute(
        "SELECT 1 FROM plan WHERE person_id = ? AND day = ? AND status != 'skipped' AND id != ?",
        (row["person_id"], despues["day"], despues["plan_id"]),
    ).fetchone()
    return choque is not None


def _aplicar_mover_sesion(conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
    despues = json.loads(row["despues_json"])
    db.mover_sesion_plan(conn, row["person_id"], despues["plan_id"], despues["day"], despues.get("time"),
                          origen="persona")
    actual = _plan_mover_estado(conn, row["person_id"], despues["plan_id"])
    return {"movido_desde_day": actual["movido_desde_day"], "movido_desde_time": actual["movido_desde_time"],
            "movido_en": actual["movido_en"]}


def _drift_deshacer_mover_sesion(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    despues = json.loads(row["despues_json"])
    actual = _plan_mover_estado(conn, row["person_id"], despues["plan_id"])
    if actual is None:
        return True
    esperado = {"day": despues["day"], "time": despues.get("time"), "movido_desde_day": despues["movido_desde_day"],
                "movido_desde_time": despues["movido_desde_time"], "movido_en": despues["movido_en"]}
    actual_cmp = {"day": actual["day"], "time": actual["time"], "movido_desde_day": actual["movido_desde_day"],
                  "movido_desde_time": actual["movido_desde_time"], "movido_en": actual["movido_en"]}
    return actual_cmp != esperado


def _deshacer_mover_sesion(conn: sqlite3.Connection, row: sqlite3.Row) -> None:
    antes = json.loads(row["antes_json"])
    despues = json.loads(row["despues_json"])
    with conn:
        conn.execute(
            "UPDATE plan SET day = ?, time = ?, status = ?, movido_desde_day = ?, movido_desde_time = ?, "
            "movido_en = ?, movido_origen = ? WHERE id = ? AND person_id = ?",
            (antes["day"], antes["time"], antes["status"], antes["movido_desde_day"], antes["movido_desde_time"],
             antes["movido_en"], antes["movido_origen"], despues["plan_id"], row["person_id"]),
        )


def _plan_cancelar_estado(conn: sqlite3.Connection, person_id: int, plan_id: int) -> dict | None:
    fila = conn.execute(
        "SELECT status, cancelado_en, cancelado_motivo, cancelado_origen FROM plan WHERE id = ? AND person_id = ?",
        (plan_id, person_id),
    ).fetchone()
    return dict(fila) if fila is not None else None


def _drift_aplicar_cancelar_sesion(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    antes = json.loads(row["antes_json"])
    despues = json.loads(row["despues_json"])
    actual = _plan_cancelar_estado(conn, row["person_id"], despues["plan_id"])
    if actual is None:
        return True
    esperado = {"status": antes["status"], "cancelado_en": antes["cancelado_en"],
                "cancelado_motivo": antes["cancelado_motivo"], "cancelado_origen": antes["cancelado_origen"]}
    if actual != esperado:
        return True
    activo = conn.execute("SELECT 1 FROM plan_cancelacion_motivo WHERE clave = ? AND activo = 1",
                           (despues["motivo"],)).fetchone()
    return activo is None


def _aplicar_cancelar_sesion(conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
    despues = json.loads(row["despues_json"])
    db.cancelar_sesion_plan(conn, row["person_id"], despues["plan_id"], despues["motivo"], origen="persona")
    actual = _plan_cancelar_estado(conn, row["person_id"], despues["plan_id"])
    return {"cancelado_en": actual["cancelado_en"]}


def _drift_deshacer_cancelar_sesion(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    despues = json.loads(row["despues_json"])
    actual = _plan_cancelar_estado(conn, row["person_id"], despues["plan_id"])
    if actual is None:
        return True
    esperado = {"status": "skipped", "cancelado_en": despues["cancelado_en"],
                "cancelado_motivo": despues["motivo"], "cancelado_origen": "persona"}
    return actual != esperado


def _deshacer_cancelar_sesion(conn: sqlite3.Connection, row: sqlite3.Row) -> None:
    antes = json.loads(row["antes_json"])
    despues = json.loads(row["despues_json"])
    with conn:
        conn.execute(
            "UPDATE plan SET status = ?, cancelado_en = ?, cancelado_motivo = ?, cancelado_origen = ? "
            "WHERE id = ? AND person_id = ?",
            (antes["status"], antes["cancelado_en"], antes["cancelado_motivo"], antes["cancelado_origen"],
             despues["plan_id"], row["person_id"]),
        )


def _plan_cambiar_estado(conn: sqlite3.Connection, person_id: int, plan_id: int) -> dict | None:
    fila = conn.execute("SELECT title, ejercicios_json FROM plan WHERE id = ? AND person_id = ?",
                         (plan_id, person_id)).fetchone()
    return dict(fila) if fila is not None else None


def _drift_aplicar_cambiar_sesion(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    antes = json.loads(row["antes_json"])
    despues = json.loads(row["despues_json"])
    actual = _plan_cambiar_estado(conn, row["person_id"], despues["plan_id"])
    return actual is None or actual != antes


def _aplicar_cambiar_sesion(conn: sqlite3.Connection, row: sqlite3.Row) -> None:
    despues = json.loads(row["despues_json"])
    db.cambiar_sesion_plan(conn, row["person_id"], despues["plan_id"], despues["titulo"], despues.get("ejercicios"),
                            origen="persona")


def _drift_deshacer_cambiar_sesion(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    antes = json.loads(row["antes_json"])
    despues = json.loads(row["despues_json"])
    actual = _plan_cambiar_estado(conn, row["person_id"], despues["plan_id"])
    if actual is None:
        return True
    ejercicios = despues.get("ejercicios")
    esperado = {"title": despues["titulo"],
                "ejercicios_json": json.dumps(ejercicios, ensure_ascii=False) if ejercicios is not None
                else antes["ejercicios_json"]}
    return actual != esperado


def _deshacer_cambiar_sesion(conn: sqlite3.Connection, row: sqlite3.Row) -> None:
    antes = json.loads(row["antes_json"])
    despues = json.loads(row["despues_json"])
    with conn:
        conn.execute("UPDATE plan SET title = ?, ejercicios_json = ? WHERE id = ? AND person_id = ?",
                     (antes["title"], antes["ejercicios_json"], despues["plan_id"], row["person_id"]))


# -- descartar_series (BODY-SERIES-ORDEN-1 ruling 4: this module writes workout_set.excluded_by_person
# directly, through db.set_series_excluida -- correct_exercise_set has no equivalent toggle) --------

def _drift_aplicar_descartar_series(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    despues = json.loads(row["despues_json"])
    actuales = {s["set_order"]: s for s in db.exercise_sets(conn, row["person_id"], despues["source"],
                                                             despues["source_id"])}
    for entrada in despues["series"]:
        actual = actuales.get(entrada["set_order"])
        if (actual is None or actual["corrected_by_person"] or actual["set_type"] != "active"
                or actual["excluded_by_person"] != entrada["excluded_antes"]):
            return True
    return False


def _drift_deshacer_descartar_series(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    """Drifted if a slot `aplicar` excluded is no longer excluded -- something else changed it."""
    despues = json.loads(row["despues_json"])
    actuales = {s["set_order"]: s for s in db.exercise_sets(conn, row["person_id"], despues["source"],
                                                             despues["source_id"])}
    for entrada in despues["series"]:
        actual = actuales.get(entrada["set_order"])
        if actual is None or not actual["excluded_by_person"]:
            return True
    return False


def _aplicar_descartar_series(conn: sqlite3.Connection, row: sqlite3.Row) -> None:
    despues = json.loads(row["despues_json"])
    for entrada in despues["series"]:
        db.set_series_excluida(conn, row["person_id"], despues["source"], despues["source_id"],
                                entrada["set_order"], True)


def _deshacer_descartar_series(conn: sqlite3.Connection, row: sqlite3.Row) -> None:
    despues = json.loads(row["despues_json"])
    for entrada in despues["series"]:
        db.set_series_excluida(conn, row["person_id"], despues["source"], despues["source_id"],
                                entrada["set_order"], bool(entrada["excluded_antes"]))


# -- separar_sesion / unir_sesiones (BODY-ENTRENO-VINCULO-1 rulings 4, 5: this module calls
# db.set_vinculo_manual directly -- the one writer of activity's own link columns) ------------------

def _fila_reloj(conn: sqlite3.Connection, row: sqlite3.Row, despues: dict) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT vinculo_manual, vinculo_separado FROM activity WHERE person_id = ? AND source = ? "
        "AND source_id = ?", (row["person_id"], despues["source"], despues["source_id"]),
    ).fetchone()


def _drift_aplicar_separar_sesion(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    despues = json.loads(row["despues_json"])
    reloj = _fila_reloj(conn, row, despues)
    return reloj is None or reloj["vinculo_manual"] != despues["manual_source_id"]


def _drift_deshacer_separar_sesion(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    despues = json.loads(row["despues_json"])
    reloj = _fila_reloj(conn, row, despues)
    return reloj is None or reloj["vinculo_manual"] is not None or not reloj["vinculo_separado"]


def _aplicar_separar_sesion(conn: sqlite3.Connection, row: sqlite3.Row) -> None:
    despues = json.loads(row["despues_json"])
    db.set_vinculo_manual(conn, row["person_id"], despues["source"], despues["source_id"], None, True)


def _deshacer_separar_sesion(conn: sqlite3.Connection, row: sqlite3.Row) -> None:
    despues = json.loads(row["despues_json"])
    db.set_vinculo_manual(conn, row["person_id"], despues["source"], despues["source_id"],
                           despues["manual_source_id"], False)


def _drift_aplicar_unir_sesiones(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    despues = json.loads(row["despues_json"])
    reloj = _fila_reloj(conn, row, despues)
    if reloj is None or reloj["vinculo_manual"] is not None:
        return True
    otro = conn.execute(
        "SELECT 1 FROM activity WHERE person_id = ? AND vinculo_manual = ?",
        (row["person_id"], despues["manual_source_id"]),
    ).fetchone()
    return otro is not None


def _drift_deshacer_unir_sesiones(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    despues = json.loads(row["despues_json"])
    reloj = _fila_reloj(conn, row, despues)
    return reloj is None or reloj["vinculo_manual"] != despues["manual_source_id"]


def _aplicar_unir_sesiones(conn: sqlite3.Connection, row: sqlite3.Row) -> None:
    despues = json.loads(row["despues_json"])
    db.set_vinculo_manual(conn, row["person_id"], despues["source"], despues["source_id"],
                           despues["manual_source_id"], False)


def _deshacer_unir_sesiones(conn: sqlite3.Connection, row: sqlite3.Row) -> None:
    despues = json.loads(row["despues_json"])
    db.set_vinculo_manual(conn, row["person_id"], despues["source"], despues["source_id"], None, False)


# -- emparejar_tiempos_reloj (BODY-SERIES-REEMPAREJAR-1 ruling 3: this module calls
# db.aplicar_emparejamiento/db.deshacer_emparejamiento directly -- the one writers of workout_set's
# own seven garmin_* timing columns for this tool, never a direct UPDATE here) ----------------------

def _filas_emparejamiento_actuales(conn: sqlite3.Connection, person_id: int, despues: dict) -> dict[int, sqlite3.Row]:
    ordenes = [p["set_order"] for p in despues["pares"]]
    placeholders = ",".join("?" * len(ordenes))
    filas = conn.execute(
        f"SELECT set_order, garmin_category, garmin_exercise, garmin_reps, garmin_weight_value, "
        f"garmin_weight_unit, garmin_duration_s, garmin_start_local FROM workout_set WHERE "
        f"person_id = ? AND activity_source = ? AND activity_source_id = ? AND set_order IN ({placeholders})",
        (person_id, despues["source"], despues["source_id"], *ordenes),
    ).fetchall()
    return {f["set_order"]: f for f in filas}


def _drift_aplicar_emparejar_tiempos_reloj(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    """Drifted when a pair's own row no longer holds exactly the `antes` the plan captured --
    including a row that already gained watch timing some other way since (the writer's own
    `garmin_start_local IS NULL` guard is the last line of defense for the same race, ruling 3)."""
    despues = json.loads(row["despues_json"])
    actuales = _filas_emparejamiento_actuales(conn, row["person_id"], despues)
    for par in despues["pares"]:
        actual = actuales.get(par["set_order"])
        if actual is None or any(actual[c] != par["antes"][c] for c in db.COLUMNAS_RELOJ_EMPAREJAMIENTO):
            return True
    return False


def _drift_deshacer_emparejar_tiempos_reloj(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    despues = json.loads(row["despues_json"])
    actuales = _filas_emparejamiento_actuales(conn, row["person_id"], despues)
    for par in despues["pares"]:
        actual = actuales.get(par["set_order"])
        if actual is None or any(actual[c] != par["despues"][c] for c in db.COLUMNAS_RELOJ_EMPAREJAMIENTO):
            return True
    return False


def _aplicar_emparejar_tiempos_reloj(conn: sqlite3.Connection, row: sqlite3.Row) -> None:
    despues = json.loads(row["despues_json"])
    db.aplicar_emparejamiento(conn, row["person_id"], despues["source"], despues["source_id"], despues["pares"])


def _deshacer_emparejar_tiempos_reloj(conn: sqlite3.Connection, row: sqlite3.Row) -> None:
    despues = json.loads(row["despues_json"])
    db.deshacer_emparejamiento(conn, row["person_id"], despues["source"], despues["source_id"], despues["pares"])


# -- registrar_medida (BODY-ENTRENO-MEDIDA-1: this module calls db.set_metric with source='self') -

def _drift_aplicar_registrar_medida(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    antes = json.loads(row["antes_json"]) if row["antes_json"] is not None else {}
    despues = json.loads(row["despues_json"])
    actual = conn.execute(
        "SELECT value FROM daily_metric WHERE person_id = ? AND day = ? AND metric_key = ?",
        (row["person_id"], despues["day"], despues["metric_key"]),
    ).fetchone()
    return (actual["value"] if actual else None) != antes.get("value")


def _drift_deshacer_registrar_medida(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    despues = json.loads(row["despues_json"])
    actual = conn.execute(
        "SELECT value FROM daily_metric WHERE person_id = ? AND day = ? AND metric_key = ?",
        (row["person_id"], despues["day"], despues["metric_key"]),
    ).fetchone()
    return (actual["value"] if actual else None) != despues["value"]


def _aplicar_registrar_medida(conn: sqlite3.Connection, row: sqlite3.Row) -> None:
    despues = json.loads(row["despues_json"])
    with conn:
        db.set_metric(conn, despues["day"], despues["metric_key"], despues["value"], "self", row["person_id"])


def _deshacer_registrar_medida(conn: sqlite3.Connection, row: sqlite3.Row) -> None:
    antes = json.loads(row["antes_json"]) if row["antes_json"] is not None else {}
    despues = json.loads(row["despues_json"])
    with conn:
        db.set_metric(conn, despues["day"], despues["metric_key"], antes.get("value"), "self", row["person_id"])


# -- registrar_dolor (ORCH-CARLOS-DELEGATES-TIER-1-1 ruling 5: this module calls
# db.registrar_dolor_entreno, update-shaped like registrar_medida -- the UNIQUE(person_id,
# sets_source, sets_source_id, ejercicio) key makes both apply and undo an upsert on the same row,
# never a delete; undo blanks durante/despues/movimiento back to whatever they were before, same
# as registrar_medida's own undo blanks a metric back to None) ------------------------------------

def _dolor_actual(conn: sqlite3.Connection, row: sqlite3.Row) -> dict | None:
    despues = json.loads(row["despues_json"])
    fila = conn.execute(
        "SELECT dolor_durante, dolor_despues, movimiento FROM entreno_dolor WHERE person_id = ? AND "
        "sets_source = ? AND sets_source_id = ? AND ejercicio = ?",
        (row["person_id"], despues["sets_source"], despues["sets_source_id"], despues["ejercicio"]),
    ).fetchone()
    return dict(fila) if fila else None


def _drift_aplicar_registrar_dolor(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    antes = json.loads(row["antes_json"]) if row["antes_json"] is not None else None
    esperado = antes if antes is not None else {"dolor_durante": None, "dolor_despues": None, "movimiento": None}
    actual = _dolor_actual(conn, row)
    actual = actual if actual is not None else {"dolor_durante": None, "dolor_despues": None, "movimiento": None}
    return actual != esperado


def _drift_deshacer_registrar_dolor(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    despues = json.loads(row["despues_json"])
    esperado = {"dolor_durante": despues.get("dolor_durante"), "dolor_despues": despues.get("dolor_despues"),
                "movimiento": despues.get("movimiento")}
    actual = _dolor_actual(conn, row)
    actual = actual if actual is not None else {"dolor_durante": None, "dolor_despues": None, "movimiento": None}
    return actual != esperado


def _aplicar_registrar_dolor(conn: sqlite3.Connection, row: sqlite3.Row) -> None:
    despues = json.loads(row["despues_json"])
    with conn:
        db.registrar_dolor_entreno(
            conn, row["person_id"], despues["day"], despues["sets_source"], despues["sets_source_id"],
            [{"ejercicio": despues["ejercicio"], "zona": despues["zona"],
              "dolor_durante": despues.get("dolor_durante"), "dolor_despues": despues.get("dolor_despues"),
              "movimiento": despues.get("movimiento")}])


def _deshacer_registrar_dolor(conn: sqlite3.Connection, row: sqlite3.Row) -> None:
    antes = json.loads(row["antes_json"]) if row["antes_json"] is not None else {}
    despues = json.loads(row["despues_json"])
    with conn:
        db.registrar_dolor_entreno(
            conn, row["person_id"], despues["day"], despues["sets_source"], despues["sets_source_id"],
            [{"ejercicio": despues["ejercicio"], "zona": despues["zona"],
              "dolor_durante": antes.get("dolor_durante"), "dolor_despues": antes.get("dolor_despues"),
              "movimiento": antes.get("movimiento")}])


# -- marcar_habito (BODY-ENTRENO-HABITO-AUTO-1: this module calls goals.check_habit directly) ---

def _drift_aplicar_marcar_habito(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    antes = json.loads(row["antes_json"]) if row["antes_json"] is not None else {}
    despues = json.loads(row["despues_json"])
    actual = conn.execute(
        "SELECT done, note FROM habit_check WHERE habit_id = ? AND person_id = ? AND day = ?",
        (despues["habit_id"], row["person_id"], despues["day"]),
    ).fetchone()
    if row["antes_json"] is None:
        return actual is not None
    return actual is None or bool(actual["done"]) != antes.get("done") or actual["note"] != antes.get("note")


def _drift_deshacer_marcar_habito(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    despues = json.loads(row["despues_json"])
    actual = conn.execute(
        "SELECT done, note FROM habit_check WHERE habit_id = ? AND person_id = ? AND day = ?",
        (despues["habit_id"], row["person_id"], despues["day"]),
    ).fetchone()
    return actual is None or not actual["done"] or actual["note"] != despues.get("note")


def _aplicar_marcar_habito(conn: sqlite3.Connection, row: sqlite3.Row) -> None:
    despues = json.loads(row["despues_json"])
    person_id = row["person_id"]
    hoy = fechas.hoy_local(db.person(conn, person_id))
    goals.check_habit(conn, despues["habit_id"], person_id, despues["day"], True, despues.get("note"), hoy=hoy)


def _deshacer_marcar_habito(conn: sqlite3.Connection, row: sqlite3.Row) -> None:
    """When there was no prior habit_check row, restoring "no row at all" is not expressible
    through `check_habit` (which only ever upserts), so this is a direct DELETE."""
    antes = json.loads(row["antes_json"]) if row["antes_json"] is not None else {}
    despues = json.loads(row["despues_json"])
    person_id = row["person_id"]
    with conn:
        if not antes:
            conn.execute("DELETE FROM habit_check WHERE habit_id = ? AND person_id = ? AND day = ?",
                         (despues["habit_id"], person_id, despues["day"]))
        else:
            conn.execute(
                "UPDATE habit_check SET done = ?, note = ? WHERE habit_id = ? AND person_id = ? AND day = ?",
                (1 if antes["done"] else 0, antes.get("note"), despues["habit_id"], person_id, despues["day"]))


# -- proponer_experimento (BODY-EXPERIMENTOS-REGISTRO-1: insert-shaped, like planear_entreno -- this
# module is the one writer of `experimento` through db.crear_experimento/db.borrar_experimento) ---

def _drift_deshacer_proponer_experimento(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    """Drifted if the row no longer matches what was applied, OR if a day has already been marked
    against it -- the same "no dependent row" condition `db.borrar_experimento` itself refuses on,
    checked here first so a genuine mismatch reads as the usual 'propuesta_desactualizada', never
    a raised exception."""
    despues = json.loads(row["despues_json"])
    eid = despues.get("experimento_id")
    e = conn.execute(
        "SELECT titulo, metricas, ventana, filtro_dias, fecha_inicio FROM experimento "
        "WHERE id = ? AND person_id = ?", (eid, row["person_id"])).fetchone()
    if e is None:
        return True
    if (e["titulo"] != despues["titulo"] or json.loads(e["metricas"]) != despues["metricas"]
            or json.loads(e["ventana"]) != despues["ventana"] or json.loads(e["filtro_dias"]) != despues["filtro_dias"]
            or e["fecha_inicio"] != despues["fecha_inicio"]):
        return True
    tiene_registro = conn.execute(
        "SELECT 1 FROM experimento_registro WHERE experimento_id = ?", (eid,)).fetchone()
    return tiene_registro is not None


def _aplicar_proponer_experimento(conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
    despues = json.loads(row["despues_json"])
    eid = db.crear_experimento(
        conn, row["person_id"], despues["titulo"], despues["metricas"], despues["ventana"], despues["filtro_dias"],
        habito_id=despues.get("habito_id"), dias_prueba_objetivo=despues.get("dias_prueba_objetivo"),
        fecha_inicio=despues["fecha_inicio"], goal_id=despues.get("horizonte_goal_id"),
    )
    return {"experimento_id": eid}


def _deshacer_proponer_experimento(conn: sqlite3.Connection, row: sqlite3.Row) -> None:
    despues = json.loads(row["despues_json"])
    eid = despues.get("experimento_id")
    if eid is not None:
        db.borrar_experimento(conn, row["person_id"], eid)


# -- proponer_practica (BODY-HISTORIA-VIDA-2 ruling 3: this module is the one caller of
# practicas.crear with origen='asistente') -------------------------------------------------------

def _drift_deshacer_proponer_practica(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    """Drifted only on a genuine field mismatch -- never on whether a habit has since linked to
    this practica as its evidence. That is what decides archive-vs-hard-delete inside
    `_deshacer_proponer_practica` itself, not a reason to refuse the whole undo."""
    despues = json.loads(row["despues_json"])
    pid = despues.get("practica_id")
    p = conn.execute(
        "SELECT titulo, fuente, regla_json, meta_dias_semana FROM practica WHERE id = ? AND person_id = ?",
        (pid, row["person_id"])).fetchone()
    if p is None:
        return True
    return (p["titulo"] != despues["titulo"] or p["fuente"] != despues["fuente"]
            or json.loads(p["regla_json"]) != despues["regla"]
            or p["meta_dias_semana"] != despues["meta_dias_semana"])


def _aplicar_proponer_practica(conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
    despues = json.loads(row["despues_json"])
    pid = practicas.crear(
        conn, row["person_id"], despues["titulo"], despues["fuente"], despues["regla"],
        meta_dias_semana=despues["meta_dias_semana"], origen="asistente",
    )
    return {"practica_id": pid}


def _deshacer_proponer_practica(conn: sqlite3.Connection, row: sqlite3.Row) -> None:
    """Ruling 3's own choice: archived, never hard-deleted, once a habit has linked to it as
    evidence -- the same 'never remove something depended-upon' rule goals/habits already follow
    for undo (`_deshacer_meta`'s own habits are deactivated, not dropped). A fresh,
    still-unreferenced insert is removed outright instead, the same rule
    `_deshacer_proponer_experimento` follows via `db.borrar_experimento`. Either way the habit's
    own citation keeps working: `practicas.estado`/`dias_estado` never filter on `archivada_en`
    (only `listar` does)."""
    despues = json.loads(row["despues_json"])
    pid = despues.get("practica_id")
    if pid is None:
        return
    referenciada = conn.execute("SELECT 1 FROM habit WHERE practica_id = ?", (pid,)).fetchone()
    if referenciada is not None:
        practicas.archivar(conn, row["person_id"], pid)
    else:
        with conn:
            conn.execute("DELETE FROM practica WHERE id = ? AND person_id = ?", (pid, row["person_id"]))


# -- corregir_despertar (BODY-DESPERTAR-REAL-4 ruling 2: this module calls
# db.guardar_despertar_correccion/db.borrar_despertar_correccion directly, the one writer of
# despertar_correccion -- Garmin's own sleep_session row is never touched either way) -----------

def _drift_aplicar_corregir_despertar(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    antes = json.loads(row["antes_json"]) if row["antes_json"] is not None else {"existia": False}
    despues = json.loads(row["despues_json"])
    actual = db.despertar_correcciones(conn, row["person_id"], despues["fecha"]).get(despues["tipo"])
    if not antes.get("existia"):
        return actual is not None
    return (actual is None or actual["hora_local"] != antes.get("hora_local")
            or actual.get("dia_offset", 0) != antes.get("dia_offset", 0)
            or actual["modelo_version"] != antes.get("modelo_version") or actual["origen"] != antes.get("origen"))


def _drift_deshacer_corregir_despertar(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    despues = json.loads(row["despues_json"])
    actual = db.despertar_correcciones(conn, row["person_id"], despues["fecha"]).get(despues["tipo"])
    if actual is None:
        return True
    return (actual["hora_local"] != despues["hora_local"]
            or actual.get("dia_offset", 0) != despues.get("dia_offset", 0)
            or actual["modelo_version"] != despues.get("modelo_version") or actual["origen"] != "asistente")


def _aplicar_corregir_despertar(conn: sqlite3.Connection, row: sqlite3.Row) -> None:
    despues = json.loads(row["despues_json"])
    db.guardar_despertar_correccion(conn, row["person_id"], despues["fecha"], despues["tipo"],
                                     despues["hora_local"], despues["modelo_version"], "asistente",
                                     despues.get("dia_offset", 0))
    # BODY-DESPERTAR-REAL-6B ruling 3, widened by BODY-SUENO-INICIO-2 ruling 5: a 'sueno' or
    # 'dormido' correction can change the sleep_minutes figure (the view's own joins) --
    # 'levantado' recomputes nothing.
    if despues["tipo"] != "levantado":
        readiness.recompute_desde(conn, row["person_id"], despues["fecha"])


def _deshacer_corregir_despertar(conn: sqlite3.Connection, row: sqlite3.Row) -> None:
    antes = json.loads(row["antes_json"]) if row["antes_json"] is not None else {"existia": False}
    despues = json.loads(row["despues_json"])
    if antes.get("existia"):
        db.guardar_despertar_correccion(conn, row["person_id"], despues["fecha"], despues["tipo"],
                                         antes["hora_local"], antes.get("modelo_version"), antes["origen"],
                                         antes.get("dia_offset", 0))
    else:
        db.borrar_despertar_correccion(conn, row["person_id"], despues["fecha"], despues["tipo"])
    if despues["tipo"] != "levantado":
        readiness.recompute_desde(conn, row["person_id"], despues["fecha"])


# -- marcar_experimento (this module calls db.registrar_dia_experimento directly) ---------------

def _drift_aplicar_marcar_experimento(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    antes = json.loads(row["antes_json"]) if row["antes_json"] is not None else None
    despues = json.loads(row["despues_json"])
    actual = conn.execute(
        "SELECT ocurrio, nota FROM experimento_registro WHERE experimento_id = ? AND person_id = ? AND day = ?",
        (despues["experimento_id"], row["person_id"], despues["day"])).fetchone()
    if antes is None:
        return actual is not None
    return (actual is None or bool(actual["ocurrio"]) != antes.get("ocurrio") or actual["nota"] != antes.get("nota"))


def _drift_deshacer_marcar_experimento(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    despues = json.loads(row["despues_json"])
    actual = conn.execute(
        "SELECT ocurrio, nota FROM experimento_registro WHERE experimento_id = ? AND person_id = ? AND day = ?",
        (despues["experimento_id"], row["person_id"], despues["day"])).fetchone()
    return (actual is None or bool(actual["ocurrio"]) != despues["ocurrio"]
            or actual["nota"] != despues.get("nota"))


def _aplicar_marcar_experimento(conn: sqlite3.Connection, row: sqlite3.Row) -> None:
    despues = json.loads(row["despues_json"])
    db.registrar_dia_experimento(conn, despues["experimento_id"], row["person_id"], despues["day"],
                                  despues["ocurrio"], despues.get("nota"))


def _deshacer_marcar_experimento(conn: sqlite3.Connection, row: sqlite3.Row) -> None:
    """When there was no prior registro row, restoring "no row at all" is not expressible through
    `db.registrar_dia_experimento` (which only ever upserts), so this is a direct DELETE -- the
    same exception `marcar_habito`'s own undo takes on `habit_check`."""
    antes = json.loads(row["antes_json"]) if row["antes_json"] is not None else None
    despues = json.loads(row["despues_json"])
    with conn:
        if antes is None:
            conn.execute(
                "DELETE FROM experimento_registro WHERE experimento_id = ? AND person_id = ? AND day = ?",
                (despues["experimento_id"], row["person_id"], despues["day"]))
        else:
            conn.execute(
                "UPDATE experimento_registro SET ocurrio = ?, nota = ? "
                "WHERE experimento_id = ? AND person_id = ? AND day = ?",
                (1 if antes["ocurrio"] else 0, antes.get("nota"), despues["experimento_id"], row["person_id"],
                 despues["day"]))


# -- registrar_ingesta (BODY-PROTEINA-1: insert-shaped, like planear_entreno/proponer_experimento --
# this module is the one writer of `ingesta` through db.registrar_ingesta/db.borrar_ingesta) ------

def _drift_deshacer_registrar_ingesta(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    despues = json.loads(row["despues_json"])
    iid = despues.get("ingesta_id")
    r = conn.execute(
        "SELECT amount, metric_key, day FROM ingesta WHERE id = ? AND person_id = ?",
        (iid, row["person_id"])).fetchone()
    return (r is None or r["amount"] != despues["amount"] or r["metric_key"] != despues["metric_key"]
            or r["day"] != despues["day"])


def _aplicar_registrar_ingesta(conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
    despues = json.loads(row["despues_json"])
    iid = db.registrar_ingesta(conn, row["person_id"], despues["day"], despues["metric_key"], despues["amount"],
                                despues["estimado"], despues.get("descripcion"), despues.get("ts_local"))
    return {"ingesta_id": iid}


def _deshacer_registrar_ingesta(conn: sqlite3.Connection, row: sqlite3.Row) -> None:
    despues = json.loads(row["despues_json"])
    iid = despues.get("ingesta_id")
    if iid is not None:
        db.borrar_ingesta(conn, row["person_id"], iid)


# -- corregir_ingesta (this module calls db.corregir_ingesta directly, update-shaped like
# registrar_medida) -------------------------------------------------------------------------------

def _drift_aplicar_corregir_ingesta(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    antes = json.loads(row["antes_json"])
    despues = json.loads(row["despues_json"])
    actual = conn.execute(
        "SELECT amount FROM ingesta WHERE id = ? AND person_id = ?",
        (despues["ingesta_id"], row["person_id"])).fetchone()
    return actual is None or actual["amount"] != antes["amount"]


def _drift_deshacer_corregir_ingesta(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    despues = json.loads(row["despues_json"])
    actual = conn.execute(
        "SELECT amount FROM ingesta WHERE id = ? AND person_id = ?",
        (despues["ingesta_id"], row["person_id"])).fetchone()
    return actual is None or actual["amount"] != despues["amount"]


def _aplicar_corregir_ingesta(conn: sqlite3.Connection, row: sqlite3.Row) -> None:
    despues = json.loads(row["despues_json"])
    db.corregir_ingesta(conn, row["person_id"], despues["ingesta_id"], despues["amount"])


def _deshacer_corregir_ingesta(conn: sqlite3.Connection, row: sqlite3.Row) -> None:
    antes = json.loads(row["antes_json"])
    despues = json.loads(row["despues_json"])
    db.corregir_ingesta(conn, row["person_id"], despues["ingesta_id"], antes["amount"])


# -- borrar_ingesta (this module calls db.borrar_ingesta directly; undo re-inserts through
# db.registrar_ingesta -- a new row with the same values, not the same id, the same "functionally
# equivalent" restoration proponer_experimento's own undo uses) -----------------------------------

def _drift_aplicar_borrar_ingesta(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    antes = json.loads(row["antes_json"])
    despues = json.loads(row["despues_json"])
    actual = conn.execute(
        "SELECT amount, metric_key, day FROM ingesta WHERE id = ? AND person_id = ?",
        (despues["ingesta_id"], row["person_id"])).fetchone()
    if actual is None:
        return True
    return (actual["amount"] != antes["amount"] or actual["metric_key"] != antes["metric_key"]
            or actual["day"] != antes["day"])


def _drift_deshacer_borrar_ingesta(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    """Drifted if the row is no longer gone -- something else re-created it since apply deleted it."""
    despues = json.loads(row["despues_json"])
    actual = conn.execute(
        "SELECT 1 FROM ingesta WHERE id = ? AND person_id = ?",
        (despues["ingesta_id"], row["person_id"])).fetchone()
    return actual is not None


def _aplicar_borrar_ingesta(conn: sqlite3.Connection, row: sqlite3.Row) -> None:
    despues = json.loads(row["despues_json"])
    db.borrar_ingesta(conn, row["person_id"], despues["ingesta_id"])


def _deshacer_borrar_ingesta(conn: sqlite3.Connection, row: sqlite3.Row) -> None:
    antes = json.loads(row["antes_json"])
    db.registrar_ingesta(conn, row["person_id"], antes["day"], antes["metric_key"], antes["amount"],
                          antes["estimado"], antes.get("descripcion"), antes.get("ts_local"))


# -- registrar_comida (BODY-COMIDA-1: insert-shaped, like registrar_ingesta -- this module is the
# one writer of `comida` through db.crear_comida/db.borrar_comida; apply writes the `comida` row
# plus every one of its own `ingesta` children in one transaction, undo removes them together) ----

def _productos_actuales(conn: sqlite3.Connection, comida_id: int) -> list[tuple]:
    """A meal's own current `comida_producto` lines, as an order-independent comparison key."""
    return sorted((r["producto_id"], float(r["cantidad"]), r["unidad"]) for r in conn.execute(
        "SELECT producto_id, cantidad, unidad FROM comida_producto WHERE comida_id = ?", (comida_id,)))


def _productos_esperados(lineas: list[dict]) -> list[tuple]:
    """The same comparison key as `_productos_actuales`, for a proposal row's own recorded
    `antes`/`despues` `productos` list."""
    return sorted((p["producto_id"], float(p["cantidad"]), p["unidad"]) for p in lineas)


def _drift_deshacer_registrar_comida(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    despues = json.loads(row["despues_json"])
    cid = despues.get("comida_id")
    r = conn.execute(
        "SELECT descripcion, day FROM comida WHERE id = ? AND person_id = ?",
        (cid, row["person_id"])).fetchone()
    if r is None or r["descripcion"] != despues["descripcion"] or r["day"] != despues["day"]:
        return True
    cantidades_actuales = {c["metric_key"]: c["amount"] for c in conn.execute(
        "SELECT metric_key, amount FROM ingesta WHERE comida_id = ?", (cid,))}
    cantidades_despues = {c["metric_key"]: c["amount"] for c in despues["cantidades"]}
    if cantidades_actuales != cantidades_despues:
        return True
    # BODY-COMIDA-PRODUCTO-1-B: the drift check covers product lines as it covers cantidades --
    # only when THIS proposal named any (an older proposal with no `productos` key at all never
    # had a line to compare).
    if "productos" in despues and _productos_actuales(conn, cid) != _productos_esperados(despues["productos"]):
        return True
    return False


def _drift_aplicar_registrar_comida(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    """BODY-COMIDA-COMPARTIDA-1: the one case `registrar_comida` CAN drift before apply -- a
    `compartida_con` eater who left the household, or turned consent off, since the proposal was
    made. `_sin_drift`'s own reasoning ("insert-shaped, no value before") still holds for a plain
    meal (no `compartida_con`), so this is the only extra check."""
    despues = json.loads(row["despues_json"])
    compartida_con = despues.get("compartida_con")
    if not compartida_con:
        return False
    hh = household.household_of(conn, row["person_id"])
    if hh is None:
        return True
    miembros = set(hh.member_ids)
    return any(c["person_id"] not in miembros or not compartir.recibe_comidas(conn, c["person_id"])
               for c in compartida_con)


def _aplicar_registrar_comida(conn: sqlite3.Connection, row: sqlite3.Row, *, origen: str | None = None,
                               origen_ref: str | None = None) -> dict:
    """`origen`/`origen_ref` (BODY-DESPENSA-EN-CASA-1 ruling 1b): given ONLY when this proposal is
    being applied through Hogar's own door (rutas/mcp_remoto.llamar_herramienta(..., origin="hogar")
    by way of api_hogar_registrar) -- `aplicar()` below reads them off that SAME call rather than
    inferring them afterwards, and carries them down to db.crear_comida in this SAME transaction, so
    despensa_envio.actualizar_para_comida (called from inside that write) already sees
    comida.origen = 'hogar' the first time it looks, and never sends this meal back to Hogar."""
    despues = json.loads(row["despues_json"])
    en_casa = despues.get("en_casa")
    compartida_con = despues.get("compartida_con")
    if compartida_con:
        comensales = [{"person_id": row["person_id"],
                       "nutrientes": {c["metric_key"]: c["amount"] for c in despues["cantidades"]}}]
        comensales += [{"person_id": c["person_id"], "nutrientes": c["nutrientes"],
                         "porcion_texto": c.get("porcion_texto")} for c in compartida_con]
        resultado = comida_compartida.compartir_comida(
            conn, row["person_id"], day=despues["day"], ts_local=despues.get("ts_local"),
            descripcion=despues.get("descripcion"), comensales=comensales, origen="body",
            origen_ref=str(row["id"]), productos=despues.get("productos"), en_casa=en_casa)
        autor_porcion = conn.execute(
            "SELECT comida_id FROM comida_compartida_porcion WHERE comida_compartida_id = ? AND person_id = ?",
            (resultado["comida_compartida_id"], row["person_id"]),
        ).fetchone()
        return {"comida_id": autor_porcion["comida_id"], "comida_compartida_id": resultado["comida_compartida_id"]}
    cid = db.crear_comida(conn, row["person_id"], despues["day"], despues["cantidades"],
                           despues.get("descripcion"), despues.get("ts_local"), despues.get("momento"),
                           productos=despues.get("productos"), en_casa=en_casa, origen=origen,
                           origen_ref=origen_ref)
    return {"comida_id": cid}


def _deshacer_registrar_comida(conn: sqlite3.Connection, row: sqlite3.Row) -> str | None:
    """Returns the outbox row's own `origen_id` when the meal just removed had a cut already LIVE
    at Hogar (BODY-DESPENSA-EN-CASA-1 ruling 3) -- `deshacer()` below hands this up so its own
    caller (rutas/asistente.py's undo route) can fire a direct, best-effort DELETE. None otherwise,
    including for a shared-pot undo (comida_compartida.deshacer_autor's own comida never carries
    products belonging to anyone but the author -- it CAN have a live cut, but that path reaches
    db._borrar_comida_tx through a different module boundary not wired to return one here; a
    shared-pot delete-after-apply is rare enough, and the pot's own author-only product lines mean
    the gap is the same bounded one `db.borrar_comida`'s own docstring already names)."""
    despues = json.loads(row["despues_json"])
    ccid = despues.get("comida_compartida_id")
    if ccid is not None:
        # BODY-COMIDA-COMPARTIDA-1 ruling 4: removes the author's own comida and discards every
        # still-pending portion of this same meal -- an already-applied portion of another eater is
        # theirs and is left exactly as it is.
        comida_compartida.deshacer_autor(conn, row["person_id"], ccid)
        return None
    cid = despues.get("comida_id")
    if cid is not None:
        return db.borrar_comida(conn, row["person_id"], cid)
    return None


# -- corregir_comida (BODY-COMIDA-CORREGIR-1: this module calls db.corregir_comida directly,
# update-shaped like corregir_periodo -- `antes`/`despues` each carry the meal's FULL state (day,
# ts_local, descripcion, every amount), so apply writes `despues` and undo restores `antes`,
# through the SAME writer, symmetrically. Not in ACCIONES_REEMPLAZABLES: two corrections of two
# different meals on the same day are both real, never a same-day replacement.) -------------------

def _comida_estado_coincide(conn: sqlite3.Connection, person_id: int, comida_id: int, estado: dict) -> bool:
    fila = conn.execute("SELECT day, ts_local, descripcion, en_casa FROM comida WHERE id = ? AND person_id = ?",
                        (comida_id, person_id)).fetchone()
    if fila is None:
        return False
    en_casa_actual = None if fila["en_casa"] is None else bool(fila["en_casa"])
    if (fila["day"] != estado["day"] or fila["ts_local"] != estado.get("ts_local")
            or fila["descripcion"] != estado.get("descripcion")
            or en_casa_actual != estado.get("en_casa")):
        return False
    cantidades_actuales = {r["metric_key"]: r["amount"] for r in conn.execute(
        "SELECT metric_key, amount FROM ingesta WHERE comida_id = ?", (comida_id,))}
    cantidades_esperadas = {c["metric_key"]: c["amount"] for c in estado.get("cantidades", [])}
    if cantidades_actuales != cantidades_esperadas:
        return False
    # BODY-COMIDA-PRODUCTO-1-B: `antes` always carries a full `productos` snapshot (even an empty
    # list); `despues` carries one only when THIS correction touched products, so its absence
    # there means "not this correction's business" rather than "must be empty".
    if "productos" in estado and _productos_actuales(conn, comida_id) != _productos_esperados(estado["productos"]):
        return False
    return True


def _drift_aplicar_corregir_comida(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    antes = json.loads(row["antes_json"])
    despues = json.loads(row["despues_json"])
    return not _comida_estado_coincide(conn, row["person_id"], despues["comida_id"], antes)


def _drift_deshacer_corregir_comida(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    despues = json.loads(row["despues_json"])
    return not _comida_estado_coincide(conn, row["person_id"], despues["comida_id"], despues)


def _aplicar_corregir_comida(conn: sqlite3.Connection, row: sqlite3.Row) -> None:
    despues = json.loads(row["despues_json"])
    db.corregir_comida(conn, row["person_id"], despues["comida_id"], ts_local=despues.get("ts_local"),
                       day=despues["day"], descripcion=despues["descripcion"], cantidades=despues["cantidades"],
                       productos=despues.get("productos"), en_casa=despues.get("en_casa"))


def _deshacer_corregir_comida(conn: sqlite3.Connection, row: sqlite3.Row) -> None:
    antes = json.loads(row["antes_json"])
    despues = json.loads(row["despues_json"])
    # BODY-COMIDA-PRODUCTO-1-B: `antes["productos"]` is always a full snapshot (ruling A's "a
    # correction's undo puts the old lines back"), so it is passed explicitly here every time,
    # whether or not the correction being undone itself touched products. `antes["en_casa"]`
    # (BODY-DESPENSA-EN-CASA-1) is the same kind of full snapshot.
    db.corregir_comida(conn, row["person_id"], despues["comida_id"], ts_local=antes.get("ts_local"),
                       day=antes["day"], descripcion=antes["descripcion"], cantidades=antes["cantidades"],
                       productos=antes.get("productos"), en_casa=antes.get("en_casa"))


# -- crear_producto (BODY-COMIDA-PRODUCTO-1-B ruling B: insert-shaped, like registrar_comida --
# this module is the one writer of `producto`/`producto_nutricion` through
# productos.crear_producto_manual/establecer_nutricion and, on undo,
# productos.borrar_producto_manual, refused -- by both the drift check below and the writer
# itself, the same "defense in depth" pair db.borrar_experimento/proponer_experimento already
# use -- once any meal names the product in `comida_producto`) --------------------------------

def _drift_deshacer_crear_producto(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    despues = json.loads(row["despues_json"])
    producto_id = despues.get("producto_id")
    return conn.execute(
        "SELECT 1 FROM comida_producto WHERE producto_id = ? LIMIT 1", (producto_id,)
    ).fetchone() is not None


def _aplicar_crear_producto(conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
    despues = json.loads(row["despues_json"])
    producto_id = productos.crear_producto_manual(
        conn, row["person_id"], despues["nombre"], marca=despues.get("marca"),
        tamano_neto=despues.get("tamano_neto"), tamano_unidad=despues.get("tamano_unidad"))
    nutrientes = despues.get("nutrientes") or {}
    if nutrientes:
        basis = {"g": "100g", "ml": "100ml", "unidad": "unidad"}[despues["tamano_unidad"]]
        for metric_key, amount in nutrientes.items():
            productos.establecer_nutricion(conn, producto_id, metric_key, amount, basis, "etiqueta")
    return {"producto_id": producto_id}


def _deshacer_crear_producto(conn: sqlite3.Connection, row: sqlite3.Row) -> None:
    despues = json.loads(row["despues_json"])
    producto_id = despues.get("producto_id")
    if producto_id is not None:
        productos.borrar_producto_manual(conn, row["person_id"], producto_id)


# -- registrar_checkin (BODY-CHECKIN-1: insert-shaped, like registrar_comida -- this module is the
# one writer of `checkin` through db.crear_checkin/db.borrar_checkin, which write/remove the note
# (`checkin_nota`) in the SAME transaction, ruling 3) -------------------------------------------

def _drift_deshacer_registrar_checkin(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    despues = json.loads(row["despues_json"])
    checkin_id = despues.get("checkin_id")
    r = conn.execute(
        "SELECT day, momento, mood, energy, stress_felt FROM checkin WHERE id = ? AND person_id = ?",
        (checkin_id, row["person_id"])).fetchone()
    if r is None:
        return True
    actual = (r["day"], r["momento"], r["mood"], r["energy"], r["stress_felt"])
    esperado = (despues["day"], despues["momento"], despues.get("mood"), despues.get("energy"),
                despues.get("stress_felt"))
    if actual != esperado:
        return True
    nota_row = conn.execute("SELECT nota FROM checkin_nota WHERE id = ?", (checkin_id,)).fetchone()
    return (nota_row["nota"] if nota_row else None) != despues.get("nota")


def _aplicar_registrar_checkin(conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
    despues = json.loads(row["despues_json"])
    checkin_id = db.crear_checkin(conn, row["person_id"], despues["day"], despues["momento"],
                                   ts_local=despues.get("ts_local"), mood=despues.get("mood"),
                                   energy=despues.get("energy"), stress_felt=despues.get("stress_felt"),
                                   nota=despues.get("nota"))
    return {"checkin_id": checkin_id}


def _deshacer_registrar_checkin(conn: sqlite3.Connection, row: sqlite3.Row) -> None:
    despues = json.loads(row["despues_json"])
    checkin_id = despues.get("checkin_id")
    if checkin_id is not None:
        db.borrar_checkin(conn, row["person_id"], checkin_id)


# -- marcar_periodo (BODY-PERIODO-1: insert-shaped, like registrar_ingesta -- this module is the
# one writer of `period` through db.crear_periodo/db.borrar_periodo) -------------------------------

def _drift_deshacer_marcar_periodo(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    despues = json.loads(row["despues_json"])
    pid = despues.get("period_id")
    r = conn.execute(
        "SELECT kind, start_day, end_day FROM period WHERE id = ? AND person_id = ?",
        (pid, row["person_id"])).fetchone()
    return (r is None or r["kind"] != despues["kind"] or r["start_day"] != despues["start_day"]
            or r["end_day"] != despues.get("end_day"))


def _aplicar_marcar_periodo(conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
    despues = json.loads(row["despues_json"])
    pid = db.crear_periodo(conn, row["person_id"], despues["kind"], despues["start_day"],
                            despues.get("end_day"), despues.get("note"), despues.get("zonas"))
    return {"period_id": pid}


def _deshacer_marcar_periodo(conn: sqlite3.Connection, row: sqlite3.Row) -> None:
    despues = json.loads(row["despues_json"])
    pid = despues.get("period_id")
    if pid is not None:
        db.borrar_periodo(conn, row["person_id"], pid)


# -- registrar_altitud (BODY-MINUTO-ANALISIS-6-ALTITUD, ORCH-CARLOS-DELEGATES-TIER-1-1 ruling 4:
# insert-shaped, like marcar_periodo above -- this module is the one writer of altitud_estancia
# through db.crear_altitud_estancia/db.borrar_altitud_estancia) ---------------------------------

def _drift_deshacer_registrar_altitud(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    despues = json.loads(row["despues_json"])
    aid = despues.get("altitud_id")
    r = conn.execute(
        "SELECT es_casa, start_day, end_day, altitud_m FROM altitud_estancia WHERE id = ? AND person_id = ?",
        (aid, row["person_id"])).fetchone()
    return (r is None or bool(r["es_casa"]) != despues["es_casa"] or r["start_day"] != despues["start_day"]
            or r["end_day"] != despues.get("end_day") or r["altitud_m"] != despues["altitud_m"])


def _aplicar_registrar_altitud(conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
    despues = json.loads(row["despues_json"])
    aid = db.crear_altitud_estancia(conn, row["person_id"], despues["es_casa"], despues["start_day"],
                                     despues["altitud_m"], despues["fuente"], end_day=despues.get("end_day"),
                                     viaje_ref=despues.get("viaje_ref"))
    return {"altitud_id": aid}


def _deshacer_registrar_altitud(conn: sqlite3.Connection, row: sqlite3.Row) -> None:
    despues = json.loads(row["despues_json"])
    aid = despues.get("altitud_id")
    if aid is not None:
        db.borrar_altitud_estancia(conn, row["person_id"], aid)


# -- cerrar_periodo (this module calls db.actualizar_periodo directly, update-shaped like
# registrar_medida) -----------------------------------------------------------------------------

def _drift_aplicar_cerrar_periodo(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    despues = json.loads(row["despues_json"])
    actual = conn.execute("SELECT end_day FROM period WHERE id = ? AND person_id = ?",
                          (despues["period_id"], row["person_id"])).fetchone()
    return actual is None or actual["end_day"] is not None


def _drift_deshacer_cerrar_periodo(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    despues = json.loads(row["despues_json"])
    actual = conn.execute("SELECT end_day FROM period WHERE id = ? AND person_id = ?",
                          (despues["period_id"], row["person_id"])).fetchone()
    return actual is None or actual["end_day"] != despues["end_day"]


def _aplicar_cerrar_periodo(conn: sqlite3.Connection, row: sqlite3.Row) -> None:
    despues = json.loads(row["despues_json"])
    db.actualizar_periodo(conn, row["person_id"], despues["period_id"], end_day=despues["end_day"])


def _deshacer_cerrar_periodo(conn: sqlite3.Connection, row: sqlite3.Row) -> None:
    despues = json.loads(row["despues_json"])
    db.actualizar_periodo(conn, row["person_id"], despues["period_id"], end_day=None)


# -- corregir_periodo (this module calls db.actualizar_periodo directly) ------------------------

def _zonas_de(fila: sqlite3.Row) -> list | None:
    """BODY-LESION-ZONA-1: a `period` row's own zonas, parsed from its stored JSON text, so a
    drift check can compare it against the plain list antes_json/despues_json already carries."""
    return json.loads(fila["zonas"]) if fila["zonas"] else None


def _drift_aplicar_corregir_periodo(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    antes = json.loads(row["antes_json"])
    despues = json.loads(row["despues_json"])
    actual = conn.execute("SELECT kind, start_day, end_day, note, zonas FROM period WHERE id = ? AND person_id = ?",
                          (despues["period_id"], row["person_id"])).fetchone()
    return (actual is None or actual["kind"] != antes["kind"] or actual["start_day"] != antes["start_day"]
            or actual["end_day"] != antes["end_day"] or actual["note"] != antes["note"]
            or _zonas_de(actual) != antes.get("zonas"))


def _drift_deshacer_corregir_periodo(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    despues = json.loads(row["despues_json"])
    actual = conn.execute("SELECT kind, start_day, end_day, note, zonas FROM period WHERE id = ? AND person_id = ?",
                          (despues["period_id"], row["person_id"])).fetchone()
    return (actual is None or actual["kind"] != despues["kind"] or actual["start_day"] != despues["start_day"]
            or actual["end_day"] != despues["end_day"] or actual["note"] != despues["note"]
            or _zonas_de(actual) != despues.get("zonas"))


def _aplicar_corregir_periodo(conn: sqlite3.Connection, row: sqlite3.Row) -> None:
    despues = json.loads(row["despues_json"])
    db.actualizar_periodo(conn, row["person_id"], despues["period_id"], kind=despues["kind"],
                          start_day=despues["start_day"], end_day=despues["end_day"], note=despues["note"],
                          zonas=despues.get("zonas"))


def _deshacer_corregir_periodo(conn: sqlite3.Connection, row: sqlite3.Row) -> None:
    antes = json.loads(row["antes_json"])
    despues = json.loads(row["despues_json"])
    db.actualizar_periodo(conn, row["person_id"], despues["period_id"], kind=antes["kind"],
                          start_day=antes["start_day"], end_day=antes["end_day"], note=antes["note"],
                          zonas=antes.get("zonas"))


# -- borrar_periodo (this module calls db.borrar_periodo directly; undo re-inserts through
# db.crear_periodo -- a new row with the same values, not the same id, the same "functionally
# equivalent" restoration borrar_ingesta's own undo uses) -------------------------------------------

def _drift_aplicar_borrar_periodo(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    antes = json.loads(row["antes_json"])
    despues = json.loads(row["despues_json"])
    actual = conn.execute("SELECT kind, start_day, end_day, note, zonas FROM period WHERE id = ? AND person_id = ?",
                          (despues["period_id"], row["person_id"])).fetchone()
    if actual is None:
        return True
    return (actual["kind"] != antes["kind"] or actual["start_day"] != antes["start_day"]
            or actual["end_day"] != antes["end_day"] or actual["note"] != antes["note"]
            or _zonas_de(actual) != antes.get("zonas"))


def _drift_deshacer_borrar_periodo(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    """Drifted if the row is no longer gone -- something else re-created it since apply deleted it."""
    despues = json.loads(row["despues_json"])
    actual = conn.execute("SELECT 1 FROM period WHERE id = ? AND person_id = ?",
                          (despues["period_id"], row["person_id"])).fetchone()
    return actual is not None


def _aplicar_borrar_periodo(conn: sqlite3.Connection, row: sqlite3.Row) -> None:
    despues = json.loads(row["despues_json"])
    db.borrar_periodo(conn, row["person_id"], despues["period_id"])


def _deshacer_borrar_periodo(conn: sqlite3.Connection, row: sqlite3.Row) -> None:
    antes = json.loads(row["antes_json"])
    db.crear_periodo(conn, row["person_id"], antes["kind"], antes["start_day"], antes["end_day"], antes["note"],
                     antes.get("zonas"))


# -- proponer_objetivo_nutriente (BODY-NUTRIENTE-OBJETIVO-1: this module calls
# db.set_nutrient_target/db.borrar_nutrient_target directly, update-shaped like registrar_medida on
# daily_metric -- a target's own primary key (person_id, metric_key, start_day) is the slot being
# set, never a new id) --------------------------------------------------------------------------

def _fila_nutriente(conn: sqlite3.Connection, row: sqlite3.Row, despues: dict) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT kind, amount, sentido FROM nutrient_target WHERE person_id = ? AND metric_key = ? "
        "AND start_day = ?", (row["person_id"], despues["metric_key"], despues["start_day"])).fetchone()


def _drift_aplicar_objetivo_nutriente(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    antes = json.loads(row["antes_json"]) if row["antes_json"] is not None else None
    despues = json.loads(row["despues_json"])
    actual = _fila_nutriente(conn, row, despues)
    actual_tup = (actual["kind"], actual["amount"], actual["sentido"]) if actual is not None else None
    antes_tup = (antes["kind"], antes["amount"], antes["sentido"]) if antes is not None else None
    return actual_tup != antes_tup


def _drift_deshacer_objetivo_nutriente(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    despues = json.loads(row["despues_json"])
    actual = _fila_nutriente(conn, row, despues)
    actual_tup = (actual["kind"], actual["amount"], actual["sentido"]) if actual is not None else None
    return actual_tup != (despues["kind"], despues["amount"], despues["sentido"])


def _aplicar_objetivo_nutriente(conn: sqlite3.Connection, row: sqlite3.Row) -> None:
    despues = json.loads(row["despues_json"])
    with conn:
        db.set_nutrient_target(conn, row["person_id"], despues["metric_key"], despues["start_day"],
                                despues["kind"], despues["amount"], despues["sentido"])


def _deshacer_objetivo_nutriente(conn: sqlite3.Connection, row: sqlite3.Row) -> None:
    antes = json.loads(row["antes_json"]) if row["antes_json"] is not None else None
    despues = json.loads(row["despues_json"])
    with conn:
        if antes is None:
            db.borrar_nutrient_target(conn, row["person_id"], despues["metric_key"], despues["start_day"])
        else:
            db.set_nutrient_target(conn, row["person_id"], despues["metric_key"], despues["start_day"],
                                    antes["kind"], antes["amount"], antes["sentido"])


# -- proponer_plan (BODY-PLAN-PROPUESTAS-1 ruling 1: insert-shaped, like planear_entreno -- this
# module is the one writer of a whole plan, through db.crear_plan_horizonte/a direct multi-table
# delete+status-drop below; the horizon and every part it created are found by querying
# horizonte_goal_id / goal_id, never by trusting a hand-kept list) --------------------------------

def _plan_hijos_ids(conn: sqlite3.Connection, horizonte_goal_id: int) -> list[int]:
    return [r["id"] for r in conn.execute("SELECT id FROM goal WHERE horizonte_goal_id = ?", (horizonte_goal_id,))]


def _plan_habito_ids(conn: sqlite3.Connection, horizonte_goal_id: int) -> list[int]:
    return [r["id"] for r in conn.execute("SELECT id FROM habit WHERE goal_id = ?", (horizonte_goal_id,))]


def _aplicar_proponer_plan(conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
    despues = json.loads(row["despues_json"])
    goal_id = db.crear_plan_horizonte(conn, row["person_id"], despues)
    return {"goal_id": goal_id}


def _drift_deshacer_proponer_plan(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    """Drifted -- REFUSES the undo -- the instant anything was recorded against this plan since
    apply: a correction (every correction, including ampliar_plan's own additions, appends a row,
    so the row COUNT for each child table no longer matches despues_json's own counts), a habit
    check on one of the horizon's own habits, a linked plan session or experiment, or a goal_check
    on the horizon or any of its child goals. A person's later record is never deleted by an undo,
    so this check runs before anything else does."""
    despues = json.loads(row["despues_json"])
    horizonte_goal_id = row["objetivo_id"]
    if conn.execute("SELECT 1 FROM goal WHERE id = ?", (horizonte_goal_id,)).fetchone() is None:
        return True
    hijos = _plan_hijos_ids(conn, horizonte_goal_id)
    if len(hijos) != len(despues.get("metas_finales") or []):
        return True
    habitos = _plan_habito_ids(conn, horizonte_goal_id)
    if len(habitos) != len(despues.get("habitos") or []):
        return True
    for tabla, clave in (("horizonte_fase", "fases"), ("horizonte_regla", "reglas"),
                         ("horizonte_semana", "semanas"), ("horizonte_meta_semanal", "metas_semanales"),
                         ("horizonte_checkpoint", "checkpoints")):
        n = conn.execute(f"SELECT COUNT(*) FROM {tabla} WHERE horizonte_goal_id = ?",
                         (horizonte_goal_id,)).fetchone()[0]
        if n != len(despues.get(clave) or []):
            return True
    if conn.execute("SELECT 1 FROM plan WHERE goal_id = ?", (horizonte_goal_id,)).fetchone() is not None:
        return True
    if conn.execute("SELECT 1 FROM experimento WHERE goal_id = ?", (horizonte_goal_id,)).fetchone() is not None:
        return True
    if habitos:
        placeholders = ",".join("?" * len(habitos))
        if conn.execute(f"SELECT 1 FROM habit_check WHERE habit_id IN ({placeholders})",
                        habitos).fetchone() is not None:
            return True
    ids_goal_check = [horizonte_goal_id] + hijos
    placeholders = ",".join("?" * len(ids_goal_check))
    if conn.execute(f"SELECT 1 FROM goal_check WHERE goal_id IN ({placeholders})",
                    ids_goal_check).fetchone() is not None:
        return True
    return False


def _deshacer_proponer_plan(conn: sqlite3.Connection, row: sqlite3.Row) -> None:
    """The horizon and its child goals follow `_deshacer_meta`'s own precedent (goals.drop, soft);
    the habits it created go `active = 0`; the horizonte_* rows it inserted are deleted outright
    (they carry no status of their own). The drift check above already proved nothing else touched
    any of this, so a plain delete/update by horizonte_goal_id is exactly what this proposal wrote,
    all in one transaction."""
    horizonte_goal_id = row["objetivo_id"]
    hijos = _plan_hijos_ids(conn, horizonte_goal_id)
    habitos = _plan_habito_ids(conn, horizonte_goal_id)
    with conn:
        # horizonte_regla first: its own fase_id FK must be gone before horizonte_fase rows are.
        for tabla in ("horizonte_regla", "horizonte_fase", "horizonte_semana", "horizonte_meta_semanal",
                      "horizonte_checkpoint"):
            conn.execute(f"DELETE FROM {tabla} WHERE horizonte_goal_id = ?", (horizonte_goal_id,))
        if habitos:
            placeholders = ",".join("?" * len(habitos))
            conn.execute(f"UPDATE habit SET active = 0 WHERE id IN ({placeholders})", habitos)
        for hijo_id in hijos:
            conn.execute("UPDATE goal SET status = 'dropped' WHERE id = ?", (hijo_id,))
        conn.execute("UPDATE goal SET status = 'dropped' WHERE id = ?", (horizonte_goal_id,))


# -- corregir_meta_plan (BODY-PLAN-PROPUESTAS-1 ruling 3: this module calls db.corregir_meta_semanal
# directly, append-only like Finanzas' own presupuesto revision -- nothing here ever UPDATEs valor)

def _drift_aplicar_corregir_meta_plan(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    antes = json.loads(row["antes_json"])
    actual = conn.execute("SELECT valor, vigente FROM horizonte_meta_semanal WHERE id = ? AND person_id = ?",
                          (antes["meta_id"], row["person_id"])).fetchone()
    return actual is None or not actual["vigente"] or actual["valor"] != antes["valor"]


def _aplicar_corregir_meta_plan(conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
    despues = json.loads(row["despues_json"])
    nuevo_id = db.corregir_meta_semanal(conn, row["person_id"], despues["meta_id"], despues["valor"],
                                        sentido=despues["sentido"], nota=despues.get("nota"), origen="asistente")
    return {"meta_semanal_id": nuevo_id}


def _drift_deshacer_corregir_meta_plan(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    despues = json.loads(row["despues_json"])
    actual = conn.execute(
        "SELECT valor, vigente FROM horizonte_meta_semanal WHERE id = ? AND person_id = ?",
        (despues.get("meta_semanal_id"), row["person_id"])).fetchone()
    return actual is None or not actual["vigente"] or actual["valor"] != despues["valor"]


def _deshacer_corregir_meta_plan(conn: sqlite3.Connection, row: sqlite3.Row) -> None:
    """Undo is ANOTHER APPEND, never a rewrite: a third row restoring the old valor, replacing the
    correction (reemplaza_id -> the correction's own id) -- the history reads in order and nothing
    already written is ever changed."""
    antes = json.loads(row["antes_json"])
    despues = json.loads(row["despues_json"])
    db.corregir_meta_semanal(conn, row["person_id"], despues["meta_semanal_id"], antes["valor"],
                              sentido=antes["sentido"], nota=antes.get("nota"), origen="asistente")


# -- corregir_fase (BODY-PLAN-FASES-2 ruling 3: update-shaped like corregir_meta_plan, except a
# phase's dates carry no append-only history -- db.actualizar_fase_horizonte is a plain UPDATE.
# `despues["quitar"]` switches apply/undo to db.quitar_fase_horizonte/restaurar_fase_horizonte,
# which detach and re-attach the phase's own rules rather than ever deleting one) ----------------

def _drift_aplicar_corregir_fase(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    antes = json.loads(row["antes_json"])
    actual = conn.execute(
        "SELECT titulo, start_day, end_day, nota FROM horizonte_fase WHERE id = ? AND person_id = ?",
        (antes["fase_id"], row["person_id"])).fetchone()
    return actual is None or (actual["titulo"], actual["start_day"], actual["end_day"], actual["nota"]) != \
        (antes["titulo"], antes["start_day"], antes["end_day"], antes["nota"])


def _aplicar_corregir_fase(conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
    despues = json.loads(row["despues_json"])
    if despues.get("quitar"):
        regla_ids = db.quitar_fase_horizonte(conn, row["person_id"], despues["fase_id"])
        return {"regla_ids": regla_ids}
    db.actualizar_fase_horizonte(conn, row["person_id"], despues["fase_id"], despues["titulo"],
                                  despues["start_day"], despues["end_day"], despues.get("nota"))
    return {}


def _drift_deshacer_corregir_fase(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    despues = json.loads(row["despues_json"])
    if despues.get("quitar"):
        if conn.execute("SELECT 1 FROM horizonte_fase WHERE id = ?", (despues["fase_id"],)).fetchone() is not None:
            return True
        for rid in despues.get("regla_ids") or []:
            fila = conn.execute("SELECT fase_id FROM horizonte_regla WHERE id = ?", (rid,)).fetchone()
            if fila is None or fila["fase_id"] is not None:
                return True
        return False
    actual = conn.execute(
        "SELECT titulo, start_day, end_day, nota FROM horizonte_fase WHERE id = ? AND person_id = ?",
        (despues["fase_id"], row["person_id"])).fetchone()
    return actual is None or (actual["titulo"], actual["start_day"], actual["end_day"], actual["nota"]) != \
        (despues["titulo"], despues["start_day"], despues["end_day"], despues.get("nota"))


def _deshacer_corregir_fase(conn: sqlite3.Connection, row: sqlite3.Row) -> None:
    antes = json.loads(row["antes_json"])
    despues = json.loads(row["despues_json"])
    if despues.get("quitar"):
        db.restaurar_fase_horizonte(conn, row["person_id"], {**antes, "id": antes["fase_id"]},
                                     despues.get("regla_ids") or [])
    else:
        db.actualizar_fase_horizonte(conn, row["person_id"], antes["fase_id"], antes["titulo"],
                                      antes["start_day"], antes["end_day"], antes.get("nota"))


# -- proponer_meta_musculo (BODY-ENTRENO-BLOQUE-MUSCULO-1 ruling 4: insert-shaped like
# proponer_meta -- this module calls db.escribir_meta_musculo directly, which itself supersedes a
# vigente row rather than ever UPDATE-ing series_semana. A fresh key (no row before) is undone by
# a plain delete, the same rule ampliar_plan's own undo follows for a weekly target it just
# inserted; a key that already had a vigente row is undone by ANOTHER append restoring the old
# value, the same rule corregir_meta_plan's own undo follows -- never a rewrite either way) -------

def _aplicar_meta_musculo(conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
    despues = json.loads(row["despues_json"])
    creado = db.escribir_meta_musculo(conn, row["person_id"], despues["goal_id"], despues["region"],
                                       despues["series_semana"], fase_id=despues.get("fase_id"))
    return {"meta_musculo_id": creado["id"], "reemplaza_id": creado["reemplaza_id"],
            "series_semana_anterior": creado["series_semana_anterior"]}


def _drift_deshacer_meta_musculo(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    despues = json.loads(row["despues_json"])
    actual = conn.execute("SELECT vigente FROM horizonte_meta_musculo WHERE id = ? AND person_id = ?",
                          (despues.get("meta_musculo_id"), row["person_id"])).fetchone()
    return actual is None or not actual["vigente"]


def _deshacer_meta_musculo(conn: sqlite3.Connection, row: sqlite3.Row) -> None:
    despues = json.loads(row["despues_json"])
    if despues.get("reemplaza_id") is None:
        db.borrar_meta_musculo(conn, row["person_id"], despues["meta_musculo_id"])
    else:
        db.escribir_meta_musculo(conn, row["person_id"], despues["goal_id"], despues["region"],
                                  despues["series_semana_anterior"], fase_id=despues.get("fase_id"))


# -- proponer_tipo_bloque (BODY-ENTRENO-BLOQUE-TIPO-1 ruling 5: update-shaped like corregir_fase
# -- db.establecer_bloque_tipo is a plain UPDATE, antes_json carries the goal's own bloque_tipo as
# it stood before this proposal, so undo is another plain write, never a rewrite of a history
# this single column never had) ---------------------------------------------------------------

def _drift_aplicar_tipo_bloque(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    antes = json.loads(row["antes_json"])
    actual = conn.execute("SELECT bloque_tipo FROM goal WHERE id = ? AND person_id = ?",
                          (antes["goal_id"], row["person_id"])).fetchone()
    return actual is None or actual["bloque_tipo"] != antes["tipo"]


def _aplicar_tipo_bloque(conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
    despues = json.loads(row["despues_json"])
    db.establecer_bloque_tipo(conn, row["person_id"], despues["goal_id"], despues["tipo"])
    return {}


def _drift_deshacer_tipo_bloque(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    despues = json.loads(row["despues_json"])
    actual = conn.execute("SELECT bloque_tipo FROM goal WHERE id = ? AND person_id = ?",
                          (despues["goal_id"], row["person_id"])).fetchone()
    return actual is None or actual["bloque_tipo"] != despues["tipo"]


def _deshacer_tipo_bloque(conn: sqlite3.Connection, row: sqlite3.Row) -> None:
    antes = json.loads(row["antes_json"])
    db.establecer_bloque_tipo(conn, row["person_id"], antes["goal_id"], antes["tipo"])


# -- ampliar_plan (BODY-PLAN-PROPUESTAS-1 ruling 4: insert-only growth of an existing horizon,
# through db.ampliar_plan_horizonte -- undo deletes EXACTLY the rows that call returned, never a
# row the original plan or a different ampliar_plan call wrote) -----------------------------------

def _aplicar_ampliar_plan(conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
    despues = json.loads(row["despues_json"])
    return db.ampliar_plan_horizonte(conn, row["person_id"], despues["goal_id"], despues)


def _drift_deshacer_ampliar_plan(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    despues = json.loads(row["despues_json"])
    for tabla, clave in (("horizonte_fase", "fase_ids"), ("horizonte_regla", "regla_ids"),
                         ("horizonte_semana", "semana_ids"), ("horizonte_checkpoint", "checkpoint_ids")):
        for rid in despues.get(clave) or []:
            if conn.execute(f"SELECT 1 FROM {tabla} WHERE id = ?", (rid,)).fetchone() is None:
                return True
    # A weekly target this call inserted must still be vigente -- a later correction replacing it
    # is drift, the same rule corregir_meta_plan's own undo follows.
    for rid in despues.get("meta_semanal_ids") or []:
        fila = conn.execute("SELECT vigente FROM horizonte_meta_semanal WHERE id = ?", (rid,)).fetchone()
        if fila is None or not fila["vigente"]:
            return True
    # BODY-ENTRENO-BLOQUE-TIPO-1 ruling 5: "bloque_tipo_anterior" only appears when THIS call
    # also set the goal's own type (db.ampliar_plan_horizonte) -- drift when the goal no longer
    # carries the value this call wrote, the same rule corregir_fase's own undo follows for a
    # plain-UPDATE column.
    if "bloque_tipo_anterior" in despues:
        fila = conn.execute("SELECT bloque_tipo FROM goal WHERE id = ?", (despues["goal_id"],)).fetchone()
        if fila is None or fila["bloque_tipo"] != despues.get("bloque_tipo"):
            return True
    return False


def _deshacer_ampliar_plan(conn: sqlite3.Connection, row: sqlite3.Row) -> None:
    despues = json.loads(row["despues_json"])
    with conn:
        # horizonte_regla first: a regla this call wrote may point at a fase_ids row below.
        for tabla, clave in (("horizonte_regla", "regla_ids"), ("horizonte_fase", "fase_ids"),
                             ("horizonte_semana", "semana_ids"), ("horizonte_meta_semanal", "meta_semanal_ids"),
                             ("horizonte_checkpoint", "checkpoint_ids")):
            ids = despues.get(clave) or []
            if ids:
                placeholders = ",".join("?" * len(ids))
                conn.execute(f"DELETE FROM {tabla} WHERE id IN ({placeholders})", ids)
        if "bloque_tipo_anterior" in despues:
            conn.execute("UPDATE goal SET bloque_tipo = ? WHERE id = ? AND person_id = ?",
                         (despues["bloque_tipo_anterior"], despues["goal_id"], row["person_id"]))


# -- importar_desplazamiento (BODY-DESPLAZAMIENTO-ASISTENTE-1: this module is the one caller of
# desplazamiento_import.importar from the assistant's own side -- the SAME function the device
# route POST /api/desplazamiento calls, one import path, two doors. `antes_json` carries the
# `fuente_importacion` row as it stood before (or None), whether this would truly be a no-op
# (`sin_cambios`, the same shortcut `importar` itself takes on a matching computed_at) and, unless
# it is a no-op, every (day, key) value the file touches as it stood before -- so `deshacer`
# (ruling 3) can restore exactly what was there, or remove the row when there was none, through a
# direct write: `desplazamiento_import.importar` only ever writes forward, with no symmetric
# "undo this exact import" of its own.) -------------------------------------------------------

def _fuente_desplazamiento_actual(conn: sqlite3.Connection, person_id: int) -> dict | None:
    fila = conn.execute(
        "SELECT primer_dia, ultimo_dia, computed_at, dias, importado_at, ultimo_error, ultimo_error_at "
        "FROM fuente_importacion WHERE person_id = ? AND fuente = ?",
        (person_id, desplazamiento_import.FUENTE),
    ).fetchone()
    return dict(fila) if fila is not None else None


def _drift_aplicar_importar_desplazamiento(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    antes = json.loads(row["antes_json"])
    if _fuente_desplazamiento_actual(conn, row["person_id"]) != antes["fuente"]:
        return True
    if not antes["valores"]:
        return False
    dias = sorted({v["day"] for v in antes["valores"]})
    actuales = desplazamiento_import.valores_commute(conn, row["person_id"], dias[0], dias[-1])
    return any(actuales.get((v["day"], v["key"])) != v["value"] for v in antes["valores"])


def _drift_deshacer_importar_desplazamiento(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    antes = json.loads(row["antes_json"])
    despues = json.loads(row["despues_json"])
    actual_fuente = _fuente_desplazamiento_actual(conn, row["person_id"])
    if antes["sin_cambios"]:
        # Apply was a true no-op (importar's own shortcut): still drifted if the row no longer
        # reads exactly as it did before.
        return actual_fuente != antes["fuente"]
    try:
        rows = desplazamiento_import.validar(despues["contenido"])
    except desplazamiento_import.ImportRefused:
        return True
    if actual_fuente is None or actual_fuente["computed_at"] != rows[0]["computed_at"]:
        return True
    dias = sorted(r["day"] for r in rows)
    actuales = desplazamiento_import.valores_commute(conn, row["person_id"], dias[0], dias[-1])
    return any(actuales.get((r["day"], k)) != r[k] for r in rows for k in desplazamiento_import.COUNT_COLUMNS)


def _aplicar_importar_desplazamiento(conn: sqlite3.Connection, row: sqlite3.Row) -> None:
    despues = json.loads(row["despues_json"])
    desplazamiento_import.importar(conn, row["person_id"], despues["contenido"])


def _deshacer_importar_desplazamiento(conn: sqlite3.Connection, row: sqlite3.Row) -> None:
    antes = json.loads(row["antes_json"])
    person_id = row["person_id"]
    with conn:
        for v in antes["valores"]:
            db.set_metric(conn, v["day"], v["key"], v["value"], desplazamiento_import.FUENTE, person_id)
        if antes["fuente"] is None:
            conn.execute("DELETE FROM fuente_importacion WHERE person_id = ? AND fuente = ?",
                         (person_id, desplazamiento_import.FUENTE))
        else:
            f = antes["fuente"]
            conn.execute(
                "INSERT INTO fuente_importacion (person_id, fuente, primer_dia, ultimo_dia, computed_at, "
                "dias, importado_at, ultimo_error, ultimo_error_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(person_id, fuente) DO UPDATE SET primer_dia = excluded.primer_dia, "
                "ultimo_dia = excluded.ultimo_dia, computed_at = excluded.computed_at, dias = excluded.dias, "
                "importado_at = excluded.importado_at, ultimo_error = excluded.ultimo_error, "
                "ultimo_error_at = excluded.ultimo_error_at",
                (person_id, desplazamiento_import.FUENTE, f["primer_dia"], f["ultimo_dia"], f["computed_at"],
                 f["dias"], f["importado_at"], f["ultimo_error"], f["ultimo_error_at"]),
            )


TABLA: dict[str, _Accion] = {
    "proponer_meta": _Accion(_sin_drift, _drift_deshacer_meta, _aplicar_meta, _deshacer_meta),
    "proponer_cambio_meta": _Accion(_drift_aplicar_cambio_meta, _drift_deshacer_meta, _aplicar_cambio_meta,
                                     _deshacer_cambio_meta),
    "proponer_confirmar_turnos": _Accion(_drift_aplicar_confirmar_turnos, _drift_deshacer_confirmar_turnos,
                                          _aplicar_confirmar_turnos, _deshacer_confirmar_turnos),
    "proponer_idioma": _Accion(_drift_aplicar_idioma, _drift_deshacer_idioma, _aplicar_idioma, _deshacer_idioma),
    "planear_entreno": _Accion(_sin_drift, _drift_deshacer_planear_entreno, _aplicar_planear_entreno,
                                _deshacer_planear_entreno),
    "registrar_entreno": _Accion(_drift_aplicar_registrar_entreno, _drift_deshacer_registrar_entreno,
                                  _aplicar_registrar_entreno, _deshacer_registrar_entreno),
    "corregir_entreno": _Accion(_drift_aplicar_corregir_entreno, _drift_deshacer_corregir_entreno,
                                 _aplicar_corregir_entreno, _deshacer_corregir_entreno),
    "registrar_medida": _Accion(_drift_aplicar_registrar_medida, _drift_deshacer_registrar_medida,
                                 _aplicar_registrar_medida, _deshacer_registrar_medida),
    "registrar_dolor": _Accion(_drift_aplicar_registrar_dolor, _drift_deshacer_registrar_dolor,
                                _aplicar_registrar_dolor, _deshacer_registrar_dolor),
    "marcar_habito": _Accion(_drift_aplicar_marcar_habito, _drift_deshacer_marcar_habito, _aplicar_marcar_habito,
                              _deshacer_marcar_habito),
    "proponer_experimento": _Accion(_sin_drift, _drift_deshacer_proponer_experimento,
                                     _aplicar_proponer_experimento, _deshacer_proponer_experimento),
    "marcar_experimento": _Accion(_drift_aplicar_marcar_experimento, _drift_deshacer_marcar_experimento,
                                   _aplicar_marcar_experimento, _deshacer_marcar_experimento),
    "registrar_ingesta": _Accion(_sin_drift, _drift_deshacer_registrar_ingesta, _aplicar_registrar_ingesta,
                                  _deshacer_registrar_ingesta),
    "corregir_ingesta": _Accion(_drift_aplicar_corregir_ingesta, _drift_deshacer_corregir_ingesta,
                                 _aplicar_corregir_ingesta, _deshacer_corregir_ingesta),
    "borrar_ingesta": _Accion(_drift_aplicar_borrar_ingesta, _drift_deshacer_borrar_ingesta,
                               _aplicar_borrar_ingesta, _deshacer_borrar_ingesta),
    "registrar_comida": _Accion(_drift_aplicar_registrar_comida, _drift_deshacer_registrar_comida,
                                 _aplicar_registrar_comida, _deshacer_registrar_comida),
    "corregir_comida": _Accion(_drift_aplicar_corregir_comida, _drift_deshacer_corregir_comida,
                                _aplicar_corregir_comida, _deshacer_corregir_comida),
    "crear_producto": _Accion(_sin_drift, _drift_deshacer_crear_producto,
                               _aplicar_crear_producto, _deshacer_crear_producto),
    "registrar_checkin": _Accion(_sin_drift, _drift_deshacer_registrar_checkin, _aplicar_registrar_checkin,
                                  _deshacer_registrar_checkin),
    "registrar_altitud": _Accion(_sin_drift, _drift_deshacer_registrar_altitud, _aplicar_registrar_altitud,
                                  _deshacer_registrar_altitud),
    "marcar_periodo": _Accion(_sin_drift, _drift_deshacer_marcar_periodo, _aplicar_marcar_periodo,
                               _deshacer_marcar_periodo),
    "cerrar_periodo": _Accion(_drift_aplicar_cerrar_periodo, _drift_deshacer_cerrar_periodo,
                               _aplicar_cerrar_periodo, _deshacer_cerrar_periodo),
    "corregir_periodo": _Accion(_drift_aplicar_corregir_periodo, _drift_deshacer_corregir_periodo,
                                 _aplicar_corregir_periodo, _deshacer_corregir_periodo),
    "borrar_periodo": _Accion(_drift_aplicar_borrar_periodo, _drift_deshacer_borrar_periodo,
                               _aplicar_borrar_periodo, _deshacer_borrar_periodo),
    "descartar_series": _Accion(_drift_aplicar_descartar_series, _drift_deshacer_descartar_series,
                                 _aplicar_descartar_series, _deshacer_descartar_series),
    "separar_sesion": _Accion(_drift_aplicar_separar_sesion, _drift_deshacer_separar_sesion,
                               _aplicar_separar_sesion, _deshacer_separar_sesion),
    "unir_sesiones": _Accion(_drift_aplicar_unir_sesiones, _drift_deshacer_unir_sesiones,
                              _aplicar_unir_sesiones, _deshacer_unir_sesiones),
    "emparejar_tiempos_reloj": _Accion(_drift_aplicar_emparejar_tiempos_reloj,
                                        _drift_deshacer_emparejar_tiempos_reloj,
                                        _aplicar_emparejar_tiempos_reloj, _deshacer_emparejar_tiempos_reloj),
    "proponer_objetivo_nutriente": _Accion(_drift_aplicar_objetivo_nutriente, _drift_deshacer_objetivo_nutriente,
                                            _aplicar_objetivo_nutriente, _deshacer_objetivo_nutriente),
    "proponer_plan": _Accion(_sin_drift, _drift_deshacer_proponer_plan, _aplicar_proponer_plan,
                              _deshacer_proponer_plan),
    "corregir_meta_plan": _Accion(_drift_aplicar_corregir_meta_plan, _drift_deshacer_corregir_meta_plan,
                                   _aplicar_corregir_meta_plan, _deshacer_corregir_meta_plan),
    "proponer_meta_musculo": _Accion(_sin_drift, _drift_deshacer_meta_musculo, _aplicar_meta_musculo,
                                      _deshacer_meta_musculo),
    "proponer_tipo_bloque": _Accion(_drift_aplicar_tipo_bloque, _drift_deshacer_tipo_bloque,
                                     _aplicar_tipo_bloque, _deshacer_tipo_bloque),
    "corregir_fase": _Accion(_drift_aplicar_corregir_fase, _drift_deshacer_corregir_fase,
                              _aplicar_corregir_fase, _deshacer_corregir_fase),
    "ampliar_plan": _Accion(_sin_drift, _drift_deshacer_ampliar_plan, _aplicar_ampliar_plan,
                             _deshacer_ampliar_plan),
    "anotar_sesion": _Accion(_drift_aplicar_anotar_sesion, _drift_deshacer_anotar_sesion,
                              _aplicar_anotar_sesion, _deshacer_anotar_sesion),
    "mover_sesion": _Accion(_drift_aplicar_mover_sesion, _drift_deshacer_mover_sesion,
                             _aplicar_mover_sesion, _deshacer_mover_sesion),
    "cancelar_sesion": _Accion(_drift_aplicar_cancelar_sesion, _drift_deshacer_cancelar_sesion,
                                _aplicar_cancelar_sesion, _deshacer_cancelar_sesion),
    "cambiar_sesion": _Accion(_drift_aplicar_cambiar_sesion, _drift_deshacer_cambiar_sesion,
                               _aplicar_cambiar_sesion, _deshacer_cambiar_sesion),
    "importar_desplazamiento": _Accion(_drift_aplicar_importar_desplazamiento, _drift_deshacer_importar_desplazamiento,
                                        _aplicar_importar_desplazamiento, _deshacer_importar_desplazamiento),
    "proponer_practica": _Accion(_sin_drift, _drift_deshacer_proponer_practica,
                                  _aplicar_proponer_practica, _deshacer_proponer_practica),
    "corregir_despertar": _Accion(_drift_aplicar_corregir_despertar, _drift_deshacer_corregir_despertar,
                                   _aplicar_corregir_despertar, _deshacer_corregir_despertar),
}

SIN_DESHACER = tuple(nombre for nombre, entrada in TABLA.items() if not entrada.tiene_deshacer)


# ORCH-CARLOS-DELEGATES-TIER-1-1 ruling 2: when one of these four is applied, every other
# still-pending proposal of the SAME tool for the SAME day is replaced by it. Reuses the existing
# 'descartada' terminal state rather than widening the `estado` CHECK (a new value there is a
# schema change) -- the replaced row's own despues_json (free-form, only CHECKed for json_valid)
# gains a 'reemplazada' marker so the card (body/rutas/asistente.py) can tell a replacement apart
# from a plain discard.
#
# BODY-CORREGIR-MEDIDA-ENTRENO-1 ruling 1: `registrar_medida` joins this table too, but keyed on
# more than the day -- a day can carry several different self-measured metrics (weight, soreness,
# resting HR) that are each real, never a same-day replacement of EACH OTHER. The value maps each
# replaceable accion to the extra despues_json keys (beyond "day") that must also match, empty for
# the original four (unchanged).
ACCIONES_REEMPLAZABLES = {
    "registrar_entreno": (), "registrar_comida": (), "registrar_ingesta": (), "registrar_checkin": (),
    "registrar_medida": ("metric_key",),
}


def _reemplazar_pendientes_mismo_dia(conn: sqlite3.Connection, person_id: int, accion: str,
                                      despues_aplicada: dict, propuesta_id_aplicada: int, ahora_iso: str,
                                      claves_extra: tuple = ()) -> None:
    day = despues_aplicada["day"]
    pendientes = conn.execute(
        "SELECT id, despues_json FROM propuesta_agente WHERE person_id = ? AND accion = ? "
        "AND estado = 'propuesta' AND id != ?", (person_id, accion, propuesta_id_aplicada),
    ).fetchall()
    for p in pendientes:
        despues = json.loads(p["despues_json"])
        if despues.get("day") != day:
            continue
        if any(despues.get(k) != despues_aplicada.get(k) for k in claves_extra):
            continue
        if _marcar(conn, p["id"], person_id, "propuesta", "descartada", ahora_iso):
            despues["reemplazada"] = True
            with conn:
                conn.execute("UPDATE propuesta_agente SET despues_json = ? WHERE id = ?",
                             (json.dumps(despues, ensure_ascii=False), p["id"]))


def aplicar(conn: sqlite3.Connection, person_id: int, propuesta_id: int, *, origen: str | None = None,
            origen_ref: str | None = None) -> dict:
    """`origen`/`origen_ref` (BODY-DESPENSA-EN-CASA-1 ruling 1b): forwarded ONLY to
    `_aplicar_registrar_comida` -- every other action's own `escribir_aplicacion` keeps its plain
    `(conn, row)` call, unchanged. See that function's own docstring."""
    row = _fila_o_ajena(conn, person_id, propuesta_id)
    if row["estado"] != "propuesta":
        return {"estado": "ya_resuelta"}
    ahora_iso = _iso(_ahora())
    if _vencida(row, ahora_iso):
        if _marcar(conn, propuesta_id, person_id, "propuesta", "expirada", ahora_iso):
            conn.commit()
            # Ruling 4: the honest "it expired, and when" message (body/mcp.py's own
            # aplicar_propuesta) needs the stamp that was already on this row -- never a second
            # lookup after the state has moved on.
            return {"estado": "expirada", "expira_en": row["expira_en"]}
        conn.rollback()
        return {"estado": "ya_resuelta"}
    entrada = TABLA[row["accion"]]
    if entrada.drift_aplicar(conn, row):
        conn.rollback()
        return {"estado": "propuesta_desactualizada"}
    if not _marcar(conn, propuesta_id, person_id, "propuesta", "aplicada", ahora_iso):
        conn.rollback()
        return {"estado": "ya_resuelta"}
    if row["accion"] == "registrar_comida" and (origen is not None or origen_ref is not None):
        creado = _aplicar_registrar_comida(conn, row, origen=origen, origen_ref=origen_ref)
    else:
        creado = entrada.escribir_aplicacion(conn, row)
    if creado is not None:
        if "goal_id" in creado:
            with conn:
                conn.execute("UPDATE propuesta_agente SET objetivo_id = ? WHERE id = ?",
                             (creado["goal_id"], propuesta_id))
        # BODY-PLAN-PROPUESTAS-1: any OTHER key `creado` carries (alongside "goal_id" or on its
        # own) is merged into despues_json -- generalised from an either/or so `_aplicar_meta`
        # can return both a goal_id (recorded as objetivo_id, above) AND the ids of the habits it
        # created (merged here, for `_deshacer_meta` to deactivate). Every existing action returns
        # EITHER "goal_id" alone OR some other key(s) alone, never both, so this is additive: their
        # own behaviour is unchanged.
        resto = {k: v for k, v in creado.items() if k != "goal_id"}
        if resto:
            nuevo_despues = json.loads(row["despues_json"])
            nuevo_despues.update(resto)
            with conn:
                conn.execute("UPDATE propuesta_agente SET despues_json = ? WHERE id = ?",
                             (json.dumps(nuevo_despues, ensure_ascii=False), propuesta_id))
    if row["accion"] in ACCIONES_REEMPLAZABLES:
        _reemplazar_pendientes_mismo_dia(conn, person_id, row["accion"], json.loads(row["despues_json"]),
                                          propuesta_id, ahora_iso, ACCIONES_REEMPLAZABLES[row["accion"]])
    return {"estado": "aplicada"}


def descartar(conn: sqlite3.Connection, person_id: int, propuesta_id: int) -> dict:
    row = _fila_o_ajena(conn, person_id, propuesta_id)
    if row["estado"] != "propuesta":
        return {"estado": "ya_resuelta"}
    ahora_iso = _iso(_ahora())
    if _vencida(row, ahora_iso):
        if _marcar(conn, propuesta_id, person_id, "propuesta", "expirada", ahora_iso):
            conn.commit()
            return {"estado": "expirada"}
        conn.rollback()
        return {"estado": "ya_resuelta"}
    if _marcar(conn, propuesta_id, person_id, "propuesta", "descartada", ahora_iso):
        conn.commit()
        return {"estado": "descartada"}
    conn.rollback()
    return {"estado": "ya_resuelta"}


def deshacer(conn: sqlite3.Connection, person_id: int, propuesta_id: int) -> dict:
    row = _fila_o_ajena(conn, person_id, propuesta_id)
    entrada = TABLA[row["accion"]]
    if not entrada.tiene_deshacer:
        return {"estado": "sin_deshacer"}
    if row["estado"] != "aplicada":
        return {"estado": "ya_resuelta"}
    if entrada.drift_deshacer(conn, row):
        return {"estado": "propuesta_desactualizada"}
    ahora_iso = _iso(_ahora())
    if not _marcar(conn, propuesta_id, person_id, "aplicada", "deshecha", ahora_iso):
        conn.rollback()
        return {"estado": "ya_resuelta"}
    # BODY-DESHACER-DERIVADOS-1 ruling 2: the mark above and the undo writer below are ONE
    # transaction, explicitly -- a raise from escribir_deshacer rolls the mark back too, so the
    # proposal stays 'aplicada' rather than reading 'deshecha' with only part of its effect undone.
    try:
        resultado_deshacer = entrada.escribir_deshacer(conn, row)
    except Exception:
        conn.rollback()
        raise
    # BODY-DESPENSA-EN-CASA-1 ruling 3: only `_deshacer_registrar_comida` ever returns a value here
    # (an outbox origen_id when the meal just removed had a cut already live at Hogar) -- every
    # other action's own `escribir_deshacer` returns None, so this key is simply absent for them.
    if resultado_deshacer is not None:
        return {"estado": "deshecha", "despensa_origen_id": resultado_deshacer}
    return {"estado": "deshecha"}


def editar_antes_de_aplicar(conn: sqlite3.Connection, person_id: int, propuesta_id: int, despues: dict) -> None:
    """BODY-ETIQUETA-FOTO-1 ruling 6: the picker's own confirm card for a label read is editable --
    this overwrites a still-pending proposal's own despues_json with what the person confirmed,
    right before the SAME `aplicar` above applies it, so what gets written is never silently the
    model's own first guess. Refused (PropuestaAjena, the same "not reachable" shape `aplicar`/
    `descartar`/`deshacer` already raise) once the proposal has left 'propuesta' -- a stale or
    already-resolved id can never be rewritten."""
    row = _fila_o_ajena(conn, person_id, propuesta_id)
    if row["estado"] != "propuesta":
        raise PropuestaAjena()
    with conn:
        conn.execute("UPDATE propuesta_agente SET despues_json = ? WHERE id = ?",
                     (json.dumps(despues, ensure_ascii=False), propuesta_id))


def estado_conversacion(conn: sqlite3.Connection, person_id: int, conversacion_id: int) -> list[dict]:
    """(id, accion, estado) for every proposal of this conversation -- what the system prompt's
    status block (agent-capabilities-v1 section 3) tells the model, authoritative over its own
    earlier turns."""
    rows = conn.execute(
        "SELECT id, accion, estado FROM propuesta_agente WHERE person_id = ? AND conversacion_id = ? ORDER BY id",
        (person_id, conversacion_id),
    ).fetchall()
    return [dict(r) for r in rows]


def listar(conn: sqlite3.Connection, person_id: int, conversacion_id: int) -> list[dict]:
    """Every proposal of this conversation, full rows -- for redrawing cards after a page change."""
    rows = conn.execute(
        "SELECT * FROM propuesta_agente WHERE person_id = ? AND conversacion_id = ? ORDER BY id",
        (person_id, conversacion_id),
    ).fetchall()
    return [_row_a_dict(r) for r in rows]
