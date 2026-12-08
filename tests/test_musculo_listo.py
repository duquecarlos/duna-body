"""BODY-MUSCULO-LISTO-1: body.musculo_listo's "ready to train today" reader -- the verdict ladder
(lesion/periodo/recuperando/cargado/suave/sin_historial/listo), its reasons, the shift week, sets
this week against a target, and the opposing-muscle balance. Invented demo data only.
"""
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

from tests._db import open_conn

from body import anatomia, db, fechas, garmin_adapter, goals, musculo, musculo_listo

PID = 1
# Safely in the past (real "today" is 2026-12-06): an OPEN period's own end-day clamp in
# db.dias_marcados (it clamps to the person's real wall-clock today) must never cut off a day this
# suite marks, so every anchor below sits before that date.
DAY = date(2025, 9, 15)
DAY_ISO = DAY.isoformat()

ALL_REGIONS = tuple(r["clave"] for r in anatomia.REGIONES)


def _mkconn(case: unittest.TestCase):
    conn = open_conn(case, Path(tempfile.mkdtemp(dir=TMP)) / "t.db")
    db.init(conn)
    return conn


def _set(category, start_local="2025-01-01T07:00:00"):
    return garmin_adapter.ExerciseSet(
        set_type="active", category=category, exercise="press", reps=8.0,
        weight_value=50.0, weight_unit="kg", duration_s=30.0, start_local=start_local)


def _actividad(conn, person_id, source_id, day, category, n):
    """One strength activity on `day` with `n` active sets, all of `category`."""
    conn.execute(
        "INSERT INTO activity (person_id, source_id, day, start_local, type, name, source) "
        "VALUES (?, ?, ?, ?, 'strength_training', NULL, 'garmin')",
        (person_id, source_id, day, f"{day}T07:00:00"))
    conn.commit()
    db.save_exercise_sets(conn, person_id, "garmin", source_id, [_set(category)] * n)
    conn.commit()


def _sueno_hrv(conn, person_id, dia_date, *, sueno=450.0, hrv=60.0, base_sueno=None, base_hrv=None):
    """30 days of baseline (constant, so low==high==mean) ending the day before `dia_date`, plus
    `dia_date`'s own reading -- equal to the baseline by default, so a test only moves the figure
    it means to test."""
    base_sueno = sueno if base_sueno is None else base_sueno
    base_hrv = hrv if base_hrv is None else base_hrv
    d = dia_date - timedelta(1)
    for _ in range(30):
        db.set_metric(conn, d.isoformat(), "sleep_minutes", base_sueno, "garmin", person_id)
        db.set_metric(conn, d.isoformat(), "hrv_last_night", base_hrv, "garmin", person_id)
        d -= timedelta(1)
    db.set_metric(conn, dia_date.isoformat(), "sleep_minutes", sueno, "garmin", person_id)
    db.set_metric(conn, dia_date.isoformat(), "hrv_last_night", hrv, "garmin", person_id)
    conn.commit()


def _soreness(conn, person_id, dia_iso, clave, valor):
    db.set_metric(conn, dia_iso, clave, valor, "self", person_id)
    conn.commit()


def _periodo_cerrado(conn, person_id, kind, dia_iso):
    db.crear_periodo(conn, person_id, kind, dia_iso, dia_iso)
    conn.commit()


def _periodo_abierto(conn, person_id, kind, start_iso, *, zonas=None):
    db.crear_periodo(conn, person_id, kind, start_iso, None, zonas=zonas)
    conn.commit()


def _actividad_sin_sets(conn, person_id, source_id, day_iso, type_="running"):
    """BODY-MUSCULO-LISTO-2 ruling 4: an activity with NO sets of its own -- musculo.ACTIVIDAD_GRUPOS'
    own activity-equivalent sets, which solo_series=True leaves out of the weekly/balance count."""
    conn.execute(
        "INSERT INTO activity (person_id, source_id, day, start_local, type, name, source) "
        "VALUES (?, ?, ?, ?, ?, NULL, 'garmin')",
        (person_id, source_id, day_iso, f"{day_iso}T07:00:00", type_))
    conn.commit()


def _insert_shift(conn, person_id, day_iso, kind="night"):
    conn.execute("INSERT INTO shift (person_id, day, kind, source) VALUES (?, ?, ?, 'manual')",
                 (person_id, day_iso, kind))
    conn.commit()


def _escenario_base(conn, person_id=PID, dia_date=DAY, region="pecho", dias_atras=10):
    """A clean, uneventful history: one old session for `region`, a flat baseline night equal to
    `dia_date`'s own reading (so `noche` reads "ok", never "aviso"/"falta"), no periods, no shifts
    -- every region not touched here stays `sin_historial`, every precedence test builds ON this."""
    _actividad(conn, person_id, f"base-{person_id}-{region}", (dia_date - timedelta(dias_atras)).isoformat(),
               region, 3)
    _sueno_hrv(conn, person_id, dia_date)


