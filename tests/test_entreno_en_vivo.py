"""BODY-ENTRENO-EN-VIVO-1: a session started but not finished, sets written as they are done, and
a watch sync that never double-counts it -- the backend for the player that follows the muscle
round's "Add to Today" (no route, no screen here; those are built with the muscle screens).

Rulings (ORCH-CARLOS-DELEGATES-TIER-1-1, accepting BODY-ENTRENO-EN-VIVO-1-INV's option B):

1. Additive `activity.estado_sesion`/`plan_id`, migrated onto an old database (tests/
   test_migraciones.py); a partial unique index refuses a second `en_curso` row per person.
2. An idle session (SESION_INACTIVA_HORAS) closes itself -- `completa` with its sets counted, gone
   without any.
3. One open session per person -- a second start resumes the one already open.
4. Writing/finishing/discarding are person-scoped; finishing marks the linked plan row `done` and
   runs the existing watch-side auto-link.
5. Every filtered reader ignores an `en_curso` session until it is `completa`.

Invented demo data and synthetic fixtures only, never a real figure.
"""
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

from tests._db import open_conn

from body import db, entreno_calendario, entreno_racha, garmin_adapter, history, horizonte, musculo, practicas

UTC = timezone.utc


def _path(case: unittest.TestCase) -> Path:
    return Path(tempfile.mkdtemp(dir=TMP)) / "a.db"


def _conn(case: unittest.TestCase, path: Path | None = None) -> sqlite3.Connection:
    conn = open_conn(case, path or _path(case))
    db.init(conn)
    conn.commit()
    return conn


def _watch_strength_day(day: str, source_id: str, start_local: str) -> garmin_adapter.DayData:
    return garmin_adapter.DayData(
        day=day,
        activities=[{"source_id": source_id, "start_local": start_local, "type": "strength_training",
                     "name": None, "duration_s": 1800.0, "distance_m": None, "avg_hr": 120.0,
                     "max_hr": 140.0, "calories": 300.0}],
    )


class CicloCompletoTest(unittest.TestCase):
    """start, log three sets, "close the phone" (a new connection against the same file), resume
    (same session, same three sets), then finish: `completa`, `duration_s` set, the plan row that
    started it marked `done`."""

    def test_start_log_three_sets_close_phone_resume_then_finish(self):
        self.path = _path(self)
        conn = _conn(self, self.path)
        conn.execute(
            "INSERT INTO plan (person_id, hogar_id, goal_id, day, title, status) VALUES "
            "(1, NULL, NULL, '2026-12-08', 'Pecho', 'accepted')"
        )
        conn.commit()
        plan_id = conn.execute("SELECT id FROM plan").fetchone()["id"]

        t0 = datetime(2026, 12, 8, 15, 0, tzinfo=UTC)
        sesion = db.empezar_sesion_en_vivo(conn, 1, t0, plan_id=plan_id, tipo="strength_training",
                                            nombre="Pecho en vivo")
        self.assertFalse(sesion["reanudada"])
        source_id = sesion["source_id"]

        for i in range(3):
            orden = db.registrar_serie_en_vivo(
                conn, 1, source_id, t0 + timedelta(minutes=5 * (i + 1)),
                category="pecho", exercise="press banca", reps=10, weight_kg=40.0,
            )
            self.assertEqual(orden, i + 1)
        conn.commit()
        conn.close()

        # "close the phone": a brand new connection against the same file.
        conn2 = _conn(self, self.path)
        reanudada = db.empezar_sesion_en_vivo(conn2, 1, t0 + timedelta(minutes=30), plan_id=plan_id,
                                               tipo="strength_training", nombre="Pecho en vivo")
        self.assertTrue(reanudada["reanudada"])
        self.assertEqual(reanudada["source_id"], source_id)
        n_sets = conn2.execute(
            "SELECT COUNT(*) AS n FROM workout_set WHERE person_id = 1 AND activity_source = 'manual' "
            "AND activity_source_id = ?", (source_id,),
        ).fetchone()["n"]
        self.assertEqual(n_sets, 3)

        db.terminar_sesion_en_vivo(conn2, 1, source_id, t0 + timedelta(hours=1))
        fila = conn2.execute(
            "SELECT estado_sesion, duration_s, plan_id FROM activity WHERE person_id = 1 AND source_id = ?",
            (source_id,),
        ).fetchone()
        self.assertEqual(fila["estado_sesion"], "completa")
        self.assertEqual(fila["duration_s"], 3600.0)
        self.assertEqual(fila["plan_id"], plan_id)
        plan_fila = conn2.execute("SELECT status FROM plan WHERE id = ?", (plan_id,)).fetchone()
        self.assertEqual(plan_fila["status"], "done")


