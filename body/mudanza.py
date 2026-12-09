"""Move one person's Body data from a PC database into the database this process's own config
points at (BODY-MUDANZA-HERRAMIENTA-1, following BODY-MUDANZA-SERVIDOR-1-INV's recommendation).

    python -m body.mudanza importar --origen <pc.sqlite> --cuenta-sub <sub>             # dry run
    python -m body.mudanza importar --origen <pc.sqlite> --cuenta-sub <sub> --apply      # writes

The source file is opened READ-ONLY, the same way `body.backup snapshot` opens its source
(`backup.open_readonly`), and is never written to -- it is COPIED to a temporary file and that
copy, never the upload, is brought to today's schema before any row is read (BODY-MUDANZA-
ORIGEN-ANTIGUO-1, ruling 1: any person's PC can be behind the host's code). The destination is
whatever `db.connect()` resolves to (the host's own database, when this runs on the host). The
destination person is found by Cuenta `sub`; if none exists yet it is created exactly as a first
Cuenta sign-in would create it, through `cuenta.resolve_person` -- never by a hand-written INSERT
that could drift from that path (ruling 1 of BODY-MUDANZA-HERRAMIENTA-1).

Never prints a value from any row -- table names and counts only (ORCH-CARLOS-DELEGATES-TIER-1-1,
this slice's own privacy rule).
"""
from __future__ import annotations

import argparse
import contextlib
import os
import sqlite3
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import backup, config, cuenta, db, errores

_MISSING = object()


@dataclass(frozen=True)
class TableSpec:
    name: str
    scope: str = "person"          # "person" (own person_id column) or "parent" (via another table's row)
    parent_fk: str | None = None   # column naming the parent, when scope == "parent"
    parent_table: str | None = None
    match_cols: tuple[str, ...] | None = None   # None => no natural key, matched by full row content
    fk_remap: tuple[str, ...] = ()              # columns that hold another migrated table's old id
    fk_table: dict[str, str] = field(default_factory=dict)   # column -> the table it references
    person_ref_cols: tuple[str, ...] = ()       # columns holding a RAW person id (not goal/habit/etc.)
    other_person_filter: Callable[[dict], bool] | None = None
    id_exported: bool = False      # True when another table's fk_remap points at this one
    own_id_from: str | None = None  # checkin_nota: its own id IS checkin's id, not autoincrement
    self_ref_cols: tuple[str, ...] = ()  # columns holding an id of THIS SAME table (goal.horizonte_goal_id,
    # horizonte_meta_semanal.reemplaza_id): excluded from matching, inserted NULL, then resolved in a
    # second pass from the table's own id map once every row is migrated.
    # BODY-COMIDA-PRODUCTO-1-D: `producto` only. The generic scope="person"/"parent" shape has no
    # way to say "my own rows, plus a parent-less row one of my children points at" -- a household
    # pantry mirror (person_id NULL) that this person's own comida_producto lines name must still
    # move, so no meal line loses its product, even though the mirror itself is not this person's
    # row (BODY-COMIDA-PRODUCTO-2-DESPENSA rebuilds the mirror from Hogar directly). Rather than
    # widen the dataclass's own scope vocabulary for one table, this one extra query is bolted on:
    # called with (source_conn, source_person_id), returns the extra rows to migrate alongside the
    # normal scope="person" selection.
    extra_rows_fn: Callable[[sqlite3.Connection, int], list] | None = None


def _hogar_filter(row: dict) -> bool:
    return row.get("hogar_id") is not None


def _producto_rows_alcanzados_por_comida(conn: sqlite3.Connection, person_id: int) -> list[sqlite3.Row]:
    """BODY-COMIDA-PRODUCTO-1-D: every household pantry mirror row (`person_id IS NULL`) that one
    of this person's OWN `comida_producto` lines names. Hogar is that row's real source and
    BODY-COMIDA-PRODUCTO-2-DESPENSA rebuilds it there -- this is not "the mirror moves with the
    person", only "a meal that already names it does not lose its product when the person moves"."""
    return conn.execute(
        "SELECT DISTINCT pr.* FROM producto pr "
        "JOIN comida_producto cp ON cp.producto_id = pr.id "
        "JOIN comida c ON c.id = cp.comida_id "
        "WHERE c.person_id = ? AND pr.person_id IS NULL",
        (person_id,),
    ).fetchall()


