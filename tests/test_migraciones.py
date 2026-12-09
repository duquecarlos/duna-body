"""BODY-HOGAR-ESCRIBE-1 ruling 1: a database built before 'hogar' existed as an origen/aplicada_via
value gains the widened CHECKs, keeping every existing row -- same guarded table-rebuild pattern as
every other CHECK widening in body/db.py. Invented demo data only, never a real figure."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

from body import db, despensa_llave, garmin_cuenta
from body.agente import conversacion as agente_conversacion

_OLD_PROPUESTA_AGENTE_COLUMNS_SIN_HOGAR = """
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
                         'proponer_plan', 'corregir_meta_plan', 'ampliar_plan')),
    objetivo_id     INTEGER REFERENCES goal(id),
    antes_json      TEXT CHECK (antes_json IS NULL OR json_valid(antes_json)),
    despues_json    TEXT NOT NULL CHECK (json_valid(despues_json)),
    estado          TEXT NOT NULL DEFAULT 'propuesta'
                        CHECK (estado IN ('propuesta', 'aplicada', 'descartada', 'expirada', 'deshecha')),
    creada_en       TEXT NOT NULL,
    expira_en       TEXT NOT NULL,
    resuelta_en     TEXT,
    aplicada_via    TEXT CHECK (aplicada_via IS NULL OR aplicada_via IN ('mcp'))
"""

_OLD_CONVERSACION_AGENTE_COLUMNS_SIN_HOGAR = """
    id INTEGER PRIMARY KEY, person_id INTEGER NOT NULL REFERENCES person(id),
    creada_en TEXT NOT NULL, titulo TEXT,
    origen TEXT CHECK (origen IS NULL OR origen IN ('mcp'))
"""


def _conn(case: unittest.TestCase) -> "db.sqlite3.Connection":
    conn = db.connect(Path(tempfile.mkdtemp(dir=TMP)) / "vieja.db")
    case.addCleanup(conn.close)
    return conn


class PropuestaAgenteHogarMigrationTest(unittest.TestCase):
    """A database whose propuesta_agente predates 'anotar_sesion'/'hogar' gains both widenings in
    one rebuild, keeping its existing row byte-for-byte."""

    def setUp(self):
        self.conn = _conn(self)
        db.init(self.conn)
        self.cid = agente_conversacion.crear(self.conn, 1)
        self.conn.execute("PRAGMA foreign_keys = OFF")
        self.conn.execute("DROP TABLE propuesta_agente")
        self.conn.execute(f"CREATE TABLE propuesta_agente ({_OLD_PROPUESTA_AGENTE_COLUMNS_SIN_HOGAR})")
        self.conn.execute(
            "INSERT INTO propuesta_agente (person_id, conversacion_id, accion, despues_json, estado, "
            "creada_en, expira_en, aplicada_via) VALUES (1, ?, 'proponer_plan', '{}', 'aplicada', "
            "'2026-11-09T00:00:00+00:00', '2026-11-09T00:10:00+00:00', 'mcp')",
            (self.cid,),
        )
        self.old_id = self.conn.execute(
            "SELECT id FROM propuesta_agente WHERE conversacion_id = ?", (self.cid,)
        ).fetchone()[0]
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.commit()

    def test_migration_widens_accion_and_aplicada_via_keeping_the_old_row(self):
        db.init(self.conn)
        row = self.conn.execute(
            "SELECT id, accion, aplicada_via FROM propuesta_agente WHERE conversacion_id = ?", (self.cid,)
        ).fetchone()
        self.assertEqual(row["id"], self.old_id)
        self.assertEqual(row["accion"], "proponer_plan")
        self.assertEqual(row["aplicada_via"], "mcp")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM propuesta_agente").fetchone()[0], 1)

        insert_anotar = self.conn.execute(
            "INSERT INTO propuesta_agente (person_id, conversacion_id, accion, despues_json, creada_en, "
            "expira_en) VALUES (1, ?, 'anotar_sesion', '{}', '2026-11-09T00:00:00+00:00', "
            "'2026-11-09T00:10:00+00:00')", (self.cid,),
        )
        self.conn.commit()
        self.assertEqual(insert_anotar.rowcount, 1)

        db.marcar_aplicada_via(self.conn, self.old_id, "hogar")
        updated = self.conn.execute(
            "SELECT aplicada_via FROM propuesta_agente WHERE id = ?", (self.old_id,)
        ).fetchone()
        self.assertEqual(updated["aplicada_via"], "hogar")

    def test_migration_is_idempotent(self):
        db.init(self.conn)
        db.init(self.conn)
        row = self.conn.execute(
            "SELECT id FROM propuesta_agente WHERE conversacion_id = ?", (self.cid,)
        ).fetchone()
        self.assertEqual(row["id"], self.old_id)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM propuesta_agente").fetchone()[0], 1)


_OLD_PROPUESTA_AGENTE_COLUMNS_SIN_CORREGIR_ENTRENO = """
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
                         'proponer_plan', 'corregir_meta_plan', 'ampliar_plan', 'anotar_sesion')),
    objetivo_id     INTEGER REFERENCES goal(id),
    antes_json      TEXT CHECK (antes_json IS NULL OR json_valid(antes_json)),
    despues_json    TEXT NOT NULL CHECK (json_valid(despues_json)),
    estado          TEXT NOT NULL DEFAULT 'propuesta'
                        CHECK (estado IN ('propuesta', 'aplicada', 'descartada', 'expirada', 'deshecha')),
    creada_en       TEXT NOT NULL,
    expira_en       TEXT NOT NULL,
    resuelta_en     TEXT,
    aplicada_via    TEXT CHECK (aplicada_via IS NULL OR aplicada_via IN ('mcp', 'hogar'))
"""


class PropuestaAgenteCorregirEntrenoMigrationTest(unittest.TestCase):
    """BODY-CORREGIR-MEDIDA-ENTRENO-1-W ruling A: a database whose propuesta_agente predates
    'corregir_entreno' gains the widening in one rebuild, keeping its existing rows byte-for-byte,
    and then accepts a 'corregir_entreno' row."""

    def setUp(self):
        self.conn = _conn(self)
        db.init(self.conn)
        self.cid = agente_conversacion.crear(self.conn, 1)
        self.conn.execute("PRAGMA foreign_keys = OFF")
        self.conn.execute("DROP TABLE propuesta_agente")
        self.conn.execute(
            f"CREATE TABLE propuesta_agente ({_OLD_PROPUESTA_AGENTE_COLUMNS_SIN_CORREGIR_ENTRENO})"
        )
        self.conn.execute(
            "INSERT INTO propuesta_agente (person_id, conversacion_id, accion, despues_json, estado, "
            "creada_en, expira_en) VALUES (1, ?, 'proponer_plan', '{}', 'aplicada', "
            "'2026-11-09T00:00:00+00:00', '2026-11-09T00:10:00+00:00')",
            (self.cid,),
        )
        self.conn.execute(
            "INSERT INTO propuesta_agente (person_id, conversacion_id, accion, despues_json, estado, "
            "creada_en, expira_en) VALUES (1, ?, 'registrar_entreno', '{}', 'propuesta', "
            "'2026-11-09T00:00:00+00:00', '2026-11-09T00:10:00+00:00')",
            (self.cid,),
        )
        self.old_ids = [
            r["id"] for r in self.conn.execute(
                "SELECT id FROM propuesta_agente WHERE conversacion_id = ? ORDER BY id", (self.cid,)
            ).fetchall()
        ]
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.commit()

    def test_migration_widens_accion_keeping_the_old_rows(self):
        db.init(self.conn)
        rows = self.conn.execute(
            "SELECT id FROM propuesta_agente WHERE conversacion_id = ? ORDER BY id", (self.cid,)
        ).fetchall()
        self.assertEqual([r["id"] for r in rows], self.old_ids)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM propuesta_agente").fetchone()[0], 2)

        insert_corregir = self.conn.execute(
            "INSERT INTO propuesta_agente (person_id, conversacion_id, accion, despues_json, creada_en, "
            "expira_en) VALUES (1, ?, 'corregir_entreno', '{}', '2026-11-09T00:00:00+00:00', "
            "'2026-11-09T00:10:00+00:00')", (self.cid,),
        )
        self.conn.commit()
        self.assertEqual(insert_corregir.rowcount, 1)

    def test_migration_is_idempotent(self):
        db.init(self.conn)
        db.init(self.conn)
        rows = self.conn.execute(
            "SELECT id FROM propuesta_agente WHERE conversacion_id = ? ORDER BY id", (self.cid,)
        ).fetchall()
        self.assertEqual([r["id"] for r in rows], self.old_ids)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM propuesta_agente").fetchone()[0], 2)


class PropuestaAgenteCorregirEntrenoFreshDbTest(unittest.TestCase):
    """A fresh database (built with the current _PROPUESTA_AGENTE_COLUMNS) accepts a
    'corregir_entreno' row directly, with no rebuild needed."""

    def test_fresh_database_accepts_corregir_entreno(self):
        conn = _conn(self)
        db.init(conn)
        cid = agente_conversacion.crear(conn, 1)
        insert_corregir = conn.execute(
            "INSERT INTO propuesta_agente (person_id, conversacion_id, accion, despues_json, creada_en, "
            "expira_en) VALUES (1, ?, 'corregir_entreno', '{}', '2026-11-09T00:00:00+00:00', "
            "'2026-11-09T00:10:00+00:00')", (cid,),
        )
        conn.commit()
        self.assertEqual(insert_corregir.rowcount, 1)


_OLD_PROPUESTA_AGENTE_COLUMNS_SIN_IMPORTAR_DESPLAZAMIENTO = """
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
                         'corregir_entreno')),
    objetivo_id     INTEGER REFERENCES goal(id),
    antes_json      TEXT CHECK (antes_json IS NULL OR json_valid(antes_json)),
    despues_json    TEXT NOT NULL CHECK (json_valid(despues_json)),
    estado          TEXT NOT NULL DEFAULT 'propuesta'
                        CHECK (estado IN ('propuesta', 'aplicada', 'descartada', 'expirada', 'deshecha')),
    creada_en       TEXT NOT NULL,
    expira_en       TEXT NOT NULL,
    resuelta_en     TEXT,
    aplicada_via    TEXT CHECK (aplicada_via IS NULL OR aplicada_via IN ('mcp', 'hogar'))
