"""BODY-SERVICIO-HOGAR-1: Hogar's own feed -- hogar_feed.py's pure reads and the two device-key
routes they sit behind (GET /api/hogar/manana, GET /api/hogar/serie). Synthetic data only, no real
health figures.
"""
import json
import os
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

from fastapi.testclient import TestClient

from body import config, cuenta, db, dispositivo, goals, hogar_feed, web
from body.rutas import comun
from tests._rutas import contar_sql

# A fixed "now" far in the past of every `dia` this file's older tests (none of which check
# `comidas`) pass -- keeps `comidas.faltan` always `[]` (every `dia` reads as still in the future)
# rather than reading the real wall clock, so these calls stay deterministic.
_AHORA = datetime(2020, 1, 1, 0, 0)


def _reset_db(tc: unittest.TestCase, name: str):
    orig = config.DB_PATH
    tc.addCleanup(lambda: setattr(config, "DB_PATH", orig))
    config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / name
    conn = db.connect()
    tc.addCleanup(conn.close)
    db.ensure_ready(conn)  # made ready BEFORE any route is measured, same as tests/test_get_sin_escritura.py
    return conn


# ---- hogar_feed.manana, no HTTP ---------------------------------------------------------------

class MananaTest(unittest.TestCase):
    def setUp(self):
        self.conn = _reset_db(self, "manana.db")

    def test_figuras_every_metric_each_at_its_own_latest_day(self):
        db.set_metric(self.conn, "2026-11-10", "resting_hr", 58.0, "garmin", 1)
        db.set_metric(self.conn, "2026-11-12", "resting_hr", 55.0, "garmin", 1)
        db.set_metric(self.conn, "2026-11-11", "hrv_last_night", 60.0, "garmin", 1)
        self.conn.commit()
        out = hogar_feed.manana(self.conn, 1, date(2026, 11, 15), _AHORA)
        by_key = {f["metric_key"]: f for f in out["figuras"]}
        self.assertEqual(by_key["resting_hr"],
                          {"metric_key": "resting_hr", "value": 55.0, "kind": "measured", "day": "2026-11-12"})
        self.assertEqual(by_key["hrv_last_night"]["day"], "2026-11-11")

    def test_figuras_respects_dia_not_just_the_latest_overall(self):
        db.set_metric(self.conn, "2026-11-10", "resting_hr", 58.0, "garmin", 1)
        db.set_metric(self.conn, "2026-11-12", "resting_hr", 55.0, "garmin", 1)
        self.conn.commit()
        out = hogar_feed.manana(self.conn, 1, date(2026, 11, 11), _AHORA)
        by_key = {f["metric_key"]: f for f in out["figuras"]}
        self.assertEqual(by_key["resting_hr"]["value"], 58.0)
        self.assertEqual(by_key["resting_hr"]["day"], "2026-11-10")

    def test_readiness_marked_estimated(self):
        db.set_metric(self.conn, "2026-11-10", "readiness", 70.0, "garmin", 1)
        self.conn.commit()
        out = hogar_feed.manana(self.conn, 1, date(2026, 11, 15), _AHORA)
        by_key = {f["metric_key"]: f for f in out["figuras"]}
        self.assertEqual(by_key["readiness"]["kind"], "estimated")

    def test_plan_for_dia_and_dia_plus_one_only(self):
        self.conn.execute(
            "INSERT INTO plan (person_id, day, time, title, status) VALUES (1, '2026-11-15', '18:00', "
            "'ZZ-HOY', 'proposed')")
        self.conn.execute(
            "INSERT INTO plan (person_id, day, time, title, status) VALUES (1, '2026-11-16', '07:00', "
            "'ZZ-MANANA', 'accepted')")
        self.conn.execute(
            "INSERT INTO plan (person_id, day, time, title, status) VALUES (1, '2026-11-17', '07:00', "
            "'ZZ-FUERA-DE-VENTANA', 'proposed')")
        self.conn.commit()
        out = hogar_feed.manana(self.conn, 1, date(2026, 11, 15), _AHORA)
        titles = {p["title"] for p in out["plan"]}
        self.assertEqual(titles, {"ZZ-HOY", "ZZ-MANANA"})

    def test_horizonte_null_when_no_active_milestone(self):
        out = hogar_feed.manana(self.conn, 1, date(2026, 11, 15), _AHORA)
        self.assertIsNone(out["horizonte"])

    def test_horizonte_present_with_week_number_out_of_the_total(self):
        gid = goals.propose(self.conn, 1, "ZZ-HORIZONTE", "2026-11-02", kind="milestone", deadline="2026-12-27")
        goals.activate(self.conn, gid)
        self.conn.commit()
        out = hogar_feed.manana(self.conn, 1, date(2026, 11, 16), _AHORA)
        self.assertEqual(out["horizonte"],
                          {"goal_id": gid, "title": "ZZ-HORIZONTE", "deadline": "2026-12-27",
                           "semana": 3, "semanas": 8})

    def test_plan_ejercicios_verbatim_when_present_null_when_absent(self):
        ejercicios = [{"ejercicio": "sentadilla", "series": 4, "reps": 10, "categoria": "pierna"},
                      {"ejercicio": "press banca", "series": 3}]
        self.conn.execute(
            "INSERT INTO plan (person_id, day, time, title, status, ejercicios_json) VALUES "
            "(1, '2026-11-15', '18:00', 'ZZ-CON-EJERCICIOS', 'proposed', ?)", (json.dumps(ejercicios),))
        self.conn.execute(
            "INSERT INTO plan (person_id, day, time, title, status) VALUES "
            "(1, '2026-11-15', '19:00', 'ZZ-SIN-EJERCICIOS', 'proposed')")
        self.conn.commit()
        out = hogar_feed.manana(self.conn, 1, date(2026, 11, 15), _AHORA)
        by_title = {p["title"]: p for p in out["plan"]}
        self.assertEqual(by_title["ZZ-CON-EJERCICIOS"]["ejercicios"], ejercicios)
        self.assertIsNone(by_title["ZZ-SIN-EJERCICIOS"]["ejercicios"])
        self.assertEqual(set(by_title["ZZ-CON-EJERCICIOS"].keys()),
                          {"id", "day", "time", "title", "status", "ejercicios", "nota_sesion"})

    # ---- turnos (BODY-HOGAR-TURNOS-1 ruling 1) --------------------------------------------------

    def test_turnos_empty_list_when_none(self):
        out = hogar_feed.manana(self.conn, 1, date(2026, 11, 15), _AHORA)
        self.assertEqual(out["turnos"], [])

    def test_turnos_night_started_dia_minus_1_ending_dia_is_included(self):
        self.conn.execute(
            "INSERT INTO shift (person_id, day, kind, code, start_local, end_local) VALUES "
            "(1, '2026-11-14', 'night', 'N', '2026-11-14T22:00:00', '2026-11-15T06:00:00')")
        self.conn.commit()
        out = hogar_feed.manana(self.conn, 1, date(2026, 11, 15), _AHORA)
        self.assertEqual(out["turnos"], [
            {"day": "2026-11-14", "kind": "night", "code": "N",
             "start_local": "2026-11-14T22:00:00", "end_local": "2026-11-15T06:00:00"},
        ])

    def test_turnos_night_ending_before_dia_is_excluded(self):
        self.conn.execute(
            "INSERT INTO shift (person_id, day, kind, code, start_local, end_local) VALUES "
            "(1, '2026-11-13', 'night', 'N', '2026-11-13T22:00:00', '2026-11-14T06:00:00')")
        self.conn.commit()
        out = hogar_feed.manana(self.conn, 1, date(2026, 11, 15), _AHORA)
        self.assertEqual(out["turnos"], [])

    def test_turnos_dia_plus_1_included_dia_plus_2_not(self):
        self.conn.execute(
            "INSERT INTO shift (person_id, day, kind, code, start_local, end_local) VALUES "
            "(1, '2026-11-16', 'morning', 'M1', '2026-11-16T06:00:00', '2026-11-16T14:00:00')")
        self.conn.execute(
            "INSERT INTO shift (person_id, day, kind, code, start_local, end_local) VALUES "
            "(1, '2026-11-17', 'morning', 'M2', '2026-11-17T06:00:00', '2026-11-17T14:00:00')")
        self.conn.commit()
        out = hogar_feed.manana(self.conn, 1, date(2026, 11, 15), _AHORA)
        self.assertEqual([t["day"] for t in out["turnos"]], ["2026-11-16"])

    def test_turnos_off_row_with_null_times_is_included(self):
        self.conn.execute(
            "INSERT INTO shift (person_id, day, kind, code, start_local, end_local) VALUES "
            "(1, '2026-11-15', 'off', NULL, NULL, NULL)")
        self.conn.commit()
        out = hogar_feed.manana(self.conn, 1, date(2026, 11, 15), _AHORA)
        self.assertEqual(out["turnos"], [
            {"day": "2026-11-15", "kind": "off", "code": None, "start_local": None, "end_local": None},
        ])

    def test_four_old_keys_unchanged_with_turnos_present(self):
        db.set_metric(self.conn, "2026-11-10", "resting_hr", 58.0, "garmin", 1)
        self.conn.execute(
            "INSERT INTO plan (person_id, day, time, title, status) VALUES (1, '2026-11-15', '18:00', "
            "'ZZ-HOY', 'proposed')")
        self.conn.execute(
            "INSERT INTO shift (person_id, day, kind, code, start_local, end_local) VALUES "
            "(1, '2026-11-15', 'morning', 'M', '2026-11-15T06:00:00', '2026-11-15T14:00:00')")
        self.conn.commit()
        out = hogar_feed.manana(self.conn, 1, date(2026, 11, 15), _AHORA)
        self.assertEqual(out["dia"], "2026-11-15")
        self.assertEqual([{"metric_key": f["metric_key"], "value": f["value"], "kind": f["kind"], "day": f["day"]}
                           for f in out["figuras"]],
                          [{"metric_key": "resting_hr", "value": 58.0, "kind": "measured", "day": "2026-11-10"}])
        plan_id = out["plan"][0]["id"]
        self.assertEqual(out["plan"], [
            {"id": plan_id, "day": "2026-11-15", "time": "18:00", "title": "ZZ-HOY",
             "status": "proposed", "ejercicios": None, "nota_sesion": None},
        ])
        self.assertIsNone(out["horizonte"])
        self.assertEqual(set(out.keys()),
                          {"dia", "figuras", "plan", "plan_bloque", "horizonte", "turnos", "comidas", "metas",
                           "pesaje_hoy", "despertar", "periodos"})