class VeredictoTest(unittest.TestCase):
    """Every verdict code, one scenario each."""

    def test_listo_is_the_default_with_a_clean_history(self):
        conn = _mkconn(self)
        _escenario_base(conn)
        r = musculo_listo.listo(musculo_listo.leer(conn, PID, DAY_ISO), "pecho")
        self.assertEqual(r.veredicto, "listo")

    def test_lesion_wins_for_a_region_inside_an_open_injury_zone(self):
        conn = _mkconn(self)
        _escenario_base(conn, region="cuadriceps", dias_atras=10)
        _periodo_abierto(conn, PID, "lesion", DAY_ISO, zonas=["pierna"])
        r = musculo_listo.listo(musculo_listo.leer(conn, PID, DAY_ISO), "cuadriceps")
        self.assertEqual(r.veredicto, "lesion")

    def test_periodo_marks_every_region_for_a_marked_day(self):
        conn = _mkconn(self)
        _escenario_base(conn)
        _periodo_cerrado(conn, PID, "viaje", DAY_ISO)
        r = musculo_listo.listo(musculo_listo.leer(conn, PID, DAY_ISO), "pecho")
        self.assertEqual(r.veredicto, "periodo")

    def test_recuperando_by_time_a_session_yesterday(self):
        conn = _mkconn(self)
        _actividad(conn, PID, "a1", (DAY - timedelta(1)).isoformat(), "pecho", 3)
        _sueno_hrv(conn, PID, DAY)
        r = musculo_listo.listo(musculo_listo.leer(conn, PID, DAY_ISO), "pecho")
        self.assertEqual(r.veredicto, "recuperando")
        razon = next(x for x in r.razones if x["codigo"] == "recuperacion")
        self.assertEqual(razon["figuras"]["dias_desde"], 1)
        self.assertEqual(razon["tono"], "aviso")

    def test_recuperando_by_soreness_today(self):
        conn = _mkconn(self)
        _escenario_base(conn, region="pecho")
        _soreness(conn, PID, DAY_ISO, "soreness_chest", 4)
        r = musculo_listo.listo(musculo_listo.leer(conn, PID, DAY_ISO), "pecho")
        self.assertEqual(r.veredicto, "recuperando")

    def test_cargado_follows_musculos_own_sobrecargado(self):
        conn = _mkconn(self)
        acute_start = DAY - timedelta(6)
        base_end = acute_start - timedelta(1)
        base_start = base_end - timedelta(27)
        for i in range(4):
            _actividad(conn, PID, f"base{i}", (base_start + timedelta(7 * i)).isoformat(), "pecho", 2)
        _actividad(conn, PID, "spike0", acute_start.isoformat(), "pecho", 5)
        _actividad(conn, PID, "spike1", (acute_start + timedelta(1)).isoformat(), "pecho", 5)
        _sueno_hrv(conn, PID, DAY)
        estados = musculo.compute(conn, DAY_ISO, PID)
        self.assertEqual(estados["pecho"].estado, "sobrecargado")
        r = musculo_listo.listo(musculo_listo.leer(conn, PID, DAY_ISO), "pecho")
        self.assertEqual(r.veredicto, "cargado")

    def test_suave_short_sleep_and_low_hrv_together(self):
        conn = _mkconn(self)
        _escenario_base(conn)
        _sueno_hrv(conn, PID, DAY, sueno=250.0, hrv=30.0, base_sueno=450.0, base_hrv=60.0)
        r = musculo_listo.listo(musculo_listo.leer(conn, PID, DAY_ISO), "pecho")
        self.assertEqual(r.veredicto, "suave")

    def test_suave_coming_off_a_night_shift_this_morning(self):
        conn = _mkconn(self)
        _escenario_base(conn)
        _insert_shift(conn, PID, (DAY - timedelta(1)).isoformat(), kind="night")
        r = musculo_listo.listo(musculo_listo.leer(conn, PID, DAY_ISO), "pecho")
        self.assertEqual(r.veredicto, "suave")

    def test_sin_historial_for_a_never_trained_region(self):
        conn = _mkconn(self)
        _sueno_hrv(conn, PID, DAY)
        r = musculo_listo.listo(musculo_listo.leer(conn, PID, DAY_ISO), "trapecio")
        self.assertEqual(r.veredicto, "sin_historial")


