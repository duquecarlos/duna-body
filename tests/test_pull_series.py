"""BODY-PULL-SERIES-1: the watch's per-set detail for a strength activity (`pull.traer_series`)
now arrives with the sync itself, never only when a person logs or corrects a session through the
assistant -- `pull._pull_series_pendientes` (the scheduled sweep, the shape of `pull._pull_
detalle_pendientes`) and `pull._actualizar_series_hoy_si_corresponde` (the --hoy sweep's own
freshness refresh, the shape of `pull.actualizar_intradia_si_corresponde`). No network: every
Garmin call goes through `body.pull.garmin_adapter`/`body.garmin_adapter`, stubbed. Invented demo
data only, no real health figures.
"""
import io
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

from tests._db import open_conn

from body import anatomia, db, garmin_adapter, garmin_cuenta, musculo, pull

TOKEN_KEY_HEX = "77" * 32


def _mkconn(case: unittest.TestCase, name: str) -> "db.sqlite3.Connection":
    conn = open_conn(case, Path(tempfile.mkdtemp(dir=TMP)) / name)
    db.init(conn)
    return conn


def _insert_activity(conn, person_id, source_id, day, type_="strength_training", source="garmin"):
    conn.execute(
        "INSERT INTO activity (person_id, source_id, day, start_local, type, name, source) "
        "VALUES (?, ?, ?, ?, ?, NULL, ?)",
        (person_id, source_id, day, f"{day}T07:00:00", type_, source),
    )


def _set(set_type="active", category="pecho", exercise="press", reps=8.0,
         weight_value=50.0, weight_unit="kg", duration_s=30.0, start_local="2026-11-09T07:00:00"):
    return garmin_adapter.ExerciseSet(
        set_type=set_type, category=category, exercise=exercise, reps=reps,
        weight_value=weight_value, weight_unit=weight_unit, duration_s=duration_s,
        start_local=start_local,
    )


# ---- _actividades_sin_series -------------------------------------------------------------------

class ActividadesSinSerieTest(unittest.TestCase):
    def setUp(self):
        self.conn = _mkconn(self, "candidatas.db")
        self.person_id = db.local_person_id(self.conn)

    def test_an_activity_with_no_workout_set_row_is_a_candidate(self):
        _insert_activity(self.conn, self.person_id, "a1", "2026-11-09")
        self.conn.commit()
        out = pull._actividades_sin_series(self.conn, self.person_id, "2026-01-01", "2026-12-31")
        self.assertEqual(out, [("a1", "2026-11-09")])

    def test_an_activity_with_sets_already_stored_is_not_a_candidate(self):
        _insert_activity(self.conn, self.person_id, "a1", "2026-11-09")
        self.conn.commit()
        db.save_exercise_sets(self.conn, self.person_id, "garmin", "a1", [_set()])
        out = pull._actividades_sin_series(self.conn, self.person_id, "2026-01-01", "2026-12-31")
        self.assertEqual(out, [])

    def test_a_non_strength_activity_is_never_a_candidate(self):
        _insert_activity(self.conn, self.person_id, "a1", "2026-11-09", type_="running")
        self.conn.commit()
        out = pull._actividades_sin_series(self.conn, self.person_id, "2026-01-01", "2026-12-31")
        self.assertEqual(out, [])

    def test_a_manual_session_is_never_a_candidate(self):
        source_id = db.create_manual_session(self.conn, self.person_id, "2026-11-09", None, "Pierna")
        self.conn.commit()
        out = pull._actividades_sin_series(self.conn, self.person_id, "2026-01-01", "2026-12-31")
        self.assertEqual(out, [])
        self.assertNotIn(source_id, [sid for sid, _ in out])

    def test_newest_day_first(self):
        _insert_activity(self.conn, self.person_id, "old", "2026-11-01")
        _insert_activity(self.conn, self.person_id, "new", "2026-11-09")
        self.conn.commit()
        out = pull._actividades_sin_series(self.conn, self.person_id, "2026-01-01", "2026-12-31")
        self.assertEqual(out, [("new", "2026-11-09"), ("old", "2026-11-01")])

    def test_day_range_is_respected(self):
        _insert_activity(self.conn, self.person_id, "in", "2026-11-09")
        _insert_activity(self.conn, self.person_id, "out", "2026-10-01")
        self.conn.commit()
        out = pull._actividades_sin_series(self.conn, self.person_id, "2026-11-01", "2026-11-30")
        self.assertEqual(out, [("in", "2026-11-09")])

    def test_another_persons_activity_never_leaks(self):
        self.conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'Otra')")
        _insert_activity(self.conn, 2, "a1", "2026-11-09")
        self.conn.commit()
        out = pull._actividades_sin_series(self.conn, self.person_id, "2026-01-01", "2026-12-31")
        self.assertEqual(out, [])