"""


class PropuestaAgenteImportarDesplazamientoMigrationTest(unittest.TestCase):
    """BODY-DESPLAZAMIENTO-ASISTENTE-1-W ruling A: a database whose propuesta_agente predates
    'importar_desplazamiento' gains the widening in one rebuild, keeping its existing rows byte-for-byte,
    and then accepts an 'importar_desplazamiento' row."""

    def setUp(self):
        self.conn = _conn(self)
        db.init(self.conn)
        self.cid = agente_conversacion.crear(self.conn, 1)
        self.conn.execute("PRAGMA foreign_keys = OFF")
        self.conn.execute("DROP TABLE propuesta_agente")
        self.conn.execute(
            f"CREATE TABLE propuesta_agente ({_OLD_PROPUESTA_AGENTE_COLUMNS_SIN_IMPORTAR_DESPLAZAMIENTO})"
        )
        self.conn.execute(
            "INSERT INTO propuesta_agente (person_id, conversacion_id, accion, despues_json, estado, "
            "creada_en, expira_en) VALUES (1, ?, 'proponer_plan', '{}', 'aplicada', "
            "'2026-11-09T00:00:00+00:00', '2026-11-09T00:10:00+00:00')",
            (self.cid,),
        )
        self.conn.execute(
            "INSERT INTO propuesta_agente (person_id, conversacion_id, accion, despues_json, estado, "
            "creada_en, expira_en) VALUES (1, ?, 'registrar_entreno', '{}', 'propuesta', "
            "'2026-11-09T00:00:00+00:00', '2026-11-09T00:10:00+00:00')",
            (self.cid,),
        )
        self.old_ids = [
            r["id"] for r in self.conn.execute(
                "SELECT id FROM propuesta_agente WHERE conversacion_id = ? ORDER BY id", (self.cid,)
            ).fetchall()
        ]
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.commit()

    def test_migration_widens_accion_keeping_the_old_rows(self):
        db.init(self.conn)
        rows = self.conn.execute(
            "SELECT id FROM propuesta_agente WHERE conversacion_id = ? ORDER BY id", (self.cid,)
        ).fetchall()
        self.assertEqual([r["id"] for r in rows], self.old_ids)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM propuesta_agente").fetchone()[0], 2)

        insert_importar = self.conn.execute(
            "INSERT INTO propuesta_agente (person_id, conversacion_id, accion, despues_json, creada_en, "
            "expira_en) VALUES (1, ?, 'importar_desplazamiento', '{}', '2026-11-09T00:00:00+00:00', "
            "'2026-11-09T00:10:00+00:00')", (self.cid,),
        )
        self.conn.commit()
        self.assertEqual(insert_importar.rowcount, 1)

    def test_migration_is_idempotent(self):
        db.init(self.conn)
        db.init(self.conn)
        rows = self.conn.execute(
            "SELECT id FROM propuesta_agente WHERE conversacion_id = ? ORDER BY id", (self.cid,)
        ).fetchall()
        self.assertEqual([r["id"] for r in rows], self.old_ids)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM propuesta_agente").fetchone()[0], 2)


class PropuestaAgenteImportarDesplazamientoFreshDbTest(unittest.TestCase):
    """A fresh database (built with the current _PROPUESTA_AGENTE_COLUMNS) accepts an
    'importar_desplazamiento' row directly, with no rebuild needed."""

    def test_fresh_database_accepts_importar_desplazamiento(self):
        conn = _conn(self)
        db.init(conn)
        cid = agente_conversacion.crear(conn, 1)
        insert_importar = conn.execute(
            "INSERT INTO propuesta_agente (person_id, conversacion_id, accion, despues_json, creada_en, "
            "expira_en) VALUES (1, ?, 'importar_desplazamiento', '{}', '2026-11-09T00:00:00+00:00', "
            "'2026-11-09T00:10:00+00:00')", (cid,),
        )
        conn.commit()
        self.assertEqual(insert_importar.rowcount, 1)


# BODY-HISTORIA-VIDA-2 ruling 3: the fifteenth widening of propuesta_agente.accion (proponer_practica),
# through the SAME reusable rebuild (_rebuild_propuesta_agente_table) -- this is exactly today's
# shape, minus 'proponer_practica', the same "old == current, minus the newest value" convention
# every prior widening test in this file already follows.
_OLD_PROPUESTA_AGENTE_COLUMNS_SIN_PROPONER_PRACTICA = """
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
                         'corregir_entreno', 'importar_desplazamiento')),
    objetivo_id     INTEGER REFERENCES goal(id),
    antes_json      TEXT CHECK (antes_json IS NULL OR json_valid(antes_json)),
    despues_json    TEXT NOT NULL CHECK (json_valid(despues_json)),
    estado          TEXT NOT NULL DEFAULT 'propuesta'
                        CHECK (estado IN ('propuesta', 'aplicada', 'descartada', 'expirada', 'deshecha')),
    creada_en       TEXT NOT NULL,
    expira_en       TEXT NOT NULL,
    resuelta_en     TEXT,
    aplicada_via    TEXT CHECK (aplicada_via IS NULL OR aplicada_via IN ('mcp', 'hogar'))
"""


class PropuestaAgenteProponerPracticaMigrationTest(unittest.TestCase):
    """BODY-HISTORIA-VIDA-2 ruling 3: a database whose propuesta_agente predates 'proponer_practica'
    gains the widening in one rebuild, keeping its existing rows byte-for-byte, and then accepts a
    'proponer_practica' row."""

    def setUp(self):
        self.conn = _conn(self)
        db.init(self.conn)
        self.cid = agente_conversacion.crear(self.conn, 1)
        self.conn.execute("PRAGMA foreign_keys = OFF")
        self.conn.execute("DROP TABLE propuesta_agente")
        self.conn.execute(
            f"CREATE TABLE propuesta_agente ({_OLD_PROPUESTA_AGENTE_COLUMNS_SIN_PROPONER_PRACTICA})"
        )
        self.conn.execute(
            "INSERT INTO propuesta_agente (person_id, conversacion_id, accion, despues_json, estado, "
            "creada_en, expira_en) VALUES (1, ?, 'proponer_plan', '{}', 'aplicada', "
            "'2026-11-09T00:00:00+00:00', '2026-11-09T00:10:00+00:00')",
            (self.cid,),
        )
        self.conn.execute(
            "INSERT INTO propuesta_agente (person_id, conversacion_id, accion, despues_json, estado, "
            "creada_en, expira_en) VALUES (1, ?, 'importar_desplazamiento', '{}', 'propuesta', "
            "'2026-11-09T00:00:00+00:00', '2026-11-09T00:10:00+00:00')",
            (self.cid,),
        )
        self.old_ids = [
            r["id"] for r in self.conn.execute(
                "SELECT id FROM propuesta_agente WHERE conversacion_id = ? ORDER BY id", (self.cid,)
            ).fetchall()
        ]
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.commit()

    def test_migration_widens_accion_keeping_the_old_rows(self):
        db.init(self.conn)
        rows = self.conn.execute(
            "SELECT id FROM propuesta_agente WHERE conversacion_id = ? ORDER BY id", (self.cid,)
        ).fetchall()
        self.assertEqual([r["id"] for r in rows], self.old_ids)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM propuesta_agente").fetchone()[0], 2)

        insert_practica = self.conn.execute(
            "INSERT INTO propuesta_agente (person_id, conversacion_id, accion, despues_json, creada_en, "
            "expira_en) VALUES (1, ?, 'proponer_practica', '{}', '2026-11-09T00:00:00+00:00', "
            "'2026-11-09T00:10:00+00:00')", (self.cid,),
        )
        self.conn.commit()
        self.assertEqual(insert_practica.rowcount, 1)

    def test_migration_is_idempotent(self):
        db.init(self.conn)
        db.init(self.conn)
        rows = self.conn.execute(
            "SELECT id FROM propuesta_agente WHERE conversacion_id = ? ORDER BY id", (self.cid,)
        ).fetchall()
        self.assertEqual([r["id"] for r in rows], self.old_ids)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM propuesta_agente").fetchone()[0], 2)


class PropuestaAgenteProponerPracticaFreshDbTest(unittest.TestCase):
    """A fresh database (built with the current _PROPUESTA_AGENTE_COLUMNS) accepts a
    'proponer_practica' row directly, with no rebuild needed."""

    def test_fresh_database_accepts_proponer_practica(self):
        conn = _conn(self)
        db.init(conn)
        cid = agente_conversacion.crear(conn, 1)
        insert_practica = conn.execute(
            "INSERT INTO propuesta_agente (person_id, conversacion_id, accion, despues_json, creada_en, "
            "expira_en) VALUES (1, ?, 'proponer_practica', '{}', '2026-11-09T00:00:00+00:00', "
            "'2026-11-09T00:10:00+00:00')", (cid,),
        )
        conn.commit()
        self.assertEqual(insert_practica.rowcount, 1)


class HabitPracticaIdMigrationTest(unittest.TestCase):
    """BODY-HISTORIA-VIDA-2 ruling 4: a database whose habit predates practica_id gains it,
    additive and nullable -- keeping the existing row byte-for-byte: an existing habit reads as
    practica_id NULL ("not linked to any practice")."""

    def setUp(self):
        self.conn = _conn(self)
        db.init(self.conn)
        self.conn.execute("PRAGMA foreign_keys = OFF")
        self.conn.execute("DROP TABLE habit")
        self.conn.execute(
            "CREATE TABLE habit (id INTEGER PRIMARY KEY, goal_id INTEGER NOT NULL REFERENCES goal(id), "
            "title TEXT NOT NULL, cadence TEXT NOT NULL CHECK (json_valid(cadence)), "
            "cadence_text_legacy TEXT, assignee_person_id INTEGER REFERENCES person(id), "
            "active INTEGER NOT NULL DEFAULT 1)"
        )
        self.conn.execute(
            "INSERT INTO goal (person_id, hogar_id, area, title, kind, metric_key, direction, "
            "target_value, baseline_value, start_day, status, visibility) VALUES "
            "(1, NULL, 'body', 'Vieja', 'metric', 'resting_hr', 'lower', 55, 60, "
            "'2026-11-09', 'active', 'private')"
        )
        self.goal_id = self.conn.execute("SELECT id FROM goal").fetchone()[0]
        self.conn.execute(
            "INSERT INTO habit (goal_id, title, cadence, active) VALUES (?, 'Caminar', "
            "'{\"per\": \"week\", \"times\": 3}', 1)", (self.goal_id,),
        )
        self.old_id = self.conn.execute("SELECT id FROM habit").fetchone()[0]
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.commit()

    def test_migration_adds_the_column_keeping_the_old_row(self):
        db.init(self.conn)
        row = self.conn.execute("SELECT id, title, practica_id FROM habit").fetchone()
        self.assertEqual(row["id"], self.old_id)
        self.assertEqual(row["title"], "Caminar")
        self.assertIsNone(row["practica_id"])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM habit").fetchone()[0], 1)

    def test_migration_is_idempotent(self):
        db.init(self.conn)
        db.init(self.conn)
        row = self.conn.execute("SELECT id, practica_id FROM habit").fetchone()
        self.assertEqual(row["id"], self.old_id)
        self.assertIsNone(row["practica_id"])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM habit").fetchone()[0], 1)

    def test_migrated_habit_accepts_a_practica_link(self):
        db.init(self.conn)
        self.conn.execute(
            "INSERT INTO practica (person_id, titulo, fuente, regla_json, meta_dias_semana, origen, "
            "creada_en) VALUES (1, 'ZZ', 'actividad', '{\"tipos\": [\"running\"]}', 5, 'persona', "
            "'2026-11-09T00:00:00+00:00')"
        )
        pid = self.conn.execute("SELECT id FROM practica").fetchone()[0]
        self.conn.execute("UPDATE habit SET practica_id = ? WHERE id = ?", (pid, self.old_id))
        self.conn.commit()
        row = self.conn.execute("SELECT practica_id FROM habit WHERE id = ?", (self.old_id,)).fetchone()
        self.assertEqual(row["practica_id"], pid)


class HabitPracticaIdFreshDbTest(unittest.TestCase):
    """A fresh database's habit table already carries practica_id -- no migration needed."""

    def test_fresh_database_has_the_column(self):
        conn = _conn(self)
        db.init(conn)
        cols = {r[1] for r in conn.execute("PRAGMA table_info(habit)")}
        self.assertIn("practica_id", cols)