# ---- hogar_feed.manana's `pesaje_hoy` key (BODY-HOGAR-PESAJE-HOY-1) -----------------------------

class PesajeHoyTest(unittest.TestCase):
    def setUp(self):
        self.conn = _reset_db(self, "pesaje_hoy.db")

    def test_true_when_a_weight_is_stored_on_dia(self):
        db.set_metric(self.conn, "2026-11-15", "body_weight_kg", 80.0, "self", 1)
        self.conn.commit()
        out = hogar_feed.manana(self.conn, 1, date(2026, 11, 15), _AHORA)
        self.assertIs(out["pesaje_hoy"], True)

    def test_false_when_the_latest_weight_is_an_earlier_day(self):
        db.set_metric(self.conn, "2026-11-10", "body_weight_kg", 80.0, "self", 1)
        self.conn.commit()
        out = hogar_feed.manana(self.conn, 1, date(2026, 11, 15), _AHORA)
        self.assertIs(out["pesaje_hoy"], False)
        by_key = {f["metric_key"]: f for f in out["figuras"]}
        self.assertEqual(by_key["body_weight_kg"]["day"], "2026-11-10")

    def test_false_with_no_weight_at_all(self):
        out = hogar_feed.manana(self.conn, 1, date(2026, 11, 15), _AHORA)
        self.assertIs(out["pesaje_hoy"], False)

    def test_true_for_a_non_self_source_row_on_dia(self):
        db.set_metric(self.conn, "2026-11-15", "body_weight_kg", 79.5, "garmin", 1)
        self.conn.commit()
        out = hogar_feed.manana(self.conn, 1, date(2026, 11, 15), _AHORA)
        self.assertIs(out["pesaje_hoy"], True)

    def test_two_people_never_mix(self):
        self.conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'B')")
        db.set_metric(self.conn, "2026-11-15", "body_weight_kg", 80.0, "self", 2)
        self.conn.commit()
        out = hogar_feed.manana(self.conn, 1, date(2026, 11, 15), _AHORA)
        self.assertIs(out["pesaje_hoy"], False)

    def test_route_json_has_pesaje_hoy_as_a_json_boolean(self):
        from body import cuenta, dispositivo, web
        from fastapi.testclient import TestClient
        from unittest import mock as _mock
        import os as _os
        patcher_env = _mock.patch.dict(_os.environ, {cuenta.ISSUER_ENV: "https://fake-cuenta.test"})
        patcher_env.start()
        self.addCleanup(patcher_env.stop)
        key = dispositivo.crear(self.conn, 1, "PC", {"hogar:leer"})
        db.set_metric(self.conn, "2026-11-15", "body_weight_kg", 80.0, "self", 1)
        self.conn.commit()
        client = TestClient(web.app, follow_redirects=False)
        r = client.get("/api/hogar/manana?dia=2026-11-15", headers={"Authorization": f"Bearer {key}"})
        self.assertEqual(r.status_code, 200)
        self.assertIs(r.json()["pesaje_hoy"], True)


# ---- hogar_feed.manana's `despertar` key (BODY-HOGAR-DESPERTAR-1) ------------------------------