# ---- the raw_payload marker ---------------------------------------------------------------------

class SerieVistaMarkerTest(unittest.TestCase):
    def setUp(self):
        self.conn = _mkconn(self, "marcador.db")
        self.person_id = db.local_person_id(self.conn)

    def test_no_marker_row_reads_as_empty(self):
        self.assertEqual(pull._series_marcadas_vistas(self.conn, self.person_id, ["2026-11-09"]), {})

    def test_a_marked_activity_is_read_back(self):
        pull._marcar_serie_vista(self.conn, self.person_id, "2026-11-09", "a1")
        vistas = pull._series_marcadas_vistas(self.conn, self.person_id, ["2026-11-09"])
        self.assertEqual(vistas, {"2026-11-09": {"a1"}})

    def test_a_second_activity_the_same_day_merges_never_overwrites(self):
        pull._marcar_serie_vista(self.conn, self.person_id, "2026-11-09", "a1")
        pull._marcar_serie_vista(self.conn, self.person_id, "2026-11-09", "a2")
        vistas = pull._series_marcadas_vistas(self.conn, self.person_id, ["2026-11-09"])
        self.assertEqual(vistas, {"2026-11-09": {"a1", "a2"}})

    def test_marking_the_same_activity_twice_is_idempotent(self):
        pull._marcar_serie_vista(self.conn, self.person_id, "2026-11-09", "a1")
        pull._marcar_serie_vista(self.conn, self.person_id, "2026-11-09", "a1")
        vistas = pull._series_marcadas_vistas(self.conn, self.person_id, ["2026-11-09"])
        self.assertEqual(vistas, {"2026-11-09": {"a1"}})

    def test_never_collides_with_another_kind_on_the_same_day(self):
        db.guardar_intradia(self.conn, self.person_id, "2026-11-09", "intradia_fc", {"x": 1})
        pull._marcar_serie_vista(self.conn, self.person_id, "2026-11-09", "a1")
        self.assertEqual(
            db.intradia(self.conn, self.person_id, "2026-11-09", "intradia_fc", "America/Bogota"), [])
        vistas = pull._series_marcadas_vistas(self.conn, self.person_id, ["2026-11-09"])
        self.assertEqual(vistas, {"2026-11-09": {"a1"}})

    def test_another_persons_marker_never_leaks(self):
        self.conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'Otra')")
        self.conn.commit()
        pull._marcar_serie_vista(self.conn, 2, "2026-11-09", "a1")
        vistas = pull._series_marcadas_vistas(self.conn, self.person_id, ["2026-11-09"])
        self.assertEqual(vistas, {})


# ---- _pull_series_pendientes, decoupled from the candidate query above --------------------------