class PrecedenciaTest(unittest.TestCase):
    """Each precedence between neighbours in the ladder, one scenario testing the earlier code
    wins even though the later one's own condition also holds."""

    def test_lesion_over_periodo_same_marked_day_different_region(self):
        conn = _mkconn(self)
        _escenario_base(conn, region="cuadriceps")
        _escenario_base(conn, region="pecho")
        # BODY-MUSCULO-LISTO-2 ruling 2: an open lesion period that NAMES a mapped zone ("pierna")
        # rests only the regions that zone maps to -- pecho is simply untouched by this period, not
        # "periodo" (that whole-body code is now only for a period with NO mapped zone at all).
        _periodo_abierto(conn, PID, "lesion", DAY_ISO, zonas=["pierna"])
        datos = musculo_listo.leer(conn, PID, DAY_ISO)
        self.assertEqual(musculo_listo.listo(datos, "cuadriceps").veredicto, "lesion")
        self.assertEqual(musculo_listo.listo(datos, "pecho").veredicto, "listo")

    def test_periodo_over_recuperando(self):
        conn = _mkconn(self)
        _actividad(conn, PID, "a1", (DAY - timedelta(1)).isoformat(), "pecho", 3)  # would be recuperando
        _sueno_hrv(conn, PID, DAY)
        _periodo_cerrado(conn, PID, "malestar", DAY_ISO)
        r = musculo_listo.listo(musculo_listo.leer(conn, PID, DAY_ISO), "pecho")
        self.assertEqual(r.veredicto, "periodo")

    def test_recuperando_over_cargado(self):
        conn = _mkconn(self)
        acute_start = DAY - timedelta(6)
        base_end = acute_start - timedelta(1)
        base_start = base_end - timedelta(27)
        for i in range(4):
            _actividad(conn, PID, f"base{i}", (base_start + timedelta(7 * i)).isoformat(), "pecho", 2)
        _actividad(conn, PID, "spike0", acute_start.isoformat(), "pecho", 5)
        _actividad(conn, PID, "spike1", (acute_start + timedelta(1)).isoformat(), "pecho", 5)
        _actividad(conn, PID, "ayer", (DAY - timedelta(1)).isoformat(), "pecho", 1)
        _sueno_hrv(conn, PID, DAY)
        estados = musculo.compute(conn, DAY_ISO, PID)
        self.assertEqual(estados["pecho"].estado, "sobrecargado")
        r = musculo_listo.listo(musculo_listo.leer(conn, PID, DAY_ISO), "pecho")
        self.assertEqual(r.veredicto, "recuperando")

    def test_cargado_over_suave(self):
        conn = _mkconn(self)
        acute_start = DAY - timedelta(6)
        base_end = acute_start - timedelta(1)
        base_start = base_end - timedelta(27)
        for i in range(4):
            _actividad(conn, PID, f"base{i}", (base_start + timedelta(7 * i)).isoformat(), "pecho", 2)
        _actividad(conn, PID, "spike0", acute_start.isoformat(), "pecho", 5)
        _actividad(conn, PID, "spike1", (acute_start + timedelta(1)).isoformat(), "pecho", 5)
        _sueno_hrv(conn, PID, DAY, sueno=250.0, hrv=30.0, base_sueno=450.0, base_hrv=60.0)
        estados = musculo.compute(conn, DAY_ISO, PID)
        self.assertEqual(estados["pecho"].estado, "sobrecargado")
        r = musculo_listo.listo(musculo_listo.leer(conn, PID, DAY_ISO), "pecho")
        self.assertEqual(r.veredicto, "cargado")

    def test_suave_over_sin_historial(self):
        conn = _mkconn(self)
        _sueno_hrv(conn, PID, DAY, sueno=250.0, hrv=30.0, base_sueno=450.0, base_hrv=60.0)
        r = musculo_listo.listo(musculo_listo.leer(conn, PID, DAY_ISO), "trapecio")
        self.assertEqual(r.veredicto, "suave")