# Catalogs, sessions, tokens and devices -- never copied (ruling 2). hogar_miembro is this
# person's OWN row, but it is a mirror Cuenta re-derives at every sign-in (body/household.py's
# sincronizar_desde_claim); copying today's snapshot would just go stale, so it is left for the
# next sign-in to rebuild, like a session is left for the next sign-in to create.
SKIPPED_TABLES = {
    "metric_def": "catalog",
    "period_kind": "catalog",
    "bloque_tipo": "catalog",
    "plan_cancelacion_motivo": "catalog",
    "precio_modelo": "catalog",
    "sesion": "session",
    "inicio_sesion": "session",
    "logout_jti": "session",
    "dispositivo": "device",
    "garmin_cuenta": "token (the host pulls Garmin itself, BODY-GARMIN-HOST-1 -- no token moves)",
    "despensa_llave": "key (encrypted under the source host's BODY_TOKEN_KEY; never moved -- the person pastes it again)",
    "hogar_miembro": "re-derived from Cuenta at the next sign-in, never hand-copied",
    # BODY-COMIDA-COMPARTIDA-1: a shared-meal link names another household member, who this
    # single-person source install never has a row for -- the same choice as figura_compartida and
    # hogar_miembro, never hand-copied. No nutrition is lost: an already-applied portion's own
    # comida/ingesta rows are this person's own data and migrate normally through the comida table.
    "comida_compartida": "names another household member as cook or eater, never hand-copied",
    "comida_compartida_porcion": "the shared-meal link's own per-eater row, never hand-copied",
    "consentimiento_comida_compartida": "re-settable in Settings after the move, never hand-copied",
    # BODY-TENDENCIAS-RACHA-GRAFICO-1: the person's own pick of which habit the strength-session
    # study compares against -- re-settable from Tendencias after the move, never hand-copied
    # (the same choice as consentimiento_comida_compartida above; its habit_id would need the same
    # id remap habit itself gets, for one setting that costs nothing to re-pick).
    "racha_piso": "re-settable from Tendencias after the move, never hand-copied",
    # BODY-HISTORIA-VIDA-LUGARES-1 ruling 4: both re-fetched from Lugares on the destination's own
    # next pull (at most once per person per calendar day) -- never hand-copied, the same choice
    # racha_piso just above makes for a setting that costs nothing to re-derive.
    "viaje_lugares": "re-fetched from Lugares, never hand-copied",
    "lugares_sync": "re-fetched from Lugares, never hand-copied",
    # BODY-DESPENSA-ENVIO-1 ruling 1: an outbox of proposals already sent to the SOURCE host's own
    # Hogar -- never moved; the destination's own next meal save builds its own fresh rows.
    "comida_despensa_envio": "outbox of proposals to the source host's Hogar; never moved",
    # BODY-DESPENSA-TUMBA-1: a pending DELETE owed to the SOURCE host's own Hogar -- never moved,
    # same treatment as comida_despensa_envio just above (a cut live at the destination's own Hogar,
    # if any, is a different household's problem to discover on its own next sync, not this one's).
    "despensa_tumba": "pending DELETEs to the source host's Hogar; never moved",
}
# BODY-DESPENSA-LECTOR-1: despensa_llave's own two new columns (completa_en, reintentar_despues_de)
# move with the rest of the row -- or rather don't, since despensa_llave is already SKIPPED above
# ("never moved -- the person pastes it again"). The despensa `producto` rows themselves are never
# swept into this registry's own `producto` TableSpec either (its scope="person" query selects
# person_id = ?, which a household row's NULL person_id never matches) -- they are Hogar's own
# cache, re-read there on the destination's own next sync.