class PullSeriesPendientesTest(unittest.TestCase):
    def setUp(self):
        self.conn = _mkconn(self, "pendientes.db")
        self.person_id = db.local_person_id(self.conn)

    def test_no_agreement_makes_no_call_and_returns_zero(self):
        with mock.patch("body.pull.privacidad.guarda_detalle", return_value=False), \
             mock.patch("body.pull._actividades_sin_series") as m_cand, \
             mock.patch("body.pull.traer_series") as m_traer:
            fetched = pull._pull_series_pendientes(self.conn, self.person_id, date(2026, 11, 9))
        self.assertEqual(fetched, 0)
        m_cand.assert_not_called()
        m_traer.assert_not_called()

    def test_no_candidates_makes_no_call_and_returns_zero(self):
        with mock.patch("body.pull.privacidad.guarda_detalle", return_value=True), \
             mock.patch("body.pull._actividades_sin_series", return_value=[]), \
             mock.patch("body.pull.traer_series") as m_traer:
            fetched = pull._pull_series_pendientes(self.conn, self.person_id, date(2026, 11, 9))
        self.assertEqual(fetched, 0)
        m_traer.assert_not_called()

    def test_fetches_up_to_the_cap_in_the_given_newest_first_order(self):
        candidatas = [(f"a{n}", "2026-11-01") for n in range(15, 0, -1)]  # 15 candidates
        visitadas = []
        with mock.patch("body.pull.privacidad.guarda_detalle", return_value=True), \
             mock.patch("body.pull._actividades_sin_series", return_value=candidatas), \
             mock.patch("body.pull.traer_series",
                        side_effect=lambda c, p, s: (visitadas.append(s), 1)[1]):
            fetched = pull._pull_series_pendientes(self.conn, self.person_id, date(2026, 11, 9))
        self.assertEqual(fetched, pull.SERIES_MAX_POR_CORRIDA)
        self.assertEqual(visitadas, [sid for sid, _ in candidatas[:pull.SERIES_MAX_POR_CORRIDA]])
        self.assertLess(pull.SERIES_MAX_POR_CORRIDA, len(candidatas))

    def test_an_already_marked_activity_is_skipped(self):
        candidatas = [("a1", "2026-11-01"), ("a2", "2026-11-01")]
        with mock.patch("body.pull.privacidad.guarda_detalle", return_value=True), \
             mock.patch("body.pull._actividades_sin_series", return_value=candidatas), \
             mock.patch("body.pull._series_marcadas_vistas", return_value={"2026-11-01": {"a1"}}), \
             mock.patch("body.pull.traer_series", return_value=1) as m_traer:
            fetched = pull._pull_series_pendientes(self.conn, self.person_id, date(2026, 11, 9))
        self.assertEqual(fetched, 1)
        m_traer.assert_called_once_with(self.conn, self.person_id, "a2")

    def test_a_zero_result_on_an_older_day_is_marked(self):
        candidatas = [("a1", "2026-11-01")]
        with mock.patch("body.pull.privacidad.guarda_detalle", return_value=True), \
             mock.patch("body.pull._actividades_sin_series", return_value=candidatas), \
             mock.patch("body.pull.traer_series", return_value=0), \
             mock.patch("body.pull._marcar_serie_vista") as m_marcar:
            pull._pull_series_pendientes(self.conn, self.person_id, date(2026, 11, 9))
        m_marcar.assert_called_once_with(self.conn, self.person_id, "2026-11-01", "a1")

    def test_a_zero_result_today_is_never_marked(self):
        hoy = date(2026, 11, 9)
        candidatas = [("a1", hoy.isoformat())]
        with mock.patch("body.pull.privacidad.guarda_detalle", return_value=True), \
             mock.patch("body.pull._actividades_sin_series", return_value=candidatas), \
             mock.patch("body.pull.traer_series", return_value=0), \
             mock.patch("body.pull._marcar_serie_vista") as m_marcar:
            pull._pull_series_pendientes(self.conn, self.person_id, hoy)
        m_marcar.assert_not_called()

    def test_a_zero_result_yesterday_is_never_marked(self):
        hoy = date(2026, 11, 9)
        ayer = (hoy - timedelta(1)).isoformat()
        candidatas = [("a1", ayer)]
        with mock.patch("body.pull.privacidad.guarda_detalle", return_value=True), \
             mock.patch("body.pull._actividades_sin_series", return_value=candidatas), \
             mock.patch("body.pull.traer_series", return_value=0), \
             mock.patch("body.pull._marcar_serie_vista") as m_marcar:
            pull._pull_series_pendientes(self.conn, self.person_id, hoy)
        m_marcar.assert_not_called()

    def test_a_nonzero_result_is_never_marked(self):
        candidatas = [("a1", "2026-11-01")]
        with mock.patch("body.pull.privacidad.guarda_detalle", return_value=True), \
             mock.patch("body.pull._actividades_sin_series", return_value=candidatas), \
             mock.patch("body.pull.traer_series", return_value=3), \
             mock.patch("body.pull._marcar_serie_vista") as m_marcar:
            pull._pull_series_pendientes(self.conn, self.person_id, date(2026, 11, 9))
        m_marcar.assert_not_called()

    def test_a_fetch_error_on_one_activity_leaves_the_others_fetched_never_marked_and_the_run_successful(self):
        candidatas = [("a2", "2026-11-02"), ("a1", "2026-11-01")]

        def _traer(c, p, s):
            if s == "a2":
                raise RuntimeError("boom")
            return 0

        with mock.patch("body.pull.privacidad.guarda_detalle", return_value=True), \
             mock.patch("body.pull._actividades_sin_series", return_value=candidatas), \
             mock.patch("body.pull.traer_series", side_effect=_traer), \
             mock.patch("body.pull._marcar_serie_vista") as m_marcar:
            fetched = pull._pull_series_pendientes(self.conn, self.person_id, date(2026, 11, 9))
        self.assertEqual(fetched, 1)
        m_marcar.assert_called_once_with(self.conn, self.person_id, "2026-11-01", "a1")

    def test_hosted_token_path_persists_a_refreshed_token(self):
        with mock.patch.dict(os.environ, {garmin_cuenta.KEY_ENV: TOKEN_KEY_HEX}), \
             mock.patch("body.pull.privacidad.guarda_detalle", return_value=True), \
             mock.patch("body.pull._actividades_sin_series", return_value=[("a1", "2026-11-01")]), \
             mock.patch("body.pull.traer_series", return_value=(3, "tok-after")) as m_traer:
            fetched = pull._pull_series_pendientes(
                self.conn, self.person_id, date(2026, 11, 9), token_str="tok-before")
            self.assertEqual(fetched, 1)
            m_traer.assert_called_once_with(self.conn, self.person_id, "a1", token_str="tok-before")
            self.assertEqual(garmin_cuenta.leer(self.conn, self.person_id), "tok-after")

    def test_local_path_never_touches_garmin_cuenta(self):
        with mock.patch("body.pull.privacidad.guarda_detalle", return_value=True), \
             mock.patch("body.pull._actividades_sin_series", return_value=[("a1", "2026-11-01")]), \
             mock.patch("body.pull.traer_series", return_value=3), \
             mock.patch("body.pull.garmin_cuenta.guardar") as m_guardar:
            pull._pull_series_pendientes(self.conn, self.person_id, date(2026, 11, 9))
        m_guardar.assert_not_called()

    def test_the_printed_line_carries_counts_only(self):
        candidatas = [("a1", "2026-11-01")]
        buf = io.StringIO()
        with mock.patch("body.pull.privacidad.guarda_detalle", return_value=True), \
             mock.patch("body.pull._actividades_sin_series", return_value=candidatas), \
             mock.patch("body.pull.traer_series", return_value=3), \
             redirect_stdout(buf):
            pull._pull_series_pendientes(self.conn, self.person_id, date(2026, 11, 9))
        self.assertEqual(buf.getvalue().strip(), "series: 1 actividades traídas, 0 pendientes")