class SorenessTest(unittest.TestCase):
    def test_soreness_today_triggers_recuperando(self):
        conn = _mkconn(self)
        _escenario_base(conn)
        _soreness(conn, PID, DAY_ISO, "soreness_chest", 5)
        r = musculo_listo.listo(musculo_listo.leer(conn, PID, DAY_ISO), "pecho")
        self.assertEqual(r.veredicto, "recuperando")
        razon = next(x for x in r.razones if x["codigo"] == "recuperacion")
        self.assertEqual(razon["figuras"]["soreness"], 5)
        self.assertEqual(razon["figuras"]["soreness_dia"], DAY_ISO)

    def test_soreness_yesterday_only_still_triggers_recuperando(self):
        conn = _mkconn(self)
        _escenario_base(conn)
        _soreness(conn, PID, (DAY - timedelta(1)).isoformat(), "soreness_chest", 5)
        r = musculo_listo.listo(musculo_listo.leer(conn, PID, DAY_ISO), "pecho")
        self.assertEqual(r.veredicto, "recuperando")
        razon = next(x for x in r.razones if x["codigo"] == "recuperacion")
        self.assertEqual(razon["figuras"]["soreness"], 5)
        self.assertEqual(razon["figuras"]["soreness_dia"], (DAY - timedelta(1)).isoformat())

    def test_soreness_two_days_ago_is_ignored(self):
        conn = _mkconn(self)
        _escenario_base(conn)
        _soreness(conn, PID, (DAY - timedelta(2)).isoformat(), "soreness_chest", 5)
        r = musculo_listo.listo(musculo_listo.leer(conn, PID, DAY_ISO), "pecho")
        self.assertEqual(r.veredicto, "listo")
        razon = next(x for x in r.razones if x["codigo"] == "recuperacion")
        self.assertIsNone(razon["figuras"]["soreness"])

    def test_soreness_two_of_five_is_ignored(self):
        conn = _mkconn(self)
        _escenario_base(conn)
        _soreness(conn, PID, DAY_ISO, "soreness_chest", 2)
        r = musculo_listo.listo(musculo_listo.leer(conn, PID, DAY_ISO), "pecho")
        self.assertEqual(r.veredicto, "listo")


class NocheTest(unittest.TestCase):
    def test_short_sleep_alone_is_not_suave(self):
        conn = _mkconn(self)
        _escenario_base(conn)
        _sueno_hrv(conn, PID, DAY, sueno=250.0, hrv=60.0, base_sueno=450.0, base_hrv=60.0)
        r = musculo_listo.listo(musculo_listo.leer(conn, PID, DAY_ISO), "pecho")
        self.assertEqual(r.veredicto, "listo")
        razon = next(x for x in r.razones if x["codigo"] == "noche")
        self.assertEqual(razon["tono"], "aviso")

    def test_no_baseline_yet_is_falta_and_still_listo(self):
        conn = _mkconn(self)
        _actividad(conn, PID, "base1", (DAY - timedelta(10)).isoformat(), "pecho", 3)
        r = musculo_listo.listo(musculo_listo.leer(conn, PID, DAY_ISO), "pecho")
        self.assertEqual(r.veredicto, "listo")
        razon = next(x for x in r.razones if x["codigo"] == "noche")
        self.assertEqual(razon["tono"], "falta")
        razon_r = next(x for x in r.razones if x["codigo"] == "recuperacion")
        self.assertEqual(razon_r["tono"], "ok")


class SeriesSemanaTest(unittest.TestCase):
    def test_plan_target_wins_origen_plan(self):
        conn = _mkconn(self)
        _escenario_base(conn)
        gid = goals.propose(conn, PID, "Bloque", (DAY - timedelta(60)).isoformat(), kind="milestone",
                             deadline=(DAY + timedelta(60)).isoformat())
        goals.activate(conn, gid)
        db.escribir_meta_musculo(conn, PID, gid, "pecho", 14.0)
        conn.commit()
        r = musculo_listo.listo(musculo_listo.leer(conn, PID, DAY_ISO), "pecho")
        self.assertEqual(r.series_semana["objetivo"], {"origen": "plan", "series_semana": 14.0})

    def test_no_plan_uses_the_wide_common_range(self):
        conn = _mkconn(self)
        _escenario_base(conn, region="gluteos")
        r = musculo_listo.listo(musculo_listo.leer(conn, PID, DAY_ISO), "gluteos")
        self.assertEqual(r.series_semana["objetivo"],
                          {"origen": "comun", "min": musculo_listo.MODELO["rango_comun_amplio_min"],
                           "max": musculo_listo.MODELO["rango_comun_amplio_max"]})

    def test_no_plan_uses_the_default_common_range(self):
        conn = _mkconn(self)
        _escenario_base(conn, region="biceps")
        r = musculo_listo.listo(musculo_listo.leer(conn, PID, DAY_ISO), "biceps")
        self.assertEqual(r.series_semana["objetivo"],
                          {"origen": "comun", "min": musculo_listo.MODELO["rango_comun_min"],
                           "max": musculo_listo.MODELO["rango_comun_max"]})

    def test_monday_week_on_a_monday_counts_only_that_one_day(self):
        conn = _mkconn(self)
        lunes = fechas.lunes_de(DAY)
        # One set the Sunday BEFORE this Monday (previous week -- excluded) and one set ON the
        # Monday itself (counted).
        _actividad(conn, PID, "domingo_antes", (lunes - timedelta(1)).isoformat(), "pecho", 1)
        _actividad(conn, PID, "lunes", lunes.isoformat(), "pecho", 1)
        _sueno_hrv(conn, PID, lunes)
        r = musculo_listo.listo(musculo_listo.leer(conn, PID, lunes.isoformat()), "pecho")
        self.assertEqual(r.series_semana["series"], 1)

    def test_monday_week_on_a_sunday_counts_the_whole_week(self):
        conn = _mkconn(self)
        lunes = fechas.lunes_de(DAY)
        domingo = lunes + timedelta(6)
        d = lunes
        while d <= domingo:
            _actividad(conn, PID, f"d{d.isoformat()}", d.isoformat(), "pecho", 1)
            d += timedelta(1)
        _sueno_hrv(conn, PID, domingo)
        r = musculo_listo.listo(musculo_listo.leer(conn, PID, domingo.isoformat()), "pecho")
        self.assertEqual(r.series_semana["series"], 7)