# The person-scoped tables, in FK-safe order: every table a row above depends on appears earlier.
REGISTRY: tuple[TableSpec, ...] = (
    TableSpec("goal", match_cols=None, id_exported=True, other_person_filter=_hogar_filter,
              self_ref_cols=("horizonte_goal_id",)),
    # BODY-HISTORIA-VIDA-2 ruling 4: moved ahead of `habit` below (was last in this REGISTRY,
    # BODY-HISTORIA-VIDA-1 ruling 8) -- habit.practica_id now remaps through fk_remap, which needs
    # practica's own id map already built, so practica must be processed (and id_exported) before
    # any table whose fk_remap points at it.
    TableSpec("practica", match_cols=None, id_exported=True),
    TableSpec("habit", scope="parent", parent_fk="goal_id", parent_table="goal",
              match_cols=None, fk_remap=("goal_id", "practica_id"),
              fk_table={"goal_id": "goal", "practica_id": "practica"},
              person_ref_cols=("assignee_person_id",), id_exported=True),
    TableSpec("habit_check", match_cols=("habit_id", "person_id", "day"),
              fk_remap=("habit_id",), fk_table={"habit_id": "habit"}),
    TableSpec("goal_check", match_cols=("goal_id", "person_id", "week_start"),
              fk_remap=("goal_id",), fk_table={"goal_id": "goal"}),
    TableSpec("goal_enlace", scope="parent", parent_fk="goal_id", parent_table="goal",
              match_cols=("goal_id", "app"), fk_remap=("goal_id",), fk_table={"goal_id": "goal"}),
    # BODY-ENTRENO-EN-VIVO-1 ruling 1: id_exported=True (new) so activity's own plan_id below can
    # remap to this person's own plan row at the destination, the same precedent practica's own
    # id_exported above follows -- plan must be processed (and id_exported) before activity.
    TableSpec("plan", match_cols=None, fk_remap=("goal_id",), fk_table={"goal_id": "goal"},
              other_person_filter=_hogar_filter, id_exported=True),
    TableSpec("conversacion_agente", match_cols=None, id_exported=True),
    TableSpec("mensaje_agente", match_cols=None, fk_remap=("conversacion_id",),
              fk_table={"conversacion_id": "conversacion_agente"}),
    # BODY-HOGAR-REGISTRAR-IDEMPOTENTE-1 ruling 3: id_exported=True (new) so escritura_externa
    # below can remap its own propuesta_id -- nothing referenced propuesta_agente's own id before
    # this slice, so this id map was never built until now.
    TableSpec("propuesta_agente", match_cols=None, fk_remap=("conversacion_id", "objetivo_id"),
              fk_table={"conversacion_id": "conversacion_agente", "objetivo_id": "goal"},
              id_exported=True),
    # BODY-HOGAR-REGISTRAR-IDEMPOTENTE-1 ruling 3: matched by its own natural key (no autoincrement
    # id of its own -- its primary key IS person_id, origen, ref), propuesta_id remapped like any
    # other table's own FK -- after propuesta_agente above, whose id map it depends on.
    TableSpec("escritura_externa", match_cols=("person_id", "origen", "ref"), fk_remap=("propuesta_id",),
              fk_table={"propuesta_id": "propuesta_agente"}),
    TableSpec("uso_agente", match_cols=None),
    TableSpec("uso_herramienta_externa", match_cols=None),
    TableSpec("daily_metric", match_cols=("person_id", "day", "metric_key")),
    TableSpec("sleep_session", match_cols=("person_id", "day")),
    # BODY-DESPERTAR-REAL-4 ruling 1, widened by BODY-DESPERTAR-REAL-6A-R2 ruling 1: the person's
    # own correction to one night, by kind -- a morning can hold both a 'sueno' and a 'levantado'
    # row (UNIQUE(person_id, day, tipo)), so `tipo` joins the natural key alongside sleep_session's
    # own (person_id, day) shape above.
    TableSpec("despertar_correccion", match_cols=("person_id", "day", "tipo")),
    # BODY-SUENO-LLEGADA-1.W ruling 2: one row per (person_id, day), the table's own PRIMARY KEY --
    # no `tipo` to widen the key with, unlike despertar_correccion above.
    TableSpec("llegada_sueno", match_cols=("person_id", "day")),
    TableSpec("raw_payload", match_cols=("person_id", "day", "kind", "source")),
    # BODY-ENTRENO-EN-VIVO-1 ruling 1: plan_id (new, nullable -- most rows carry none) remaps
    # through fk_remap like any other FK, after `plan` above, whose id map it depends on.
    TableSpec("activity", match_cols=("person_id", "source", "source_id"),
              fk_remap=("plan_id",), fk_table={"plan_id": "plan"}),
    TableSpec("workout_set",
              match_cols=("person_id", "activity_source", "activity_source_id", "set_order")),
    TableSpec("activity_detail",
              match_cols=("person_id", "activity_source", "activity_source_id", "kind")),
    # BODY-PLAN-FASES-5: matched like workout_set/activity_detail above, by the UNIQUE key the
    # table's own CHECK already enforces -- sets_source/sets_source_id name an activity by value,
    # never by a surrogate id, so no fk_remap.
    TableSpec("entreno_dolor",
              match_cols=("person_id", "sets_source", "sets_source_id", "ejercicio")),
    # BODY-PARTIDO-2 (ORCH-CARLOS-DELEGATES-TIER-1-1 ruling 6): set_pregunta is matched by its own
    # natural key (person_id, tipo, nombre_norm) -- id_exported=True so set_pregunta_item below can
    # remap its own set_pregunta_id. set_pregunta_item carries no person_id of its own (reached
    # through set_pregunta_id, like habit via goal_id above), matched by (set_pregunta_id, clave).
    # set_pregunta_respuesta is value-keyed like entreno_dolor above, no fk_remap -- its own join
    # key is the stable `pregunta_clave`, never a surrogate id.
    TableSpec("set_pregunta", match_cols=("person_id", "tipo", "nombre_norm"), id_exported=True),
    TableSpec("set_pregunta_item", scope="parent", parent_fk="set_pregunta_id", parent_table="set_pregunta",
              match_cols=("set_pregunta_id", "clave"), fk_remap=("set_pregunta_id",),
              fk_table={"set_pregunta_id": "set_pregunta"}),
    TableSpec("set_pregunta_respuesta",
              match_cols=("person_id", "sets_source", "sets_source_id", "pregunta_clave")),
    TableSpec("shift_batch", match_cols=("person_id", "file_name", "received", "extracted_at"),
              id_exported=True),
    TableSpec("shift_batch_item", scope="parent", parent_fk="batch_id", parent_table="shift_batch",
              match_cols=("batch_id", "day", "start_local"), fk_remap=("batch_id",),
              fk_table={"batch_id": "shift_batch"}),
    TableSpec("shift", match_cols=("person_id", "day", "start_local"),
              fk_remap=("batch_id",), fk_table={"batch_id": "shift_batch"}),
    TableSpec("shift_pattern", match_cols=("person_id",)),
    TableSpec("ajuste_agente", match_cols=("person_id",)),
    # BODY-HOGAR-ESCRIBE-1-W ruling 2/6: a person's own meal-moment windows -- matched by its own
    # natural key (person_id, clave), the same shape as ajuste_agente's single-column one above.
    TableSpec("momento_comida", match_cols=("person_id", "clave")),
    TableSpec("tope_agente", match_cols=("person_id",)),
    TableSpec("consentimiento", match_cols=("person_id", "version")),
    TableSpec("moment", match_cols=None, id_exported=True),
    TableSpec("experimento", match_cols=None, fk_remap=("habito_id", "goal_id"),
              fk_table={"habito_id": "habit", "goal_id": "goal"}, id_exported=True),
    # BODY-PLAN-ESQUEMA-1-R (ORCH-CARLOS-DELEGATES-TIER-1-1): the plan's own parts move with the
    # person, like goal itself -- a half-built shape (SKIPPED_TABLES) would silently lose a plan
    # the day the plan screens ship. Each child's horizonte_goal_id follows goal's own
    # other_person_filter through fk_remap -- a horizon goal filtered out as another person's
    # leaves its children "missing", counted as other_person, same as any other fk_remap.
    # BODY-PLAN-FASES-2 ruling 1: a plan's own phases move with it like its other child tables
    # above -- id_exported=True (new) so horizonte_regla's own fase_id, right below, can remap
    # through it; processed BEFORE horizonte_regla for the same FK-safe-order reason practica is
    # processed before habit above.
    TableSpec("horizonte_fase", match_cols=None, fk_remap=("horizonte_goal_id",),
              fk_table={"horizonte_goal_id": "goal"}, id_exported=True),
    # BODY-PLAN-FASES-2 ruling 2: fase_id widens this table's own fk_remap -- nullable (a rule with
    # no phase), so NULL stays NULL the same way habit.practica_id's own nullable remap above does.
    TableSpec("horizonte_regla", match_cols=None, fk_remap=("horizonte_goal_id", "fase_id"),
              fk_table={"horizonte_goal_id": "goal", "fase_id": "horizonte_fase"}),
    TableSpec("horizonte_semana", match_cols=("horizonte_goal_id", "week_start"),
              fk_remap=("horizonte_goal_id",), fk_table={"horizonte_goal_id": "goal"}),
    TableSpec("horizonte_meta_semanal", match_cols=None, fk_remap=("horizonte_goal_id",),
              fk_table={"horizonte_goal_id": "goal"}, self_ref_cols=("reemplaza_id",)),
    TableSpec("horizonte_checkpoint", match_cols=None, fk_remap=("horizonte_goal_id",),
              fk_table={"horizonte_goal_id": "goal"}),
    # BODY-ENTRENO-BLOQUE-MUSCULO-1 ruling 1: a plan's own per-muscle targets, like horizonte_regla's
    # fase_id widening above -- fase_id is nullable (a block-wide target has none), remapped through
    # horizonte_fase like horizonte_regla's own. Processed after horizonte_fase for the same FK-safe-
    # order reason.
    TableSpec("horizonte_meta_musculo", match_cols=None, fk_remap=("horizonte_goal_id", "fase_id"),
              fk_table={"horizonte_goal_id": "goal", "fase_id": "horizonte_fase"}),
    TableSpec("experimento_registro", match_cols=("experimento_id", "day"),
              fk_remap=("experimento_id", "momento_id"),
              fk_table={"experimento_id": "experimento", "momento_id": "moment"}),
    TableSpec("comida", match_cols=None, id_exported=True),
    TableSpec("ingesta", match_cols=None, fk_remap=("comida_id",), fk_table={"comida_id": "comida"}),
    # BODY-COMIDA-PRODUCTO-1-D: a person's own products and the product lines of their meals are
    # their own data -- placed after comida/ingesta (their id maps are not needed, but comida's own
    # id map IS, for comida_producto's own fk_remap below) so producto's own id map exists before
    # comida_producto needs to remap through it.
    # `producto` CORRECTED ownership (ORCH-CARLOS-DELEGATES-TIER-1-1): exactly one of person_id/
    # hogar_id is set. scope="person" selects every row with THIS person's own person_id (a manual
    # product), the normal per-person set -- a household pantry mirror (person_id NULL) is never
    # swept in by that query alone, the same way goal/plan's own hogar-shared rows are never swept
    # in by other_person_filter=_hogar_filter (ruling 5's "visibility only" choice), except here the
    # exclusion is structural (the WHERE clause itself) rather than a post-hoc filter. extra_rows_fn
    # then adds back in exactly the mirror rows this person's own meals reach, so no meal line loses
    # its product -- never a blanket migration of someone else's whole pantry.
    TableSpec("producto", match_cols=None, id_exported=True,
              extra_rows_fn=_producto_rows_alcanzados_por_comida),
    TableSpec("producto_nutricion", scope="parent", parent_fk="producto_id", parent_table="producto",
              match_cols=("producto_id", "metric_key"), fk_remap=("producto_id",),
              fk_table={"producto_id": "producto"}),
    # A household mirror product's own nutrition rows are not reached here (parent_source_ids
    # ["producto"] below only covers this person's own manual products) -- BODY-COMIDA-PRODUCTO-2-
    # DESPENSA rebuilds the mirror, and its nutrition, from Hogar directly, so this is not a gap.
    TableSpec("comida_producto", scope="parent", parent_fk="comida_id", parent_table="comida",
              match_cols=None, fk_remap=("comida_id", "producto_id"),
              fk_table={"comida_id": "comida", "producto_id": "producto"}),
    TableSpec("period", match_cols=None),
    TableSpec("nutrient_target", match_cols=("person_id", "metric_key", "start_day")),
    TableSpec("fuente_importacion", match_cols=("person_id", "fuente")),
    TableSpec("recuperacion_actividad",
              match_cols=("person_id", "activity_source", "activity_source_id", "modelo_version")),
    TableSpec("turno_fc", match_cols=("person_id", "day", "modelo_version")),
    # BODY-MINUTO-ANALISIS-6-ALTITUD (ORCH-CARLOS-DELEGATES-TIER-1-1): one row per home/stay
    # stretch -- an altitude and dates only, matched by its own natural key (person_id, es_casa,
    # start_day) since home rows never share a start_day with each other, nor do stay rows.
    TableSpec("altitud_estancia", match_cols=("person_id", "es_casa", "start_day")),
    TableSpec("checkin", match_cols=None, id_exported=True),
    TableSpec("checkin_nota", match_cols=("id",), own_id_from="checkin"),
    # Explicitly shared with a household (BODY-HOGAR-COMPARTIR-1) -- every row names another
    # person's visibility, so every row is counted as "other person" (ruling 5), never copied.
    TableSpec("figura_compartida", match_cols=None, other_person_filter=lambda row: True),
)