# ---- real-DB integration: the point of the slice -------------------------------------------------

class PullSeriesIntegrationTest(unittest.TestCase):
    """No mocked `_actividades_sin_series`/`traer_series` here -- only the Garmin adapter call
    itself is stubbed, so this exercises the real query, the real `db.save_exercise_sets`, and the
    real `musculo.compute`/`series_por_dia` reading what was just stored."""

    def setUp(self):
        self.conn = _mkconn(self, "integracion.db")
        self.person_id = db.local_person_id(self.conn)

    def test_a_run_fills_in_the_region_musculo_compute_reads(self):
        dia = date(2026, 11, 9)
        _insert_activity(self.conn, self.person_id, "a1", dia.isoformat())
        self.conn.commit()
        before = musculo.compute(self.conn, dia.isoformat(), self.person_id)
        self.assertEqual(before["pecho"].estado, "sin_datos")

        data = garmin_adapter.ExerciseSetsData(
            activity_id="a1", sets=(_set(category="pecho"), _set(category="pecho")))
        with mock.patch("body.pull.garmin_adapter.fetch_exercise_sets", return_value=data):
            fetched = pull._pull_series_pendientes(self.conn, self.person_id, dia)
        self.assertEqual(fetched, 1)

        after = musculo.compute(self.conn, dia.isoformat(), self.person_id)
        self.assertGreater(after["pecho"].series_7d, 0)
        self.assertNotEqual(after["pecho"].estado, "sin_datos")

    def test_a_persons_correction_survives_a_scheduled_pull(self):
        dia = date(2026, 11, 9)
        _insert_activity(self.conn, self.person_id, "a1", dia.isoformat())
        self.conn.commit()
        db.save_exercise_sets(self.conn, self.person_id, "garmin", "a1", [_set(exercise="press")])
        db.correct_exercise_set(self.conn, self.person_id, "garmin", "a1", 1, exercise="press banca")
        self.conn.commit()

        # Removed from workout_set? No -- a1 already has a row, so it is not even a candidate; this
        # proves the "never pulled twice" half. The "never loses a correction" half is traer_series/
        # db.save_exercise_sets' own contract (tests/test_entreno_sets.py), exercised here through
        # the real call path this slice adds.
        with mock.patch("body.pull.garmin_adapter.fetch_exercise_sets") as m_fetch:
            fetched = pull._pull_series_pendientes(self.conn, self.person_id, dia)
        self.assertEqual(fetched, 0)
        m_fetch.assert_not_called()
        sets = db.exercise_sets(self.conn, self.person_id, "garmin", "a1")
        self.assertEqual(sets[0]["exercise"], "press banca")

    def test_a_linked_pair_counts_once_even_after_the_watch_side_is_pulled(self):
        dia = date(2026, 11, 9)
        manual_id = db.create_manual_session(self.conn, self.person_id, dia.isoformat(), None, "Pierna")
        db.correct_exercise_set(self.conn, self.person_id, "manual", manual_id, 1,
                                 exercise="sentadilla", category="pecho")
        _insert_activity(self.conn, self.person_id, "w1", dia.isoformat())
        self.conn.commit()
        db.set_vinculo_manual(self.conn, self.person_id, "garmin", "w1", manual_id, False)

        data = garmin_adapter.ExerciseSetsData(
            activity_id="w1", sets=(_set(category="pecho"), _set(category="pecho"), _set(category="pecho")))
        with mock.patch("body.pull.garmin_adapter.fetch_exercise_sets", return_value=data):
            fetched = pull._pull_series_pendientes(self.conn, self.person_id, dia)
        self.assertEqual(fetched, 1)

        counts = musculo.series_por_dia(self.conn, self.person_id, dia, dia)
        # The manual session's own ONE set, never the watch's own three -- merge_linked_training
        # redirects the linked watch activity's own sets_source_id to the manual session.
        self.assertEqual(counts[dia.isoformat()].get("pecho"), 1.0)