class SemanaTurnosTest(unittest.TestCase):
    def test_no_shift_worker_gets_no_week_at_all(self):
        conn = _mkconn(self)
        _escenario_base(conn)
        r = musculo_listo.listo(musculo_listo.leer(conn, PID, DAY_ISO), "pecho")
        self.assertIsNone(r.semana)
        self.assertFalse(any(x["codigo"] == "semana" for x in r.razones))

    def test_night_block_starting_tomorrow_leaves_no_two_full_days(self):
        conn = _mkconn(self)
        _escenario_base(conn)
        db.set_trabaja_turnos(conn, True, PID)
        _insert_shift(conn, PID, (DAY + timedelta(1)).isoformat(), kind="night")
        r = musculo_listo.listo(musculo_listo.leer(conn, PID, DAY_ISO), "pecho")
        self.assertIsNotNone(r.semana)
        self.assertFalse(r.semana["antes_de_noches"])

    def test_night_block_in_three_days_leaves_two_full_days(self):
        conn = _mkconn(self)
        _escenario_base(conn)
        db.set_trabaja_turnos(conn, True, PID)
        _insert_shift(conn, PID, (DAY + timedelta(3)).isoformat(), kind="night")
        r = musculo_listo.listo(musculo_listo.leer(conn, PID, DAY_ISO), "pecho")
        self.assertTrue(r.semana["antes_de_noches"])

    def test_no_night_block_at_all_is_none(self):
        conn = _mkconn(self)
        _escenario_base(conn)
        db.set_trabaja_turnos(conn, True, PID)
        r = musculo_listo.listo(musculo_listo.leer(conn, PID, DAY_ISO), "pecho")
        self.assertIsNone(r.semana["antes_de_noches"])

    def test_unknown_shift_days_are_never_a_slot(self):
        conn = _mkconn(self)
        _escenario_base(conn, dias_atras=10)
        db.set_trabaja_turnos(conn, True, PID)
        # No shift row stored anywhere in the week -- every day's own kind is unknown.
        r = musculo_listo.listo(musculo_listo.leer(conn, PID, DAY_ISO), "pecho")
        self.assertIsNone(r.semana["siguiente"])

    def test_a_stored_off_day_with_enough_rest_is_a_good_slot(self):
        conn = _mkconn(self)
        _escenario_base(conn, dias_atras=10)
        db.set_trabaja_turnos(conn, True, PID)
        for i in range(7):
            _insert_shift(conn, PID, (DAY + timedelta(i)).isoformat(), kind="off")
        r = musculo_listo.listo(musculo_listo.leer(conn, PID, DAY_ISO), "pecho")
        self.assertEqual(r.semana["siguiente"], (DAY + timedelta(2)).isoformat())

    def test_a_shift_worker_with_no_shift_data_is_still_a_week(self):
        conn = _mkconn(self)
        _escenario_base(conn)
        db.set_trabaja_turnos(conn, True, PID)
        r = musculo_listo.listo(musculo_listo.leer(conn, PID, DAY_ISO), "pecho")
        self.assertIsNotNone(r.semana)

    def test_mejor_hoy_true_today_good_and_next_two_days_confirmed_busy(self):
        conn = _mkconn(self)
        _escenario_base(conn, dias_atras=10)
        db.set_trabaja_turnos(conn, True, PID)
        _insert_shift(conn, PID, DAY_ISO, kind="off")
        _insert_shift(conn, PID, (DAY + timedelta(1)).isoformat(), kind="day")
        _insert_shift(conn, PID, (DAY + timedelta(2)).isoformat(), kind="day")
        r = musculo_listo.listo(musculo_listo.leer(conn, PID, DAY_ISO), "pecho")
        self.assertTrue(r.semana["mejor_hoy"])

    def test_mejor_hoy_false_a_later_good_slot_within_two_days(self):
        conn = _mkconn(self)
        _escenario_base(conn, dias_atras=10)
        db.set_trabaja_turnos(conn, True, PID)
        _insert_shift(conn, PID, DAY_ISO, kind="off")
        _insert_shift(conn, PID, (DAY + timedelta(1)).isoformat(), kind="off")
        r = musculo_listo.listo(musculo_listo.leer(conn, PID, DAY_ISO), "pecho")
        self.assertFalse(r.semana["mejor_hoy"])

    def test_mejor_hoy_none_when_todays_own_shift_is_unknown(self):
        conn = _mkconn(self)
        _escenario_base(conn, dias_atras=10)
        db.set_trabaja_turnos(conn, True, PID)
        _insert_shift(conn, PID, (DAY + timedelta(1)).isoformat(), kind="day")
        r = musculo_listo.listo(musculo_listo.leer(conn, PID, DAY_ISO), "pecho")
        self.assertIsNone(r.semana["mejor_hoy"])