REGISTRY_BY_NAME = {spec.name: spec for spec in REGISTRY}

# habit, goal_enlace, shift_batch_item, set_pregunta_item, producto_nutricion and comida_producto
# carry no literal `person_id` column (the same exception body/privacidad.py's own person_tables()
# documents) -- they are still in REGISTRY, scoped through their parent instead.
_NO_PERSON_ID_COLUMN = {"habit", "goal_enlace", "shift_batch_item", "set_pregunta_item",
                        "producto_nutricion", "comida_producto"}


@dataclass
class TableCounts:
    rows_source: int = 0
    already_present: int = 0
    other_person: int = 0
    insert: int = 0
    update: int = 0
    skip: int = 0
    self_ref_unresolved: int = 0


@dataclass
class TableReport:
    name: str
    skipped_table: bool = False
    reason: str | None = None
    counts: TableCounts | None = None
    # Set only on the synthetic "origen" report `importar` inserts first (BODY-MUDANZA-ORIGEN-
    # ANTIGUO-1, ruling 2): the number of tables the source copy's own schema migration added.
    # skipped_table is also True on this entry, so code that only checks skipped_table to decide
    # "not a real per-table count" (the existing no-op-second-run census) still skips it correctly.
    origen_tablas_nuevas: int | None = None


def _where(cols: tuple[str, ...], row: dict) -> tuple[str, list]:
    clauses, vals = [], []
    for c in cols:
        v = row.get(c)
        if v is None:
            clauses.append(f'"{c}" IS NULL')
        else:
            clauses.append(f'"{c}" = ?')
            vals.append(v)
    return " AND ".join(clauses), vals