# ---- wiring: the two scheduled call sites ---------------------------------------------------------

def _empty_fetch_day(day, token_str=None):
    data = garmin_adapter.DayData(day=day)
    return data if token_str is None else (data, token_str)


class LocalScheduledWiringTest(unittest.TestCase):
    def setUp(self):
        self.conn = open_conn(self, Path(tempfile.mkdtemp(dir=TMP)) / "local_wiring.db")
        db.init(self.conn)
        sleep_patcher = mock.patch("body.pull.time.sleep")
        sleep_patcher.start()
        self.addCleanup(sleep_patcher.stop)

    def test_series_pendientes_is_called_on_the_implicit_today_sweep(self):
        with mock.patch("body.pull.db.connect", return_value=self.conn), \
             mock.patch("body.pull.garmin_adapter.fetch_day", side_effect=_empty_fetch_day), \
             mock.patch("body.pull._pull_intradia_pendientes"), \
             mock.patch("body.pull._pull_detalle_pendientes"), \
             mock.patch("body.pull._pull_series_pendientes") as m_series:
            codigo = pull.main([])
        self.assertEqual(codigo, 0)
        m_series.assert_called_once()

    def test_series_pendientes_is_not_called_on_an_explicit_date(self):
        with mock.patch("body.pull.db.connect", return_value=self.conn), \
             mock.patch("body.pull.garmin_adapter.fetch_day", side_effect=_empty_fetch_day), \
             mock.patch("body.pull._pull_series_pendientes") as m_series:
            codigo = pull.main(["--date", "2026-11-05"])
        self.assertEqual(codigo, 0)
        m_series.assert_not_called()