class BalanceTest(unittest.TestCase):
    def test_a_region_in_no_pair_is_none(self):
        conn = _mkconn(self)
        _escenario_base(conn, region="cuello")
        r = musculo_listo.listo(musculo_listo.leer(conn, PID, DAY_ISO), "cuello")
        self.assertIsNone(r.balance)

    def test_behind_when_the_pair_is_badly_lopsided(self):
        conn = _mkconn(self)
        d = DAY - timedelta(27)
        while d <= DAY:
            _actividad(conn, PID, f"l{d.isoformat()}", d.isoformat(), "espalda", 1)
            d += timedelta(1)
        _sueno_hrv(conn, PID, DAY)
        r = musculo_listo.listo(musculo_listo.leer(conn, PID, DAY_ISO), "abdomen")
        self.assertEqual(r.balance["atras"], "abdomen")

    def test_level_when_both_sides_are_close(self):
        conn = _mkconn(self)
        d = DAY - timedelta(27)
        while d <= DAY:
            _actividad(conn, PID, f"p{d.isoformat()}", d.isoformat(), "pierna", 1)
            d += timedelta(1)
        _sueno_hrv(conn, PID, DAY)
        r = musculo_listo.listo(musculo_listo.leer(conn, PID, DAY_ISO), "cuadriceps")
        self.assertIsNone(r.balance["atras"])

    def test_too_few_sets_never_calls_a_verdict(self):
        conn = _mkconn(self)
        for i in range(5):
            _actividad(conn, PID, f"e{i}", (DAY - timedelta(i)).isoformat(), "espalda", 1)
        _sueno_hrv(conn, PID, DAY)
        r = musculo_listo.listo(musculo_listo.leer(conn, PID, DAY_ISO), "abdomen")
        self.assertIsNone(r.balance["atras"])

    def test_an_injured_muscle_is_never_called_behind(self):
        conn = _mkconn(self)
        d = DAY - timedelta(27)
        while d <= DAY:
            _actividad(conn, PID, f"l{d.isoformat()}", d.isoformat(), "espalda", 1)
            d += timedelta(1)
        _sueno_hrv(conn, PID, DAY)
        _periodo_abierto(conn, PID, "lesion", DAY_ISO, zonas=["core"])
        r = musculo_listo.listo(musculo_listo.leer(conn, PID, DAY_ISO), "abdomen")
        self.assertIsNone(r.balance["atras"])


class ZonaLesionWidenedTest(unittest.TestCase):
    """BODY-MUSCULO-LISTO-2 ruling 1: an injury zone reads anatomia.ZONA_REGIONES (wider than the
    exercise table) -- a leg injury rests the calves too, not only quads/hamstrings."""

    def test_leg_injury_widens_to_calves_chest_stays_listo(self):
        conn = _mkconn(self)
        _escenario_base(conn, region="pecho")
        _escenario_base(conn, region="gemelos")
        _periodo_abierto(conn, PID, "lesion", DAY_ISO, zonas=["pierna"])
        datos = musculo_listo.leer(conn, PID, DAY_ISO)
        self.assertEqual(musculo_listo.listo(datos, "gemelos").veredicto, "lesion")
        self.assertEqual(musculo_listo.listo(datos, "pecho").veredicto, "listo")