class ConversacionAgenteHogarMigrationTest(unittest.TestCase):
    """A database whose conversacion_agente predates 'hogar' as an origen value gains the widened
    CHECK in one rebuild, keeping its existing row byte-for-byte."""

    def setUp(self):
        self.conn = _conn(self)
        db.init(self.conn)
        self.conn.execute("PRAGMA foreign_keys = OFF")
        self.conn.execute("DROP TABLE conversacion_agente")
        self.conn.execute(f"CREATE TABLE conversacion_agente ({_OLD_CONVERSACION_AGENTE_COLUMNS_SIN_HOGAR})")
        self.conn.execute(
            "INSERT INTO conversacion_agente (person_id, creada_en, titulo, origen) "
            "VALUES (1, '2026-11-09T00:00:00+00:00', 'Vieja', 'mcp')"
        )
        self.old_id = self.conn.execute("SELECT id FROM conversacion_agente").fetchone()[0]
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.commit()

    def test_migration_widens_origen_keeping_the_old_row(self):
        db.init(self.conn)
        row = self.conn.execute("SELECT id, titulo, origen FROM conversacion_agente").fetchone()
        self.assertEqual(row["id"], self.old_id)
        self.assertEqual(row["titulo"], "Vieja")
        self.assertEqual(row["origen"], "mcp")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM conversacion_agente").fetchone()[0], 1)

        nuevo_id = agente_conversacion.crear(self.conn, 1, origen="hogar")
        self.conn.commit()
        self.assertEqual(agente_conversacion.origen_de(self.conn, nuevo_id), "hogar")

    def test_migration_is_idempotent(self):
        db.init(self.conn)
        db.init(self.conn)
        row = self.conn.execute("SELECT id FROM conversacion_agente").fetchone()
        self.assertEqual(row["id"], self.old_id)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM conversacion_agente").fetchone()[0], 1)


class ComidaMomentoMigrationTest(unittest.TestCase):
    """BODY-HOGAR-ESCRIBE-1-W ruling 3: a database whose comida predates the momento column gains
    it, additive and nullable -- keeping the existing row byte-for-byte."""

    def setUp(self):
        self.conn = _conn(self)
        db.init(self.conn)
        self.conn.execute("PRAGMA foreign_keys = OFF")
        self.conn.execute("DROP TABLE comida")
        self.conn.execute(
            "CREATE TABLE comida (id INTEGER PRIMARY KEY, person_id INTEGER NOT NULL REFERENCES person(id), "
            "day TEXT NOT NULL, ts_local TEXT, descripcion TEXT, created_at TEXT NOT NULL, "
            "updated_at TEXT NOT NULL)"
        )
        self.conn.execute(
            "INSERT INTO comida (person_id, day, descripcion, created_at, updated_at) VALUES "
            "(1, '2026-11-09', 'Vieja', '2026-11-09T00:00:00+00:00', '2026-11-09T00:00:00+00:00')"
        )
        self.old_id = self.conn.execute("SELECT id FROM comida").fetchone()[0]
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.commit()

    def test_migration_adds_momento_keeping_the_old_row(self):
        db.init(self.conn)
        row = self.conn.execute("SELECT id, descripcion, momento FROM comida").fetchone()
        self.assertEqual(row["id"], self.old_id)
        self.assertEqual(row["descripcion"], "Vieja")
        self.assertIsNone(row["momento"])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM comida").fetchone()[0], 1)

    def test_migration_is_idempotent(self):
        db.init(self.conn)
        db.init(self.conn)
        row = self.conn.execute("SELECT id FROM comida").fetchone()
        self.assertEqual(row["id"], self.old_id)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM comida").fetchone()[0], 1)


class MomentoComidaTableMigrationTest(unittest.TestCase):
    """BODY-HOGAR-ESCRIBE-1-W ruling 2: a database that predates momento_comida gains the table,
    empty, with no other table's row count disturbed, and is idempotent."""

    def setUp(self):
        self.conn = _conn(self)
        db.init(self.conn)
        self.conn.execute("DROP TABLE momento_comida")
        self.conn.execute(
            "INSERT INTO ajuste_agente (person_id, updated_at) VALUES (1, '2026-11-09T00:00:00+00:00')"
        )
        self.conn.commit()

    def test_migration_recreates_the_table_empty_without_touching_others(self):
        db.init(self.conn)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM momento_comida").fetchone()[0], 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM ajuste_agente").fetchone()[0], 1)

    def test_migration_is_idempotent(self):
        db.init(self.conn)
        db.init(self.conn)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM momento_comida").fetchone()[0], 0)


class PlanNotaSesionOrigenMigrationTest(unittest.TestCase):
    """BODY-HOGAR-NOTA-SESION-GUARD-1 ruling 1: a database whose plan predates nota_sesion_origen
    gains it, additive and nullable -- keeping the existing row, and its existing note, byte for
    byte: an existing nota_sesion reads as nota_sesion_origen NULL ("written for the person")."""

    def setUp(self):
        self.conn = _conn(self)
        db.init(self.conn)
        self.conn.execute("PRAGMA foreign_keys = OFF")
        self.conn.execute("DROP TABLE plan")
        self.conn.execute(
            "CREATE TABLE plan (id INTEGER PRIMARY KEY, person_id INTEGER NOT NULL REFERENCES person(id), "
            "hogar_id TEXT, goal_id INTEGER REFERENCES goal(id), day TEXT NOT NULL, time TEXT, "
            "title TEXT NOT NULL, booking TEXT, "
            "status TEXT NOT NULL DEFAULT 'proposed' CHECK (status IN "
            "('proposed', 'accepted', 'done', 'skipped')), "
            "ejercicios_json TEXT, nota_sesion TEXT, nota_sesion_en TEXT)"
        )
        self.conn.execute(
            "INSERT INTO plan (person_id, day, title, status, nota_sesion, nota_sesion_en) VALUES "
            "(1, '2026-11-09', 'Vieja', 'proposed', 'Nota previa', '2026-11-09T00:00:00+00:00')"
        )
        self.old_id = self.conn.execute("SELECT id FROM plan").fetchone()[0]
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.commit()

    def test_migration_adds_the_column_keeping_the_old_row_and_its_note(self):
        db.init(self.conn)
        row = self.conn.execute(
            "SELECT id, title, nota_sesion, nota_sesion_en, nota_sesion_origen FROM plan"
        ).fetchone()
        self.assertEqual(row["id"], self.old_id)
        self.assertEqual(row["title"], "Vieja")
        self.assertEqual(row["nota_sesion"], "Nota previa")
        self.assertEqual(row["nota_sesion_en"], "2026-11-09T00:00:00+00:00")
        self.assertIsNone(row["nota_sesion_origen"])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM plan").fetchone()[0], 1)

    def test_migration_is_idempotent(self):
        db.init(self.conn)
        db.init(self.conn)
        row = self.conn.execute("SELECT id, nota_sesion_origen FROM plan").fetchone()
        self.assertEqual(row["id"], self.old_id)
        self.assertIsNone(row["nota_sesion_origen"])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM plan").fetchone()[0], 1)


class EscrituraExternaTableMigrationTest(unittest.TestCase):
    """BODY-HOGAR-REGISTRAR-IDEMPOTENTE-1 ruling 1: a database that predates escritura_externa
    gains the table, empty, with no other table's row count disturbed, and is idempotent."""

    def setUp(self):
        self.conn = _conn(self)
        db.init(self.conn)
        self.conn.execute("DROP TABLE escritura_externa")
        self.conn.execute(
            "INSERT INTO ajuste_agente (person_id, updated_at) VALUES (1, '2026-11-09T00:00:00+00:00')"
        )
        self.conn.commit()

    def test_migration_recreates_the_table_empty_without_touching_others(self):
        db.init(self.conn)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM escritura_externa").fetchone()[0], 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM ajuste_agente").fetchone()[0], 1)

    def test_migration_is_idempotent(self):
        db.init(self.conn)
        db.init(self.conn)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM escritura_externa").fetchone()[0], 0)


class PracticaTableMigrationTest(unittest.TestCase):
    """BODY-HISTORIA-VIDA-1 ruling 1: a database that predates `practica` gains the table (and its
    (person_id) index), empty, with no other table's row count disturbed; a fresh database gets
    the exact same shape (fresh == migrated); and running init() twice is a no-op either way."""

    def setUp(self):
        self.conn = _conn(self)
        db.init(self.conn)
        self.conn.execute("DROP TABLE practica")
        self.conn.execute(
            "INSERT INTO ajuste_agente (person_id, updated_at) VALUES (1, '2026-11-09T00:00:00+00:00')"
        )
        self.conn.commit()

    def test_migration_recreates_the_table_empty_without_touching_others(self):
        db.init(self.conn)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM practica").fetchone()[0], 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM ajuste_agente").fetchone()[0], 1)

    def test_migration_is_idempotent(self):
        db.init(self.conn)
        db.init(self.conn)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM practica").fetchone()[0], 0)

    def test_migrated_database_accepts_a_row_and_keeps_its_index(self):
        db.init(self.conn)
        self.conn.execute(
            "INSERT INTO practica (person_id, titulo, fuente, regla_json, meta_dias_semana, origen, "
            "creada_en) VALUES (1, 'ZZ', 'actividad', '{}', 5, 'persona', '2026-11-09T00:00:00+00:00')"
        )
        self.conn.commit()
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM practica").fetchone()[0], 1)
        idx = self.conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'index' AND name = 'idx_practica_person'"
        ).fetchone()
        self.assertIsNotNone(idx)


class PracticaFreshDbTest(unittest.TestCase):
    """A fresh database already carries `practica` and its index -- no migration needed."""

    def test_fresh_database_has_the_table_and_index(self):
        conn = _conn(self)
        db.init(conn)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM practica").fetchone()[0], 0)
        idx = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'index' AND name = 'idx_practica_person'"
        ).fetchone()
        self.assertIsNotNone(idx)


# BODY-DESPERTAR-REAL-4 ruling 2 (ORCH-CARLOS-DELEGATES-TIER-1-1): the sixteenth widening of
# propuesta_agente.accion (corregir_despertar), through the SAME reusable rebuild -- this is
# exactly today's shape, minus 'corregir_despertar', the same "old == current, minus the newest
# value" convention every prior widening test in this file already follows.
_OLD_PROPUESTA_AGENTE_COLUMNS_SIN_CORREGIR_DESPERTAR = """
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
                         'corregir_entreno', 'importar_desplazamiento', 'proponer_practica')),
    objetivo_id     INTEGER REFERENCES goal(id),
    antes_json      TEXT CHECK (antes_json IS NULL OR json_valid(antes_json)),
    despues_json    TEXT NOT NULL CHECK (json_valid(despues_json)),
    estado          TEXT NOT NULL DEFAULT 'propuesta'
                        CHECK (estado IN ('propuesta', 'aplicada', 'descartada', 'expirada', 'deshecha')),
    creada_en       TEXT NOT NULL,
    expira_en       TEXT NOT NULL,
    resuelta_en     TEXT,
    aplicada_via    TEXT CHECK (aplicada_via IS NULL OR aplicada_via IN ('mcp', 'hogar'))
"""