class UnaSolaSesionAbiertaTest(unittest.TestCase):
    def test_a_second_start_while_one_is_open_returns_the_open_one(self):
        conn = _conn(self)
        t0 = datetime(2026, 12, 8, 9, 0, tzinfo=UTC)
        primera = db.empezar_sesion_en_vivo(conn, 1, t0, tipo="strength_training", nombre="A")
        segunda = db.empezar_sesion_en_vivo(conn, 1, t0 + timedelta(minutes=1), tipo="strength_training",
                                             nombre="B (never used, the open one wins)")
        self.assertTrue(segunda["reanudada"])
        self.assertEqual(segunda["source_id"], primera["source_id"])
        n = conn.execute(
            "SELECT COUNT(*) AS n FROM activity WHERE person_id = 1 AND estado_sesion = 'en_curso'"
        ).fetchone()["n"]
        self.assertEqual(n, 1)

    def test_the_partial_unique_index_refuses_a_second_en_curso_row_at_the_sql_level(self):
        conn = _conn(self)
        conn.execute(
            "INSERT INTO activity (person_id, source_id, day, start_local, type, name, source, "
            "estado_sesion) VALUES (1, 'manual-x1', '2026-12-08', '2026-12-08T09:00:00', "
            "'strength_training', 'X1', 'manual', 'en_curso')"
        )
        conn.commit()
        with self.assertRaises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO activity (person_id, source_id, day, start_local, type, name, source, "
                "estado_sesion) VALUES (1, 'manual-x2', '2026-12-08', '2026-12-08T09:10:00', "
                "'strength_training', 'X2', 'manual', 'en_curso')"
            )