class DespertarTest(unittest.TestCase):
    def setUp(self):
        self.conn = _reset_db(self, "despertar.db")

    def _sleep(self, day="2026-11-15", end_local="2026-11-15T06:30:00", person_id=1):
        self.conn.execute(
            "INSERT INTO sleep_session (person_id, day, start_local, end_local) VALUES "
            "(?, ?, '2026-11-14T22:00:00', ?)", (person_id, day, end_local))
        self.conn.commit()

    def test_watch_end_only_hora_with_offset_fuente_reloj(self):
        self._sleep(end_local="2026-11-15T06:30:00")
        out = hogar_feed.manana(self.conn, 1, date(2026, 11, 15), _AHORA)
        self.assertEqual(out["despertar"], {"hora": "2026-11-15T06:30:00-05:00", "fuente": "reloj"})

    def test_confirmed_sueno_correction_wins_over_watch(self):
        self._sleep(end_local="2026-11-15T06:30:00")
        db.guardar_despertar_correccion(self.conn, 1, "2026-11-15", "sueno", "07:10",
                                         "despertar-real-v2", "persona")
        self.conn.commit()
        out = hogar_feed.manana(self.conn, 1, date(2026, 11, 15), _AHORA)
        self.assertEqual(out["despertar"], {"hora": "2026-11-15T07:10:00-05:00", "fuente": "persona"})

    def test_two_corrections_the_latest_wins(self):
        self._sleep(end_local="2026-11-15T06:30:00")
        db.guardar_despertar_correccion(self.conn, 1, "2026-11-15", "sueno", "07:00",
                                         "despertar-real-v2", "persona")
        db.guardar_despertar_correccion(self.conn, 1, "2026-11-15", "sueno", "07:20",
                                         "despertar-real-v2", "asistente")
        self.conn.commit()
        out = hogar_feed.manana(self.conn, 1, date(2026, 11, 15), _AHORA)
        self.assertEqual(out["despertar"], {"hora": "2026-11-15T07:20:00-05:00", "fuente": "asistente"})

    def test_levantado_correction_alone_never_changes_hora(self):
        self._sleep(end_local="2026-11-15T06:30:00")
        db.guardar_despertar_correccion(self.conn, 1, "2026-11-15", "levantado", "07:40",
                                         "despertar-real-v2", "persona")
        self.conn.commit()
        out = hogar_feed.manana(self.conn, 1, date(2026, 11, 15), _AHORA)
        self.assertEqual(out["despertar"], {"hora": "2026-11-15T06:30:00-05:00", "fuente": "reloj"})

    def test_no_sleep_row_both_null(self):
        out = hogar_feed.manana(self.conn, 1, date(2026, 11, 15), _AHORA)
        self.assertEqual(out["despertar"], {"hora": None, "fuente": None})

    def test_sleep_filed_under_another_day_never_leaks_in(self):
        self._sleep(day="2026-11-14", end_local="2026-11-14T06:30:00")
        out = hogar_feed.manana(self.conn, 1, date(2026, 11, 15), _AHORA)
        self.assertEqual(out["despertar"], {"hora": None, "fuente": None})

    def test_naive_stored_time_gets_the_persons_own_offset(self):
        self.conn.execute("UPDATE person SET timezone = 'America/Bogota' WHERE id = 1")
        self._sleep(end_local="2026-11-15T06:30:00")
        self.conn.commit()
        out = hogar_feed.manana(self.conn, 1, date(2026, 11, 15), _AHORA)
        self.assertEqual(out["despertar"]["hora"], "2026-11-15T06:30:00-05:00")

    def test_naive_stored_time_gets_a_different_persons_own_offset(self):
        self.conn.execute("UPDATE person SET timezone = 'Europe/Madrid' WHERE id = 1")
        self._sleep(end_local="2026-11-15T06:30:00")
        self.conn.commit()
        out = hogar_feed.manana(self.conn, 1, date(2026, 11, 15), _AHORA)
        self.assertEqual(out["despertar"]["hora"], "2026-11-15T06:30:00+01:00")

    def test_two_people_never_mix(self):
        self.conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'B')")
        self._sleep(end_local="2026-11-15T06:30:00", person_id=1)
        self._sleep(end_local="2026-11-15T07:45:00", person_id=2)
        self.conn.commit()
        out_a = hogar_feed.manana(self.conn, 1, date(2026, 11, 15), _AHORA)
        out_b = hogar_feed.manana(self.conn, 2, date(2026, 11, 15), _AHORA)
        self.assertEqual(out_a["despertar"]["hora"], "2026-11-15T06:30:00-05:00")
        self.assertEqual(out_b["despertar"]["hora"], "2026-11-15T07:45:00-05:00")

    def test_route_json_carries_despertar_as_object_with_both_members(self):
        self._sleep(end_local="2026-11-15T06:30:00")
        key = dispositivo.crear(self.conn, 1, "PC", {"hogar:leer"})
        patcher_env = mock.patch.dict(os.environ, {cuenta.ISSUER_ENV: "https://fake-cuenta.test"})
        patcher_env.start()
        self.addCleanup(patcher_env.stop)
        client = TestClient(web.app, follow_redirects=False)
        r = client.get("/api/hogar/manana?dia=2026-11-15", headers={"Authorization": f"Bearer {key}"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(set(r.json()["despertar"].keys()), {"hora", "fuente"})


# ---- hogar_feed.manana's `periodos` key (BODY-HOGAR-PERIODO-1) ---------------------------------

class PeriodosTest(unittest.TestCase):
    def setUp(self):
        self.conn = _reset_db(self, "periodos.db")

    def test_empty_list_when_none(self):
        out = hogar_feed.manana(self.conn, 1, date(2026, 11, 15), _AHORA)
        self.assertEqual(out["periodos"], [])

    def test_open_period_since_an_earlier_day_hasta_null(self):
        db.crear_periodo(self.conn, 1, "malestar", "2026-11-10")
        self.conn.commit()
        out = hogar_feed.manana(self.conn, 1, date(2026, 11, 15), _AHORA)
        self.assertEqual(out["periodos"], [
            {"tipo": "malestar", "desde": "2026-11-10", "hasta": None},
        ])

    def test_closed_period_ending_exactly_on_dia_is_included(self):
        db.crear_periodo(self.conn, 1, "malestar", "2026-11-10", "2026-11-15")
        self.conn.commit()
        out = hogar_feed.manana(self.conn, 1, date(2026, 11, 15), _AHORA)
        self.assertEqual(out["periodos"], [
            {"tipo": "malestar", "desde": "2026-11-10", "hasta": "2026-11-15"},
        ])

    def test_closed_period_ending_the_day_before_is_excluded(self):
        db.crear_periodo(self.conn, 1, "malestar", "2026-11-05", "2026-11-14")
        self.conn.commit()
        out = hogar_feed.manana(self.conn, 1, date(2026, 11, 15), _AHORA)
        self.assertEqual(out["periodos"], [])

    def test_period_starting_the_day_after_is_excluded(self):
        db.crear_periodo(self.conn, 1, "viaje", "2026-11-16")
        self.conn.commit()
        out = hogar_feed.manana(self.conn, 1, date(2026, 11, 15), _AHORA)
        self.assertEqual(out["periodos"], [])

    def test_two_overlapping_kinds_both_present_in_sort_order(self):
        db.crear_periodo(self.conn, 1, "lesion", "2026-11-12")
        db.crear_periodo(self.conn, 1, "malestar", "2026-11-14")
        self.conn.commit()
        out = hogar_feed.manana(self.conn, 1, date(2026, 11, 15), _AHORA)
        self.assertEqual(out["periodos"], [
            {"tipo": "malestar", "desde": "2026-11-14", "hasta": None},
            {"tipo": "lesion", "desde": "2026-11-12", "hasta": None},
        ])

    def test_same_kind_ordered_by_start_day_descending(self):
        db.crear_periodo(self.conn, 1, "viaje", "2026-11-10")
        db.crear_periodo(self.conn, 1, "viaje", "2026-11-13")
        self.conn.commit()
        out = hogar_feed.manana(self.conn, 1, date(2026, 11, 15), _AHORA)
        self.assertEqual([p["desde"] for p in out["periodos"]], ["2026-11-13", "2026-11-10"])

    def test_note_and_zonas_never_appear(self):
        db.crear_periodo(self.conn, 1, "lesion", "2026-11-10", note="ZZ-NOTA-PRIVADA",
                          zonas=["hombro"])
        self.conn.commit()
        out = hogar_feed.manana(self.conn, 1, date(2026, 11, 15), _AHORA)
        self.assertEqual(out["periodos"], [
            {"tipo": "lesion", "desde": "2026-11-10", "hasta": None},
        ])
        for p in out["periodos"]:
            self.assertEqual(set(p.keys()), {"tipo", "desde", "hasta"})
        self.assertNotIn("ZZ-NOTA-PRIVADA", json.dumps(out["periodos"]))

    def test_two_people_never_mix(self):
        self.conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'B')")
        db.crear_periodo(self.conn, 1, "malestar", "2026-11-10")
        db.crear_periodo(self.conn, 2, "viaje", "2026-11-10")
        self.conn.commit()
        out = hogar_feed.manana(self.conn, 1, date(2026, 11, 15), _AHORA)
        self.assertEqual(out["periodos"], [
            {"tipo": "malestar", "desde": "2026-11-10", "hasta": None},
        ])

    def test_route_json_carries_periodos_as_a_list(self):
        db.crear_periodo(self.conn, 1, "malestar", "2026-11-10")
        self.conn.commit()
        key = dispositivo.crear(self.conn, 1, "PC", {"hogar:leer"})
        patcher_env = mock.patch.dict(os.environ, {cuenta.ISSUER_ENV: "https://fake-cuenta.test"})
        patcher_env.start()
        self.addCleanup(patcher_env.stop)
        client = TestClient(web.app, follow_redirects=False)
        r = client.get("/api/hogar/manana?dia=2026-11-15", headers={"Authorization": f"Bearer {key}"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["periodos"], [
            {"tipo": "malestar", "desde": "2026-11-10", "hasta": None},
        ])


# ---- hogar_feed.manana's `plan_bloque` key (BODY-HOGAR-PLAN-RANGO-1) ----------------------------

class PlanBloqueTest(unittest.TestCase):
    def setUp(self):
        self.conn = _reset_db(self, "plan_bloque.db")

    def _goal(self, deadline: str, start_day: str = "2026-11-01") -> int:
        gid = goals.propose(self.conn, 1, "ZZ-HORIZONTE", start_day, kind="milestone", deadline=deadline)
        goals.activate(self.conn, gid)
        self.conn.commit()
        return gid

    def test_horizon_40_days_out_covers_dia_to_deadline_rows_in_order(self):
        dia = date(2026, 11, 15)
        deadline = (dia + timedelta(days=40)).isoformat()
        self._goal(deadline)
        self.conn.execute(
            "INSERT INTO plan (person_id, day, time, title, status) VALUES (1, '2026-11-16', '07:00', "
            "'ZZ-SEGUNDO', 'proposed')")
        self.conn.execute(
            "INSERT INTO plan (person_id, day, time, title, status) VALUES (1, '2026-11-15', '18:00', "
            "'ZZ-PRIMERO', 'proposed')")
        self.conn.execute(
            "INSERT INTO plan (person_id, day, time, title, status) VALUES (1, ?, '09:00', 'ZZ-FUERA', "
            "'proposed')", ((dia + timedelta(days=41)).isoformat(),))
        self.conn.commit()
        out = hogar_feed.manana(self.conn, 1, dia, _AHORA)
        bloque = out["plan_bloque"]
        self.assertEqual(bloque["desde"], dia.isoformat())
        self.assertEqual(bloque["hasta"], deadline)
        self.assertEqual(bloque["hasta_por"], "horizonte")
        self.assertEqual([f["title"] for f in bloque["filas"]], ["ZZ-PRIMERO", "ZZ-SEGUNDO"])
        self.assertEqual(set(bloque["filas"][0].keys()),
                          {"id", "day", "time", "title", "status", "ejercicios", "nota_sesion"})

    def test_no_horizon_defaults_to_dia_plus_27_28_dias(self):
        dia = date(2026, 11, 15)
        out = hogar_feed.manana(self.conn, 1, dia, _AHORA)
        bloque = out["plan_bloque"]
        self.assertEqual(bloque["desde"], dia.isoformat())
        self.assertEqual(bloque["hasta"], (dia + timedelta(days=27)).isoformat())
        self.assertEqual(bloque["hasta_por"], "28_dias")
        self.assertEqual(bloque["filas"], [])

    def test_deadline_already_past_is_28_dias(self):
        dia = date(2026, 11, 15)
        self._goal("2026-11-10", start_day="2026-10-01")
        out = hogar_feed.manana(self.conn, 1, dia, _AHORA)
        bloque = out["plan_bloque"]
        self.assertEqual(bloque["hasta_por"], "28_dias")
        self.assertEqual(bloque["hasta"], (dia + timedelta(days=27)).isoformat())

    def test_deadline_500_days_out_is_cut_at_366_counting_dia(self):
        dia = date(2026, 11, 15)
        self._goal((dia + timedelta(days=500)).isoformat())
        out = hogar_feed.manana(self.conn, 1, dia, _AHORA)
        bloque = out["plan_bloque"]
        self.assertEqual(bloque["hasta_por"], "horizonte")
        self.assertEqual(bloque["hasta"], (dia + timedelta(days=hogar_feed.MAX_SERIE_DIAS - 1)).isoformat())

    def test_another_persons_plan_rows_never_appear(self):
        dia = date(2026, 11, 15)
        self.conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'B')")
        self.conn.execute(
            "INSERT INTO plan (person_id, day, time, title, status) VALUES (2, '2026-11-16', '07:00', "
            "'ZZB-AJENO', 'proposed')")
        self.conn.commit()
        out = hogar_feed.manana(self.conn, 1, dia, _AHORA)
        titles = {f["title"] for f in out["plan_bloque"]["filas"]}
        self.assertNotIn("ZZB-AJENO", titles)

    def test_plan_key_unchanged_byte_for_byte_with_plan_bloque_present(self):
        dia = date(2026, 11, 15)
        self._goal((dia + timedelta(days=40)).isoformat())
        self.conn.execute(
            "INSERT INTO plan (person_id, day, time, title, status) VALUES (1, '2026-11-15', '18:00', "
            "'ZZ-HOY', 'proposed')")
        self.conn.execute(
            "INSERT INTO plan (person_id, day, time, title, status) VALUES (1, '2026-11-20', '07:00', "
            "'ZZ-FUERA-DE-PLAN', 'proposed')")
        self.conn.commit()
        out = hogar_feed.manana(self.conn, 1, dia, _AHORA)
        plan_id = out["plan"][0]["id"]
        self.assertEqual(out["plan"], [
            {"id": plan_id, "day": "2026-11-15", "time": "18:00", "title": "ZZ-HOY",
             "status": "proposed", "ejercicios": None, "nota_sesion": None},
        ])

    def test_plan_bloque_filas_cost_does_not_grow_with_row_count(self):
        dia = date(2026, 11, 15)
        self._goal((dia + timedelta(days=40)).isoformat())
        uno = self._contar_statements(lambda: hogar_feed.manana(self.conn, 1, dia, _AHORA))
        for i in range(5):
            self.conn.execute(
                "INSERT INTO plan (person_id, day, time, title, status) VALUES (1, ?, '07:00', "
                "'ZZ-MAS', 'proposed')", ((dia + timedelta(days=i + 2)).isoformat(),))
        self.conn.commit()
        varios = self._contar_statements(lambda: hogar_feed.manana(self.conn, 1, dia, _AHORA))
        self.assertEqual(uno, varios,
                          f"plan_bloque's cost grew with row count: {uno} vs {varios}")

    def _contar_statements(self, llamada) -> int:
        """Same direct-trace technique as MetasTest's own helper below -- `contar_sql` cannot trace
        `self.conn`, already open before it starts."""
        contador = {"n": 0}
        self.conn.set_trace_callback(lambda sql: contador.__setitem__("n", contador["n"] + 1))
        try:
            llamada()
        finally:
            self.conn.set_trace_callback(None)
        return contador["n"]


# ---- hogar_feed.manana's `metas` key (BODY-HOGAR-METAS-INGESTA-1 ruling 1) ----------------------

class MetasTest(unittest.TestCase):
    def setUp(self):
        self.conn = _reset_db(self, "metas.db")

    def test_empty_list_when_no_targets(self):
        out = hogar_feed.manana(self.conn, 1, date(2026, 11, 15), _AHORA)
        self.assertEqual(out["metas"], [])

    def test_key_always_present_even_with_no_targets(self):
        out = hogar_feed.manana(self.conn, 1, date(2026, 11, 15), _AHORA)
        self.assertIn("metas", out)

    def test_absolute_al_menos_with_two_intake_entries(self):
        self.conn.execute(
            "INSERT INTO nutrient_target (person_id, metric_key, start_day, kind, amount, sentido, "
            "created_at) VALUES (1, 'protein_g', '2026-11-01', 'absolute', 130.0, 'al_menos', "
            "'2026-11-01T00:00:00')")
        self.conn.commit()
        db.registrar_ingesta(self.conn, 1, "2026-11-15", "protein_g", 40.0, True)
        db.registrar_ingesta(self.conn, 1, "2026-11-15", "protein_g", 30.0, True)
        out = hogar_feed.manana(self.conn, 1, date(2026, 11, 15), _AHORA)
        self.assertEqual(out["metas"], [
            {"metric_key": "protein_g", "unidad": "g", "sentido": "al_menos", "kind": "absolute",
             "amount": 130.0, "objetivo": 130.0, "falta_peso": False, "desde": "2026-11-01",
             "total": 70.0, "registros": 2, "restante": 60.0},
        ])

    def test_per_kg_with_a_recent_weight_is_resolved(self):
        self.conn.execute(
            "INSERT INTO nutrient_target (person_id, metric_key, start_day, kind, amount, sentido, "
            "created_at) VALUES (1, 'protein_g', '2026-11-01', 'per_kg', 1.6, 'al_menos', "
            "'2026-11-01T00:00:00')")
        self.conn.commit()
        db.set_metric(self.conn, "2026-11-12", "body_weight_kg", 80.0, "self", 1)
        self.conn.commit()
        out = hogar_feed.manana(self.conn, 1, date(2026, 11, 15), _AHORA)
        self.assertEqual(out["metas"], [
            {"metric_key": "protein_g", "unidad": "g", "sentido": "al_menos", "kind": "per_kg",
             "amount": 1.6, "objetivo": 128.0, "falta_peso": False, "desde": "2026-11-01",
             "total": 0.0, "registros": 0, "restante": 128.0},
        ])

    def test_per_kg_without_a_recent_weight_is_an_honest_gap(self):
        self.conn.execute(
            "INSERT INTO nutrient_target (person_id, metric_key, start_day, kind, amount, sentido, "
            "created_at) VALUES (1, 'protein_g', '2026-11-01', 'per_kg', 1.6, 'al_menos', "
            "'2026-11-01T00:00:00')")
        self.conn.commit()
        out = hogar_feed.manana(self.conn, 1, date(2026, 11, 15), _AHORA)
        self.assertEqual(out["metas"], [
            {"metric_key": "protein_g", "unidad": "g", "sentido": "al_menos", "kind": "per_kg",
             "amount": 1.6, "objetivo": None, "falta_peso": True, "desde": "2026-11-01",
             "total": 0.0, "registros": 0, "restante": None},
        ])

    def test_como_maximo_over_the_limit_is_a_negative_restante(self):
        self.conn.execute(
            "INSERT INTO nutrient_target (person_id, metric_key, start_day, kind, amount, sentido, "
            "created_at) VALUES (1, 'caffeine_mg', '2026-11-01', 'absolute', 400.0, 'como_maximo', "
            "'2026-11-01T00:00:00')")
        self.conn.commit()
        db.registrar_ingesta(self.conn, 1, "2026-11-15", "caffeine_mg", 500.0, True)
        out = hogar_feed.manana(self.conn, 1, date(2026, 11, 15), _AHORA)
        self.assertEqual(out["metas"], [
            {"metric_key": "caffeine_mg", "unidad": "mg", "sentido": "como_maximo", "kind": "absolute",
             "amount": 400.0, "objetivo": 400.0, "falta_peso": False, "desde": "2026-11-01",
             "total": 500.0, "registros": 1, "restante": -100.0},
        ])

    def test_an_off_target_never_appears(self):
        self.conn.execute(
            "INSERT INTO nutrient_target (person_id, metric_key, start_day, kind, amount, sentido, "
            "created_at) VALUES (1, 'protein_g', '2026-11-01', 'off', NULL, 'al_menos', "
            "'2026-11-01T00:00:00')")
        self.conn.commit()
        out = hogar_feed.manana(self.conn, 1, date(2026, 11, 15), _AHORA)
        self.assertEqual(out["metas"], [])

    def test_a_target_starting_after_dia_never_appears(self):
        self.conn.execute(
            "INSERT INTO nutrient_target (person_id, metric_key, start_day, kind, amount, sentido, "
            "created_at) VALUES (1, 'protein_g', '2026-11-20', 'absolute', 130.0, 'al_menos', "
            "'2026-11-01T00:00:00')")
        self.conn.commit()
        out = hogar_feed.manana(self.conn, 1, date(2026, 11, 15), _AHORA)
        self.assertEqual(out["metas"], [])

    def test_another_persons_targets_never_present(self):
        self.conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'B')")
        self.conn.execute(
            "INSERT INTO nutrient_target (person_id, metric_key, start_day, kind, amount, sentido, "
            "created_at) VALUES (2, 'protein_g', '2026-11-01', 'absolute', 130.0, 'al_menos', "
            "'2026-11-01T00:00:00')")
        self.conn.commit()
        out = hogar_feed.manana(self.conn, 1, date(2026, 11, 15), _AHORA)
        self.assertEqual(out["metas"], [])

    def test_ordered_by_metric_key(self):
        for key, start in (("water_ml", "2026-11-01"), ("caffeine_mg", "2026-11-01")):
            self.conn.execute(
                "INSERT INTO nutrient_target (person_id, metric_key, start_day, kind, amount, sentido, "
                "created_at) VALUES (1, ?, ?, 'absolute', 100.0, 'al_menos', '2026-11-01T00:00:00')",
                (key, start))
        self.conn.commit()
        out = hogar_feed.manana(self.conn, 1, date(2026, 11, 15), _AHORA)
        self.assertEqual([m["metric_key"] for m in out["metas"]], ["caffeine_mg", "water_ml"])

    def test_cost_does_not_grow_with_the_number_of_targets(self):
        self.conn.execute(
            "INSERT INTO nutrient_target (person_id, metric_key, start_day, kind, amount, sentido, "
            "created_at) VALUES (1, 'protein_g', '2026-11-01', 'absolute', 130.0, 'al_menos', "
            "'2026-11-01T00:00:00')")
        self.conn.commit()
        uno = self._contar_statements(
            lambda: hogar_feed.manana(self.conn, 1, date(2026, 11, 15), _AHORA))
        for key in ("caffeine_mg", "water_ml"):
            self.conn.execute(
                "INSERT INTO nutrient_target (person_id, metric_key, start_day, kind, amount, sentido, "
                "created_at) VALUES (1, ?, '2026-11-01', 'absolute', 100.0, 'al_menos', "
                "'2026-11-01T00:00:00')", (key,))
        self.conn.commit()
        tres = self._contar_statements(
            lambda: hogar_feed.manana(self.conn, 1, date(2026, 11, 15), _AHORA))
        self.assertEqual(uno, tres,
                          f"one target vs three cost different statement counts: {uno} vs {tres}")

    def _contar_statements(self, llamada) -> int:
        """`contar_sql` (tests/_rutas.py) only traces a connection opened AFTER it starts, so it
        cannot measure `self.conn` -- this file's fixture connection, already open. Same trace
        callback, applied directly to the one connection this test actually calls through."""
        contador = {"n": 0}
        self.conn.set_trace_callback(lambda sql: contador.__setitem__("n", contador["n"] + 1))
        try:
            llamada()
        finally:
            self.conn.set_trace_callback(None)
        return contador["n"]