class HostedScheduledWiringTest(unittest.TestCase):
    def setUp(self):
        self.conn = open_conn(self, Path(tempfile.mkdtemp(dir=TMP)) / "hosted_wiring.db")
        db.init(self.conn)
        env_patcher = mock.patch.dict(os.environ, {garmin_cuenta.KEY_ENV: TOKEN_KEY_HEX})
        env_patcher.start()
        self.addCleanup(env_patcher.stop)
        sleep_patcher = mock.patch("body.pull.time.sleep")
        sleep_patcher.start()
        self.addCleanup(sleep_patcher.stop)
        reloj_patcher = mock.patch(
            "body.pull.garmin_adapter.fetch_device_last_sync", side_effect=lambda token_str=None: (None, token_str))
        reloj_patcher.start()
        self.addCleanup(reloj_patcher.stop)
        garmin_cuenta.guardar(self.conn, 1, "tok-before")
        self.conn.commit()

    def test_series_pendientes_is_called_after_detalle_pendientes_with_the_reread_token(self):
        with mock.patch("body.pull.garmin_adapter.fetch_day", side_effect=_empty_fetch_day), \
             mock.patch("body.pull._pull_intradia_pendientes"), \
             mock.patch("body.pull._pull_detalle_pendientes"), \
             mock.patch("body.pull._pull_series_pendientes") as m_series:
            pull.pull_hosted(self.conn)
        m_series.assert_called_once_with(self.conn, 1, mock.ANY, token_str="tok-before")

    def test_series_pendientes_is_not_called_on_an_explicit_fecha(self):
        with mock.patch("body.pull.garmin_adapter.fetch_day", side_effect=_empty_fetch_day), \
             mock.patch("body.pull._pull_series_pendientes") as m_series:
            pull.pull_hosted(self.conn, fecha="2026-11-09")
        m_series.assert_not_called()

    def test_series_pendientes_sees_detalle_pendientes_own_refreshed_token(self):
        def _detalle_refresca(conn, person_id, hoy, token_str=None):
            garmin_cuenta.guardar(conn, person_id, "tok-after-detalle")
            return 0

        with mock.patch("body.pull.garmin_adapter.fetch_day", side_effect=_empty_fetch_day), \
             mock.patch("body.pull._pull_intradia_pendientes"), \
             mock.patch("body.pull._pull_detalle_pendientes", side_effect=_detalle_refresca), \
             mock.patch("body.pull._pull_series_pendientes") as m_series:
            pull.pull_hosted(self.conn)
        m_series.assert_called_once_with(self.conn, 1, mock.ANY, token_str="tok-after-detalle")


# ---- the --hoy sweep's own freshness refresh -----------------------------------------------------