class PropuestaAgenteCorregirDespertarMigrationTest(unittest.TestCase):
    """BODY-DESPERTAR-REAL-4 ruling 2: a database whose propuesta_agente predates
    'corregir_despertar' gains the widening in one rebuild, keeping its existing rows byte-for-byte,
    and then accepts a 'corregir_despertar' row."""

    def setUp(self):
        self.conn = _conn(self)
        db.init(self.conn)
        self.cid = agente_conversacion.crear(self.conn, 1)
        self.conn.execute("PRAGMA foreign_keys = OFF")
        self.conn.execute("DROP TABLE propuesta_agente")
        self.conn.execute(
            f"CREATE TABLE propuesta_agente ({_OLD_PROPUESTA_AGENTE_COLUMNS_SIN_CORREGIR_DESPERTAR})"
        )
        self.conn.execute(
            "INSERT INTO propuesta_agente (person_id, conversacion_id, accion, despues_json, estado, "
            "creada_en, expira_en) VALUES (1, ?, 'proponer_plan', '{}', 'aplicada', "
            "'2026-11-18T00:00:00+00:00', '2026-11-18T00:10:00+00:00')",
            (self.cid,),
        )
        self.conn.execute(
            "INSERT INTO propuesta_agente (person_id, conversacion_id, accion, despues_json, estado, "
            "creada_en, expira_en) VALUES (1, ?, 'proponer_practica', '{}', 'propuesta', "
            "'2026-11-18T00:00:00+00:00', '2026-11-18T00:10:00+00:00')",
            (self.cid,),
        )
        self.old_ids = [
            r["id"] for r in self.conn.execute(
                "SELECT id FROM propuesta_agente WHERE conversacion_id = ? ORDER BY id", (self.cid,)
            ).fetchall()
        ]
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.commit()

    def test_migration_widens_accion_keeping_the_old_rows(self):
        db.init(self.conn)
        rows = self.conn.execute(
            "SELECT id FROM propuesta_agente WHERE conversacion_id = ? ORDER BY id", (self.cid,)
        ).fetchall()
        self.assertEqual([r["id"] for r in rows], self.old_ids)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM propuesta_agente").fetchone()[0], 2)

        insert_despertar = self.conn.execute(
            "INSERT INTO propuesta_agente (person_id, conversacion_id, accion, despues_json, creada_en, "
            "expira_en) VALUES (1, ?, 'corregir_despertar', '{}', '2026-11-18T00:00:00+00:00', "
            "'2026-11-18T00:10:00+00:00')", (self.cid,),
        )
        self.conn.commit()
        self.assertEqual(insert_despertar.rowcount, 1)

    def test_migration_is_idempotent(self):
        db.init(self.conn)
        db.init(self.conn)
        rows = self.conn.execute(
            "SELECT id FROM propuesta_agente WHERE conversacion_id = ? ORDER BY id", (self.cid,)
        ).fetchall()
        self.assertEqual([r["id"] for r in rows], self.old_ids)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM propuesta_agente").fetchone()[0], 2)


class PropuestaAgenteCorregirDespertarFreshDbTest(unittest.TestCase):
    """A fresh database (built with the current _PROPUESTA_AGENTE_COLUMNS) accepts a
    'corregir_despertar' row directly, with no rebuild needed."""

    def test_fresh_database_accepts_corregir_despertar(self):
        conn = _conn(self)
        db.init(conn)
        cid = agente_conversacion.crear(conn, 1)
        insert_despertar = conn.execute(
            "INSERT INTO propuesta_agente (person_id, conversacion_id, accion, despues_json, creada_en, "
            "expira_en) VALUES (1, ?, 'corregir_despertar', '{}', '2026-11-18T00:00:00+00:00', "
            "'2026-11-18T00:10:00+00:00')", (cid,),
        )
        conn.commit()
        self.assertEqual(insert_despertar.rowcount, 1)


# ORCH-CARLOS-DELEGATES-TIER-1-1 ruling 5: the seventeenth widening of propuesta_agente.accion
# (registrar_dolor), through the SAME reusable rebuild -- today's shape, minus 'registrar_dolor'.
_OLD_PROPUESTA_AGENTE_COLUMNS_SIN_REGISTRAR_DOLOR = """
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
                         'corregir_despertar')),
    objetivo_id     INTEGER REFERENCES goal(id),
    antes_json      TEXT CHECK (antes_json IS NULL OR json_valid(antes_json)),
    despues_json    TEXT NOT NULL CHECK (json_valid(despues_json)),
    estado          TEXT NOT NULL DEFAULT 'propuesta'
                        CHECK (estado IN ('propuesta', 'aplicada', 'descartada', 'expirada', 'deshecha')),
    creada_en       TEXT NOT NULL,
    expira_en       TEXT NOT NULL,
    resuelta_en     TEXT,
    aplicada_via    TEXT CHECK (aplicada_via IS NULL OR aplicada_via IN ('mcp', 'hogar'))
"""


class PropuestaAgenteRegistrarDolorMigrationTest(unittest.TestCase):
    """ORCH-CARLOS-DELEGATES-TIER-1-1 ruling 5: a database whose propuesta_agente predates
    'registrar_dolor' gains the widening in one rebuild, keeping its existing rows byte-for-byte,
    and then accepts a 'registrar_dolor' row."""

    def setUp(self):
        self.conn = _conn(self)
        db.init(self.conn)
        self.cid = agente_conversacion.crear(self.conn, 1)
        self.conn.execute("PRAGMA foreign_keys = OFF")
        self.conn.execute("DROP TABLE propuesta_agente")
        self.conn.execute(
            f"CREATE TABLE propuesta_agente ({_OLD_PROPUESTA_AGENTE_COLUMNS_SIN_REGISTRAR_DOLOR})"
        )
        self.conn.execute(
            "INSERT INTO propuesta_agente (person_id, conversacion_id, accion, despues_json, estado, "
            "creada_en, expira_en) VALUES (1, ?, 'proponer_plan', '{}', 'aplicada', "
            "'2026-11-18T00:00:00+00:00', '2026-11-18T00:10:00+00:00')",
            (self.cid,),
        )
        self.conn.execute(
            "INSERT INTO propuesta_agente (person_id, conversacion_id, accion, despues_json, estado, "
            "creada_en, expira_en) VALUES (1, ?, 'corregir_despertar', '{}', 'propuesta', "
            "'2026-11-18T00:00:00+00:00', '2026-11-18T00:10:00+00:00')",
            (self.cid,),
        )
        self.old_ids = [
            r["id"] for r in self.conn.execute(
                "SELECT id FROM propuesta_agente WHERE conversacion_id = ? ORDER BY id", (self.cid,)
            ).fetchall()
        ]
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.commit()

    def test_migration_widens_accion_keeping_the_old_rows(self):
        db.init(self.conn)
        rows = self.conn.execute(
            "SELECT id FROM propuesta_agente WHERE conversacion_id = ? ORDER BY id", (self.cid,)
        ).fetchall()
        self.assertEqual([r["id"] for r in rows], self.old_ids)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM propuesta_agente").fetchone()[0], 2)

        insert_dolor = self.conn.execute(
            "INSERT INTO propuesta_agente (person_id, conversacion_id, accion, despues_json, creada_en, "
            "expira_en) VALUES (1, ?, 'registrar_dolor', '{}', '2026-11-18T00:00:00+00:00', "
            "'2026-11-18T00:10:00+00:00')", (self.cid,),
        )
        self.conn.commit()
        self.assertEqual(insert_dolor.rowcount, 1)

    def test_migration_is_idempotent(self):
        db.init(self.conn)
        db.init(self.conn)
        rows = self.conn.execute(
            "SELECT id FROM propuesta_agente WHERE conversacion_id = ? ORDER BY id", (self.cid,)
        ).fetchall()
        self.assertEqual([r["id"] for r in rows], self.old_ids)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM propuesta_agente").fetchone()[0], 2)


class PropuestaAgenteRegistrarDolorFreshDbTest(unittest.TestCase):
    """A fresh database (built with the current _PROPUESTA_AGENTE_COLUMNS) accepts a
    'registrar_dolor' row directly, with no rebuild needed."""

    def test_fresh_database_accepts_registrar_dolor(self):
        conn = _conn(self)
        db.init(conn)
        cid = agente_conversacion.crear(conn, 1)
        insert_dolor = conn.execute(
            "INSERT INTO propuesta_agente (person_id, conversacion_id, accion, despues_json, creada_en, "
            "expira_en) VALUES (1, ?, 'registrar_dolor', '{}', '2026-11-18T00:00:00+00:00', "
            "'2026-11-18T00:10:00+00:00')", (cid,),
        )
        conn.commit()
        self.assertEqual(insert_dolor.rowcount, 1)


# BODY-PLAN-FASES-2 ruling 3: the eighteenth widening of propuesta_agente.accion (corregir_fase),
# through the SAME reusable rebuild -- today's shape, minus 'corregir_fase'.
_OLD_PROPUESTA_AGENTE_COLUMNS_SIN_CORREGIR_FASE = """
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
                         'corregir_despertar', 'registrar_dolor')),
    objetivo_id     INTEGER REFERENCES goal(id),
    antes_json      TEXT CHECK (antes_json IS NULL OR json_valid(antes_json)),
    despues_json    TEXT NOT NULL CHECK (json_valid(despues_json)),
    estado          TEXT NOT NULL DEFAULT 'propuesta'
                        CHECK (estado IN ('propuesta', 'aplicada', 'descartada', 'expirada', 'deshecha')),
    creada_en       TEXT NOT NULL,
    expira_en       TEXT NOT NULL,
    resuelta_en     TEXT,
    aplicada_via    TEXT CHECK (aplicada_via IS NULL OR aplicada_via IN ('mcp', 'hogar'))
"""


class PropuestaAgenteCorregirFaseMigrationTest(unittest.TestCase):
    """BODY-PLAN-FASES-2 ruling 3: a database whose propuesta_agente predates 'corregir_fase'
    gains the widening in one rebuild, keeping its existing rows byte-for-byte, and then accepts a
    'corregir_fase' row."""

    def setUp(self):
        self.conn = _conn(self)
        db.init(self.conn)
        self.cid = agente_conversacion.crear(self.conn, 1)
        self.conn.execute("PRAGMA foreign_keys = OFF")
        self.conn.execute("DROP TABLE propuesta_agente")
        self.conn.execute(
            f"CREATE TABLE propuesta_agente ({_OLD_PROPUESTA_AGENTE_COLUMNS_SIN_CORREGIR_FASE})"
        )
        self.conn.execute(
            "INSERT INTO propuesta_agente (person_id, conversacion_id, accion, despues_json, estado, "
            "creada_en, expira_en) VALUES (1, ?, 'proponer_plan', '{}', 'aplicada', "
            "'2026-11-20T00:00:00+00:00', '2026-11-20T00:10:00+00:00')",
            (self.cid,),
        )
        self.conn.execute(
            "INSERT INTO propuesta_agente (person_id, conversacion_id, accion, despues_json, estado, "
            "creada_en, expira_en) VALUES (1, ?, 'registrar_dolor', '{}', 'propuesta', "
            "'2026-11-20T00:00:00+00:00', '2026-11-20T00:10:00+00:00')",
            (self.cid,),
        )
        self.old_ids = [
            r["id"] for r in self.conn.execute(
                "SELECT id FROM propuesta_agente WHERE conversacion_id = ? ORDER BY id", (self.cid,)
            ).fetchall()
        ]
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.commit()

    def test_migration_widens_accion_keeping_the_old_rows(self):
        db.init(self.conn)
        rows = self.conn.execute(
            "SELECT id FROM propuesta_agente WHERE conversacion_id = ? ORDER BY id", (self.cid,)
        ).fetchall()
        self.assertEqual([r["id"] for r in rows], self.old_ids)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM propuesta_agente").fetchone()[0], 2)

        insert_fase = self.conn.execute(
            "INSERT INTO propuesta_agente (person_id, conversacion_id, accion, despues_json, creada_en, "
            "expira_en) VALUES (1, ?, 'corregir_fase', '{}', '2026-11-20T00:00:00+00:00', "
            "'2026-11-20T00:10:00+00:00')", (self.cid,),
        )
        self.conn.commit()
        self.assertEqual(insert_fase.rowcount, 1)

    def test_migration_is_idempotent(self):
        db.init(self.conn)
        db.init(self.conn)
        rows = self.conn.execute(
            "SELECT id FROM propuesta_agente WHERE conversacion_id = ? ORDER BY id", (self.cid,)
        ).fetchall()
        self.assertEqual([r["id"] for r in rows], self.old_ids)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM propuesta_agente").fetchone()[0], 2)