# ---- hogar_feed.manana's `comidas` key (BODY-HOGAR-ESCRIBE-2 ruling 3) --------------------------

class ComidasTest(unittest.TestCase):
    def setUp(self):
        self.conn = _reset_db(self, "comidas.db")

    def _comida(self, day="2026-11-15", ts_local=None, momento=None):
        self.conn.execute(
            "INSERT INTO comida (person_id, day, ts_local, descripcion, created_at, updated_at, momento) "
            "VALUES (1, ?, ?, 'x', '2026-11-15T00:00:00', '2026-11-15T00:00:00', ?)",
            (day, ts_local, momento))
        self.conn.commit()

    def test_momentos_are_the_defaults_when_the_person_has_none_of_their_own(self):
        out = hogar_feed.manana(self.conn, 1, date(2026, 11, 15), datetime(2026, 11, 15, 12, 0))
        self.assertEqual(out["comidas"]["momentos"], [
            {"clave": "desayuno", "desde_hora": 5, "hasta_hora": 11, "esperado": 1},
            {"clave": "almuerzo", "desde_hora": 11, "hasta_hora": 16, "esperado": 1},
            {"clave": "merienda", "desde_hora": 16, "hasta_hora": 19, "esperado": 0},
            {"clave": "cena", "desde_hora": 19, "hasta_hora": 23, "esperado": 1},
        ])

    def test_before_desayunos_desde_hora_today_nothing_missing(self):
        out = hogar_feed.manana(self.conn, 1, date(2026, 11, 15), datetime(2026, 11, 15, 4, 59))
        self.assertEqual(out["comidas"]["faltan"], [])

    def test_at_desayunos_desde_hora_today_it_is_already_missing(self):
        out = hogar_feed.manana(self.conn, 1, date(2026, 11, 15), datetime(2026, 11, 15, 5, 0))
        self.assertEqual(out["comidas"]["faltan"], ["desayuno"])

    def test_after_cenas_desde_hora_today_every_unlogged_esperado_is_missing(self):
        out = hogar_feed.manana(self.conn, 1, date(2026, 11, 15), datetime(2026, 11, 15, 20, 0))
        self.assertEqual(out["comidas"]["faltan"], ["desayuno", "almuerzo", "cena"])

    def test_a_past_day_every_esperado_missing_regardless_of_hour(self):
        out = hogar_feed.manana(self.conn, 1, date(2026, 11, 10), datetime(2026, 11, 15, 0, 0))
        self.assertEqual(out["comidas"]["faltan"], ["desayuno", "almuerzo", "cena"])

    def test_a_future_day_nothing_missing(self):
        out = hogar_feed.manana(self.conn, 1, date(2026, 11, 20), datetime(2026, 11, 15, 23, 0))
        self.assertEqual(out["comidas"]["faltan"], [])

    def test_a_meal_with_its_own_stored_momento(self):
        self._comida(ts_local="2026-11-15T07:00:00", momento="desayuno")
        out = hogar_feed.manana(self.conn, 1, date(2026, 11, 15), datetime(2026, 11, 15, 20, 0))
        self.assertEqual(out["comidas"]["registradas"], [{"momento": "desayuno", "ts_local": "2026-11-15T07:00:00"}])
        self.assertEqual(out["comidas"]["faltan"], ["almuerzo", "cena"])

    def test_a_meal_with_its_momento_derived_from_ts_local(self):
        self._comida(ts_local="2026-11-15T12:00:00")
        out = hogar_feed.manana(self.conn, 1, date(2026, 11, 15), datetime(2026, 11, 15, 20, 0))
        self.assertEqual(out["comidas"]["registradas"], [{"momento": "almuerzo", "ts_local": "2026-11-15T12:00:00"}])
        self.assertEqual(out["comidas"]["faltan"], ["desayuno", "cena"])

    def test_a_meal_with_neither_stored_nor_derivable_momento_is_null(self):
        self._comida(ts_local=None)
        out = hogar_feed.manana(self.conn, 1, date(2026, 11, 15), datetime(2026, 11, 15, 20, 0))
        self.assertEqual(out["comidas"]["registradas"], [{"momento": None, "ts_local": None}])
        self.assertEqual(out["comidas"]["faltan"], ["desayuno", "almuerzo", "cena"])

    def test_a_person_with_custom_moments(self):
        self.conn.execute(
            "INSERT INTO momento_comida (person_id, clave, desde_hora, hasta_hora, esperado, orden) "
            "VALUES (1, 'brunch', 9, 13, 1, 1)")
        self.conn.commit()
        out = hogar_feed.manana(self.conn, 1, date(2026, 11, 15), datetime(2026, 11, 15, 14, 0))
        self.assertEqual(out["comidas"]["momentos"], [{"clave": "brunch", "desde_hora": 9, "hasta_hora": 13,
                                                        "esperado": 1}])
        self.assertEqual(out["comidas"]["faltan"], ["brunch"])

    def test_no_description_or_nutrient_leaks_into_registradas(self):
        self._comida(ts_local="2026-11-15T07:00:00", momento="desayuno")
        out = hogar_feed.manana(self.conn, 1, date(2026, 11, 15), datetime(2026, 11, 15, 20, 0))
        self.assertEqual(set(out["comidas"]["registradas"][0].keys()), {"momento", "ts_local"})

    def test_another_persons_meal_never_leaks_in(self):
        self.conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'B')")
        self.conn.execute(
            "INSERT INTO comida (person_id, day, ts_local, descripcion, created_at, updated_at, momento) "
            "VALUES (2, '2026-11-15', '2026-11-15T07:00:00', 'x', '2026-11-15T00:00:00', "
            "'2026-11-15T00:00:00', 'desayuno')")
        self.conn.commit()
        out = hogar_feed.manana(self.conn, 1, date(2026, 11, 15), datetime(2026, 11, 15, 20, 0))
        self.assertEqual(out["comidas"]["registradas"], [])
        self.assertEqual(out["comidas"]["faltan"], ["desayuno", "almuerzo", "cena"])