class CierreInactivoTest(unittest.TestCase):
    """Ruling 2: a session `en_curso` whose newest set (or its own start, with no set) is older
    than SESION_INACTIVA_HORAS closes -- `completa` with its sets kept and counted elsewhere, or
    gone outright with none."""

    def test_idle_past_the_floor_with_sets_becomes_completa_and_is_then_counted(self):
        conn = _conn(self)
        t0 = datetime(2026, 12, 8, 8, 0, tzinfo=UTC)
        sesion = db.empezar_sesion_en_vivo(conn, 1, t0, tipo="strength_training", nombre="Pecho")
        source_id = sesion["source_id"]
        db.registrar_serie_en_vivo(conn, 1, source_id, t0 + timedelta(minutes=10),
                                    category="pecho", exercise="press banca", reps=8, weight_kg=35.0)
        conn.commit()

        # entreno_racha ignores it while it is still open.
        self.assertEqual(entreno_racha.sesiones_fuerza(conn, 1), [])

        # Idle is measured from the newest SET (ruling 2), not from the session's own start.
        mucho_despues = t0 + timedelta(minutes=10) + timedelta(hours=db.SESION_INACTIVA_HORAS, minutes=1)
        db.cerrar_sesiones_inactivas(conn, 1, mucho_despues)

        fila = conn.execute(
            "SELECT estado_sesion, duration_s FROM activity WHERE person_id = 1 AND source_id = ?",
            (source_id,),
        ).fetchone()
        self.assertEqual(fila["estado_sesion"], "completa")
        self.assertEqual(fila["duration_s"], 600.0)  # start to its one set, 10 minutes

        sesiones = entreno_racha.sesiones_fuerza(conn, 1)
        self.assertEqual(len(sesiones), 1)

    def test_idle_past_the_floor_with_no_set_is_deleted_outright(self):
        conn = _conn(self)
        t0 = datetime(2026, 12, 8, 8, 0, tzinfo=UTC)
        sesion = db.empezar_sesion_en_vivo(conn, 1, t0, tipo="strength_training", nombre="Nada")
        conn.commit()

        mucho_despues = t0 + timedelta(hours=db.SESION_INACTIVA_HORAS, minutes=1)
        db.cerrar_sesiones_inactivas(conn, 1, mucho_despues)

        n = conn.execute(
            "SELECT COUNT(*) AS n FROM activity WHERE person_id = 1 AND source_id = ?",
            (sesion["source_id"],),
        ).fetchone()["n"]
        self.assertEqual(n, 0)

    def test_still_within_the_floor_is_left_open(self):
        conn = _conn(self)
        t0 = datetime(2026, 12, 8, 8, 0, tzinfo=UTC)
        sesion = db.empezar_sesion_en_vivo(conn, 1, t0, tipo="strength_training", nombre="Pecho")
        conn.commit()
        db.cerrar_sesiones_inactivas(conn, 1, t0 + timedelta(hours=db.SESION_INACTIVA_HORAS - 1))
        fila = conn.execute(
            "SELECT estado_sesion FROM activity WHERE person_id = 1 AND source_id = ?",
            (sesion["source_id"],),
        ).fetchone()
        self.assertEqual(fila["estado_sesion"], "en_curso")

    def test_a_new_start_closes_this_persons_own_idle_session_first(self):
        conn = _conn(self)
        t0 = datetime(2026, 12, 8, 8, 0, tzinfo=UTC)
        vieja = db.empezar_sesion_en_vivo(conn, 1, t0, tipo="strength_training", nombre="Vieja")
        conn.commit()
        nueva = db.empezar_sesion_en_vivo(conn, 1, t0 + timedelta(hours=db.SESION_INACTIVA_HORAS + 1),
                                           tipo="strength_training", nombre="Nueva")
        self.assertFalse(nueva["reanudada"])
        self.assertNotEqual(nueva["source_id"], vieja["source_id"])
        vieja_fila = conn.execute(
            "SELECT estado_sesion FROM activity WHERE person_id = 1 AND source_id = ?",
            (vieja["source_id"],),
        ).fetchone()
        self.assertIsNone(vieja_fila)  # it had no set -- deleted outright, not left completa


class DescartarTest(unittest.TestCase):
    def test_discard_removes_the_session_and_its_sets(self):
        conn = _conn(self)
        t0 = datetime(2026, 12, 8, 8, 0, tzinfo=UTC)
        sesion = db.empezar_sesion_en_vivo(conn, 1, t0, tipo="strength_training", nombre="Pecho")
        source_id = sesion["source_id"]
        db.registrar_serie_en_vivo(conn, 1, source_id, t0 + timedelta(minutes=5),
                                    category="pecho", exercise="press banca", reps=10, weight_kg=40.0)
        conn.commit()

        db.descartar_sesion_en_vivo(conn, 1, source_id)

        self.assertEqual(
            conn.execute("SELECT COUNT(*) AS n FROM activity WHERE source_id = ?", (source_id,)).fetchone()["n"], 0)
        self.assertEqual(
            conn.execute(
                "SELECT COUNT(*) AS n FROM workout_set WHERE activity_source_id = ?", (source_id,)
            ).fetchone()["n"], 0)

    def test_discard_an_already_finished_session_is_refused(self):
        conn = _conn(self)
        t0 = datetime(2026, 12, 8, 8, 0, tzinfo=UTC)
        sesion = db.empezar_sesion_en_vivo(conn, 1, t0, tipo="strength_training", nombre="Pecho")
        db.terminar_sesion_en_vivo(conn, 1, sesion["source_id"], t0 + timedelta(minutes=30))
        with self.assertRaises(ValueError):
            db.descartar_sesion_en_vivo(conn, 1, sesion["source_id"])