def _match_cols_for(spec: TableSpec, row: dict) -> tuple[str, ...]:
    if spec.own_id_from:
        return ("id",)
    if spec.match_cols is not None:
        return spec.match_cols
    return tuple(c for c in row if c != "id" and c not in spec.self_ref_cols)


def _find_existing(dest_conn: sqlite3.Connection, spec: TableSpec, row: dict) -> sqlite3.Row | None:
    cols = _match_cols_for(spec, row)
    where, vals = _where(cols, row)
    return dest_conn.execute(f'SELECT * FROM "{spec.name}" WHERE {where}', vals).fetchone()


def _needs_update(spec: TableSpec, existing: sqlite3.Row, row: dict) -> bool:
    if spec.own_id_from or spec.match_cols is None:
        return False
    other_cols = [c for c in row if c not in spec.match_cols and c != "id" and c not in spec.self_ref_cols]
    return any(existing[c] != row.get(c) for c in other_cols)


def _do_insert(cur: sqlite3.Cursor, spec: TableSpec, row: dict) -> int | None:
    cols = [c for c in row if c != "id" or spec.own_id_from]
    placeholders = ", ".join("?" for _ in cols)
    names = ", ".join(f'"{c}"' for c in cols)
    cur.execute(f'INSERT INTO "{spec.name}" ({names}) VALUES ({placeholders})', [row[c] for c in cols])
    if spec.own_id_from:
        return row["id"]
    return cur.lastrowid if "id" in row else None


def _do_update(cur: sqlite3.Cursor, spec: TableSpec, existing: sqlite3.Row, row: dict) -> None:
    key_cols = spec.match_cols
    set_cols = [c for c in row if c not in key_cols and c != "id"]
    if not set_cols:
        return
    assignments = ", ".join(f'"{c}" = ?' for c in set_cols)
    where, key_vals = _where(key_cols, {c: existing[c] for c in key_cols})
    cur.execute(f'UPDATE "{spec.name}" SET {assignments} WHERE {where}',
                [row[c] for c in set_cols] + key_vals)