# ---- hogar_feed.serie, no HTTP ------------------------------------------------------------------

class SerieTest(unittest.TestCase):
    def setUp(self):
        self.conn = _reset_db(self, "serie.db")
        db.set_metric(self.conn, "2026-11-01", "resting_hr", 58.0, "garmin", 1)
        db.set_metric(self.conn, "2026-11-02", "resting_hr", 57.0, "garmin", 1)
        self.conn.commit()

    def test_puntos_carry_value_and_kind(self):
        out = hogar_feed.serie(self.conn, 1, "resting_hr", "2026-11-01", "2026-11-02")
        self.assertEqual(out, {"metric_key": "resting_hr", "puntos": [
            {"day": "2026-11-01", "value": 58.0, "kind": "measured"},
            {"day": "2026-11-02", "value": 57.0, "kind": "measured"},
        ]})

    def test_unknown_metric_key_raises(self):
        with self.assertRaises(hogar_feed.MetricDesconocida):
            hogar_feed.serie(self.conn, 1, "zz_no_existe", "2026-11-01", "2026-11-02")

    def test_366_days_ok(self):
        out = hogar_feed.serie(self.conn, 1, "resting_hr", "2026-01-01", "2027-01-01")
        self.assertEqual(out["metric_key"], "resting_hr")

    def test_367_days_raises(self):
        with self.assertRaises(hogar_feed.RangoDemasiadoLargo):
            hogar_feed.serie(self.conn, 1, "resting_hr", "2026-01-01", "2027-01-02")