class OtraPersonaTest(unittest.TestCase):
    """Person-scoped by construction: another person can neither write to nor finish/discard a
    session that is not theirs, and never sees it through any filtered reader."""

    def setUp(self):
        self.conn = _conn(self)
        self.conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'B')")
        self.conn.commit()
        t0 = datetime(2026, 12, 8, 8, 0, tzinfo=UTC)
        self.t0 = t0
        self.sesion = db.empezar_sesion_en_vivo(self.conn, 1, t0, tipo="strength_training", nombre="A's")

    def test_another_person_cannot_log_a_set_on_it(self):
        with self.assertRaises(ValueError):
            db.registrar_serie_en_vivo(self.conn, 2, self.sesion["source_id"], self.t0 + timedelta(minutes=5),
                                        category="pecho", reps=10, weight_kg=40.0)

    def test_another_person_cannot_finish_it(self):
        with self.assertRaises(ValueError):
            db.terminar_sesion_en_vivo(self.conn, 2, self.sesion["source_id"], self.t0 + timedelta(minutes=30))

    def test_another_person_cannot_discard_it(self):
        with self.assertRaises(ValueError):
            db.descartar_sesion_en_vivo(self.conn, 2, self.sesion["source_id"])

    def test_another_person_never_sees_it_as_their_own_open_session(self):
        propia = db.empezar_sesion_en_vivo(self.conn, 2, self.t0, tipo="strength_training", nombre="B's")
        self.assertFalse(propia["reanudada"])
        self.assertNotEqual(propia["source_id"], self.sesion["source_id"])


class LectoresFiltranTest(unittest.TestCase):
    """Ruling 5: every filtered reader ignores an `en_curso` session until it is `completa`."""

    def setUp(self):
        self.conn = _conn(self)
        self.t0 = datetime(2026, 12, 8, 8, 0, tzinfo=UTC)
        self.sesion = db.empezar_sesion_en_vivo(self.conn, 1, self.t0, tipo="strength_training",
                                                 nombre="Pecho en vivo")
        self.source_id = self.sesion["source_id"]
        db.registrar_serie_en_vivo(self.conn, 1, self.source_id, self.t0 + timedelta(minutes=5),
                                    category="pecho", exercise="press banca", reps=10, weight_kg=40.0)
        self.conn.commit()

    def _finish(self):
        db.terminar_sesion_en_vivo(self.conn, 1, self.source_id, self.t0 + timedelta(minutes=30))

    def test_musculo_series_por_dia_ignores_it_then_counts_it(self):
        dia = self.t0.date()
        antes = musculo.series_por_dia(self.conn, 1, dia, dia)
        self.assertEqual(antes.get(dia.isoformat(), {}).get("pecho", 0), 0)
        self._finish()
        despues = musculo.series_por_dia(self.conn, 1, dia, dia)
        self.assertGreater(despues.get(dia.isoformat(), {}).get("pecho", 0), 0)

    def test_entreno_racha_sesiones_fuerza_ignores_it_then_counts_it(self):
        self.assertEqual(entreno_racha.sesiones_fuerza(self.conn, 1), [])
        self._finish()
        self.assertEqual(len(entreno_racha.sesiones_fuerza(self.conn, 1)), 1)

    def test_entreno_calendario_mes_ignores_it_then_shows_it(self):
        dia_iso = self.t0.date().isoformat()

        def _dia(resultado):
            return next(d for d in resultado["dias"] if d["day"] == dia_iso)

        antes = entreno_calendario.mes(self.conn, 1, 2026, 12, 7)
        self.assertEqual(_dia(antes)["sesiones"], [])
        self._finish()
        despues = entreno_calendario.mes(self.conn, 1, 2026, 12, 7)
        self.assertEqual(len(_dia(despues)["sesiones"]), 1)

    def test_entreno_calendario_dia_ignores_it_then_shows_it(self):
        dia_iso = self.t0.date().isoformat()
        antes = entreno_calendario.dia(self.conn, 1, dia_iso)
        self.assertEqual(antes["sesiones"], [])
        self._finish()
        despues = entreno_calendario.dia(self.conn, 1, dia_iso)
        self.assertEqual(len(despues["sesiones"]), 1)

    def test_history_training_ignores_it_then_counts_it(self):
        self.assertIsNone(history.training(self.conn, 1))
        self._finish()
        self.assertIsNotNone(history.training(self.conn, 1))

    def test_db_load_day_ignores_it_then_shows_it(self):
        dia_iso = self.t0.date().isoformat()
        antes = db.load_day(self.conn, dia_iso, 1)
        self.assertEqual(antes["activities"], [])
        self._finish()
        despues = db.load_day(self.conn, dia_iso, 1)
        self.assertEqual(len(despues["activities"]), 1)

    def test_practicas_actividad_reader_ignores_it_then_counts_it(self):
        dia = self.t0.date()
        practicas.crear(self.conn, 1, "Pesas", "actividad", {"tipos": ["strength_training"]})
        antes = practicas.dias_estado(self.conn, 1, "actividad", {"tipos": ["strength_training"]}, dia, dia)
        self.assertEqual(antes[dia.isoformat()], "sin_dato")
        self._finish()
        despues = practicas.dias_estado(self.conn, 1, "actividad", {"tipos": ["strength_training"]}, dia, dia)
        self.assertEqual(despues[dia.isoformat()], "hecho")

    def test_horizonte_sesiones_cardio_ignores_a_long_en_curso_cardio_session_too(self):
        # Ruling 3 allows only one open session per person -- discard setUp's own strength session
        # first, then start a cardio one long enough to clear MIN_CARDIO_S once finished.
        db.descartar_sesion_en_vivo(self.conn, 1, self.source_id)
        cardio = db.empezar_sesion_en_vivo(self.conn, 1, self.t0 + timedelta(hours=2),
                                            tipo="running", nombre="Carrera en vivo")
        self.assertEqual(horizonte._sesiones_cardio(self.conn, 1), [])
        db.terminar_sesion_en_vivo(self.conn, 1, cardio["source_id"],
                                    self.t0 + timedelta(hours=2, minutes=30))
        self.assertEqual(len(horizonte._sesiones_cardio(self.conn, 1)), 1)


