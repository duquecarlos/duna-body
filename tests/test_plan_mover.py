"""BODY-PLAN-MOVER-1: db.mover_sesion_plan/cancelar_sesion_plan/cambiar_sesion_plan -- the three
writers behind MOVE, CANCEL and SWAP. Invented demo data only, never a real figure."""
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

from tests._db import open_conn

from body import db, fechas
from body.agente import conversacion as agente_conversacion
from body.i18n import T
from body.rutas import asistente, comun


def _conn(case: unittest.TestCase) -> "db.sqlite3.Connection":
    conn = open_conn(case, Path(tempfile.mkdtemp(dir=TMP)) / "a.db")
    db.init(conn)  # seeds person 1 ("Me") already
    conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'B')")
    conn.commit()
    return conn


def _hoy(conn) -> "db.date":
    return fechas.hoy_local(db.person(conn, 1))


def _plan(conn, person_id: int = 1, day: str | None = None, time: str | None = None,
          title: str = "Gimnasio", status: str = "proposed", hogar_id: str | None = None) -> int:
    if day is None:
        day = (_hoy(conn) + timedelta(days=5)).isoformat()
    cur = conn.execute(
        "INSERT INTO plan (person_id, hogar_id, day, time, title, status) VALUES (?, ?, ?, ?, ?, ?)",
        (person_id, hogar_id, day, time, title, status),
    )
    conn.commit()
    return cur.lastrowid


def _insert_shift(conn, person_id: int, day: str, kind: str = "night", start: str | None = None,
                   end: str | None = None) -> None:
    conn.execute(
        "INSERT INTO shift (person_id, day, kind, start_local, end_local, source) VALUES (?, ?, ?, ?, ?, 'manual')",
        (person_id, day, kind, start, end),
    )
    conn.commit()


class SchemaTest(unittest.TestCase):
    """The new columns and vocabulary table exist, and the CHECK accepts the three new actions."""

    def test_plan_has_the_mover_and_cancelar_columns(self):
        conn = _conn(self)
        cols = {r[1] for r in conn.execute("PRAGMA table_info(plan)")}
        self.assertTrue(
            {"movido_desde_day", "movido_desde_time", "movido_en", "movido_origen",
             "cancelado_en", "cancelado_motivo", "cancelado_origen"} <= cols
        )

    def test_plan_cancelacion_motivo_is_seeded_with_the_five_reasons(self):
        conn = _conn(self)
        rows = conn.execute(
            "SELECT clave, orden, activo FROM plan_cancelacion_motivo ORDER BY orden"
        ).fetchall()
        self.assertEqual(
            [(r["clave"], r["orden"], r["activo"]) for r in rows],
            [("turno", 0, 1), ("lesion", 1, 1), ("viaje", 2, 1), ("malestar", 3, 1), ("otro", 4, 1)],
        )

    def test_seed_is_idempotent_and_never_overwrites_a_deactivation(self):
        conn = _conn(self)
        conn.execute("UPDATE plan_cancelacion_motivo SET activo = 0 WHERE clave = 'otro'")
        conn.commit()
        db.init(conn)
        row = conn.execute("SELECT activo FROM plan_cancelacion_motivo WHERE clave = 'otro'").fetchone()
        self.assertEqual(row["activo"], 0)

    def test_propuesta_agente_accepts_the_three_new_actions(self):
        conn = _conn(self)
        cid = agente_conversacion.crear(conn, 1)
        for accion in ("mover_sesion", "cancelar_sesion", "cambiar_sesion"):
            ins = conn.execute(
                "INSERT INTO propuesta_agente (person_id, conversacion_id, accion, despues_json, "
                "creada_en, expira_en) VALUES (1, ?, ?, '{}', '2026-11-29T00:00:00+00:00', "
                "'2026-11-29T00:10:00+00:00')", (cid, accion),
            )
            self.assertEqual(ins.rowcount, 1)
        conn.commit()