class PropuestaAgenteCorregirFaseFreshDbTest(unittest.TestCase):
    """A fresh database (built with the current _PROPUESTA_AGENTE_COLUMNS) accepts a
    'corregir_fase' row directly, with no rebuild needed."""

    def test_fresh_database_accepts_corregir_fase(self):
        conn = _conn(self)
        db.init(conn)
        cid = agente_conversacion.crear(conn, 1)
        insert_fase = conn.execute(
            "INSERT INTO propuesta_agente (person_id, conversacion_id, accion, despues_json, creada_en, "
            "expira_en) VALUES (1, ?, 'corregir_fase', '{}', '2026-11-20T00:00:00+00:00', "
            "'2026-11-20T00:10:00+00:00')", (cid,),
        )
        conn.commit()
        self.assertEqual(insert_fase.rowcount, 1)


# BODY-MINUTO-ANALISIS-6-ALTITUD (ORCH-CARLOS-DELEGATES-TIER-1-1): the nineteenth widening of
# propuesta_agente.accion (registrar_altitud), through the SAME reusable rebuild -- today's shape,
# minus 'registrar_altitud'.
_OLD_PROPUESTA_AGENTE_COLUMNS_SIN_REGISTRAR_ALTITUD = """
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
                         'corregir_despertar', 'registrar_dolor', 'corregir_fase')),
    objetivo_id     INTEGER REFERENCES goal(id),
    antes_json      TEXT CHECK (antes_json IS NULL OR json_valid(antes_json)),
    despues_json    TEXT NOT NULL CHECK (json_valid(despues_json)),
    estado          TEXT NOT NULL DEFAULT 'propuesta'
                        CHECK (estado IN ('propuesta', 'aplicada', 'descartada', 'expirada', 'deshecha')),
    creada_en       TEXT NOT NULL,
    expira_en       TEXT NOT NULL,
    resuelta_en     TEXT,
    aplicada_via    TEXT CHECK (aplicada_via IS NULL OR aplicada_via IN ('mcp', 'hogar'))
"""


class PropuestaAgenteRegistrarAltitudMigrationTest(unittest.TestCase):
    """BODY-MINUTO-ANALISIS-6-ALTITUD: a database whose propuesta_agente predates
    'registrar_altitud' gains the widening in one rebuild, keeping its existing rows byte-for-byte,
    and then accepts a 'registrar_altitud' row."""

    def setUp(self):
        self.conn = _conn(self)
        db.init(self.conn)
        self.cid = agente_conversacion.crear(self.conn, 1)
        self.conn.execute("PRAGMA foreign_keys = OFF")
        self.conn.execute("DROP TABLE propuesta_agente")
        self.conn.execute(
            f"CREATE TABLE propuesta_agente ({_OLD_PROPUESTA_AGENTE_COLUMNS_SIN_REGISTRAR_ALTITUD})"
        )
        self.conn.execute(
            "INSERT INTO propuesta_agente (person_id, conversacion_id, accion, despues_json, estado, "
            "creada_en, expira_en) VALUES (1, ?, 'proponer_plan', '{}', 'aplicada', "
            "'2026-11-20T00:00:00+00:00', '2026-11-20T00:10:00+00:00')",
            (self.cid,),
        )
        self.conn.execute(
            "INSERT INTO propuesta_agente (person_id, conversacion_id, accion, despues_json, estado, "
            "creada_en, expira_en) VALUES (1, ?, 'corregir_fase', '{}', 'propuesta', "
            "'2026-11-20T00:00:00+00:00', '2026-11-20T00:10:00+00:00')",
            (self.cid,),
        )
        self.old_ids = [
            r["id"] for r in self.conn.execute(
                "SELECT id FROM propuesta_agente WHERE conversacion_id = ? ORDER BY id", (self.cid,)
            ).fetchall()
        ]
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.commit()

    def test_migration_widens_accion_keeping_the_old_rows(self):
        db.init(self.conn)
        rows = self.conn.execute(
            "SELECT id FROM propuesta_agente WHERE conversacion_id = ? ORDER BY id", (self.cid,)
        ).fetchall()
        self.assertEqual([r["id"] for r in rows], self.old_ids)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM propuesta_agente").fetchone()[0], 2)

        insert_altitud = self.conn.execute(
            "INSERT INTO propuesta_agente (person_id, conversacion_id, accion, despues_json, creada_en, "
            "expira_en) VALUES (1, ?, 'registrar_altitud', '{}', '2026-11-20T00:00:00+00:00', "
            "'2026-11-20T00:10:00+00:00')", (self.cid,),
        )
        self.conn.commit()
        self.assertEqual(insert_altitud.rowcount, 1)

    def test_migration_is_idempotent(self):
        db.init(self.conn)
        db.init(self.conn)
        rows = self.conn.execute(
            "SELECT id FROM propuesta_agente WHERE conversacion_id = ? ORDER BY id", (self.cid,)
        ).fetchall()
        self.assertEqual([r["id"] for r in rows], self.old_ids)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM propuesta_agente").fetchone()[0], 2)


class PropuestaAgenteRegistrarAltitudFreshDbTest(unittest.TestCase):
    """A fresh database (built with the current _PROPUESTA_AGENTE_COLUMNS) accepts a
    'registrar_altitud' row directly, with no rebuild needed."""

    def test_fresh_database_accepts_registrar_altitud(self):
        conn = _conn(self)
        db.init(conn)
        cid = agente_conversacion.crear(conn, 1)
        insert_altitud = conn.execute(
            "INSERT INTO propuesta_agente (person_id, conversacion_id, accion, despues_json, creada_en, "
            "expira_en) VALUES (1, ?, 'registrar_altitud', '{}', '2026-11-20T00:00:00+00:00', "
            "'2026-11-20T00:10:00+00:00')", (cid,),
        )
        conn.commit()
        self.assertEqual(insert_altitud.rowcount, 1)


class AltitudEstanciaTableMigrationTest(unittest.TestCase):
    """BODY-MINUTO-ANALISIS-6-ALTITUD ruling 1: a database that predates `altitud_estancia` gains
    the table (and its (person_id) index), empty, with no other table's row count disturbed; a
    fresh database gets the exact same shape (fresh == migrated); and running init() twice is a
    no-op either way."""

    def setUp(self):
        self.conn = _conn(self)
        db.init(self.conn)
        self.conn.execute("DROP TABLE altitud_estancia")
        self.conn.execute(
            "INSERT INTO ajuste_agente (person_id, updated_at) VALUES (1, '2026-11-20T00:00:00+00:00')"
        )
        self.conn.commit()

    def test_migration_recreates_the_table_empty_without_touching_others(self):
        db.init(self.conn)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM altitud_estancia").fetchone()[0], 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM ajuste_agente").fetchone()[0], 1)

    def test_migration_is_idempotent(self):
        db.init(self.conn)
        db.init(self.conn)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM altitud_estancia").fetchone()[0], 0)

    def test_migrated_database_accepts_a_row_and_keeps_its_index(self):
        db.init(self.conn)
        self.conn.execute(
            "INSERT INTO altitud_estancia (person_id, es_casa, start_day, altitud_m, fuente, creado_en) "
            "VALUES (1, 1, '2020-01-01', 2600, 'manual', '2026-11-20T00:00:00+00:00')"
        )
        self.conn.commit()
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM altitud_estancia").fetchone()[0], 1)
        idx = self.conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'index' AND name = 'idx_altitud_estancia_person'"
        ).fetchone()
        self.assertIsNotNone(idx)


class AltitudEstanciaFreshDbTest(unittest.TestCase):
    """A fresh database already carries `altitud_estancia` and its index -- no migration needed."""

    def test_fresh_database_has_the_table_and_index(self):
        conn = _conn(self)
        db.init(conn)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM altitud_estancia").fetchone()[0], 0)
        idx = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'index' AND name = 'idx_altitud_estancia_person'"
        ).fetchone()
        self.assertIsNotNone(idx)


class DespertarCorreccionTableMigrationTest(unittest.TestCase):
    """BODY-DESPERTAR-REAL-4 ruling 1: a database built before despertar_correccion existed gains
    the table on its next init(), additive, keeping every other table's row untouched; a fresh
    database gets the exact same shape; running init() twice is a no-op either way."""

    def setUp(self):
        self.conn = _conn(self)
        db.init(self.conn)
        self.conn.execute("DROP TABLE despertar_correccion")
        self.conn.execute(
            "INSERT INTO sleep_session (person_id, day, start_local, end_local) VALUES "
            "(1, '2026-11-10', '2026-11-09T23:00:00', '2026-11-10T06:00:00')"
        )
        self.conn.commit()

    def test_migration_recreates_the_table_without_touching_others(self):
        db.init(self.conn)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM despertar_correccion").fetchone()[0], 0)
        row = self.conn.execute("SELECT * FROM sleep_session WHERE person_id = 1").fetchone()
        self.assertEqual((row["day"], row["start_local"], row["end_local"]),
                         ("2026-11-10", "2026-11-09T23:00:00", "2026-11-10T06:00:00"))

    def test_migration_is_idempotent(self):
        db.init(self.conn)
        db.init(self.conn)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM despertar_correccion").fetchone()[0], 0)

    def test_migrated_database_accepts_one_row_per_day_and_tipo(self):
        """BODY-DESPERTAR-REAL-6A-R2 ruling 1: a morning holds one sueno AND one levantado row --
        the UNIQUE is now (person_id, day, tipo), not (person_id, day)."""
        db.init(self.conn)
        self.conn.execute(
            "INSERT INTO despertar_correccion (person_id, day, tipo, hora_local, origen, creada_en) "
            "VALUES (1, '2026-11-10', 'levantado', '06:30', 'asistente', '2026-11-10T00:00:00+00:00')"
        )
        self.conn.execute(
            "INSERT INTO despertar_correccion (person_id, day, tipo, hora_local, origen, creada_en) "
            "VALUES (1, '2026-11-10', 'sueno', '06:15', 'persona', '2026-11-10T00:05:00+00:00')"
        )
        self.conn.commit()
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM despertar_correccion").fetchone()[0], 2)
        with self.assertRaises(db.sqlite3.IntegrityError):
            self.conn.execute(
                "INSERT INTO despertar_correccion (person_id, day, tipo, hora_local, origen, creada_en) "
                "VALUES (1, '2026-11-10', 'sueno', '06:20', 'persona', '2026-11-10T00:10:00+00:00')"
            )