def _remap_row(row: sqlite3.Row, spec: TableSpec, id_maps: dict, source_person_id: int,
                dest_person_id: int) -> tuple[str, dict]:
    """Returns ("ok"|"pending"|"missing", row). "missing" means a parent this row depends on was
    never migrated (filtered as another person, or genuinely absent) -- caller counts it as
    other-person. "pending" means the parent WILL be migrated in this same run but, in a dry run,
    was not actually inserted, so this row cannot be matched against the destination yet and is
    simply counted as an insert."""
    out = dict(row)
    # BODY-COMIDA-PRODUCTO-1-D: `producto`'s own hogar-mirror rows (person_id already NULL) are
    # never force-set to dest_person_id -- every OTHER scope="person" table's person_id is NOT NULL
    # by schema, so this guard changes nothing for them.
    if spec.scope == "person" and "person_id" in out and out["person_id"] is not None:
        out["person_id"] = dest_person_id
    for col in spec.self_ref_cols:
        out[col] = None
    pending = False
    for col in spec.fk_remap:
        orig = out.get(col)
        if orig is None:
            continue
        table = spec.fk_table[col]
        table_map = id_maps.get(table, {})
        if orig not in table_map:
            return "missing", out
        mapped = table_map[orig]
        if mapped is None:
            pending = True
            out[col] = None
        else:
            out[col] = mapped
    for col in spec.person_ref_cols:
        orig = out.get(col)
        if orig is None:
            continue
        if orig == source_person_id:
            out[col] = dest_person_id
        else:
            return "missing", out
    return ("pending" if pending else "ok"), out


def _source_rows(source_conn: sqlite3.Connection, spec: TableSpec, source_person_id: int,
                  parent_source_ids: dict) -> list[sqlite3.Row]:
    order = " ORDER BY id" if _has_id_column(source_conn, spec.name) else ""
    if spec.scope == "person":
        rows = source_conn.execute(
            f'SELECT * FROM "{spec.name}" WHERE person_id = ?{order}', (source_person_id,)
        ).fetchall()
        if spec.extra_rows_fn is not None:
            extra = spec.extra_rows_fn(source_conn, source_person_id)
            seen = {r["id"] for r in rows}
            rows = rows + [r for r in extra if r["id"] not in seen]
        return rows
    ids = parent_source_ids.get(spec.parent_table, set())
    if not ids:
        return []
    placeholders = ", ".join("?" * len(ids))
    return source_conn.execute(
        f'SELECT * FROM "{spec.name}" WHERE {spec.parent_fk} IN ({placeholders}){order}', tuple(ids)
    ).fetchall()


def _has_id_column(conn: sqlite3.Connection, table_name: str) -> bool:
    return any(r[1] == "id" for r in conn.execute(f'PRAGMA table_info("{table_name}")'))


def _dest_already_present(dest_conn: sqlite3.Connection, spec: TableSpec, dest_person_id: int,
                           dest_parent_ids: dict) -> int:
    if spec.scope == "person":
        return dest_conn.execute(
            f'SELECT COUNT(*) FROM "{spec.name}" WHERE person_id = ?', (dest_person_id,)
        ).fetchone()[0]
    ids = dest_parent_ids.get(spec.parent_table, set())
    if not ids:
        return 0
    placeholders = ", ".join("?" * len(ids))
    return dest_conn.execute(
        f'SELECT COUNT(*) FROM "{spec.name}" WHERE {spec.parent_fk} IN ({placeholders})', tuple(ids)
    ).fetchone()[0]


def _build_parent_ids(conn: sqlite3.Connection, person_id: int) -> dict:
    return {
        "goal": {r[0] for r in conn.execute("SELECT id FROM goal WHERE person_id = ?", (person_id,))},
        "shift_batch": {r[0] for r in conn.execute(
            "SELECT id FROM shift_batch WHERE person_id = ?", (person_id,))},
        # BODY-PARTIDO-2: set_pregunta_item's own parent table.
        "set_pregunta": {r[0] for r in conn.execute(
            "SELECT id FROM set_pregunta WHERE person_id = ?", (person_id,))},
        # BODY-COMIDA-PRODUCTO-1-D: comida_producto's own parent table (comida_id -> comida).
        "comida": {r[0] for r in conn.execute(
            "SELECT id FROM comida WHERE person_id = ?", (person_id,))},
        # BODY-COMIDA-PRODUCTO-1-D: producto_nutricion's own parent table -- this person's own
        # manual products only (a mirror product's own nutrition is not reached here; see the
        # comment on the comida_producto TableSpec above).
        "producto": {r[0] for r in conn.execute(
            "SELECT id FROM producto WHERE person_id = ?", (person_id,))},
    }


def _resolve_self_refs(cur: sqlite3.Cursor, spec: TableSpec, rows: list[sqlite3.Row], own_map: dict,
                        apply: bool) -> int:
    """Second pass, same transaction as the rows just inserted/matched above: for each self-ref
    column, the OLD id it named is looked up in this table's OWN id map. Present (even if its value
    is still None, a dry run's to-be-inserted row) -> resolvable, written in apply mode. Absent --
    the referenced row was never migrated (another person's, or genuinely absent) -- counted, stays
    NULL, never silently."""
    unresolved = 0
    for row in rows:
        if row["id"] not in own_map:
            continue
        this_new_id = own_map[row["id"]]
        for col in spec.self_ref_cols:
            orig = row[col]
            if orig is None:
                continue
            if orig not in own_map:
                unresolved += 1
                continue
            if apply and this_new_id is not None:
                target_new_id = own_map[orig]
                cur.execute(f'UPDATE "{spec.name}" SET "{col}" = ? WHERE id = ?',
                            (target_new_id, this_new_id))
    return unresolved