class ActualizarSeriesHoySiCorrespondeTest(unittest.TestCase):
    """This helper always reads a token through `garmin_cuenta.leer` (its one real caller, the
    --hoy sweep, is hosted-only) -- every test here stores one up front, same as
    HoySweepWiringTest's own setup, so a plain person with no stored token (the "no token makes
    no call" case) is the one test that deliberately clears it again."""

    def setUp(self):
        self.conn = _mkconn(self, "frescura_series.db")
        self.person_id = db.local_person_id(self.conn)
        pull._ULTIMO_INTENTO_SERIES_HOY.clear()
        self.addCleanup(pull._ULTIMO_INTENTO_SERIES_HOY.clear)
        env_patcher = mock.patch.dict(os.environ, {garmin_cuenta.KEY_ENV: TOKEN_KEY_HEX})
        env_patcher.start()
        self.addCleanup(env_patcher.stop)
        garmin_cuenta.guardar(self.conn, self.person_id, "tok-demo")
        self.conn.commit()

    def test_no_agreement_makes_no_call(self):
        _insert_activity(self.conn, self.person_id, "a1", "2026-11-09")
        self.conn.commit()
        with mock.patch("body.pull.privacidad.guarda_detalle", return_value=False), \
             mock.patch("body.pull.traer_series") as m_traer:
            pull._actualizar_series_hoy_si_corresponde(self.conn, self.person_id, "2026-11-09")
        m_traer.assert_not_called()

    def test_no_pending_strength_activity_makes_no_call(self):
        with mock.patch("body.pull.privacidad.guarda_detalle", return_value=True), \
             mock.patch("body.pull.traer_series") as m_traer:
            pull._actualizar_series_hoy_si_corresponde(self.conn, self.person_id, "2026-11-09")
        m_traer.assert_not_called()

    def test_fetches_a_pending_activity_for_today(self):
        _insert_activity(self.conn, self.person_id, "a1", "2026-11-09")
        self.conn.commit()
        with mock.patch("body.pull.privacidad.guarda_detalle", return_value=True), \
             mock.patch("body.pull.traer_series", return_value=(0, "tok-demo")) as m_traer:
            pull._actualizar_series_hoy_si_corresponde(self.conn, self.person_id, "2026-11-09")
        m_traer.assert_called_once_with(self.conn, self.person_id, "a1", token_str="tok-demo")

    def test_never_marks_series_vistas_even_on_a_zero_result(self):
        _insert_activity(self.conn, self.person_id, "a1", "2026-11-09")
        self.conn.commit()
        with mock.patch("body.pull.privacidad.guarda_detalle", return_value=True), \
             mock.patch("body.pull.traer_series", return_value=(0, "tok-demo")):
            pull._actualizar_series_hoy_si_corresponde(self.conn, self.person_id, "2026-11-09")
        self.assertEqual(pull._series_marcadas_vistas(self.conn, self.person_id, ["2026-11-09"]), {})

    def test_a_second_call_within_30_minutes_does_not_fetch_again(self):
        _insert_activity(self.conn, self.person_id, "a1", "2026-11-09")
        self.conn.commit()
        with mock.patch("body.pull.privacidad.guarda_detalle", return_value=True), \
             mock.patch("body.pull.traer_series", return_value=(0, "tok-demo")) as m_traer:
            pull._actualizar_series_hoy_si_corresponde(self.conn, self.person_id, "2026-11-09")
            pull._actualizar_series_hoy_si_corresponde(self.conn, self.person_id, "2026-11-09")
        self.assertEqual(m_traer.call_count, 1)

    def test_a_call_past_the_30_minute_guard_fetches_again(self):
        _insert_activity(self.conn, self.person_id, "a1", "2026-11-09")
        self.conn.commit()
        with mock.patch("body.pull.privacidad.guarda_detalle", return_value=True), \
             mock.patch("body.pull.traer_series", return_value=(0, "tok-demo")) as m_traer:
            pull._actualizar_series_hoy_si_corresponde(self.conn, self.person_id, "2026-11-09")
            clave = (self.person_id, "a1")
            pull._ULTIMO_INTENTO_SERIES_HOY[clave] -= timedelta(minutes=31)
            pull._actualizar_series_hoy_si_corresponde(self.conn, self.person_id, "2026-11-09")
        self.assertEqual(m_traer.call_count, 2)

    def test_a_failing_fetch_never_raises(self):
        _insert_activity(self.conn, self.person_id, "a1", "2026-11-09")
        self.conn.commit()
        with mock.patch("body.pull.privacidad.guarda_detalle", return_value=True), \
             mock.patch("body.pull.traer_series", side_effect=RuntimeError("boom")):
            pull._actualizar_series_hoy_si_corresponde(self.conn, self.person_id, "2026-11-09")  # no raise

    def test_hosted_token_path_persists_a_refreshed_token(self):
        _insert_activity(self.conn, self.person_id, "a1", "2026-11-09")
        self.conn.commit()
        with mock.patch.dict(os.environ, {garmin_cuenta.KEY_ENV: TOKEN_KEY_HEX}), \
             mock.patch("body.pull.privacidad.guarda_detalle", return_value=True), \
             mock.patch("body.pull.garmin_cuenta.leer", return_value="tok-before"), \
             mock.patch("body.pull.traer_series", return_value=(0, "tok-after")) as m_traer, \
             mock.patch("body.pull.garmin_cuenta.guardar") as m_guardar:
            pull._actualizar_series_hoy_si_corresponde(self.conn, self.person_id, "2026-11-09")
        m_traer.assert_called_once_with(self.conn, self.person_id, "a1", token_str="tok-before")
        m_guardar.assert_called_once_with(self.conn, self.person_id, "tok-after")

    def test_no_token_makes_no_call(self):
        _insert_activity(self.conn, self.person_id, "a1", "2026-11-09")
        self.conn.commit()
        with mock.patch.dict(os.environ, {garmin_cuenta.KEY_ENV: TOKEN_KEY_HEX}), \
             mock.patch("body.pull.privacidad.guarda_detalle", return_value=True), \
             mock.patch("body.pull.garmin_cuenta.leer", return_value=None), \
             mock.patch("body.pull.traer_series") as m_traer:
            pull._actualizar_series_hoy_si_corresponde(self.conn, self.person_id, "2026-11-09")
        m_traer.assert_not_called()