class VinculoRelojTest(unittest.TestCase):
    """Ruling 5: a watch row synced while the manual session is still `en_curso` never links to
    it; the SAME watch row links once that session finishes (the exact gap BODY-ENTRENO-VINCULO-2
    closed for an already-synced watch row, now also proven across an in-progress live session)."""

    def test_watch_sync_mid_workout_does_not_link_then_links_once_finished(self):
        conn = _conn(self)
        day = "2026-12-08"
        t0 = datetime(2026, 12, 8, 8, 0, tzinfo=UTC)
        sesion = db.empezar_sesion_en_vivo(conn, 1, t0, tipo="strength_training", nombre="Pecho en vivo")
        source_id = sesion["source_id"]
        db.registrar_serie_en_vivo(conn, 1, source_id, t0 + timedelta(minutes=5),
                                    category="pecho", exercise="press banca", reps=10, weight_kg=40.0)
        conn.commit()

        # The manual session's own `start_local` is `t0` read in the person's default timezone
        # (America/Bogota, UTC-5) -- 03:00 local for an 08:00 UTC `t0` -- so the watch row's own
        # start_local is set close to that same local instant, well inside VINCULO_MODELO's window.
        db.save_day(conn, _watch_strength_day(day, "w1", f"{day}T03:10:00"), 1)

        fila_manual = conn.execute(
            "SELECT vinculo_manual FROM activity WHERE person_id = 1 AND source = 'garmin' AND source_id = 'w1'"
        ).fetchone()
        self.assertIsNone(fila_manual["vinculo_manual"])
        fila_sesion = conn.execute(
            "SELECT vinculo_manual FROM activity WHERE person_id = 1 AND source_id = ?", (source_id,)
        ).fetchone()
        self.assertIsNone(fila_sesion["vinculo_manual"])

        db.terminar_sesion_en_vivo(conn, 1, source_id, t0 + timedelta(minutes=30))

        fila_manual = conn.execute(
            "SELECT vinculo_manual FROM activity WHERE person_id = 1 AND source = 'garmin' AND source_id = 'w1'"
        ).fetchone()
        self.assertEqual(fila_manual["vinculo_manual"], source_id)
