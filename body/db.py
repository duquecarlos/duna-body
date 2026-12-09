"""SQLite storage. Everything person-specific is data: goals, plans, shifts, metrics.

The schema is the template for a future multi-person product, so every row carries a
person_id. Nothing personal is seeded; only generic metric definitions are.
"""
import json
import os
import re
import sqlite3
import threading
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from . import anatomia, captura_sueno, config, fechas, garmin_adapter

_CADENCE_N_PER_WEEK = re.compile(r"^\s*(\d+)\s*x\s*/\s*week\s*$", re.IGNORECASE)

# The shift-kind vocabulary: shared by the shift and shift_batch_item CHECK constraints in SCHEMA
# below, by validar_experimento's filtro_dias check, and by shift_import.VALID_KINDS (which reads
# it from here) -- one spelling, not three.
SHIFT_KINDS = ("morning", "afternoon", "night", "day", "off", "other")

# BODY-NUTRIENTE-OBJETIVO-1 ruling 1: nutrient_target's own vocabulary -- shared by its CHECK
# constraints in SCHEMA below and by body/agente/herramientas.py's proponer_objetivo_nutriente,
# the same template pattern SHIFT_KINDS above already uses. 'off' ends a target from that day on;
# caffeine_mg and alcohol_g are LIMITS (sentido 'como_maximo'), never amounts to reach.
NUTRIENT_TARGET_KINDS = ("absolute", "per_kg", "off")
NUTRIENT_TARGET_SENTIDOS = ("al_menos", "como_maximo")

# ORCH-CARLOS-DELEGATES-TIER-1-1 ruling 1: the one 0-10 pain scale entreno_dolor's own CHECK
# constraints below, and every durante/después/mañana select the templates build, share -- never a
# second hand-typed "10" anywhere else. i18n anchor labels at "dolor.escala.min" (0, "sin dolor")
# and "dolor.escala.max" (10, "el peor dolor").
DOLOR_ESCALA_MIN = 0
DOLOR_ESCALA_MAX = 10

# BODY-RECUPERACION-1: the honest-gap reason codes recuperacion.py's Resultado carries when it has
# no minutes figure -- shared here (not defined in recuperacion.py) the same way SHIFT_KINDS above
# is, since recuperacion.py imports db but db must not import recuperacion.py (it would be
# circular). 'sin_cobertura' = too little minute-HR coverage after the activity's end; 'sin_rango'
# = no resting_hr baseline yet; 'fuera_de_horizonte' = never back to resting within MODELO's
# horizon; 'marcado' = the activity's own day is inside a marked period (db.dias_marcados).
RECUPERACION_MOTIVOS = ("sin_cobertura", "sin_rango", "fuera_de_horizonte", "marcado")

# BODY-TURNO-FC-1: the honest-gap reason codes body/turno_fc.py's Resultado carries when a shift
# gets no figure -- same reasoning as RECUPERACION_MOTIVOS above. 'sin_cobertura' = too little
# minute-HR coverage inside the shift's own window; 'sin_rango' = no days-off usual yet for an hour
# the window touches; 'marcado' = the shift's own day is inside a marked period.
TURNO_FC_MOTIVOS = ("sin_cobertura", "sin_rango", "marcado")

# BODY-SUENO-FC-1: the honest-gap reason codes body/sueno_fc.py's `noche()` returns when a night
# gets no figure. 'sin_sesion' = no sleep_session row (or no start_local/end_local) for that wake
# day; 'sin_cobertura' = too little minute-HR coverage inside the sleep window.
SUENO_FC_MOTIVOS = ("sin_sesion", "sin_cobertura")

# Shared between SCHEMA (fresh installs) and the rebuild functions below (existing installs),
# so the two paths can never drift apart.
_GOAL_COLUMNS = """
    id             INTEGER PRIMARY KEY,
    person_id      INTEGER NOT NULL REFERENCES person(id),
    hogar_id       TEXT,
    area           TEXT NOT NULL DEFAULT 'body' CHECK (area IN ('body', 'money', 'adventure', 'growth', 'work', 'home')),
    title          TEXT NOT NULL,
    why            TEXT,
    kind           TEXT NOT NULL DEFAULT 'metric' CHECK (kind IN ('metric', 'milestone')),
    metric_key     TEXT REFERENCES metric_def(key),
    direction      TEXT CHECK (direction IN ('raise', 'lower', 'keep') OR direction IS NULL),
    target_value   REAL,
    baseline_value REAL,
    start_day      TEXT NOT NULL,
    deadline       TEXT,
    status         TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('proposed', 'active', 'paused', 'done', 'dropped')),
    visibility     TEXT NOT NULL DEFAULT 'private' CHECK (visibility IN ('private', 'household')),
    -- BODY-PLAN-ESQUEMA-1: when this goal belongs to a plan, the plan's own horizon goal (an
    -- end-date metric target, or a sub-milestone) -- additive, nullable.
    horizonte_goal_id INTEGER REFERENCES goal(id),
    -- BODY-ENTRENO-BLOQUE-TIPO-1 ruling 3: which bloque_tipo row sets how this block's per-muscle
    -- targets (horizonte_meta_musculo) move week by week -- NULL = no type, every reader behaves
    -- exactly as BODY-ENTRENO-BLOQUE-MUSCULO-1 left it. Meaningful only on a horizon goal
    -- (kind='milestone', horizonte_goal_id NULL); validated in Python
    -- (horizonte.validar_bloque_tipo), never CHECK-constrained here since that needs a second
    -- table lookup.
    bloque_tipo    TEXT REFERENCES bloque_tipo(clave),
    CHECK (
        (kind = 'metric' AND metric_key IS NOT NULL AND direction IS NOT NULL)
        OR
        (kind = 'milestone' AND metric_key IS NULL AND deadline IS NOT NULL)
    )
"""

_HABIT_COLUMNS = """
    id                  INTEGER PRIMARY KEY,
    goal_id             INTEGER NOT NULL REFERENCES goal(id),
    title               TEXT NOT NULL,
    cadence             TEXT NOT NULL CHECK (json_valid(cadence)),
    cadence_text_legacy TEXT,
    assignee_person_id  INTEGER REFERENCES person(id),
    active              INTEGER NOT NULL DEFAULT 1,
    -- BODY-HISTORIA-VIDA-2 ruling 4: the practice this habit's own evidence comes from, when the
    -- person linked one ("Retomar" from a practice's drill-down, or the practice_id a proponer_meta/
    -- proponer_plan habit item names) -- additive, nullable, never backfilled.
    practica_id         INTEGER REFERENCES practica(id)
"""

_PROPUESTA_AGENTE_COLUMNS = """
    id              INTEGER PRIMARY KEY,
    person_id       INTEGER NOT NULL REFERENCES person(id),
    conversacion_id INTEGER NOT NULL REFERENCES conversacion_agente(id),
    accion          TEXT NOT NULL CHECK (accion IN
                        ('proponer_meta', 'proponer_cambio_meta', 'proponer_confirmar_turnos', 'proponer_idioma',
                         'planear_entreno', 'registrar_entreno', 'registrar_medida', 'marcar_habito',
                         'proponer_experimento', 'marcar_experimento',
                         'registrar_ingesta', 'corregir_ingesta', 'borrar_ingesta',
                         'marcar_periodo', 'cerrar_periodo', 'corregir_periodo', 'borrar_periodo',
                         'registrar_comida', 'corregir_comida', 'registrar_checkin', 'descartar_series',
                         'separar_sesion', 'unir_sesiones', 'proponer_objetivo_nutriente',
                         'proponer_plan', 'corregir_meta_plan', 'ampliar_plan', 'anotar_sesion',
                         'corregir_entreno', 'importar_desplazamiento', 'proponer_practica',
                         'corregir_despertar', 'registrar_dolor', 'corregir_fase', 'registrar_altitud',
                         'crear_producto', 'proponer_meta_musculo', 'proponer_tipo_bloque',
                         'mover_sesion', 'cancelar_sesion', 'cambiar_sesion', 'emparejar_tiempos_reloj')),
    objetivo_id     INTEGER REFERENCES goal(id),
    antes_json      TEXT CHECK (antes_json IS NULL OR json_valid(antes_json)),
    despues_json    TEXT NOT NULL CHECK (json_valid(despues_json)),
    estado          TEXT NOT NULL DEFAULT 'propuesta'
                        CHECK (estado IN ('propuesta', 'aplicada', 'descartada', 'expirada', 'deshecha')),
    creada_en       TEXT NOT NULL,
    expira_en       TEXT NOT NULL,
    resuelta_en     TEXT,
    -- 'mcp' only when body/mcp.py's own `aplicar_propuesta` tool applied this row (BODY-MCP-
    -- APLICAR-1, ORCH-CARLOS-DELEGATES-TIER-1-1 ruling 4): the panel's own "applied by your
    -- personal assistant" label, never set for an apply through Body's own web route, even for a
    -- proposal this same outside caller made. 'hogar' (BODY-HOGAR-ESCRIBE-1 ruling 1): the same
    -- idea for a write Hogar relayed and applied itself -- set only by `marcar_aplicada_via`, the
    -- same AFTER-the-fact marker, never a second way to apply.
    aplicada_via    TEXT CHECK (aplicada_via IS NULL OR aplicada_via IN ('mcp', 'hogar'))
"""

# workout_set keys to activity's composite key (person_id, source, source_id): the watch's values
# and the person's corrections live in separate columns so neither overwrites the other
# (BODY-ENTRENO-1-INV). Weight value and unit are NULL together, never defaulted to 0.
_WORKOUT_SET_COLUMNS = """
    id                  INTEGER PRIMARY KEY,
    person_id           INTEGER NOT NULL REFERENCES person(id),
    activity_source     TEXT NOT NULL,
    activity_source_id  TEXT NOT NULL,
    set_order           INTEGER NOT NULL,
    set_type            TEXT NOT NULL CHECK (set_type IN ('active', 'rest')),
    garmin_category     TEXT,
    garmin_exercise     TEXT,
    garmin_reps         INTEGER,
    garmin_weight_value REAL,
    garmin_weight_unit  TEXT,
    garmin_duration_s   REAL,
    garmin_start_local  TEXT,
    person_category     TEXT,
    person_exercise     TEXT,
    person_reps         INTEGER,
    person_weight_kg    REAL,
    person_note         TEXT,
    corrected_by_person INTEGER NOT NULL DEFAULT 0 CHECK (corrected_by_person IN (0, 1)),
    -- BODY-SERIES-ORDEN-1 ruling 3: the person's own "this watch slot did not happen" -- additive,
    -- nullable-default, undoable. A slot the person corrected (corrected_by_person) is never the
    -- one excluded; descartar_series refuses that case at the door.
    excluded_by_person  INTEGER NOT NULL DEFAULT 0 CHECK (excluded_by_person IN (0, 1)),
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
    CHECK ((garmin_weight_value IS NULL) = (garmin_weight_unit IS NULL)),
    FOREIGN KEY (person_id, activity_source, activity_source_id)
        REFERENCES activity(person_id, source, source_id),
    UNIQUE (person_id, activity_source, activity_source_id, set_order)
"""

_GOAL_CHECK_COLUMNS = """
    id           INTEGER PRIMARY KEY,
    goal_id      INTEGER NOT NULL REFERENCES goal(id),
    person_id    INTEGER NOT NULL REFERENCES person(id),
    week_start   TEXT NOT NULL,
    metric_avg   REAL,
    on_track     INTEGER,
    habits_done  INTEGER,
    habits_due   INTEGER,
    rule_version TEXT NOT NULL,
    note         TEXT,
    UNIQUE (goal_id, person_id, week_start)
"""

# cuenta-duna-v1 (BODY-CUENTA-RP-1): keyed by a hash of the `flujo` cookie value, not of OAuth
# `state` -- the cookie is the single-use handle the browser carries; `state` is just one of the
# values stored under it.
_INICIO_SESION_COLUMNS = """
    flujo_hash    TEXT PRIMARY KEY,
    state         TEXT NOT NULL,
    nonce         TEXT NOT NULL,
    code_verifier TEXT NOT NULL,
    return_to     TEXT,
    created_at    TEXT NOT NULL
"""

# Wave 9 (BODY-EXPERIMENTOS-ESQUEMA-1, BODY-EXPERIMENTOS-1-INV slice 3): an experiment is its own
# concept, only optionally linked to a habit (habito_id) -- zero change to goal/habit. ventana and
# filtro_dias are JSON (the day filter as data, generalising turnos_costo._dias_excluidos),
# validated once by db.validar_experimento before a row is ever written.
_EXPERIMENTO_COLUMNS = """
    id                   INTEGER PRIMARY KEY,
    person_id            INTEGER NOT NULL REFERENCES person(id),
    titulo               TEXT NOT NULL,
    habito_id            INTEGER REFERENCES habit(id),
    metricas             TEXT NOT NULL CHECK (json_valid(metricas)),
    ventana              TEXT NOT NULL CHECK (json_valid(ventana)),
    filtro_dias          TEXT NOT NULL CHECK (json_valid(filtro_dias)),
    dias_prueba_objetivo INTEGER,
    fecha_inicio         TEXT NOT NULL,
    fecha_fin            TEXT,
    estado               TEXT NOT NULL CHECK (estado IN ('activo', 'cerrado')),
    creado_en            TEXT NOT NULL,
    -- BODY-PLAN-ESQUEMA-1: when this experiment is part of a plan, its horizon goal -- additive,
    -- nullable, placed last so a fresh install's column order matches _migrate()'s ALTER ADD
    -- COLUMN on an existing database (PRAGMA table_info order, same convention
    -- activity.vinculo_manual/vinculo_separado already follow).
    goal_id              INTEGER REFERENCES goal(id)
"""

# The "it happened" log for an experiment with no habito_id -- with one, habit_check is the log
# instead. One row per (experimento_id, day): registrar_dia_experimento upserts on that pair.
_EXPERIMENTO_REGISTRO_COLUMNS = """
    id             INTEGER PRIMARY KEY,
    experimento_id INTEGER NOT NULL REFERENCES experimento(id),
    person_id      INTEGER NOT NULL REFERENCES person(id),
    day            TEXT NOT NULL,
    ocurrio        INTEGER NOT NULL CHECK (ocurrio IN (0, 1)),
    nota           TEXT,
    momento_id     INTEGER REFERENCES moment(id),
    creado_en      TEXT NOT NULL,
    UNIQUE (experimento_id, day)
"""

# BODY-PLAN-ESQUEMA-1 (ORCH-CARLOS-DELEGATES-TIER-1-1, taking BODY-PLAN-PERSONAL-1-INV's
# recommendation): the plan's HORIZON is a milestone `goal` -- its deadline is the end date, its
# sharing is the household's, its detail screen is goal detail. These four tables are the plan's
# own parts, each a child row under horizonte_goal_id -- never a second, parallel container that
# would need its own sharing, deadline and screen.
_HORIZONTE_REGLA_COLUMNS = """
    id                INTEGER PRIMARY KEY,
    horizonte_goal_id INTEGER NOT NULL REFERENCES goal(id),
    person_id         INTEGER NOT NULL REFERENCES person(id),
    contexto          TEXT NOT NULL CHECK (contexto IN ('siempre', 'turno', 'tras_noche', 'periodo', 'descanso')),
    -- A SHIFT_KINDS value for 'turno', a period_kind key for 'periodo', a day count as text for
    -- 'tras_noche', NULL for 'siempre'/'descanso' -- validated in Python by validar_regla_horizonte
    -- below, not by a CHECK (the period vocabulary is a table).
    contexto_valor    TEXT,
    texto             TEXT NOT NULL,
    -- An optional measurable form whose shape the plan module (a later slice) owns; stored and
    -- validated only for well-formed JSON here.
    chequeo           TEXT CHECK (chequeo IS NULL OR json_valid(chequeo)),
    orden             INTEGER NOT NULL DEFAULT 0,
    activa            INTEGER NOT NULL DEFAULT 1 CHECK (activa IN (0, 1)),
    creado_en         TEXT NOT NULL,
    -- BODY-PLAN-FASES-2 ruling 2: additive and nullable, placed last so a fresh install's column
    -- order matches _migrate()'s own ALTER ADD COLUMN on an existing database (the same convention
    -- experimento.goal_id/habit.practica_id already follow). NULL means this rule applies in every
    -- phase (or the plan has none) -- "no phase" is never a fourth CHECK value, just the absence of
    -- one here. horizonte_fase must exist first (see SCHEMA's own ordering below) for this FK.
    fase_id           INTEGER REFERENCES horizonte_fase(id)
"""

# BODY-PLAN-FASES-2 ruling 1: a plan's own phases, each a child row under horizonte_goal_id like
# its siblings above -- never a second container of its own, never a fixed four-phase CHECK (the
# person names their own phases; validated in Python by validar_fases_horizonte below: the phases
# of one plan never overlap and stay inside the plan's own [start_day, deadline]). A day outside
# every phase is simply "no phase" -- there is no row for that, and no code treats its absence as
# an error.
_HORIZONTE_FASE_COLUMNS = """
    id                INTEGER PRIMARY KEY,
    horizonte_goal_id INTEGER NOT NULL REFERENCES goal(id),
    person_id         INTEGER NOT NULL REFERENCES person(id),
    titulo            TEXT NOT NULL,
    start_day         TEXT NOT NULL,
    end_day           TEXT NOT NULL,
    nota              TEXT,
    orden             INTEGER NOT NULL,
    creado_en         TEXT NOT NULL,
    CHECK (start_day <= end_day)
"""

_HORIZONTE_SEMANA_COLUMNS = """
    id                INTEGER PRIMARY KEY,
    horizonte_goal_id INTEGER NOT NULL REFERENCES goal(id),
    person_id         INTEGER NOT NULL REFERENCES person(id),
    -- A Monday, validated in Python against fechas.lunes_de. Planned sessions stay in `plan` with
    -- goal_id = this same horizon goal -- no second session table.
    week_start        TEXT NOT NULL,
    titulo            TEXT,
    nota              TEXT,
    creado_en         TEXT NOT NULL,
    UNIQUE (horizonte_goal_id, week_start)
"""

_HORIZONTE_META_SEMANAL_COLUMNS = """
    id                INTEGER PRIMARY KEY,
    horizonte_goal_id INTEGER NOT NULL REFERENCES goal(id),
    person_id         INTEGER NOT NULL REFERENCES person(id),
    week_start        TEXT NOT NULL,
    -- Either a metric_def key or a key of a plan-measure vocabulary the plan module will own;
    -- validated here only as non-empty.
    medida            TEXT NOT NULL,
    sentido           TEXT NOT NULL CHECK (sentido IN ('al_menos', 'como_maximo', 'antes_de', 'despues_de')),
    -- For sentido 'antes_de'/'despues_de', valor is a clock time as minutes after 12:00 noon, so
    -- 23:30 = 690 and 00:45 = 765 -- ordering correctly across midnight.
    valor             REAL NOT NULL,
    nota              TEXT,
    -- Append-only, like Finanzas' presupuesto revision: a correction inserts a new row
    -- (reemplaza_id set) and flips the old row's vigente to 0, in one transaction
    -- (corregir_meta_semanal below) -- nothing ever UPDATEs valor.
    vigente           INTEGER NOT NULL DEFAULT 1 CHECK (vigente IN (0, 1)),
    reemplaza_id      INTEGER REFERENCES horizonte_meta_semanal(id),
    origen            TEXT NOT NULL CHECK (origen IN ('persona', 'asistente')),
    creado_en         TEXT NOT NULL
"""

_HORIZONTE_CHECKPOINT_COLUMNS = """
    id                INTEGER PRIMARY KEY,
    horizonte_goal_id INTEGER NOT NULL REFERENCES goal(id),
    person_id         INTEGER NOT NULL REFERENCES person(id),
    day               TEXT NOT NULL,
    titulo            TEXT NOT NULL,
    -- A JSON list whose item shape the plan module owns. No stored verdict here -- whether a
    -- checkpoint is met is computed; a later slice decides whether to snapshot it.
    criterios         TEXT NOT NULL CHECK (json_valid(criterios)),
    nota              TEXT,
    creado_en         TEXT NOT NULL
"""

# A timestamped thing the person did. `kind` is open text on purpose (no CHECK) -- a code-level
# known set comes later, once more than the two hand-run experiments exist to generalise from.
_MOMENT_COLUMNS = """
    id         INTEGER PRIMARY KEY,
    person_id  INTEGER NOT NULL REFERENCES person(id),
    ts_local   TEXT NOT NULL,
    kind       TEXT NOT NULL,
    note       TEXT,
    created_at TEXT NOT NULL
"""

# BODY-RECUPERACION-1: one row per (person, activity, model version) -- a version bump recomputes
# rather than mixes (ORCH-CARLOS-DELEGATES-TIER-1-1 ruling 1), the same idea goal_check's own
# rule_version carries. `minutos`/`motivo` are mutually exclusive honest-gap pairs, like
# experimento_registro's own shape -- never both set, never both NULL.
_RECUPERACION_ACTIVIDAD_COLUMNS = f"""
    person_id          INTEGER NOT NULL REFERENCES person(id),
    activity_source    TEXT NOT NULL,
    activity_source_id TEXT NOT NULL,
    modelo_version     TEXT NOT NULL,
    minutos            REAL,
    motivo             TEXT CHECK (motivo IN {RECUPERACION_MOTIVOS!r} OR motivo IS NULL),
    computed_at        TEXT NOT NULL,
    PRIMARY KEY (person_id, activity_source, activity_source_id, modelo_version),
    FOREIGN KEY (person_id, activity_source, activity_source_id)
        REFERENCES activity(person_id, source, source_id)
"""

# BODY-TURNO-FC-1: one row per (person, shift day, model version) -- a version bump recomputes
# rather than mixes (same convention as _RECUPERACION_ACTIVIDAD_COLUMNS above). `kind` is a plain
# copy of the shift's own kind at the time this was computed, so body/turno_fc.py's estudio() never
# needs a join back to `shift` just to group by it. `fc_mediana`/`estres_mediana`/`bajo_usual_pct`/
# `cobertura` are all NULL together when `motivo` is set -- never a mix of some figures and a
# reason.
_TURNO_FC_COLUMNS = f"""
    person_id      INTEGER NOT NULL REFERENCES person(id),
    day            TEXT NOT NULL,
    kind           TEXT NOT NULL CHECK (kind IN {SHIFT_KINDS!r}),
    modelo_version TEXT NOT NULL,
    fc_mediana     REAL,
    estres_mediana REAL,
    bajo_usual_pct REAL,
    -- The days-off reference (ruling 2): the mean of this shift's own touched hours' own usual,
    -- computed once here at recalcular() time and read back as-is by estudio()'s kind grouping --
    -- never recomputed live on a page render (BODY-RENDIMIENTO-1's own ceiling on /shifts).
    referencia_fc  REAL,
    cobertura      REAL,
    motivo         TEXT CHECK (motivo IN {TURNO_FC_MOTIVOS!r} OR motivo IS NULL),
    computed_at    TEXT NOT NULL,
    PRIMARY KEY (person_id, day, modelo_version)
"""

SCHEMA = f"""
CREATE TABLE IF NOT EXISTS person (
    id          INTEGER PRIMARY KEY,
    display_name TEXT NOT NULL,
    timezone    TEXT NOT NULL DEFAULT 'America/Bogota',
    language    TEXT NOT NULL DEFAULT 'es',
    -- NULL = not answered yet, 0 = no, 1 = yes (BODY-TURNOS-ESQUEMA-1 ruling (a)): a screen can tell
    -- "never asked" from "said no", and Turnos shows only when this is 1.
    trabaja_turnos INTEGER CHECK (trabaja_turnos IN (0, 1))
);

-- What can be measured. Generic definitions, shared by every person. `origen` (BODY-ENTRENO-
-- SCHEMA-1) is 'garmin' for anything the watch supplies, 'self' for a figure the person measures
-- themself (e.g. a flexibility reach, a snoring minutes-per-night from another app), and 'vida'
-- (ORCH-CARLOS-DELEGATES-TIER-1-1 ruling 1) for a figure another Duna app computes and hands over
-- under vida-v1 -- neither measured by the watch nor typed by the person, so every place code
-- branches on origen gives 'vida' the same MEASURED treatment 'garmin' gets, never the lenient
-- self-typed one.
CREATE TABLE IF NOT EXISTS metric_def (
    key     TEXT PRIMARY KEY,
    label   TEXT NOT NULL,
    unit    TEXT NOT NULL,
    better  TEXT NOT NULL CHECK (better IN ('higher', 'lower', 'neutral')),
    kind    TEXT NOT NULL DEFAULT 'measured' CHECK (kind IN ('measured', 'estimated')),
    origen  TEXT NOT NULL DEFAULT 'garmin' CHECK (origen IN ('garmin', 'self', 'vida'))
);

-- One normalised number per person, day and metric.
CREATE TABLE IF NOT EXISTS daily_metric (
    person_id  INTEGER NOT NULL REFERENCES person(id),
    day        TEXT NOT NULL,              -- YYYY-MM-DD (calendar day of the watch)
    metric_key TEXT NOT NULL REFERENCES metric_def(key),
    value      REAL NOT NULL,
    source     TEXT NOT NULL DEFAULT 'garmin',
    PRIMARY KEY (person_id, day, metric_key)
);

-- Sleep as a session, because timing matters for shift work, not only duration.
CREATE TABLE IF NOT EXISTS sleep_session (
    person_id   INTEGER NOT NULL REFERENCES person(id),
    day         TEXT NOT NULL,             -- the day Garmin files the sleep under (wake day)
    start_local TEXT,                      -- ISO local time
    end_local   TEXT,
    PRIMARY KEY (person_id, day)
);

-- Raw source payloads, kept while the model settles so nothing is lost.
CREATE TABLE IF NOT EXISTS raw_payload (
    person_id  INTEGER NOT NULL REFERENCES person(id),
    day        TEXT NOT NULL,
    kind       TEXT NOT NULL,              -- e.g. 'user_summary', 'sleep', 'hrv'
    source     TEXT NOT NULL DEFAULT 'garmin',
    fetched_at TEXT NOT NULL,
    payload    TEXT NOT NULL,              -- JSON
    PRIMARY KEY (person_id, day, kind, source)
);

CREATE TABLE IF NOT EXISTS activity (
    person_id   INTEGER NOT NULL REFERENCES person(id),
    source_id   TEXT NOT NULL,
    day         TEXT NOT NULL,
    start_local TEXT,
    type        TEXT,
    name        TEXT,
    duration_s  REAL,
    distance_m  REAL,
    avg_hr      REAL,
    max_hr      REAL,
    calories    REAL,
    source      TEXT NOT NULL DEFAULT 'garmin',
    -- BODY-ENTRENO-VINCULO-1 ruling 1: set only on a WATCH row -- the `source_id` of the manual
    -- session (source = 'manual') it is the same session as. NULL means unlinked.
    vinculo_manual   TEXT,
    -- The person's own "never re-link this pair automatically" (ruling 1): set on a watch row by
    -- separar_sesion's apply, so a later sync never re-guesses the same match.
    vinculo_separado INTEGER NOT NULL DEFAULT 0 CHECK (vinculo_separado IN (0, 1)),
    -- BODY-ENTRENO-EN-VIVO-1 ruling 1: a session started but not finished -- every existing row
    -- (and every watch-synced row, which never goes through the live writers below) is
    -- 'completa'. `plan_id` is the plan row a live session was started from (NULL for a
    -- watch-first row or a manual session logged after the fact, same as today).
    estado_sesion TEXT NOT NULL DEFAULT 'completa' CHECK (estado_sesion IN ('en_curso', 'completa')),
    plan_id INTEGER REFERENCES plan(id) ON DELETE SET NULL,
    PRIMARY KEY (person_id, source, source_id)
);

-- One row per strength-training set within an activity (BODY-ENTRENO-1-INV, BODY-ENTRENO-
-- SCHEMA-1): keyed to `activity`'s composite key, since a set belongs to one recorded or manual
-- session. A manual session (the watch recorded nothing) is an `activity` row with source =
-- 'manual' -- allowed, since `activity` has no CHECK on `source`.
CREATE TABLE IF NOT EXISTS workout_set (
{_WORKOUT_SET_COLUMNS}
);

-- BODY-ENTRENO-DETALLE-1: one row per (activity, kind) -- the library's own JSON exactly as
-- fetched, parsed on READ by the adapter's own parsers (the intradia precedent at raw_payload
-- above, db.detalle_actividad below), so a parser fix never needs a re-pull. kind 'detalle' is
-- get_activity_details (the full heart-rate curve), 'vueltas' is get_activity_splits (laps),
-- 'zonas' is get_activity_hr_in_timezones. activity_source/activity_source_id name the same
-- (source, source_id) pair as `activity`'s own composite key, workout_set's own naming above --
-- no composite FK, same as workout_set (SQLite's single-column REFERENCES cannot express it). An
-- explicit empty marker ('{{}}'/'null') for a kind Garmin returned nothing for, so it is never
-- re-fetched, same convention raw_payload's intraday rows use.
CREATE TABLE IF NOT EXISTS activity_detail (
    person_id          INTEGER NOT NULL REFERENCES person(id),
    activity_source    TEXT NOT NULL,
    activity_source_id TEXT NOT NULL,
    kind               TEXT NOT NULL CHECK (kind IN ('detalle', 'vueltas', 'zonas')),
    fetched_at         TEXT NOT NULL,
    payload            TEXT NOT NULL,
    PRIMARY KEY (person_id, activity_source, activity_source_id, kind)
);

-- Work shifts: a first-class input (the shift-vs-recovery idea).
-- Arrives later from the Personal desk; codes are whatever the employer uses.
CREATE TABLE IF NOT EXISTS shift (
    person_id   INTEGER NOT NULL REFERENCES person(id),
    day         TEXT NOT NULL,             -- the day the shift starts
    kind        TEXT NOT NULL CHECK (kind IN {SHIFT_KINDS!r}),
    code        TEXT,                      -- original code from the schedule, e.g. 'N'
    start_local TEXT,                      -- ISO local time; a night shift ends the next day
    end_local   TEXT,
    source      TEXT NOT NULL DEFAULT 'manual',
    PRIMARY KEY (person_id, day, start_local)
);

-- A set of shifts proposed from another app's extraction, confirmed or dismissed by the person.
CREATE TABLE IF NOT EXISTS shift_batch (
    id              INTEGER PRIMARY KEY,
    person_id       INTEGER NOT NULL REFERENCES person(id),
    file_name       TEXT NOT NULL,
    received        TEXT NOT NULL,
    extracted_at    TEXT NOT NULL,
    source_person   TEXT,
    source_timezone TEXT,
    status          TEXT NOT NULL DEFAULT 'proposed' CHECK (status IN ('proposed', 'confirmed', 'dismissed', 'superseded', 'undone')),
    day_count       INTEGER NOT NULL,
    created_at      TEXT NOT NULL,
    decided_at      TEXT,
    -- 'import': extracted from another app's file (the only kind before BODY-TURNOS-ESQUEMA-1).
    -- 'pattern': expanded from the person's own hand-entered shift_pattern (slice 5).
    kind            TEXT NOT NULL DEFAULT 'import' CHECK (kind IN ('import', 'pattern')),
    UNIQUE (person_id, file_name, received, extracted_at)
);

-- One row per shift in a batch: the full record, including what `shift` has no column for.
CREATE TABLE IF NOT EXISTS shift_batch_item (
    id          INTEGER PRIMARY KEY,
    batch_id    INTEGER NOT NULL REFERENCES shift_batch(id),
    day         TEXT NOT NULL,
    kind        TEXT NOT NULL CHECK (kind IN {SHIFT_KINDS!r}),
    code        TEXT,
    start_local TEXT,
    end_local   TEXT,
    holiday     INTEGER NOT NULL DEFAULT 0,
    sunday      INTEGER NOT NULL DEFAULT 0,
    note        TEXT,
    outcome     TEXT CHECK (outcome IN ('applied', 'manual_kept', 'newer_kept') OR outcome IS NULL)
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_shift_batch_item_slot
    ON shift_batch_item (batch_id, day, COALESCE(start_local, ''));

-- One row per person: the hand-entered repeating cycle (slice 5 expands it into proposed
-- shift_batch rows, the same propose-then-confirm flow as a file import). `cycle` is a JSON array
-- of {"kind", "start", "end"} entries, one per day of the cycle; `kind` is from the
-- same vocabulary as shift.kind -- 'morning', 'afternoon', 'night', 'day', 'off', 'other'
-- (SHIFT_KINDS above); `start`/`end` are "HH:MM" strings, null on an `off` day.
-- Validated and expanded by body/patron_turnos.py.
CREATE TABLE IF NOT EXISTS shift_pattern (
    person_id     INTEGER PRIMARY KEY REFERENCES person(id),
    start_day     TEXT NOT NULL,
    cycle         TEXT NOT NULL CHECK (json_valid(cycle)),
    horizon_weeks INTEGER NOT NULL DEFAULT 8 CHECK (horizon_weeks BETWEEN 1 AND 26),
    updated_at    TEXT NOT NULL
);

-- Goals: metric or milestone, with a plan. vida-v1 shape (dev-protocol/contracts/vida-v1.md).
CREATE TABLE IF NOT EXISTS goal (
{_GOAL_COLUMNS}
);

-- A recurring habit that serves a goal; cadence is JSON, e.g. {{"per": "week", "times": 3}}.
CREATE TABLE IF NOT EXISTS habit (
{_HABIT_COLUMNS}
);

CREATE TABLE IF NOT EXISTS habit_check (
    habit_id  INTEGER NOT NULL REFERENCES habit(id),
    person_id INTEGER NOT NULL REFERENCES person(id),
    day       TEXT NOT NULL,
    done      INTEGER NOT NULL CHECK (done IN (0, 1)),
    note      TEXT,
    PRIMARY KEY (habit_id, person_id, day)
);

-- One row per member per goal per week: the weekly on-track rule's output (RULE_VERSION in body/goals.py).
CREATE TABLE IF NOT EXISTS goal_check (
{_GOAL_CHECK_COLUMNS}
);

-- A goal can point at where the rest of its plan lives in another Duna app, instead of copying it
-- (DESIGN rule 17; BODY-HOGAR-ENLACE-1). `app` is a key into the registry in body/enlaces.py, the
-- only module that reads or writes this table -- NOT CHECK-constrained, because the registry in
-- code is the authority: an app key no longer known there is simply not rendered. One link per app
-- per goal (UNIQUE), never a title or URL copied from the other app -- only its opaque `ref`.
CREATE TABLE IF NOT EXISTS goal_enlace (
    id         INTEGER PRIMARY KEY,
    goal_id    INTEGER NOT NULL REFERENCES goal(id),
    app        TEXT NOT NULL,
    ref        TEXT NOT NULL,
    creado_at  TEXT NOT NULL,
    UNIQUE (goal_id, app)
);

-- A scheduled thing to do, maybe tied to a goal. vida-v1 shape.
CREATE TABLE IF NOT EXISTS plan (
    id        INTEGER PRIMARY KEY,
    person_id INTEGER NOT NULL REFERENCES person(id),
    hogar_id  TEXT,
    goal_id   INTEGER REFERENCES goal(id),
    day       TEXT NOT NULL,
    time      TEXT,
    title     TEXT NOT NULL,
    booking   TEXT CHECK (booking IS NULL OR json_valid(booking)),
    status    TEXT NOT NULL DEFAULT 'proposed' CHECK (status IN ('proposed', 'accepted', 'done', 'skipped')),
    -- A planned training session's exercise list (BODY-ENTRENO-SCHEMA-1); JSON, shape owned by
    -- the tool that writes it -- nothing here yet.
    ejercicios_json TEXT CHECK (ejercicios_json IS NULL OR json_valid(ejercicios_json)),
    -- BODY-HOGAR-ESCRIBE-1 ruling 4: the session's own note, set by `anotar_sesion` -- nota_sesion_en
    -- is the UTC instant it was written, not when the session happened (that is `day`/`time` above).
    -- Both nullable, additive: an existing plan row reads as "no note yet".
    nota_sesion     TEXT,
    nota_sesion_en  TEXT,
    -- BODY-HOGAR-NOTA-SESION-GUARD-1 ruling 1: who wrote the CURRENT nota_sesion -- NULL (an
    -- existing note, or no note at all) reads as "written for the person", the conservative
    -- reading; db.anotar_sesion_plan is still the one writer.
    nota_sesion_origen TEXT CHECK (nota_sesion_origen IS NULL OR nota_sesion_origen IN ('persona', 'hogar'))
);

-- BODY-PLAN-MOVER-1 ruling 2: why a planned session was cancelled -- a closed, seeded vocabulary
-- like period_kind/bloque_tipo above, read by db.cancelar_sesion_plan's own activo check. A
-- reason added later is one row here (and its own "plan_cancelacion_motivo.<clave>" i18n entry),
-- never a code branch. `plan.cancelado_motivo` (added only via the guarded ALTER below, the same
-- after-this-table-exists ordering BODY-ENTRENO-BLOQUE-TIPO-1's own goal.bloque_tipo ALTER
-- relies on) is the one column that points at it.
CREATE TABLE IF NOT EXISTS plan_cancelacion_motivo (
    clave       TEXT PRIMARY KEY,
    nombre_i18n TEXT NOT NULL,
    orden       INTEGER NOT NULL,
    activo      INTEGER NOT NULL DEFAULT 1 CHECK (activo IN (0, 1))
);

-- How much health data the assistant's tools may read for this person (wave 7, stage one).
-- `aplicar_mcp` (BODY-MCP-APLICAR-1, ORCH-CARLOS-DELEGATES-TIER-1-1 ruling 1): OFF (0) by default,
-- changed only through Body's own /settings/aplicar_mcp POST -- never by an MCP tool, never by the
-- in-app assistant.
CREATE TABLE IF NOT EXISTS ajuste_agente (
    person_id  INTEGER PRIMARY KEY REFERENCES person(id),
    nivel_datos TEXT NOT NULL DEFAULT 'completo' CHECK (nivel_datos IN ('completo', 'resumen', 'ninguno')),
    proveedor  TEXT,
    aplicar_mcp INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);

-- BODY-HOGAR-ESCRIBE-1-W ruling 2: a person's own meal-moment windows -- a person with no rows
-- reads the defaults (body/comidas.py's own DEFAULT_MOMENTOS), today's display rule as data. No
-- screen writes this in this slice (BODY-MOMENTOS-AJUSTES-1, open follow-up).
CREATE TABLE IF NOT EXISTS momento_comida (
    person_id  INTEGER NOT NULL REFERENCES person(id),
    clave      TEXT NOT NULL CHECK (clave = lower(clave) AND clave NOT GLOB '*[^a-z0-9_]*'),
    desde_hora INTEGER NOT NULL CHECK (desde_hora BETWEEN 0 AND 24),
    hasta_hora INTEGER NOT NULL CHECK (hasta_hora BETWEEN 0 AND 24),
    esperado   INTEGER NOT NULL CHECK (esperado IN (0, 1)),
    orden      INTEGER NOT NULL,
    PRIMARY KEY (person_id, clave)
);

-- Conversations with Body's assistant (wave 7, stage two: BODY-ASISTENTE-PROVEEDOR-1).
-- `origen` (BODY-MCP-LOCAL-1): NULL for one started in Body's own chat panel, 'mcp' for one the
-- local MCP server (body/mcp.py) started -- so the panel can label its proposal cards "from your
-- personal assistant" (ORCH-CARLOS-DELEGATES-TIER-1-1 ruling 3). 'hogar' (BODY-HOGAR-ESCRIBE-1
-- ruling 1): the same idea for a conversation Hogar started on the person's behalf.
CREATE TABLE IF NOT EXISTS conversacion_agente (
    id        INTEGER PRIMARY KEY,
    person_id INTEGER NOT NULL REFERENCES person(id),
    creada_en TEXT NOT NULL,
    titulo    TEXT,
    origen    TEXT CHECK (origen IS NULL OR origen IN ('mcp', 'hogar'))
);
CREATE INDEX IF NOT EXISTS idx_conversacion_agente_person ON conversacion_agente(person_id);

-- One row per turn (question or answer, including tool calls and their results -- the person's
-- own data, kept so the history sent back to the provider can be rebuilt server-side).
CREATE TABLE IF NOT EXISTS mensaje_agente (
    id              INTEGER PRIMARY KEY,
    conversacion_id INTEGER NOT NULL REFERENCES conversacion_agente(id),
    person_id       INTEGER NOT NULL REFERENCES person(id),
    rol             TEXT NOT NULL CHECK (rol IN ('usuario', 'asistente')),
    contenido_json  TEXT NOT NULL CHECK (json_valid(contenido_json)),
    creado_en       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_mensaje_agente_conv ON mensaje_agente(conversacion_id);

-- One row per assistant question, including failed ones (agent-capabilities-v1 section 6,
-- amendment 2: entrada/cache_lectura/cache_escritura are DISJOINT token counts).
CREATE TABLE IF NOT EXISTS uso_agente (
    id              INTEGER PRIMARY KEY,
    person_id       INTEGER NOT NULL REFERENCES person(id),
    creado_en       TEXT NOT NULL,
    proveedor       TEXT NOT NULL,
    modelo          TEXT NOT NULL,
    entrada         INTEGER NOT NULL DEFAULT 0,
    salida          INTEGER NOT NULL DEFAULT 0,
    cache_lectura   INTEGER NOT NULL DEFAULT 0,
    cache_escritura INTEGER NOT NULL DEFAULT 0,
    rondas          INTEGER NOT NULL DEFAULT 0,
    motivo_fin      TEXT,
    codigo_error    TEXT,
    es_pregunta     INTEGER NOT NULL DEFAULT 1 CHECK (es_pregunta IN (0, 1)),
    superficie      TEXT NOT NULL DEFAULT 'asistente'
);
CREATE INDEX IF NOT EXISTS idx_uso_agente_person_dia ON uso_agente(person_id, creado_en);

-- One row per call an OUTSIDE caller (today, only the local MCP server, body/mcp.py) made against
-- the tool registry (BODY-MCP-LOCAL-1, ORCH-CARLOS-DELEGATES-TIER-1-1 ruling 5): the tool NAME, the
-- UTC time and the caller id only -- never its params or its result, so this row can never carry a
-- health figure or anything the person typed.
CREATE TABLE IF NOT EXISTS uso_herramienta_externa (
    id          INTEGER PRIMARY KEY,
    person_id   INTEGER NOT NULL REFERENCES person(id),
    herramienta TEXT NOT NULL,
    llamada_en  TEXT NOT NULL,
    caller      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_uso_herramienta_externa_person ON uso_herramienta_externa(person_id);

-- Prices are DATA, seeded empty -- never invented (amendment 5: nothing is costed at 0 because
-- its price is missing; an unpriced model falls back to the count breaker instead).
-- `desde` (BODY-MODELOS-ESTANDAR-1 decision 2) makes a price DATED: a row applies from its date
-- until the next row's date for the same (proveedor, modelo, tipo) -- one column, so it can never
-- leave a gap or an overlap the way a desde/hasta pair could.
CREATE TABLE IF NOT EXISTS precio_modelo (
    proveedor            TEXT NOT NULL,
    modelo               TEXT NOT NULL,
    tipo                 TEXT NOT NULL CHECK (tipo IN ('entrada', 'salida', 'cache_lectura', 'cache_escritura')),
    desde                TEXT NOT NULL DEFAULT '2000-01-01',
    micro_usd_por_millon INTEGER NOT NULL,
    PRIMARY KEY (proveedor, modelo, tipo, desde)
);

-- Per-person overrides of the daily ceilings, both nullable (NULL = use the env default).
CREATE TABLE IF NOT EXISTS tope_agente (
    person_id        INTEGER PRIMARY KEY REFERENCES person(id),
    diario_micro_usd INTEGER,
    conteo_diario    INTEGER
);

-- A signed-in session (Cuenta Duna, wave 8). Only a hash of the session token lives here -- the
-- token itself is never stored.
CREATE TABLE IF NOT EXISTS sesion (
    id_hash      TEXT PRIMARY KEY,
    person_id    INTEGER NOT NULL REFERENCES person(id),
    cuenta_sid   TEXT,                  -- Cuenta's ID token `sid`, so back-channel logout can find this row
    auth_time    TEXT,                  -- ISO UTC, from the ID token's `auth_time`; NULL = stale (BODY-BORRAR-REAUTH-1)
    created_at   TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    expires_at   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sesion_cuenta_sid ON sesion(cuenta_sid);
CREATE INDEX IF NOT EXISTS idx_sesion_person_id ON sesion(person_id);

-- One Cuenta sign-in attempt, minutes long and single use. Keyed by a hash of the `flujo` cookie
-- value the browser carries -- like the session token above, neither the cookie value nor the
-- OAuth `state` it stores is kept in the clear.
CREATE TABLE IF NOT EXISTS inicio_sesion (
{_INICIO_SESION_COLUMNS}
);

-- Every back-channel logout `jti` ever accepted, kept until its own `exp` so a replay is refused
-- even across a restart (cuenta-duna-v1's back-channel logout check `jti`).
CREATE TABLE IF NOT EXISTS logout_jti (
    jti TEXT PRIMARY KEY,
    exp INTEGER NOT NULL
);

-- One accepted consent text, by version, per person (sensitive-data amendment rule 6).
CREATE TABLE IF NOT EXISTS consentimiento (
    id          INTEGER PRIMARY KEY,
    person_id   INTEGER NOT NULL REFERENCES person(id),
    version     TEXT NOT NULL,
    accepted_at TEXT NOT NULL,
    UNIQUE (person_id, version)
);

-- Each hosted person's Garmin token, encrypted at rest (BODY-GARMIN-HOST-1). ultimo_error holds
-- an error CLASS name only (e.g. 'NotSignedIn'), never a message. backfill_hasta (BODY-PRIMER-
-- PULL-1) is the oldest day --backfill has already attempted for this person; NULL = not started.
-- BODY-SYNC-VIVO-ESTADO-1 ruling 1: three more UTC-ISO columns, nullable, read and written only
-- through body/garmin_cuenta.py (the module that owns this table). ultimo_intento_en is every
-- attempt, success or not; reintentar_despues_de is the backoff a failed attempt may set (ruling
-- 2), NULL meaning "no need to wait"; reloj_sincronizo_en is the watch's own last-contact instant
-- with Garmin (ruling 4), never a figure.
CREATE TABLE IF NOT EXISTS garmin_cuenta (
    person_id           INTEGER PRIMARY KEY REFERENCES person(id),
    token_cifrado       BLOB NOT NULL,
    nonce               BLOB NOT NULL,
    conectado_en        TEXT NOT NULL,
    ultimo_error        TEXT,
    backfill_hasta      TEXT,
    ultimo_intento_en   TEXT,
    reintentar_despues_de TEXT,
    reloj_sincronizo_en TEXT
);

-- BODY-DESPENSA-LLAVE-1: each person's OWN Hogar reader key (Main's despensa-v1 contract, section
-- 2b -- "each person holds their own reader key... never one server-wide key"), encrypted at rest
-- through body/garmin_cuenta.py's own cifrar/descifrar (ruling 2: the same AES-256-GCM primitive,
-- a different associated-data string, never a second scheme or a second key). ultimo_error holds
-- an HTTP status or Hogar's own `error` string CODE only, never a body or the key. estado_en is
-- NULL until the first result (`marcar`) sets it -- every call to `marcar` updates it, so it also
-- doubles as "this person's own last sync attempt, whatever its outcome" (BODY-DESPENSA-LECTOR-1
-- ruling 5a's own hourly throttle reads it, never a second timestamp column). completa_en is the
-- UTC date of this person's own last FULL pantry read (no `desde`) -- ruling 2's "one full read
-- per day", added by BODY-DESPENSA-LECTOR-1. reintentar_despues_de mirrors garmin_cuenta's own
-- backoff column, set only from a 503's own Retry-After and honoured before the next try; cleared
-- by any OTHER outcome (`marcar`'s own default). Read and written ONLY through
-- body/despensa_llave.py, the one module that owns this table.
CREATE TABLE IF NOT EXISTS despensa_llave (
    person_id      INTEGER PRIMARY KEY REFERENCES person(id),
    llave_cifrada  BLOB NOT NULL,
    nonce          BLOB NOT NULL,
    guardada_en    TEXT NOT NULL,
    estado         TEXT NOT NULL DEFAULT 'sin_probar'
                       CHECK (estado IN ('sin_probar', 'conectada', 'rechazada', 'sin_respuesta')),
    estado_en      TEXT,
    ultimo_error   TEXT,
    completa_en    TEXT,
    reintentar_despues_de TEXT,
    -- BODY-DESPENSA-ENVIO-1 ruling 2: the person's own choice, read/written only through
    -- body/despensa_llave.py's establecer_proponer -- whether a meal naming pantry products is
    -- proposed to Hogar at all. Default on: proposing is the point of saving a reader key.
    proponer       INTEGER NOT NULL DEFAULT 1 CHECK (proponer IN (0, 1)),
    -- BODY-DESPENSA-EN-CASA-1 ruling 5: the tier of the key making the read, from Hogar's own
    -- `llave_permiso` (GET /api/hogar/despensa) or set directly by a 403/201 on a write. NULL =
    -- not known yet. Reset to NULL whenever a new key is saved (`guardar`'s own contract).
    nivel          TEXT CHECK (nivel IN ('lectura', 'escritura'))
);

-- BODY-DESPENSA-ENVIO-1 ruling 1, reshaped by BODY-DESPENSA-EN-CASA-1 ruling 3 for apply-at-once:
-- the outbox of pantry draw-downs a logged meal makes to Hogar (despensa-v1 section 4b v3) -- read
-- and written only through body/despensa_envio.py. No literal person_id (reached through
-- comida_id -> comida.person_id, like comida_producto). `origen_id` is a random token minted per
-- row, never derived from comida_id (SQLite can reuse a deleted rowid) -- it is also Hogar's own
-- idempotency key AND the PUT/DELETE path segment, so it is never reused once minted. `accion` is
-- what Body still owes Hogar for this row's CURRENT content, acted on only while estado is
-- 'pendiente'; `aplicar` is whether that POST/PUT asks Hogar to apply the cut now (false for a
-- description-only estimate, or after a 403 lectura fallback). `lineas_json` holds `usados`,
-- `no_en_despensa_json` holds `no_en_despensa` (manual, non-despensa product lines -- ruling 2's
-- "what the meal used that matched no pantry item"). `ultimo_error` holds a CODE only, never a
-- body. `estado`/`estado_hogar`/'retenida'/'pasada' (as a value of `origen`) are kept in the CHECK
-- below so a row written before this ruling still satisfies it (history is never cut); new code
-- never writes 'enviada', 'retenida' or 'pasada' again. `aplicadas`/`por_revisar_json`/
-- `posible_doble`/`enlace`/`cambio_items_json`/`cerrada_estado` are Hogar's own outcome fields,
-- NULL until known.
CREATE TABLE IF NOT EXISTS comida_despensa_envio (
    id            INTEGER PRIMARY KEY,
    comida_id     INTEGER NOT NULL REFERENCES comida(id),
    revision      INTEGER NOT NULL,
    origen_id     TEXT NOT NULL UNIQUE,
    origen        TEXT NOT NULL CHECK (origen IN ('comida', 'pasada')),
    estado        TEXT NOT NULL CHECK (estado IN (
        'pendiente', 'enviada', 'rechazada', 'retenida',
        'aplicada', 'propuesta', 'decide_en_hogar', 'cerrada_en_hogar', 'deshecha'
    )),
    accion        TEXT NOT NULL DEFAULT 'post' CHECK (accion IN ('post', 'put', 'delete')),
    aplicar       INTEGER NOT NULL DEFAULT 0 CHECK (aplicar IN (0, 1)),
    estimado      INTEGER NOT NULL DEFAULT 0 CHECK (estimado IN (0, 1)),
    compartida    INTEGER NOT NULL DEFAULT 0 CHECK (compartida IN (0, 1)),
    lineas_json   TEXT NOT NULL,
    no_en_despensa_json TEXT NOT NULL DEFAULT '[]',
    comida_txt    TEXT NOT NULL,
    momento       TEXT NOT NULL,
    propuesta_id  TEXT,
    estado_hogar  TEXT CHECK (estado_hogar IN ('pendiente', 'aplicada', 'descartada', 'vencida')),
    aplicadas     INTEGER,
    por_revisar_json TEXT,
    posible_doble INTEGER CHECK (posible_doble IN (0, 1)),
    enlace        TEXT,
    cambio_items_json TEXT,
    cerrada_estado TEXT,
    intentos      INTEGER NOT NULL DEFAULT 0,
    ultimo_error  TEXT,
    creada_en     TEXT NOT NULL,
    enviada_en    TEXT,
    consultada_en TEXT,
    actualizada_en TEXT,
    UNIQUE (comida_id, revision)
);
CREATE INDEX IF NOT EXISTS idx_comida_despensa_envio_comida ON comida_despensa_envio(comida_id);
CREATE INDEX IF NOT EXISTS idx_comida_despensa_envio_estado ON comida_despensa_envio(estado);

-- BODY-DESPENSA-TUMBA-1 (BODY-DESPENSA-DESHACER-DURABLE-1-INV's own finding, ORCH-CARLOS-DELEGATES-
-- TIER-1-1): a meal fully deleted whose cut was already LIVE at Hogar leaves no comida_despensa_envio
-- row behind (it is FK'd to the comida row that is about to disappear too) -- this table is the
-- durable, person-scoped pointer that survives the delete, so the drain (body/despensa_envio.py's
-- procesar_pendientes) can retry the one DELETE Hogar still owes an answer to until it gets one,
-- instead of a single best-effort call that a down Hogar simply lost. Person-scoped like
-- despensa_llave above (never a hogar_id -- the DELETE goes out with the person's OWN key, exactly
-- as before). No meal text, no item, no quantity: this row is a pointer to Hogar's own proposal,
-- nothing about what was eaten. `origen_id` is the SAME token comida_despensa_envio minted for that
-- row -- Hogar's own idempotency key and DELETE path segment. `dia` is the deleted meal's own day,
-- kept only so a later visible flag can place it (BODY-DESPENSA-TUMBA-AVISO-1). `estado` turns
-- 'perdida' after 14 days still 'pendiente' (ruling 4) and is never sent again.
CREATE TABLE IF NOT EXISTS despensa_tumba (
    id            INTEGER PRIMARY KEY,
    person_id     INTEGER NOT NULL REFERENCES person(id),
    origen_id     TEXT NOT NULL UNIQUE,
    dia           TEXT NOT NULL,
    estado        TEXT NOT NULL DEFAULT 'pendiente' CHECK (estado IN ('pendiente', 'perdida')),
    intentos      INTEGER NOT NULL DEFAULT 0,
    ultimo_error  TEXT,
    creada_en     TEXT NOT NULL,
    actualizada_en TEXT
);
CREATE INDEX IF NOT EXISTS idx_despensa_tumba_person_estado ON despensa_tumba(person_id, estado);

-- A proposal the assistant made: nothing on the target changes until the person taps Aplicar in
-- the chat (agent-capabilities-v1 section 2 + amendment 1, BODY-ASISTENTE-PROPUESTAS-1).
CREATE TABLE IF NOT EXISTS propuesta_agente (
{_PROPUESTA_AGENTE_COLUMNS}
);
CREATE INDEX IF NOT EXISTS idx_propuesta_agente_conv ON propuesta_agente(conversacion_id);
CREATE INDEX IF NOT EXISTS idx_propuesta_agente_person ON propuesta_agente(person_id);

-- One device key per linked PC, carrying explicit scopes (BODY-DISPOSITIVO-1). Only the key's
-- sha256 hex ever reaches this table -- the plain key is shown once, at creation, and never again.
CREATE TABLE IF NOT EXISTS dispositivo (
    id          INTEGER PRIMARY KEY,
    person_id   INTEGER NOT NULL REFERENCES person(id),
    nombre      TEXT NOT NULL,
    token_hash  TEXT NOT NULL UNIQUE,
    alcances    TEXT NOT NULL,
    creado_en   TEXT NOT NULL,
    usado_en    TEXT,
    revocado_en TEXT
);
CREATE INDEX IF NOT EXISTS idx_dispositivo_person ON dispositivo(person_id);

-- One row per source per person: a generic import-status table (ORCH-CARLOS-DELEGATES-TIER-1-1
-- ruling 3), written by body/desplazamiento_import.py for its one source today
-- ('personal:commute-diario.csv') -- read later by the Tendencias freshness line and a
-- per-source delete (BODY-DESPLAZAMIENTO-3), and reusable by a future shift-import flag.
-- `ultimo_error` holds a reason CLASS only, never a figure or a date.
CREATE TABLE IF NOT EXISTS fuente_importacion (
    person_id       INTEGER NOT NULL REFERENCES person(id),
    fuente          TEXT NOT NULL,
    primer_dia      TEXT,
    ultimo_dia      TEXT,
    computed_at     TEXT,
    dias            INTEGER,
    importado_at    TEXT,
    ultimo_error    TEXT,
    ultimo_error_at TEXT,
    PRIMARY KEY (person_id, fuente)
);

-- One figure a person has chosen to share with one household, with its own history (hogar-v1:
-- "sharing is per figure, chosen by its owner, and can be withdrawn"; BODY-HOGAR-COMPARTIR-1).
-- Withdrawing sets withdrawn_at rather than deleting the row, so the person can see what they
-- shared and when; re-sharing inserts a NEW row. hogar_id is TEXT, matching goal.hogar_id and
-- hogar_miembro.hogar_id (body/household.py's Household.id is also typed str).
CREATE TABLE IF NOT EXISTS figura_compartida (
    id           INTEGER PRIMARY KEY,
    person_id    INTEGER NOT NULL REFERENCES person(id),
    metric_key   TEXT NOT NULL REFERENCES metric_def(key),
    hogar_id     TEXT NOT NULL,
    shared_at    TEXT NOT NULL,
    withdrawn_at TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_figura_compartida_activa
    ON figura_compartida (person_id, metric_key, hogar_id) WHERE withdrawn_at IS NULL;

-- Wave 9 (BODY-EXPERIMENTOS-ESQUEMA-1): experimento, moment and experimento_registro. See the
-- _EXPERIMENTO_COLUMNS/_MOMENT_COLUMNS/_EXPERIMENTO_REGISTRO_COLUMNS comments above for why.
CREATE TABLE IF NOT EXISTS moment (
{_MOMENT_COLUMNS}
);
CREATE INDEX IF NOT EXISTS idx_moment_person ON moment(person_id);

-- BODY-COMIDA-1: one meal, grouping its own `ingesta` rows (one per nutrient) under one
-- description and time. Additive, reversible (ruling 1): ts_local/descripcion are nullable --
-- "sometime that day", or no words at all -- and nothing here is backfilled from existing
-- `ingesta` rows, which keep comida_id NULL and stay valid on their own.
CREATE TABLE IF NOT EXISTS comida (
    id          INTEGER PRIMARY KEY,
    person_id   INTEGER NOT NULL REFERENCES person(id),
    day         TEXT NOT NULL,
    ts_local    TEXT,
    descripcion TEXT,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    -- BODY-HOGAR-ESCRIBE-1-W ruling 3: the clave the person named this meal's own moment, if any --
    -- nullable, additive; NULL means "derive it from ts_local", like before this column existed.
    momento     TEXT,
    -- BODY-DESPENSA-EN-CASA-1 ruling 1: where the meal was made. 1 = cooked at home, 0 = bought /
    -- restaurant, NULL = not stated -- every existing row stays NULL, never backfilled.
    en_casa     INTEGER CHECK (en_casa IN (0, 1)),
    -- BODY-DESPENSA-EN-CASA-1 ruling 1b: a meal logged by Hogar itself (POST /api/hogar/registrar,
    -- pantry already drawn down there) never echoes back to Hogar through despensa_envio -- NULL
    -- for every meal Body itself originates. origen_ref is Hogar's own `ref` for that act, when it
    -- sent one.
    origen      TEXT CHECK (origen IN ('hogar')),
    origen_ref  TEXT
);
CREATE INDEX IF NOT EXISTS idx_comida_person_dia ON comida(person_id, day);

-- BODY-PROTEINA-1: one row per thing eaten or drunk, keyed by a metric_def key marked `agregado =
-- 'suma_ingesta'` (protein_g today; calories or water later are rows here too, never new tables).
-- The day's total is DERIVED by the one writer (db.registrar_ingesta/corregir_ingesta/
-- borrar_ingesta) into daily_metric, source 'self' -- never written directly by anything else.
-- ts_local is the moment eaten, or NULL for "sometime that day"; descripcion is the person's own
-- words, kept like moment.note, never printed or logged. comida_id (BODY-COMIDA-1, nullable, no
-- CASCADE -- db.borrar_comida deletes its children itself) links one of several amounts of the
-- SAME meal together; a row with comida_id NULL is a standalone entry, its own one-item "meal".
CREATE TABLE IF NOT EXISTS ingesta (
    id          INTEGER PRIMARY KEY,
    person_id   INTEGER NOT NULL REFERENCES person(id),
    day         TEXT NOT NULL,
    ts_local    TEXT,
    metric_key  TEXT NOT NULL REFERENCES metric_def(key),
    amount      REAL NOT NULL CHECK (amount > 0),
    estimado    INTEGER NOT NULL DEFAULT 0 CHECK (estimado IN (0, 1)),
    descripcion TEXT,
    comida_id   INTEGER REFERENCES comida(id),
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ingesta_person_dia ON ingesta(person_id, day);

-- BODY-COMIDA-COMPARTIDA-1: a shared meal is a LINK only -- comida_compartida names who cooked it,
-- for which household and when; the actual words and amounts live on each eater's own
-- comida_compartida_porcion row below (ruling 2). hogar_id matches figura_compartida.hogar_id and
-- hogar_miembro.hogar_id (TEXT, body/household.py's Household.id). origen/origen_ref let a caller
-- outside Body (the future Hogar product, through body/comida_compartida.py's one entry point)
-- retry safely: the same (origen, origen_ref) always resolves to the SAME row, never a second one.
CREATE TABLE IF NOT EXISTS comida_compartida (
    id              INTEGER PRIMARY KEY,
    hogar_id        TEXT NOT NULL,
    autor_person_id INTEGER NOT NULL REFERENCES person(id),
    day             TEXT NOT NULL,
    ts_local        TEXT,
    origen          TEXT NOT NULL,
    origen_ref      TEXT,
    created_at      TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_comida_compartida_origen
    ON comida_compartida (origen, origen_ref) WHERE origen_ref IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_comida_compartida_autor ON comida_compartida(autor_person_id);

-- BODY-COMIDA-COMPARTIDA-1: one row per EATER of a shared meal, including the author's own (ruling
-- 3: applied at once, estado='aplicada'). descripcion is prefilled from the author's own words but
-- is this eater's own from then on (ruling 6: "each eater's applied row is their own"). nutrientes
-- is a JSON object, metric_key -> amount, for THIS eater's own portion -- never the whole meal's
-- total. comida_id links to that eater's own `comida` row only once they have applied it (NULL
-- while pendiente, and NULL again if that comida is later removed -- ruling 6's "orphan-safe", so
-- this row is never left pointing at a comida that no longer exists).
CREATE TABLE IF NOT EXISTS comida_compartida_porcion (
    id                   INTEGER PRIMARY KEY,
    -- Nullable, not NOT NULL: BODY-COMIDA-COMPARTIDA-1 ruling 6 orphan-safes an applied portion to
    -- NULL when its author's account (and so the parent) is deleted -- this eater's own comida_id
    -- stays, only the link goes.
    comida_compartida_id INTEGER REFERENCES comida_compartida(id),
    person_id            INTEGER NOT NULL REFERENCES person(id),
    descripcion          TEXT,
    porcion_texto        TEXT,
    nutrientes           TEXT NOT NULL,
    estado               TEXT NOT NULL DEFAULT 'pendiente'
                         CHECK (estado IN ('pendiente', 'aplicada', 'descartada')),
    comida_id            INTEGER REFERENCES comida(id),
    decided_at           TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_comida_compartida_porcion_unica
    ON comida_compartida_porcion (comida_compartida_id, person_id);
CREATE INDEX IF NOT EXISTS idx_comida_compartida_porcion_person
    ON comida_compartida_porcion (person_id, estado);

-- BODY-COMIDA-COMPARTIDA-1 ruling 1: whether this person currently wants a household member's
-- shared meal to reach them -- OFF by default, the same per-person, per-household, withdrawable
-- shape figura_compartida above already uses (a sibling table, since a feature consent has no
-- metric_key to hang off figura_compartida's own CHECK/FK). The only module that reads or writes
-- this table is body/compartir.py, the same ownership rule figura_compartida's own comment states.
CREATE TABLE IF NOT EXISTS consentimiento_comida_compartida (
    id           INTEGER PRIMARY KEY,
    person_id    INTEGER NOT NULL REFERENCES person(id),
    hogar_id     TEXT NOT NULL,
    granted_at   TEXT NOT NULL,
    withdrawn_at TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_consentimiento_comida_compartida_activa
    ON consentimiento_comida_compartida (person_id, hogar_id) WHERE withdrawn_at IS NULL;

-- BODY-NUTRIENTE-OBJETIVO-1: a daily target for one of the eight `suma_ingesta` keys, additive and
-- generic over all of them (never one hardcoded to protein). A changed target is a NEW row, so
-- history stays: the target for a day is the row with the latest start_day <= day; a same-day
-- change replaces that day's row (the primary key covers it). 'off' ends a target from that day
-- on. kind 'per_kg' resolves against the person's own latest body_weight_kg (never guessed);
-- caffeine_mg/alcohol_g are LIMITS (sentido 'como_maximo'), never amounts to reach -- the person
-- sets every value, Body never invents one (ORCH-CARLOS-DELEGATES-TIER-1-1).
CREATE TABLE IF NOT EXISTS nutrient_target (
    person_id  INTEGER NOT NULL REFERENCES person(id),
    metric_key TEXT NOT NULL REFERENCES metric_def(key),
    start_day  TEXT NOT NULL,
    kind       TEXT NOT NULL CHECK (kind IN ('absolute', 'per_kg', 'off')),
    amount     REAL CHECK (amount IS NULL OR amount > 0),
    sentido    TEXT NOT NULL CHECK (sentido IN ('al_menos', 'como_maximo')),
    created_at TEXT NOT NULL,
    PRIMARY KEY (person_id, metric_key, start_day),
    CHECK ((kind = 'off' AND amount IS NULL) OR (kind != 'off' AND amount IS NOT NULL))
);

CREATE TABLE IF NOT EXISTS experimento (
{_EXPERIMENTO_COLUMNS}
);
CREATE INDEX IF NOT EXISTS idx_experimento_person ON experimento(person_id);

CREATE TABLE IF NOT EXISTS experimento_registro (
{_EXPERIMENTO_REGISTRO_COLUMNS}
);
CREATE INDEX IF NOT EXISTS idx_experimento_registro_person ON experimento_registro(person_id);

-- BODY-PLAN-ESQUEMA-1: the plan's own parts, each a child row under horizonte_goal_id (a
-- milestone goal, never a second container of its own) -- see the column constants above.
-- BODY-PLAN-FASES-2: horizonte_fase is created FIRST, so horizonte_regla's own fase_id column
-- (below) can reference it.
CREATE TABLE IF NOT EXISTS horizonte_fase (
{_HORIZONTE_FASE_COLUMNS}
);
CREATE INDEX IF NOT EXISTS idx_horizonte_fase_goal ON horizonte_fase(horizonte_goal_id);
CREATE INDEX IF NOT EXISTS idx_horizonte_fase_person ON horizonte_fase(person_id);

CREATE TABLE IF NOT EXISTS horizonte_regla (
{_HORIZONTE_REGLA_COLUMNS}
);
CREATE INDEX IF NOT EXISTS idx_horizonte_regla_goal ON horizonte_regla(horizonte_goal_id);
CREATE INDEX IF NOT EXISTS idx_horizonte_regla_person ON horizonte_regla(person_id);

CREATE TABLE IF NOT EXISTS horizonte_semana (
{_HORIZONTE_SEMANA_COLUMNS}
);
CREATE INDEX IF NOT EXISTS idx_horizonte_semana_goal ON horizonte_semana(horizonte_goal_id);
CREATE INDEX IF NOT EXISTS idx_horizonte_semana_person ON horizonte_semana(person_id);

CREATE TABLE IF NOT EXISTS horizonte_meta_semanal (
{_HORIZONTE_META_SEMANAL_COLUMNS}
);
CREATE INDEX IF NOT EXISTS idx_horizonte_meta_semanal_goal ON horizonte_meta_semanal(horizonte_goal_id);
CREATE INDEX IF NOT EXISTS idx_horizonte_meta_semanal_person ON horizonte_meta_semanal(person_id);
CREATE UNIQUE INDEX IF NOT EXISTS idx_horizonte_meta_semanal_vigente
    ON horizonte_meta_semanal(horizonte_goal_id, week_start, medida) WHERE vigente = 1;

CREATE TABLE IF NOT EXISTS horizonte_checkpoint (
{_HORIZONTE_CHECKPOINT_COLUMNS}
);
CREATE INDEX IF NOT EXISTS idx_horizonte_checkpoint_goal ON horizonte_checkpoint(horizonte_goal_id);
CREATE INDEX IF NOT EXISTS idx_horizonte_checkpoint_person ON horizonte_checkpoint(person_id);

-- BODY-ENTRENO-BLOQUE-TIPO-1 ruling 1 (ORCH-CARLOS-DELEGATES-TIER-1-1, Carlos's own choice,
-- relayed by the desk: "Just A, whatever we need later."): the training-block TYPE vocabulary,
-- data like period_kind below -- a block's own per-muscle targets (horizonte_meta_musculo) move
-- week by week according to this row's progresion_json, read by ONE interpreter of a small
-- closed set of `modo` values (db.factor_bloque_tipo) -- a fifth type later is one row and two
-- i18n strings, never a code branch. nombre_i18n is an i18n key ("bloque_tipo." + clave), so
-- es/en strings live in the catalogues, the same convention metric_def/period_kind use. Placed
-- here, after every horizonte_* table rather than beside horizonte_fase: a test fixture
-- (tests/test_plan_esquema.py's `_pre_fases_schema`) splices db.SCHEMA's own text to rebuild the
-- shape main had right before BODY-PLAN-FASES-2, between that slice's own two markers -- a table
-- that sits inside that span would vanish from the "older" fixture along with horizonte_fase,
-- even though this slice's own goal.bloque_tipo column (added via _GOAL_COLUMNS, outside that
-- span) would still reference it.
CREATE TABLE IF NOT EXISTS bloque_tipo (
    clave           TEXT PRIMARY KEY,
    nombre_i18n     TEXT NOT NULL,
    progresion_json TEXT NOT NULL CHECK (json_valid(progresion_json)),
    version         INTEGER NOT NULL DEFAULT 1,
    activo          INTEGER NOT NULL DEFAULT 1 CHECK (activo IN (0, 1)),
    orden           INTEGER NOT NULL
);

-- BODY-PERIODO-1: a kind the person can mark across days (illness, travel, injury) so a baseline's
-- usual range and an experiment's counted days leave those days out, never re-weight them. Seeded
-- with 'malestar', 'viaje', 'lesion', 'molestia' below -- a kind added later is a row here, never a
-- code change; its label is shown through "periodo.kind." + key in body/i18n/*.json, the same
-- convention metric_def's own key already uses for "metric." + key.
-- BODY-PLAN-FASES-4 ruling 1: two properties of a kind, as DATA, read by db.dias_marcados,
-- db.zonas_en_recuperacion and herramientas._limitaciones_abiertas instead of a hardcoded 'lesion'
-- string -- excluye_del_rango (does this kind's days leave the person's own 30-day usual range?)
-- and lleva_zona (can this kind carry a limited body part that lightens the next training read?).
CREATE TABLE IF NOT EXISTS period_kind (
    key               TEXT PRIMARY KEY,
    sort_order        INTEGER NOT NULL,
    excluye_del_rango INTEGER NOT NULL DEFAULT 1 CHECK (excluye_del_rango IN (0, 1)),
    lleva_zona        INTEGER NOT NULL DEFAULT 0 CHECK (lleva_zona IN (0, 1))
);

-- One row per marked stretch of days. end_day NULL = still open -- an open period counts through
-- today in the person's own zone (db.dias_marcados). note is the person's own words, kept like
-- moment.note and ingesta.descripcion -- never printed, logged or exported off the PC.
CREATE TABLE IF NOT EXISTS period (
    id         INTEGER PRIMARY KEY,
    person_id  INTEGER NOT NULL REFERENCES person(id),
    kind       TEXT NOT NULL REFERENCES period_kind(key),
    start_day  TEXT NOT NULL,
    end_day    TEXT,
    note       TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    -- BODY-LESION-ZONA-1 ruling 1: the body part(s) this period limits, a JSON list of
    -- anatomia.CATEGORIA_ENUM words -- NULL for "no part named" (every period before this slice,
    -- and a malestar/viaje period that never needs one). Validated in Python (_validar_zonas
    -- below), the same division of labour kind's own period_kind FK already draws.
    zonas      TEXT CHECK (zonas IS NULL OR json_valid(zonas)),
    -- BODY-REVISION-DIA-PERIODO-1 ruling 2: the day Hoy's own "still going?" nudge was last
    -- answered "Still going" -- NULL means never asked (or asked, then the kind/start_day/note/
    -- zonas changed since, which never touches this column, so a correction never resets it).
    -- Read against today's own date plus the versioned threshold (body/rutas/hoy.py's
    -- PERIODO_SIGUE_MODELO) to decide whether the nudge is due again; never backfilled.
    sigue_preguntado_en TEXT,
    CHECK (end_day IS NULL OR end_day >= start_day)
);
CREATE INDEX IF NOT EXISTS idx_period_person ON period(person_id);

-- BODY-PLAN-FASES-5 (ORCH-CARLOS-DELEGATES-TIER-1-1): one row per exercise of a session that
-- loaded an open injury/molestia zona (period_kind.lleva_zona=1), carrying how it actually felt --
-- real sensations, never advice (Carlos, relayed by the desk 2026-11-19: "next week ... we'll get
-- into detail into my sensations"). sets_source/sets_source_id name the same activity composite
-- key workout_set/activity_detail already use; ejercicio is the set's own exercise name verbatim
-- (never re-typed), zona is the anatomia.CATEGORIA_ENUM word that matched the open period's own
-- zonas (db.zonas_en_recuperacion). dolor_durante/dolor_despues/dolor_manana are each 0-10 or
-- unanswered (NULL); UNIQUE below makes a second save for the same exercise an edit, never a
-- second row. movimiento is the person's own words -- never logged, exported or sent to a model
-- provider, the same promise period.note already keeps.
CREATE TABLE IF NOT EXISTS entreno_dolor (
    id                   INTEGER PRIMARY KEY,
    person_id            INTEGER NOT NULL REFERENCES person(id),
    day                  TEXT NOT NULL,
    sets_source          TEXT NOT NULL,
    sets_source_id       TEXT NOT NULL,
    ejercicio            TEXT NOT NULL,
    zona                 TEXT NOT NULL,
    dolor_durante        INTEGER CHECK (dolor_durante IS NULL OR
                                        (dolor_durante BETWEEN 0 AND 10)),
    dolor_despues        INTEGER CHECK (dolor_despues IS NULL OR
                                        (dolor_despues BETWEEN 0 AND 10)),
    movimiento           TEXT,
    dolor_manana         INTEGER CHECK (dolor_manana IS NULL OR
                                        (dolor_manana BETWEEN 0 AND 10)),
    manana_registrado_en TEXT,
    creado_en            TEXT NOT NULL,
    UNIQUE (person_id, sets_source, sets_source_id, ejercicio)
);
CREATE INDEX IF NOT EXISTS idx_entreno_dolor_person_dia ON entreno_dolor(person_id, day);

-- BODY-PARTIDO-2 (ORCH-CARLOS-DELEGATES-TIER-1-1, ruling 1, option A value-keyed): a person's own
-- set of post-session check-in questions, one row per (person_id, tipo, nombre_norm) -- the
-- matched default (body/checkin_sesion.py's own set_para) copied in on first save, later editable
-- (a later slice). tipo is the session's own Garmin type; nombre_norm is entreno_sesion's own
-- folded name, used to tell apart Garmin's generic 'other' bucket (a basketball game and a yoga
-- class share no real type code otherwise, entreno_sesion.py's own ruling 4 reasoning). tipo_pregunta
-- and origen are validated in Python (body/checkin_sesion.py, body/db.py's own writer below), never
-- a CHECK -- ruling 1(a): a CHECK enumerating kinds costs a table rebuild per new kind, the same
-- reasoning practicas ruling B already gave for entreno_dolor's own neighbor.
CREATE TABLE IF NOT EXISTS set_pregunta (
    id          INTEGER PRIMARY KEY,
    person_id   INTEGER NOT NULL REFERENCES person(id),
    tipo        TEXT NOT NULL,
    nombre_norm TEXT NOT NULL,
    creado_en   TEXT NOT NULL,
    UNIQUE (person_id, tipo, nombre_norm)
);
CREATE INDEX IF NOT EXISTS idx_set_pregunta_person ON set_pregunta(person_id);

-- One question of a set, in order. clave is the shared question-bank key (ruling 2: the SAME
-- clave for "sensacion" across every sport, so a later slice can compare preparation across
-- sports). texto holds the question's own i18n KEY when origen='defecto' (resolved through t() at
-- render, so language follows the person), the person's own literal wording when origen='persona'
-- (a later slice; never written here). opciones_json is a list of {"clave","texto"} for
-- opcion_unica only (ruling 1(b): a stable key, never display text) -- NULL for escala/si_no,
-- whose own option labels are fixed UI strings, not per-question data.
CREATE TABLE IF NOT EXISTS set_pregunta_item (
    id              INTEGER PRIMARY KEY,
    set_pregunta_id INTEGER NOT NULL REFERENCES set_pregunta(id),
    orden           INTEGER NOT NULL,
    clave           TEXT NOT NULL,
    tipo_pregunta   TEXT NOT NULL,
    texto           TEXT NOT NULL,
    opciones_json   TEXT CHECK (opciones_json IS NULL OR json_valid(opciones_json)),
    origen          TEXT NOT NULL,
    UNIQUE (set_pregunta_id, clave)
);
CREATE INDEX IF NOT EXISTS idx_set_pregunta_item_set ON set_pregunta_item(set_pregunta_id);

-- One person's own answer to one question of one session -- the session key is exactly
-- entreno_dolor's own (person_id, sets_source, sets_source_id). valor is the chosen option's own
-- `clave` (opcion_unica), the integer 1-5 as text (escala), or "si"/"no" (si_no) -- never display
-- text (ruling 1(b)). UNIQUE makes a re-save an upsert, one row per question, the entreno_dolor
-- precedent (ruling 3's own "editing later is the same form prefilled"). No FK to set_pregunta_item:
-- the stable `pregunta_clave` is the join key, so an answer still reads back even if the person's
-- own set is edited later (a later slice).
CREATE TABLE IF NOT EXISTS set_pregunta_respuesta (
    id              INTEGER PRIMARY KEY,
    person_id       INTEGER NOT NULL REFERENCES person(id),
    sets_source     TEXT NOT NULL,
    sets_source_id  TEXT NOT NULL,
    pregunta_clave  TEXT NOT NULL,
    valor           TEXT NOT NULL,
    creado_en       TEXT NOT NULL,
    actualizado_en  TEXT NOT NULL,
    UNIQUE (person_id, sets_source, sets_source_id, pregunta_clave)
);
CREATE INDEX IF NOT EXISTS idx_set_pregunta_respuesta_sesion
    ON set_pregunta_respuesta(person_id, sets_source, sets_source_id);

-- BODY-RECUPERACION-1: see _RECUPERACION_ACTIVIDAD_COLUMNS above for why.
CREATE TABLE IF NOT EXISTS recuperacion_actividad (
{_RECUPERACION_ACTIVIDAD_COLUMNS}
);
CREATE INDEX IF NOT EXISTS idx_recuperacion_actividad_person ON recuperacion_actividad(person_id);

-- BODY-TURNO-FC-1: see _TURNO_FC_COLUMNS above for why.
CREATE TABLE IF NOT EXISTS turno_fc (
{_TURNO_FC_COLUMNS}
);
CREATE INDEX IF NOT EXISTS idx_turno_fc_person ON turno_fc(person_id);

-- BODY-CHECKIN-1: a 10-second self-report -- mood, energy, stress_felt, each 1-5 -- on waking or
-- after a shift. One row per check-in (several a day are separate readings, ruling 1, never
-- summed); the day's own chart/trend value is the LATEST reading of the day, written to
-- daily_metric through db.crear_checkin/borrar_checkin's own recompute, the same set_metric-based
-- template db.registrar_ingesta/borrar_ingesta use for a SUM (see _recalcular_checkin_dia below).
-- momento is a short key validated in CODE (body/agente/herramientas.py's MOMENTOS_CHECKIN), never
-- a DB CHECK, so a new moment word is a code change, not a migration.
CREATE TABLE IF NOT EXISTS checkin (
    id           INTEGER PRIMARY KEY,
    person_id    INTEGER NOT NULL REFERENCES person(id),
    day          TEXT NOT NULL,
    ts_local     TEXT,
    momento      TEXT NOT NULL,
    mood         INTEGER,
    energy       INTEGER,
    stress_felt  INTEGER,
    created_at   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_checkin_person_dia ON checkin(person_id, day);

-- Ruling 2's own note table, private by default (BODY-CHECKIN-1 ruling 4, the strictest privacy
-- level -- see body/privacidad.py): never read by any assistant tool, in-app or MCP, never in
-- vida-v1 or any export, never shared with a household. id is set EQUAL to its sibling checkin.id
-- on insert (never autoincrement), so a note is found by its own check-in's id with no foreign-key
-- column -- ruling 2's column list has none. A check-in with no note given has no row here at all.
CREATE TABLE IF NOT EXISTS checkin_nota (
    id         INTEGER PRIMARY KEY,
    person_id  INTEGER NOT NULL REFERENCES person(id),
    day        TEXT NOT NULL,
    ts_local   TEXT,
    momento    TEXT,
    nota       TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_checkin_nota_person_dia ON checkin_nota(person_id, day);

-- BODY-HOGAR-REGISTRAR-IDEMPOTENTE-1: one row per (writer, idempotency key) an outside app sent
-- alongside a write it wants to be able to retry safely -- generic over every outside writer
-- (today only 'hogar'), never a column added to the target table itself. `ref` is the writer's own
-- opaque id for the act, never a health figure. Widen the `origen` CHECK later through the same
-- guarded table-rebuild pattern propuesta_agente's own CHECK already uses, when a second outside
-- writer exists.
CREATE TABLE IF NOT EXISTS escritura_externa (
    person_id    INTEGER NOT NULL REFERENCES person(id),
    origen       TEXT NOT NULL CHECK (origen IN ('hogar')),
    ref          TEXT NOT NULL CHECK (length(ref) BETWEEN 1 AND 128),
    herramienta  TEXT NOT NULL,
    propuesta_id INTEGER REFERENCES propuesta_agente(id),
    creada_en    TEXT NOT NULL,
    PRIMARY KEY (person_id, origen, ref)
);

-- BODY-HISTORIA-VIDA-1 (ORCH-CARLOS-DELEGATES-TIER-1-1 ruling A/B): a practice is what the watch
-- data SHOWS the person did, kept apart from a habit (what they COMMIT to) -- body/practicas.py is
-- the only module that reads or writes this table. No CHECK on `fuente` or `origen` (ruling B: a
-- CHECK enumerating kinds costs a table rebuild per new kind, propuesta_agente.accion needed
-- fourteen) -- both are validated in Python, in body/practicas.py. `titulo` is the person's own
-- words, or the assistant's, proposed and accepted -- never a hardcoded habit name.
CREATE TABLE IF NOT EXISTS practica (
    id               INTEGER PRIMARY KEY,
    person_id        INTEGER NOT NULL REFERENCES person(id),
    titulo           TEXT NOT NULL,
    fuente           TEXT NOT NULL,
    regla_json       TEXT NOT NULL,
    meta_dias_semana INTEGER NOT NULL DEFAULT 5,
    origen           TEXT NOT NULL,
    creada_en        TEXT NOT NULL,
    archivada_en     TEXT
);
CREATE INDEX IF NOT EXISTS idx_practica_person ON practica(person_id);

-- BODY-HISTORIA-VIDA-LUGARES-1: nothing Lugares did not send, no names, no coordinates -- ref/
-- starts_at/ends_at are its own trip id and the two dates body/lugares.py's sincronizar() already
-- validated. Replaced whole, per person, on every successful sync (a trip missing from a later
-- answer is gone).
CREATE TABLE IF NOT EXISTS viaje_lugares (
    person_id  INTEGER NOT NULL REFERENCES person(id),
    ref        TEXT NOT NULL,
    starts_at  TEXT NOT NULL,
    ends_at    TEXT NOT NULL,
    fetched_at TEXT NOT NULL,
    PRIMARY KEY (person_id, ref)
);

-- One row per person: the last sync attempt and the last one that actually succeeded. motivo is
-- the error's own class only (never a body or a token) -- 'red' (network), 'formato' (malformed
-- body) or the wire's own `motivo` string (token_invalido/rango_invalido/vida_no_configurado).
CREATE TABLE IF NOT EXISTS lugares_sync (
    person_id  INTEGER PRIMARY KEY REFERENCES person(id),
    intento_at TEXT NOT NULL,
    ok_at      TEXT,
    motivo     TEXT
);

-- BODY-MINUTO-ANALISIS-6-ALTITUD ruling 1 (ORCH-CARLOS-DELEGATES-TIER-1-1, second stage of
-- BODY-MINUTO-ANALISIS-4-INV): an altitude and dates only -- no coordinates, no place name column.
-- es_casa=1 is one of this person's own HOME stretches (a move is a new home row); es_casa=0 is a
-- STAY away from it. Home rows never overlap each other, nor do stay rows overlap each other
-- (validated in Python, body/db.py's own validar_altitud_sin_solape -- a cross-table overlap
-- between a home row and a stay row is fine, even expected: the stay happens WHILE away from
-- home). end_day NULL means still current. viaje_ref is a Lugares trip's own opaque ref, carried
-- only when this stay belongs to one -- never a coordinate, never a place name; fuente='lugares'
-- is reserved for that future writer (not built by this slice) and is never produced today.
CREATE TABLE IF NOT EXISTS altitud_estancia (
    id         INTEGER PRIMARY KEY,
    person_id  INTEGER NOT NULL REFERENCES person(id),
    es_casa    INTEGER NOT NULL CHECK (es_casa IN (0, 1)),
    start_day  TEXT NOT NULL,
    end_day    TEXT,
    altitud_m  INTEGER NOT NULL CHECK (altitud_m BETWEEN -500 AND 9000),
    fuente     TEXT NOT NULL CHECK (fuente IN ('manual', 'asistente', 'lugares')),
    viaje_ref  TEXT,
    creado_en  TEXT NOT NULL,
    CHECK (end_day IS NULL OR start_day <= end_day)
);
CREATE INDEX IF NOT EXISTS idx_altitud_estancia_person ON altitud_estancia(person_id);

-- BODY-COMIDA-PRODUCTO-1: a product Body knows, nutrition kept ONCE per product (Carlos's own
-- idea, 2026-11-23: a grocery receipt fills Hogar's pantry, and "same will then serve as meals in
-- the body app to store it easily, because we can have all the info from the start" -- the
-- pantry read itself is BODY-COMIDA-PRODUCTO-2-DESPENSA, this schema is shaped for it, unfilled
-- this slice.
--
-- Ownership (CORRECTED by the orchestrator from the INV's design, so one person's own typed
-- product never leaks across a household): a 'manual' product -- typed by hand, this slice's only
-- origin -- belongs to the person who typed it (person_id); a 'despensa' product (the next slice)
-- belongs to the household it came from (hogar_id, body/household.py's Household.id) -- never
-- both, never neither (the CHECK below). Every READ of products goes through the one function in
-- body/productos.py that scopes to the signed-in person's own manual products plus their active
-- household's (household.household_of) -- never a raw SELECT anywhere else.
--
-- nombre_es/nombre_en/alias/marca/tamano_neto/tamano_unidad/codigo_barras/en_despensa/
-- comprado_en/sincronizado_en are the despensa-v1 shape, kept here unfilled for the next slice; a
-- manual product (this slice) sets `nombre` (and, optionally, marca/tamano_neto/tamano_unidad)
-- only.
CREATE TABLE IF NOT EXISTS producto (
    id              INTEGER PRIMARY KEY,
    person_id       INTEGER REFERENCES person(id),
    hogar_id        TEXT,
    origen          TEXT NOT NULL CHECK (origen IN ('manual', 'despensa')),
    origen_ref      TEXT,
    nombre          TEXT NOT NULL,
    nombre_es       TEXT,
    nombre_en       TEXT,
    alias           TEXT,
    marca           TEXT,
    tamano_neto     REAL,
    tamano_unidad   TEXT CHECK (tamano_unidad IN ('g', 'ml', 'unidad')),
    codigo_barras   TEXT,
    en_despensa     INTEGER NOT NULL DEFAULT 0 CHECK (en_despensa IN (0, 1)),
    comprado_en     TEXT,
    sincronizado_en TEXT,
    created_at      TEXT NOT NULL,
    CHECK ((person_id IS NOT NULL) + (hogar_id IS NOT NULL) = 1)
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_producto_origen_ref
    ON producto (origen, hogar_id, origen_ref) WHERE origen_ref IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_producto_person ON producto(person_id);
CREATE INDEX IF NOT EXISTS idx_producto_hogar ON producto(hogar_id);

-- One nutrient figure per product, kept ONCE -- never re-estimated per meal. `basis` is how
-- `amount_per` reads (100g/100ml/one unidad); `fuente` is where it came from. A later value for
-- the same (producto_id, metric_key) REPLACES the old one (body/productos.py's own upsert).
CREATE TABLE IF NOT EXISTS producto_nutricion (
    id          INTEGER PRIMARY KEY,
    producto_id INTEGER NOT NULL REFERENCES producto(id),
    metric_key  TEXT NOT NULL REFERENCES metric_def(key),
    amount_per  REAL NOT NULL CHECK (amount_per > 0),
    basis       TEXT NOT NULL CHECK (basis IN ('100g', '100ml', 'unidad')),
    fuente      TEXT NOT NULL CHECK (fuente IN ('etiqueta', 'consulta', 'estimado'))
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_producto_nutricion_unica
    ON producto_nutricion (producto_id, metric_key);

-- One line of a meal naming a product and a portion -- additive beside `ingesta`'s own computed
-- amounts; body/db.py's own _crear_comida_tx/corregir_comida write both in the same transaction.
-- No literal person_id (ruling 6): reached through comida_id -> comida.person_id, the same
-- by-hand pattern body/privacidad.py already uses for comida_compartida's own autor_person_id.
CREATE TABLE IF NOT EXISTS comida_producto (
    id          INTEGER PRIMARY KEY,
    comida_id   INTEGER NOT NULL REFERENCES comida(id),
    producto_id INTEGER NOT NULL REFERENCES producto(id),
    cantidad    REAL NOT NULL CHECK (cantidad > 0),
    unidad      TEXT NOT NULL CHECK (unidad IN ('g', 'ml', 'unidad')),
    created_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_comida_producto_comida ON comida_producto(comida_id);
CREATE INDEX IF NOT EXISTS idx_comida_producto_producto ON comida_producto(producto_id);
"""

# (key, label, unit, better, kind). 'estimated' = computed by Body, shown with «≈» and "how I calculate it".
METRIC_DEFS = [
    ("readiness", "Readiness", "pts", "higher", "estimated"),
    ("resting_hr", "Resting heart rate", "bpm", "lower"),
    ("hrv_last_night", "HRV (last night avg)", "ms", "higher"),
    ("hrv_weekly_avg", "HRV (7-day avg)", "ms", "higher"),
    ("sleep_minutes", "Sleep", "min", "higher"),
    ("sleep_score", "Sleep score", "pts", "higher"),
    ("stress_avg", "Average stress", "pts", "lower"),
    ("body_battery_high", "Body Battery high", "pts", "higher"),
    ("body_battery_low", "Body Battery low", "pts", "higher"),
    ("body_battery_wake", "Body Battery at wake", "pts", "higher"),
    ("steps", "Steps", "steps", "higher"),
    ("active_kcal", "Active calories", "kcal", "neutral"),
    ("intensity_minutes", "Intensity minutes", "min", "higher"),
    ("sleep_need_min", "Sleep need (Garmin)", "min", "neutral"),
    ("sleep_deep_min", "Deep sleep", "min", "higher"),
    ("sleep_light_min", "Light sleep", "min", "neutral"),
    ("sleep_rem_min", "REM sleep", "min", "higher"),
    ("sleep_awake_min", "Awake during sleep", "min", "lower"),
    ("body_battery_sleep_charge", "Body Battery charged overnight", "pts", "higher"),
    ("respiration_awake", "Breathing rate (awake)", "brpm", "neutral"),
    ("high_stress_min", "High stress time", "min", "lower"),
    ("vo2max", "VO2 max", "ml/kg/min", "higher"),
    ("vo2max_cycling", "VO2 max (cycling)", "ml/kg/min", "higher"),
    ("fitness_age", "Fitness age", "years", "lower"),
    # BODY-ENTRENO-SUENO-STORE-1: sleep SpO2/respiration, parsed by BODY-ENTRENO-SUENO-PARSE-1 into
    # DayData fields of the same name (not DayData.metrics -- save_day reads them separately below).
    # No single "better" direction for a breathing rate, only a normal band -- "neutral", like
    # active_kcal. No screen shows these yet.
    ("sleep_spo2_avg", "Blood oxygen at night (avg)", "%", "higher"),
    ("sleep_respiration_avg", "Breathing at night (avg)", "brpm", "neutral"),
    ("sleep_respiration_low", "Breathing at night (low)", "brpm", "neutral"),
    ("sleep_respiration_high", "Breathing at night (high)", "brpm", "neutral"),
    # BODY-SUENO-FC-1 (ORCH-CARLOS-DELEGATES-TIER-1-1 rulings 1, 6): the sleep-window heart rate
    # itself, derived from minute data -- 'estimated' like readiness, since Body computes both,
    # Garmin's API writes neither. 'lower' for both: a lower sleeping heart rate reads as more
    # rested, the same word this app already uses for resting_hr.
    ("sleep_hr_avg", "Sleeping heart rate", "bpm", "lower", "estimated"),
    ("sleep_hr_min", "Lowest sleeping heart rate", "bpm", "lower", "estimated"),
]
METRIC_DEFS = [d if len(d) == 5 else (*d, "measured") for d in METRIC_DEFS]
METRIC_DEFS = [d if len(d) == 6 else (*d, "garmin") for d in METRIC_DEFS]

# Generic self-measured metric_def rows (BODY-ENTRENO-SCHEMA-1): no person's values, just the
# definitions a future tool slice can write to. Labels are added to body/i18n/*.json by that
# tool slice -- i18n is not in this slice's touches.
METRIC_DEFS += [
    ("flex_alcance_cm", "Flexibility reach", "cm", "lower", "measured", "self"),
    ("snoring_min", "Snoring", "min", "lower", "measured", "self"),
    # BODY-MEDIDA-PESO-1: weight and waist, both self-measured. 'neutral' -- whether weight should
    # go up or down is the person's own goal (a goal row), never this metric's own direction.
    ("body_weight_kg", "Weight", "kg", "neutral", "measured", "self"),
    ("waist_cm", "Waist", "cm", "neutral", "measured", "self"),
    # BODY-MEDIDA-CINTA-1 (ORCH-CARLOS-DELEGATES-TIER-1-1, Carlos relayed by the desk 25 Nov):
    # tape-measured circumferences, the same template as body_weight_kg/waist_cm above -- 'neutral'
    # for all eleven, since whether an arm or a waist should grow is the person's own goal, never
    # assumed here. A scale gives weight only; these are read with a tape every 2-4 weeks.
    ("arm_relaxed_left_cm", "Left arm, relaxed", "cm", "neutral", "measured", "self"),
    ("arm_relaxed_right_cm", "Right arm, relaxed", "cm", "neutral", "measured", "self"),
    ("arm_flexed_left_cm", "Left arm, flexed", "cm", "neutral", "measured", "self"),
    ("arm_flexed_right_cm", "Right arm, flexed", "cm", "neutral", "measured", "self"),
    ("chest_cm", "Chest", "cm", "neutral", "measured", "self"),
    ("hips_cm", "Hips", "cm", "neutral", "measured", "self"),
    ("thigh_left_cm", "Left thigh", "cm", "neutral", "measured", "self"),
    ("thigh_right_cm", "Right thigh", "cm", "neutral", "measured", "self"),
    ("calf_left_cm", "Left calf", "cm", "neutral", "measured", "self"),
    ("calf_right_cm", "Right calf", "cm", "neutral", "measured", "self"),
    ("neck_cm", "Neck", "cm", "neutral", "measured", "self"),
    # BODY-COMIDA-1-M fix 1: calories lead the intake catalogue -- this declaration order IS the
    # display order (db.INGESTA_METRIC_KEYS below reads it off, never a second hand-typed list),
    # so a reader's meal amounts show calories first, not whatever order the keys were added in.
    ("kcal", "Calories", "kcal", "neutral", "measured", "self", "suma_ingesta"),
    # BODY-PROTEINA-1: the first intake metric ADDED -- 'neutral' like weight, since whether to
    # raise or lower protein is the person's own goal, never assumed here. `agregado =
    # 'suma_ingesta'` marks it as derived from `ingesta` rows, not a single self-reported figure.
    ("protein_g", "Protein", "g", "neutral", "measured", "self", "suma_ingesta"),
    # BODY-COMIDA-1 (ORCH-CARLOS-DELEGATES-TIER-1-1 ruling 2): five more intake keys beside kcal
    # and protein_g, same `suma_ingesta` aggregation and `self` origin, 'neutral' direction (whether
    # to raise or lower any of these is the person's own goal, never assumed here). alcohol_g is
    # grams of PURE alcohol, not drinks or "units" -- those differ by country, grams do not.
    ("carbs_g", "Carbs", "g", "neutral", "measured", "self", "suma_ingesta"),
    ("fat_g", "Fat", "g", "neutral", "measured", "self", "suma_ingesta"),
    ("fiber_g", "Fiber", "g", "neutral", "measured", "self", "suma_ingesta"),
    ("water_ml", "Water", "ml", "neutral", "measured", "self", "suma_ingesta"),
    ("caffeine_mg", "Caffeine", "mg", "neutral", "measured", "self", "suma_ingesta"),
    ("alcohol_g", "Alcohol", "g", "neutral", "measured", "self", "suma_ingesta"),
    # BODY-AGUJETAS-1 (ORCH-CARLOS-DELEGATES-TIER-1-1 ruling 1): next-day muscle soreness, one key
    # per muscle GROUP, not a finer list -- 'neutral' (ruling 2): soreness is neither good nor bad,
    # it is the person's own read of the work a session gave that muscle.
    ("soreness_legs", "Soreness: legs", "of5", "neutral", "measured", "self"),
    ("soreness_glutes", "Soreness: glutes", "of5", "neutral", "measured", "self"),
    ("soreness_back", "Soreness: back", "of5", "neutral", "measured", "self"),
    ("soreness_chest", "Soreness: chest", "of5", "neutral", "measured", "self"),
    ("soreness_shoulders", "Soreness: shoulders", "of5", "neutral", "measured", "self"),
    ("soreness_arms", "Soreness: arms", "of5", "neutral", "measured", "self"),
    ("soreness_core", "Soreness: core", "of5", "neutral", "measured", "self"),
    # BODY-CHECKIN-1 ruling 1: mood/energy/stress_felt, each 1-5, same "of5" scale convention as
    # soreness above -- 'neutral' direction (none of the three is assumed good or bad in itself).
    # NOT suma_ingesta: several check-ins a day are separate readings, never summed; the day's
    # chart value is the LATEST one (CHECKIN_METRIC_KEYS below, recomputed by db.crear_checkin/
    # borrar_checkin), needing no new `agregado` value here.
    ("mood", "Mood", "of5", "neutral", "measured", "self"),
    ("energy", "Energy", "of5", "neutral", "measured", "self"),
    ("stress_felt", "Stress you felt", "of5", "neutral", "measured", "self"),
]
# ORCH-CARLOS-DELEGATES-TIER-1-1 rulings 1-2: the Personal desk's own daily commute summary
# (body/desplazamiento_import.py), origen 'vida' -- neither measured by the watch nor typed by the
# person. Direction neutral for all four: whether more or less of any of these is good is the
# person's own read, never assumed here. `vehicle_trips`' unit follows `steps`' own convention (a
# bare plural noun, the metric's own word) for a count with no further unit to show.
METRIC_DEFS += [
    ("vehicle_minutes", "Time in a vehicle", "min", "neutral", "measured", "vida"),
    ("vehicle_trips", "Vehicle trips", "trips", "neutral", "measured", "vida"),
    ("walking_minutes", "Walking minutes", "min", "neutral", "measured", "vida"),
    ("cycling_minutes", "Cycling minutes", "min", "neutral", "measured", "vida"),
]
# BODY-PROTEINA-1: a 7th field, `agregado` -- 'suma_ingesta' marks a key whose daily_metric value is
# the SUM of that day's `ingesta` rows, derived by db.registrar_ingesta/corregir_ingesta/
# borrar_ingesta, never set directly; None (padded here) for every other key, today's behaviour.
METRIC_DEFS = [d if len(d) == 7 else (*d, None) for d in METRIC_DEFS]

# BODY-COMIDA-1 ruling 2: every intake key, in catalogue order (the order METRIC_DEFS declares
# them) -- read off the live table instead of a second hand-typed list, the same template pattern
# as RANGOS_MEDIDA_PERSONAL below. body/agente/herramientas.py (the enum offered to the model) and
# body/rutas/hoy.py (a meal card's own amount order) both read this one constant.
INGESTA_METRIC_KEYS = tuple(d[0] for d in METRIC_DEFS if d[6] == "suma_ingesta")

# BODY-CHECKIN-1 ruling 1: the three check-in keys, in catalogue order -- excluded from
# SELF_METRIC_KEYS (body/agente/herramientas.py) since registrar_medida is not their writer;
# registrar_checkin is their one writer, through db.crear_checkin/borrar_checkin.
CHECKIN_METRIC_KEYS = ("mood", "energy", "stress_felt")

# BODY-MEDIDA-PESO-1: a plausible-range refusal for a self-measured figure prone to a typo (780
# instead of 78.0) -- keyed by metric key, not every self key: flex_alcance_cm and snoring_min have
# no such check. (min, max) inclusive; body/agente/herramientas.py's _registrar_medida reads this
# instead of an if-chain naming the two keys itself.
RANGOS_MEDIDA_PERSONAL = {
    "body_weight_kg": (20, 300),
    "waist_cm": (40, 200),
    # BODY-MEDIDA-CINTA-1 ruling 1: a typo guard, not a judgment -- wide enough for any adult limb.
    "arm_relaxed_left_cm": (15, 70),
    "arm_relaxed_right_cm": (15, 70),
    "arm_flexed_left_cm": (15, 70),
    "arm_flexed_right_cm": (15, 70),
    "chest_cm": (50, 200),
    "hips_cm": (50, 200),
    "thigh_left_cm": (25, 110),
    "thigh_right_cm": (25, 110),
    "calf_left_cm": (18, 70),
    "calf_right_cm": (18, 70),
    "neck_cm": (20, 70),
    # BODY-AGUJETAS-1 ruling 2: 0-5 inclusive for every soreness key.
    "soreness_legs": (0, 5),
    "soreness_glutes": (0, 5),
    "soreness_back": (0, 5),
    "soreness_chest": (0, 5),
    "soreness_shoulders": (0, 5),
    "soreness_arms": (0, 5),
    "soreness_core": (0, 5),
}

# BODY-AGUJETAS-1 ruling 2: a soreness reading is whole numbers only (0, 1, 2, 3, 4 or 5) -- keyed
# set, not every self key with a range: body_weight_kg/waist_cm keep a decimal.
# body/agente/herramientas.py's _registrar_medida reads this instead of naming the seven keys itself.
ENTEROS_MEDIDA_PERSONAL = frozenset({
    "soreness_legs", "soreness_glutes", "soreness_back", "soreness_chest",
    "soreness_shoulders", "soreness_arms", "soreness_core",
})

# BODY-PERIODO-1 ruling 1: kinds are DATA in period_kind, never code -- a kind added later is just
# a new row (and an i18n "periodo.kind.<key>" entry for its label).
# BODY-PLAN-FASES-4 ruling 1-2: (key, sort_order, excluye_del_rango, lleva_zona) in that order --
# 'molestia' (training through a mild issue) leaves days IN the usual range (excluye_del_rango=0)
# but still carries a zona, the same as 'lesion' (lleva_zona=1).
PERIOD_KINDS = [
    ("malestar", 0, 1, 0),
    ("viaje", 1, 1, 0),
    ("lesion", 2, 1, 1),
    ("molestia", 3, 0, 1),
]

# BODY-ENTRENO-BLOQUE-TIPO-1 ruling 1-2 (ORCH-CARLOS-DELEGATES-TIER-1-1, Carlos's own choice,
# relayed by the desk: "Just A, whatever we need later."): the four seeded types, data like
# PERIOD_KINDS above -- (clave, nombre_i18n, progresion_json, version, activo, orden). Each
# progresion is read by factor_bloque_tipo's own small closed set of `modo` values; a fifth type
# later is one more row here (and its own "bloque_tipo.<clave>" i18n entry), never a code branch.
BLOQUE_TIPOS = [
    # lineal: +5%/week, a deload (factor 0.6) every 4th week -- a plain linear progression, the
    # most common block shape, so it is the first row.
    ("lineal", "bloque_tipo.lineal",
     json.dumps({"modo": "lineal", "incremento_semana": 0.05, "descarga_cada": 4, "factor_descarga": 0.6}),
     1, 1, 0),
    # ondulante: a 3-week wave (100% / 85% / 110%) repeating between the same every-4th-week
    # deloads -- varies load week to week instead of only climbing.
    ("ondulante", "bloque_tipo.ondulante",
     json.dumps({"modo": "patron", "patron": [1.0, 0.85, 1.1], "descarga_cada": 4, "factor_descarga": 0.6}),
     1, 1, 1),
    # bloques: three named phases (accumulate/intensify/peak), their own factor read from the
    # goal's own horizonte_fase covering the week -- no deload concept of its own, phases carry it.
    ("bloques", "bloque_tipo.bloques", json.dumps({"modo": "fases", "por_fase": [1.15, 0.9, 0.7]}), 1, 1, 2),
    # mantenimiento: a flat 80% every week -- a deload/maintenance block, never climbing.
    ("mantenimiento", "bloque_tipo.mantenimiento", json.dumps({"modo": "plano", "factor": 0.8}), 1, 1, 3),
]

# BODY-PLAN-MOVER-1 ruling 2 (ORCH-CARLOS-DELEGATES-TIER-1-1): the five seeded reasons, data like
# PERIOD_KINDS/BLOQUE_TIPOS above -- (clave, nombre_i18n, orden, activo). A sixth reason later is
# one more row here (and its own "plan_cancelacion_motivo.<clave>" i18n entry), never a code
# branch.
PLAN_CANCELACION_MOTIVOS = [
    ("turno", "plan_cancelacion_motivo.turno", 0, 1),
    ("lesion", "plan_cancelacion_motivo.lesion", 1, 1),
    ("viaje", "plan_cancelacion_motivo.viaje", 2, 1),
    ("malestar", "plan_cancelacion_motivo.malestar", 3, 1),
    ("otro", "plan_cancelacion_motivo.otro", 4, 1),
]


def kind_excluye_del_rango(kind: str) -> bool:
    """BODY-PLAN-FASES-4 ruling 4: whether `kind` (any live PERIOD_KINDS row) leaves its days OUT of
    the person's own 30-day usual range -- read from the same seed list period_kind's own rows are
    built from, never a hardcoded kind string. Used only by screen text (asistente.py/hoy.py's own
    one-line note), never by dias_marcados/zonas_en_recuperacion themselves, which read the live
    period_kind row through periodos()'s own JOIN instead."""
    for k, _, excluye, _ in PERIOD_KINDS:
        if k == kind:
            return bool(excluye)
    return True

# BODY-MEDIDA-PESO-1-M2: how many decimals a metric's own figure, its "vs. tu historia"/"vs.
# anterior" difference and its normal-range legend show -- keyed by metric key, every key not
# listed keeps 0 (today's behaviour, unchanged). A whole number hides exactly the signal a
# self-measured key like weight or waist exists to show (muscle gain moves it a few tenths a week),
# so this is data next to the metric a new key can opt into, never an `if` naming the key in
# body/rutas/comun.py or body/rutas/tendencias.py.
DECIMALES_MEDIDA = {
    "body_weight_kg": 1,
    "waist_cm": 1,
    # BODY-MEDIDA-CINTA-1 ruling 1: the same one-decimal precision as waist_cm -- a tape reading
    # moves in tenths too.
    "arm_relaxed_left_cm": 1,
    "arm_relaxed_right_cm": 1,
    "arm_flexed_left_cm": 1,
    "arm_flexed_right_cm": 1,
    "chest_cm": 1,
    "hips_cm": 1,
    "thigh_left_cm": 1,
    "thigh_right_cm": 1,
    "calf_left_cm": 1,
    "calf_right_cm": 1,
    "neck_cm": 1,
}

DEFAULT_PERSON_ID = 1  # the local person's id; nowhere outside this module (local_person_id() is the seam)


def local_person_id(conn: sqlite3.Connection) -> int:
    """The person a local install (no Cuenta sign-in) resolves to -- the row init() used to ensure
    exists on every request. Since ensure_ready() (below) stopped re-running init() on every
    request (BODY-RENDIMIENTO-1), a local account deletion (privacidad.delete_person) can remove
    this row and nothing would otherwise recreate it before the next request needs it. SELECT
    first, INSERT only if absent, so the normal path (the row already exists) writes nothing."""
    row = conn.execute("SELECT 1 FROM person WHERE id = ?", (DEFAULT_PERSON_ID,)).fetchone()
    if row is None:
        with conn:
            conn.execute("INSERT OR IGNORE INTO person (id, display_name) VALUES (?, 'Me')", (DEFAULT_PERSON_ID,))
    return DEFAULT_PERSON_ID


def default_person_id() -> int:
    """The literal id a single-person install's one person row carries. The only seam that may
    name `DEFAULT_PERSON_ID` itself (tests/test_person_scope.py enforces it) -- a caller that needs
    it without writing (unlike local_person_id, which INSERTs when the row is absent; a read-only
    source connection, body/mudanza.py's own case, can never do that) goes through this instead."""
    return DEFAULT_PERSON_ID


def registrar_uso_herramienta_externa(conn: sqlite3.Connection, person_id: int, herramienta: str,
                                       caller: str) -> None:
    """One audit row for one call an outside caller made against the tool registry
    (BODY-MCP-LOCAL-1): the tool's own name, the UTC time, and who called -- never the call's
    params or its result, so this can never carry a health figure (ORCH-CARLOS-DELEGATES-TIER-1-1
    ruling 5)."""
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with conn:
        conn.execute(
            "INSERT INTO uso_herramienta_externa (person_id, herramienta, llamada_en, caller) "
            "VALUES (?, ?, ?, ?)",
            (person_id, herramienta, now, caller),
        )


def marcar_aplicada_via(conn: sqlite3.Connection, propuesta_id: int, via: str) -> None:
    """Ties a proposal's row to its own outside apply, called ONLY after `agente_propuestas.aplicar`
    has already marked it 'aplicada' (BODY-MCP-APLICAR-1, ORCH-CARLOS-DELEGATES-TIER-1-1 ruling 4;
    `via = 'hogar'` added by BODY-HOGAR-ESCRIBE-1 ruling 1): the panel's own "applied by your
    personal assistant" / "Applied from Hogar" label. Never set for an apply through Body's own
    web route. `via` is trusted to be one of the column's own CHECK values -- the same contract
    every other direct UPDATE in this module keeps with its own CHECK-constrained column."""
    with conn:
        conn.execute("UPDATE propuesta_agente SET aplicada_via = ? WHERE id = ?", (via, propuesta_id))


def marcar_aplicada_via_mcp(conn: sqlite3.Connection, propuesta_id: int) -> None:
    """Thin caller over `marcar_aplicada_via`, kept for every existing call site (body/mcp.py,
    body/rutas/mcp_remoto.py) -- neither is this slice's to widen."""
    marcar_aplicada_via(conn, propuesta_id, "mcp")


def buscar_escritura_externa(conn: sqlite3.Connection, person_id: int, origen: str, ref: str) -> sqlite3.Row | None:
    """BODY-HOGAR-REGISTRAR-IDEMPOTENTE-1 ruling 2: the lookup an outside write makes, keyed by its
    own (person, origen, ref), before calling its tool at all -- found means a previous call under
    this exact key already wrote, and the caller answers 'ya_estaba' instead of writing again."""
    return conn.execute(
        "SELECT herramienta, propuesta_id FROM escritura_externa WHERE person_id = ? AND origen = ? AND ref = ?",
        (person_id, origen, ref),
    ).fetchone()


def registrar_escritura_externa(conn: sqlite3.Connection, person_id: int, origen: str, ref: str,
                                 herramienta: str, propuesta_id: int) -> None:
    """Ruling 2: written only once the tool's own proposal has already been applied -- a failed or
    refused write never reaches this call, so the same ref may be retried safely."""
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with conn:
        conn.execute(
            "INSERT INTO escritura_externa (person_id, origen, ref, herramienta, propuesta_id, creada_en) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (person_id, origen, ref, herramienta, propuesta_id, now),
        )


def connect(path: Path | None = None) -> sqlite3.Connection:
    config.ensure_home()
    conn = sqlite3.connect(path or config.DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    # A reader that collides with the pull's or the assistant's write used to fail immediately
    # (SQLite's default busy behaviour): wait up to 5s for the writer to finish instead
    # (BODY-RENDIMIENTO-1, BODY-RENDIMIENTO-OBS-1). Stores nothing in the file; not a journal-mode
    # change.
    conn.execute("PRAGMA busy_timeout = 5000")
    # BODY-PERIODO-1: id(conn) is only ever reused once the earlier Connection it named has been
    # closed and garbage-collected, so purging _PERIODOS_CACHE's entries for this (possibly
    # reused) id here, before anything can read through this brand-new connection, means a cache
    # hit can only ever be this same connection's own earlier read -- never a ghost from one that
    # died. No SQL runs for this -- a plain dict scan.
    for k in [k for k in _PERIODOS_CACHE if k[0] == id(conn)]:
        del _PERIODOS_CACHE[k]
    return conn


# BODY-SUENO-INICIO-2 ruling 1: the one literal for `despertar_correccion`'s own columns, read by
# both the live CREATE (`_migrate` below) and the guarded rebuild (`_rebuild_despertar_correccion_
# table`) -- never two copies that could drift, the same convention _GOAL_CHECK_COLUMNS above
# already uses for a table whose own CREATE lives inside SCHEMA's f-string instead.
_DESPERTAR_CORRECCION_COLUMNS = (
    "id INTEGER PRIMARY KEY, "
    "person_id INTEGER NOT NULL REFERENCES person(id), "
    "day TEXT NOT NULL, "
    "tipo TEXT NOT NULL CHECK (tipo IN ('sueno', 'levantado', 'dormido')), "
    "hora_local TEXT NOT NULL, "
    "dia_offset INTEGER NOT NULL DEFAULT 0 CHECK (dia_offset IN (-1, 0)), "
    "modelo_version TEXT, "
    "origen TEXT NOT NULL CHECK (origen IN ('persona', 'asistente')), "
    "creada_en TEXT NOT NULL, "
    "UNIQUE (person_id, day, tipo), "
    "CHECK (tipo = 'dormido' OR dia_offset = 0)"
)


def _migrate(conn: sqlite3.Connection) -> None:
    cols = {r[1] for r in conn.execute("PRAGMA table_info(metric_def)")}
    if cols and "kind" not in cols:
        conn.execute("ALTER TABLE metric_def ADD COLUMN kind TEXT NOT NULL DEFAULT 'measured'")
    if cols and "origen" not in cols:
        conn.execute(
            "ALTER TABLE metric_def ADD COLUMN origen TEXT NOT NULL DEFAULT 'garmin' "
            "CHECK (origen IN ('garmin', 'self', 'vida'))"
        )
    if cols and "agregado" not in cols:
        conn.execute(
            "ALTER TABLE metric_def ADD COLUMN agregado TEXT CHECK (agregado IN ('suma_ingesta') OR agregado IS NULL)"
        )
    if _table_exists(conn, "metric_def") and _metric_def_needs_vida_rebuild(conn):
        _rebuild_metric_def_table(conn)
    ccols = {r[1] for r in conn.execute("PRAGMA table_info(conversacion_agente)")}
    if ccols and "origen" not in ccols:
        conn.execute(
            "ALTER TABLE conversacion_agente ADD COLUMN origen TEXT "
            "CHECK (origen IS NULL OR origen IN ('mcp', 'hogar'))"
        )
    # BODY-HOGAR-ESCRIBE-1 ruling 1: an install whose `origen` column already exists from before
    # this slice still carries the OLD CHECK (IN ('mcp') only) -- SQLite cannot ALTER an existing
    # CHECK, so this rebuilds the table the same guarded way metric_def/propuesta_agente's own CHECK
    # widenings already do, once origen itself is guaranteed to exist (the ALTER just above). Placed
    # here, before this function's first DML statement (the person/timezone UPDATE below) -- every
    # other `_rebuild_with_fk_off` call in this function runs with no transaction yet open; one
    # placed after that UPDATE would collide with the `BEGIN` that helper itself issues.
    if _table_exists(conn, "conversacion_agente") and _conversacion_agente_needs_hogar_rebuild(conn):
        _rebuild_conversacion_agente_table(conn)
    # BODY-TURNOS-DESHACER-LOTE-2 ruling 1: shift_batch.status gains 'undone', same guarded-rebuild
    # shape and the same "before this function's first DML statement" placement as the
    # conversacion_agente rebuild just above -- its own column copy reads `kind` defensively (that
    # column's own ALTER, further down this function, may not have run yet on an old database).
    if _table_exists(conn, "shift_batch") and _shift_batch_needs_undone_rebuild(conn):
        _rebuild_shift_batch_table(conn)
    # BODY-DESPENSA-EN-CASA-1 ruling 3: comida_despensa_envio.estado gains five values for the
    # apply-at-once outbox, same guarded-rebuild shape and "before this function's first DML
    # statement" placement as the two rebuilds just above -- `comida` references this table's
    # comida_id by FK the other way (comida_despensa_envio -> comida), so no foreign key points AT
    # this table and the rebuild is as safe here as anywhere else in this function.
    if _table_exists(conn, "comida_despensa_envio") and _comida_despensa_envio_needs_en_casa_rebuild(conn):
        _rebuild_comida_despensa_envio_table(conn)
    pcols = {r[1] for r in conn.execute("PRAGMA table_info(person)")}
    if pcols and "language" not in pcols:
        conn.execute("ALTER TABLE person ADD COLUMN language TEXT NOT NULL DEFAULT 'es'")
    if pcols and "cuenta_sub" not in pcols:
        conn.execute("ALTER TABLE person ADD COLUMN cuenta_sub TEXT")
    # ORCH-CARLOS-DELEGATES-TIER-1-1 ruling 1: NULL = "not read yet"; otherwise a JSON array of
    # the Duna product keys the person's own Cuenta account carries -- draws the "Duna ▾" menu
    # only, never who may sign in to Body (that stays `resolve_person`'s own `body in claim` check).
    if pcols and "duna_productos" not in pcols:
        conn.execute("ALTER TABLE person ADD COLUMN duna_productos TEXT")
    if pcols and "trabaja_turnos" not in pcols:
        conn.execute("ALTER TABLE person ADD COLUMN trabaja_turnos INTEGER CHECK (trabaja_turnos IN (0, 1))")
        # Backfill ONCE, inside this same branch (ruling (b)): it runs exactly when the column is
        # first added, never again, so a person who later answers "no" is never flipped back to 1
        # by a restart. Every person with a row in shift or shift_batch already has shift data,
        # which is Carlos's own Turnos exactly as today.
        conn.execute(
            "UPDATE person SET trabaja_turnos = 1 WHERE id IN ("
            "SELECT person_id FROM shift UNION SELECT person_id FROM shift_batch)"
        )
    if pcols:
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS person_cuenta_sub ON person(cuenta_sub) WHERE cuenta_sub IS NOT NULL"
        )
    conn.execute("UPDATE person SET timezone = 'America/Bogota' WHERE timezone = 'Europe/Madrid'")
    sescols = {r[1] for r in conn.execute("PRAGMA table_info(sesion)")}
    if sescols and "auth_time" not in sescols:
        conn.execute("ALTER TABLE sesion ADD COLUMN auth_time TEXT")
    scols = {r[1] for r in conn.execute("PRAGMA table_info(shift)")}
    if scols and "batch_id" not in scols:
        conn.execute("ALTER TABLE shift ADD COLUMN batch_id INTEGER REFERENCES shift_batch(id)")
    acols = {r[1] for r in conn.execute("PRAGMA table_info(ajuste_agente)")}
    if acols and "proveedor" not in acols:
        conn.execute("ALTER TABLE ajuste_agente ADD COLUMN proveedor TEXT")
    if acols and "aplicar_mcp" not in acols:
        conn.execute("ALTER TABLE ajuste_agente ADD COLUMN aplicar_mcp INTEGER NOT NULL DEFAULT 0")
    gcols = {r[1] for r in conn.execute("PRAGMA table_info(garmin_cuenta)")}
    if gcols and "backfill_hasta" not in gcols:
        conn.execute("ALTER TABLE garmin_cuenta ADD COLUMN backfill_hasta TEXT")
    # BODY-SYNC-VIVO-ESTADO-1 ruling 1: three more additive, nullable columns -- every existing
    # connected person reads as never-attempted (NULL) until their next pull, never backfilled.
    if gcols and "ultimo_intento_en" not in gcols:
        conn.execute("ALTER TABLE garmin_cuenta ADD COLUMN ultimo_intento_en TEXT")
    if gcols and "reintentar_despues_de" not in gcols:
        conn.execute("ALTER TABLE garmin_cuenta ADD COLUMN reintentar_despues_de TEXT")
    if gcols and "reloj_sincronizo_en" not in gcols:
        conn.execute("ALTER TABLE garmin_cuenta ADD COLUMN reloj_sincronizo_en TEXT")
    # BODY-DESPENSA-LECTOR-1: two more additive, nullable columns on despensa_llave -- every
    # existing saved key reads as "never a full read yet, no backoff" until its next sync.
    dlcols = {r[1] for r in conn.execute("PRAGMA table_info(despensa_llave)")}
    if dlcols and "completa_en" not in dlcols:
        conn.execute("ALTER TABLE despensa_llave ADD COLUMN completa_en TEXT")
    if dlcols and "reintentar_despues_de" not in dlcols:
        conn.execute("ALTER TABLE despensa_llave ADD COLUMN reintentar_despues_de TEXT")
    # BODY-DESPENSA-ENVIO-1 ruling 2: every existing saved key reads as "propose" (DEFAULT 1) once
    # this column exists, same as a fresh row would.
    if dlcols and "proponer" not in dlcols:
        conn.execute("ALTER TABLE despensa_llave ADD COLUMN proponer INTEGER NOT NULL DEFAULT 1 "
                     "CHECK (proponer IN (0, 1))")
    # BODY-DESPENSA-EN-CASA-1 ruling 5: the tier of the key, NULL until the next read/write tells it.
    if dlcols and "nivel" not in dlcols:
        conn.execute("ALTER TABLE despensa_llave ADD COLUMN nivel TEXT CHECK (nivel IN ('lectura', 'escritura'))")
    wscols = {r[1] for r in conn.execute("PRAGMA table_info(workout_set)")}
    if wscols and "excluded_by_person" not in wscols:
        conn.execute("ALTER TABLE workout_set ADD COLUMN excluded_by_person INTEGER NOT NULL DEFAULT 0 "
                     "CHECK (excluded_by_person IN (0, 1))")
    plcols = {r[1] for r in conn.execute("PRAGMA table_info(plan)")}
    if plcols and "ejercicios_json" not in plcols:
        conn.execute(
            "ALTER TABLE plan ADD COLUMN ejercicios_json TEXT "
            "CHECK (ejercicios_json IS NULL OR json_valid(ejercicios_json))"
        )
    # BODY-HOGAR-ESCRIBE-1 ruling 4: two more additive, nullable columns -- every existing plan row
    # reads as "no session note yet".
    if plcols and "nota_sesion" not in plcols:
        conn.execute("ALTER TABLE plan ADD COLUMN nota_sesion TEXT")
    if plcols and "nota_sesion_en" not in plcols:
        conn.execute("ALTER TABLE plan ADD COLUMN nota_sesion_en TEXT")
    # BODY-HOGAR-NOTA-SESION-GUARD-1 ruling 1: one more additive, nullable column, same CHECK-on-
    # ADD-COLUMN shape as workout_set.excluded_by_person above -- every existing plan row reads as
    # nota_sesion_origen NULL ("written for the person"), never backfilled.
    if plcols and "nota_sesion_origen" not in plcols:
        conn.execute(
            "ALTER TABLE plan ADD COLUMN nota_sesion_origen TEXT "
            "CHECK (nota_sesion_origen IS NULL OR nota_sesion_origen IN ('persona', 'hogar'))"
        )
    # BODY-PLAN-MOVER-1 ruling 1: four additive, nullable columns -- MOVE updates the row in place
    # (never a second record); the FIRST move keeps the original day/time in movido_desde_day/
    # movido_desde_time, a later move never overwrites that original pair. Every existing plan row
    # reads as never-moved (NULL), never backfilled.
    if plcols and "movido_desde_day" not in plcols:
        conn.execute("ALTER TABLE plan ADD COLUMN movido_desde_day TEXT")
    if plcols and "movido_desde_time" not in plcols:
        conn.execute("ALTER TABLE plan ADD COLUMN movido_desde_time TEXT")
    if plcols and "movido_en" not in plcols:
        conn.execute("ALTER TABLE plan ADD COLUMN movido_en TEXT")
    if plcols and "movido_origen" not in plcols:
        conn.execute(
            "ALTER TABLE plan ADD COLUMN movido_origen TEXT "
            "CHECK (movido_origen IS NULL OR movido_origen IN ('persona', 'hogar'))"
        )
    # BODY-PLAN-MOVER-1 ruling 2: three additive, nullable columns -- CANCEL sets the existing,
    # unwritten status='skipped' CHECK value (never widened) and records why. Run after
    # `plan_cancelacion_motivo` (cancelado_motivo's own REFERENCES target) already exists -- that
    # table is created in SCHEMA, above, executed in full before this function ever runs, the same
    # ordering BODY-ENTRENO-BLOQUE-TIPO-1's own goal.bloque_tipo ALTER relies on.
    if plcols and "cancelado_en" not in plcols:
        conn.execute("ALTER TABLE plan ADD COLUMN cancelado_en TEXT")
    if plcols and "cancelado_motivo" not in plcols:
        conn.execute("ALTER TABLE plan ADD COLUMN cancelado_motivo TEXT REFERENCES plan_cancelacion_motivo(clave)")
    if plcols and "cancelado_origen" not in plcols:
        conn.execute(
            "ALTER TABLE plan ADD COLUMN cancelado_origen TEXT "
            "CHECK (cancelado_origen IS NULL OR cancelado_origen IN ('persona', 'hogar'))"
        )
    # BODY-PLAN-ESQUEMA-1: two additive, nullable columns on old databases -- every existing goal
    # and experimento row reads as not-part-of-a-plan (NULL), never backfilled.
    goalcols = {r[1] for r in conn.execute("PRAGMA table_info(goal)")}
    if goalcols and "horizonte_goal_id" not in goalcols:
        conn.execute("ALTER TABLE goal ADD COLUMN horizonte_goal_id INTEGER REFERENCES goal(id)")
    # BODY-ENTRENO-BLOQUE-TIPO-1 ruling 3: a plain nullable ADD COLUMN, run after SCHEMA has
    # already created `bloque_tipo` (this column's own REFERENCES target) on this same init()
    # call -- every existing goal reads as bloque_tipo NULL ("no type"), never backfilled.
    if goalcols and "bloque_tipo" not in goalcols:
        conn.execute("ALTER TABLE goal ADD COLUMN bloque_tipo TEXT REFERENCES bloque_tipo(clave)")
    expcols = {r[1] for r in conn.execute("PRAGMA table_info(experimento)")}
    if expcols and "goal_id" not in expcols:
        conn.execute("ALTER TABLE experimento ADD COLUMN goal_id INTEGER REFERENCES goal(id)")
    sbcols = {r[1] for r in conn.execute("PRAGMA table_info(shift_batch)")}
    if sbcols and "kind" not in sbcols:
        conn.execute(
            "ALTER TABLE shift_batch ADD COLUMN kind TEXT NOT NULL DEFAULT 'import' "
            "CHECK (kind IN ('import', 'pattern'))"
        )
    # BODY-COMIDA-1 ruling 1: a plain nullable ADD COLUMN, run after SCHEMA has already created
    # `comida` (the column's own REFERENCES target) on this same init() call -- never backfilled,
    # so every existing ingesta row keeps comida_id NULL and stays valid.
    icols = {r[1] for r in conn.execute("PRAGMA table_info(ingesta)")}
    if icols and "comida_id" not in icols:
        conn.execute("ALTER TABLE ingesta ADD COLUMN comida_id INTEGER REFERENCES comida(id)")
    # BODY-HOGAR-ESCRIBE-1-W ruling 3: a plain nullable ADD COLUMN, like comida_id above -- every
    # existing comida row reads as momento NULL ("derive it from ts_local"), never backfilled.
    comcols = {r[1] for r in conn.execute("PRAGMA table_info(comida)")}
    if comcols and "momento" not in comcols:
        conn.execute("ALTER TABLE comida ADD COLUMN momento TEXT")
    # BODY-DESPENSA-EN-CASA-1 ruling 1/1b: three more additive, nullable columns -- every existing
    # comida row reads as en_casa/origen/origen_ref NULL ("not stated" / "not from Hogar"), never
    # backfilled.
    if comcols and "en_casa" not in comcols:
        conn.execute("ALTER TABLE comida ADD COLUMN en_casa INTEGER CHECK (en_casa IN (0, 1))")
    if comcols and "origen" not in comcols:
        conn.execute("ALTER TABLE comida ADD COLUMN origen TEXT CHECK (origen IN ('hogar'))")
    if comcols and "origen_ref" not in comcols:
        conn.execute("ALTER TABLE comida ADD COLUMN origen_ref TEXT")
    # BODY-LESION-ZONA-1 ruling 1: a plain nullable ADD COLUMN, like comida_id above -- every
    # existing period reads as zonas IS NULL ("no part named"), no data step.
    pecols = {r[1] for r in conn.execute("PRAGMA table_info(period)")}
    if pecols and "zonas" not in pecols:
        conn.execute("ALTER TABLE period ADD COLUMN zonas TEXT CHECK (zonas IS NULL OR json_valid(zonas))")
    # BODY-REVISION-DIA-PERIODO-1 ruling 3: a plain nullable ADD COLUMN, like zonas above -- every
    # existing period reads as sigue_preguntado_en NULL ("never asked"), no data step.
    if pecols and "sigue_preguntado_en" not in pecols:
        conn.execute("ALTER TABLE period ADD COLUMN sigue_preguntado_en TEXT")
    # BODY-PLAN-FASES-4 ruling 1: two additive columns on an old database -- every existing kind
    # (malestar/viaje/lesion) reads as excluye_del_rango=1 (today's exact behaviour, unchanged) and
    # lleva_zona=0 until the PERIOD_KINDS seed upsert below (in init()) sets lesion's own
    # lleva_zona=1, the same ON CONFLICT DO UPDATE sync sort_order already goes through.
    pkcols = {r[1] for r in conn.execute("PRAGMA table_info(period_kind)")}
    if pkcols and "excluye_del_rango" not in pkcols:
        conn.execute(
            "ALTER TABLE period_kind ADD COLUMN excluye_del_rango INTEGER NOT NULL DEFAULT 1 "
            "CHECK (excluye_del_rango IN (0, 1))"
        )
    if pkcols and "lleva_zona" not in pkcols:
        conn.execute(
            "ALTER TABLE period_kind ADD COLUMN lleva_zona INTEGER NOT NULL DEFAULT 0 "
            "CHECK (lleva_zona IN (0, 1))"
        )
    # BODY-ENTRENO-VINCULO-1 ruling 1: two additive columns on an old database -- every existing row
    # reads as unlinked (vinculo_manual NULL) and not-split (vinculo_separado 0), never backfilled.
    actcols = {r[1] for r in conn.execute("PRAGMA table_info(activity)")}
    if actcols and "vinculo_manual" not in actcols:
        conn.execute("ALTER TABLE activity ADD COLUMN vinculo_manual TEXT")
    if actcols and "vinculo_separado" not in actcols:
        conn.execute(
            "ALTER TABLE activity ADD COLUMN vinculo_separado INTEGER NOT NULL DEFAULT 0 "
            "CHECK (vinculo_separado IN (0, 1))"
        )
    # BODY-ENTRENO-EN-VIVO-1 ruling 1: two more additive columns on an old database -- every
    # existing row reads as estado_sesion='completa' (every row before this slice, and every
    # watch-synced row after it, IS a finished session) and plan_id NULL (no existing row carries
    # one), never backfilled. The partial unique index right after is the last-resort guard for
    # ruling 3 (one open session per person), the same shape idx_horizonte_meta_musculo_vigente
    # uses -- created here, never in SCHEMA's own executescript, for the same reason the comment
    # below gives: an old `activity` table has not gained the column yet when SCHEMA runs.
    if actcols and "estado_sesion" not in actcols:
        conn.execute(
            "ALTER TABLE activity ADD COLUMN estado_sesion TEXT NOT NULL DEFAULT 'completa' "
            "CHECK (estado_sesion IN ('en_curso', 'completa'))"
        )
    if actcols and "plan_id" not in actcols:
        conn.execute("ALTER TABLE activity ADD COLUMN plan_id INTEGER REFERENCES plan(id) ON DELETE SET NULL")
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_activity_en_curso_unica ON activity(person_id) "
        "WHERE estado_sesion = 'en_curso'"
    )
    # Never inside SCHEMA's own executescript (BODY-COMIDA-1): that script runs BEFORE this
    # function on every init() call, so an index on a column only THIS migration might still be
    # about to add would fail against an old `ingesta` table that has not been migrated yet.
    # Unconditional and idempotent: by this point the column exists either way (fresh SCHEMA or
    # the ALTER right above).
    conn.execute("CREATE INDEX IF NOT EXISTS idx_ingesta_comida ON ingesta(comida_id)")
    # Closes the gap the PK leaves open: SQLite treats each NULL start_local as distinct, so two off-day
    # rows for the same person and day do not collide on the primary key alone (BODY-TURNOS-IMPORT-OBS-1).
    # Never a DELETE here: on IntegrityError the table is left untouched and the missing index is reported
    # by body/shift_import.py, which refuses to confirm until it exists.
    try:
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_shift_slot ON shift (person_id, day, COALESCE(start_local, ''))"
        )
    except sqlite3.IntegrityError:
        pass
    # BODY-TENDENCIAS-RACHA-GRAFICO-1 ruling 1: the person's own chosen habit to compare the
    # strength-session study against -- one row per person, additive, no schema_version (the same
    # guarded-CREATE convention as every other step in this function). habit_id stays NULL for "no
    # floor" (an explicit pick, never the absence of a row); nothing ever deletes this row, so an
    # inactive or unreadable habit_id simply resolves to no floor at read time instead.
    conn.execute(
        "CREATE TABLE IF NOT EXISTS racha_piso ("
        "person_id INTEGER PRIMARY KEY REFERENCES person(id), "
        "habit_id INTEGER REFERENCES habit(id), "
        "updated_at TEXT NOT NULL)"
    )
    # BODY-HISTORIA-VIDA-2 ruling 4: a plain nullable ADD COLUMN, like comida_id above -- every
    # existing habit row reads as practica_id NULL ("not linked to any practice"), never
    # backfilled. Guarded the same way: a fresh database already has it through _HABIT_COLUMNS, so
    # this is a no-op there.
    hcols = {r[1] for r in conn.execute("PRAGMA table_info(habit)")}
    if hcols and "practica_id" not in hcols:
        conn.execute("ALTER TABLE habit ADD COLUMN practica_id INTEGER REFERENCES practica(id)")
    # BODY-PLAN-FASES-2 ruling 2: a plain nullable ADD COLUMN, like practica_id above -- every
    # existing rule row reads as fase_id NULL ("no phase"), never backfilled. SCHEMA's own
    # executescript (run just before this function, in init()) has already created horizonte_fase
    # by this point, so the FK this ALTER names always resolves.
    hrcols = {r[1] for r in conn.execute("PRAGMA table_info(horizonte_regla)")}
    if hrcols and "fase_id" not in hrcols:
        conn.execute("ALTER TABLE horizonte_regla ADD COLUMN fase_id INTEGER REFERENCES horizonte_fase(id)")
    # BODY-DESPERTAR-REAL-4 ruling 1 (ORCH-CARLOS-DELEGATES-TIER-1-1, Carlos's own ruling relayed
    # BODY-DESPERTAR-REAL-RULING): the person's own correction to one night, beside Garmin's own
    # sleep_session row, never a sibling column on it (BODY-DESPERTAR-REAL-1-INV: save_day's own
    # column-list INSERT OR REPLACE on sleep_session would blank a sibling column on the next
    # sync). Applied only with the person's own tap and undoable -- the same guarded-CREATE
    # convention as racha_piso above, additive, no schema_version. BODY-DESPERTAR-REAL-6A-R2
    # ruling 1 (ORCH-CARLOS-DELEGATES-TIER-1-1): the UNIQUE widens from (person_id, day) to
    # (person_id, day, tipo) -- a morning can hold BOTH a 'sueno' and a 'levantado' row (dozing is
    # sleep, a later rise is the real get-up time) -- through the guarded rebuild below.
    # BODY-SUENO-INICIO-2 ruling 1 (ORCH-CARLOS-DELEGATES-TIER-1-1): `tipo` widens again to add
    # 'dormido' (a claimed sleep START, strictly BEFORE Garmin's own recorded start -- the mirror
    # of 'sueno'/'levantado', both strictly after Garmin's own recorded end), and `dia_offset`
    # names which calendar day `hora_local` falls on relative to `day` (the WAKE day every tipo is
    # keyed by) -- 0 for every existing tipo, -1 only for a 'dormido' claim that falls the evening
    # BEFORE `day`. The trailing CHECK (not a Python guard) pins 'sueno'/'levantado' to
    # dia_offset = 0 at the schema level, so no future writer can drift it. `_DESPERTAR_CORRECCION_
    # COLUMNS` is the one literal both this live CREATE and `_rebuild_despertar_correccion_table`
    # below read, never two copies that could drift.
    conn.execute(f"CREATE TABLE IF NOT EXISTS despertar_correccion ({_DESPERTAR_CORRECCION_COLUMNS})")
    # BODY-SUENO-LLEGADA-1 ruling 1 (ORCH-CARLOS-DELEGATES-TIER-1-1, Carlos's own ruling relayed by
    # the desk): how long it takes Body to see that a night has ended, for multiple days running,
    # before he decides whether a bed-presence sensor is worth buying. One row per night that ever
    # arrived -- first write wins, never UPDATEd (body/db.py's own `registrar_llegada_sueno`, INSERT
    # OR IGNORE), so a refetch of the same night never moves its own first-seen instant. Additive,
    # no schema_version, the same guarded-CREATE convention as despertar_correccion above.
    conn.execute(
        "CREATE TABLE IF NOT EXISTS llegada_sueno ("
        "person_id INTEGER NOT NULL REFERENCES person(id), "
        "day TEXT NOT NULL, "
        "noche_fin TEXT, "
        "primera_llegada_en TEXT NOT NULL, "
        "reloj_en_llegada TEXT, "
        "via TEXT NOT NULL CHECK (via IN ('diaria', 'hoy', 'demanda', 'conectar')), "
        "PRIMARY KEY (person_id, day))"
    )
    # BODY-ENTRENO-BLOQUE-MUSCULO-1 ruling 1 (ORCH-CARLOS-DELEGATES-TIER-1-1): a training block's
    # own weekly target per muscle region -- a SIBLING of horizonte_meta_semanal, never a widening
    # of its `medida` vocabulary (region is a second dimension, week x region, not a metric).
    # `region` is trusted here: validated by the caller (horizonte.validar_region_musculo) before
    # any write reaches this table. A NULL fase_id applies to every week of the block; a row WITH a
    # phase overrides it for that phase's own weeks only. A change supersedes (vigente = 0 on the
    # old row, a new row) -- never an UPDATE of series_semana, the same append-only convention
    # horizonte_meta_semanal's own crear_meta_semanal/corregir_meta_semanal already follow. The
    # partial unique index below is the last-resort guard for that rule, the same shape
    # idx_horizonte_meta_semanal_vigente uses. Additive, no schema_version, the same guarded-CREATE
    # convention as racha_piso above.
    conn.execute(
        "CREATE TABLE IF NOT EXISTS horizonte_meta_musculo ("
        "id INTEGER PRIMARY KEY, "
        "horizonte_goal_id INTEGER NOT NULL REFERENCES goal(id), "
        "person_id INTEGER NOT NULL REFERENCES person(id), "
        "region TEXT NOT NULL, "
        "fase_id INTEGER REFERENCES horizonte_fase(id), "
        "series_semana REAL NOT NULL CHECK (series_semana > 0), "
        "vigente INTEGER NOT NULL DEFAULT 1 CHECK (vigente IN (0, 1)), "
        "creado_en TEXT NOT NULL)"
    )
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_horizonte_meta_musculo_vigente "
        "ON horizonte_meta_musculo(horizonte_goal_id, region, IFNULL(fase_id, 0)) WHERE vigente = 1"
    )


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)).fetchone() is not None


def _metric_def_needs_vida_rebuild(conn: sqlite3.Connection) -> bool:
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'metric_def'"
    ).fetchone()
    return row is not None and "'vida'" not in row[0]


def _rebuild_metric_def_table(conn: sqlite3.Connection) -> None:
    """metric_def.origen gains a third value 'vida' (ORCH-CARLOS-DELEGATES-TIER-1-1 ruling 1).
    SQLite cannot ALTER an existing CHECK, so this rebuilds the table in one transaction, the same
    guarded shape as propuesta_agente's own CHECK widenings above -- a straight column-for-column
    copy, called only once the `kind`/`origen`/`agregado` ALTERs above have already run, so every
    column this copy reads is guaranteed to exist. Every existing row, including its own origen
    value, survives byte-for-byte."""
    def step(conn):
        old_rows = conn.execute("SELECT * FROM metric_def").fetchall()
        conn.execute(
            "CREATE TABLE metric_def_nuevo ("
            "key TEXT PRIMARY KEY, label TEXT NOT NULL, unit TEXT NOT NULL, "
            "better TEXT NOT NULL CHECK (better IN ('higher', 'lower', 'neutral')), "
            "kind TEXT NOT NULL DEFAULT 'measured' CHECK (kind IN ('measured', 'estimated')), "
            "origen TEXT NOT NULL DEFAULT 'garmin' CHECK (origen IN ('garmin', 'self', 'vida')), "
            "agregado TEXT CHECK (agregado IN ('suma_ingesta') OR agregado IS NULL))"
        )
        for r in old_rows:
            conn.execute(
                "INSERT INTO metric_def_nuevo (key, label, unit, better, kind, origen, agregado) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (r["key"], r["label"], r["unit"], r["better"], r["kind"], r["origen"], r["agregado"]),
            )
        new_count = conn.execute("SELECT COUNT(*) FROM metric_def_nuevo").fetchone()[0]
        if new_count != len(old_rows):
            raise RuntimeError(f"metric_def rebuild count mismatch: {len(old_rows)} -> {new_count}")
        conn.execute("DROP TABLE metric_def")
        conn.execute("ALTER TABLE metric_def_nuevo RENAME TO metric_def")
    _rebuild_with_fk_off(conn, step)


def _shift_batch_needs_undone_rebuild(conn: sqlite3.Connection) -> bool:
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'shift_batch'"
    ).fetchone()
    return row is not None and "'undone'" not in row[0]


def _rebuild_shift_batch_table(conn: sqlite3.Connection) -> None:
    """shift_batch.status gains a fifth value 'undone' (BODY-TURNOS-DESHACER-LOTE-2 ruling 1):
    SQLite cannot ALTER an existing CHECK, so this rebuilds the table in one transaction, the same
    guarded shape as metric_def/propuesta_agente's own CHECK widenings above. `shift.batch_id` and
    `shift_batch_item.batch_id` both reference this table's id by FK, so the rebuild runs with
    foreign keys off, like every other rebuild here. Every existing row, and its own id (every FK
    that points at it), survives byte-for-byte. Called before this slice's own `kind` ALTER (both
    placed before this function's first DML, per the comment above), so an old row may not have
    `kind` in its row keys at all -- carried through when present, 'import' (its own column
    default) when not, the same optional-column shape as propuesta_agente's aplicada_via above."""
    def step(conn):
        old_rows = conn.execute("SELECT * FROM shift_batch").fetchall()
        conn.execute(
            "CREATE TABLE shift_batch_nuevo ("
            "id INTEGER PRIMARY KEY, "
            "person_id INTEGER NOT NULL REFERENCES person(id), "
            "file_name TEXT NOT NULL, "
            "received TEXT NOT NULL, "
            "extracted_at TEXT NOT NULL, "
            "source_person TEXT, "
            "source_timezone TEXT, "
            "status TEXT NOT NULL DEFAULT 'proposed' "
            "CHECK (status IN ('proposed', 'confirmed', 'dismissed', 'superseded', 'undone')), "
            "day_count INTEGER NOT NULL, "
            "created_at TEXT NOT NULL, "
            "decided_at TEXT, "
            "kind TEXT NOT NULL DEFAULT 'import' CHECK (kind IN ('import', 'pattern')), "
            "UNIQUE (person_id, file_name, received, extracted_at))"
        )
        for r in old_rows:
            conn.execute(
                "INSERT INTO shift_batch_nuevo (id, person_id, file_name, received, extracted_at, "
                "source_person, source_timezone, status, day_count, created_at, decided_at, kind) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (r["id"], r["person_id"], r["file_name"], r["received"], r["extracted_at"],
                 r["source_person"], r["source_timezone"], r["status"], r["day_count"], r["created_at"],
                 r["decided_at"], r["kind"] if "kind" in r.keys() else "import"),
            )
        new_count = conn.execute("SELECT COUNT(*) FROM shift_batch_nuevo").fetchone()[0]
        if new_count != len(old_rows):
            raise RuntimeError(f"shift_batch rebuild count mismatch: {len(old_rows)} -> {new_count}")
        conn.execute("DROP TABLE shift_batch")
        conn.execute("ALTER TABLE shift_batch_nuevo RENAME TO shift_batch")
    _rebuild_with_fk_off(conn, step)


# BODY-DESPENSA-MIGRACION-GUARDA-1: the guard used to test for `"'aplicada'" not in sql`, on the
# theory that only the NEW table carries that literal. It does not -- the table this rebuild
# replaces (d696454's own DDL) already CHECKs estado_hogar IN ('pendiente', 'aplicada',
# 'descartada', 'vencida'), so that text was already present on every existing database and the
# guard returned False, forever, on every database but a fresh one (the test suite's own, which
# never carried the old table in the first place). Test something only the NEW table has instead:
# one of its twelve new columns, or the new estado CHECK's own 'decide_en_hogar' value.
_COMIDA_DESPENSA_ENVIO_NUEVAS_COLUMNAS = (
    "accion", "aplicar", "estimado", "compartida", "no_en_despensa_json", "aplicadas",
    "por_revisar_json", "posible_doble", "enlace", "cambio_items_json", "cerrada_estado",
    "actualizada_en",
)


def _comida_despensa_envio_needs_en_casa_rebuild(conn: sqlite3.Connection) -> bool:
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'comida_despensa_envio'"
    ).fetchone()
    if row is None:
        return False
    cols = {r[1] for r in conn.execute("PRAGMA table_info(comida_despensa_envio)")}
    missing_column = any(c not in cols for c in _COMIDA_DESPENSA_ENVIO_NUEVAS_COLUMNAS)
    return missing_column or "'decide_en_hogar'" not in row[0]


def _rebuild_comida_despensa_envio_table(conn: sqlite3.Connection) -> None:
    """BODY-DESPENSA-EN-CASA-1 ruling 3: comida_despensa_envio.estado gains five values for the
    apply-at-once wire ('aplicada', 'propuesta', 'decide_en_hogar', 'cerrada_en_hogar', 'deshecha'),
    plus ten new columns (accion, aplicar, estimado, compartida, no_en_despensa_json, aplicadas,
    por_revisar_json, posible_doble, enlace, cambio_items_json, cerrada_estado, actualizada_en).
    SQLite cannot ALTER an existing CHECK, so this rebuilds the table in one transaction, the same
    guarded shape as metric_def/shift_batch's own CHECK widenings above. The OLD CHECK values
    ('enviada', 'retenida', 'pasada') stay legal (widened, never narrowed) so every existing row
    survives byte-for-byte as history, even though new code never writes them again -- ruling 3's
    own "existing rows of any state are kept as history and still render". Every new column gets a
    value meaning "nothing more to do" for an old row (accion='post' is never read for a row whose
    estado is not 'pendiente', so its value is immaterial on history)."""
    def step(conn):
        old_rows = conn.execute("SELECT * FROM comida_despensa_envio").fetchall()
        conn.execute(
            "CREATE TABLE comida_despensa_envio_nuevo ("
            "id INTEGER PRIMARY KEY, "
            "comida_id INTEGER NOT NULL REFERENCES comida(id), "
            "revision INTEGER NOT NULL, "
            "origen_id TEXT NOT NULL UNIQUE, "
            "origen TEXT NOT NULL CHECK (origen IN ('comida', 'pasada')), "
            "estado TEXT NOT NULL CHECK (estado IN ("
            "'pendiente', 'enviada', 'rechazada', 'retenida', "
            "'aplicada', 'propuesta', 'decide_en_hogar', 'cerrada_en_hogar', 'deshecha')), "
            "accion TEXT NOT NULL DEFAULT 'post' CHECK (accion IN ('post', 'put', 'delete')), "
            "aplicar INTEGER NOT NULL DEFAULT 0 CHECK (aplicar IN (0, 1)), "
            "estimado INTEGER NOT NULL DEFAULT 0 CHECK (estimado IN (0, 1)), "
            "compartida INTEGER NOT NULL DEFAULT 0 CHECK (compartida IN (0, 1)), "
            "lineas_json TEXT NOT NULL, "
            "no_en_despensa_json TEXT NOT NULL DEFAULT '[]', "
            "comida_txt TEXT NOT NULL, "
            "momento TEXT NOT NULL, "
            "propuesta_id TEXT, "
            "estado_hogar TEXT CHECK (estado_hogar IN ('pendiente', 'aplicada', 'descartada', 'vencida')), "
            "aplicadas INTEGER, "
            "por_revisar_json TEXT, "
            "posible_doble INTEGER CHECK (posible_doble IN (0, 1)), "
            "enlace TEXT, "
            "cambio_items_json TEXT, "
            "cerrada_estado TEXT, "
            "intentos INTEGER NOT NULL DEFAULT 0, "
            "ultimo_error TEXT, "
            "creada_en TEXT NOT NULL, "
            "enviada_en TEXT, "
            "consultada_en TEXT, "
            "actualizada_en TEXT, "
            "UNIQUE (comida_id, revision))"
        )
        for r in old_rows:
            conn.execute(
                "INSERT INTO comida_despensa_envio_nuevo (id, comida_id, revision, origen_id, origen, "
                "estado, lineas_json, comida_txt, momento, propuesta_id, estado_hogar, intentos, "
                "ultimo_error, creada_en, enviada_en, consultada_en) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (r["id"], r["comida_id"], r["revision"], r["origen_id"], r["origen"], r["estado"],
                 r["lineas_json"], r["comida_txt"], r["momento"], r["propuesta_id"], r["estado_hogar"],
                 r["intentos"], r["ultimo_error"], r["creada_en"], r["enviada_en"], r["consultada_en"]),
            )
        new_count = conn.execute("SELECT COUNT(*) FROM comida_despensa_envio_nuevo").fetchone()[0]
        if new_count != len(old_rows):
            raise RuntimeError(f"comida_despensa_envio rebuild count mismatch: {len(old_rows)} -> {new_count}")
        conn.execute("DROP TABLE comida_despensa_envio")
        conn.execute("ALTER TABLE comida_despensa_envio_nuevo RENAME TO comida_despensa_envio")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_comida_despensa_envio_comida ON comida_despensa_envio(comida_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_comida_despensa_envio_estado ON comida_despensa_envio(estado)")
    _rebuild_with_fk_off(conn, step)


def _conversacion_agente_needs_hogar_rebuild(conn: sqlite3.Connection) -> bool:
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'conversacion_agente'"
    ).fetchone()
    return row is not None and "'hogar'" not in row[0]


def _rebuild_conversacion_agente_table(conn: sqlite3.Connection) -> None:
    """conversacion_agente.origen gains 'hogar' (BODY-HOGAR-ESCRIBE-1 ruling 1): SQLite cannot
    ALTER an existing CHECK, so this rebuilds the table in one transaction, the same guarded shape
    as metric_def/propuesta_agente's own CHECK widenings above. mensaje_agente and propuesta_agente
    both reference this table's id by FK, so the rebuild runs with foreign keys off, like every
    other rebuild here. Every existing row survives byte-for-byte."""
    def step(conn):
        old_rows = conn.execute("SELECT * FROM conversacion_agente").fetchall()
        conn.execute(
            "CREATE TABLE conversacion_agente_nuevo ("
            "id INTEGER PRIMARY KEY, person_id INTEGER NOT NULL REFERENCES person(id), "
            "creada_en TEXT NOT NULL, titulo TEXT, "
            "origen TEXT CHECK (origen IS NULL OR origen IN ('mcp', 'hogar')))"
        )
        for r in old_rows:
            conn.execute(
                "INSERT INTO conversacion_agente_nuevo (id, person_id, creada_en, titulo, origen) "
                "VALUES (?, ?, ?, ?, ?)",
                (r["id"], r["person_id"], r["creada_en"], r["titulo"], r["origen"]),
            )
        new_count = conn.execute("SELECT COUNT(*) FROM conversacion_agente_nuevo").fetchone()[0]
        if new_count != len(old_rows):
            raise RuntimeError(f"conversacion_agente rebuild count mismatch: {len(old_rows)} -> {new_count}")
        conn.execute("DROP TABLE conversacion_agente")
        conn.execute("ALTER TABLE conversacion_agente_nuevo RENAME TO conversacion_agente")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_conversacion_agente_person ON conversacion_agente(person_id)")
    _rebuild_with_fk_off(conn, step)


def _precio_modelo_needs_desde(conn: sqlite3.Connection) -> bool:
    cols = {r[1] for r in conn.execute("PRAGMA table_info(precio_modelo)")}
    return bool(cols) and "desde" not in cols


def _rebuild_precio_modelo_table(conn: sqlite3.Connection) -> None:
    """precio_modelo gains `desde` as part of its primary key (BODY-MODELOS-ESTANDAR-1 decision 2):
    SQLite cannot ALTER a primary key, so this rebuilds the table in one transaction, the same
    guarded shape as the goal/habit/goal_check and inicio_sesion rebuilds above. Every existing row
    -- including an operator's own hand-set price -- gets desde '2000-01-01', never lost."""
    def step(conn):
        old_rows = conn.execute("SELECT * FROM precio_modelo").fetchall()
        conn.execute(
            "CREATE TABLE precio_modelo_nuevo ("
            "proveedor TEXT NOT NULL, modelo TEXT NOT NULL, "
            "tipo TEXT NOT NULL CHECK (tipo IN ('entrada', 'salida', 'cache_lectura', 'cache_escritura')), "
            "desde TEXT NOT NULL DEFAULT '2000-01-01', micro_usd_por_millon INTEGER NOT NULL, "
            "PRIMARY KEY (proveedor, modelo, tipo, desde))"
        )
        for r in old_rows:
            conn.execute(
                "INSERT INTO precio_modelo_nuevo (proveedor, modelo, tipo, desde, micro_usd_por_millon) "
                "VALUES (?, ?, ?, '2000-01-01', ?)",
                (r["proveedor"], r["modelo"], r["tipo"], r["micro_usd_por_millon"]),
            )
        new_count = conn.execute("SELECT COUNT(*) FROM precio_modelo_nuevo").fetchone()[0]
        if new_count != len(old_rows):
            raise RuntimeError(f"precio_modelo rebuild count mismatch: {len(old_rows)} -> {new_count}")
        conn.execute("DROP TABLE precio_modelo")
        conn.execute("ALTER TABLE precio_modelo_nuevo RENAME TO precio_modelo")
    _rebuild_with_fk_off(conn, step)


def _propuesta_agente_needs_rebuild(conn: sqlite3.Connection) -> bool:
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'propuesta_agente'"
    ).fetchone()
    return row is not None and "planear_entreno" not in row[0]


def _rebuild_propuesta_agente_table(conn: sqlite3.Connection) -> None:
    """propuesta_agente's `accion` CHECK gains the training/measure/habit tools' action names
    (BODY-ENTRENO-SCHEMA-1); every other column is unchanged, so this is a straight column-for-
    column copy, the same guarded rebuild shape as precio_modelo/goal above. Every existing row
    survives byte-for-byte."""
    def step(conn):
        old_rows = conn.execute("SELECT * FROM propuesta_agente").fetchall()
        conn.execute(f"CREATE TABLE propuesta_agente_nuevo ({_PROPUESTA_AGENTE_COLUMNS})")
        for r in old_rows:
            # BODY-PLAN-PROPUESTAS-1: `aplicada_via` (BODY-MCP-APLICAR-1) is a later, plain ALTER
            # TABLE ADD COLUMN, so an old row from before this slice's own widening may not have it
            # in its row keys at all -- carried through when present, NULL when not, rather than
            # silently dropping a "applied by your personal assistant" marker on every rebuild.
            conn.execute(
                "INSERT INTO propuesta_agente_nuevo (id, person_id, conversacion_id, accion, objetivo_id, "
                "antes_json, despues_json, estado, creada_en, expira_en, resuelta_en, aplicada_via) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (r["id"], r["person_id"], r["conversacion_id"], r["accion"], r["objetivo_id"], r["antes_json"],
                 r["despues_json"], r["estado"], r["creada_en"], r["expira_en"], r["resuelta_en"],
                 r["aplicada_via"] if "aplicada_via" in r.keys() else None),
            )
        new_count = conn.execute("SELECT COUNT(*) FROM propuesta_agente_nuevo").fetchone()[0]
        if new_count != len(old_rows):
            raise RuntimeError(f"propuesta_agente rebuild count mismatch: {len(old_rows)} -> {new_count}")
        conn.execute("DROP TABLE propuesta_agente")
        conn.execute("ALTER TABLE propuesta_agente_nuevo RENAME TO propuesta_agente")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_propuesta_agente_conv ON propuesta_agente(conversacion_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_propuesta_agente_person ON propuesta_agente(person_id)")
    _rebuild_with_fk_off(conn, step)


def _propuesta_agente_needs_experimentos_rebuild(conn: sqlite3.Connection) -> bool:
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'propuesta_agente'"
    ).fetchone()
    return row is not None and "marcar_experimento" not in row[0]


def _propuesta_agente_needs_ingesta_rebuild(conn: sqlite3.Connection) -> bool:
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'propuesta_agente'"
    ).fetchone()
    return row is not None and "registrar_ingesta" not in row[0]


def _propuesta_agente_needs_periodo_rebuild(conn: sqlite3.Connection) -> bool:
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'propuesta_agente'"
    ).fetchone()
    return row is not None and "marcar_periodo" not in row[0]


def _propuesta_agente_needs_comida_rebuild(conn: sqlite3.Connection) -> bool:
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'propuesta_agente'"
    ).fetchone()
    return row is not None and "registrar_comida" not in row[0]


def _propuesta_agente_needs_checkin_rebuild(conn: sqlite3.Connection) -> bool:
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'propuesta_agente'"
    ).fetchone()
    return row is not None and "registrar_checkin" not in row[0]


def _propuesta_agente_needs_series_orden_rebuild(conn: sqlite3.Connection) -> bool:
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'propuesta_agente'"
    ).fetchone()
    return row is not None and "descartar_series" not in row[0]


def _propuesta_agente_needs_entreno_vinculo_rebuild(conn: sqlite3.Connection) -> bool:
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'propuesta_agente'"
    ).fetchone()
    return row is not None and "separar_sesion" not in row[0]


def _propuesta_agente_needs_nutriente_rebuild(conn: sqlite3.Connection) -> bool:
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'propuesta_agente'"
    ).fetchone()
    return row is not None and "proponer_objetivo_nutriente" not in row[0]


def _propuesta_agente_needs_corregir_comida_rebuild(conn: sqlite3.Connection) -> bool:
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'propuesta_agente'"
    ).fetchone()
    return row is not None and "corregir_comida" not in row[0]


def _propuesta_agente_needs_plan_rebuild(conn: sqlite3.Connection) -> bool:
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'propuesta_agente'"
    ).fetchone()
    return row is not None and "proponer_plan" not in row[0]


def _propuesta_agente_needs_hogar_rebuild(conn: sqlite3.Connection) -> bool:
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'propuesta_agente'"
    ).fetchone()
    return row is not None and "anotar_sesion" not in row[0]


def _propuesta_agente_needs_corregir_entreno_rebuild(conn: sqlite3.Connection) -> bool:
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'propuesta_agente'"
    ).fetchone()
    return row is not None and "corregir_entreno" not in row[0]


def _propuesta_agente_needs_importar_desplazamiento_rebuild(conn: sqlite3.Connection) -> bool:
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'propuesta_agente'"
    ).fetchone()
    return row is not None and "importar_desplazamiento" not in row[0]


def _propuesta_agente_needs_proponer_practica_rebuild(conn: sqlite3.Connection) -> bool:
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'propuesta_agente'"
    ).fetchone()
    return row is not None and "proponer_practica" not in row[0]


def _propuesta_agente_needs_corregir_despertar_rebuild(conn: sqlite3.Connection) -> bool:
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'propuesta_agente'"
    ).fetchone()
    return row is not None and "corregir_despertar" not in row[0]


def _propuesta_agente_needs_registrar_dolor_rebuild(conn: sqlite3.Connection) -> bool:
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'propuesta_agente'"
    ).fetchone()
    return row is not None and "registrar_dolor" not in row[0]


def _propuesta_agente_needs_corregir_fase_rebuild(conn: sqlite3.Connection) -> bool:
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'propuesta_agente'"
    ).fetchone()
    return row is not None and "corregir_fase" not in row[0]


def _propuesta_agente_needs_registrar_altitud_rebuild(conn: sqlite3.Connection) -> bool:
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'propuesta_agente'"
    ).fetchone()
    return row is not None and "registrar_altitud" not in row[0]


def _propuesta_agente_needs_crear_producto_rebuild(conn: sqlite3.Connection) -> bool:
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'propuesta_agente'"
    ).fetchone()
    return row is not None and "crear_producto" not in row[0]


def _propuesta_agente_needs_meta_musculo_rebuild(conn: sqlite3.Connection) -> bool:
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'propuesta_agente'"
    ).fetchone()
    return row is not None and "proponer_meta_musculo" not in row[0]


def _propuesta_agente_needs_tipo_bloque_rebuild(conn: sqlite3.Connection) -> bool:
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'propuesta_agente'"
    ).fetchone()
    return row is not None and "proponer_tipo_bloque" not in row[0]


def _propuesta_agente_needs_plan_mover_rebuild(conn: sqlite3.Connection) -> bool:
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'propuesta_agente'"
    ).fetchone()
    return row is not None and "mover_sesion" not in row[0]


def _propuesta_agente_needs_series_reemparejar_rebuild(conn: sqlite3.Connection) -> bool:
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'propuesta_agente'"
    ).fetchone()
    return row is not None and "emparejar_tiempos_reloj" not in row[0]


def _migrate_propuestas(conn: sqlite3.Connection) -> None:
    if _table_exists(conn, "propuesta_agente") and _propuesta_agente_needs_rebuild(conn):
        _rebuild_propuesta_agente_table(conn)
    # BODY-EXPERIMENTOS-REGISTRO-1: a second, later widening of the same CHECK (proponer_experimento,
    # marcar_experimento) -- reuses _rebuild_propuesta_agente_table unchanged, since that rebuild
    # already copies column-for-column from the CURRENT _PROPUESTA_AGENTE_COLUMNS rather than a
    # hardcoded old shape.
    if _table_exists(conn, "propuesta_agente") and _propuesta_agente_needs_experimentos_rebuild(conn):
        _rebuild_propuesta_agente_table(conn)
    # BODY-PROTEINA-1: a third widening (registrar_ingesta, corregir_ingesta, borrar_ingesta), same
    # reusable rebuild.
    if _table_exists(conn, "propuesta_agente") and _propuesta_agente_needs_ingesta_rebuild(conn):
        _rebuild_propuesta_agente_table(conn)
    # BODY-PERIODO-1: a fourth widening (marcar_periodo, cerrar_periodo, corregir_periodo,
    # borrar_periodo), same reusable rebuild.
    if _table_exists(conn, "propuesta_agente") and _propuesta_agente_needs_periodo_rebuild(conn):
        _rebuild_propuesta_agente_table(conn)
    # BODY-COMIDA-1: a fifth widening (registrar_comida), same reusable rebuild.
    if _table_exists(conn, "propuesta_agente") and _propuesta_agente_needs_comida_rebuild(conn):
        _rebuild_propuesta_agente_table(conn)
    # BODY-CHECKIN-1: a sixth widening (registrar_checkin), same reusable rebuild.
    if _table_exists(conn, "propuesta_agente") and _propuesta_agente_needs_checkin_rebuild(conn):
        _rebuild_propuesta_agente_table(conn)
    # BODY-SERIES-ORDEN-1: a seventh widening (descartar_series), same reusable rebuild.
    if _table_exists(conn, "propuesta_agente") and _propuesta_agente_needs_series_orden_rebuild(conn):
        _rebuild_propuesta_agente_table(conn)
    # BODY-ENTRENO-VINCULO-1: an eighth widening (separar_sesion, unir_sesiones), same reusable rebuild.
    if _table_exists(conn, "propuesta_agente") and _propuesta_agente_needs_entreno_vinculo_rebuild(conn):
        _rebuild_propuesta_agente_table(conn)
    # BODY-NUTRIENTE-OBJETIVO-1: a ninth widening (proponer_objetivo_nutriente), same reusable rebuild.
    if _table_exists(conn, "propuesta_agente") and _propuesta_agente_needs_nutriente_rebuild(conn):
        _rebuild_propuesta_agente_table(conn)
    # BODY-COMIDA-CORREGIR-1: a tenth widening (corregir_comida), same reusable rebuild.
    if _table_exists(conn, "propuesta_agente") and _propuesta_agente_needs_corregir_comida_rebuild(conn):
        _rebuild_propuesta_agente_table(conn)
    # BODY-PLAN-PROPUESTAS-1: an eleventh widening (proponer_plan, corregir_meta_plan, ampliar_plan),
    # same reusable rebuild.
    if _table_exists(conn, "propuesta_agente") and _propuesta_agente_needs_plan_rebuild(conn):
        _rebuild_propuesta_agente_table(conn)
    # BODY-MCP-APLICAR-1: a plain nullable column, never a CHECK widening on `accion` -- a plain
    # ALTER TABLE ADD COLUMN, not the rebuild dance above.
    ppcols = {r[1] for r in conn.execute("PRAGMA table_info(propuesta_agente)")} if _table_exists(
        conn, "propuesta_agente") else set()
    if ppcols and "aplicada_via" not in ppcols:
        conn.execute(
            "ALTER TABLE propuesta_agente ADD COLUMN aplicada_via TEXT "
            "CHECK (aplicada_via IS NULL OR aplicada_via IN ('mcp', 'hogar'))"
        )
    # BODY-HOGAR-ESCRIBE-1: a twelfth widening of `accion` (anotar_sesion) PLUS a widening of the
    # separate `aplicada_via` CHECK (adds 'hogar') -- both ship in the one current
    # _PROPUESTA_AGENTE_COLUMNS, so the same reusable rebuild fixes both at once. An install whose
    # `aplicada_via` column already existed from before this slice (the ALTER above is a no-op for
    # it) still carries aplicada_via's OLD CHECK (IN ('mcp') only) until this rebuild runs.
    if _table_exists(conn, "propuesta_agente") and _propuesta_agente_needs_hogar_rebuild(conn):
        _rebuild_propuesta_agente_table(conn)
    # BODY-CORREGIR-MEDIDA-ENTRENO-1: a thirteenth widening (corregir_entreno), same reusable rebuild.
    if _table_exists(conn, "propuesta_agente") and _propuesta_agente_needs_corregir_entreno_rebuild(conn):
        _rebuild_propuesta_agente_table(conn)
    # BODY-DESPLAZAMIENTO-ASISTENTE-1: a fourteenth widening (importar_desplazamiento), same reusable rebuild.
    if _table_exists(conn, "propuesta_agente") and _propuesta_agente_needs_importar_desplazamiento_rebuild(conn):
        _rebuild_propuesta_agente_table(conn)
    # BODY-HISTORIA-VIDA-2 ruling 3: a fifteenth widening (proponer_practica), same reusable rebuild.
    if _table_exists(conn, "propuesta_agente") and _propuesta_agente_needs_proponer_practica_rebuild(conn):
        _rebuild_propuesta_agente_table(conn)
    # BODY-DESPERTAR-REAL-4 ruling 2 (ORCH-CARLOS-DELEGATES-TIER-1-1): a sixteenth widening
    # (corregir_despertar), same reusable rebuild.
    if _table_exists(conn, "propuesta_agente") and _propuesta_agente_needs_corregir_despertar_rebuild(conn):
        _rebuild_propuesta_agente_table(conn)
    # ORCH-CARLOS-DELEGATES-TIER-1-1 ruling 5: a seventeenth widening (registrar_dolor), same
    # reusable rebuild.
    if _table_exists(conn, "propuesta_agente") and _propuesta_agente_needs_registrar_dolor_rebuild(conn):
        _rebuild_propuesta_agente_table(conn)
    # BODY-PLAN-FASES-2 ruling 3: an eighteenth widening (corregir_fase), same reusable rebuild.
    if _table_exists(conn, "propuesta_agente") and _propuesta_agente_needs_corregir_fase_rebuild(conn):
        _rebuild_propuesta_agente_table(conn)
    # BODY-MINUTO-ANALISIS-6-ALTITUD (ORCH-CARLOS-DELEGATES-TIER-1-1): a nineteenth widening
    # (registrar_altitud), same reusable rebuild.
    if _table_exists(conn, "propuesta_agente") and _propuesta_agente_needs_registrar_altitud_rebuild(conn):
        _rebuild_propuesta_agente_table(conn)

    # BODY-COMIDA-PRODUCTO-1-B: a twentieth widening (crear_producto), same reusable rebuild.
    if _table_exists(conn, "propuesta_agente") and _propuesta_agente_needs_crear_producto_rebuild(conn):
        _rebuild_propuesta_agente_table(conn)

    # BODY-ENTRENO-BLOQUE-MUSCULO-1: a twenty-first widening (proponer_meta_musculo), same
    # reusable rebuild.
    if _table_exists(conn, "propuesta_agente") and _propuesta_agente_needs_meta_musculo_rebuild(conn):
        _rebuild_propuesta_agente_table(conn)

    # BODY-ENTRENO-BLOQUE-TIPO-1 ruling 5: a twenty-second widening (proponer_tipo_bloque), same
    # reusable rebuild.
    if _table_exists(conn, "propuesta_agente") and _propuesta_agente_needs_tipo_bloque_rebuild(conn):
        _rebuild_propuesta_agente_table(conn)

    # BODY-PLAN-MOVER-1 ruling 4: a twenty-third widening, all three new actions (mover_sesion,
    # cancelar_sesion, cambiar_sesion) in ONE rebuild, same reusable rebuild.
    if _table_exists(conn, "propuesta_agente") and _propuesta_agente_needs_plan_mover_rebuild(conn):
        _rebuild_propuesta_agente_table(conn)

    # ORCH-CARLOS-DELEGATES-TIER-1-1: the orchestrator's own widening of BODY-SERIES-REEMPAREJAR-1's
    # scope (not a numbered ruling of that slice) -- a twenty-fourth widening (emparejar_tiempos_reloj),
    # same reusable rebuild.
    if _table_exists(conn, "propuesta_agente") and _propuesta_agente_needs_series_reemparejar_rebuild(conn):
        _rebuild_propuesta_agente_table(conn)


def _goal_needs_rebuild(conn: sqlite3.Connection) -> bool:
    row = conn.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'goal'").fetchone()
    return row is not None and "'proposed'" not in row[0]


def _map_legacy_cadence(cadence_text: str | None) -> dict:
    """plan_item.cadence was free text ('daily', '3x/week', ...); habit.cadence is JSON (vida-v1)."""
    if cadence_text:
        if cadence_text.strip().lower() == "daily":
            return {"per": "day", "times": 1}
        m = _CADENCE_N_PER_WEEK.match(cadence_text)
        if m:
            return {"per": "week", "times": int(m.group(1))}
    return {"per": "week", "times": 1}


def _copy_goal_row(conn: sqlite3.Connection, r: sqlite3.Row, old_cols: set, better_by_key: dict) -> None:
    metric_key = r["metric_key"] if "metric_key" in old_cols else None
    if metric_key is not None:
        kind = "metric"
        direction = {"higher": "raise", "lower": "lower", "neutral": "keep"}.get(better_by_key.get(metric_key),
                                                                                   "keep")
    else:
        kind, direction = "milestone", None
    conn.execute(
        "INSERT INTO goal_new (id, person_id, hogar_id, area, title, why, kind, metric_key, direction, "
        "target_value, baseline_value, start_day, deadline, status, visibility) "
        "VALUES (?, ?, ?, 'body', ?, NULL, ?, ?, ?, ?, ?, ?, ?, ?, 'private')",
        (r["id"], r["person_id"], r["hogar_id"] if "hogar_id" in old_cols else None, r["title"], kind, metric_key,
         direction, r["target_value"], r["baseline_value"], r["start_day"], r["deadline"], r["status"]),
    )


def _copy_habit_row(conn: sqlite3.Connection, r: sqlite3.Row, old_cols: set) -> None:
    cadence_text = r["cadence"] if "cadence" in old_cols else None
    shift_context = r["shift_context"] if "shift_context" in old_cols else None
    cadence = _map_legacy_cadence(cadence_text)
    if shift_context:
        cadence["context"] = shift_context
    conn.execute(
        "INSERT INTO habit (id, goal_id, title, cadence, cadence_text_legacy, assignee_person_id, active) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (r["id"], r["goal_id"], r["title"], json.dumps(cadence), cadence_text,
         r["assignee_person_id"] if "assignee_person_id" in old_cols else None, r["active"]),
    )


def _copy_goal_check_row(conn: sqlite3.Connection, r: sqlite3.Row, goal_person: dict) -> None:
    conn.execute(
        "INSERT INTO goal_check (id, goal_id, person_id, week_start, metric_avg, on_track, habits_done, "
        "habits_due, rule_version, note) VALUES (?, ?, ?, ?, ?, ?, NULL, NULL, 'legacy', ?)",
        (r["id"], r["goal_id"], goal_person.get(r["goal_id"]), r["week_start"], r["metric_avg"], r["on_track"],
         r["note"]),
    )


def _rebuild_with_fk_off(conn: sqlite3.Connection, step) -> None:
    """Run `step(conn)` as one transaction with foreign keys off (SQLite's 12-step ALTER procedure),
    then check for violations before committing; on any failure, roll back and raise so the old
    tables are left untouched."""
    fk_was_on = conn.execute("PRAGMA foreign_keys").fetchone()[0]
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.execute("BEGIN")
    try:
        step(conn)
        violations = conn.execute("PRAGMA foreign_key_check").fetchall()
        if violations:
            raise RuntimeError(f"rebuild left foreign key violations: {violations}")
    except Exception:
        conn.rollback()
        raise
    else:
        conn.commit()
    finally:
        conn.execute(f"PRAGMA foreign_keys = {'ON' if fk_was_on else 'OFF'}")


def _rebuild_goal_table(conn: sqlite3.Connection) -> None:
    def step(conn):
        better_by_key = {r["key"]: r["better"] for r in conn.execute("SELECT key, better FROM metric_def")}
        old_cols = {r[1] for r in conn.execute("PRAGMA table_info(goal)")}
        old_rows = conn.execute("SELECT * FROM goal").fetchall()
        conn.execute(f"CREATE TABLE goal_new ({_GOAL_COLUMNS})")
        for r in old_rows:
            _copy_goal_row(conn, r, old_cols, better_by_key)
        new_count = conn.execute("SELECT COUNT(*) FROM goal_new").fetchone()[0]
        if new_count != len(old_rows):
            raise RuntimeError(f"goal rebuild count mismatch: {len(old_rows)} -> {new_count}")
        conn.execute("DROP TABLE goal")
        conn.execute("ALTER TABLE goal_new RENAME TO goal")
    _rebuild_with_fk_off(conn, step)


def _rebuild_habit_table(conn: sqlite3.Connection) -> None:
    def step(conn):
        old_cols = {r[1] for r in conn.execute("PRAGMA table_info(plan_item)")}
        old_rows = conn.execute("SELECT * FROM plan_item").fetchall()
        conn.execute(f"CREATE TABLE habit ({_HABIT_COLUMNS})")
        for r in old_rows:
            _copy_habit_row(conn, r, old_cols)
        new_count = conn.execute("SELECT COUNT(*) FROM habit").fetchone()[0]
        if new_count != len(old_rows):
            raise RuntimeError(f"habit rebuild count mismatch: {len(old_rows)} -> {new_count}")
        conn.execute("DROP TABLE plan_item")
    _rebuild_with_fk_off(conn, step)


def _rebuild_goal_check_table(conn: sqlite3.Connection) -> None:
    def step(conn):
        old_rows = conn.execute("SELECT * FROM weekly_check").fetchall()
        goal_person = {r["id"]: r["person_id"] for r in conn.execute("SELECT id, person_id FROM goal")}
        conn.execute(f"CREATE TABLE goal_check ({_GOAL_CHECK_COLUMNS})")
        for r in old_rows:
            _copy_goal_check_row(conn, r, goal_person)
        new_count = conn.execute("SELECT COUNT(*) FROM goal_check").fetchone()[0]
        if new_count != len(old_rows):
            raise RuntimeError(f"goal_check rebuild count mismatch: {len(old_rows)} -> {new_count}")
        conn.execute("DROP TABLE weekly_check")
    _rebuild_with_fk_off(conn, step)


def _migrate_metas(conn: sqlite3.Connection) -> None:
    """goal/plan_item/weekly_check -> vida-v1's goal/habit/goal_check shapes (BODY-METAS-1).

    Each rebuild runs guarded (detects the old shape) so it fires once; on a fresh install none of
    the old tables exist and SCHEMA below creates the new shapes directly.
    """
    if _goal_needs_rebuild(conn):
        _rebuild_goal_table(conn)
    if _table_exists(conn, "plan_item") and not _table_exists(conn, "habit"):
        _rebuild_habit_table(conn)
    if _table_exists(conn, "weekly_check") and not _table_exists(conn, "goal_check"):
        _rebuild_goal_check_table(conn)


def _inicio_sesion_needs_rebuild(conn: sqlite3.Connection) -> bool:
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'inicio_sesion'"
    ).fetchone()
    return row is not None and "flujo_hash" not in row[0]


def _rebuild_inicio_sesion_table(conn: sqlite3.Connection) -> None:
    """BODY-CUENTA-SCHEMA-1's `inicio_sesion` (keyed by `state_hash`) -> BODY-CUENTA-RP-1's shape
    (keyed by `flujo_hash`, carrying `state` itself). This table has never been written by any
    shipped code, so the count compare below is expected to find 0 rows -- never a DELETE, the
    same guard the goal/habit/goal_check rebuilds above use."""
    def step(conn):
        old_rows = conn.execute("SELECT * FROM inicio_sesion").fetchall()
        if old_rows:
            raise RuntimeError(f"inicio_sesion rebuild expected 0 rows, found {len(old_rows)}")
        conn.execute("DROP TABLE inicio_sesion")
        conn.execute(f"CREATE TABLE inicio_sesion ({_INICIO_SESION_COLUMNS})")
    _rebuild_with_fk_off(conn, step)


def _migrate_cuenta(conn: sqlite3.Connection) -> None:
    if _table_exists(conn, "inicio_sesion") and _inicio_sesion_needs_rebuild(conn):
        _rebuild_inicio_sesion_table(conn)


def _ensure_hogar_miembro(conn: sqlite3.Connection) -> None:
    """Creates `hogar_miembro` on every database, fresh or existing -- from
    `household._COLUMNS` (body/household.py's one definition of the table's shape), so the
    request-path functions that used to create it lazily (household.household_of,
    household.sincronizar_desde_claim, cuenta._debe_refrescar_hogar -- BODY-HOGAR-CUENTA-DB-INIT-1)
    no longer need to. Runs before `_migrate_hogar`, which then only copies rows and drops
    `hogar_local`."""
    from . import household
    conn.execute(f"CREATE TABLE IF NOT EXISTS hogar_miembro ({household._COLUMNS})")


def _migrate_hogar(conn: sqlite3.Connection) -> None:
    """hogar_local (pre BODY-HOGAR-CUENTA-1) -> hogar_miembro (created unconditionally by
    `_ensure_hogar_miembro`, called just before this), once and idempotently: a database that
    never had hogar_local -- fresh, or already migrated -- is untouched here."""
    if not _table_exists(conn, "hogar_local"):
        return

    def step(conn):
        old_rows = conn.execute("SELECT person_id, hogar_id, member_sub FROM hogar_local").fetchall()
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        for r in old_rows:
            conn.execute(
                "INSERT INTO hogar_miembro (person_id, hogar_id, member_sub, fuente, actualizado_at) "
                "VALUES (?, ?, ?, 'local', ?)",
                (r["person_id"], r["hogar_id"], r["member_sub"], now),
            )
        new_count = conn.execute("SELECT COUNT(*) FROM hogar_miembro WHERE fuente = 'local'").fetchone()[0]
        if new_count != len(old_rows):
            raise RuntimeError(f"hogar_miembro migration count mismatch: {len(old_rows)} -> {new_count}")
        conn.execute("DROP TABLE hogar_local")
    _rebuild_with_fk_off(conn, step)


def _migrate_precios(conn: sqlite3.Connection) -> None:
    if _table_exists(conn, "precio_modelo") and _precio_modelo_needs_desde(conn):
        _rebuild_precio_modelo_table(conn)


def _despertar_correccion_needs_rebuild(conn: sqlite3.Connection) -> bool:
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'despertar_correccion'"
    ).fetchone()
    # BODY-SUENO-INICIO-2 ruling 1: the same "does the live CHECK already say what the new schema
    # needs" guard _metric_def_needs_vida_rebuild uses for its own third value -- a table already
    # rebuilt by THIS slice has 'dormido' in its own CHECK text, so a second init() call is a no-op.
    return row is not None and "'dormido'" not in row[0]


def _rebuild_despertar_correccion_table(conn: sqlite3.Connection) -> None:
    """BODY-DESPERTAR-REAL-6A-R2 ruling 1 (ORCH-CARLOS-DELEGATES-TIER-1-1): widens the UNIQUE from
    (person_id, day) to (person_id, day, tipo) -- a morning can hold BOTH a 'sueno' and a
    'levantado' row. Every existing row is already one-per-day, so the copy is exact -- the same
    guarded-rebuild shape as precio_modelo/goal above.

    BODY-SUENO-INICIO-2 ruling 1: also adds 'dormido' to `tipo` and the new `dia_offset` column --
    every row this rebuild ever sees predates 'dormido' (the needs-rebuild guard above only fires
    before 'dormido' exists in the live CHECK), so `dia_offset` is always 0 for a copied row,
    never backfilled to anything else."""
    def step(conn):
        old_rows = conn.execute("SELECT * FROM despertar_correccion").fetchall()
        conn.execute(f"CREATE TABLE despertar_correccion_nuevo ({_DESPERTAR_CORRECCION_COLUMNS})")
        for r in old_rows:
            conn.execute(
                "INSERT INTO despertar_correccion_nuevo (id, person_id, day, tipo, hora_local, "
                "dia_offset, modelo_version, origen, creada_en) VALUES (?, ?, ?, ?, ?, 0, ?, ?, ?)",
                (r["id"], r["person_id"], r["day"], r["tipo"], r["hora_local"], r["modelo_version"],
                 r["origen"], r["creada_en"]),
            )
        new_count = conn.execute("SELECT COUNT(*) FROM despertar_correccion_nuevo").fetchone()[0]
        if new_count != len(old_rows):
            raise RuntimeError(f"despertar_correccion rebuild count mismatch: {len(old_rows)} -> {new_count}")
        conn.execute("DROP TABLE despertar_correccion")
        conn.execute("ALTER TABLE despertar_correccion_nuevo RENAME TO despertar_correccion")
    _rebuild_with_fk_off(conn, step)


def _migrate_despertar_correccion(conn: sqlite3.Connection) -> None:
    if _table_exists(conn, "despertar_correccion") and _despertar_correccion_needs_rebuild(conn):
        _rebuild_despertar_correccion_table(conn)


# BODY-DESPERTAR-REAL-6B ruling 1 (ORCH-CARLOS-DELEGATES-TIER-1-1): the one seam between Garmin's
# own `daily_metric` (never edited -- byte-identical before and after) and the person's own
# correction (`despertar_correccion`, applied only with their tap). Every `daily_metric` row as
# stored, `corregido` 0, EXCEPT a 'sleep_minutes' row whose person and day have a 'sueno'
# correction AND a `sleep_session` row with a non-NULL `end_local`: its `value` becomes Garmin's
# own value plus the whole minutes from `end_local` to that day's own date (the date `end_local`
# itself falls on, not necessarily the `daily_metric.day` wake-day label) at `hora_local`,
# rounded, never negative -- a correction at or before `end_local` adds 0 (MAX(0, ...), SQLite's
# 2-argument scalar form, not the aggregate). A 'levantado' correction changes no figure: the
# join below only matches tipo = 'sueno'. Dropped and recreated every start, so a later change to
# this definition lands on the next start -- no table is altered, no row is written here. Must
# run AFTER despertar_correccion exists (this function runs last in init(), once SCHEMA and every
# guarded migration above have already created every table and column it reads).
#
# BODY-NOCHE-SIN-REM-3 (ORCH-CARLOS-DELEGATES-TIER-1-1, recommendation (a) of BODY-NOCHE-SIN-REM-2-
# INV): a second seam, independent of the one above -- a `sleep_rem_min` row the watch never
# captured (captura_sueno.evaluar's own rule: stored exactly 0 AND that night's own deep + light +
# 0 reach captura_sueno.umbral_min()) is OMITTED from the view entirely, never turned into NULL, so
# every reader's existing "a missing day is an honest gap" path is the one this row now takes. The
# stored `daily_metric` row itself is untouched -- reverting this function restores today's reading
# on the next start. The deep/light lookup below joins only for a `sleep_rem_min` row (the join
# condition itself tests dm.metric_key), so no other metric's row pays for an extra join.
def _migrar_vista_daily_metric_efectiva(conn: sqlite3.Connection) -> None:
    umbral = captura_sueno.umbral_min()
    assert isinstance(umbral, int), f"captura_sueno.umbral_min() must be int, got {type(umbral)!r}"
    conn.execute("DROP VIEW IF EXISTS daily_metric_efectiva")
    conn.execute(
        "CREATE VIEW daily_metric_efectiva AS "
        "SELECT dm.person_id AS person_id, dm.day AS day, dm.metric_key AS metric_key, "
        # BODY-SUENO-INICIO-2 ruling 2: a SECOND, independent seam beside the 'sueno' one above --
        # a 'dormido' correction (dcd, joined separately so a night with BOTH kinds adds both) adds
        # the minutes from the person's own claimed instant (`day` shifted by its own `dia_offset`,
        # at `hora_local`) up to Garmin's own recorded START, never negative. A 'levantado'
        # correction still changes no figure (neither join below ever matches it).
        "CASE WHEN dm.metric_key = 'sleep_minutes' "
        "     THEN dm.value "
        "          + CASE WHEN dc.hora_local IS NOT NULL AND ss.end_local IS NOT NULL "
        "                 THEN MAX(0, CAST(ROUND("
        "                          (julianday(date(ss.end_local) || ' ' || dc.hora_local) "
        "                           - julianday(ss.end_local)) * 1440.0) AS INTEGER)) "
        "                 ELSE 0 END "
        "          + CASE WHEN dcd.hora_local IS NOT NULL AND ss.start_local IS NOT NULL "
        "                 THEN MAX(0, CAST(ROUND("
        "                          (julianday(ss.start_local) "
        "                           - julianday(date(dm.day, dcd.dia_offset || ' days') "
        "                                       || ' ' || dcd.hora_local)) * 1440.0) AS INTEGER)) "
        "                 ELSE 0 END "
        "     ELSE dm.value END AS value, "
        "dm.source AS source, "
        "CASE WHEN dm.metric_key = 'sleep_minutes' "
        "          AND ((dc.hora_local IS NOT NULL AND ss.end_local IS NOT NULL) "
        "               OR (dcd.hora_local IS NOT NULL AND ss.start_local IS NOT NULL)) "
        "     THEN 1 ELSE 0 END AS corregido "
        "FROM daily_metric dm "
        "LEFT JOIN despertar_correccion dc ON dc.person_id = dm.person_id AND dc.day = dm.day "
        "    AND dc.tipo = 'sueno' AND dm.metric_key = 'sleep_minutes' "
        "LEFT JOIN despertar_correccion dcd ON dcd.person_id = dm.person_id AND dcd.day = dm.day "
        "    AND dcd.tipo = 'dormido' AND dm.metric_key = 'sleep_minutes' "
        "LEFT JOIN sleep_session ss ON ss.person_id = dm.person_id AND ss.day = dm.day "
        "LEFT JOIN daily_metric rd ON rd.person_id = dm.person_id AND rd.day = dm.day "
        "    AND rd.metric_key = 'sleep_deep_min' AND dm.metric_key = 'sleep_rem_min' "
        "LEFT JOIN daily_metric rl ON rl.person_id = dm.person_id AND rl.day = dm.day "
        "    AND rl.metric_key = 'sleep_light_min' AND dm.metric_key = 'sleep_rem_min' "
        f"WHERE NOT (dm.metric_key = 'sleep_rem_min' AND dm.value = 0 "
        f"           AND (COALESCE(rd.value, 0) + COALESCE(rl.value, 0) + dm.value) >= {umbral})"
    )


def init(conn: sqlite3.Connection) -> None:
    # BODY-DESPERTAR-REAL-6B ruling 1: dropped FIRST, before any guarded rebuild below that could
    # DROP/rename `despertar_correccion` (or `daily_metric`/`sleep_session`) -- SQLite resolves a
    # view's own definition against the CURRENT schema at the moment a table it names is
    # renamed/dropped, so a stale view surviving from an earlier `init()` call would otherwise
    # break that very rebuild ("no such table") the instant the table it depends on disappears
    # mid-step. Recreated at the very end, once every migration above has run.
    conn.execute("DROP VIEW IF EXISTS daily_metric_efectiva")
    _migrate_metas(conn)
    _migrate_cuenta(conn)
    _migrate_precios(conn)
    _migrate_propuestas(conn)
    _migrate_despertar_correccion(conn)
    _ensure_hogar_miembro(conn)
    _migrate_hogar(conn)
    conn.executescript(SCHEMA)
    _migrate(conn)
    conn.executemany(
        "INSERT INTO metric_def (key, label, unit, better, kind, origen, agregado) VALUES (?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(key) DO UPDATE SET label=excluded.label, unit=excluded.unit, better=excluded.better, "
        "kind=excluded.kind, agregado=excluded.agregado",
        METRIC_DEFS,
    )
    conn.executemany(
        "INSERT INTO period_kind (key, sort_order, excluye_del_rango, lleva_zona) VALUES (?, ?, ?, ?) "
        "ON CONFLICT(key) DO UPDATE SET sort_order=excluded.sort_order, "
        "excluye_del_rango=excluded.excluye_del_rango, lleva_zona=excluded.lleva_zona",
        PERIOD_KINDS,
    )
    # BODY-ENTRENO-BLOQUE-TIPO-1 ruling 1: INSERT OR IGNORE, never ON CONFLICT DO UPDATE -- a
    # person may have deactivated a type (activo=0) or re-ordered it; this seed never overwrites
    # that, it only ensures the four rows exist on a fresh or upgraded database.
    conn.executemany(
        "INSERT OR IGNORE INTO bloque_tipo (clave, nombre_i18n, progresion_json, version, activo, orden) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        BLOQUE_TIPOS,
    )
    # BODY-PLAN-MOVER-1 ruling 2: INSERT OR IGNORE, same reasoning as bloque_tipo above -- a
    # person may have deactivated a reason; this seed never overwrites that, it only ensures the
    # five rows exist on a fresh or upgraded database.
    conn.executemany(
        "INSERT OR IGNORE INTO plan_cancelacion_motivo (clave, nombre_i18n, orden, activo) VALUES (?, ?, ?, ?)",
        PLAN_CANCELACION_MOTIVOS,
    )
    # One owner row so a single-person install works; no personal details.
    conn.execute(
        "INSERT OR IGNORE INTO person (id, display_name) VALUES (?, 'Me')", (DEFAULT_PERSON_ID,)
    )
    # BODY-DESPERTAR-REAL-6B ruling 1: last, so despertar_correccion (and every other table/column
    # above) already exists by the time this view is defined over them.
    _migrar_vista_daily_metric_efectiva(conn)
    conn.commit()


# Per-process memo of which DB files have already been made ready (BODY-RENDIMIENTO-OBS-1 measured
# init() running on every page view: the five guarded migrations, 48 CREATE ... IF NOT EXISTS
# statements, a 48-row METRIC_DEFS upsert and a commit -- on two connections, on every request).
# Keyed on the file's resolved path AND its inode (os.stat().st_ino -- the NTFS file index on
# Windows), not on the Connection object or the path string alone: a test that points
# config.DB_PATH at a fresh temp dir, or deletes and recreates the file, gets a new key and is
# made ready again, even from the same process.
_READY_LOCK = threading.Lock()
_READY_FILES: set[tuple[str, int]] = set()


def _file_key(conn: sqlite3.Connection) -> tuple[str, int]:
    path = conn.execute("PRAGMA database_list").fetchone()[2]
    return (path, os.stat(path).st_ino)


def ensure_ready(conn: sqlite3.Connection) -> None:
    """Runs init(conn) the first time this process meets `conn`'s underlying DB file, and is a
    no-op after that. Per-request code (body/identity.py, body/rutas/comun.py, body/rutas/
    sesion.py) calls this, never init() directly -- init() keeps doing the real work and keeps its
    CLI callers (precios, demo, pull, shift_import, vida_export, vincular_cuenta), each of which
    calls it once per process already. Guarded by a lock because routes run in a threadpool."""
    key = _file_key(conn)
    with _READY_LOCK:
        if key in _READY_FILES:
            return
        init(conn)
        _READY_FILES.add(key)


# BODY-ENTRENO-VINCULO-2 ruling 2: a manual note of the same workout is logged near it; a morning
# session and an evening one are two workouts. Versioned so a later slice can change the window
# without silently changing old behaviour's meaning.
VINCULO_MODELO = {"version": "vinculo-v2", "max_diferencia_min": 180}


def _dentro_de_ventana_vinculo(a: str | None, b: str | None) -> bool:
    """BODY-ENTRENO-VINCULO-2 ruling 2: true when either side has no `start_local` (the day-only
    rule governs, as before this slice) or the two starts are at most VINCULO_MODELO's own
    `max_diferencia_min` apart. Shared by both linking directions so they can never disagree."""
    if a is None or b is None:
        return True
    diferencia_min = abs((datetime.fromisoformat(a) - datetime.fromisoformat(b)).total_seconds()) / 60
    return diferencia_min <= VINCULO_MODELO["max_diferencia_min"]


def _enlazar_sesion_manual_unica(conn: sqlite3.Connection, person_id: int, day: str, source: str,
                                  source_id: str, start_local: str | None) -> None:
    """BODY-ENTRENO-VINCULO-1 ruling 2: called right after a watch strength-training row is synced
    (and only when that row is not already linked or marked split). Links it to that same day's one
    manual session, but ONLY when there is EXACTLY one manual session that day no other watch row
    already links -- two candidates, or zero, leave it unlinked rather than guess. BODY-ENTRENO-
    VINCULO-2 ruling 2: that one candidate must also fall inside VINCULO_MODELO's time window
    whenever both sessions carry a `start_local`."""
    candidatas = conn.execute(
        "SELECT source_id, start_local FROM activity WHERE person_id = ? AND day = ? AND "
        "source = 'manual' AND estado_sesion = 'completa' AND source_id NOT IN "
        "(SELECT vinculo_manual FROM activity WHERE person_id = ? AND vinculo_manual IS NOT NULL)",
        (person_id, day, person_id),
    ).fetchall()
    if len(candidatas) == 1 and _dentro_de_ventana_vinculo(start_local, candidatas[0]["start_local"]):
        conn.execute(
            "UPDATE activity SET vinculo_manual = ? WHERE person_id = ? AND source = ? AND source_id = ?",
            (candidatas[0]["source_id"], person_id, source, source_id),
        )


def _enlazar_reloj_unico(conn: sqlite3.Connection, person_id: int, day: str, manual_source_id: str,
                          manual_start_local: str | None) -> None:
    """BODY-ENTRENO-VINCULO-2 ruling 1: the mirror of `_enlazar_sesion_manual_unica`, for a manual
    session logged AFTER the watch's own strength row already synced -- the direction
    BODY-ENTRENO-VINCULO-2-INV found unlinked. Links the new manual session to that day's one
    unlinked, unseparated watch `strength_training` row, but ONLY when this manual session is
    ALSO the day's only unlinked manual session (so both directions agree on the same pair) and
    the pair falls inside VINCULO_MODELO's time window (ruling 2) -- two watch candidates, two
    manual candidates, or zero of either, leave it unlinked rather than guess."""
    otra_manual_sin_enlazar = conn.execute(
        "SELECT 1 FROM activity WHERE person_id = ? AND day = ? AND source = 'manual' AND "
        "estado_sesion = 'completa' AND source_id != ? AND source_id NOT IN "
        "(SELECT vinculo_manual FROM activity WHERE person_id = ? AND vinculo_manual IS NOT NULL)",
        (person_id, day, manual_source_id, person_id),
    ).fetchone()
    if otra_manual_sin_enlazar is not None:
        return
    candidatas = conn.execute(
        "SELECT source, source_id, start_local FROM activity WHERE person_id = ? AND day = ? AND "
        "type = 'strength_training' AND estado_sesion = 'completa' AND source != 'manual' AND "
        "vinculo_manual IS NULL AND vinculo_separado = 0",
        (person_id, day),
    ).fetchall()
    if len(candidatas) == 1 and _dentro_de_ventana_vinculo(manual_start_local, candidatas[0]["start_local"]):
        conn.execute(
            "UPDATE activity SET vinculo_manual = ? WHERE person_id = ? AND source = ? AND source_id = ?",
            (manual_source_id, person_id, candidatas[0]["source"], candidatas[0]["source_id"]),
        )


def set_vinculo_manual(conn: sqlite3.Connection, person_id: int, source: str, source_id: str,
                        manual_source_id: str | None, separado: bool) -> None:
    """The one writer of a watch row's own link columns (BODY-ENTRENO-VINCULO-1): used by
    `separar_sesion`'s apply/undo and `unir_sesiones`'s apply/undo, through body/agente/
    propuestas.py -- never a direct UPDATE anywhere else."""
    with conn:
        conn.execute(
            "UPDATE activity SET vinculo_manual = ?, vinculo_separado = ? WHERE person_id = ? AND "
            "source = ? AND source_id = ?",
            (manual_source_id, int(separado), person_id, source, source_id),
        )


def merge_linked_training(rows) -> list[dict]:
    """BODY-ENTRENO-VINCULO-1 ruling 3: given a flat set of `activity` rows (any WHERE clause that
    includes both halves of a linked pair -- always true for a single day, and for a range query
    that matches every manual row and every strength_training row), folds each linked watch/manual
    pair into ONE dict: the manual row's own `name` (the person's words win) and the watch row's own
    `start_local`/`duration_s`/`avg_hr`/`max_hr`/`calories`/`distance_m` (every other field, and the
    row's own `source`/`source_id`, stay the watch row's -- so a caller keyed to that identity, e.g.
    hoy.py's recovery lookup, is never disturbed). The manual row itself is dropped from the output;
    `sets_source`/`sets_source_id` name which identity a caller's own `exercise_sets` lookup should
    read instead -- the manual row's, so the person's own entered sets show, never the watch's own
    (unlisted) slots. `vinculado` and `vinculo_manual_source_id` carry what Día's own card and the
    `separar_sesion` tool need. An unlinked row, or one whose named manual row is not in `rows` (a
    caller that queried a narrower range than the link spans -- never expected, since a link is
    always same-day), passes through unchanged."""
    por_manual_id = {r["source_id"]: r for r in rows if r["source"] == "manual"}
    vinculadas = {r["vinculo_manual"] for r in rows if r["vinculo_manual"] in por_manual_id}
    out = []
    for r in rows:
        if r["source"] == "manual" and r["source_id"] in vinculadas:
            continue
        d = dict(r)
        manual = por_manual_id.get(r["vinculo_manual"]) if r["vinculo_manual"] else None
        if manual is not None:
            d["name"] = manual["name"]
            d["vinculado"] = True
            d["vinculo_manual_source_id"] = manual["source_id"]
            d["sets_source"], d["sets_source_id"] = "manual", manual["source_id"]
        else:
            d["vinculado"] = False
            d["sets_source"], d["sets_source_id"] = d["source"], d["source_id"]
        out.append(d)
    return out


def candidatos_union_entreno(conn: sqlite3.Connection, person_id: int, day: str) -> dict | None:
    """BODY-ENTRENO-VINCULO-1 ruling 5: this day's one unlinked manual session and one unlinked
    watch strength session, if there is exactly one of each -- what `unir_sesiones` is allowed to
    propose, and what Día's own "Unir" offer is shown from. None otherwise (zero or two-plus of
    either side), the same refuse-rather-than-guess rule `_enlazar_sesion_manual_unica` follows at
    sync time."""
    filas = conn.execute(
        "SELECT * FROM activity WHERE person_id = ? AND day = ? AND estado_sesion = 'completa'",
        (person_id, day),
    ).fetchall()
    vinculadas = {r["vinculo_manual"] for r in filas if r["vinculo_manual"]}
    manuales = [r for r in filas if r["source"] == "manual" and r["source_id"] not in vinculadas]
    relojes = [r for r in filas if r["type"] == "strength_training" and r["source"] != "manual"
               and r["vinculo_manual"] is None]
    if len(manuales) != 1 or len(relojes) != 1:
        return None
    return {"manual": manuales[0], "reloj": relojes[0]}


def save_day(conn: sqlite3.Connection, day_data, person_id: int) -> None:
    """Store one DayData from an adapter (raw payloads, metrics, sleep, activities)."""
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    d = day_data.day
    src = day_data.source
    with conn:
        for kind, payload in day_data.raw.items():
            conn.execute(
                "INSERT OR REPLACE INTO raw_payload (person_id, day, kind, source, fetched_at, payload) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (person_id, d, kind, src, now, json.dumps(payload)),
            )
        for key, value in day_data.metrics.items():
            conn.execute(
                "INSERT OR REPLACE INTO daily_metric (person_id, day, metric_key, value, source) "
                "VALUES (?, ?, ?, ?, ?)",
                (person_id, d, key, value, src),
            )
        # BODY-ENTRENO-SUENO-STORE-1: these four live on DayData itself, not DayData.metrics (see
        # BODY-ENTRENO-SUENO-PARSE-1) -- absent (None) stays absent here too, never a 0 row.
        for key in ("sleep_spo2_avg", "sleep_respiration_avg", "sleep_respiration_low",
                    "sleep_respiration_high"):
            value = getattr(day_data, key, None)
            if value is not None:
                conn.execute(
                    "INSERT OR REPLACE INTO daily_metric (person_id, day, metric_key, value, source) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (person_id, d, key, value, src),
                )
        if day_data.sleep_start or day_data.sleep_end:
            conn.execute(
                "INSERT OR REPLACE INTO sleep_session (person_id, day, start_local, end_local) "
                "VALUES (?, ?, ?, ?)",
                (person_id, d, day_data.sleep_start, day_data.sleep_end),
            )
        for a in day_data.activities:
            # BODY-ENTRENO-VINCULO-1 ruling 2: INSERT OR REPLACE, on a PK conflict, would otherwise
            # reset vinculo_manual/vinculo_separado to their column defaults -- read whatever this
            # same row already carries first, and carry it through unchanged.
            previa = conn.execute(
                "SELECT vinculo_manual, vinculo_separado FROM activity WHERE person_id = ? AND "
                "source = ? AND source_id = ?",
                (person_id, src, a["source_id"]),
            ).fetchone()
            vinculo_manual = previa["vinculo_manual"] if previa else None
            vinculo_separado = previa["vinculo_separado"] if previa else 0
            conn.execute(
                "INSERT OR REPLACE INTO activity (person_id, source_id, day, start_local, type, name, "
                "duration_s, distance_m, avg_hr, max_hr, calories, source, vinculo_manual, "
                "vinculo_separado) "
                "VALUES (:person_id, :source_id, :day, :start_local, :type, :name, :duration_s, "
                ":distance_m, :avg_hr, :max_hr, :calories, :source, :vinculo_manual, :vinculo_separado)",
                {**a, "person_id": person_id, "day": d, "source": src,
                 "vinculo_manual": vinculo_manual, "vinculo_separado": vinculo_separado},
            )
            if a.get("type") == "strength_training" and vinculo_manual is None and not vinculo_separado:
                _enlazar_sesion_manual_unica(conn, person_id, d, src, a["source_id"], a["start_local"])


def load_day(conn: sqlite3.Connection, day: str, person_id: int) -> dict:
    """BODY-DESPERTAR-REAL-6B ruling 2/4: the corrected reading, through `daily_metric_efectiva`
    -- Día's own cards (generic grid and the dedicated sleep card) show the person's own corrected
    sleep total, never Garmin's own raw figure directly."""
    metrics = conn.execute(
        "SELECT m.key, m.label, m.unit, m.kind, d.value FROM metric_def m "
        "LEFT JOIN daily_metric_efectiva d ON d.metric_key = m.key AND d.person_id = ? AND d.day = ? "
        "ORDER BY m.rowid",
        (person_id, day),
    ).fetchall()
    sleep = conn.execute(
        "SELECT start_local, end_local FROM sleep_session WHERE person_id = ? AND day = ?",
        (person_id, day),
    ).fetchone()
    activities = merge_linked_training(conn.execute(
        "SELECT * FROM activity WHERE person_id = ? AND day = ? AND estado_sesion = 'completa' "
        "ORDER BY start_local",
        (person_id, day),
    ).fetchall())
    shifts = conn.execute(
        "SELECT * FROM shift WHERE person_id = ? AND day = ? ORDER BY start_local",
        (person_id, day),
    ).fetchall()
    ingesta = conn.execute(
        "SELECT id, ts_local, metric_key, amount, estimado, descripcion FROM ingesta "
        "WHERE person_id = ? AND day = ? ORDER BY COALESCE(ts_local, ''), id",
        (person_id, day),
    ).fetchall()
    periodos_dia = periodos(conn, person_id, day, day)
    zonas_dia = zonas_en_recuperacion(conn, person_id, day)
    activities_out = []
    for a in activities:
        d = dict(a)
        # BODY-LESION-ZONA-1 ruling 2: raw zona codes only (never rendered text -- that stays the
        # caller's job, since this module carries no i18n), the active, non-excluded sets' own
        # categoria intersected with today's own open-lesion zonas. Empty, never None, so every
        # caller can test it the same way whether or not any period is open. BODY-ENTRENO-VINCULO-1
        # ruling 3: for a linked pair, that is the PERSON's own sets (`sets_source`/`sets_source_id`
        # -- the manual row's), never the watch's own unlisted slots.
        if zonas_dia:
            categorias = {s["category"] for s in exercise_sets(conn, person_id, a["sets_source"], a["sets_source_id"])
                          if s["set_type"] == "active" and not s["excluded_by_person"] and s["category"]}
            d["zonas_limitadas"] = sorted(categorias & zonas_dia)
        else:
            d["zonas_limitadas"] = []
        activities_out.append(d)
    return {
        "day": day,
        "metrics": [dict(r) for r in metrics],
        "sleep": dict(sleep) if sleep else None,
        "activities": activities_out,
        "shifts": [dict(r) for r in shifts],
        "ingesta": [dict(r) for r in ingesta],
        "periodos": [dict(r) for r in periodos_dia],
    }


def set_metric(conn, day: str, key: str, value, source: str, person_id: int) -> None:
    if value is None:
        conn.execute("DELETE FROM daily_metric WHERE person_id=? AND day=? AND metric_key=?", (person_id, day, key))
    else:
        conn.execute(
            "INSERT OR REPLACE INTO daily_metric (person_id, day, metric_key, value, source) VALUES (?, ?, ?, ?, ?)",
            (person_id, day, key, value, source),
        )


def series(conn, key: str, start: str, end: str, person_id: int) -> dict[str, float]:
    """Values of one metric for start <= day <= end -- the corrected reading (BODY-DESPERTAR-
    REAL-6B ruling 2), through `daily_metric_efectiva`."""
    rows = conn.execute(
        "SELECT day, value FROM daily_metric_efectiva WHERE person_id=? AND metric_key=? AND day BETWEEN ? AND ?",
        (person_id, key, start, end),
    ).fetchall()
    return {r["day"]: r["value"] for r in rows}


def series_garmin(conn, key: str, start: str, end: str, person_id: int) -> dict[str, float]:
    """Same as `series`, but Garmin's own record, uncorrected -- for a caller that names it wants
    that (BODY-DESPERTAR-REAL-6B ruling 2): body/agente/herramientas.py's own undo/compare path."""
    rows = conn.execute(
        "SELECT day, value FROM daily_metric WHERE person_id=? AND metric_key=? AND day BETWEEN ? AND ?",
        (person_id, key, start, end),
    ).fetchall()
    return {r["day"]: r["value"] for r in rows}


def valores_etapas_garmin(conn, day: str, person_id: int) -> dict[str, float]:
    """BODY-NOCHE-SIN-REM-3: the night's own RAW sleep-stage minutes -- sleep_deep_min,
    sleep_light_min, sleep_rem_min, sleep_awake_min -- read from `daily_metric`, never the view
    (same precedent as `series_garmin` beside `series`), so a caller that must feed
    `captura_sueno.evaluar` or the stage-mapping check (`_verificar_etapas`) still sees a marked
    night's own stored 0 even though `daily_metric_efectiva` now omits that row."""
    rows = conn.execute(
        "SELECT metric_key, value FROM daily_metric WHERE person_id = ? AND day = ? "
        "AND metric_key IN ('sleep_deep_min', 'sleep_light_min', 'sleep_rem_min', 'sleep_awake_min')",
        (person_id, day),
    ).fetchall()
    return {r["metric_key"]: r["value"] for r in rows}


def series_origen(conn, key: str, start: str, end: str, person_id: int) -> dict[str, tuple[float, bool]]:
    """Same window as `series`, but WITH provenance: (value, corregido) from `daily_metric_efectiva`
    in one statement (BODY-DESPERTAR-REAL-6C ruling 1) -- for a caller that must label a corrected
    figure differently from a measured one (vida-v1's `kind: "corrected"`, Main's contract ruling
    2026-11-18)."""
    rows = conn.execute(
        "SELECT day, value, corregido FROM daily_metric_efectiva "
        "WHERE person_id=? AND metric_key=? AND day BETWEEN ? AND ?",
        (person_id, key, start, end),
    ).fetchall()
    return {r["day"]: (r["value"], bool(r["corregido"])) for r in rows}


def person(conn, person_id: int) -> dict:
    return dict(conn.execute("SELECT * FROM person WHERE id = ?", (person_id,)).fetchone())


def set_language(conn, lang: str, person_id: int) -> None:
    with conn:
        conn.execute("UPDATE person SET language = ? WHERE id = ?", (lang, person_id))


def get_trabaja_turnos(conn, person_id: int) -> bool | None:
    """NULL = not answered yet; otherwise True (1) or False (0)."""
    row = conn.execute("SELECT trabaja_turnos FROM person WHERE id = ?", (person_id,)).fetchone()
    value = row["trabaja_turnos"] if row else None
    return None if value is None else bool(value)


def set_trabaja_turnos(conn, value: bool, person_id: int) -> None:
    if not isinstance(value, bool):
        raise TypeError(f"trabaja_turnos must be a bool, got {type(value).__name__}")
    with conn:
        conn.execute("UPDATE person SET trabaja_turnos = ? WHERE id = ?", (int(value), person_id))


def get_aplicar_mcp(conn, person_id: int) -> bool:
    """ORCH-CARLOS-DELEGATES-TIER-1-1 ruling 1: OFF (False) by default, for a person with no
    ajuste_agente row yet, same as every other column of that table."""
    row = conn.execute("SELECT aplicar_mcp FROM ajuste_agente WHERE person_id = ?", (person_id,)).fetchone()
    return bool(row["aplicar_mcp"]) if row else False


def set_aplicar_mcp(conn, person_id: int, value: bool) -> None:
    """Changed only by body/rutas/ajustes.py's own /settings/aplicar_mcp POST, from the person's
    own session (ruling 1) -- never by body/mcp.py, never by an in-app assistant tool, neither of
    which imports this function."""
    if not isinstance(value, bool):
        raise TypeError(f"aplicar_mcp must be a bool, got {type(value).__name__}")
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with conn:
        conn.execute(
            "INSERT INTO ajuste_agente (person_id, aplicar_mcp, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(person_id) DO UPDATE SET aplicar_mcp = excluded.aplicar_mcp, "
            "updated_at = excluded.updated_at",
            (person_id, int(value), now),
        )


def set_racha_piso(conn, person_id: int, habit_id: int | None) -> None:
    """The person's own pick of which habit the strength-session study (BODY-TENDENCIAS-RACHA-
    GRAFICO-1) compares against -- habit_id=None records an explicit "no floor" (ruling 1), kept as
    a row rather than no row, the same shape set_aplicar_mcp above already uses for one setting per
    person. Never validates habit_id against anything -- body/rutas/tendencias.py checks it is this
    person's own active, weekly, readable habit before calling this."""
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with conn:
        conn.execute(
            "INSERT INTO racha_piso (person_id, habit_id, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(person_id) DO UPDATE SET habit_id = excluded.habit_id, "
            "updated_at = excluded.updated_at",
            (person_id, habit_id, now),
        )


def racha_piso_habit_id(conn, person_id: int) -> int | None:
    """The raw stored pick, with no check that it still resolves to a floor -- body/rutas/
    tendencias.py re-checks the habit itself (active, weekly, readable) every time it reads this."""
    row = conn.execute("SELECT habit_id FROM racha_piso WHERE person_id = ?", (person_id,)).fetchone()
    return row["habit_id"] if row else None


def viajes_lugares(conn, person_id: int, desde: str, hasta: str) -> list[dict]:
    """BODY-HISTORIA-VIDA-LUGARES-1 ruling 4: this person's own cached trips whose own
    [starts_at, ends_at] intersects [desde, hasta] (ISO dates, both inclusive) -- one statement,
    oldest first. body/lugares.py's own sincronizar() is the only writer of viaje_lugares."""
    return [dict(r) for r in conn.execute(
        "SELECT ref, starts_at, ends_at, fetched_at FROM viaje_lugares WHERE person_id = ? "
        "AND starts_at <= ? AND ends_at >= ? ORDER BY starts_at",
        (person_id, hasta, desde),
    )]


def altitud_estancia_rango(conn, person_id: int, desde: str, hasta: str) -> list[dict]:
    """This person's own altitud_estancia rows (home AND stay together) overlapping [desde, hasta]
    (ISO dates, both inclusive) -- ONE statement for the whole range, oldest start_day first.
    body/contexto_dia.py splits the result by es_casa; an open row (end_day NULL) always matches,
    whatever desde is."""
    return [dict(r) for r in conn.execute(
        "SELECT id, es_casa, start_day, end_day, altitud_m, fuente, viaje_ref FROM altitud_estancia "
        "WHERE person_id = ? AND start_day <= ? AND (end_day IS NULL OR end_day >= ?) ORDER BY start_day",
        (person_id, hasta, desde),
    )]


def altitud_casa_en(conn, person_id: int, day: str) -> dict | None:
    """This person's own home row covering `day`, or None -- a single-day lookup (not a bulk
    reader like altitud_estancia_rango above), for the registrar_altitud card's own "vs casa" line
    (body/rutas/asistente.py)."""
    row = conn.execute(
        "SELECT altitud_m, fuente FROM altitud_estancia WHERE person_id = ? AND es_casa = 1 "
        "AND start_day <= ? AND (end_day IS NULL OR end_day >= ?)",
        (person_id, day, day),
    ).fetchone()
    return dict(row) if row else None


def validar_altitud_sin_solape(conn, person_id: int, es_casa: bool, start_day: str,
                                end_day: str | None, excluir_id: int | None = None) -> None:
    """Refuses a new or edited altitud_estancia row that would overlap another of this SAME
    person's own rows of the SAME kind (home with home, stay with stay) -- a home row and a stay
    row are allowed to overlap (the stay happens WHILE away from home). Reuses `_solapan`'s own
    interval test (periodos' own overlap rule) against an open end_day by substituting a sentinel
    far-future date, the same way an open period's own end_day already reads as "covers anything
    not entirely before its start". The one validator both `crear_altitud_estancia` below and
    body/agente/herramientas.py's `_registrar_altitud` run against (ORCH-CARLOS-DELEGATES-TIER-1-1
    ruling 4), so a conflict is refused before a proposal is even created, not only at apply time."""
    rows = conn.execute(
        "SELECT id, start_day, end_day FROM altitud_estancia WHERE person_id = ? AND es_casa = ?",
        (person_id, int(bool(es_casa))),
    ).fetchall()
    if excluir_id is not None:
        rows = [r for r in rows if r["id"] != excluir_id]
    hasta_efectivo = end_day if end_day is not None else "9999-12-31"
    for r in _solapan(rows, start_day, hasta_efectivo):
        kind = "una de tus fechas de casa" if es_casa else "una de tus estancias"
        raise ValueError(f"altitud_estancia: se superpone con {kind} (id {r['id']})")


def crear_altitud_estancia(conn, person_id: int, es_casa: bool, start_day: str, altitud_m: int,
                            fuente: str, end_day: str | None = None, viaje_ref: str | None = None) -> int:
    if end_day is not None and end_day < start_day:
        raise ValueError(f"start_day {start_day!r} is after end_day {end_day!r}")
    if fuente not in ("manual", "asistente", "lugares"):
        raise ValueError(f"unknown fuente: {fuente!r}")
    if not (-500 <= altitud_m <= 9000):
        raise ValueError(f"altitud_m out of range (-500..9000): {altitud_m!r}")
    validar_altitud_sin_solape(conn, person_id, es_casa, start_day, end_day)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with conn:
        cur = conn.execute(
            "INSERT INTO altitud_estancia (person_id, es_casa, start_day, end_day, altitud_m, fuente, "
            "viaje_ref, creado_en) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (person_id, int(bool(es_casa)), start_day, end_day, altitud_m, fuente, viaje_ref, now),
        )
    return cur.lastrowid


def borrar_altitud_estancia(conn, person_id: int, altitud_id: int) -> None:
    fila = conn.execute(
        "SELECT 1 FROM altitud_estancia WHERE id = ? AND person_id = ?", (altitud_id, person_id)
    ).fetchone()
    if fila is None:
        raise ValueError("altitud_id: not this person's own row")
    with conn:
        conn.execute("DELETE FROM altitud_estancia WHERE id = ? AND person_id = ?", (altitud_id, person_id))


def lugares_estado(conn, person_id: int) -> dict:
    """ORCH-CARLOS-DELEGATES-TIER-1-1 ruling 6: Ajustes' own one read -- the sync row, if any
    (intento_at/ok_at/motivo all None when this person has never been attempted), plus how many of
    this person's trips are cached right now."""
    row = conn.execute(
        "SELECT intento_at, ok_at, motivo FROM lugares_sync WHERE person_id = ?", (person_id,)
    ).fetchone()
    n = conn.execute("SELECT COUNT(*) FROM viaje_lugares WHERE person_id = ?", (person_id,)).fetchone()[0]
    return {"intento_at": row["intento_at"] if row else None, "ok_at": row["ok_at"] if row else None,
            "motivo": row["motivo"] if row else None, "n_viajes": n}


def trabaja_turnos_si(conn, person_id: int) -> bool:
    """The one predicate every screen slice uses to show or hide Turnos.

    True when the stored value is 1. Also True when it is NULL (never answered) AND the person
    already has at least one row in shift or shift_batch -- read-time inference only, never a
    write, so an explicit "no" (0) is never overridden. This matters because the migration's
    backfill-to-1 (see _migrate) runs only when the trabaja_turnos column is ADDED to an existing
    database; a database CREATED fresh -- every test, and the hosted Body, which starts empty and
    receives shift files from the PC uploader -- never runs that backfill, so a person with shift
    data would otherwise sit at NULL and Turnos would hide from the very person whose shifts are
    arriving (BODY-TURNOS-INFERIR-1). False when the stored value is 0, or NULL with no shift data.
    get_trabaja_turnos is unchanged: it reports only what is stored, so Primeros pasos keeps asking
    while it is NULL."""
    stored = get_trabaja_turnos(conn, person_id)
    if stored is not None:
        return stored
    return conn.execute(
        "SELECT EXISTS("
        "SELECT 1 FROM shift WHERE person_id = ? "
        "UNION SELECT 1 FROM shift_batch WHERE person_id = ?"
        ")",
        (person_id, person_id),
    ).fetchone()[0] == 1


def update_goal_target(conn, goal_id: int, person_id: int, *, target_value: float | None = None,
                        deadline: str | None = None) -> bool:
    """Updates an existing, owned goal's target_value and/or deadline. Returns whether a row
    changed. No screen calls this yet -- body/goals.py has no editor for an active goal's target --
    so this is the assistant proposal's own write path (BODY-ASISTENTE-PROPUESTAS-1), built the same
    way body/goals.py's own setters are: a plain per-field UPDATE, scoped to the owner."""
    sets, vals = [], []
    if target_value is not None:
        sets.append("target_value = ?")
        vals.append(target_value)
    if deadline is not None:
        sets.append("deadline = ?")
        vals.append(deadline)
    if not sets:
        return False
    vals += [goal_id, person_id]
    with conn:
        cur = conn.execute(f"UPDATE goal SET {', '.join(sets)} WHERE id = ? AND person_id = ?", vals)
    return cur.rowcount == 1


def day_values(conn, day: str, person_id: int) -> dict[str, float]:
    """The corrected reading (BODY-DESPERTAR-REAL-6B ruling 2), through `daily_metric_efectiva`."""
    return {r["metric_key"]: r["value"] for r in conn.execute(
        "SELECT metric_key, value FROM daily_metric_efectiva WHERE person_id=? AND day=?", (person_id, day))}


def last_sync(conn, person_id: int) -> str | None:
    r = conn.execute("SELECT MAX(fetched_at) AS t FROM raw_payload WHERE person_id=?", (person_id,)).fetchone()
    return r["t"] if r else None


def days_with_data(conn: sqlite3.Connection, person_id: int) -> list[str]:
    rows = conn.execute(
        "SELECT DISTINCT day FROM daily_metric WHERE person_id = ? AND source = 'garmin' ORDER BY day DESC",
        (person_id,)
    ).fetchall()
    return [r["day"] for r in rows]


# BODY-MOMENTOS-PULL-1: intraday heart-rate/stress payloads, stored under raw_payload's existing
# (person_id, day, kind, source) primary key -- no schema change. Garmin's own `heart_rate`/
# `stress` sub-dicts (garmin_adapter.fetch_intraday's `raw`) are stored exactly as fetched,
# including None/{} for a day out of Garmin's ~130-140 day retention window: an EXPLICIT empty
# marker (chosen over storing nothing at all) so that day is never re-fetched -- pull.traer_
# intradia's "already stored" check reads the same row. Parsing happens on READ
# (garmin_adapter.parse_heart_rate_series/parse_stress_series), so a parser fix never needs a
# re-pull.
INTRADIA_KINDS = ("intradia_fc", "intradia_estres")

# BODY-MOMENTOS-DIA-COMPLETO-1: the watch syncs to the phone in batches, so the last hours of a
# day can reach Garmin's servers hours after that day's local midnight. A fetch taken inside this
# margin after the day's close may be missing those last hours, so it does not count as the day
# being fully stored -- measured from BODY-MOMENTOS-PULL-1 shipping without this margin
# (BODY-EXPERIMENTOS-1-INV: a day fetched mid-evening, or fetched before the watch had synced the
# night, was marked stored forever and never completed).
INTRADIA_MARGEN_CIERRE_H = 6

_INTRADIA_PARSER_NAMES = {
    "intradia_fc": "parse_heart_rate_series",
    "intradia_estres": "parse_stress_series",
}


def guardar_intradia(conn: sqlite3.Connection, person_id: int, day: str, kind: str, payload,
                      source: str = garmin_adapter.SOURCE) -> None:
    """INSERT OR REPLACE under raw_payload's (person_id, day, kind, source) key -- a different
    `source` is a different row, never a replacement of another source's row for the same day and
    kind. `source` defaults to the live API's own tag; body.importar_garmin passes garmin_adapter.
    SOURCE_EXPORT (BODY-GARMIN-IMPORT-1) so an import can never overwrite or delete an API row."""
    if kind not in INTRADIA_KINDS:
        raise ValueError(f"unknown intradia kind: {kind!r}")
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with conn:
        conn.execute(
            "INSERT OR REPLACE INTO raw_payload (person_id, day, kind, source, fetched_at, payload) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (person_id, day, kind, source, now, json.dumps(payload)),
        )


def intradia_almacenado(conn: sqlite3.Connection, person_id: int, day: str) -> bool:
    """Whether this day's intraday payloads are stored AND COMPLETE through the live API --
    fetched at least INTRADIA_MARGEN_CIERRE_H hours after `day`'s end in the person's own zone
    (the next local midnight, converted to UTC), including an out-of-retention day's empty marker
    fetched that late. False for a day never fetched, AND for a day fetched too early to be
    trusted yet -- pull.traer_intradia re-fetches that case, overwriting the earlier, partial row.
    Both kinds are always written together by pull.traer_intradia at the same fetched_at, so
    checking one (intradia_fc) is enough. Filtered to source=garmin_adapter.SOURCE on purpose
    (BODY-GARMIN-IMPORT-1): an export-only day must read as "not yet pulled through the API" so
    the missing-days job (pull._pull_intradia_pendientes) still fetches it when it is inside
    Garmin's API reach, and never skips a day the API has not actually covered."""
    row = conn.execute(
        "SELECT fetched_at FROM raw_payload WHERE person_id = ? AND day = ? AND kind = 'intradia_fc' "
        "AND source = ?",
        (person_id, day, garmin_adapter.SOURCE),
    ).fetchone()
    if row is None:
        return False
    zona = person(conn, person_id)["timezone"]
    cierre_local = datetime.combine(date.fromisoformat(day) + timedelta(days=1), datetime.min.time(),
                                     tzinfo=ZoneInfo(zona))
    umbral_utc = cierre_local.astimezone(timezone.utc) + timedelta(hours=INTRADIA_MARGEN_CIERRE_H)
    fetched_at = datetime.fromisoformat(row["fetched_at"])
    if fetched_at.tzinfo is None:
        fetched_at = fetched_at.replace(tzinfo=timezone.utc)
    return fetched_at >= umbral_utc


def intradia(conn: sqlite3.Connection, person_id: int, day: str, kind: str, zona: str) -> list[tuple[str, float]]:
    """The stored (local_iso, value) series for one day and kind, parsed on read with the
    adapter's own parser. [] for a day never stored, or stored as an empty/null marker.
    Precedence (BODY-GARMIN-IMPORT-1): when both the live API and an import
    (garmin_adapter.SOURCE_EXPORT) hold a row for the same day and kind, the API's own row always
    wins -- ORDER BY picks it first when both exist, without needing a second query."""
    if kind not in INTRADIA_KINDS:
        raise ValueError(f"unknown intradia kind: {kind!r}")
    row = conn.execute(
        "SELECT payload FROM raw_payload WHERE person_id = ? AND day = ? AND kind = ? "
        "ORDER BY (source != ?) LIMIT 1",
        (person_id, day, kind, garmin_adapter.SOURCE),
    ).fetchone()
    if row is None:
        return []
    payload = json.loads(row["payload"])
    parser = getattr(garmin_adapter, _INTRADIA_PARSER_NAMES[kind])
    return list(parser(payload, zona))


# BODY-ENTRENO-DETALLE-1: one activity's full detail -- heart-rate curve, laps, heart-rate-zone
# breakdown -- stored raw in activity_detail and parsed on read, the same intradia-table
# precedent just above (guardar_intradia/intradia_almacenado/intradia).
DETALLE_KINDS = ("detalle", "vueltas", "zonas")


def guardar_detalle_actividad(conn: sqlite3.Connection, person_id: int, source: str, source_id: str,
                               kind: str, payload) -> None:
    """INSERT OR REPLACE under activity_detail's own (person_id, activity_source,
    activity_source_id, kind) key -- the same explicit-empty-marker convention guardar_intradia
    uses: a kind Garmin returned nothing for is stored as an explicit {}/null, never left
    unstored, so pull.traer_detalle_actividad never re-fetches it."""
    if kind not in DETALLE_KINDS:
        raise ValueError(f"unknown activity detail kind: {kind!r}")
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with conn:
        conn.execute(
            "INSERT OR REPLACE INTO activity_detail (person_id, activity_source, "
            "activity_source_id, kind, fetched_at, payload) VALUES (?, ?, ?, ?, ?, ?)",
            (person_id, source, source_id, kind, now, json.dumps(payload)),
        )


def detalle_actividad_almacenado(conn: sqlite3.Connection, person_id: int, source: str, source_id: str) -> bool:
    """True once all three kinds (detalle, vueltas, zonas) are stored for this activity --
    including as an explicit empty marker. False for an activity never fetched, or fetched only
    partially (one of the three Garmin calls failed -- pull.traer_detalle_actividad's own
    _errors handling, the fetch_intraday pattern)."""
    row = conn.execute(
        "SELECT COUNT(DISTINCT kind) AS n FROM activity_detail WHERE person_id = ? AND "
        "activity_source = ? AND activity_source_id = ?",
        (person_id, source, source_id),
    ).fetchone()
    return row["n"] == len(DETALLE_KINDS)


def detalle_actividad(conn: sqlite3.Connection, person_id: int, source: str, source_id: str, kind: str):
    """The stored, parsed form of one activity's one detail kind -- parsed on read with the
    adapter's own parser (garmin_adapter.parse_activity_hr_series/parse_laps/parse_hr_zones), the
    same db.intradia precedent above. The parser's own empty-tuple return for an activity never
    stored, or stored as an empty marker."""
    if kind not in DETALLE_KINDS:
        raise ValueError(f"unknown activity detail kind: {kind!r}")
    row = conn.execute(
        "SELECT payload FROM activity_detail WHERE person_id = ? AND activity_source = ? AND "
        "activity_source_id = ? AND kind = ?",
        (person_id, source, source_id, kind),
    ).fetchone()
    if row is None:
        return ()
    payload = json.loads(row["payload"])
    if kind == "zonas":
        return garmin_adapter.parse_hr_zones(payload)
    zona = person(conn, person_id)["timezone"]
    parser = garmin_adapter.parse_activity_hr_series if kind == "detalle" else garmin_adapter.parse_laps
    return parser(payload, zona)


def actividades_sin_detalle(conn: sqlite3.Connection, person_id: int, desde_dia: str) -> list[str]:
    """This person's Garmin activities (source = garmin_adapter.SOURCE -- a manual session has no
    Garmin id and is never listed) with day >= desde_dia and missing at least one of the three
    detail kinds, NEWEST day first. Returns each activity's own source_id -- pull._pull_detalle_
    pendientes fetches them through pull.traer_detalle_actividad."""
    rows = conn.execute(
        "SELECT source_id FROM activity WHERE person_id = ? AND source = ? AND day >= ? AND "
        "source_id NOT IN (SELECT activity_source_id FROM activity_detail WHERE person_id = ? "
        "AND activity_source = ? GROUP BY activity_source_id HAVING COUNT(DISTINCT kind) = ?) "
        "ORDER BY day DESC, source_id DESC",
        (person_id, garmin_adapter.SOURCE, desde_dia, person_id, garmin_adapter.SOURCE, len(DETALLE_KINDS)),
    ).fetchall()
    return [r["source_id"] for r in rows]


def sueno_minuto_a_minuto(conn: sqlite3.Connection, person_id: int, day: str, zona: str) -> dict:
    """The night's own per-minute arrays (heart rate, HRV, stages, movement, SpO2), parsed on
    read from `day`'s already-stored 'sleep' raw_payload (save_day's own kind) with
    garmin_adapter.parse_sleep_series -- no fetch of its own; the sleep payload is already pulled
    by every day's ordinary sync (BODY-ENTRENO-DETALLE-1 ruling 6). {} for a day never stored, or
    with no per-minute array present. Same source precedence as intradia() above, though today
    only the live API (never body.importar_garmin) ever writes kind='sleep'."""
    row = conn.execute(
        "SELECT payload FROM raw_payload WHERE person_id = ? AND day = ? AND kind = 'sleep' "
        "ORDER BY (source != ?) LIMIT 1",
        (person_id, day, garmin_adapter.SOURCE),
    ).fetchone()
    if row is None:
        return {}
    return garmin_adapter.parse_sleep_series(json.loads(row["payload"]), zona)


def despertar_correcciones(conn: sqlite3.Connection, person_id: int, day: str) -> dict[str, dict]:
    """BODY-DESPERTAR-REAL-6A-R2 ruling 1: both kinds of this person's own correction for one day,
    read beside Garmin's own sleep_session row (never merged into it), in one statement -- keyed
    by tipo. {} for a day with neither. BODY-SUENO-INICIO-2 ruling 1: `dia_offset` rides along for
    every tipo (0 except on a 'dormido' row)."""
    rows = conn.execute(
        "SELECT tipo, hora_local, dia_offset, modelo_version, origen, creada_en FROM despertar_correccion "
        "WHERE person_id = ? AND day = ?", (person_id, day),
    ).fetchall()
    return {r["tipo"]: dict(r) for r in rows}


def despertar_correcciones_rango(conn: sqlite3.Connection, person_id: int, desde: str, hasta: str
                                  ) -> dict[str, dict[str, dict]]:
    """The same, over a range of days in one statement (BODY-DESPERTAR-REAL-6B's own seam) --
    keyed by day, then by tipo."""
    rows = conn.execute(
        "SELECT day, tipo, hora_local, dia_offset, modelo_version, origen, creada_en FROM despertar_correccion "
        "WHERE person_id = ? AND day BETWEEN ? AND ?", (person_id, desde, hasta),
    ).fetchall()
    out: dict[str, dict[str, dict]] = {}
    for r in rows:
        out.setdefault(r["day"], {})[r["tipo"]] = dict(r)
    return out


def guardar_despertar_correccion(conn: sqlite3.Connection, person_id: int, day: str, tipo: str, hora_local: str,
                                  modelo_version: str | None, origen: str, dia_offset: int = 0) -> None:
    """Replaces this day's own correction for `tipo` only -- one row per (person_id, day, tipo);
    the OTHER tipo's row (if any) and Garmin's own sleep_session row are both untouched.
    BODY-SUENO-INICIO-2 ruling 1: `dia_offset` defaults to 0 -- every existing caller (every tipo
    but 'dormido') never passes it."""
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with conn:
        conn.execute(
            "INSERT INTO despertar_correccion (person_id, day, tipo, hora_local, dia_offset, modelo_version, "
            "origen, creada_en) VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(person_id, day, tipo) DO UPDATE SET hora_local = excluded.hora_local, "
            "dia_offset = excluded.dia_offset, modelo_version = excluded.modelo_version, "
            "origen = excluded.origen, creada_en = excluded.creada_en",
            (person_id, day, tipo, hora_local, dia_offset, modelo_version, origen, now),
        )


def borrar_despertar_correccion(conn: sqlite3.Connection, person_id: int, day: str, tipo: str) -> None:
    with conn:
        conn.execute(
            "DELETE FROM despertar_correccion WHERE person_id = ? AND day = ? AND tipo = ?",
            (person_id, day, tipo),
        )


# BODY-SUENO-LLEGADA-1 ruling 1: nothing else reads a `llegada_sueno` row this old, so a generous
# bound kept well past the report's own 14-night default is enough -- a named constant rather than
# a bare number, so a future caller who widens the report's own reach can see why this number is
# what it is without re-deriving it.
LLEGADA_RETENCION_DIAS = 400


def registrar_llegada_sueno(conn: sqlite3.Connection, person_id: int, day: str, noche_fin: str | None,
                             reloj_en_llegada: datetime | None, via: str) -> None:
    """BODY-SUENO-LLEGADA-1 ruling 2: first write wins -- INSERT OR IGNORE, never UPDATEd, so a
    refetch of the same night (an empty early fetch that a later non-empty one claims, or a plain
    resync) never moves `primera_llegada_en`/`via` once a row for this (person_id, day) exists.
    `reloj_en_llegada` is the watch's own last-contact instant the caller already read in THIS SAME
    pull (`pull._registrar_reloj_si_hay`) -- this function never reads garmin_cuenta itself, and
    None here is stored as NULL, never a stale cached value.

    Also sweeps this person's own rows older than LLEGADA_RETENCION_DIAS (ruling 1): no retention
    sweep job exists yet for a table this new and this small, so the capture write does it
    instead, one DELETE per person per run -- in the same transaction as the write above."""
    now = datetime.now(timezone.utc)
    corte = (now - timedelta(days=LLEGADA_RETENCION_DIAS)).date().isoformat()
    with conn:
        conn.execute(
            "INSERT OR IGNORE INTO llegada_sueno (person_id, day, noche_fin, primera_llegada_en, "
            "reloj_en_llegada, via) VALUES (?, ?, ?, ?, ?, ?)",
            (person_id, day, noche_fin, now.isoformat(timespec="seconds"),
             reloj_en_llegada.isoformat(timespec="seconds") if reloj_en_llegada is not None else None, via),
        )
        conn.execute("DELETE FROM llegada_sueno WHERE person_id = ? AND day < ?", (person_id, corte))


def llegadas_sueno(conn: sqlite3.Connection, person_id: int, desde: str, hasta: str) -> list[dict]:
    """This person's own `llegada_sueno` rows in [desde, hasta], oldest first -- the one read both
    `leer_llegada_sueno` and `python -m body.llegada_sueno` build on, never a second query."""
    rows = conn.execute(
        "SELECT day, noche_fin, primera_llegada_en, reloj_en_llegada, via FROM llegada_sueno "
        "WHERE person_id = ? AND day BETWEEN ? AND ? ORDER BY day",
        (person_id, desde, hasta),
    ).fetchall()
    return [dict(r) for r in rows]


def save_exercise_sets(conn: sqlite3.Connection, person_id: int, source: str, source_id: str, sets) -> None:
    """Upserts one activity's per-set detail from a Garmin re-read (BODY-ENTRENO-PULL-1): writes
    only the watch's own columns (`garmin_*`, `set_type`, `updated_at`) on the UNIQUE slot
    (person_id, activity_source, activity_source_id, set_order) -- a person's correction
    (`person_*`, `corrected_by_person`) is never touched here, so it survives every later sync
    (BODY-ENTRENO-1-INV Q2). `sets` is stored 1-indexed in the order given (each item an
    `ExerciseSet`-shaped object: `.set_type`, `.category`, `.exercise`, `.reps`, `.weight_value`,
    `.weight_unit`, `.duration_s`, `.start_local`). A slot beyond `len(sets)` -- the watch no
    longer reports it -- is removed unless the person corrected it. Requires the activity row
    (person_id, source, source_id) to already exist -- the table's own FK."""
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with conn:
        for i, s in enumerate(sets, start=1):
            conn.execute(
                "INSERT INTO workout_set (person_id, activity_source, activity_source_id, set_order, "
                "set_type, garmin_category, garmin_exercise, garmin_reps, garmin_weight_value, "
                "garmin_weight_unit, garmin_duration_s, garmin_start_local, person_category, "
                "person_exercise, person_reps, person_weight_kg, person_note, corrected_by_person, "
                "created_at, updated_at) "
                "VALUES (:person_id, :activity_source, :activity_source_id, :set_order, :set_type, "
                ":garmin_category, :garmin_exercise, :garmin_reps, :garmin_weight_value, "
                ":garmin_weight_unit, :garmin_duration_s, :garmin_start_local, NULL, NULL, NULL, "
                "NULL, NULL, 0, :created_at, :updated_at) "
                "ON CONFLICT (person_id, activity_source, activity_source_id, set_order) DO UPDATE SET "
                "set_type = excluded.set_type, garmin_category = excluded.garmin_category, "
                "garmin_exercise = excluded.garmin_exercise, garmin_reps = excluded.garmin_reps, "
                "garmin_weight_value = excluded.garmin_weight_value, "
                "garmin_weight_unit = excluded.garmin_weight_unit, "
                "garmin_duration_s = excluded.garmin_duration_s, "
                "garmin_start_local = excluded.garmin_start_local, updated_at = excluded.updated_at",
                {
                    "person_id": person_id, "activity_source": source, "activity_source_id": source_id,
                    "set_order": i, "set_type": s.set_type, "garmin_category": s.category,
                    "garmin_exercise": s.exercise, "garmin_reps": s.reps,
                    "garmin_weight_value": s.weight_value, "garmin_weight_unit": s.weight_unit,
                    "garmin_duration_s": s.duration_s, "garmin_start_local": s.start_local,
                    "created_at": now, "updated_at": now,
                },
            )
        conn.execute(
            "DELETE FROM workout_set WHERE person_id = ? AND activity_source = ? AND "
            "activity_source_id = ? AND set_order > ? AND corrected_by_person = 0",
            (person_id, source, source_id, len(sets)),
        )


def correct_exercise_set(conn: sqlite3.Connection, person_id: int, source: str, source_id: str,
                          set_order: int, *, exercise: str | None = None, category: str | None = None,
                          reps: float | None = None, weight_kg: float | None = None,
                          note: str | None = None) -> None:
    """Writes a person's correction to one set slot. Person-scoped by construction: the UNIQUE
    slot a conflict can land on always includes this `person_id`, so this can never touch another
    person's row. Creates the slot if the watch never reported it (`set_type` defaults to
    'active', since a correction describes a worked set) -- a set the watch missed. On an
    existing slot, only the fields actually given (not None) replace the stored `person_*` value;
    a field left out keeps whatever correction was already there. Never touches `garmin_*` or
    `set_type` on an existing slot (BODY-ENTRENO-1-INV Q2)."""
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with conn:
        conn.execute(
            "INSERT INTO workout_set (person_id, activity_source, activity_source_id, set_order, "
            "set_type, person_category, person_exercise, person_reps, person_weight_kg, person_note, "
            "corrected_by_person, created_at, updated_at) "
            "VALUES (:person_id, :activity_source, :activity_source_id, :set_order, 'active', "
            ":category, :exercise, :reps, :weight_kg, :note, 1, :created_at, :updated_at) "
            "ON CONFLICT (person_id, activity_source, activity_source_id, set_order) DO UPDATE SET "
            "person_category = COALESCE(:category, workout_set.person_category), "
            "person_exercise = COALESCE(:exercise, workout_set.person_exercise), "
            "person_reps = COALESCE(:reps, workout_set.person_reps), "
            "person_weight_kg = COALESCE(:weight_kg, workout_set.person_weight_kg), "
            "person_note = COALESCE(:note, workout_set.person_note), "
            "corrected_by_person = 1, updated_at = :updated_at",
            {
                "person_id": person_id, "activity_source": source, "activity_source_id": source_id,
                "set_order": set_order, "category": category, "exercise": exercise, "reps": reps,
                "weight_kg": weight_kg, "note": note, "created_at": now, "updated_at": now,
            },
        )


def create_manual_session(conn: sqlite3.Connection, person_id: int, day: str, start_local: str | None,
                           title: str, duration_s: float | None = None) -> str:
    """Creates an `activity` row for a session the watch never recorded (`source = 'manual'`),
    filling only columns the `activity` table already has -- `title` maps to `name`; there is no
    manual `type`. Returns the generated `source_id`, for `save_exercise_sets`/
    `correct_exercise_set` to key that session's sets to."""
    source_id = f"manual-{uuid.uuid4().hex}"
    with conn:
        conn.execute(
            "INSERT INTO activity (person_id, source_id, day, start_local, type, name, duration_s, "
            "distance_m, avg_hr, max_hr, calories, source) "
            "VALUES (?, ?, ?, ?, NULL, ?, ?, NULL, NULL, NULL, NULL, 'manual')",
            (person_id, source_id, day, start_local, title, duration_s),
        )
        # BODY-ENTRENO-VINCULO-2 ruling 1: the mirror of save_day's own watch-side auto-link, for
        # the direction BODY-ENTRENO-VINCULO-2-INV found unlinked -- a manual session logged AFTER
        # the watch's own strength row already synced.
        _enlazar_reloj_unico(conn, person_id, day, source_id, start_local)
    return source_id


# ---- BODY-ENTRENO-EN-VIVO-1: a session started but not finished, sets written as they are done --
# the backend for the player that follows the muscle round's "Add to Today". ORCH-CARLOS-DELEGATES-
# TIER-1-1's own rulings: an idle session closes itself and keeps its sets (ruling 2); one open
# session per person (ruling 3), the partial unique index above the last-resort guard.

SESION_INACTIVA_HORAS = 6


def _ahora_local_de(conn: sqlite3.Connection, person_id: int, ahora: datetime) -> datetime:
    """`ahora` (a timezone-aware instant, the caller's own clock) read in THIS person's own local
    wall clock, naive (the same frame `activity.start_local` already spells every session in) --
    the one place every live-session writer below converts before touching a text column, so
    `cerrar_sesiones_inactivas`'s own elapsed-time subtraction is always comparing like with like."""
    tz = ZoneInfo(person(conn, person_id).get("timezone") or "America/Bogota")
    return ahora.astimezone(tz).replace(tzinfo=None)


def cerrar_sesiones_inactivas(conn: sqlite3.Connection, person_id: int, ahora: datetime) -> None:
    """Ruling 2: a session `en_curso` whose newest set (or its own start, when it has no set) is
    older than SESION_INACTIVA_HORAS is closed -- with at least one set, it becomes `completa` and
    its `duration_s` is the span from start to that last set (the work done was real, so it
    counts); with no set, the row (and the empty slot it holds in the partial unique index) is
    deleted outright (nothing happened). Called at the start of a new live session (ruling 3) and
    once per person in the sync path (body/pull.py), so no reader ever waits on it. Person-scoped
    by construction -- every statement below carries this `person_id`."""
    ahora_local = _ahora_local_de(conn, person_id, ahora)
    abiertas = conn.execute(
        "SELECT source_id, start_local FROM activity WHERE person_id = ? AND source = 'manual' AND "
        "estado_sesion = 'en_curso'",
        (person_id,),
    ).fetchall()
    with conn:
        for fila in abiertas:
            ultimo = conn.execute(
                "SELECT MAX(updated_at) AS u FROM workout_set WHERE person_id = ? AND "
                "activity_source = 'manual' AND activity_source_id = ?",
                (person_id, fila["source_id"]),
            ).fetchone()["u"]
            referencia = ultimo or fila["start_local"]
            if referencia is None:
                continue  # no start_local and no set -- never expected, leave it for a person to find
            try:
                ref_dt = datetime.fromisoformat(referencia)
            except ValueError:
                continue
            if (ahora_local - ref_dt).total_seconds() / 3600 < SESION_INACTIVA_HORAS:
                continue
            if ultimo is not None:
                inicio = datetime.fromisoformat(fila["start_local"]) if fila["start_local"] else ref_dt
                duracion_s = max((ref_dt - inicio).total_seconds(), 0.0)
                conn.execute(
                    "UPDATE activity SET estado_sesion = 'completa', duration_s = ? WHERE person_id = ? "
                    "AND source = 'manual' AND source_id = ?",
                    (duracion_s, person_id, fila["source_id"]),
                )
            else:
                conn.execute(
                    "DELETE FROM workout_set WHERE person_id = ? AND activity_source = 'manual' AND "
                    "activity_source_id = ?", (person_id, fila["source_id"]),
                )
                conn.execute(
                    "DELETE FROM activity WHERE person_id = ? AND source = 'manual' AND source_id = ?",
                    (person_id, fila["source_id"]),
                )


def empezar_sesion_en_vivo(conn: sqlite3.Connection, person_id: int, ahora: datetime, *,
                            plan_id: int | None = None, tipo: str | None, nombre: str) -> dict:
    """Ruling 3: first closes this person's own idle sessions (ruling 2), then returns the one
    still open (resume -- creates nothing), or starts a new one: source 'manual', the same
    source_id scheme `create_manual_session` uses, `start_local` = `ahora`'s own local time,
    `estado_sesion = 'en_curso'`, no duration -- never through `create_manual_session` itself,
    which would also run the watch-side auto-link (ruling 5: a watch row must never link to a
    session that is not finished yet). Returns {'source_id', 'plan_id', 'start_local', 'reanudada'}
    -- `reanudada` True when an already-open session was returned instead of a new one."""
    cerrar_sesiones_inactivas(conn, person_id, ahora)
    with conn:
        abierta = conn.execute(
            "SELECT source_id, plan_id, start_local FROM activity WHERE person_id = ? AND "
            "source = 'manual' AND estado_sesion = 'en_curso'",
            (person_id,),
        ).fetchone()
        if abierta is not None:
            return {"source_id": abierta["source_id"], "plan_id": abierta["plan_id"],
                    "start_local": abierta["start_local"], "reanudada": True}
        local_dt = _ahora_local_de(conn, person_id, ahora)
        day = local_dt.date().isoformat()
        start_local = local_dt.isoformat(timespec="seconds")
        source_id = f"manual-{uuid.uuid4().hex}"
        conn.execute(
            "INSERT INTO activity (person_id, source_id, day, start_local, type, name, duration_s, "
            "distance_m, avg_hr, max_hr, calories, source, estado_sesion, plan_id) VALUES "
            "(?, ?, ?, ?, ?, ?, NULL, NULL, NULL, NULL, NULL, 'manual', 'en_curso', ?)",
            (person_id, source_id, day, start_local, tipo, nombre, plan_id),
        )
        return {"source_id": source_id, "plan_id": plan_id, "start_local": start_local, "reanudada": False}


def _sesion_en_vivo_de(conn: sqlite3.Connection, person_id: int, source_id: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT estado_sesion, start_local, plan_id, day FROM activity WHERE person_id = ? AND "
        "source = 'manual' AND source_id = ? AND estado_sesion = 'en_curso'",
        (person_id, source_id),
    ).fetchone()


def registrar_serie_en_vivo(conn: sqlite3.Connection, person_id: int, source_id: str, ahora: datetime, *,
                             set_order: int | None = None, category: str | None = None,
                             exercise: str | None = None, reps: float | None = None,
                             weight_kg: float | None = None, note: str | None = None) -> int:
    """Ruling 4: writes one `workout_set` row for a session that is THIS person's own and still
    `en_curso` -- refused otherwise (another person's source_id, or one already finished or
    discarded). Reuses `correct_exercise_set`'s own ON CONFLICT DO UPDATE upsert shape (db.py
    ~3996-4025), timestamped with `ahora`'s own local wall clock (the same frame `start_local`
    already uses) rather than the real clock, so `cerrar_sesiones_inactivas`'s elapsed-time
    subtraction stays comparable. `set_order` auto-increments (this session's own highest + 1) when
    not given, so the player calls this once per set with no bookkeeping of its own. Returns the
    `set_order` written."""
    if _sesion_en_vivo_de(conn, person_id, source_id) is None:
        raise ValueError("source_id: not an open live session of this person's own")
    ts = _ahora_local_de(conn, person_id, ahora).isoformat(timespec="seconds")
    with conn:
        if set_order is None:
            set_order = conn.execute(
                "SELECT COALESCE(MAX(set_order), 0) + 1 AS n FROM workout_set WHERE person_id = ? AND "
                "activity_source = 'manual' AND activity_source_id = ?", (person_id, source_id),
            ).fetchone()["n"]
        conn.execute(
            "INSERT INTO workout_set (person_id, activity_source, activity_source_id, set_order, "
            "set_type, person_category, person_exercise, person_reps, person_weight_kg, person_note, "
            "corrected_by_person, created_at, updated_at) VALUES (:person_id, 'manual', :source_id, "
            ":set_order, 'active', :category, :exercise, :reps, :weight_kg, :note, 1, :ts, :ts) "
            "ON CONFLICT (person_id, activity_source, activity_source_id, set_order) DO UPDATE SET "
            "person_category = :category, person_exercise = :exercise, person_reps = :reps, "
            "person_weight_kg = :weight_kg, person_note = :note, corrected_by_person = 1, updated_at = :ts",
            {"person_id": person_id, "source_id": source_id, "set_order": set_order, "category": category,
             "exercise": exercise, "reps": reps, "weight_kg": weight_kg, "note": note, "ts": ts},
        )
    return set_order


def terminar_sesion_en_vivo(conn: sqlite3.Connection, person_id: int, source_id: str, ahora: datetime) -> None:
    """Ruling 4: finishes THIS person's own `en_curso` session -- refused otherwise. Sets `completa`
    and `duration_s` (start to `ahora`'s own local time); when the session carries a `plan_id`,
    marks that plan row `done` through `anotar_sesion_plan`, the one writer of `plan.status`, never
    a second UPDATE path -- its current note/origin ride through unchanged, only `status` moves.
    Then runs the existing watch-side auto-link once (`_enlazar_reloj_unico`), so a watch row that
    already synced before this session finished links to it now (ruling 5 keeps every reader from
    seeing the half-done session in the meantime)."""
    fila = _sesion_en_vivo_de(conn, person_id, source_id)
    if fila is None:
        raise ValueError("source_id: not an open live session of this person's own")
    fin_local = _ahora_local_de(conn, person_id, ahora)
    inicio = datetime.fromisoformat(fila["start_local"]) if fila["start_local"] else fin_local
    duracion_s = max((fin_local - inicio).total_seconds(), 0.0)
    with conn:
        conn.execute(
            "UPDATE activity SET estado_sesion = 'completa', duration_s = ? WHERE person_id = ? AND "
            "source = 'manual' AND source_id = ?",
            (duracion_s, person_id, source_id),
        )
        if fila["plan_id"] is not None:
            plan_fila = conn.execute(
                "SELECT nota_sesion, nota_sesion_en, nota_sesion_origen FROM plan WHERE id = ? AND "
                "person_id = ?", (fila["plan_id"], person_id),
            ).fetchone()
            if plan_fila is not None:
                anotar_sesion_plan(conn, person_id, fila["plan_id"], plan_fila["nota_sesion"],
                                    plan_fila["nota_sesion_en"], "done", plan_fila["nota_sesion_origen"])
        _enlazar_reloj_unico(conn, person_id, fila["day"], source_id, fila["start_local"])


def descartar_sesion_en_vivo(conn: sqlite3.Connection, person_id: int, source_id: str) -> None:
    """Ruling 4: the person's own "discard" -- deletes an `en_curso` session and its sets outright.
    Refused on another person's source_id or one already finished."""
    if _sesion_en_vivo_de(conn, person_id, source_id) is None:
        raise ValueError("source_id: not an open live session of this person's own")
    with conn:
        conn.execute(
            "DELETE FROM workout_set WHERE person_id = ? AND activity_source = 'manual' AND "
            "activity_source_id = ?", (person_id, source_id),
        )
        conn.execute(
            "DELETE FROM activity WHERE person_id = ? AND source = 'manual' AND source_id = ?",
            (person_id, source_id),
        )


_FACTOR_UNIDAD_RELOJ = {"g": 0.001, "kg": 1.0, "lb": 0.45359237, "lbs": 0.45359237}


def _peso_kg_de_reloj(value: float | None, unit: str | None) -> tuple[float | None, str | None]:
    """A watch set's raw weight pair converted to kilograms for display (BODY-SERIES-GRAMOS-1
    ruling 1): grams and pounds are Garmin's own send-shapes (BODY-SERIES-UNIDAD-1); kilograms
    pass through. Rounded to 0.1 kg. An unknown unit, or no value, shows no weight rather than a
    guessed number -- the raw pair stays available under the row's `garmin` sub-dict."""
    if value is None or unit is None:
        return None, None
    factor = _FACTOR_UNIDAD_RELOJ.get(unit)
    if factor is None:
        return None, None
    return round(value * factor, 1), "kg"


def exercise_sets(conn: sqlite3.Connection, person_id: int, source: str, source_id: str) -> list[dict]:
    """One activity's sets in order, each with the display value (the person's correction when
    `corrected_by_person`, else the watch's reading, converted to kilograms -- ruling 1) and both
    originals -- for the assistant to read. Person-scoped by the WHERE clause: a row can never
    surface for another person's id.

    BODY-SERIES-ORDEN-1 ruling 1: a slot the person corrected reads as `set_type` 'active' here,
    whatever the watch's own alternating active/rest slot said -- this is the ONE place every
    reader (leer_entreno, the registrar_entreno/descartar_series tools) sees that translation,
    since they all read sets through this function. `excluded_by_person` (ruling 3) is carried
    through as its own field, never folded into `set_type`, so a caller can tell "a rest slot" from
    "a watch set the person marked as not done"."""
    rows = conn.execute(
        "SELECT * FROM workout_set WHERE person_id = ? AND activity_source = ? AND "
        "activity_source_id = ? ORDER BY set_order",
        (person_id, source, source_id),
    ).fetchall()
    out = []
    for r in rows:
        corrected = bool(r["corrected_by_person"])
        set_type = "active" if corrected else r["set_type"]
        if corrected:
            weight_value = r["person_weight_kg"]
            weight_unit = "kg" if weight_value is not None else None
        else:
            weight_value, weight_unit = _peso_kg_de_reloj(r["garmin_weight_value"], r["garmin_weight_unit"])
        out.append({
            "set_order": r["set_order"],
            "set_type": set_type,
            "corrected_by_person": corrected,
            "excluded_by_person": bool(r["excluded_by_person"]),
            "exercise": r["person_exercise"] if corrected else r["garmin_exercise"],
            "category": r["person_category"] if corrected else r["garmin_category"],
            "reps": r["person_reps"] if corrected else r["garmin_reps"],
            "weight_value": weight_value,
            "weight_unit": weight_unit,
            "note": r["person_note"],
            "duration_s": r["garmin_duration_s"],
            "start_local": r["garmin_start_local"],
            "garmin": {
                "category": r["garmin_category"], "exercise": r["garmin_exercise"],
                "reps": r["garmin_reps"], "weight_value": r["garmin_weight_value"],
                "weight_unit": r["garmin_weight_unit"], "duration_s": r["garmin_duration_s"],
                "start_local": r["garmin_start_local"],
            },
            "person": {
                "category": r["person_category"], "exercise": r["person_exercise"],
                "reps": r["person_reps"], "weight_kg": r["person_weight_kg"], "note": r["person_note"],
            },
        })
    return out


def set_series_excluida(conn: sqlite3.Connection, person_id: int, source: str, source_id: str,
                         set_order: int, excluded: bool) -> None:
    """Toggles one watch slot's `excluded_by_person` (BODY-SERIES-ORDEN-1 ruling 3): the person's
    own "this did not happen", undoable back to 0. A direct UPDATE on the slot's own unique key --
    the caller's drift check already confirms the slot exists, so this never creates one."""
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with conn:
        conn.execute(
            "UPDATE workout_set SET excluded_by_person = ?, updated_at = ? WHERE person_id = ? AND "
            "activity_source = ? AND activity_source_id = ? AND set_order = ?",
            (int(excluded), now, person_id, source, source_id, set_order),
        )


# ---- BODY-SERIES-REEMPAREJAR-1: bringing the watch's own timings onto untimed rows -----------------

# The seven watch-owned columns a pair's own `antes`/`despues` carries (ruling 2) -- shared with
# body/agente/propuestas.py's own drift checks, so the column list is named once, not retyped.
COLUMNAS_RELOJ_EMPAREJAMIENTO = ("garmin_category", "garmin_exercise", "garmin_reps",
                                  "garmin_weight_value", "garmin_weight_unit", "garmin_duration_s",
                                  "garmin_start_local")


def planear_emparejamiento(conn: sqlite3.Connection, person_id: int, source: str, source_id: str,
                            sets_reloj) -> dict:
    """Ruling 2: pairs this session's own stored ACTIVE rows (in `set_order`, excluded rows
    included -- an excluded set still took a slot on the watch) with the watch's own ACTIVE items
    (`sets_reloj`, rest items dropped -- finding f: rests come from the gaps between timed sets,
    never stored), position by position. Pure: no write, only a plan `aplicar_emparejamiento` may
    later apply. A stored row already carrying a `garmin_start_local` must match the watch item at
    its own position exactly, or the WHOLE plan is `no_alinea` -- the watch's slots do not line up
    with what is stored, never guessed past. An untimed row (`garmin_start_local IS NULL`) ADOPTS
    that position's watch item -- never a `person_*` column, `corrected_by_person`, `set_type` or
    `set_order`, only the seven watch columns. More stored rows than watch items leave the extras
    `sin_par`; more watch items than rows leave the extras `reloj_sobrantes`, never added."""
    activos_reloj = [s for s in sets_reloj if s.set_type == "active"]
    if not activos_reloj:
        return {"estado": "sin_series_reloj", "pares": [], "ya_emparejadas": 0, "sin_par": 0,
                "reloj_sobrantes": 0}
    filas = conn.execute(
        "SELECT set_order, garmin_category, garmin_exercise, garmin_reps, garmin_weight_value, "
        "garmin_weight_unit, garmin_duration_s, garmin_start_local FROM workout_set WHERE "
        "person_id = ? AND activity_source = ? AND activity_source_id = ? AND set_type = 'active' "
        "ORDER BY set_order",
        (person_id, source, source_id),
    ).fetchall()
    n = min(len(filas), len(activos_reloj))
    pares, ya_emparejadas = [], 0
    for i in range(n):
        fila, watch = filas[i], activos_reloj[i]
        if fila["garmin_start_local"] is not None:
            if fila["garmin_start_local"] != watch.start_local:
                return {"estado": "no_alinea", "pares": [], "ya_emparejadas": 0, "sin_par": 0,
                        "reloj_sobrantes": 0}
            ya_emparejadas += 1
            continue
        pares.append({
            "set_order": fila["set_order"],
            "antes": {c: fila[c] for c in COLUMNAS_RELOJ_EMPAREJAMIENTO},
            "despues": {
                "garmin_category": watch.category, "garmin_exercise": watch.exercise,
                "garmin_reps": watch.reps, "garmin_weight_value": watch.weight_value,
                "garmin_weight_unit": watch.weight_unit, "garmin_duration_s": watch.duration_s,
                "garmin_start_local": watch.start_local,
            },
        })
    sin_par, reloj_sobrantes = len(filas) - n, len(activos_reloj) - n
    if not pares:
        return {"estado": "nada_que_emparejar", "pares": [], "ya_emparejadas": ya_emparejadas,
                "sin_par": sin_par, "reloj_sobrantes": reloj_sobrantes}
    return {"estado": "listo", "pares": pares, "ya_emparejadas": ya_emparejadas, "sin_par": sin_par,
            "reloj_sobrantes": reloj_sobrantes}


def aplicar_emparejamiento(conn: sqlite3.Connection, person_id: int, source: str, source_id: str,
                            pares: list[dict]) -> None:
    """Ruling 3: writes each pair's own `despues` (the watch's seven columns) onto its own
    `set_order`, guarded by `garmin_start_local IS NULL` -- the row must still be untimed, exactly
    as `planear_emparejamiento` found it. One transaction for the whole plan; any single guard miss
    (the row gained timing since the plan was made) rolls the WHOLE apply back and raises, rather
    than writing some pairs and not others."""
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with conn:
        for par in pares:
            despues = par["despues"]
            cur = conn.execute(
                "UPDATE workout_set SET garmin_category = ?, garmin_exercise = ?, garmin_reps = ?, "
                "garmin_weight_value = ?, garmin_weight_unit = ?, garmin_duration_s = ?, "
                "garmin_start_local = ?, updated_at = ? WHERE person_id = ? AND activity_source = ? "
                "AND activity_source_id = ? AND set_order = ? AND garmin_start_local IS NULL",
                (despues["garmin_category"], despues["garmin_exercise"], despues["garmin_reps"],
                 despues["garmin_weight_value"], despues["garmin_weight_unit"], despues["garmin_duration_s"],
                 despues["garmin_start_local"], now, person_id, source, source_id, par["set_order"]),
            )
            if cur.rowcount != 1:
                raise ValueError("emparejamiento: la serie cambió desde el plan")


def deshacer_emparejamiento(conn: sqlite3.Connection, person_id: int, source: str, source_id: str,
                             pares: list[dict]) -> None:
    """The mirror of `aplicar_emparejamiento`: restores each pair's own `antes` exactly, guarded by
    the row still holding exactly what `aplicar_emparejamiento` wrote (`despues`) -- any rowcount
    miss (something else changed the row since apply) rolls the WHOLE undo back and raises."""
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with conn:
        for par in pares:
            antes, despues = par["antes"], par["despues"]
            cur = conn.execute(
                "UPDATE workout_set SET garmin_category = ?, garmin_exercise = ?, garmin_reps = ?, "
                "garmin_weight_value = ?, garmin_weight_unit = ?, garmin_duration_s = ?, "
                "garmin_start_local = ?, updated_at = ? WHERE person_id = ? AND activity_source = ? "
                "AND activity_source_id = ? AND set_order = ? AND garmin_start_local = ?",
                (antes["garmin_category"], antes["garmin_exercise"], antes["garmin_reps"],
                 antes["garmin_weight_value"], antes["garmin_weight_unit"], antes["garmin_duration_s"],
                 antes["garmin_start_local"], now, person_id, source, source_id, par["set_order"],
                 despues["garmin_start_local"]),
            )
            if cur.rowcount != 1:
                raise ValueError("emparejamiento: la serie cambió desde que se aplicó")


# ---- experimentos (wave 9, BODY-EXPERIMENTOS-ESQUEMA-1) --------------------------------------------

# intradia's own metric vocabulary -- unlike tipo 'dia', never checked against metric_def, since an
# intraday window reads the clock's own series (body/lector.py), not a daily aggregate.
METRICAS_INTRADIA = ("heart_rate", "stress")


class ExperimentoInvalido(ValueError):
    """One of `validar_experimento`'s three shapes was wrong -- a ValueError subclass (so existing
    `except ValueError`/`assertRaises(ValueError)` callers are untouched), but a Body-owned class
    (body/errores.py's `texto_propio` accepts it) since its message never echoes anything but
    Body's own field names and fixed phrases, never caller-supplied text (BODY-EXPERIMENTOS-
    REGISTRO-1: `_proponer_experimento` surfaces it to the person through this, not a bare
    ValueError, which `tests/test_errores_texto.py`'s AST guard refuses)."""


def _campo_invalido(campo: str, detalle: str) -> None:
    raise ExperimentoInvalido(f"{campo}: {detalle}")


def validar_experimento(metricas, ventana, filtro_dias) -> None:
    """The one place crear_experimento's three JSON shapes are checked. Pure (no connection), so a
    caller can validate before ever touching the database. Raises ExperimentoInvalido (a
    ValueError) naming the invalid
    field first -- ventana, filtro_dias or metricas.

    ventana: {"tipo": "dia"} or {"tipo": "intradia", "ancla": "despertar" | "momento",
    "antes_min": int >= 0 | null, "despues_min": int > 0}.
    filtro_dias: {"turno_en": [kinds] | null, "turno_fuera": [kinds] | null,
    "excluir_tras_noche": bool} -- kinds from SHIFT_KINDS (this module's own vocabulary;
    shift_import.VALID_KINDS reads it from here, not the other way round).
    metricas: a non-empty list; for tipo 'dia' every key must be a known metric_def key, for
    'intradia' a key from METRICAS_INTRADIA.
    """
    if not isinstance(ventana, dict) or ventana.get("tipo") not in ("dia", "intradia"):
        _campo_invalido("ventana", "tipo must be 'dia' or 'intradia'")
    tipo = ventana["tipo"]
    if tipo == "dia":
        if set(ventana) != {"tipo"}:
            _campo_invalido("ventana", "tipo 'dia' takes no other key")
    else:
        if set(ventana) != {"tipo", "ancla", "antes_min", "despues_min"}:
            _campo_invalido("ventana", "tipo 'intradia' needs ancla, antes_min and despues_min")
        if ventana["ancla"] not in ("despertar", "momento"):
            _campo_invalido("ventana", "ancla must be 'despertar' or 'momento'")
        antes = ventana["antes_min"]
        if antes is not None and (isinstance(antes, bool) or not isinstance(antes, int) or antes < 0):
            _campo_invalido("ventana", "antes_min must be a non-negative int or null")
        despues = ventana["despues_min"]
        if isinstance(despues, bool) or not isinstance(despues, int) or despues <= 0:
            _campo_invalido("ventana", "despues_min must be a positive int")

    if not isinstance(filtro_dias, dict) or set(filtro_dias) != {"turno_en", "turno_fuera", "excluir_tras_noche"}:
        _campo_invalido("filtro_dias", "needs exactly turno_en, turno_fuera and excluir_tras_noche")
    for campo in ("turno_en", "turno_fuera"):
        valor = filtro_dias[campo]
        if valor is not None and (
            not isinstance(valor, list) or not valor or any(k not in SHIFT_KINDS for k in valor)
        ):
            _campo_invalido("filtro_dias", f"{campo} must be null or a non-empty list of known shift kinds")
    if not isinstance(filtro_dias["excluir_tras_noche"], bool):
        _campo_invalido("filtro_dias", "excluir_tras_noche must be a bool")

    if not isinstance(metricas, list) or not metricas:
        _campo_invalido("metricas", "must be a non-empty list")
    if tipo == "dia":
        conocidas = {d[0] for d in METRIC_DEFS}
        if any(m not in conocidas for m in metricas):
            _campo_invalido("metricas", "every key must be a known metric_def key for tipo 'dia'")
    else:
        if any(m not in METRICAS_INTRADIA for m in metricas):
            _campo_invalido("metricas", f"intradia keys must be one of {METRICAS_INTRADIA}")


def crear_experimento(conn: sqlite3.Connection, person_id: int, titulo: str, metricas, ventana, filtro_dias,
                       *, habito_id: int | None = None, dias_prueba_objetivo: int | None = None,
                       fecha_inicio: str | None = None, fecha_fin: str | None = None, estado: str = "activo",
                       goal_id: int | None = None) -> int:
    """Validates the three JSON shapes, then inserts. If habito_id is given it must already be this
    person's own habit (via habit.goal_id -> goal.person_id) -- checked in SQL, scoped by
    person_id, same as every other read and write in this section. `goal_id` (BODY-PLAN-PROPUESTAS-1
    ruling 5) links this experiment to a plan's horizon goal -- ownership is the caller's job
    (body/agente/herramientas.py's `_proponer_experimento`), the same division as habito_id above."""
    validar_experimento(metricas, ventana, filtro_dias)
    if habito_id is not None:
        propio = conn.execute(
            "SELECT 1 FROM habit h JOIN goal g ON g.id = h.goal_id WHERE h.id = ? AND g.person_id = ?",
            (habito_id, person_id),
        ).fetchone()
        if propio is None:
            raise ValueError("habito_id: not this person's own habit")
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    fecha_inicio = fecha_inicio or now[:10]
    with conn:
        cur = conn.execute(
            "INSERT INTO experimento (person_id, titulo, habito_id, metricas, ventana, filtro_dias, "
            "dias_prueba_objetivo, fecha_inicio, fecha_fin, estado, creado_en, goal_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (person_id, titulo, habito_id, json.dumps(metricas), json.dumps(ventana), json.dumps(filtro_dias),
             dias_prueba_objetivo, fecha_inicio, fecha_fin, estado, now, goal_id),
        )
    return cur.lastrowid


def experimentos(conn: sqlite3.Connection, person_id: int, estado: str | None = None) -> list[sqlite3.Row]:
    if estado is None:
        return conn.execute(
            "SELECT * FROM experimento WHERE person_id = ? ORDER BY id", (person_id,)
        ).fetchall()
    return conn.execute(
        "SELECT * FROM experimento WHERE person_id = ? AND estado = ? ORDER BY id", (person_id, estado)
    ).fetchall()


def registrar_dia_experimento(conn: sqlite3.Connection, experimento_id: int, person_id: int, day: str,
                               ocurrio: bool, nota: str | None = None, momento_id: int | None = None) -> None:
    """Upserts on (experimento_id, day) -- used only when the experiment has no habito_id; with one,
    habit_check is the log instead. Refuses an experimento_id that is not this person's own,
    checked in SQL scoped by person_id, before anything is written."""
    propio = conn.execute(
        "SELECT 1 FROM experimento WHERE id = ? AND person_id = ?", (experimento_id, person_id)
    ).fetchone()
    if propio is None:
        raise ValueError("experimento_id: not this person's own experiment")
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with conn:
        conn.execute(
            "INSERT INTO experimento_registro (experimento_id, person_id, day, ocurrio, nota, momento_id, "
            "creado_en) VALUES (?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(experimento_id, day) DO UPDATE SET "
            "ocurrio = excluded.ocurrio, nota = excluded.nota, momento_id = excluded.momento_id",
            (experimento_id, person_id, day, 1 if ocurrio else 0, nota, momento_id, now),
        )


def cerrar_experimento(conn: sqlite3.Connection, person_id: int, experimento_id: int,
                        fecha_fin: str | None = None) -> None:
    """Closes one of this person's own experiments (BODY-EXPERIMENTOS-PANTALLA-1): sets
    estado='cerrado' and fecha_fin to the given day, or today (UTC date) if none is given. Refuses
    (ValueError) an experimento_id that is not this person's own, or one already closed -- the
    screen's /experiments/{id}/close route turns either into the same 404 an unknown id gets.
    `experimentos.veredicto` already caps its test window at fecha_fin, so a closed experiment
    keeps the verdict it had the moment it closed."""
    row = conn.execute(
        "SELECT estado FROM experimento WHERE id = ? AND person_id = ?", (experimento_id, person_id)
    ).fetchone()
    if row is None:
        raise ValueError("experimento_id: not this person's own experiment")
    if row["estado"] == "cerrado":
        raise ValueError("experimento_id: already closed")
    fecha_fin = fecha_fin or datetime.now(timezone.utc).isoformat(timespec="seconds")[:10]
    with conn:
        conn.execute(
            "UPDATE experimento SET estado = 'cerrado', fecha_fin = ? WHERE id = ? AND person_id = ?",
            (fecha_fin, experimento_id, person_id),
        )


def borrar_experimento(conn: sqlite3.Connection, person_id: int, experimento_id: int) -> None:
    """Deletes one of this person's own experiments -- refused (ValueError) if it is not theirs, or
    if a day has already been marked against it (`experimento_registro`, the only row that points
    back at `experimento.id`). BODY-EXPERIMENTOS-REGISTRO-1: `proponer_experimento`'s undo checks
    the same condition first as its drift check, so this is defense-in-depth, not the only guard."""
    propio = conn.execute(
        "SELECT 1 FROM experimento WHERE id = ? AND person_id = ?", (experimento_id, person_id)
    ).fetchone()
    if propio is None:
        raise ValueError("experimento_id: not this person's own experiment")
    tiene_registro = conn.execute(
        "SELECT 1 FROM experimento_registro WHERE experimento_id = ?", (experimento_id,)
    ).fetchone()
    if tiene_registro is not None:
        raise ValueError("experimento_id: has registered days, cannot be deleted")
    with conn:
        conn.execute("DELETE FROM experimento WHERE id = ? AND person_id = ?", (experimento_id, person_id))


def crear_momento(conn: sqlite3.Connection, person_id: int, ts_local: str, kind: str,
                   note: str | None = None) -> int:
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with conn:
        cur = conn.execute(
            "INSERT INTO moment (person_id, ts_local, kind, note, created_at) VALUES (?, ?, ?, ?, ?)",
            (person_id, ts_local, kind, note, now),
        )
    return cur.lastrowid


# ---- horizonte (BODY-PLAN-ESQUEMA-1): the plan's own parts, each a child row under a milestone
# goal (horizonte_goal_id) -- schema and these plain writers only; no route reads or writes them
# yet (the plan module, proposals, screen and Hoy hook are later slices).

def validar_regla_horizonte(conn: sqlite3.Connection, contexto: str, contexto_valor: str | None) -> None:
    """Checks `horizonte_regla.contexto_valor` against `contexto`'s own vocabulary -- the part a
    CHECK cannot express, since the period vocabulary (period_kind) is a table, not a fixed list.
    Raises ValueError naming the invalid field first."""
    if contexto in ("siempre", "descanso"):
        if contexto_valor is not None:
            raise ValueError(f"contexto_valor: must be null for contexto {contexto!r}")
    elif contexto == "turno":
        if contexto_valor not in SHIFT_KINDS:
            raise ValueError(f"contexto_valor: unknown shift kind {contexto_valor!r}")
    elif contexto == "tras_noche":
        if not isinstance(contexto_valor, str) or not contexto_valor.isdigit():
            raise ValueError("contexto_valor: must be a non-negative day count (as text) for contexto 'tras_noche'")
    elif contexto == "periodo":
        if conn.execute("SELECT 1 FROM period_kind WHERE key = ?", (contexto_valor,)).fetchone() is None:
            raise ValueError(f"contexto_valor: unknown period kind {contexto_valor!r}")
    else:
        raise ValueError(f"contexto: unknown {contexto!r}")


def validar_fases_horizonte(fases: list[dict], plan_start: str, plan_end: str) -> None:
    """BODY-PLAN-FASES-2 ruling 1: the one validator for a plan's phases -- never four hardcoded
    phases, never a phase-name constant. Checks that each phase has a non-empty `titulo`, that its
    `start_day` <= `end_day` (also a table CHECK, checked here first for a named error), that it
    stays inside [plan_start, plan_end], and that no two phases overlap. Raises ValueError naming
    the invalid field first. Called with the FULL set for one horizon (its existing phases plus
    whatever is being proposed/corrected) so a later addition or correction is checked against the
    phases already there, never only against itself."""
    ordenadas = sorted(fases, key=lambda f: f["start_day"])
    anterior = None
    for f in ordenadas:
        if not f.get("titulo"):
            raise ValueError("fases: titulo must not be empty")
        if f["start_day"] > f["end_day"]:
            raise ValueError(f"fases: {f['titulo']!r} start_day {f['start_day']!r} is after "
                              f"end_day {f['end_day']!r}")
        if f["start_day"] < plan_start or f["end_day"] > plan_end:
            raise ValueError(f"fases: {f['titulo']!r} falls outside the plan's own dates "
                              f"({plan_start}..{plan_end})")
        if anterior is not None and f["start_day"] <= anterior["end_day"]:
            raise ValueError(f"fases: {f['titulo']!r} overlaps {anterior['titulo']!r}")
        anterior = f


def crear_regla_horizonte(conn: sqlite3.Connection, person_id: int, horizonte_goal_id: int, contexto: str,
                           contexto_valor: str | None, texto: str, *, chequeo=None, orden: int = 0,
                           activa: bool = True, fase_id: int | None = None) -> int:
    validar_regla_horizonte(conn, contexto, contexto_valor)
    if not texto:
        raise ValueError("texto: must not be empty")
    chequeo_json = json.dumps(chequeo) if chequeo is not None else None
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with conn:
        cur = conn.execute(
            "INSERT INTO horizonte_regla (horizonte_goal_id, person_id, contexto, contexto_valor, texto, "
            "chequeo, orden, activa, creado_en, fase_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (horizonte_goal_id, person_id, contexto, contexto_valor, texto, chequeo_json, orden,
             1 if activa else 0, now, fase_id),
        )
    return cur.lastrowid


def crear_fase_horizonte(conn: sqlite3.Connection, person_id: int, horizonte_goal_id: int, titulo: str,
                          start_day: str, end_day: str, *, nota: str | None = None, orden: int = 0) -> int:
    """BODY-PLAN-FASES-2 ruling 1: a plain writer for one phase. Checks only its own shape
    (non-empty titulo, start_day <= end_day); the no-overlap/stays-inside-the-plan checks are
    validar_fases_horizonte's own job, run by the caller against every sibling phase plus this
    one, since this function alone never knows the plan's own start_day/deadline."""
    if not titulo:
        raise ValueError("titulo: must not be empty")
    if start_day > end_day:
        raise ValueError(f"start_day {start_day!r} is after end_day {end_day!r}")
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with conn:
        cur = conn.execute(
            "INSERT INTO horizonte_fase (horizonte_goal_id, person_id, titulo, start_day, end_day, nota, "
            "orden, creado_en) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (horizonte_goal_id, person_id, titulo, start_day, end_day, nota, orden, now),
        )
    return cur.lastrowid


def actualizar_fase_horizonte(conn: sqlite3.Connection, person_id: int, fase_id: int, titulo: str,
                               start_day: str, end_day: str, nota: str | None) -> None:
    """BODY-PLAN-FASES-2 ruling 3: a plain in-place UPDATE of this person's own phase row -- unlike
    horizonte_meta_semanal's append-only history (a measured target's own record), a phase's dates
    carry no such history, the same update-shaped writer corregir_meta_plan's OWN card calls this
    'the same pattern' for. Scoped to person_id, like every other horizonte_* writer."""
    with conn:
        conn.execute(
            "UPDATE horizonte_fase SET titulo = ?, start_day = ?, end_day = ?, nota = ? "
            "WHERE id = ? AND person_id = ?", (titulo, start_day, end_day, nota, fase_id, person_id),
        )


def quitar_fase_horizonte(conn: sqlite3.Connection, person_id: int, fase_id: int) -> list[int]:
    """BODY-PLAN-FASES-2 ruling 3: removes this person's own phase row and DETACHES (fase_id ->
    NULL) every rule that named it -- a removed phase never deletes a rule. Returns the detached
    rule ids, in one transaction, so the proposal's own undo can re-attach exactly them."""
    with conn:
        regla_ids = [r["id"] for r in conn.execute(
            "SELECT id FROM horizonte_regla WHERE fase_id = ? AND person_id = ?", (fase_id, person_id))]
        if regla_ids:
            conn.execute("UPDATE horizonte_regla SET fase_id = NULL WHERE fase_id = ? AND person_id = ?",
                         (fase_id, person_id))
        conn.execute("DELETE FROM horizonte_fase WHERE id = ? AND person_id = ?", (fase_id, person_id))
    return regla_ids


def restaurar_fase_horizonte(conn: sqlite3.Connection, person_id: int, fase: dict, regla_ids: list[int]) -> None:
    """The undo for quitar_fase_horizonte: re-inserts the phase row with its OWN original id
    (unlike borrar_ingesta's own undo, which re-inserts as a functionally-equivalent new row --
    here the ORIGINAL id is what regla_ids below must point back at, and nothing else can have
    taken it in between) and re-attaches exactly the rules it detached."""
    with conn:
        conn.execute(
            "INSERT INTO horizonte_fase (id, horizonte_goal_id, person_id, titulo, start_day, end_day, nota, "
            "orden, creado_en) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (fase["id"], fase["horizonte_goal_id"], person_id, fase["titulo"], fase["start_day"],
             fase["end_day"], fase["nota"], fase["orden"], fase["creado_en"]),
        )
        if regla_ids:
            placeholders = ",".join("?" * len(regla_ids))
            conn.execute(f"UPDATE horizonte_regla SET fase_id = ? WHERE id IN ({placeholders}) AND person_id = ?",
                         [fase["id"]] + regla_ids + [person_id])


def crear_semana_horizonte(conn: sqlite3.Connection, person_id: int, horizonte_goal_id: int, week_start: str,
                            *, titulo: str | None = None, nota: str | None = None) -> int:
    """week_start must be a Monday (fechas.lunes_de) -- the app's own Monday helper, so a week never
    starts on any other day here, the same rule the habit week-strip already follows."""
    d = date.fromisoformat(week_start)
    if d != fechas.lunes_de(d):
        raise ValueError(f"week_start: {week_start!r} is not a Monday")
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with conn:
        cur = conn.execute(
            "INSERT INTO horizonte_semana (horizonte_goal_id, person_id, week_start, titulo, nota, creado_en) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (horizonte_goal_id, person_id, week_start, titulo, nota, now),
        )
    return cur.lastrowid


def crear_meta_semanal(conn: sqlite3.Connection, person_id: int, horizonte_goal_id: int, week_start: str,
                        medida: str, sentido: str, valor: float, *, nota: str | None = None,
                        origen: str = "persona") -> int:
    """The FIRST weekly target line for (horizonte_goal_id, week_start, medida) -- a later change
    goes through corregir_meta_semanal below, never a second INSERT for the same triple (the
    partial unique index on vigente = 1 refuses it)."""
    if not medida:
        raise ValueError("medida: must not be empty")
    if sentido not in ("al_menos", "como_maximo", "antes_de", "despues_de"):
        raise ValueError(f"sentido: unknown {sentido!r}")
    if origen not in ("persona", "asistente"):
        raise ValueError(f"origen: must be 'persona' or 'asistente', got {origen!r}")
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with conn:
        cur = conn.execute(
            "INSERT INTO horizonte_meta_semanal (horizonte_goal_id, person_id, week_start, medida, sentido, "
            "valor, nota, vigente, reemplaza_id, origen, creado_en) VALUES (?, ?, ?, ?, ?, ?, ?, 1, NULL, ?, ?)",
            (horizonte_goal_id, person_id, week_start, medida, sentido, valor, nota, origen, now),
        )
    return cur.lastrowid


def corregir_meta_semanal(conn: sqlite3.Connection, person_id: int, meta_id: int, valor: float, *,
                           sentido: str | None = None, nota: str | None = None, origen: str = "persona") -> int:
    """Replaces one of this person's own horizonte_meta_semanal rows: inserts a new vigente row
    (same horizonte_goal_id/week_start/medida, reemplaza_id = meta_id) and flips the old row's
    vigente to 0 -- in one transaction, so a correction never leaves two vigente rows, or a half-
    applied one, for the same (goal, week, medida). Nothing here ever UPDATEs valor. Refuses a
    meta_id that is not this person's own, or one already replaced."""
    old = conn.execute(
        "SELECT horizonte_goal_id, week_start, medida, sentido, vigente FROM horizonte_meta_semanal "
        "WHERE id = ? AND person_id = ?", (meta_id, person_id),
    ).fetchone()
    if old is None:
        raise ValueError("meta_id: not this person's own weekly target")
    if not old["vigente"]:
        raise ValueError("meta_id: already replaced")
    sentido = sentido if sentido is not None else old["sentido"]
    if sentido not in ("al_menos", "como_maximo", "antes_de", "despues_de"):
        raise ValueError(f"sentido: unknown {sentido!r}")
    if origen not in ("persona", "asistente"):
        raise ValueError(f"origen: must be 'persona' or 'asistente', got {origen!r}")
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with conn:
        conn.execute("UPDATE horizonte_meta_semanal SET vigente = 0 WHERE id = ?", (meta_id,))
        cur = conn.execute(
            "INSERT INTO horizonte_meta_semanal (horizonte_goal_id, person_id, week_start, medida, sentido, "
            "valor, nota, vigente, reemplaza_id, origen, creado_en) VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?)",
            (old["horizonte_goal_id"], person_id, old["week_start"], old["medida"], sentido, valor, nota,
             meta_id, origen, now),
        )
    return cur.lastrowid


def escribir_meta_musculo(conn: sqlite3.Connection, person_id: int, horizonte_goal_id: int, region: str,
                           series_semana: float, *, fase_id: int | None = None) -> dict:
    """BODY-ENTRENO-BLOQUE-MUSCULO-1 ruling 1: the ONE writer for horizonte_meta_musculo -- super-
    sedes the current vigente row for (horizonte_goal_id, region, fase_id), if one exists, rather
    than ever UPDATE-ing series_semana (the same append-only convention crear_meta_semanal/
    corregir_meta_semanal follow above). `region` is trusted: the caller (the proposal tool,
    through horizonte.validar_region_musculo) has already validated it; this function only
    enforces the CHECK's own rule in Python first, for a clean ValueError instead of a raw
    IntegrityError. Returns the new row's own id and, when it superseded one, that old row's id
    and series_semana -- the applier's own despues_json, so a later undo can restore it with
    another append, never a rewrite (propuestas.py's own _deshacer_meta_musculo)."""
    if series_semana <= 0:
        raise ValueError("series_semana: must be > 0")
    anterior = conn.execute(
        "SELECT id, series_semana FROM horizonte_meta_musculo WHERE horizonte_goal_id = ? AND region = ? "
        "AND IFNULL(fase_id, 0) = IFNULL(?, 0) AND vigente = 1",
        (horizonte_goal_id, region, fase_id)).fetchone()
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with conn:
        if anterior is not None:
            conn.execute("UPDATE horizonte_meta_musculo SET vigente = 0 WHERE id = ?", (anterior["id"],))
        cur = conn.execute(
            "INSERT INTO horizonte_meta_musculo (horizonte_goal_id, person_id, region, fase_id, "
            "series_semana, vigente, creado_en) VALUES (?, ?, ?, ?, ?, 1, ?)",
            (horizonte_goal_id, person_id, region, fase_id, series_semana, now),
        )
    return {"id": cur.lastrowid, "reemplaza_id": anterior["id"] if anterior else None,
            "series_semana_anterior": anterior["series_semana"] if anterior else None}


def borrar_meta_musculo(conn: sqlite3.Connection, person_id: int, meta_musculo_id: int) -> None:
    """The undo for escribir_meta_musculo's own FIRST-EVER insert for a (goal, region, fase) key --
    removes it outright, the same 'no earlier history to restore' rule ampliar_plan's own undo
    follows for a weekly target it just inserted fresh. Never called when the row superseded an
    earlier one: that undo is another append, through escribir_meta_musculo itself."""
    with conn:
        conn.execute("DELETE FROM horizonte_meta_musculo WHERE id = ? AND person_id = ?",
                     (meta_musculo_id, person_id))


def semana_n_bloque(start_day: str, day: str) -> int:
    """BODY-ENTRENO-BLOQUE-TIPO-1 ruling 2: the block's own week number for `day`, 1-based,
    Monday weeks counted from the goal's own start_day -- the SAME Monday convention
    fechas.lunes_de uses everywhere else a week is counted in this app. Public: horizonte.py's
    own info_bloque (the screen's subtitle/strip data) calls this too, so a plan's week number
    never disagrees between the muscle reader and the screen."""
    inicio = fechas.lunes_de(date.fromisoformat(start_day))
    actual = fechas.lunes_de(date.fromisoformat(day))
    return (actual - inicio).days // 7 + 1


def factor_bloque_tipo(progresion: dict, semana_n: int, fase_orden: int | None) -> tuple[float, bool]:
    """BODY-ENTRENO-BLOQUE-TIPO-1 ruling 1-2: the ONE interpreter of a bloque_tipo row's
    progresion_json -- a small closed set of `modo` values, each read from the row's own JSON,
    never a hardcoded constant. Returns (factor, es_descarga). Raises ValueError naming the
    unknown modo -- never a silent default -- so a row with a modo this interpreter does not know
    about fails loudly the moment its factor is read, rather than quietly returning 1.0.

    'lineal': +incremento_semana per week, skipping deload weeks from the count (every
    descarga_cada'th week is a deload at factor_descarga instead). 'patron': the same deload
    rule, but a non-deload week cycles through `patron` instead of climbing. 'fases': the factor
    of the phase containing the week, by the phase's own `orden` -- the SAME 0-based column every
    other phase reader in this app indexes by (crear_plan_horizonte/ampliar_plan_horizonte's own
    `orden=i` from `enumerate`), so the first phase (orden 0) is `por_fase[0]`; an orden at or past
    the list's own length clamps to its last value; no phase, or the type has none, is factor 1.0
    -- it never deloads. 'plano': a flat constant factor, every week."""
    modo = progresion["modo"]
    if modo == "lineal":
        descarga_cada = progresion["descarga_cada"]
        if semana_n % descarga_cada == 0:
            return progresion["factor_descarga"], True
        deloads_antes = (semana_n - 1) // descarga_cada
        return 1 + progresion["incremento_semana"] * (semana_n - 1 - deloads_antes), False
    if modo == "patron":
        descarga_cada = progresion["descarga_cada"]
        if semana_n % descarga_cada == 0:
            return progresion["factor_descarga"], True
        deloads_antes = semana_n // descarga_cada
        patron = progresion["patron"]
        indice = (semana_n - deloads_antes - 1) % len(patron)
        return patron[indice], False
    if modo == "fases":
        por_fase = progresion["por_fase"]
        if fase_orden is None or not por_fase:
            return 1.0, False
        return por_fase[min(fase_orden, len(por_fase) - 1)], False
    if modo == "plano":
        return progresion["factor"], False
    raise ValueError(f"progresion.modo: unknown {modo!r}")


def metas_musculo_vigentes_de_goal(conn: sqlite3.Connection, horizonte_goal_id: int, day: str) -> dict[str, dict]:
    """BODY-ENTRENO-BLOQUE-MUSCULO-1 ruling 1: every region's applicable weekly target for `day`
    within this horizon -- the phase row covering `day` overrides the NULL (whole-block) row for
    that region; a region with neither is left out of the dict entirely. Two statements, bounded
    regardless of how many regions have a target or how many phases this plan has -- never one
    query per region. Used directly by horizonte.series_por_musculo_semana (the goal is already
    known there) and, through objetivo_musculo_por_region below, by musculo.compute (which knows
    only the person and the day).

    BODY-ENTRENO-BLOQUE-TIPO-1 ruling 4: when the goal carries a bloque_tipo, each region's
    `series_semana` returned here is ALREADY `series_semana x factor(type, week, phase)` --
    `factor`, `semana_n` and `es_descarga` (BODY-ENTRENO-BLOQUE-TIPO-1 ruling 1) ride along so a
    caller never recomputes them. A goal with no type (bloque_tipo NULL) returns factor=1.0,
    es_descarga=False and the plain series_semana -- exactly MUSCULO-1's own numbers, byte for
    byte. One more statement, only when the goal actually carries a type."""
    goal = conn.execute("SELECT start_day, bloque_tipo FROM goal WHERE id = ?", (horizonte_goal_id,)).fetchone()
    fase = conn.execute(
        "SELECT id, orden FROM horizonte_fase WHERE horizonte_goal_id = ? AND start_day <= ? AND end_day >= ?",
        (horizonte_goal_id, day, day)).fetchone()
    fase_id = fase["id"] if fase else None
    por_region: dict[str, dict] = {}
    for f in conn.execute(
        "SELECT region, fase_id, series_semana FROM horizonte_meta_musculo WHERE horizonte_goal_id = ? "
        "AND vigente = 1", (horizonte_goal_id,)
    ):
        por_region.setdefault(f["region"], {})[f["fase_id"]] = f["series_semana"]

    factor, semana_n, es_descarga = 1.0, 0, False
    if goal is not None and goal["bloque_tipo"] is not None:
        tipo = conn.execute("SELECT progresion_json FROM bloque_tipo WHERE clave = ?",
                             (goal["bloque_tipo"],)).fetchone()
        semana_n = semana_n_bloque(goal["start_day"], day)
        fase_orden = fase["orden"] if fase else None
        factor, es_descarga = factor_bloque_tipo(json.loads(tipo["progresion_json"]), semana_n, fase_orden)

    out: dict[str, dict] = {}
    for region, mapa in por_region.items():
        if fase_id in mapa:
            base = mapa[fase_id]
        elif None in mapa:
            base = mapa[None]
        else:
            continue
        out[region] = {"series_semana": base * factor, "factor": factor, "semana_n": semana_n,
                        "es_descarga": es_descarga}
    return out


def objetivo_musculo_por_region(conn: sqlite3.Connection, person_id: int, day: str) -> dict[str, dict]:
    """BODY-ENTRENO-BLOQUE-MUSCULO-1 ruling 1/2: musculo.compute's own per-region target for
    `day` -- the person's one active horizon goal whose [start_day, deadline] span contains `day`
    (never a household-shared one: a muscle target is this person's own block, the same person_id
    scope musculo.compute already reads at). Empty when there is no such goal. One extra statement
    over metas_musculo_vigentes_de_goal's own two, bounded regardless of how many horizons this
    person has ever had -- called ONCE per compute(), never once per region. BODY-ENTRENO-BLOQUE-
    TIPO-1 ruling 4: forwards metas_musculo_vigentes_de_goal's own richer per-region dict
    unchanged -- musculo.compute reads its own "series_semana" key out of it."""
    goal = conn.execute(
        "SELECT id FROM goal WHERE person_id = ? AND kind = 'milestone' AND horizonte_goal_id IS NULL "
        "AND status = 'active' AND start_day <= ? AND deadline >= ? ORDER BY id DESC LIMIT 1",
        (person_id, day, day)).fetchone()
    if goal is None:
        return {}
    return metas_musculo_vigentes_de_goal(conn, goal["id"], day)


def establecer_bloque_tipo(conn: sqlite3.Connection, person_id: int, goal_id: int, tipo: str | None) -> None:
    """BODY-ENTRENO-BLOQUE-TIPO-1 ruling 3: the ONE writer for goal.bloque_tipo -- a plain UPDATE,
    the same reasoning actualizar_fase_horizonte already follows for a phase's own dates (the
    column carries no append-only history of its own). `tipo` is trusted: the caller (the
    proposal tool, through horizonte.validar_bloque_tipo) has already validated it against the
    goal's own shape and the bloque_tipo table's own active rows."""
    with conn:
        conn.execute("UPDATE goal SET bloque_tipo = ? WHERE id = ? AND person_id = ?",
                     (tipo, goal_id, person_id))


def crear_checkpoint_horizonte(conn: sqlite3.Connection, person_id: int, horizonte_goal_id: int, day: str,
                                titulo: str, criterios: list, *, nota: str | None = None) -> int:
    """criterios is a JSON list whose item shape the plan module owns -- validated here only as a
    non-empty list, never a stored verdict (whether it is met is computed, not kept)."""
    if not titulo:
        raise ValueError("titulo: must not be empty")
    if not isinstance(criterios, list) or not criterios:
        raise ValueError("criterios: must be a non-empty list")
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with conn:
        cur = conn.execute(
            "INSERT INTO horizonte_checkpoint (horizonte_goal_id, person_id, day, titulo, criterios, nota, "
            "creado_en) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (horizonte_goal_id, person_id, day, titulo, json.dumps(criterios), nota, now),
        )
    return cur.lastrowid


def crear_plan_horizonte(conn: sqlite3.Connection, person_id: int, plan: dict) -> int:
    """BODY-PLAN-PROPUESTAS-1 ruling 1: writes a whole plan -- the horizon milestone goal, its
    child metric goals, its own habits, rules, weeks and checkpoints, and finally its weekly
    targets -- in ONE transaction: a failure on any insert leaves NOTHING written (sqlite3's own
    `with conn:` rollback). Every field was already validated by the proposing tool
    (body/agente/herramientas.py's `_proponer_plan`) before the proposal was ever stored, so this
    is a straight write, never a second validation pass. Weekly targets are written LAST: a
    duplicate (week_start, medida) pair is refused at propose time, but the table's own partial
    unique index (horizonte_meta_semanal, WHERE vigente = 1) is the last-resort guard, and writing
    it last means that guard can never discard a rule, week or checkpoint this same call already
    wrote -- the whole transaction rolls back instead. Returns the horizon goal's own id.
    BODY-ENTRENO-BLOQUE-TIPO-1 ruling 5: `plan.get("bloque_tipo")` (already validated by
    `_proponer_plan`) sets the new horizon's own type at creation, same column as
    establecer_bloque_tipo's own UPDATE -- never a second writer for it."""
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with conn:
        cur = conn.execute(
            "INSERT INTO goal (person_id, hogar_id, area, title, why, kind, metric_key, direction, "
            "target_value, baseline_value, start_day, deadline, status, visibility, bloque_tipo) "
            "VALUES (?, NULL, 'body', ?, ?, 'milestone', NULL, NULL, NULL, NULL, ?, ?, 'proposed', 'private', ?)",
            (person_id, plan["titulo"], plan.get("why"), plan["start_day"], plan["deadline"],
             plan.get("bloque_tipo")),
        )
        horizonte_goal_id = cur.lastrowid
        for mf in plan.get("metas_finales") or []:
            conn.execute(
                "INSERT INTO goal (person_id, hogar_id, area, title, why, kind, metric_key, direction, "
                "target_value, baseline_value, start_day, deadline, status, visibility, horizonte_goal_id) "
                "VALUES (?, NULL, 'body', ?, NULL, 'metric', ?, ?, ?, NULL, ?, ?, 'proposed', 'private', ?)",
                (person_id, mf["titulo"], mf["metric_key"], mf["direction"], mf["target_value"],
                 plan["start_day"], plan["deadline"], horizonte_goal_id),
            )
        for h in plan.get("habitos") or []:
            conn.execute(
                "INSERT INTO habit (goal_id, title, cadence, assignee_person_id, active, practica_id) "
                "VALUES (?, ?, ?, NULL, 1, ?)",
                (horizonte_goal_id, h["titulo"], json.dumps(h["cadencia"]), h.get("practica_id")),
            )
        # BODY-PLAN-FASES-2 ruling 1/3: fases are written BEFORE reglas, so a rule naming its
        # phase by POSITION in plan["fases"] (ruling 3's "fase_index") can be mapped to that
        # phase's own new id below -- never a fourth hardcoded phase, never a name constant.
        fase_ids: list[int] = []
        for i, f in enumerate(plan.get("fases") or []):
            cur = conn.execute(
                "INSERT INTO horizonte_fase (horizonte_goal_id, person_id, titulo, start_day, end_day, nota, "
                "orden, creado_en) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (horizonte_goal_id, person_id, f["titulo"], f["start_day"], f["end_day"], f.get("nota"), i, now),
            )
            fase_ids.append(cur.lastrowid)
        for i, r in enumerate(plan.get("reglas") or []):
            fase_idx = r.get("fase_index")
            conn.execute(
                "INSERT INTO horizonte_regla (horizonte_goal_id, person_id, contexto, contexto_valor, texto, "
                "chequeo, orden, activa, creado_en, fase_id) VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?)",
                (horizonte_goal_id, person_id, r["contexto"], r.get("contexto_valor"), r["texto"],
                 json.dumps(r["chequeo"]) if r.get("chequeo") is not None else None, i, now,
                 fase_ids[fase_idx] if fase_idx is not None else None),
            )
        for s in plan.get("semanas") or []:
            conn.execute(
                "INSERT INTO horizonte_semana (horizonte_goal_id, person_id, week_start, titulo, nota, creado_en) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (horizonte_goal_id, person_id, s["week_start"], s.get("titulo"), s.get("nota"), now),
            )
        for c in plan.get("checkpoints") or []:
            conn.execute(
                "INSERT INTO horizonte_checkpoint (horizonte_goal_id, person_id, day, titulo, criterios, nota, "
                "creado_en) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (horizonte_goal_id, person_id, c["day"], c["titulo"], json.dumps(c["criterios"]), c.get("nota"),
                 now),
            )
        for m in plan.get("metas_semanales") or []:
            conn.execute(
                "INSERT INTO horizonte_meta_semanal (horizonte_goal_id, person_id, week_start, medida, sentido, "
                "valor, nota, vigente, reemplaza_id, origen, creado_en) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, 1, NULL, 'asistente', ?)",
                (horizonte_goal_id, person_id, m["week_start"], m["medida"], m["sentido"], m["valor"],
                 m.get("nota"), now),
            )
    return horizonte_goal_id


def ampliar_plan_horizonte(conn: sqlite3.Connection, person_id: int, horizonte_goal_id: int,
                            adiciones: dict) -> dict:
    """BODY-PLAN-PROPUESTAS-1 ruling 4: insert-only growth of an existing horizon -- more rules,
    weeks, checkpoints and weekly targets -- in ONE transaction, the same all-or-nothing writer as
    crear_plan_horizonte above. Returns every row's own new id (regla_ids, semana_ids,
    checkpoint_ids, meta_semanal_ids) so the proposal's own undo can delete EXACTLY what this call
    inserted, never a row the original plan or a different ampliar_plan call wrote. Weekly targets
    are written last, same reasoning as crear_plan_horizonte's own ordering.
    BODY-ENTRENO-BLOQUE-TIPO-1 ruling 5: when `adiciones["bloque_tipo"]` is given (already
    validated by `_ampliar_plan`), this call ALSO sets the horizon's own type -- the returned
    dict then carries "bloque_tipo_anterior" (the value as it stood before this call, possibly
    None), the proposal's own undo key, the same role every *_ids list plays for an inserted row
    this call added instead of changing."""
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    orden_base = conn.execute(
        "SELECT COALESCE(MAX(orden), -1) + 1 FROM horizonte_regla WHERE horizonte_goal_id = ?",
        (horizonte_goal_id,),
    ).fetchone()[0]
    fase_orden_base = conn.execute(
        "SELECT COALESCE(MAX(orden), -1) + 1 FROM horizonte_fase WHERE horizonte_goal_id = ?",
        (horizonte_goal_id,),
    ).fetchone()[0]
    ids: dict[str, list[int]] = {"regla_ids": [], "semana_ids": [], "checkpoint_ids": [], "meta_semanal_ids": [],
                                  "fase_ids": []}
    with conn:
        # BODY-PLAN-FASES-2 ruling 1/3: fases are written BEFORE reglas, same ordering and same
        # "fase_index names a position in THIS call's own fases list" rule crear_plan_horizonte
        # follows -- a rule can only join a phase this same ampliar_plan call is adding, never an
        # older phase by a second, separate lookup.
        fase_ids: list[int] = []
        for i, f in enumerate(adiciones.get("fases") or []):
            cur = conn.execute(
                "INSERT INTO horizonte_fase (horizonte_goal_id, person_id, titulo, start_day, end_day, nota, "
                "orden, creado_en) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (horizonte_goal_id, person_id, f["titulo"], f["start_day"], f["end_day"], f.get("nota"),
                 fase_orden_base + i, now),
            )
            fase_ids.append(cur.lastrowid)
            ids["fase_ids"].append(cur.lastrowid)
        for i, r in enumerate(adiciones.get("reglas") or []):
            fase_idx = r.get("fase_index")
            cur = conn.execute(
                "INSERT INTO horizonte_regla (horizonte_goal_id, person_id, contexto, contexto_valor, texto, "
                "chequeo, orden, activa, creado_en, fase_id) VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?)",
                (horizonte_goal_id, person_id, r["contexto"], r.get("contexto_valor"), r["texto"],
                 json.dumps(r["chequeo"]) if r.get("chequeo") is not None else None, orden_base + i, now,
                 fase_ids[fase_idx] if fase_idx is not None else None),
            )
            ids["regla_ids"].append(cur.lastrowid)
        for s in adiciones.get("semanas") or []:
            cur = conn.execute(
                "INSERT INTO horizonte_semana (horizonte_goal_id, person_id, week_start, titulo, nota, creado_en) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (horizonte_goal_id, person_id, s["week_start"], s.get("titulo"), s.get("nota"), now),
            )
            ids["semana_ids"].append(cur.lastrowid)
        for c in adiciones.get("checkpoints") or []:
            cur = conn.execute(
                "INSERT INTO horizonte_checkpoint (horizonte_goal_id, person_id, day, titulo, criterios, nota, "
                "creado_en) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (horizonte_goal_id, person_id, c["day"], c["titulo"], json.dumps(c["criterios"]), c.get("nota"),
                 now),
            )
            ids["checkpoint_ids"].append(cur.lastrowid)
        for m in adiciones.get("metas_semanales") or []:
            cur = conn.execute(
                "INSERT INTO horizonte_meta_semanal (horizonte_goal_id, person_id, week_start, medida, sentido, "
                "valor, nota, vigente, reemplaza_id, origen, creado_en) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, 1, NULL, 'asistente', ?)",
                (horizonte_goal_id, person_id, m["week_start"], m["medida"], m["sentido"], m["valor"],
                 m.get("nota"), now),
            )
            ids["meta_semanal_ids"].append(cur.lastrowid)
        if adiciones.get("bloque_tipo") is not None:
            anterior = conn.execute("SELECT bloque_tipo FROM goal WHERE id = ?", (horizonte_goal_id,)).fetchone()
            ids["bloque_tipo_anterior"] = anterior["bloque_tipo"] if anterior else None
            conn.execute("UPDATE goal SET bloque_tipo = ? WHERE id = ? AND person_id = ?",
                         (adiciones["bloque_tipo"], horizonte_goal_id, person_id))
    return ids


# ---- ingesta (BODY-PROTEINA-1): registrar_ingesta/corregir_ingesta/borrar_ingesta are the ONE
# writer of a (person, day, metric_key) day total -- each recomputes the sum of that day's rows and
# writes it to daily_metric with source='self' through set_metric, removing the row entirely once
# the day has no entries left (set_metric(value=None) already does that).

def _recalcular_ingesta_dia(conn: sqlite3.Connection, person_id: int, day: str, metric_key: str) -> None:
    total = conn.execute(
        "SELECT SUM(amount) FROM ingesta WHERE person_id = ? AND day = ? AND metric_key = ?",
        (person_id, day, metric_key),
    ).fetchone()[0]
    set_metric(conn, day, metric_key, total, "self", person_id)


def registrar_ingesta(conn: sqlite3.Connection, person_id: int, day: str, metric_key: str, amount: float,
                       estimado: bool, descripcion: str | None = None, ts_local: str | None = None) -> int:
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with conn:
        cur = conn.execute(
            "INSERT INTO ingesta (person_id, day, ts_local, metric_key, amount, estimado, descripcion, "
            "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (person_id, day, ts_local, metric_key, amount, int(bool(estimado)), descripcion, now, now),
        )
        _recalcular_ingesta_dia(conn, person_id, day, metric_key)
    return cur.lastrowid


def corregir_ingesta(conn: sqlite3.Connection, person_id: int, ingesta_id: int, amount: float) -> None:
    fila = conn.execute(
        "SELECT person_id, day, metric_key FROM ingesta WHERE id = ?", (ingesta_id,)
    ).fetchone()
    if fila is None or fila["person_id"] != person_id:
        raise ValueError("ingesta_id: not this person's own entry")
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with conn:
        conn.execute("UPDATE ingesta SET amount = ?, updated_at = ? WHERE id = ?", (amount, now, ingesta_id))
        _recalcular_ingesta_dia(conn, person_id, fila["day"], fila["metric_key"])


def borrar_ingesta(conn: sqlite3.Connection, person_id: int, ingesta_id: int) -> None:
    fila = conn.execute(
        "SELECT person_id, day, metric_key FROM ingesta WHERE id = ?", (ingesta_id,)
    ).fetchone()
    if fila is None or fila["person_id"] != person_id:
        raise ValueError("ingesta_id: not this person's own entry")
    with conn:
        conn.execute("DELETE FROM ingesta WHERE id = ?", (ingesta_id,))
        _recalcular_ingesta_dia(conn, person_id, fila["day"], fila["metric_key"])


# ---- nutrient_target (BODY-NUTRIENTE-OBJETIVO-1): set_nutrient_target/borrar_nutrient_target are
# the ONE writer -- body/agente/propuestas.py's proponer_objetivo_nutriente apply/undo call these
# directly, the same template body/agente/propuestas.py's own registrar_medida apply/undo use on
# db.set_metric. Neither wraps its own `with conn:` -- the caller does, the same convention
# set_metric itself follows, so apply/undo can share one transaction with their own bookkeeping.

def set_nutrient_target(conn: sqlite3.Connection, person_id: int, metric_key: str, start_day: str, kind: str,
                         amount: float | None, sentido: str) -> None:
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    conn.execute(
        "INSERT OR REPLACE INTO nutrient_target (person_id, metric_key, start_day, kind, amount, sentido, "
        "created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (person_id, metric_key, start_day, kind, amount, sentido, now),
    )


def borrar_nutrient_target(conn: sqlite3.Connection, person_id: int, metric_key: str, start_day: str) -> None:
    conn.execute(
        "DELETE FROM nutrient_target WHERE person_id = ? AND metric_key = ? AND start_day = ?",
        (person_id, metric_key, start_day),
    )


# ---- comida (BODY-COMIDA-1): one spoken meal = one `comida` row + N `ingesta` children, one per
# nutrient (ruling 3). crear_comida/borrar_comida are the ONE writer of `comida` -- each recomputes
# every touched metric_key's daily total through _recalcular_ingesta_dia, the same writer
# registrar_ingesta/corregir_ingesta/borrar_ingesta already use, so a meal's amounts sum into
# daily_metric exactly like a standalone intake entry does.

def _lineas_producto_comida(productos: list[dict] | None) -> tuple[bool, list[dict]]:
    """BODY-COMIDA-PRODUCTO-1-B: whether there is anything to write to `comida_producto`, and
    what. `productos` is now the ONE channel -- the picker's own direct call
    (body/rutas/comida.py) and body/agente/propuestas.py's own _aplicar_registrar_comida/
    _aplicar_corregir_comida (which forward the proposal row's own named `productos` field) both
    pass it explicitly; the earlier smuggled-metadata channel through `cantidades[0]` is removed.
    Returns (True, lineas) when there is something to write, including an explicit empty list (a
    correction clearing every product line); (False, []) when `comida_producto` must be left
    exactly as it is."""
    if productos is not None:
        return True, productos
    return False, []


def _escribir_comida_producto(conn: sqlite3.Connection, comida_id: int, lineas: list[dict], now: str) -> None:
    for p in lineas:
        conn.execute(
            "INSERT INTO comida_producto (comida_id, producto_id, cantidad, unidad, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (comida_id, p["producto_id"], p["cantidad"], p["unidad"], now),
        )


def _crear_comida_tx(conn: sqlite3.Connection, person_id: int, day: str, cantidades: list[dict],
                      descripcion: str | None = None, ts_local: str | None = None,
                      momento: str | None = None, productos: list[dict] | None = None, *,
                      en_casa: bool | None = None, origen: str | None = None,
                      origen_ref: str | None = None, compartida: bool | None = None) -> int:
    """`crear_comida`'s own body, without its own `with conn:` -- for a caller (body/comida_compartida.py)
    that must write several rows of its own alongside this one, in ONE transaction. `momento`
    (BODY-HOGAR-ESCRIBE-1-W ruling 3): the clave the person named this meal's own moment, or None to
    derive it from ts_local, as before this argument existed. `productos` (BODY-COMIDA-PRODUCTO-1):
    see `_lineas_producto_comida` above. `en_casa` (BODY-DESPENSA-EN-CASA-1 ruling 1): where the
    meal was made, None = not stated. `origen`/`origen_ref` (ruling 1b): set ONLY when this meal is
    being created through Hogar's own door (rutas/mcp_remoto.llamar_herramienta(..., origin="hogar")
    by way of body/agente/propuestas.py's `_aplicar_registrar_comida`) -- carried down HERE, in the
    SAME transaction, rather than inferred afterwards, so despensa_envio.actualizar_para_comida
    below (which reads comida.origen to decide whether to skip this meal entirely) already sees the
    right value the first time it looks."""
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    cur = conn.execute(
        "INSERT INTO comida (person_id, day, ts_local, descripcion, created_at, updated_at, momento, "
        "en_casa, origen, origen_ref) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (person_id, day, ts_local, descripcion, now, now, momento,
         None if en_casa is None else int(bool(en_casa)), origen, origen_ref),
    )
    comida_id = cur.lastrowid
    for c in cantidades:
        conn.execute(
            "INSERT INTO ingesta (person_id, day, ts_local, metric_key, amount, estimado, comida_id, "
            "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (person_id, day, ts_local, c["metric_key"], c["amount"], int(bool(c.get("estimado", True))),
             comida_id, now, now),
        )
        _recalcular_ingesta_dia(conn, person_id, day, c["metric_key"])
    _, lineas = _lineas_producto_comida(productos)
    if lineas:
        _escribir_comida_producto(conn, comida_id, lineas, now)
    from . import despensa_envio  # local import: despensa_envio imports this module's own helpers
    despensa_envio.actualizar_para_comida(conn, person_id, comida_id, day, ts_local, descripcion,
                                           compartida=compartida)
    return comida_id


def crear_comida(conn: sqlite3.Connection, person_id: int, day: str, cantidades: list[dict],
                  descripcion: str | None = None, ts_local: str | None = None,
                  momento: str | None = None, productos: list[dict] | None = None, *,
                  en_casa: bool | None = None, origen: str | None = None,
                  origen_ref: str | None = None, compartida: bool | None = None) -> int:
    """`cantidades`: a list of {metric_key, amount, estimado}, already validated by the caller
    (herramientas._registrar_comida) -- one per key, amount > 0. Writes the `comida` row and every
    child `ingesta` row in one transaction, recalculating each touched key's day total. `productos`
    (BODY-COMIDA-PRODUCTO-1): optional [{producto_id, cantidad, unidad, nombre}] -- this meal's own
    product lines, written to `comida_producto` in the SAME transaction. `en_casa`/`origen`/
    `origen_ref`/`compartida`: see `_crear_comida_tx` above."""
    with conn:
        return _crear_comida_tx(conn, person_id, day, cantidades, descripcion, ts_local, momento, productos,
                                 en_casa=en_casa, origen=origen, origen_ref=origen_ref, compartida=compartida)


def _borrar_comida_tx(conn: sqlite3.Connection, person_id: int, comida_id: int) -> bool:
    """`borrar_comida`'s own body, without its own `with conn:` -- same reason as `_crear_comida_tx`
    above (body/comida_compartida.py's own undo, which removes a comida alongside its own rows).
    Returns True when its cut was already LIVE at Hogar (BODY-DESPENSA-TUMBA-1): the comida row
    (and so its FK'd outbox row) is gone by the time any caller could send that DELETE, so
    despensa_envio.borrar_para_comida leaves a durable despensa_tumba row behind instead, for the
    drain (procesar_pendientes) to retry until Hogar answers -- never a direct, best-effort call.
    False when there was nothing live to undo at Hogar (never sent, already a plain proposal,
    already closed/undone there, or this person has no key at all)."""
    fila = conn.execute(
        "SELECT day FROM comida WHERE id = ? AND person_id = ?", (comida_id, person_id)
    ).fetchone()
    if fila is None:
        raise ValueError("comida_id: not this person's own meal")
    day = fila["day"]
    claves = [r["metric_key"] for r in conn.execute(
        "SELECT DISTINCT metric_key FROM ingesta WHERE comida_id = ?", (comida_id,))]
    conn.execute("DELETE FROM ingesta WHERE comida_id = ?", (comida_id,))
    # BODY-COMIDA-PRODUCTO-1: this meal's own product lines, if any -- deleted first, same FK-order
    # reasoning as every other child row above (comida_producto.comida_id carries no CASCADE).
    conn.execute("DELETE FROM comida_producto WHERE comida_id = ?", (comida_id,))
    from . import despensa_envio  # local import: see _crear_comida_tx's own comment
    tumba_escrita = despensa_envio.borrar_para_comida(conn, person_id, comida_id)
    conn.execute("DELETE FROM comida WHERE id = ?", (comida_id,))
    for metric_key in claves:
        _recalcular_ingesta_dia(conn, person_id, day, metric_key)
    return tumba_escrita


def borrar_comida(conn: sqlite3.Connection, person_id: int, comida_id: int) -> bool:
    """Deletes a meal and every one of its own `ingesta` children together (ruling 3's "Deshacer
    removes them together"), recalculating each touched key's day total afterwards. Returns True
    when a live Hogar cut left a durable despensa_tumba row for the drain to retry -- see
    `_borrar_comida_tx` above."""
    with conn:
        return _borrar_comida_tx(conn, person_id, comida_id)


def corregir_comida(conn: sqlite3.Connection, person_id: int, comida_id: int, *, ts_local: str | None = None,
                     day: str | None = None, descripcion: str | None = None,
                     cantidades: list[dict] | None = None, productos: list[dict] | None = None,
                     en_casa: bool | None = None) -> None:
    """Corrects a meal AS A UNIT (BODY-COMIDA-CORREGIR-1 ruling 1): the one writer of a `comida`
    row's own day/ts_local/descripcion, unconditionally set to whatever the caller passes --
    the caller (body/agente/propuestas.py) always carries a meal's FULL resolved state in
    `despues`/`antes`, so there is no partial-update case to support here, unlike
    `actualizar_periodo`'s `_SIN_DAR` sentinel. `cantidades`, when given, REPLACES the meal's
    whole set of `ingesta` children -- never merged with what was there, the same all-or-nothing
    shape `crear_comida` itself writes with; left out (None), the existing rows just follow the
    meal's own new day/ts_local. Refuses a comida_id that is not this person's own. Re-derives
    every touched metric_key's daily total in the SAME transaction, for both the old day and the
    new one when the day moves. `productos` (BODY-COMIDA-PRODUCTO-1), given only alongside
    `cantidades` (herramientas.py's own rule -- changing which products this meal names always
    recomputes the resulting amounts too): REPLACES the meal's whole `comida_producto` set, the
    same full-replace convention `cantidades` itself already uses; left out (None) while
    `cantidades` IS given, the meal's existing product lines are left exactly as they are.
    `en_casa` (BODY-DESPENSA-EN-CASA-1 ruling 1): unconditionally written, same as day/ts_local/
    descripcion above -- the caller (herramientas._corregir_comida) resolves "left out" to the
    meal's own CURRENT value before calling, the same convention descripcion/day already use here.
    `origen`/`origen_ref` are never touched by a correction: a meal's Hogar origin, when it has
    one, is fixed at creation (ruling 1b)."""
    fila = conn.execute("SELECT day FROM comida WHERE id = ? AND person_id = ?", (comida_id, person_id)).fetchone()
    if fila is None:
        raise ValueError("comida_id: not this person's own meal")
    dia_anterior = fila["day"]
    nuevo_day = day if day is not None else dia_anterior
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with conn:
        conn.execute(
            "UPDATE comida SET day = ?, ts_local = ?, descripcion = ?, updated_at = ?, en_casa = ? "
            "WHERE id = ? AND person_id = ?",
            (nuevo_day, ts_local, descripcion, now, None if en_casa is None else int(bool(en_casa)),
             comida_id, person_id),
        )
        if cantidades is not None:
            claves = {r["metric_key"] for r in conn.execute(
                "SELECT DISTINCT metric_key FROM ingesta WHERE comida_id = ?", (comida_id,))}
            conn.execute("DELETE FROM ingesta WHERE comida_id = ?", (comida_id,))
            for c in cantidades:
                conn.execute(
                    "INSERT INTO ingesta (person_id, day, ts_local, metric_key, amount, estimado, comida_id, "
                    "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (person_id, nuevo_day, ts_local, c["metric_key"], c["amount"],
                     int(bool(c.get("estimado", True))), comida_id, now, now),
                )
            claves |= {c["metric_key"] for c in cantidades}
            reemplazar, lineas = _lineas_producto_comida(productos)
            if reemplazar:
                conn.execute("DELETE FROM comida_producto WHERE comida_id = ?", (comida_id,))
                _escribir_comida_producto(conn, comida_id, lineas, now)
        else:
            conn.execute("UPDATE ingesta SET day = ?, ts_local = ? WHERE comida_id = ?",
                        (nuevo_day, ts_local, comida_id))
            claves = {r["metric_key"] for r in conn.execute(
                "SELECT DISTINCT metric_key FROM ingesta WHERE comida_id = ?", (comida_id,))}
        for metric_key in claves:
            _recalcular_ingesta_dia(conn, person_id, nuevo_day, metric_key)
        if dia_anterior != nuevo_day:
            for metric_key in claves:
                _recalcular_ingesta_dia(conn, person_id, dia_anterior, metric_key)
        from . import despensa_envio  # local import: see _crear_comida_tx's own comment
        despensa_envio.actualizar_para_comida(conn, person_id, comida_id, nuevo_day, ts_local, descripcion)


def comidas_del_dia(conn: sqlite3.Connection, person_id: int, day: str) -> list[dict]:
    """One entry per MEAL that day (ruling 5): a `comida` row's own children grouped under its own
    description/time, and each legacy comida_id-NULL `ingesta` row standing alone as its own
    one-item meal, keeping its own descripcion/ts_local exactly as before -- ordered the same way
    `load_day`'s own ingesta list is (COALESCE(ts_local, ''), id), so an untimed meal sorts last.

    BODY-COMIDA-PRODUCTO-1: a real meal (`comida_id` present) also carries its own `productos`
    list -- [{producto_id, nombre, cantidad, unidad}], this person's own language name, empty for
    a meal that names none and for every legacy standalone-ingesta "meal" (which can never have
    one -- `comida_producto.comida_id` only ever points at a real `comida` row)."""
    rows = conn.execute(
        "SELECT i.id, i.ts_local, i.descripcion AS ingesta_descripcion, i.metric_key, i.amount, "
        "i.estimado, i.comida_id, c.descripcion AS comida_descripcion, c.ts_local AS comida_ts_local "
        "FROM ingesta i LEFT JOIN comida c ON c.id = i.comida_id "
        "WHERE i.person_id = ? AND i.day = ? ORDER BY COALESCE(i.ts_local, ''), i.id",
        (person_id, day),
    ).fetchall()
    grupos: dict = {}
    orden: list = []
    for r in rows:
        es_comida = r["comida_id"] is not None
        clave = ("comida", r["comida_id"]) if es_comida else ("ingesta", r["id"])
        if clave not in grupos:
            grupos[clave] = {
                "ts_local": r["comida_ts_local"] if es_comida else r["ts_local"],
                "descripcion": r["comida_descripcion"] if es_comida else r["ingesta_descripcion"],
                "cantidades": [],
                "productos": [],
            }
            orden.append(clave)
        grupos[clave]["cantidades"].append(
            {"metric_key": r["metric_key"], "amount": r["amount"], "estimado": bool(r["estimado"])})
    comida_ids = [cid for (tipo, cid) in orden if tipo == "comida"]
    if comida_ids:
        lang = person(conn, person_id)["language"]
        placeholders = ",".join("?" * len(comida_ids))
        for fp in conn.execute(
            f"SELECT cp.comida_id, cp.producto_id, cp.cantidad, cp.unidad, p.nombre, p.nombre_es, p.nombre_en "
            f"FROM comida_producto cp JOIN producto p ON p.id = cp.producto_id "
            f"WHERE cp.comida_id IN ({placeholders}) ORDER BY cp.id", comida_ids,
        ):
            nombre = (fp["nombre_en"] or fp["nombre_es"] or fp["nombre"]) if lang == "en" else \
                (fp["nombre_es"] or fp["nombre_en"] or fp["nombre"])
            grupos[("comida", fp["comida_id"])]["productos"].append({
                "producto_id": fp["producto_id"], "nombre": nombre,
                "cantidad": fp["cantidad"], "unidad": fp["unidad"],
            })
    return [grupos[c] for c in orden]


# ---- checkin (BODY-CHECKIN-1): crear_checkin/borrar_checkin are the ONE writer of `checkin` --
# each recomputes every touched key's day value through _recalcular_checkin_dia, the LATEST
# reading of the day (ruling 1), the same set_metric-based template _recalcular_ingesta_dia uses
# for a SUM. The note lives in its own table (checkin_nota), written/deleted alongside in the SAME
# transaction (ruling 3: "Apply writes readings + note in ONE transaction; Deshacer removes them
# together"), sharing checkin's own id rather than a foreign-key column.

def _recalcular_checkin_dia(conn: sqlite3.Connection, person_id: int, day: str, metric_key: str) -> None:
    assert metric_key in CHECKIN_METRIC_KEYS
    fila = conn.execute(
        f"SELECT {metric_key} AS v FROM checkin WHERE person_id = ? AND day = ? AND {metric_key} IS NOT NULL "
        "ORDER BY created_at DESC, id DESC LIMIT 1",
        (person_id, day),
    ).fetchone()
    set_metric(conn, day, metric_key, fila["v"] if fila else None, "self", person_id)


def crear_checkin(conn: sqlite3.Connection, person_id: int, day: str, momento: str, *, ts_local: str | None = None,
                   mood: int | None = None, energy: int | None = None, stress_felt: int | None = None,
                   nota: str | None = None) -> int:
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with conn:
        cur = conn.execute(
            "INSERT INTO checkin (person_id, day, ts_local, momento, mood, energy, stress_felt, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (person_id, day, ts_local, momento, mood, energy, stress_felt, now),
        )
        checkin_id = cur.lastrowid
        if nota is not None:
            conn.execute(
                "INSERT INTO checkin_nota (id, person_id, day, ts_local, momento, nota, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (checkin_id, person_id, day, ts_local, momento, nota, now),
            )
        for metric_key, valor in (("mood", mood), ("energy", energy), ("stress_felt", stress_felt)):
            if valor is not None:
                _recalcular_checkin_dia(conn, person_id, day, metric_key)
    return checkin_id


def borrar_checkin(conn: sqlite3.Connection, person_id: int, checkin_id: int) -> None:
    fila = conn.execute(
        "SELECT day, mood, energy, stress_felt FROM checkin WHERE id = ? AND person_id = ?",
        (checkin_id, person_id),
    ).fetchone()
    if fila is None:
        raise ValueError("checkin_id: not this person's own check-in")
    day = fila["day"]
    claves = [k for k in CHECKIN_METRIC_KEYS if fila[k] is not None]
    with conn:
        conn.execute("DELETE FROM checkin_nota WHERE id = ?", (checkin_id,))
        conn.execute("DELETE FROM checkin WHERE id = ?", (checkin_id,))
        for metric_key in claves:
            _recalcular_checkin_dia(conn, person_id, day, metric_key)


def checkins_del_dia(conn: sqlite3.Connection, person_id: int, day: str) -> list[dict]:
    """Every check-in of the day (ruling 5), each paired with its own note when it has one --
    joined by the shared id, ordered by when it was recorded. Only body/rutas/hoy.py's Día route
    calls this -- never load_day (the assistant's leer_dia reads that), so the note never reaches
    any read tool by construction (ruling 4)."""
    rows = conn.execute(
        "SELECT c.id, c.ts_local, c.momento, c.mood, c.energy, c.stress_felt, n.nota "
        "FROM checkin c LEFT JOIN checkin_nota n ON n.id = c.id "
        "WHERE c.person_id = ? AND c.day = ? ORDER BY c.created_at, c.id",
        (person_id, day),
    ).fetchall()
    return [dict(r) for r in rows]


# ---- periodos (BODY-PERIODO-1): a marked stretch of days (illness, travel, injury) that a
# baseline's usual range and an experiment's counted days leave out -- never re-weighted. The
# person's own note is kept like moment.note and ingesta.descripcion, never printed or logged.

# A baseline/experiment sweep calls periodos()/dias_marcados() once per day THROUGH THE SAME
# CONNECTION (readiness.compute's own 56-strip-day loop behind /shifts, BODY-RENDIMIENTO-1/2) --
# periods are rare (an illness, a trip), so one real query per connection beats one per call.
# Keyed by id(conn), never by the Connection object itself (sqlite3.Connection accepts no extra
# attribute and is not weak-referenceable); connect() purges any entry left under a reused id
# before this cache could ever be read through the new connection it names (see connect()'s own
# comment), so a cache hit here can only be this same connection's own earlier read.
_PERIODOS_LOCK = threading.Lock()
_PERIODOS_CACHE: dict[tuple[int, int], tuple[list[sqlite3.Row], str | None]] = {}


def _periodos_de_persona(conn: sqlite3.Connection, person_id: int) -> tuple[list[sqlite3.Row], str | None]:
    """This person's own period rows, ORDER BY start_day, paired with their timezone -- read in
    the SAME statement (a JOIN), not a separate person() call, so dias_marcados (below) no longer
    re-reads the timezone on every call while an open period overlaps the range (BODY-PERIODO-
    PANTALLAS-1-B: that per-call read turned /day/{d}'s 38 statements into 55 against a ceiling of
    45). zona is None when this person has no periods at all -- dias_marcados never needs it then,
    so a person with no periods still pays no timezone lookup, same as before.

    BODY-PLAN-FASES-4 ruling 3: the SAME statement also joins period_kind, so every row carries its
    own kind's _excluye_del_rango/_lleva_zona -- dias_marcados/zonas_en_recuperacion read those
    instead of a hardcoded kind string, at no extra statement cost."""
    key = (id(conn), person_id)
    with _PERIODOS_LOCK:
        cached = _PERIODOS_CACHE.get(key)
    if cached is None:
        rows = conn.execute(
            "SELECT period.*, person.timezone AS _zona, "
            "period_kind.excluye_del_rango AS _excluye_del_rango, period_kind.lleva_zona AS _lleva_zona "
            "FROM period "
            "JOIN person ON person.id = period.person_id "
            "JOIN period_kind ON period_kind.key = period.kind "
            "WHERE period.person_id = ? ORDER BY period.start_day",
            (person_id,),
        ).fetchall()
        zona = rows[0]["_zona"] if rows else None
        cached = (rows, zona)
        with _PERIODOS_LOCK:
            _PERIODOS_CACHE[key] = cached
    return cached


def invalidar_periodos_cache(conn: sqlite3.Connection, person_id: int) -> None:
    with _PERIODOS_LOCK:
        _PERIODOS_CACHE.pop((id(conn), person_id), None)


def _solapan(rows: list[sqlite3.Row], desde: str, hasta: str) -> list[sqlite3.Row]:
    return [r for r in rows if r["start_day"] <= hasta and (r["end_day"] is None or r["end_day"] >= desde)]


def periodos(conn: sqlite3.Connection, person_id: int, desde: str, hasta: str) -> list[sqlite3.Row]:
    """This person's own periods overlapping [desde, hasta] -- an open period (end_day NULL)
    always overlaps anything that is not entirely before its start_day. Filtered in memory from
    _periodos_de_persona's own cached full list, same rows and order a fresh ranged SELECT would
    give (that list is already ORDER BY start_day, and filtering never reorders)."""
    rows, _ = _periodos_de_persona(conn, person_id)
    return _solapan(rows, desde, hasta)


def zonas_en_recuperacion(conn: sqlite3.Connection, person_id: int, day: str) -> frozenset[str]:
    """BODY-LESION-ZONA-1 ruling 2: the union of zonas from this person's own OPEN periods, of a
    kind whose lleva_zona=1 (BODY-PLAN-FASES-4 ruling 3: 'lesion' or 'molestia' today, data, never a
    hardcoded kind string), covering `day` -- a closed period's zonas, a kind with lleva_zona=0, or
    a period with no zonas named, never contribute. Used by every training read (leer_entreno,
    leer_dia, Día's training section, the registrar_entreno card, Hoy's own body view) to mark a
    lighter set as deliberate, never a drop. Never the period's own note (ruling 2's own privacy
    promise)."""
    rows = periodos(conn, person_id, day, day)
    out: set[str] = set()
    for r in rows:
        if r["_lleva_zona"] and r["end_day"] is None and r["zonas"]:
            out |= set(json.loads(r["zonas"]))
    return frozenset(out)


def dias_marcados(conn: sqlite3.Connection, person_id: int, desde: str, hasta: str) -> set[str]:
    """ISO days in [desde, hasta] covered by one of this person's own periods of a kind whose
    excluye_del_rango=1 (BODY-PLAN-FASES-4 ruling 3: every kind except 'molestia' today, data,
    never a hardcoded kind string) -- an open period (end_day IS NULL) counts through TODAY in the
    person's own timezone, never past it. The zone comes from _periodos_de_persona's own cache (one
    read per connection, at most), never a fresh person() call here -- the common case (no periods
    at all, or only closed ones) still costs no timezone lookup, since zona is only read above when
    this person has a period at all. "today" itself is always computed fresh from that cached zone
    at call time, so a midnight crossing still moves it -- only the ZONE is cached, never the date."""
    rows, zona = _periodos_de_persona(conn, person_id)
    overlapping = [r for r in _solapan(rows, desde, hasta) if r["_excluye_del_rango"]]
    if not overlapping:
        return set()
    hoy: str | None = None
    out: set[str] = set()
    for r in overlapping:
        fin_val = r["end_day"]
        if fin_val is None:
            if hoy is None:
                hoy = datetime.now(ZoneInfo(zona)).date().isoformat()
            fin_val = hoy
        ini = max(r["start_day"], desde)
        fin = min(fin_val, hasta)
        if fin < ini:
            continue
        d, limite = date.fromisoformat(ini), date.fromisoformat(fin)
        while d <= limite:
            out.add(d.isoformat())
            d += timedelta(1)
    return out


# Ruling 4: the morning-after follow-up stays due through this many days after the trained day --
# the morning right after (day + 1) is the earliest it becomes due, and it stops appearing once
# this many days have passed (day + MANANA_VENCE_DIAS + 1 never shows it again).
MANANA_VENCE_DIAS = 2


def registrar_dolor_entreno(conn: sqlite3.Connection, person_id: int, day: str, sets_source: str,
                             sets_source_id: str, filas: list[dict]) -> None:
    """Ruling 3: upserts one entreno_dolor row per `filas` item ({"ejercicio", "zona",
    "dolor_durante", "dolor_despues", "movimiento"}) -- the UNIQUE(person_id, sets_source,
    sets_source_id, ejercicio) key makes a second save for the same exercise an edit, never a
    second row (ruling 3's own "editing later is the same form prefilled")."""
    ahora = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with conn:
        for f in filas:
            conn.execute(
                "INSERT INTO entreno_dolor (person_id, day, sets_source, sets_source_id, ejercicio, "
                "zona, dolor_durante, dolor_despues, movimiento, creado_en) VALUES (?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(person_id, sets_source, sets_source_id, ejercicio) DO UPDATE SET "
                "dolor_durante=excluded.dolor_durante, dolor_despues=excluded.dolor_despues, "
                "movimiento=excluded.movimiento",
                (person_id, day, sets_source, sets_source_id, f["ejercicio"], f["zona"],
                 f.get("dolor_durante"), f.get("dolor_despues"), f.get("movimiento"), ahora),
            )


def dolor_de_sesion(conn: sqlite3.Connection, person_id: int, sets_source: str,
                     sets_source_id: str) -> list[dict]:
    """This person's own entreno_dolor rows for one session -- read by both the session screen
    (ruling 3's prefill on edit) and the assistant's own leer_entreno (ruling 5)."""
    rows = conn.execute(
        "SELECT * FROM entreno_dolor WHERE person_id = ? AND sets_source = ? AND sets_source_id = ? "
        "ORDER BY id", (person_id, sets_source, sets_source_id),
    ).fetchall()
    return [dict(r) for r in rows]


def pendientes_dolor_manana(conn: sqlite3.Connection, person_id: int, day: str) -> list[dict]:
    """Ruling 4: this person's own due 'morning after' follow-ups for `day` -- one entry per
    (día entrenado, zona) still carrying an entreno_dolor row with dolor_manana NULL, for a día
    entrenado up to MANANA_VENCE_DIAS days before `day` (ruling 4's own "until answered or until 2
    days pass"). A small, reusable read -- never a one-off branch -- so a later 'ask tomorrow'
    follow-up can share it (ruling 4's own instruction)."""
    hasta_dt = date.fromisoformat(day)
    desde = (hasta_dt - timedelta(days=MANANA_VENCE_DIAS)).isoformat()
    hasta = (hasta_dt - timedelta(days=1)).isoformat()
    rows = conn.execute(
        "SELECT day, zona, GROUP_CONCAT(DISTINCT ejercicio) AS ejercicios FROM entreno_dolor "
        "WHERE person_id = ? AND day BETWEEN ? AND ? AND dolor_manana IS NULL "
        "GROUP BY day, zona ORDER BY day, zona",
        (person_id, desde, hasta),
    ).fetchall()
    return [{"day": r["day"], "zona": r["zona"], "ejercicios": r["ejercicios"].split(",")} for r in rows]


def registrar_dolor_manana(conn: sqlite3.Connection, person_id: int, day: str, zona: str,
                            valor: int) -> None:
    """Ruling 4: fills dolor_manana + manana_registrado_en on every still-open row of this zona on
    `day` -- one answer covers every exercise the card named for that zona that day."""
    ahora = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with conn:
        conn.execute(
            "UPDATE entreno_dolor SET dolor_manana = ?, manana_registrado_en = ? WHERE person_id = ? "
            "AND day = ? AND zona = ? AND dolor_manana IS NULL",
            (valor, ahora, person_id, day, zona),
        )


def set_de_persona(conn: sqlite3.Connection, person_id: int, tipo: str, nombre_norm: str) -> list[dict] | None:
    """BODY-PARTIDO-2 ruling 2: this person's OWN stored check-in set for (tipo, nombre_norm),
    ordered, or None when they have never saved a check-in for it yet -- the caller then falls back
    to the matched default (body/checkin_sesion.py's own set_para), never copied until first save."""
    fila = conn.execute(
        "SELECT id FROM set_pregunta WHERE person_id = ? AND tipo = ? AND nombre_norm = ?",
        (person_id, tipo, nombre_norm),
    ).fetchone()
    if fila is None:
        return None
    rows = conn.execute(
        "SELECT clave, tipo_pregunta, texto, opciones_json, origen FROM set_pregunta_item "
        "WHERE set_pregunta_id = ? ORDER BY orden", (fila["id"],),
    ).fetchall()
    out = []
    for r in rows:
        item = {"clave": r["clave"], "tipo_pregunta": r["tipo_pregunta"], "texto": r["texto"],
                "origen": r["origen"]}
        item["opciones"] = json.loads(r["opciones_json"]) if r["opciones_json"] else None
        out.append(item)
    return out


def guardar_set_pregunta(conn: sqlite3.Connection, person_id: int, tipo: str, nombre_norm: str,
                          preguntas: list[dict]) -> int:
    """BODY-PARTIDO-2 ruling 2: copies `preguntas` (checkin_sesion.set_para's own shape --
    {"clave","tipo_pregunta","texto","opciones"} per item) into this person's own rows, once, the
    first time they save a check-in for this (tipo, nombre_norm) -- every default item's own
    `texto` is an i18n KEY, `origen` 'defecto'. Returns the new set_pregunta.id."""
    ahora = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with conn:
        set_id = conn.execute(
            "INSERT INTO set_pregunta (person_id, tipo, nombre_norm, creado_en) VALUES (?, ?, ?, ?)",
            (person_id, tipo, nombre_norm, ahora),
        ).lastrowid
        for i, p in enumerate(preguntas):
            opciones_json = json.dumps(p["opciones"]) if p.get("opciones") else None
            conn.execute(
                "INSERT INTO set_pregunta_item (set_pregunta_id, orden, clave, tipo_pregunta, texto, "
                "opciones_json, origen) VALUES (?, ?, ?, ?, ?, ?, 'defecto')",
                (set_id, i, p["clave"], p["tipo_pregunta"], p["texto"], opciones_json),
            )
    return set_id


def registrar_respuestas_sesion(conn: sqlite3.Connection, person_id: int, sets_source: str,
                                 sets_source_id: str, respuestas: dict[str, str]) -> None:
    """BODY-PARTIDO-2 ruling 1: upserts one set_pregunta_respuesta row per clave in `respuestas` --
    the UNIQUE(person_id, sets_source, sets_source_id, pregunta_clave) key makes a re-save an edit,
    never a second row (the entreno_dolor precedent)."""
    ahora = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with conn:
        for clave, valor in respuestas.items():
            conn.execute(
                "INSERT INTO set_pregunta_respuesta (person_id, sets_source, sets_source_id, "
                "pregunta_clave, valor, creado_en, actualizado_en) VALUES (?,?,?,?,?,?,?) "
                "ON CONFLICT(person_id, sets_source, sets_source_id, pregunta_clave) DO UPDATE SET "
                "valor=excluded.valor, actualizado_en=excluded.actualizado_en",
                (person_id, sets_source, sets_source_id, clave, valor, ahora, ahora),
            )


def respuestas_de_sesion(conn: sqlite3.Connection, person_id: int, sets_source: str,
                          sets_source_id: str) -> dict[str, str]:
    """This person's own check-in answers for one session, by question clave -- read by both the
    session screen (prefill) and the assistant's own leer_entreno (ruling 5)."""
    rows = conn.execute(
        "SELECT pregunta_clave, valor FROM set_pregunta_respuesta WHERE person_id = ? AND "
        "sets_source = ? AND sets_source_id = ?", (person_id, sets_source, sets_source_id),
    ).fetchall()
    return {r["pregunta_clave"]: r["valor"] for r in rows}


def _validar_zonas(zonas: list[str] | None) -> str | None:
    """BODY-LESION-ZONA-1 ruling 1: a period's own zonas, as JSON for storage -- values from
    `anatomia.CATEGORIA_ENUM` only, the same vocabulary a training exercise's own categoria already
    speaks. An empty list means the same as None ("no part named"), never an empty-array row."""
    if not zonas:
        return None
    invalidas = [z for z in zonas if z not in anatomia.CATEGORIA_ENUM]
    if invalidas:
        raise ValueError(f"unknown zona(s): {invalidas!r}; allowed: {anatomia.CATEGORIA_ENUM!r}")
    return json.dumps(list(zonas))


def crear_periodo(conn: sqlite3.Connection, person_id: int, kind: str, start_day: str,
                   end_day: str | None = None, note: str | None = None,
                   zonas: list[str] | None = None) -> int:
    if conn.execute("SELECT 1 FROM period_kind WHERE key = ?", (kind,)).fetchone() is None:
        raise ValueError(f"unknown period kind: {kind!r}")
    zonas_json = _validar_zonas(zonas)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with conn:
        cur = conn.execute(
            "INSERT INTO period (person_id, kind, start_day, end_day, note, created_at, updated_at, zonas) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (person_id, kind, start_day, end_day, note, now, now, zonas_json),
        )
    invalidar_periodos_cache(conn, person_id)
    return cur.lastrowid


_SIN_DAR = object()  # sentinel: "this field was not given", distinct from an intentional None


def actualizar_periodo(conn: sqlite3.Connection, person_id: int, period_id: int, *, kind: str | None = None,
                        start_day: str | None = None, end_day=_SIN_DAR, note=_SIN_DAR,
                        zonas=_SIN_DAR) -> None:
    """Updates one of this person's own periods -- only the fields actually given change. end_day,
    note and zonas each use the _SIN_DAR sentinel rather than a None default, since all three are
    legitimately settable to None (end_day -> reopened, note -> cleared, zonas -> no part named
    any more), unlike kind/start_day, which never are. Refuses a period_id that is not this
    person's own."""
    propio = conn.execute("SELECT 1 FROM period WHERE id = ? AND person_id = ?", (period_id, person_id)).fetchone()
    if propio is None:
        raise ValueError("period_id: not this person's own period")
    if kind is not None and conn.execute("SELECT 1 FROM period_kind WHERE key = ?", (kind,)).fetchone() is None:
        raise ValueError(f"unknown period kind: {kind!r}")
    sets, vals = [], []
    if kind is not None:
        sets.append("kind = ?")
        vals.append(kind)
    if start_day is not None:
        sets.append("start_day = ?")
        vals.append(start_day)
    if end_day is not _SIN_DAR:
        sets.append("end_day = ?")
        vals.append(end_day)
    if note is not _SIN_DAR:
        sets.append("note = ?")
        vals.append(note)
    if zonas is not _SIN_DAR:
        sets.append("zonas = ?")
        vals.append(_validar_zonas(zonas))
    if not sets:
        return
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    sets.append("updated_at = ?")
    vals.append(now)
    vals += [period_id, person_id]
    with conn:
        conn.execute(f"UPDATE period SET {', '.join(sets)} WHERE id = ? AND person_id = ?", vals)
    invalidar_periodos_cache(conn, person_id)


def marcar_periodo_sigue_preguntado(conn: sqlite3.Connection, person_id: int, period_id: int, day: str) -> None:
    """BODY-REVISION-DIA-PERIODO-1 ruling 2: records the day Hoy's own "still going?" nudge was
    last answered "Still going" -- the ONLY writer of this column; never touches kind, start_day,
    end_day, note or zonas, and never closes the period itself (Body never sets an end date on its
    own). Refuses a period_id that is not this person's own, the same ownership check
    actualizar_periodo uses."""
    propio = conn.execute("SELECT 1 FROM period WHERE id = ? AND person_id = ?", (period_id, person_id)).fetchone()
    if propio is None:
        raise ValueError("period_id: not this person's own period")
    with conn:
        conn.execute("UPDATE period SET sigue_preguntado_en = ? WHERE id = ? AND person_id = ?",
                     (day, period_id, person_id))
    invalidar_periodos_cache(conn, person_id)


def borrar_periodo(conn: sqlite3.Connection, person_id: int, period_id: int) -> None:
    fila = conn.execute("SELECT 1 FROM period WHERE id = ? AND person_id = ?", (period_id, person_id)).fetchone()
    if fila is None:
        raise ValueError("period_id: not this person's own period")
    with conn:
        conn.execute("DELETE FROM period WHERE id = ? AND person_id = ?", (period_id, person_id))
    invalidar_periodos_cache(conn, person_id)


def anotar_sesion_plan(conn: sqlite3.Connection, person_id: int, plan_id: int, nota: str | None,
                        nota_en: str | None, status: str, origen: str | None = None) -> None:
    """The one writer of `plan.nota_sesion`/`nota_sesion_en`/`nota_sesion_origen` (BODY-HOGAR-
    ESCRIBE-1 ruling 4, origen added by BODY-HOGAR-NOTA-SESION-GUARD-1 ruling 1-2): the caller
    (body/agente/propuestas.py) always resolves the row's FULL new state first -- the new note,
    its own timestamp and who wrote it on apply, or the exact prior triple on undo -- the same
    all-or-nothing, caller-resolves-state shape `corregir_comida`/`corregir_periodo` already write
    with. `status` is always given explicitly (never a sentinel): when the person did not say the
    session was done, the caller passes the plan's own CURRENT status back unchanged, so this
    writer never has to guess what "untouched" means. `origen` defaults to None (an older caller,
    or an undo restoring a pre-this-slice proposal's missing key, reads as "written for the
    person"). Refuses a plan_id that is not this person's own."""
    fila = conn.execute("SELECT 1 FROM plan WHERE id = ? AND person_id = ?", (plan_id, person_id)).fetchone()
    if fila is None:
        raise ValueError("plan_id: not this person's own plan")
    with conn:
        conn.execute(
            "UPDATE plan SET nota_sesion = ?, nota_sesion_en = ?, status = ?, nota_sesion_origen = ? "
            "WHERE id = ? AND person_id = ?",
            (nota, nota_en, status, origen, plan_id, person_id),
        )


def _verificar_origen_plan_mover(fila: sqlite3.Row, origen: str) -> None:
    """BODY-PLAN-MOVER-1 ruling 6 (ORCH-CARLOS-DELEGATES-TIER-1-1, the BODY-HOGAR-NOTA-SESION-
    GUARD-1 shape): the household never moves, cancels or swaps a person's own session -- a write
    with origen 'hogar' is refused unless `fila`'s own hogar_id is set (the plan row belongs to
    the household). 'persona' (every caller in this slice) is always allowed."""
    if origen == "hogar" and fila["hogar_id"] is None:
        raise ValueError("origen: hogar cannot write a person-only plan row")


def mover_sesion_plan(conn: sqlite3.Connection, person_id: int, plan_id: int, day: str, time: str | None = None,
                       *, origen: str) -> None:
    """BODY-PLAN-MOVER-1 ruling 1: the one writer of a MOVE -- updates `day`/`time` on the SAME
    row, never a second record, so every other reader (all keyed on `day`) follows with no change.
    The FIRST move keeps the original day/time in movido_desde_day/movido_desde_time; a later move
    never overwrites that original pair. Refuses: a plan_id that is not this person's own, a done
    row, a target day in the past, and a collision -- the target day already holding another
    non-skipped plan row for this person (Hoy's own `!= 'skipped'` reader would then hide one of
    the two)."""
    fila = conn.execute(
        "SELECT day, time, status, hogar_id, movido_desde_day, movido_desde_time FROM plan "
        "WHERE id = ? AND person_id = ?", (plan_id, person_id),
    ).fetchone()
    if fila is None:
        raise ValueError("plan_id: not this person's own plan")
    _verificar_origen_plan_mover(fila, origen)
    if fila["status"] == "done":
        raise ValueError("plan_id: a done session cannot move")
    hoy = fechas.hoy_local(person(conn, person_id)).isoformat()
    if day < hoy:
        raise ValueError("day: cannot move to a past day")
    choque = conn.execute(
        "SELECT 1 FROM plan WHERE person_id = ? AND day = ? AND status != 'skipped' AND id != ?",
        (person_id, day, plan_id),
    ).fetchone()
    if choque is not None:
        raise ValueError("day: another planned session already holds that day")
    ya_movida = fila["movido_desde_day"] is not None
    desde_day = fila["movido_desde_day"] if ya_movida else fila["day"]
    desde_time = fila["movido_desde_time"] if ya_movida else fila["time"]
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with conn:
        conn.execute(
            "UPDATE plan SET day = ?, time = ?, movido_desde_day = ?, movido_desde_time = ?, "
            "movido_en = ?, movido_origen = ? WHERE id = ? AND person_id = ?",
            (day, time, desde_day, desde_time, now, origen, plan_id, person_id),
        )


def cancelar_sesion_plan(conn: sqlite3.Connection, person_id: int, plan_id: int, motivo: str, *,
                          origen: str) -> None:
    """BODY-PLAN-MOVER-1 ruling 2: the one writer of a CANCEL -- sets the existing, unwritten
    `status = 'skipped'` CHECK value (the CHECK itself is never widened) and records why, through
    `plan_cancelacion_motivo`'s own closed vocabulary. Refuses a plan_id that is not this person's
    own, a done row, and an unknown or inactive `motivo`."""
    fila = conn.execute(
        "SELECT status, hogar_id FROM plan WHERE id = ? AND person_id = ?", (plan_id, person_id),
    ).fetchone()
    if fila is None:
        raise ValueError("plan_id: not this person's own plan")
    _verificar_origen_plan_mover(fila, origen)
    if fila["status"] == "done":
        raise ValueError("plan_id: a done session cannot be cancelled")
    activo = conn.execute(
        "SELECT 1 FROM plan_cancelacion_motivo WHERE clave = ? AND activo = 1", (motivo,)
    ).fetchone()
    if activo is None:
        raise ValueError(f"motivo: unknown or inactive {motivo!r}")
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with conn:
        conn.execute(
            "UPDATE plan SET status = 'skipped', cancelado_en = ?, cancelado_motivo = ?, "
            "cancelado_origen = ? WHERE id = ? AND person_id = ?",
            (now, motivo, origen, plan_id, person_id),
        )


def cambiar_sesion_plan(conn: sqlite3.Connection, person_id: int, plan_id: int, titulo: str,
                         ejercicios: list | None = None, *, origen: str) -> None:
    """BODY-PLAN-MOVER-1 ruling 3: the one writer of a SWAP -- retitles the SAME row (gym becomes
    yoga), updating `ejercicios_json` only when `ejercicios` is given (left out, or None, keeps the
    row's current exercise list untouched); no new column -- the previous title lives in the
    proposal's own despues_json for the audit, not in a column here. Refuses a plan_id that is not
    this person's own."""
    fila = conn.execute("SELECT hogar_id FROM plan WHERE id = ? AND person_id = ?", (plan_id, person_id)).fetchone()
    if fila is None:
        raise ValueError("plan_id: not this person's own plan")
    _verificar_origen_plan_mover(fila, origen)
    with conn:
        if ejercicios is not None:
            conn.execute(
                "UPDATE plan SET title = ?, ejercicios_json = ? WHERE id = ? AND person_id = ?",
                (titulo, json.dumps(ejercicios, ensure_ascii=False), plan_id, person_id),
            )
        else:
            conn.execute("UPDATE plan SET title = ? WHERE id = ? AND person_id = ?",
                         (titulo, plan_id, person_id))