# ---- hogar_feed.turnos / turnos_rango, no HTTP --------------------------------------------------

class TurnosTest(unittest.TestCase):
    def setUp(self):
        self.conn = _reset_db(self, "turnos.db")
        self.conn.execute(
            "INSERT INTO shift (person_id, day, kind, code, start_local, end_local) VALUES "
            "(1, '2026-11-10', 'night', 'N1', '2026-11-10T22:00:00', '2026-11-11T06:00:00')")
        self.conn.execute(
            "INSERT INTO shift (person_id, day, kind, code, start_local, end_local) VALUES "
            "(1, '2026-11-12', 'off', NULL, NULL, NULL)")
        self.conn.execute(
            "INSERT INTO shift (person_id, day, kind, code, start_local, end_local) VALUES "
            "(1, '2026-11-15', 'morning', 'M1', '2026-11-15T06:00:00', '2026-11-15T14:00:00')")
        self.conn.commit()

    def test_range_returns_rows_in_range_ordered(self):
        out = hogar_feed.turnos(self.conn, 1, "2026-11-10", "2026-11-12")
        self.assertEqual(out, {"desde": "2026-11-10", "hasta": "2026-11-12", "turnos": [
            {"day": "2026-11-10", "kind": "night", "code": "N1",
             "start_local": "2026-11-10T22:00:00", "end_local": "2026-11-11T06:00:00"},
            {"day": "2026-11-12", "kind": "off", "code": None, "start_local": None, "end_local": None},
        ]})

    def test_no_shift_in_range_is_empty_list_not_an_error(self):
        out = hogar_feed.turnos(self.conn, 1, "2026-01-01", "2026-01-02")
        self.assertEqual(out["turnos"], [])

    def test_ordering_by_day_then_start_local_nulls_first(self):
        self.conn.execute(
            "INSERT INTO shift (person_id, day, kind, code, start_local, end_local) VALUES "
            "(1, '2026-11-15', 'off', 'LATER', NULL, NULL)")
        self.conn.commit()
        out = hogar_feed.turnos_rango(self.conn, 1, "2026-11-15", "2026-11-15")
        self.assertEqual([t["code"] for t in out], ["LATER", "M1"])

    def test_366_days_ok_367_days_raises(self):
        out = hogar_feed.turnos(self.conn, 1, "2026-01-01", "2027-01-01")
        self.assertEqual(out["desde"], "2026-01-01")
        with self.assertRaises(hogar_feed.RangoDemasiadoLargo):
            hogar_feed.turnos(self.conn, 1, "2026-01-01", "2027-01-02")