class HoySweepWiringTest(unittest.TestCase):
    """`_actualizar_series_hoy_si_corresponde` is wired into `_pull_hoy_persona` for `via ==
    'hoy'` (the --hoy sweep, `pull_hoy_todos`) only, never `via == 'demanda'`
    (`pull_hoy_ahora`'s own on-demand trigger) -- and a failure inside it never changes the
    sweep's own recorded outcome."""

    def setUp(self):
        self.conn = open_conn(self, Path(tempfile.mkdtemp(dir=TMP)) / "hoy_wiring.db")
        db.init(self.conn)
        env_patcher = mock.patch.dict(os.environ, {garmin_cuenta.KEY_ENV: TOKEN_KEY_HEX})
        env_patcher.start()
        self.addCleanup(env_patcher.stop)
        reloj_patcher = mock.patch(
            "body.pull.garmin_adapter.fetch_device_last_sync", side_effect=lambda token_str=None: (None, token_str))
        reloj_patcher.start()
        self.addCleanup(reloj_patcher.stop)
        garmin_cuenta.guardar(self.conn, 1, "tok-demo")
        self.conn.commit()

    def test_the_hoy_sweep_calls_it(self):
        ahora = datetime(2026, 11, 9, 10, 0, tzinfo=timezone.utc)
        with mock.patch("body.pull.garmin_adapter.fetch_day", side_effect=_empty_fetch_day), \
             mock.patch("body.pull._actualizar_series_hoy_si_corresponde") as m_series:
            pull._pull_hoy_persona(self.conn, 1, ahora, ahora, "hoy")
        m_series.assert_called_once_with(self.conn, 1, ahora.date().isoformat())

    def test_the_on_demand_trigger_never_calls_it(self):
        ahora = datetime(2026, 11, 9, 10, 0, tzinfo=timezone.utc)
        with mock.patch("body.pull.garmin_adapter.fetch_day", side_effect=_empty_fetch_day), \
             mock.patch("body.pull._actualizar_series_hoy_si_corresponde") as m_series:
            pull._pull_hoy_persona(self.conn, 1, ahora, ahora, "demanda")
        m_series.assert_not_called()

    def test_a_real_failure_inside_it_never_changes_the_sweeps_own_result(self):
        """Real (unmocked) `_actualizar_series_hoy_si_corresponde`, with a strength activity of
        today missing its sets and a failing `traer_series` -- its own internal try/except
        (ActualizarSeriesHoySiCorrespondeTest above) swallows that failure, so `_pull_hoy_persona`
        still returns the success its own `_pull_one_person` call already recorded."""
        ahora = datetime(2026, 11, 9, 10, 0, tzinfo=timezone.utc)
        _insert_activity(self.conn, 1, "a1", "2026-11-09")
        self.conn.commit()
        with mock.patch("body.pull.garmin_adapter.fetch_day", side_effect=_empty_fetch_day), \
             mock.patch("body.pull.traer_series", side_effect=RuntimeError("boom")):
            exito, vacios = pull._pull_hoy_persona(self.conn, 1, ahora, ahora, "hoy")
        self.assertEqual((exito, vacios), (True, 1))


if __name__ == "__main__":
    unittest.main()