class PeriodoGeneralTest(unittest.TestCase):
    """BODY-MUSCULO-LISTO-2 ruling 2: a row with excluye_del_rango and NO mapped zone (no zonas at
    all, or only a word with no muscle like "otro") rests the whole body -- never just "lesion"."""

    def test_lesion_with_no_zone_marks_every_region_periodo(self):
        conn = _mkconn(self)
        _escenario_base(conn)
        _periodo_abierto(conn, PID, "lesion", DAY_ISO)
        r = musculo_listo.listo(musculo_listo.leer(conn, PID, DAY_ISO), "pecho")
        self.assertEqual(r.veredicto, "periodo")

    def test_lesion_with_only_otro_marks_every_region_periodo(self):
        conn = _mkconn(self)
        _escenario_base(conn)
        _periodo_abierto(conn, PID, "lesion", DAY_ISO, zonas=["otro"])
        r = musculo_listo.listo(musculo_listo.leer(conn, PID, DAY_ISO), "pecho")
        self.assertEqual(r.veredicto, "periodo")

    def test_travel_reason_carries_its_own_kind_and_start_day(self):
        conn = _mkconn(self)
        _escenario_base(conn)
        _periodo_cerrado(conn, PID, "viaje", DAY_ISO)
        r = musculo_listo.listo(musculo_listo.leer(conn, PID, DAY_ISO), "pecho")
        razon = next(x for x in r.razones if x["codigo"] == "periodo")
        self.assertEqual(razon["tono"], "aviso")
        self.assertEqual(razon["figuras"], {"kind": "viaje", "start_day": DAY_ISO})

    def test_closed_past_injury_read_on_a_day_inside_it_is_lesion(self):
        conn = _mkconn(self)
        _escenario_base(conn, region="cuadriceps")
        db.crear_periodo(conn, PID, "lesion", (DAY - timedelta(5)).isoformat(),
                          (DAY + timedelta(5)).isoformat(), zonas=["pierna"])
        conn.commit()
        r = musculo_listo.listo(musculo_listo.leer(conn, PID, DAY_ISO), "cuadriceps")
        self.assertEqual(r.veredicto, "lesion")


class MolestiaTest(unittest.TestCase):
    """BODY-MUSCULO-LISTO-2-M: `molestia` is never its own precedence step ahead of
    `recuperando`/`cargado` -- the less careful reading for a region that is sore AND was also
    trained yesterday, or is already overloaded. Its own reason shows beside whichever verdict
    actually decided it, so the person sees both; alone, deciding nothing else, it still reads
    `suave`."""

    def test_molestia_alone_is_suave_other_regions_stay_listo(self):
        conn = _mkconn(self)
        _escenario_base(conn, region="hombros")
        _escenario_base(conn, region="pecho")
        _periodo_abierto(conn, PID, "molestia", DAY_ISO, zonas=["hombro"])
        datos = musculo_listo.leer(conn, PID, DAY_ISO)
        r = musculo_listo.listo(datos, "hombros")
        self.assertEqual(r.veredicto, "suave")
        razon = next(x for x in r.razones if x["codigo"] == "molestia")
        self.assertEqual(razon["tono"], "aviso")
        self.assertEqual(razon["figuras"], {"kind": "molestia", "start_day": DAY_ISO})
        self.assertEqual(musculo_listo.listo(datos, "pecho").veredicto, "listo")

    def test_recuperando_wins_over_molestia_with_both_reasons(self):
        conn = _mkconn(self)
        _actividad(conn, PID, "a1", (DAY - timedelta(1)).isoformat(), "hombro", 3)  # recuperando by time
        _sueno_hrv(conn, PID, DAY)
        _periodo_abierto(conn, PID, "molestia", DAY_ISO, zonas=["hombro"])
        r = musculo_listo.listo(musculo_listo.leer(conn, PID, DAY_ISO), "hombros")
        self.assertEqual(r.veredicto, "recuperando")
        self.assertTrue(any(x["codigo"] == "molestia" for x in r.razones))
        self.assertTrue(any(x["codigo"] == "recuperacion" for x in r.razones))

    def test_cargado_wins_over_molestia_with_both_reasons(self):
        conn = _mkconn(self)
        acute_start = DAY - timedelta(6)
        base_end = acute_start - timedelta(1)
        base_start = base_end - timedelta(27)
        for i in range(4):
            _actividad(conn, PID, f"base{i}", (base_start + timedelta(7 * i)).isoformat(), "hombro", 2)
        _actividad(conn, PID, "spike0", acute_start.isoformat(), "hombro", 5)
        _actividad(conn, PID, "spike1", (acute_start + timedelta(1)).isoformat(), "hombro", 5)
        _sueno_hrv(conn, PID, DAY)
        _periodo_abierto(conn, PID, "molestia", DAY_ISO, zonas=["hombro"])
        estados = musculo.compute(conn, DAY_ISO, PID)
        self.assertEqual(estados["hombros"].estado, "sobrecargado")
        r = musculo_listo.listo(musculo_listo.leer(conn, PID, DAY_ISO), "hombros")
        self.assertEqual(r.veredicto, "cargado")
        self.assertTrue(any(x["codigo"] == "molestia" for x in r.razones))
        self.assertTrue(any(x["codigo"] == "recuperacion" for x in r.razones))