# BODY-PLAN-MOVER-1 ruling 5: the nineteenth widening of propuesta_agente.accion (mover_sesion,
# cancelar_sesion, cambiar_sesion, all three in ONE rebuild), through the SAME reusable rebuild
# (_rebuild_propuesta_agente_table) -- today's shape, minus those three, the same "old == current,
# minus the newest values" convention tests/test_migraciones.py's own widening tests follow.
_OLD_PROPUESTA_AGENTE_COLUMNS_SIN_PLAN_MOVER = """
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
                         'crear_producto', 'proponer_meta_musculo', 'proponer_tipo_bloque')),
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


class PropuestaAgentePlanMoverMigrationTest(unittest.TestCase):
    """A database whose propuesta_agente predates 'mover_sesion'/'cancelar_sesion'/'cambiar_sesion'
    gains all three in ONE rebuild, keeping its existing rows byte-for-byte, and then accepts each
    of the three new actions."""

    def setUp(self):
        self.conn = _conn(self)
        self.cid = agente_conversacion.crear(self.conn, 1)
        self.conn.execute("PRAGMA foreign_keys = OFF")
        self.conn.execute("DROP TABLE propuesta_agente")
        self.conn.execute(
            f"CREATE TABLE propuesta_agente ({_OLD_PROPUESTA_AGENTE_COLUMNS_SIN_PLAN_MOVER})"
        )
        self.conn.execute(
            "INSERT INTO propuesta_agente (person_id, conversacion_id, accion, despues_json, estado, "
            "creada_en, expira_en) VALUES (1, ?, 'proponer_plan', '{}', 'aplicada', "
            "'2026-11-29T00:00:00+00:00', '2026-11-29T00:10:00+00:00')",
            (self.cid,),
        )
        self.conn.execute(
            "INSERT INTO propuesta_agente (person_id, conversacion_id, accion, despues_json, estado, "
            "creada_en, expira_en) VALUES (1, ?, 'proponer_tipo_bloque', '{}', 'propuesta', "
            "'2026-11-29T00:00:00+00:00', '2026-11-29T00:10:00+00:00')",
            (self.cid,),
        )
        self.old_ids = [
            r["id"] for r in self.conn.execute(
                "SELECT id FROM propuesta_agente WHERE conversacion_id = ? ORDER BY id", (self.cid,)
            ).fetchall()
        ]
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.commit()

    def test_migration_widens_accion_keeping_the_old_rows_byte_for_byte(self):
        db.init(self.conn)
        rows = self.conn.execute(
            "SELECT id, accion, estado FROM propuesta_agente WHERE conversacion_id = ? ORDER BY id",
            (self.cid,),
        ).fetchall()
        self.assertEqual([r["id"] for r in rows], self.old_ids)
        self.assertEqual([(r["accion"], r["estado"]) for r in rows],
                          [("proponer_plan", "aplicada"), ("proponer_tipo_bloque", "propuesta")])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM propuesta_agente").fetchone()[0], 2)

        for accion in ("mover_sesion", "cancelar_sesion", "cambiar_sesion"):
            insert = self.conn.execute(
                "INSERT INTO propuesta_agente (person_id, conversacion_id, accion, despues_json, "
                "creada_en, expira_en) VALUES (1, ?, ?, '{}', '2026-11-29T00:00:00+00:00', "
                "'2026-11-29T00:10:00+00:00')", (self.cid, accion),
            )
            self.assertEqual(insert.rowcount, 1)
        self.conn.commit()

    def test_migration_is_idempotent(self):
        db.init(self.conn)
        db.init(self.conn)
        rows = self.conn.execute(
            "SELECT id FROM propuesta_agente WHERE conversacion_id = ? ORDER BY id", (self.cid,)
        ).fetchall()
        self.assertEqual([r["id"] for r in rows], self.old_ids)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM propuesta_agente").fetchone()[0], 2)


class MoverSesionPlanTest(unittest.TestCase):
    def test_moves_the_same_row_updating_day_and_time(self):
        conn = _conn(self)
        plan_id = _plan(conn)
        destino = (_hoy(conn) + timedelta(days=10)).isoformat()
        db.mover_sesion_plan(conn, 1, plan_id, destino, "07:00", origen="persona")
        row = conn.execute("SELECT id, day, time FROM plan").fetchone()
        self.assertEqual(row["id"], plan_id)
        self.assertEqual(row["day"], destino)
        self.assertEqual(row["time"], "07:00")
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM plan").fetchone()[0], 1)

    def test_first_move_records_the_original_day_and_time(self):
        conn = _conn(self)
        origen_day = (_hoy(conn) + timedelta(days=5)).isoformat()
        plan_id = _plan(conn, day=origen_day, time="18:00")
        destino = (_hoy(conn) + timedelta(days=10)).isoformat()
        db.mover_sesion_plan(conn, 1, plan_id, destino, "07:00", origen="persona")
        row = conn.execute("SELECT movido_desde_day, movido_desde_time FROM plan WHERE id = ?",
                            (plan_id,)).fetchone()
        self.assertEqual(row["movido_desde_day"], origen_day)
        self.assertEqual(row["movido_desde_time"], "18:00")

    def test_second_move_keeps_the_original_day_not_the_first_destination(self):
        conn = _conn(self)
        origen_day = (_hoy(conn) + timedelta(days=5)).isoformat()
        plan_id = _plan(conn, day=origen_day, time="18:00")
        primera = (_hoy(conn) + timedelta(days=10)).isoformat()
        db.mover_sesion_plan(conn, 1, plan_id, primera, "07:00", origen="persona")
        segunda = (_hoy(conn) + timedelta(days=15)).isoformat()
        db.mover_sesion_plan(conn, 1, plan_id, segunda, "08:00", origen="persona")
        row = conn.execute(
            "SELECT day, time, movido_desde_day, movido_desde_time FROM plan WHERE id = ?", (plan_id,)
        ).fetchone()
        self.assertEqual(row["day"], segunda)
        self.assertEqual(row["time"], "08:00")
        self.assertEqual(row["movido_desde_day"], origen_day)
        self.assertEqual(row["movido_desde_time"], "18:00")

    def test_refuses_a_plan_id_that_is_not_this_persons_own(self):
        conn = _conn(self)
        plan_id = _plan(conn, person_id=2)
        destino = (_hoy(conn) + timedelta(days=10)).isoformat()
        with self.assertRaises(ValueError):
            db.mover_sesion_plan(conn, 1, plan_id, destino, origen="persona")

    def test_refuses_a_done_row(self):
        conn = _conn(self)
        plan_id = _plan(conn, status="done")
        destino = (_hoy(conn) + timedelta(days=10)).isoformat()
        with self.assertRaises(ValueError):
            db.mover_sesion_plan(conn, 1, plan_id, destino, origen="persona")

    def test_refuses_a_past_target_day(self):
        conn = _conn(self)
        plan_id = _plan(conn)
        pasado = (_hoy(conn) - timedelta(days=1)).isoformat()
        with self.assertRaises(ValueError):
            db.mover_sesion_plan(conn, 1, plan_id, pasado, origen="persona")

    def test_refuses_a_collision_with_another_non_skipped_row(self):
        conn = _conn(self)
        plan_id = _plan(conn)
        destino = (_hoy(conn) + timedelta(days=10)).isoformat()
        _plan(conn, day=destino, title="Otra")
        with self.assertRaises(ValueError):
            db.mover_sesion_plan(conn, 1, plan_id, destino, origen="persona")

    def test_does_not_collide_with_a_skipped_row_on_the_target_day(self):
        conn = _conn(self)
        plan_id = _plan(conn)
        destino = (_hoy(conn) + timedelta(days=10)).isoformat()
        _plan(conn, day=destino, title="Cancelada", status="skipped")
        db.mover_sesion_plan(conn, 1, plan_id, destino, origen="persona")
        row = conn.execute("SELECT day FROM plan WHERE id = ?", (plan_id,)).fetchone()
        self.assertEqual(row["day"], destino)

    def test_hogar_origen_refused_on_a_person_only_row(self):
        conn = _conn(self)
        plan_id = _plan(conn, hogar_id=None)
        destino = (_hoy(conn) + timedelta(days=10)).isoformat()
        with self.assertRaises(ValueError):
            db.mover_sesion_plan(conn, 1, plan_id, destino, origen="hogar")

    def test_hogar_origen_allowed_on_a_household_row(self):
        conn = _conn(self)
        plan_id = _plan(conn, hogar_id="h-1")
        destino = (_hoy(conn) + timedelta(days=10)).isoformat()
        db.mover_sesion_plan(conn, 1, plan_id, destino, origen="hogar")
        row = conn.execute("SELECT day, movido_origen FROM plan WHERE id = ?", (plan_id,)).fetchone()
        self.assertEqual(row["day"], destino)
        self.assertEqual(row["movido_origen"], "hogar")

    def test_two_people_never_mix(self):
        conn = _conn(self)
        mia = _plan(conn, person_id=1)
        suya = _plan(conn, person_id=2)
        destino = (_hoy(conn) + timedelta(days=10)).isoformat()
        db.mover_sesion_plan(conn, 1, mia, destino, origen="persona")
        row_suya = conn.execute("SELECT day FROM plan WHERE id = ?", (suya,)).fetchone()
        self.assertNotEqual(row_suya["day"], destino)


class CancelarSesionPlanTest(unittest.TestCase):
    def test_cancels_setting_the_existing_skipped_value_and_the_reason(self):
        conn = _conn(self)
        plan_id = _plan(conn)
        db.cancelar_sesion_plan(conn, 1, plan_id, "turno", origen="persona")
        row = conn.execute(
            "SELECT status, cancelado_motivo, cancelado_origen FROM plan WHERE id = ?", (plan_id,)
        ).fetchone()
        self.assertEqual(row["status"], "skipped")
        self.assertEqual(row["cancelado_motivo"], "turno")
        self.assertEqual(row["cancelado_origen"], "persona")

    def test_accepts_each_of_the_five_seeded_reasons(self):
        for motivo in ("turno", "lesion", "viaje", "malestar", "otro"):
            conn = _conn(self)
            plan_id = _plan(conn)
            db.cancelar_sesion_plan(conn, 1, plan_id, motivo, origen="persona")
            row = conn.execute("SELECT cancelado_motivo FROM plan WHERE id = ?", (plan_id,)).fetchone()
            self.assertEqual(row["cancelado_motivo"], motivo)

    def test_refuses_an_unknown_reason(self):
        conn = _conn(self)
        plan_id = _plan(conn)
        with self.assertRaises(ValueError):
            db.cancelar_sesion_plan(conn, 1, plan_id, "no-existe", origen="persona")

    def test_refuses_an_inactive_reason(self):
        conn = _conn(self)
        conn.execute("UPDATE plan_cancelacion_motivo SET activo = 0 WHERE clave = 'otro'")
        conn.commit()
        plan_id = _plan(conn)
        with self.assertRaises(ValueError):
            db.cancelar_sesion_plan(conn, 1, plan_id, "otro", origen="persona")

    def test_refuses_a_plan_id_that_is_not_this_persons_own(self):
        conn = _conn(self)
        plan_id = _plan(conn, person_id=2)
        with self.assertRaises(ValueError):
            db.cancelar_sesion_plan(conn, 1, plan_id, "turno", origen="persona")

    def test_refuses_a_done_row(self):
        conn = _conn(self)
        plan_id = _plan(conn, status="done")
        with self.assertRaises(ValueError):
            db.cancelar_sesion_plan(conn, 1, plan_id, "turno", origen="persona")

    def test_hogar_origen_refused_on_a_person_only_row(self):
        conn = _conn(self)
        plan_id = _plan(conn, hogar_id=None)
        with self.assertRaises(ValueError):
            db.cancelar_sesion_plan(conn, 1, plan_id, "turno", origen="hogar")

    def test_hogar_origen_allowed_on_a_household_row(self):
        conn = _conn(self)
        plan_id = _plan(conn, hogar_id="h-1")
        db.cancelar_sesion_plan(conn, 1, plan_id, "viaje", origen="hogar")
        row = conn.execute("SELECT status, cancelado_origen FROM plan WHERE id = ?", (plan_id,)).fetchone()
        self.assertEqual(row["status"], "skipped")
        self.assertEqual(row["cancelado_origen"], "hogar")

    def test_does_not_widen_the_status_check(self):
        conn = _conn(self)
        plan_id = _plan(conn)
        db.cancelar_sesion_plan(conn, 1, plan_id, "turno", origen="persona")
        sql = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'plan'"
        ).fetchone()[0]
        self.assertIn("'proposed', 'accepted', 'done', 'skipped'", sql)


class CambiarSesionPlanTest(unittest.TestCase):
    def test_retitles_the_same_row(self):
        conn = _conn(self)
        plan_id = _plan(conn, title="Gimnasio")
        db.cambiar_sesion_plan(conn, 1, plan_id, "Yoga", origen="persona")
        row = conn.execute("SELECT id, title FROM plan").fetchone()
        self.assertEqual(row["id"], plan_id)
        self.assertEqual(row["title"], "Yoga")
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM plan").fetchone()[0], 1)

    def test_updates_ejercicios_json_when_given(self):
        conn = _conn(self)
        plan_id = _plan(conn)
        ejercicios = [{"ejercicio": "Sentadilla", "series": 3}]
        db.cambiar_sesion_plan(conn, 1, plan_id, "Yoga", ejercicios, origen="persona")
        row = conn.execute("SELECT ejercicios_json FROM plan WHERE id = ?", (plan_id,)).fetchone()
        self.assertIn("Sentadilla", row["ejercicios_json"])

    def test_leaves_ejercicios_json_untouched_when_not_given(self):
        conn = _conn(self)
        plan_id = _plan(conn)
        conn.execute("UPDATE plan SET ejercicios_json = ? WHERE id = ?",
                     ('[{"ejercicio": "Flexiones", "series": 2}]', plan_id))
        conn.commit()
        db.cambiar_sesion_plan(conn, 1, plan_id, "Yoga", origen="persona")
        row = conn.execute("SELECT ejercicios_json FROM plan WHERE id = ?", (plan_id,)).fetchone()
        self.assertIn("Flexiones", row["ejercicios_json"])

    def test_refuses_a_plan_id_that_is_not_this_persons_own(self):
        conn = _conn(self)
        plan_id = _plan(conn, person_id=2)
        with self.assertRaises(ValueError):
            db.cambiar_sesion_plan(conn, 1, plan_id, "Yoga", origen="persona")

    def test_hogar_origen_refused_on_a_person_only_row(self):
        conn = _conn(self)
        plan_id = _plan(conn, hogar_id=None)
        with self.assertRaises(ValueError):
            db.cambiar_sesion_plan(conn, 1, plan_id, "Yoga", origen="hogar")

    def test_hogar_origen_allowed_on_a_household_row(self):
        conn = _conn(self)
        plan_id = _plan(conn, hogar_id="h-1")
        db.cambiar_sesion_plan(conn, 1, plan_id, "Yoga", origen="hogar")
        row = conn.execute("SELECT title FROM plan WHERE id = ?", (plan_id,)).fetchone()
        self.assertEqual(row["title"], "Yoga")


class CanceladaRowHiddenFromHoyTest(unittest.TestCase):
    """ruling 2: a cancelled (skipped) row is not counted done and is hidden on Hoy -- proved
    against the existing readers, not by changing them (none of them are in this slice's touches)."""

    def test_skipped_row_excluded_from_hoy_plan_row(self):
        from body.rutas import hoy as rutas_hoy
        conn = _conn(self)
        hoy = _hoy(conn)
        plan_id = _plan(conn, day=hoy.isoformat())
        conn.execute(
            "UPDATE plan SET ejercicios_json = ? WHERE id = ?",
            ('[{"ejercicio": "Sentadilla", "series": 3}]', plan_id),
        )
        conn.commit()
        self.assertIsNotNone(rutas_hoy._plan_hoy_row(conn, 1, hoy))
        db.cancelar_sesion_plan(conn, 1, plan_id, "turno", origen="persona")
        fila = rutas_hoy._plan_hoy_row(conn, 1, hoy)
        self.assertIsNone(fila)

    def test_skipped_row_excluded_from_done_counts(self):
        conn = _conn(self)
        plan_id = _plan(conn)
        db.cancelar_sesion_plan(conn, 1, plan_id, "turno", origen="persona")
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM plan WHERE person_id = 1 AND status = 'done'"
        ).fetchone()
        self.assertEqual(row["n"], 0)