# ---- the two routes, hosted mode, device-key auth -----------------------------------------------

class DeviceRoutesTestCase(unittest.TestCase):
    def setUp(self):
        self.conn = _reset_db(self, "routes.db")
        self.conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'B')")
        self.conn.commit()
        patcher_env = mock.patch.dict(os.environ, {cuenta.ISSUER_ENV: "https://fake-cuenta.test"})
        patcher_env.start()
        self.addCleanup(patcher_env.stop)
        self.client = TestClient(web.app, follow_redirects=False)


class ApiHogarAuthTest(DeviceRoutesTestCase):
    def test_manana_no_header_401(self):
        r = self.client.get("/api/hogar/manana")
        self.assertEqual(r.status_code, 401)

    def test_serie_no_header_401(self):
        r = self.client.get("/api/hogar/serie?metric_key=resting_hr&desde=2026-11-01&hasta=2026-11-02")
        self.assertEqual(r.status_code, 401)

    def test_manana_wrong_scope_403(self):
        key = dispositivo.crear(self.conn, 1, "sin alcance", {"vida:leer"})
        r = self.client.get("/api/hogar/manana", headers={"Authorization": f"Bearer {key}"})
        self.assertEqual(r.status_code, 403)

    def test_serie_wrong_scope_403(self):
        key = dispositivo.crear(self.conn, 1, "sin alcance", {"vida:leer"})
        r = self.client.get("/api/hogar/serie?metric_key=resting_hr&desde=2026-11-01&hasta=2026-11-02",
                             headers={"Authorization": f"Bearer {key}"})
        self.assertEqual(r.status_code, 403)

    def test_revoked_key_401(self):
        key = dispositivo.crear(self.conn, 1, "PC", {"hogar:leer"})
        row = self.conn.execute("SELECT id FROM dispositivo WHERE person_id = 1").fetchone()
        dispositivo.revocar(self.conn, 1, row["id"])
        r = self.client.get("/api/hogar/manana", headers={"Authorization": f"Bearer {key}"})
        self.assertEqual(r.status_code, 401)


class ApiHogarMananaTest(DeviceRoutesTestCase):
    def setUp(self):
        super().setUp()
        self.key = dispositivo.crear(self.conn, 1, "PC", {"hogar:leer"})

    def test_returns_every_metric_no_store(self):
        db.set_metric(self.conn, "2026-11-10", "resting_hr", 58.0, "garmin", 1)
        db.set_metric(self.conn, "2026-11-11", "hrv_last_night", 60.0, "garmin", 1)
        self.conn.commit()
        r = self.client.get("/api/hogar/manana?dia=2026-11-15", headers={"Authorization": f"Bearer {self.key}"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers.get("cache-control"), "no-store")
        out = r.json()
        self.assertEqual(out["dia"], "2026-11-15")
        keys = {f["metric_key"] for f in out["figuras"]}
        self.assertIn("resting_hr", keys)
        self.assertIn("hrv_last_night", keys)
        self.assertIsNone(out["horizonte"])

    def test_bad_dia_400(self):
        r = self.client.get("/api/hogar/manana?dia=not-a-date", headers={"Authorization": f"Bearer {self.key}"})
        self.assertEqual(r.status_code, 400)

    def test_default_dia_is_the_routes_own_local_clock(self):
        with mock.patch.object(comun, "_today_local", return_value=date(2026, 11, 20)):
            r = self.client.get("/api/hogar/manana", headers={"Authorization": f"Bearer {self.key}"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["dia"], "2026-11-20")


class ApiHogarSerieRouteTest(DeviceRoutesTestCase):
    def setUp(self):
        super().setUp()
        self.key = dispositivo.crear(self.conn, 1, "PC", {"hogar:leer"})
        db.set_metric(self.conn, "2026-11-01", "resting_hr", 58.0, "garmin", 1)
        db.set_metric(self.conn, "2026-11-02", "resting_hr", 57.0, "garmin", 1)
        self.conn.commit()

    def _get(self, metric_key="resting_hr", desde="2026-11-01", hasta="2026-11-02"):
        return self.client.get(f"/api/hogar/serie?metric_key={metric_key}&desde={desde}&hasta={hasta}",
                                headers={"Authorization": f"Bearer {self.key}"})

    def test_returns_points_no_store(self):
        r = self._get()
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers.get("cache-control"), "no-store")
        out = r.json()
        self.assertEqual(out["metric_key"], "resting_hr")
        self.assertEqual([p["value"] for p in out["puntos"]], [58.0, 57.0])

    def test_unknown_metric_key_404(self):
        r = self._get(metric_key="zz_no_existe")
        self.assertEqual(r.status_code, 404)

    def test_366_days_ok_367_days_400(self):
        r_ok = self._get(desde="2026-01-01", hasta="2027-01-01")
        self.assertEqual(r_ok.status_code, 200)
        r_over = self._get(desde="2026-01-01", hasta="2027-01-02")
        self.assertEqual(r_over.status_code, 400)

    def test_hasta_before_desde_400(self):
        r = self._get(desde="2026-11-02", hasta="2026-11-01")
        self.assertEqual(r.status_code, 400)


class ApiHogarTurnosRouteTest(DeviceRoutesTestCase):
    def setUp(self):
        super().setUp()
        self.key = dispositivo.crear(self.conn, 1, "PC", {"hogar:leer"})
        self.conn.execute(
            "INSERT INTO shift (person_id, day, kind, code, start_local, end_local) VALUES "
            "(1, '2026-11-10', 'night', 'N1', '2026-11-10T22:00:00', '2026-11-11T06:00:00')")
        self.conn.commit()

    def _get(self, desde="2026-11-01", hasta="2026-11-20"):
        return self.client.get(f"/api/hogar/turnos?desde={desde}&hasta={hasta}",
                                headers={"Authorization": f"Bearer {self.key}"})

    def test_returns_turnos_no_store(self):
        r = self._get()
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers.get("cache-control"), "no-store")
        out = r.json()
        self.assertEqual(out["desde"], "2026-11-01")
        self.assertEqual(out["hasta"], "2026-11-20")
        self.assertEqual(len(out["turnos"]), 1)

    def test_no_range_is_empty_list_not_an_error(self):
        r = self._get(desde="2020-01-01", hasta="2020-01-02")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["turnos"], [])

    def test_bad_date_400(self):
        r = self._get(desde="not-a-date")
        self.assertEqual(r.status_code, 400)

    def test_hasta_before_desde_400(self):
        r = self._get(desde="2026-11-20", hasta="2026-11-01")
        self.assertEqual(r.status_code, 400)

    def test_366_days_ok_367_days_400(self):
        r_ok = self._get(desde="2026-01-01", hasta="2027-01-01")
        self.assertEqual(r_ok.status_code, 200)
        r_over = self._get(desde="2026-01-01", hasta="2027-01-02")
        self.assertEqual(r_over.status_code, 400)

    def test_no_header_401(self):
        r = self.client.get("/api/hogar/turnos?desde=2026-11-01&hasta=2026-11-02")
        self.assertEqual(r.status_code, 401)

    def test_wrong_scope_403(self):
        key = dispositivo.crear(self.conn, 1, "sin alcance", {"vida:leer"})
        r = self.client.get("/api/hogar/turnos?desde=2026-11-01&hasta=2026-11-02",
                             headers={"Authorization": f"Bearer {key}"})
        self.assertEqual(r.status_code, 403)

    def test_revoked_key_401(self):
        key = dispositivo.crear(self.conn, 1, "PC2", {"hogar:leer"})
        row = self.conn.execute(
            "SELECT id FROM dispositivo WHERE person_id = 1 AND nombre = 'PC2'").fetchone()
        dispositivo.revocar(self.conn, 1, row["id"])
        r = self.client.get("/api/hogar/turnos?desde=2026-11-01&hasta=2026-11-02",
                             headers={"Authorization": f"Bearer {key}"})
        self.assertEqual(r.status_code, 401)