class SeriesSemanaSoloSeriesTest(unittest.TestCase):
    """BODY-MUSCULO-LISTO-2 ruling 4: a run (or any ACTIVIDAD_GRUPOS activity) in the week adds no
    set to series_semana -- only an activity's own counted sets do."""

    def test_a_run_in_the_week_adds_no_set(self):
        conn = _mkconn(self)
        _actividad(conn, PID, "real_set", DAY_ISO, "pierna", 2)  # "pierna" categoria -> cuadriceps+isquios
        _actividad_sin_sets(conn, PID, "run1", DAY_ISO, type_="running")
        _sueno_hrv(conn, PID, DAY)
        r = musculo_listo.listo(musculo_listo.leer(conn, PID, DAY_ISO), "cuadriceps")
        self.assertEqual(r.series_semana["series"], 2)


class RazonesVeracesTest(unittest.TestCase):
    """BODY-MUSCULO-LISTO-2 ruling 6: `recuperacion`/`semana`'s own `tono` matches what actually
    decided the verdict."""

    def test_soreness_with_no_session_is_aviso_not_falta(self):
        conn = _mkconn(self)
        _sueno_hrv(conn, PID, DAY)
        _soreness(conn, PID, DAY_ISO, "soreness_chest", 5)
        r = musculo_listo.listo(musculo_listo.leer(conn, PID, DAY_ISO), "pecho")
        self.assertEqual(r.veredicto, "recuperando")
        razon = next(x for x in r.razones if x["codigo"] == "recuperacion")
        self.assertIsNone(razon["figuras"]["dias_desde"])
        self.assertEqual(razon["tono"], "aviso")

    def test_recuperacion_carries_dias_vistos(self):
        conn = _mkconn(self)
        _escenario_base(conn)
        r = musculo_listo.listo(musculo_listo.leer(conn, PID, DAY_ISO), "pecho")
        razon = next(x for x in r.razones if x["codigo"] == "recuperacion")
        self.assertEqual(razon["figuras"]["dias_vistos"], 35)

    def test_semana_aviso_on_a_known_bad_antes_de_noches_even_with_unknown_mejor_hoy(self):
        conn = _mkconn(self)
        _escenario_base(conn, dias_atras=10)
        db.set_trabaja_turnos(conn, True, PID)
        _insert_shift(conn, PID, (DAY + timedelta(1)).isoformat(), kind="night")
        r = musculo_listo.listo(musculo_listo.leer(conn, PID, DAY_ISO), "pecho")
        self.assertFalse(r.semana["antes_de_noches"])
        self.assertIsNone(r.semana["mejor_hoy"])
        razon = next(x for x in r.razones if x["codigo"] == "semana")
        self.assertEqual(razon["tono"], "aviso")


class LimitesTest(unittest.TestCase):
    def test_a_past_day_reads_nothing_logged_after_it(self):
        conn = _mkconn(self)
        _escenario_base(conn)
        _actividad(conn, PID, "futuro", (DAY + timedelta(1)).isoformat(), "pecho", 5)
        r = musculo_listo.listo(musculo_listo.leer(conn, PID, DAY_ISO), "pecho")
        self.assertEqual(r.veredicto, "listo")

    def test_another_persons_rows_never_counted(self):
        conn = _mkconn(self)
        conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'Otra persona')")
        conn.commit()
        _escenario_base(conn, person_id=2)
        _sueno_hrv(conn, PID, DAY)
        r = musculo_listo.listo(musculo_listo.leer(conn, PID, DAY_ISO), "pecho")
        self.assertEqual(r.veredicto, "sin_historial")

    def test_statement_count_is_the_same_for_one_region_and_nineteen(self):
        """`leer()` is the only one of the two entry points that touches the connection --
        `listo()` must cost zero further statements, whether it is called once or for all 19
        regions of the SAME `leer()` call."""
        conn = _mkconn(self)
        _escenario_base(conn)

        statements: list[str] = []
        conn.set_trace_callback(lambda sql: statements.append(sql))
        datos = musculo_listo.leer(conn, PID, DAY_ISO)
        n_leer = len(statements)
        musculo_listo.listo(datos, "pecho")
        n_una_region = len(statements)
        for region in ALL_REGIONS:
            musculo_listo.listo(datos, region)
        n_19_regiones = len(statements)
        conn.set_trace_callback(None)

        self.assertEqual(len(ALL_REGIONS), 19)
        self.assertGreater(n_leer, 0)
        self.assertEqual(n_una_region, n_leer)
        self.assertEqual(n_19_regiones, n_leer)


if __name__ == "__main__":
    unittest.main()