def _process_table(source_conn: sqlite3.Connection, dest_conn: sqlite3.Connection, spec: TableSpec,
                    source_person_id: int, dest_person_id: int, id_maps: dict,
                    source_parent_ids: dict, dest_parent_ids: dict, apply: bool) -> TableReport:
    rows = _source_rows(source_conn, spec, source_person_id, source_parent_ids)
    counts = TableCounts(
        rows_source=len(rows),
        already_present=_dest_already_present(dest_conn, spec, dest_person_id, dest_parent_ids),
    )
    id_maps.setdefault(spec.name, {})
    cur = dest_conn.cursor()
    for row in rows:
        status, mapped = _remap_row(row, spec, id_maps, source_person_id, dest_person_id)
        if status == "missing":
            counts.other_person += 1
            continue
        if spec.other_person_filter and spec.other_person_filter(mapped):
            counts.other_person += 1
            continue
        existing = None if status == "pending" else _find_existing(dest_conn, spec, mapped)
        if existing is None:
            counts.insert += 1
            new_id = _do_insert(cur, spec, mapped) if apply else None
        elif _needs_update(spec, existing, mapped):
            counts.update += 1
            new_id = existing["id"] if "id" in existing.keys() else None
            if apply:
                _do_update(cur, spec, existing, mapped)
        else:
            counts.skip += 1
            new_id = existing["id"] if "id" in existing.keys() else None
        if spec.id_exported or spec.self_ref_cols:
            id_maps[spec.name][row["id"]] = new_id
    if spec.self_ref_cols:
        counts.self_ref_unresolved = _resolve_self_refs(cur, spec, rows, id_maps[spec.name], apply)
    return TableReport(spec.name, counts=counts)


def _run(source_conn: sqlite3.Connection, dest_conn: sqlite3.Connection, source_person_id: int,
          dest_person_id: int, apply: bool) -> list[TableReport]:
    reports: list[TableReport] = []
    id_maps: dict = {}
    source_parent_ids = _build_parent_ids(source_conn, source_person_id)
    dest_parent_ids = _build_parent_ids(dest_conn, dest_person_id)
    for spec in REGISTRY:
        if apply:
            dest_conn.execute("SAVEPOINT mudanza_tabla")
            try:
                report = _process_table(source_conn, dest_conn, spec, source_person_id,
                                         dest_person_id, id_maps, source_parent_ids,
                                         dest_parent_ids, apply=True)
                dest_conn.execute("RELEASE mudanza_tabla")
            except Exception:
                dest_conn.execute("ROLLBACK TO mudanza_tabla")
                dest_conn.execute("RELEASE mudanza_tabla")
                raise
        else:
            report = _process_table(source_conn, dest_conn, spec, source_person_id,
                                     dest_person_id, id_maps, source_parent_ids,
                                     dest_parent_ids, apply=False)
        reports.append(report)
    for name, reason in SKIPPED_TABLES.items():
        reports.append(TableReport(name, skipped_table=True, reason=reason))
    return reports


def resolve_source_person(source_conn: sqlite3.Connection) -> int:
    """The source PC install is single-person (BODY-MUDANZA-SERVIDOR-1-INV): its one person row,
    `db.default_person_id()`. Never `db.local_person_id` -- that function INSERTs when the row is
    missing, and the source connection is read-only."""
    expected_id = db.default_person_id()
    row = source_conn.execute("SELECT id FROM person WHERE id = ?", (expected_id,)).fetchone()
    if row is None:
        raise ValueError("source database has no person row at its single-install default id")
    return row["id"]


def resolve_dest_person(dest_conn: sqlite3.Connection, cuenta_sub: str) -> int:
    """Finds the destination person by `sub`, or creates it exactly as a first Cuenta sign-in
    would (ruling 1): `cuenta.resolve_person`, never a hand-written INSERT."""
    person_id = cuenta.resolve_person(dest_conn, {"sub": cuenta_sub, "duna_productos": ["body"]})
    if person_id is None:
        raise ValueError("cuenta.resolve_person refused to create a person for this sub")
    return person_id


def personas(conn: sqlite3.Connection) -> list[dict]:
    """Every hosted person, for Carlos to find the right `--cuenta-sub` before running `importar`
    (BODY-MUDANZA-HOST-VERBO-1, ruling 3). Only `cuenta_sub`, the display name Cuenta sign-in
    stored, and a creation date -- nothing else, and never a health figure. `person` carries no
    creation timestamp of its own (adding one is a schema change, outside this slice's `touches`),
    so `creado` is the person's earliest accepted consent instead -- consent is required before any
    other screen reaches them (body/privacidad.py), so it is the closest existing date to "this
    account started here". None when they have signed in but never consented yet."""
    rows = conn.execute(
        "SELECT p.cuenta_sub AS cuenta_sub, p.display_name AS display_name, "
        "(SELECT MIN(c.accepted_at) FROM consentimiento c WHERE c.person_id = p.id) AS creado "
        "FROM person p WHERE p.cuenta_sub IS NOT NULL ORDER BY p.id"
    ).fetchall()
    return [dict(r) for r in rows]