class DespertarCorreccionUniqueWideningRebuildTest(unittest.TestCase):
    """BODY-DESPERTAR-REAL-6A-R2 ruling 1 (ORCH-CARLOS-DELEGATES-TIER-1-1): a database at -4's own
    shape (UNIQUE(person_id, day)) rebuilds to UNIQUE(person_id, day, tipo), keeping every row --
    the existing rows are all one-per-day, so the copy is exact."""

    def setUp(self):
        self.conn = _conn(self)
        db.init(self.conn)
        self.conn.execute("DROP TABLE despertar_correccion")
        self.conn.execute(
            "CREATE TABLE despertar_correccion (id INTEGER PRIMARY KEY, "
            "person_id INTEGER NOT NULL REFERENCES person(id), day TEXT NOT NULL, "
            "tipo TEXT NOT NULL CHECK (tipo IN ('sueno', 'levantado')), hora_local TEXT NOT NULL, "
            "modelo_version TEXT, origen TEXT NOT NULL CHECK (origen IN ('persona', 'asistente')), "
            "creada_en TEXT NOT NULL, UNIQUE (person_id, day))"
        )
        self.conn.execute(
            "INSERT INTO despertar_correccion (person_id, day, tipo, hora_local, modelo_version, origen, "
            "creada_en) VALUES (1, '2026-11-10', 'levantado', '06:30', 'despertar-real-v1', 'asistente', "
            "'2026-11-10T00:00:00+00:00')"
        )
        self.conn.execute(
            "INSERT INTO sleep_session (person_id, day, start_local, end_local) VALUES "
            "(1, '2026-11-10', '2026-11-09T23:00:00', '2026-11-10T06:00:00')"
        )
        self.conn.commit()

    def test_rebuild_widens_the_unique_and_keeps_the_row(self):
        antes = dict(self.conn.execute(
            "SELECT * FROM sleep_session WHERE person_id = 1 AND day = '2026-11-10'").fetchone())
        db.init(self.conn)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM despertar_correccion").fetchone()[0], 1)
        fila = dict(self.conn.execute("SELECT * FROM despertar_correccion").fetchone())
        self.assertEqual((fila["person_id"], fila["day"], fila["tipo"], fila["hora_local"],
                           fila["modelo_version"], fila["origen"]),
                          (1, "2026-11-10", "levantado", "06:30", "despertar-real-v1", "asistente"))
        despues = dict(self.conn.execute(
            "SELECT * FROM sleep_session WHERE person_id = 1 AND day = '2026-11-10'").fetchone())
        self.assertEqual(antes, despues, "Garmin's own sleep_session row must stay byte-identical")
        # now accepts the OTHER tipo for the same day, the whole point of the widening.
        self.conn.execute(
            "INSERT INTO despertar_correccion (person_id, day, tipo, hora_local, modelo_version, origen, "
            "creada_en) VALUES (1, '2026-11-10', 'sueno', '06:15', 'despertar-real-v2', 'persona', "
            "'2026-11-10T00:05:00+00:00')"
        )
        self.conn.commit()
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM despertar_correccion").fetchone()[0], 2)

    def test_rebuild_is_idempotent(self):
        db.init(self.conn)
        db.init(self.conn)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM despertar_correccion").fetchone()[0], 1)


class DespertarCorreccionDormidoRebuildTest(unittest.TestCase):
    """BODY-SUENO-INICIO-2 ruling 1, 8: a database at TODAY's own shape (UNIQUE(person_id, day,
    tipo), CHECK tipo IN ('sueno', 'levantado'), no dia_offset) rebuilds on its next init() to add
    'dormido' and dia_offset -- every existing row survives byte-for-byte with dia_offset = 0, the
    table now accepts 'dormido', and a second init() is a no-op."""

    def setUp(self):
        self.conn = _conn(self)
        db.init(self.conn)
        self.conn.execute("DROP TABLE despertar_correccion")
        self.conn.execute(
            "CREATE TABLE despertar_correccion (id INTEGER PRIMARY KEY, "
            "person_id INTEGER NOT NULL REFERENCES person(id), day TEXT NOT NULL, "
            "tipo TEXT NOT NULL CHECK (tipo IN ('sueno', 'levantado')), hora_local TEXT NOT NULL, "
            "modelo_version TEXT, origen TEXT NOT NULL CHECK (origen IN ('persona', 'asistente')), "
            "creada_en TEXT NOT NULL, UNIQUE (person_id, day, tipo))"
        )
        self.conn.execute(
            "INSERT INTO despertar_correccion (person_id, day, tipo, hora_local, modelo_version, origen, "
            "creada_en) VALUES (1, '2026-12-05', 'sueno', '06:15', 'despertar-real-v2', 'persona', "
            "'2026-12-05T00:05:00+00:00')"
        )
        self.conn.execute(
            "INSERT INTO despertar_correccion (person_id, day, tipo, hora_local, modelo_version, origen, "
            "creada_en) VALUES (1, '2026-12-05', 'levantado', '06:30', 'despertar-real-v2', 'asistente', "
            "'2026-12-05T00:00:00+00:00')"
        )
        self.conn.commit()

    def test_rebuild_adds_dormido_and_dia_offset_keeping_rows_byte_for_byte(self):
        db.init(self.conn)
        filas = {r["tipo"]: dict(r) for r in self.conn.execute(
            "SELECT * FROM despertar_correccion WHERE person_id = 1").fetchall()}
        self.assertEqual(set(filas), {"sueno", "levantado"})
        for tipo, (hora, version, origen) in (
            ("sueno", ("06:15", "despertar-real-v2", "persona")),
            ("levantado", ("06:30", "despertar-real-v2", "asistente")),
        ):
            self.assertEqual((filas[tipo]["day"], filas[tipo]["hora_local"], filas[tipo]["modelo_version"],
                               filas[tipo]["origen"], filas[tipo]["dia_offset"]),
                              ("2026-12-05", hora, version, origen, 0))

    def test_rebuilt_table_accepts_dormido(self):
        db.init(self.conn)
        self.conn.execute(
            "INSERT INTO despertar_correccion (person_id, day, tipo, hora_local, dia_offset, modelo_version, "
            "origen, creada_en) VALUES (1, '2026-12-06', 'dormido', '20:30', -1, 'despertar-real-v3', "
            "'asistente', '2026-12-06T00:00:00+00:00')"
        )
        self.conn.commit()
        fila = dict(self.conn.execute(
            "SELECT * FROM despertar_correccion WHERE person_id = 1 AND day = '2026-12-06'").fetchone())
        self.assertEqual((fila["tipo"], fila["hora_local"], fila["dia_offset"]), ("dormido", "20:30", -1))

    def test_dia_offset_other_than_zero_is_refused_for_sueno_or_levantado(self):
        db.init(self.conn)
        with self.assertRaises(db.sqlite3.IntegrityError):
            self.conn.execute(
                "INSERT INTO despertar_correccion (person_id, day, tipo, hora_local, dia_offset, "
                "modelo_version, origen, creada_en) VALUES (1, '2026-12-07', 'sueno', '06:00', -1, "
                "'despertar-real-v3', 'persona', '2026-12-07T00:00:00+00:00')"
            )

    def test_second_init_is_a_no_op(self):
        db.init(self.conn)
        db.init(self.conn)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM despertar_correccion").fetchone()[0], 2)


class DespertarCorreccionFreshDbTest(unittest.TestCase):
    """A fresh database already carries despertar_correccion -- no migration needed."""

    def test_fresh_database_has_the_table(self):
        conn = _conn(self)
        db.init(conn)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM despertar_correccion").fetchone()[0], 0)


class VistaDailyMetricEfectivaMigrationTest(unittest.TestCase):
    """BODY-DESPERTAR-REAL-6B ruling 1: a database that predates `despertar_correccion` AND the
    view it later gains -- the "previous shape" this slice adds to -- migrates to both in one
    db.init() call, in the right order (the view is created last, after despertar_correccion
    exists), keeping Garmin's own rows byte-for-byte. tests/test_sueno_corregido.py's own
    MigracionVistaTest covers the narrower "just the view is missing" case."""

    def setUp(self):
        self.conn = _conn(self)
        db.init(self.conn)
        self.conn.execute("PRAGMA foreign_keys = OFF")
        self.conn.execute("DROP VIEW daily_metric_efectiva")
        self.conn.execute("DROP TABLE despertar_correccion")
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.execute(
            "INSERT INTO sleep_session (person_id, day, start_local, end_local) VALUES "
            "(1, '2026-11-10', '2026-11-09T22:00:00', '2026-11-10T03:41:00')"
        )
        self.conn.execute(
            "INSERT OR REPLACE INTO daily_metric (person_id, day, metric_key, value, source) "
            "VALUES (1, '2026-11-10', 'sleep_minutes', 322, 'garmin')"
        )
        self.conn.commit()
        self.antes_dm = dict(self.conn.execute(
            "SELECT * FROM daily_metric WHERE person_id = 1 AND day = '2026-11-10'").fetchone())
        self.antes_ss = dict(self.conn.execute(
            "SELECT * FROM sleep_session WHERE person_id = 1 AND day = '2026-11-10'").fetchone())

    def test_one_init_gains_both_the_table_and_the_view(self):
        self.assertIsNone(self.conn.execute(
            "SELECT name FROM sqlite_master WHERE name = 'despertar_correccion'").fetchone())
        self.assertIsNone(self.conn.execute(
            "SELECT name FROM sqlite_master WHERE name = 'daily_metric_efectiva'").fetchone())
        db.init(self.conn)
        self.assertIsNotNone(self.conn.execute(
            "SELECT name FROM sqlite_master WHERE name = 'despertar_correccion'").fetchone())
        self.assertIsNotNone(self.conn.execute(
            "SELECT name FROM sqlite_master WHERE name = 'daily_metric_efectiva'").fetchone())
        db.guardar_despertar_correccion(self.conn, 1, "2026-11-10", "sueno", "06:00",
                                         "despertar-real-v2", "persona")
        row = self.conn.execute(
            "SELECT value, corregido FROM daily_metric_efectiva WHERE person_id = 1 AND "
            "day = '2026-11-10' AND metric_key = 'sleep_minutes'"
        ).fetchone()
        self.assertEqual((row["value"], row["corregido"]), (322 + 139, 1))
        despues_dm = dict(self.conn.execute(
            "SELECT * FROM daily_metric WHERE person_id = 1 AND day = '2026-11-10'").fetchone())
        despues_ss = dict(self.conn.execute(
            "SELECT * FROM sleep_session WHERE person_id = 1 AND day = '2026-11-10'").fetchone())
        self.assertEqual(self.antes_dm, despues_dm)
        self.assertEqual(self.antes_ss, despues_ss)