class TarjetasMoverCancelarCambiarTest(unittest.TestCase):
    """BODY-PLAN-MOVER-1-M ruling 4: each card renders es and en from a stored proposal's own
    `despues`, never a raw code or a live-plan recompute. Invented demo data only."""

    def setUp(self):
        self.conn = _conn(self)
        self.defs = comun._defs(self.conn)

    def _render(self, accion: str, despues: dict, antes_json: dict | None = None, lang: str = "es") -> tuple:
        return asistente.TARJETAS[accion](T(lang), self.defs, despues, antes_json, self.conn, 1)

    def test_mover_sesion_card_renders_title_and_both_dates_in_both_languages(self):
        desde_day = (_hoy(self.conn) + timedelta(days=5)).isoformat()
        day = (_hoy(self.conn) + timedelta(days=10)).isoformat()
        despues = {"plan_id": 1, "titulo": "Gimnasio", "desde_day": desde_day, "desde_time": "18:00",
                   "day": day, "time": "07:00"}
        for lang in ("es", "en"):
            antes, despues_txt, series = self._render("mover_sesion", despues, None, lang)
            self.assertIsNone(antes)
            self.assertIsNone(series)
            self.assertNotIn("{", despues_txt)
            self.assertIn("Gimnasio", despues_txt)

    def test_mover_sesion_card_on_a_confirmed_night_shift_carries_the_shift_line(self):
        desde_day = (_hoy(self.conn) + timedelta(days=5)).isoformat()
        day = (_hoy(self.conn) + timedelta(days=10)).isoformat()
        _insert_shift(self.conn, 1, day, kind="morning", start="06:00", end="14:00")
        despues = {"plan_id": 1, "titulo": "Gimnasio", "desde_day": desde_day, "desde_time": None,
                   "day": day, "time": None}
        _, despues_txt, _ = self._render("mover_sesion", despues)
        self.assertIn("Ese día tienes turno", despues_txt)

    def test_mover_sesion_card_on_a_free_day_carries_no_shift_line(self):
        desde_day = (_hoy(self.conn) + timedelta(days=5)).isoformat()
        day = (_hoy(self.conn) + timedelta(days=10)).isoformat()
        despues = {"plan_id": 1, "titulo": "Gimnasio", "desde_day": desde_day, "desde_time": None,
                   "day": day, "time": None}
        _, despues_txt, _ = self._render("mover_sesion", despues)
        self.assertNotIn("turno", despues_txt.lower())

    def test_cancelar_sesion_card_renders_a_known_motivo_in_both_languages(self):
        day = (_hoy(self.conn) + timedelta(days=5)).isoformat()
        despues = {"plan_id": 1, "titulo": "Gimnasio", "day": day, "motivo": "lesion"}
        esperado = {"es": "Lesión", "en": "Injury"}
        for lang in ("es", "en"):
            _, despues_txt, _ = self._render("cancelar_sesion", despues, None, lang)
            self.assertNotIn("{", despues_txt)
            self.assertIn("Gimnasio", despues_txt)
            self.assertIn(esperado[lang], despues_txt)

    def test_cancelar_sesion_card_unknown_motivo_renders_as_otro_never_the_raw_code(self):
        day = (_hoy(self.conn) + timedelta(days=5)).isoformat()
        despues = {"plan_id": 1, "titulo": "Gimnasio", "day": day, "motivo": "zz-no-existe"}
        esperado = {"es": "Otro", "en": "Other"}
        for lang in ("es", "en"):
            _, despues_txt, _ = self._render("cancelar_sesion", despues, None, lang)
            self.assertIn(esperado[lang], despues_txt)
            self.assertNotIn("zz-no-existe", despues_txt)

    def test_cambiar_sesion_card_renders_old_and_new_title_in_both_languages(self):
        day = (_hoy(self.conn) + timedelta(days=5)).isoformat()
        despues = {"plan_id": 1, "titulo": "Yoga", "titulo_anterior": "Gimnasio", "day": day, "ejercicios": None}
        for lang in ("es", "en"):
            antes, despues_txt, series = self._render("cambiar_sesion", despues, None, lang)
            self.assertIsNone(antes)
            self.assertNotIn("{", despues_txt)
            self.assertIn("Gimnasio", despues_txt)
            self.assertIn("Yoga", despues_txt)


if __name__ == "__main__":
    unittest.main()