def _print_personas(rows: list[dict]) -> None:
    for row in rows:
        print(f"cuenta_sub={row['cuenta_sub']} display_name={row['display_name']} "
              f"creado={row['creado'] or '(sin consentir)'}")


def _print_report(reports: list[TableReport], apply: bool) -> None:
    label = "done" if apply else "would"
    for r in reports:
        if r.origen_tablas_nuevas is not None:
            print(f"origen: esquema actualizado en la copia ({r.origen_tablas_nuevas} tablas nuevas)")
            continue
        if r.skipped_table:
            print(f"{r.name}: skipped ({r.reason})")
            continue
        c = r.counts
        print(
            f"{r.name}: source={c.rows_source} already_present={c.already_present} "
            f"{label}_insert={c.insert} {label}_update={c.update} {label}_skip={c.skip} "
            f"other_person={c.other_person} self_ref_unresolved={c.self_ref_unresolved}"
        )


def _table_names(conn: sqlite3.Connection) -> set[str]:
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


@contextlib.contextmanager
def _migrated_source(origen: Path):
    """Any person's PC can be behind the host's code, so `origen` is never read as-is (BODY-
    MUDANZA-ORIGEN-ANTIGUO-1, ruling 1). It is copied -- opened read-only, the same way
    `body.backup snapshot` copies its own source, via sqlite's backup API -- into a temporary
    file beside the destination database (same filesystem, same owner as the data user, mode
    0600, best effort), then `db.init` runs on that COPY to bring it to today's schema: never a
    hand-written CREATE that could drift from the one real migration path. Yields (a read-only
    connection on the migrated copy, the count of tables the migration added). `origen` itself is
    never opened for writing, and the copy is deleted in this generator's own `finally` on every
    exit -- a dry run, an apply, or an exception raised while the caller reads the migrated
    rows."""
    config.ensure_home()
    fd, tmp_name = tempfile.mkstemp(dir=config.DB_PATH.parent, prefix=".mudanza-origen-",
                                     suffix=".sqlite")
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        with contextlib.suppress(OSError):
            tmp_path.chmod(0o600)
        src = backup.open_readonly(origen)
        try:
            copy_conn = db.connect(tmp_path)
            try:
                src.backup(copy_conn)
                before = _table_names(copy_conn)
                db.init(copy_conn)
                tablas_nuevas = len(_table_names(copy_conn) - before)
            finally:
                copy_conn.close()
        finally:
            src.close()
        migrated = backup.open_readonly(tmp_path)
        try:
            yield migrated, tablas_nuevas
        finally:
            migrated.close()
    finally:
        tmp_path.unlink(missing_ok=True)


def importar(origen: Path, cuenta_sub: str, apply: bool) -> tuple[list[TableReport], bool]:
    """Runs the import, dry run by default. Returns (reports, integrity_ok). `integrity_ok` is
    always True for a dry run (nothing was written). `reports[0]` is always the synthetic
    "origen" entry `_migrated_source` reports (ruling 2)."""
    integrity_ok = True
    with _migrated_source(origen) as (source_conn, tablas_nuevas):
        dest_conn = db.connect()
        try:
            db.ensure_ready(dest_conn)
            source_person_id = resolve_source_person(source_conn)
            dest_person_id = resolve_dest_person(dest_conn, cuenta_sub)
            reports = _run(source_conn, dest_conn, source_person_id, dest_person_id, apply=apply)
            if apply:
                fk_problems = dest_conn.execute("PRAGMA foreign_key_check").fetchall()
                integrity = dest_conn.execute("PRAGMA integrity_check").fetchone()[0]
                integrity_ok = integrity == "ok" and not fk_problems
        finally:
            dest_conn.close()
    reports.insert(0, TableReport("origen", skipped_table=True, origen_tablas_nuevas=tablas_nuevas))
    return reports, integrity_ok


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m body.mudanza")
    sub = p.add_subparsers(dest="action", required=True)
    imp = sub.add_parser("importar", help="move one person's data from a PC database here")
    imp.add_argument("--origen", required=True, help="path to the PC's body.db (opened read-only)")
    imp.add_argument("--cuenta-sub", required=True, help="the destination person's Cuenta sub")
    imp.add_argument("--apply", action="store_true", help="write the changes (default: dry run)")
    sub.add_parser("personas", help="list hosted persons by cuenta_sub, display name and first consent")
    a = p.parse_args(argv)

    if a.action == "personas":
        conn = db.connect()
        try:
            db.ensure_ready(conn)
            _print_personas(personas(conn))
        finally:
            conn.close()
        return 0

    try:
        reports, integrity_ok = importar(Path(a.origen), a.cuenta_sub, apply=a.apply)
    except ValueError as exc:
        print(f"refused: {errores.texto_seguro(exc)}")
        return 1

    _print_report(reports, apply=a.apply)
    if a.apply:
        print(f"integrity_check: {'ok' if integrity_ok else 'FAILED'}")
        if not integrity_ok:
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