class PeriodKindColumnsMigrationTest(unittest.TestCase):
    """BODY-PLAN-FASES-4 ruling 1: a database whose period_kind predates excluye_del_rango/
    lleva_zona gains both columns, additive, keeping its three existing rows -- and the seed
    upsert (same ON CONFLICT DO UPDATE as sort_order already goes through) sets 'lesion' own
    lleva_zona=1 and adds the new 'molestia' row, byte for byte the same shape db.init() gives a
    fresh database."""

    def setUp(self):
        self.conn = _conn(self)
        db.init(self.conn)
        self.conn.execute("PRAGMA foreign_keys = OFF")
        self.conn.execute("DROP TABLE period_kind")
        self.conn.execute("CREATE TABLE period_kind (key TEXT PRIMARY KEY, sort_order INTEGER NOT NULL)")
        self.conn.executemany(
            "INSERT INTO period_kind (key, sort_order) VALUES (?, ?)",
            [("malestar", 0), ("viaje", 1), ("lesion", 2)],
        )
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.pid = self.conn.execute(
            "INSERT INTO period (person_id, kind, start_day, created_at, updated_at) VALUES "
            "(1, 'lesion', '2026-11-01', '2026-11-01T00:00:00+00:00', '2026-11-01T00:00:00+00:00')"
        ).lastrowid
        self.conn.commit()

    def test_migration_adds_the_columns_keeping_the_old_rows(self):
        db.init(self.conn)
        rows = self.conn.execute(
            "SELECT key, sort_order, excluye_del_rango, lleva_zona FROM period_kind ORDER BY sort_order"
        ).fetchall()
        self.assertEqual(
            [(r["key"], r["sort_order"], r["excluye_del_rango"], r["lleva_zona"]) for r in rows],
            [("malestar", 0, 1, 0), ("viaje", 1, 1, 0), ("lesion", 2, 1, 1), ("molestia", 3, 0, 1)],
        )
        row = self.conn.execute("SELECT id, kind, start_day FROM period WHERE id = ?", (self.pid,)).fetchone()
        self.assertEqual((row["id"], row["kind"], row["start_day"]), (self.pid, "lesion", "2026-11-01"))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM period").fetchone()[0], 1)

    def test_migration_is_idempotent(self):
        db.init(self.conn)
        db.init(self.conn)
        rows = self.conn.execute(
            "SELECT key, excluye_del_rango, lleva_zona FROM period_kind ORDER BY sort_order"
        ).fetchall()
        self.assertEqual(
            [(r["key"], r["excluye_del_rango"], r["lleva_zona"]) for r in rows],
            [("malestar", 1, 0), ("viaje", 1, 0), ("lesion", 1, 1), ("molestia", 0, 1)],
        )

    def test_migrated_database_leaves_lesion_days_marked_but_not_molestia(self):
        db.init(self.conn)
        marcados = db.dias_marcados(self.conn, 1, "2026-10-01", "2026-11-05")
        self.assertIn("2026-11-01", marcados)
        db.actualizar_periodo(self.conn, 1, self.pid, kind="molestia")
        marcados = db.dias_marcados(self.conn, 1, "2026-10-01", "2026-11-05")
        self.assertNotIn("2026-11-01", marcados)


class PeriodKindColumnsFreshDbTest(unittest.TestCase):
    """A fresh database's period_kind already carries both columns, seeded for all four kinds --
    no migration needed."""

    def test_fresh_database_has_the_columns_and_seed(self):
        conn = _conn(self)
        db.init(conn)
        cols = {r[1] for r in conn.execute("PRAGMA table_info(period_kind)")}
        self.assertIn("excluye_del_rango", cols)
        self.assertIn("lleva_zona", cols)
        row = conn.execute("SELECT excluye_del_rango, lleva_zona FROM period_kind WHERE key = 'molestia'").fetchone()
        self.assertEqual((row["excluye_del_rango"], row["lleva_zona"]), (0, 1))


class EntrenoDolorNewTableMigrationTest(unittest.TestCase):
    """BODY-PLAN-FASES-5: a database built before entreno_dolor existed gains the table additively
    -- CREATE TABLE IF NOT EXISTS, no ALTER needed since nothing predates it -- and a second
    init() is a no-op that keeps the first run's own row."""

    def setUp(self):
        self.conn = _conn(self)
        db.init(self.conn)
        self.conn.execute("DROP TABLE entreno_dolor")
        self.conn.commit()

    def test_migration_creates_the_table(self):
        self.assertIsNone(self.conn.execute(
            "SELECT name FROM sqlite_master WHERE name = 'entreno_dolor'").fetchone())
        db.init(self.conn)
        self.assertIsNotNone(self.conn.execute(
            "SELECT name FROM sqlite_master WHERE name = 'entreno_dolor'").fetchone())
        db.registrar_dolor_entreno(self.conn, 1, "2026-11-19", "garmin", "s1", [
            {"ejercicio": "press militar", "zona": "hombro", "dolor_durante": 3, "dolor_despues": 2,
             "movimiento": None},
        ])
        self.assertEqual(len(db.dolor_de_sesion(self.conn, 1, "garmin", "s1")), 1)

    def test_migration_is_idempotent_and_keeps_existing_rows(self):
        db.init(self.conn)
        db.registrar_dolor_entreno(self.conn, 1, "2026-11-19", "garmin", "s1", [
            {"ejercicio": "press militar", "zona": "hombro", "dolor_durante": 3, "dolor_despues": 2,
             "movimiento": None},
        ])
        db.init(self.conn)
        self.assertEqual(len(db.dolor_de_sesion(self.conn, 1, "garmin", "s1")), 1)


class CheckinSesionNewTableMigrationTest(unittest.TestCase):
    """BODY-PARTIDO-2: a database built before set_pregunta/set_pregunta_item/
    set_pregunta_respuesta existed gains the three tables additively -- CREATE TABLE IF NOT
    EXISTS, no ALTER needed since nothing predates them -- and a second init() is a no-op that
    keeps the first run's own rows."""

    def setUp(self):
        self.conn = _conn(self)
        db.init(self.conn)
        self.conn.execute("DROP TABLE set_pregunta_item")
        self.conn.execute("DROP TABLE set_pregunta_respuesta")
        self.conn.execute("DROP TABLE set_pregunta")
        self.conn.commit()

    def test_migration_creates_the_tables(self):
        for name in ("set_pregunta", "set_pregunta_item", "set_pregunta_respuesta"):
            self.assertIsNone(self.conn.execute(
                "SELECT name FROM sqlite_master WHERE name = ?", (name,)).fetchone())
        db.init(self.conn)
        for name in ("set_pregunta", "set_pregunta_item", "set_pregunta_respuesta"):
            self.assertIsNotNone(self.conn.execute(
                "SELECT name FROM sqlite_master WHERE name = ?", (name,)).fetchone())
        db.guardar_set_pregunta(self.conn, 1, "other", "zz-baloncesto", [
            {"clave": "sensacion", "tipo_pregunta": "escala",
             "texto": "checkin_sesion.pregunta.sensacion", "opciones": None},
        ])
        db.registrar_respuestas_sesion(self.conn, 1, "garmin", "s1", {"sensacion": "4"})
        self.assertEqual(len(db.set_de_persona(self.conn, 1, "other", "zz-baloncesto")), 1)
        self.assertEqual(db.respuestas_de_sesion(self.conn, 1, "garmin", "s1"), {"sensacion": "4"})

    def test_migration_is_idempotent_and_keeps_existing_rows(self):
        db.init(self.conn)
        db.guardar_set_pregunta(self.conn, 1, "other", "zz-baloncesto", [
            {"clave": "sensacion", "tipo_pregunta": "escala",
             "texto": "checkin_sesion.pregunta.sensacion", "opciones": None},
        ])
        db.registrar_respuestas_sesion(self.conn, 1, "garmin", "s1", {"sensacion": "4"})
        db.init(self.conn)
        self.assertEqual(len(db.set_de_persona(self.conn, 1, "other", "zz-baloncesto")), 1)
        self.assertEqual(db.respuestas_de_sesion(self.conn, 1, "garmin", "s1"), {"sensacion": "4"})


class DespensaLlaveCompletaReintentarColumnsMigrationTest(unittest.TestCase):
    """BODY-DESPENSA-LECTOR-1: a database whose despensa_llave predates `completa_en` and
    `reintentar_despues_de` gains both, additive and nullable -- keeping the existing row
    byte-for-byte. Invented demo key only, never a real secret."""

    def setUp(self):
        self.conn = _conn(self)
        db.init(self.conn)
        self.conn.execute("PRAGMA foreign_keys = OFF")
        self.conn.execute("DROP TABLE despensa_llave")
        self.conn.execute(
            "CREATE TABLE despensa_llave (person_id INTEGER PRIMARY KEY REFERENCES person(id), "
            "llave_cifrada BLOB NOT NULL, nonce BLOB NOT NULL, guardada_en TEXT NOT NULL, "
            "estado TEXT NOT NULL DEFAULT 'sin_probar' "
            "CHECK (estado IN ('sin_probar', 'conectada', 'rechazada', 'sin_respuesta')), "
            "estado_en TEXT, ultimo_error TEXT)"
        )
        self.conn.execute(
            "INSERT INTO despensa_llave (person_id, llave_cifrada, nonce, guardada_en, estado) VALUES "
            "(1, X'aa', X'bb', '2026-11-09T00:00:00+00:00', 'conectada')"
        )
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.commit()

    def test_migration_adds_both_columns_keeping_the_old_row(self):
        db.init(self.conn)
        row = self.conn.execute(
            "SELECT person_id, estado, completa_en, reintentar_despues_de FROM despensa_llave"
        ).fetchone()
        self.assertEqual(row["person_id"], 1)
        self.assertEqual(row["estado"], "conectada")
        self.assertIsNone(row["completa_en"])
        self.assertIsNone(row["reintentar_despues_de"])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM despensa_llave").fetchone()[0], 1)

    def test_migration_is_idempotent(self):
        db.init(self.conn)
        db.init(self.conn)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM despensa_llave").fetchone()[0], 1)


class DespensaLlaveNewTableMigrationTest(unittest.TestCase):
    """BODY-DESPENSA-LLAVE-1: a database built before despensa_llave existed gains the table
    additively -- CREATE TABLE IF NOT EXISTS, no ALTER needed since nothing predates it -- and a
    second init() is a no-op that keeps the first run's own row. Invented demo key only, never a
    real secret."""

    def setUp(self):
        self.conn = _conn(self)
        db.init(self.conn)
        self.conn.execute("DROP TABLE despensa_llave")
        self.conn.commit()

    def test_migration_creates_the_table(self):
        self.assertIsNone(self.conn.execute(
            "SELECT name FROM sqlite_master WHERE name = 'despensa_llave'").fetchone())
        db.init(self.conn)
        self.assertIsNotNone(self.conn.execute(
            "SELECT name FROM sqlite_master WHERE name = 'despensa_llave'").fetchone())
        with mock.patch.dict(os.environ, {garmin_cuenta.KEY_ENV: "44" * 32}):
            despensa_llave.guardar(self.conn, 1, "llave-de-prueba-migracion")
            self.assertEqual(despensa_llave.leer(self.conn, 1), "llave-de-prueba-migracion")

    def test_migration_is_idempotent_and_keeps_existing_rows(self):
        db.init(self.conn)
        with mock.patch.dict(os.environ, {garmin_cuenta.KEY_ENV: "44" * 32}):
            despensa_llave.guardar(self.conn, 1, "llave-de-prueba-migracion")
            db.init(self.conn)
            self.assertEqual(despensa_llave.leer(self.conn, 1), "llave-de-prueba-migracion")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM despensa_llave").fetchone()[0], 1)