# ---- another person's data never returned ------------------------------------------------------

class PersonaFugaTest(DeviceRoutesTestCase):
    def setUp(self):
        super().setUp()
        db.set_metric(self.conn, "2026-11-10", "resting_hr", 58.0, "garmin", 1)
        db.set_metric(self.conn, "2026-11-10", "resting_hr", 70.0, "garmin", 2)
        self.key_a = dispositivo.crear(self.conn, 1, "PC A", {"hogar:leer"})
        self.key_b = dispositivo.crear(self.conn, 2, "PC B", {"hogar:leer"})
        self.conn.commit()

    def test_manana_only_returns_the_keys_own_person(self):
        r_a = self.client.get("/api/hogar/manana?dia=2026-11-15", headers={"Authorization": f"Bearer {self.key_a}"})
        r_b = self.client.get("/api/hogar/manana?dia=2026-11-15", headers={"Authorization": f"Bearer {self.key_b}"})
        val_a = next(f["value"] for f in r_a.json()["figuras"] if f["metric_key"] == "resting_hr")
        val_b = next(f["value"] for f in r_b.json()["figuras"] if f["metric_key"] == "resting_hr")
        self.assertEqual(val_a, 58.0)
        self.assertEqual(val_b, 70.0)

    def test_serie_only_returns_the_keys_own_person(self):
        r_a = self.client.get(
            "/api/hogar/serie?metric_key=resting_hr&desde=2026-11-10&hasta=2026-11-10",
            headers={"Authorization": f"Bearer {self.key_a}"})
        self.assertEqual(r_a.json()["puntos"][0]["value"], 58.0)

    def test_turnos_route_only_returns_the_keys_own_person(self):
        self.conn.execute(
            "INSERT INTO shift (person_id, day, kind, code, start_local, end_local) VALUES "
            "(1, '2026-11-10', 'night', 'ZZA-TURNO', '2026-11-10T22:00:00', '2026-11-11T06:00:00')")
        self.conn.execute(
            "INSERT INTO shift (person_id, day, kind, code, start_local, end_local) VALUES "
            "(2, '2026-11-10', 'night', 'ZZB-TURNO', '2026-11-10T22:00:00', '2026-11-11T06:00:00')")
        self.conn.commit()
        r_a = self.client.get("/api/hogar/turnos?desde=2026-11-10&hasta=2026-11-10",
                               headers={"Authorization": f"Bearer {self.key_a}"})
        r_b = self.client.get("/api/hogar/turnos?desde=2026-11-10&hasta=2026-11-10",
                               headers={"Authorization": f"Bearer {self.key_b}"})
        self.assertEqual([t["code"] for t in r_a.json()["turnos"]], ["ZZA-TURNO"])
        self.assertEqual([t["code"] for t in r_b.json()["turnos"]], ["ZZB-TURNO"])

    def test_manana_turnos_only_returns_the_keys_own_person(self):
        self.conn.execute(
            "INSERT INTO shift (person_id, day, kind, code, start_local, end_local) VALUES "
            "(1, '2026-11-15', 'morning', 'ZZA-TURNO', '2026-11-15T06:00:00', '2026-11-15T14:00:00')")
        self.conn.execute(
            "INSERT INTO shift (person_id, day, kind, code, start_local, end_local) VALUES "
            "(2, '2026-11-15', 'morning', 'ZZB-TURNO', '2026-11-15T06:00:00', '2026-11-15T14:00:00')")
        self.conn.commit()
        r_a = self.client.get("/api/hogar/manana?dia=2026-11-15", headers={"Authorization": f"Bearer {self.key_a}"})
        r_b = self.client.get("/api/hogar/manana?dia=2026-11-15", headers={"Authorization": f"Bearer {self.key_b}"})
        self.assertEqual([t["code"] for t in r_a.json()["turnos"]], ["ZZA-TURNO"])
        self.assertEqual([t["code"] for t in r_b.json()["turnos"]], ["ZZB-TURNO"])


# ---- no write ---------------------------------------------------------------------------------
# dispositivo.resolver's own usado_en bookkeeping write (the same one every other device-key scope
# triggers on a successful auth, e.g. GET /api/vida/semana) is the one write any of these routes may
# ever cause -- never the person's own data (daily_metric, plan, goal, shift).

class NoWriteTest(DeviceRoutesTestCase):
    def _dump(self, table: str) -> tuple:
        cols = [r[1] for r in self.conn.execute(f"PRAGMA table_info({table})")]
        order = ", ".join(f'"{c}"' for c in cols)
        return tuple(self.conn.execute(f"SELECT {order} FROM {table} ORDER BY {order}").fetchall())

    def test_manana_serie_and_turnos_write_no_person_data(self):
        key = dispositivo.crear(self.conn, 1, "PC", {"hogar:leer"})
        db.set_metric(self.conn, "2026-11-10", "resting_hr", 58.0, "garmin", 1)
        gid = goals.propose(self.conn, 1, "ZZ-HORIZONTE", "2026-11-02", kind="milestone", deadline="2026-12-27")
        goals.activate(self.conn, gid)
        self.conn.execute(
            "INSERT INTO shift (person_id, day, kind, code, start_local, end_local) VALUES "
            "(1, '2026-11-15', 'morning', 'M', '2026-11-15T06:00:00', '2026-11-15T14:00:00')")
        self.conn.commit()
        before = {t: self._dump(t) for t in ("daily_metric", "plan", "goal", "shift")}
        with contar_sql() as stats:
            self.client.get("/api/hogar/manana?dia=2026-11-15", headers={"Authorization": f"Bearer {key}"})
            self.client.get("/api/hogar/serie?metric_key=resting_hr&desde=2026-11-01&hasta=2026-11-15",
                             headers={"Authorization": f"Bearer {key}"})
            self.client.get("/api/hogar/turnos?desde=2026-11-01&hasta=2026-11-15",
                             headers={"Authorization": f"Bearer {key}"})
        after = {t: self._dump(t) for t in ("daily_metric", "plan", "goal", "shift")}
        self.assertEqual(before, after)
        # dispositivo.resolver's own UPDATE + its commit, once per resolved request (contar_sql
        # counts a write transaction's UPDATE and its COMMIT as two) -- 3 requests, 6 writes.
        self.assertEqual(stats["writes"], 6)


if __name__ == "__main__":
    unittest.main()