class DespensaLlaveProponerColumnMigrationTest(unittest.TestCase):
    """BODY-DESPENSA-ENVIO-1 ruling 2: a database whose despensa_llave predates `proponer` gains
    it, additive and defaulting to true for the existing row (the schema's own DEFAULT 1).
    Invented demo key only, never a real secret."""

    def setUp(self):
        self.conn = _conn(self)
        db.init(self.conn)
        self.conn.execute("PRAGMA foreign_keys = OFF")
        self.conn.execute("DROP TABLE despensa_llave")
        self.conn.execute(
            "CREATE TABLE despensa_llave (person_id INTEGER PRIMARY KEY REFERENCES person(id), "
            "llave_cifrada BLOB NOT NULL, nonce BLOB NOT NULL, guardada_en TEXT NOT NULL, "
            "estado TEXT NOT NULL DEFAULT 'sin_probar' "
            "CHECK (estado IN ('sin_probar', 'conectada', 'rechazada', 'sin_respuesta')), "
            "estado_en TEXT, ultimo_error TEXT, completa_en TEXT, reintentar_despues_de TEXT)"
        )
        self.conn.execute(
            "INSERT INTO despensa_llave (person_id, llave_cifrada, nonce, guardada_en, estado) VALUES "
            "(1, X'aa', X'bb', '2026-11-09T00:00:00+00:00', 'conectada')"
        )
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.commit()

    def test_migration_adds_the_column_defaulting_true_for_the_old_row(self):
        db.init(self.conn)
        row = self.conn.execute("SELECT person_id, estado, proponer FROM despensa_llave").fetchone()
        self.assertEqual(row["person_id"], 1)
        self.assertEqual(row["estado"], "conectada")
        self.assertEqual(row["proponer"], 1)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM despensa_llave").fetchone()[0], 1)

    def test_migration_is_idempotent(self):
        db.init(self.conn)
        db.init(self.conn)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM despensa_llave").fetchone()[0], 1)


class ComidaDespensaEnvioNewTableMigrationTest(unittest.TestCase):
    """BODY-DESPENSA-ENVIO-1 ruling 1: a database built before comida_despensa_envio existed
    gains the table additively -- CREATE TABLE IF NOT EXISTS, no ALTER needed since nothing
    predates it -- and a second init() is a no-op that keeps the first run's own row."""

    def setUp(self):
        self.conn = _conn(self)
        db.init(self.conn)
        self.conn.execute("DROP TABLE comida_despensa_envio")
        self.conn.commit()

    def test_migration_creates_the_table(self):
        self.assertIsNone(self.conn.execute(
            "SELECT name FROM sqlite_master WHERE name = 'comida_despensa_envio'").fetchone())
        db.init(self.conn)
        self.assertIsNotNone(self.conn.execute(
            "SELECT name FROM sqlite_master WHERE name = 'comida_despensa_envio'").fetchone())
        comida_id = db.crear_comida(
            self.conn, 1, "2026-11-10", [{"metric_key": "kcal", "amount": 100.0, "estimado": True}], "huevos")
        self.conn.execute(
            "INSERT INTO comida_despensa_envio (comida_id, revision, origen_id, origen, estado, "
            "lineas_json, comida_txt, momento, creada_en) VALUES (?, 1, 'body-a', 'comida', "
            "'pendiente', '[]', 'huevos', '2026-11-10T08:00:00+00:00', '2026-11-10T08:00:00+00:00')",
            (comida_id,))
        self.conn.commit()
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) FROM comida_despensa_envio").fetchone()[0], 1)

    def test_migration_is_idempotent_and_keeps_existing_rows(self):
        db.init(self.conn)
        comida_id = db.crear_comida(
            self.conn, 1, "2026-11-10", [{"metric_key": "kcal", "amount": 100.0, "estimado": True}], "huevos")
        self.conn.execute(
            "INSERT INTO comida_despensa_envio (comida_id, revision, origen_id, origen, estado, "
            "lineas_json, comida_txt, momento, creada_en) VALUES (?, 1, 'body-a', 'comida', "
            "'pendiente', '[]', 'huevos', '2026-11-10T08:00:00+00:00', '2026-11-10T08:00:00+00:00')",
            (comida_id,))
        self.conn.commit()
        db.init(self.conn)
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) FROM comida_despensa_envio").fetchone()[0], 1)


class DunaProductosColumnMigrationTest(unittest.TestCase):
    """ORCH-CARLOS-DELEGATES-TIER-1-1 ruling 1: a database built before this slice (db.SCHEMA's own
    CREATE TABLE person never defines duna_productos -- it is only ever added by _migrate, the same
    convention cuenta_sub/batch_id/trabaja_turnos already use) gains the column, keeping every row."""

    def test_migration_adds_the_column_keeping_existing_rows(self):
        conn = _conn(self)
        conn.executescript(db.SCHEMA)
        conn.execute("INSERT INTO person (id, display_name) VALUES (1, 'Me')")
        conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'Other')")
        conn.commit()
        before = [dict(r) for r in conn.execute("SELECT id, display_name FROM person ORDER BY id")]

        db.init(conn)

        cols = {r[1] for r in conn.execute("PRAGMA table_info(person)")}
        self.assertIn("duna_productos", cols)
        after = conn.execute("SELECT id, display_name, duna_productos FROM person ORDER BY id").fetchall()
        self.assertEqual(len(after), len(before))
        for b, a in zip(before, after):
            self.assertEqual((b["id"], b["display_name"]), (a["id"], a["display_name"]))
            self.assertIsNone(a["duna_productos"])

    def test_migration_is_idempotent(self):
        conn = _conn(self)
        conn.executescript(db.SCHEMA)
        conn.execute("INSERT INTO person (id, display_name) VALUES (1, 'Me')")
        conn.commit()
        db.init(conn)
        db.init(conn)  # must not raise
        row = conn.execute("SELECT duna_productos FROM person WHERE id = 1").fetchone()
        self.assertIsNone(row["duna_productos"])


class DunaProductosColumnFreshDbTest(unittest.TestCase):
    def test_fresh_database_has_the_column(self):
        conn = _conn(self)
        db.init(conn)
        cols = {r[1] for r in conn.execute("PRAGMA table_info(person)")}
        self.assertIn("duna_productos", cols)
        row = conn.execute("SELECT duna_productos FROM person WHERE id = 1").fetchone()
        self.assertIsNone(row["duna_productos"])


class DespensaTumbaTableMigrationTest(unittest.TestCase):
    """BODY-DESPENSA-TUMBA-1: a database that predates `despensa_tumba` gains the table (and its
    (person_id, estado) index), empty, with no other table's row count disturbed; a fresh database
    gets the exact same shape; and running init() twice is a no-op either way. The more rigorous
    reproduction against 49c015d's own verbatim schema (no despensa_tumba at all) lives in
    tests/test_despensa_tumba.py; this one follows the project's own fresh-table migration pattern
    (e.g. PracticaTableMigrationTest above)."""

    def setUp(self):
        self.conn = _conn(self)
        db.init(self.conn)
        self.conn.execute("DROP TABLE despensa_tumba")
        self.conn.execute(
            "INSERT INTO ajuste_agente (person_id, updated_at) VALUES (1, '2026-11-09T00:00:00+00:00')"
        )
        self.conn.commit()

    def test_migration_recreates_the_table_empty_without_touching_others(self):
        db.init(self.conn)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM despensa_tumba").fetchone()[0], 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM ajuste_agente").fetchone()[0], 1)

    def test_migration_is_idempotent(self):
        db.init(self.conn)
        db.init(self.conn)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM despensa_tumba").fetchone()[0], 0)

    def test_migrated_database_accepts_a_row_and_keeps_its_index(self):
        db.init(self.conn)
        self.conn.execute(
            "INSERT INTO despensa_tumba (person_id, origen_id, dia, creada_en) VALUES "
            "(1, 'body-zz', '2026-11-09', '2026-11-09T00:00:00+00:00')"
        )
        self.conn.commit()
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM despensa_tumba").fetchone()[0], 1)
        idx = self.conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'index' AND name = 'idx_despensa_tumba_person_estado'"
        ).fetchone()
        self.assertIsNotNone(idx)


class DespensaTumbaFreshDbTest(unittest.TestCase):
    """A fresh database already carries `despensa_tumba` and its index -- no migration needed."""

    def test_fresh_database_has_the_table_and_index(self):
        conn = _conn(self)
        db.init(conn)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM despensa_tumba").fetchone()[0], 0)
        idx = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'index' AND name = 'idx_despensa_tumba_person_estado'"
        ).fetchone()
        self.assertIsNotNone(idx)


class ActivityEstadoSesionPlanIdMigrationTest(unittest.TestCase):
    """BODY-ENTRENO-EN-VIVO-1 ruling 1: a database whose activity predates estado_sesion/plan_id
    gains both, additive -- every existing row (every row before this slice, always a finished
    session) reads as estado_sesion='completa', plan_id NULL, keeping the row byte-for-byte. The
    partial unique index (one `en_curso` row per person) is live on the migrated table too."""

    def setUp(self):
        self.conn = _conn(self)
        db.init(self.conn)
        self.conn.execute("PRAGMA foreign_keys = OFF")
        self.conn.execute("DROP TABLE activity")
        self.conn.execute(
            "CREATE TABLE activity (person_id INTEGER NOT NULL REFERENCES person(id), "
            "source_id TEXT NOT NULL, day TEXT NOT NULL, start_local TEXT, type TEXT, name TEXT, "
            "duration_s REAL, distance_m REAL, avg_hr REAL, max_hr REAL, calories REAL, "
            "source TEXT NOT NULL DEFAULT 'garmin', vinculo_manual TEXT, "
            "vinculo_separado INTEGER NOT NULL DEFAULT 0 CHECK (vinculo_separado IN (0, 1)), "
            "PRIMARY KEY (person_id, source, source_id))"
        )
        self.conn.execute(
            "INSERT INTO activity (person_id, source_id, day, start_local, type, name, duration_s, "
            "distance_m, avg_hr, max_hr, calories, source) VALUES (1, 'g1', '2026-11-09', "
            "'2026-11-09T07:00:00', 'strength_training', 'Vieja', 1800, NULL, 120, 150, 300, 'garmin')"
        )
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.commit()

    def test_migration_adds_both_columns_keeping_the_old_row_completa(self):
        db.init(self.conn)
        row = self.conn.execute(
            "SELECT source_id, estado_sesion, plan_id FROM activity WHERE source_id = 'g1'"
        ).fetchone()
        self.assertEqual(row["estado_sesion"], "completa")
        self.assertIsNone(row["plan_id"])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM activity").fetchone()[0], 1)

    def test_migration_is_idempotent(self):
        db.init(self.conn)
        db.init(self.conn)
        row = self.conn.execute("SELECT estado_sesion, plan_id FROM activity WHERE source_id = 'g1'").fetchone()
        self.assertEqual(row["estado_sesion"], "completa")
        self.assertIsNone(row["plan_id"])

    def test_migrated_database_refuses_a_second_en_curso_row(self):
        db.init(self.conn)
        self.conn.execute(
            "INSERT INTO activity (person_id, source_id, day, start_local, type, name, source, "
            "estado_sesion) VALUES (1, 'manual-y1', '2026-11-10', '2026-11-10T07:00:00', "
            "'strength_training', 'Y1', 'manual', 'en_curso')"
        )
        self.conn.commit()
        with self.assertRaises(db.sqlite3.IntegrityError):
            self.conn.execute(
                "INSERT INTO activity (person_id, source_id, day, start_local, type, name, source, "
                "estado_sesion) VALUES (1, 'manual-y2', '2026-11-10', '2026-11-10T07:10:00', "
                "'strength_training', 'Y2', 'manual', 'en_curso')"
            )


class ActivityEstadoSesionPlanIdFreshDbTest(unittest.TestCase):
    def test_fresh_database_has_both_columns_and_the_index(self):
        conn = _conn(self)
        db.init(conn)
        cols = {r[1] for r in conn.execute("PRAGMA table_info(activity)")}
        self.assertIn("estado_sesion", cols)
        self.assertIn("plan_id", cols)
        idx = {r[1] for r in conn.execute("PRAGMA index_list(activity)")}
        self.assertIn("idx_activity_en_curso_unica", idx)


if __name__ == "__main__":
    unittest.main()
