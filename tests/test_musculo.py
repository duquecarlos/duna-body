"""BODY-CUERPO-ESTADO-MUSCULO-1: body.musculo.compute()'s versioned, as-of-day per-region state --
effective sets (ruling 2), activities-without-sets (ruling 3), the acute/baseline windows and the
five-state precedence (ruling 4-5). Invented demo data only.
"""
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

from tests._db import open_conn

from body import anatomia, db, garmin_adapter, goals, musculo

# An arbitrary anchor day, far from any real calendar concern -- only the deltas below matter.
DAY = date(2027, 3, 15)
ACUTE_START = DAY - timedelta(6)
BASE_END = ACUTE_START - timedelta(1)
BASE_START = BASE_END - timedelta(27)

MUSCLE_CLAVES = frozenset(r["clave"] for r in anatomia.REGIONES if r["tipo"] == "musculo")


def _mkconn(case: unittest.TestCase) -> "db.sqlite3.Connection":
    conn = open_conn(case, Path(tempfile.mkdtemp(dir=TMP)) / "t.db")
    db.init(conn)
    return conn


def _insert_activity(conn, person_id, source_id, day, type_="strength_training", start_local=None):
    conn.execute(
        "INSERT INTO activity (person_id, source_id, day, start_local, type, name, source) "
        "VALUES (?, ?, ?, ?, ?, NULL, 'garmin')",
        (person_id, source_id, day, start_local or f"{day}T07:00:00", type_))


def _set(set_type="active", category="pecho", exercise="press", reps=8.0,
         weight_value=50.0, weight_unit="kg", duration_s=30.0, start_local="2027-01-01T07:00:00"):
    return garmin_adapter.ExerciseSet(
        set_type=set_type, category=category, exercise=exercise, reps=reps,
        weight_value=weight_value, weight_unit=weight_unit, duration_s=duration_s, start_local=start_local)


def _actividad_con_sets(conn, person_id, source_id, day, categorias, type_="strength_training"):
    """One activity on `day` with one active set per entry in `categorias`."""
    _insert_activity(conn, person_id, source_id, day, type_=type_)
    conn.commit()
    db.save_exercise_sets(conn, person_id, "garmin", source_id, [_set(category=c) for c in categorias])
    conn.commit()


class SinDatosTest(unittest.TestCase):
    def test_no_training_anywhere_gives_sin_datos_for_every_muscle(self):
        conn = _mkconn(self)
        estados = musculo.compute(conn, DAY.isoformat(), 1)
        self.assertEqual(set(estados), MUSCLE_CLAVES)
        for clave, e in estados.items():
            self.assertEqual(e.estado, "sin_datos", clave)
            self.assertEqual(e.version, musculo.VERSION)

    def test_a_past_day_ignores_training_logged_after_it(self):
        conn = _mkconn(self)
        _actividad_con_sets(conn, 1, "future1", (ACUTE_START + timedelta(3)).isoformat(), ["pecho"] * 3)
        estados = musculo.compute(conn, ACUTE_START.isoformat(), 1)
        self.assertEqual(estados["pecho"].estado, "sin_datos")

    def test_another_persons_sets_never_leak(self):
        conn = _mkconn(self)
        conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'Otra persona')")
        conn.commit()
        _actividad_con_sets(conn, 2, "a1", (DAY - timedelta(1)).isoformat(), ["pecho"] * 5)
        estados = musculo.compute(conn, DAY.isoformat(), 1)
        self.assertEqual(estados["pecho"].estado, "sin_datos")


class UnaSolaRegionEntrenadaTest(unittest.TestCase):
    def test_training_only_for_pecho_leaves_everything_else_subentrenado(self):
        conn = _mkconn(self)
        _actividad_con_sets(conn, 1, "a1", (DAY - timedelta(1)).isoformat(), ["pecho"] * 3)
        estados = musculo.compute(conn, DAY.isoformat(), 1)
        self.assertIn(estados["pecho"].estado, ("en_rango", "recuperando"))
        for clave, e in estados.items():
            if clave != "pecho":
                self.assertEqual(e.estado, "subentrenado", clave)


class SobrecargaTest(unittest.TestCase):
    def test_steady_baseline_then_a_7day_spike_is_sobrecargado(self):
        conn = _mkconn(self)
        for i in range(4):
            d = BASE_START + timedelta(7 * i)
            _actividad_con_sets(conn, 1, f"base{i}", d.isoformat(), ["pecho", "pecho"])
        for i, d in enumerate([ACUTE_START, ACUTE_START + timedelta(1)]):
            _actividad_con_sets(conn, 1, f"spike{i}", d.isoformat(), ["pecho"] * 5)
        estados = musculo.compute(conn, DAY.isoformat(), 1)
        self.assertEqual(estados["pecho"].base_semanal, 2.0)
        self.assertEqual(estados["pecho"].series_7d, 10)
        self.assertEqual(estados["pecho"].estado, "sobrecargado")

    def test_fewer_than_two_baseline_weeks_gives_no_baseline_and_never_sobrecargado(self):
        conn = _mkconn(self)
        _actividad_con_sets(conn, 1, "base1", BASE_START.isoformat(), ["pecho"] * 10)
        _actividad_con_sets(conn, 1, "acute1", ACUTE_START.isoformat(), ["pecho"] * 10)
        estados = musculo.compute(conn, DAY.isoformat(), 1)
        self.assertIsNone(estados["pecho"].base_semanal)
        self.assertNotEqual(estados["pecho"].estado, "sobrecargado")


class RecuperandoTest(unittest.TestCase):
    def test_a_set_yesterday_is_recuperando(self):
        conn = _mkconn(self)
        _actividad_con_sets(conn, 1, "a1", (DAY - timedelta(1)).isoformat(), ["pecho"])
        estados = musculo.compute(conn, DAY.isoformat(), 1)
        self.assertEqual(estados["pecho"].estado, "recuperando")
        self.assertEqual(estados["pecho"].dias_desde_ultima, 1)

    def test_a_set_today_is_also_recuperando(self):
        conn = _mkconn(self)
        _actividad_con_sets(conn, 1, "a1", DAY.isoformat(), ["pecho"])
        estados = musculo.compute(conn, DAY.isoformat(), 1)
        self.assertEqual(estados["pecho"].estado, "recuperando")
        self.assertEqual(estados["pecho"].dias_desde_ultima, 0)


class SubentrenadoTest(unittest.TestCase):
    def test_drop_under_half_the_baseline_is_subentrenado(self):
        conn = _mkconn(self)
        for i in range(4):
            d = BASE_START + timedelta(7 * i)
            _actividad_con_sets(conn, 1, f"base{i}", d.isoformat(), ["pecho"] * 4)
        _actividad_con_sets(conn, 1, "acute1", ACUTE_START.isoformat(), ["pecho"])
        estados = musculo.compute(conn, DAY.isoformat(), 1)
        self.assertEqual(estados["pecho"].base_semanal, 4.0)
        self.assertEqual(estados["pecho"].series_7d, 1)
        self.assertEqual(estados["pecho"].estado, "subentrenado")


class ActividadSinSeriesTest(unittest.TestCase):
    def test_a_run_with_no_sets_lights_the_legs(self):
        conn = _mkconn(self)
        _insert_activity(conn, 1, "run1", ACUTE_START.isoformat(), type_="running")
        conn.commit()
        estados = musculo.compute(conn, DAY.isoformat(), 1)
        for clave in ("cuadriceps", "isquios", "gluteos"):
            self.assertEqual(estados[clave].series_7d, musculo.MODELO["series_equivalentes_actividad"])

    def test_a_run_with_its_own_sets_counts_only_the_sets(self):
        conn = _mkconn(self)
        _actividad_con_sets(conn, 1, "run1", ACUTE_START.isoformat(), ["pecho", "pecho"], type_="running")
        estados = musculo.compute(conn, DAY.isoformat(), 1)
        self.assertEqual(estados["pecho"].series_7d, 2)
        for clave in ("cuadriceps", "isquios", "gluteos"):
            self.assertEqual(estados[clave].series_7d, 0)

    def test_cardio_type_activity_with_no_sets_lights_nothing(self):
        conn = _mkconn(self)
        _insert_activity(conn, 1, "c1", ACUTE_START.isoformat(), type_="cardio")
        conn.commit()
        estados = musculo.compute(conn, DAY.isoformat(), 1)
        for e in estados.values():
            self.assertEqual(e.series_7d, 0)

    def test_a_walk_with_no_sets_lights_nothing(self):
        # BODY-MUSCULO-LISTO-2 ruling 3: "walking" left ACTIVIDAD_GRUPOS -- a walk is everyday
        # movement, never leg training, unlike a hike (still mapped, below).
        conn = _mkconn(self)
        _insert_activity(conn, 1, "w1", ACUTE_START.isoformat(), type_="walking")
        conn.commit()
        estados = musculo.compute(conn, DAY.isoformat(), 1)
        for clave in ("cuadriceps", "isquios", "gluteos"):
            self.assertEqual(estados[clave].series_7d, 0, clave)

    def test_a_daily_walker_is_never_recuperando_in_the_legs(self):
        conn = _mkconn(self)
        d = DAY - timedelta(13)
        while d <= DAY:
            _insert_activity(conn, 1, f"w{d.isoformat()}", d.isoformat(), type_="walking")
            d += timedelta(1)
        conn.commit()
        estados = musculo.compute(conn, DAY.isoformat(), 1)
        for clave in ("cuadriceps", "isquios", "gluteos"):
            self.assertNotEqual(estados[clave].estado, "recuperando", clave)

    def test_a_hike_yesterday_is_still_recuperando_in_the_legs(self):
        conn = _mkconn(self)
        _insert_activity(conn, 1, "h1", (DAY - timedelta(1)).isoformat(), type_="hiking")
        conn.commit()
        estados = musculo.compute(conn, DAY.isoformat(), 1)
        for clave in ("cuadriceps", "isquios", "gluteos"):
            self.assertEqual(estados[clave].estado, "recuperando", clave)


class SeriesPorDiaSoloSeriesTest(unittest.TestCase):
    """BODY-MUSCULO-LISTO-2 ruling 4: `solo_series=True` leaves out ACTIVIDAD_GRUPOS' own
    activity-equivalent sets entirely -- the default (False) keeps every caller byte for byte."""

    def test_default_keeps_the_activity_equivalent_sets(self):
        conn = _mkconn(self)
        _insert_activity(conn, 1, "run1", ACUTE_START.isoformat(), type_="running")
        conn.commit()
        por_dia = musculo.series_por_dia(conn, 1, ACUTE_START, ACUTE_START)
        self.assertEqual(por_dia[ACUTE_START.isoformat()]["cuadriceps"],
                          musculo.MODELO["series_equivalentes_actividad"])

    def test_solo_series_true_leaves_the_run_out(self):
        conn = _mkconn(self)
        _insert_activity(conn, 1, "run1", ACUTE_START.isoformat(), type_="running")
        conn.commit()
        por_dia = musculo.series_por_dia(conn, 1, ACUTE_START, ACUTE_START, solo_series=True)
        self.assertEqual(por_dia[ACUTE_START.isoformat()], {})

    def test_solo_series_true_still_counts_a_real_set(self):
        conn = _mkconn(self)
        _actividad_con_sets(conn, 1, "a1", ACUTE_START.isoformat(), ["pecho"] * 3)
        por_dia = musculo.series_por_dia(conn, 1, ACUTE_START, ACUTE_START, solo_series=True)
        self.assertEqual(por_dia[ACUTE_START.isoformat()]["pecho"], 3)


class ExcluidasYCorregidasTest(unittest.TestCase):
    def test_excluded_and_non_active_sets_count_for_nothing(self):
        conn = _mkconn(self)
        _insert_activity(conn, 1, "a1", ACUTE_START.isoformat())
        conn.commit()
        sets = [_set(category="pecho"),
                _set(set_type="rest", category=None, exercise=None, reps=None, weight_value=None, weight_unit=None)]
        db.save_exercise_sets(conn, 1, "garmin", "a1", sets)
        db.set_series_excluida(conn, 1, "garmin", "a1", 1, True)
        conn.commit()
        estados = musculo.compute(conn, DAY.isoformat(), 1)
        self.assertEqual(estados["pecho"].series_7d, 0)

    def test_a_corrected_set_uses_the_persons_categoria(self):
        conn = _mkconn(self)
        _insert_activity(conn, 1, "a1", ACUTE_START.isoformat())
        conn.commit()
        db.save_exercise_sets(conn, 1, "garmin", "a1", [_set(category="pierna")])
        db.correct_exercise_set(conn, 1, "garmin", "a1", 1, category="pecho")
        conn.commit()
        estados = musculo.compute(conn, DAY.isoformat(), 1)
        self.assertEqual(estados["pecho"].series_7d, 1)
        for clave in ("cuadriceps", "isquios"):
            self.assertEqual(estados[clave].series_7d, 0)


class BaselineMarcadoTest(unittest.TestCase):
    def test_a_marked_illness_day_is_left_out_of_the_baseline(self):
        conn = _mkconn(self)
        _actividad_con_sets(conn, 1, "base1", BASE_START.isoformat(), ["pecho", "pecho"])
        _actividad_con_sets(conn, 1, "base2", (BASE_START + timedelta(7)).isoformat(), ["pecho", "pecho"])
        db.crear_periodo(conn, 1, "malestar", BASE_START.isoformat(), BASE_START.isoformat())
        estados = musculo.compute(conn, DAY.isoformat(), 1)
        self.assertIsNone(estados["pecho"].base_semanal)


# BODY-GIRO-PERIODO-1: compute_ventana's own anchor day and 30-day window, separate from DAY/
# ACUTE_START/BASE_START above (compute_ventana's window and its own chronic base span --
# musculo.VENTANA['span_cronico'], musculo-ventana-v3 -- use different dates than compute()'s
# fixed 7/28-day lookback).
V_DAY = date(2027, 2, 14)
V_WINDOW_START = date(2027, 1, 16)  # V_DAY - 29 days


def _actividad(conn, person_id, source_id, day, category, n):
    """One strength activity on `day` with `n` active sets, all of `category`."""
    conn.execute(
        "INSERT INTO activity (person_id, source_id, day, start_local, type, name, source) "
        "VALUES (?, ?, ?, ?, 'strength_training', NULL, 'garmin')",
        (person_id, source_id, day, f"{day}T07:00:00"))
    conn.commit()
    db.save_exercise_sets(conn, person_id, "garmin", source_id, [_set(category=category)] * n)
    conn.commit()


class ComputeVentanaSieteTest(unittest.TestCase):
    """Ruling 1's first bullet: dias == 7 returns compute()'s own states, unchanged."""

    def test_dias_7_equals_compute_byte_for_byte(self):
        conn = _mkconn(self)
        _actividad_con_sets(conn, 1, "a1", (DAY - timedelta(1)).isoformat(), ["pecho"] * 3)
        self.assertEqual(musculo.compute_ventana(conn, DAY.isoformat(), 1, 7),
                          musculo.compute(conn, DAY.isoformat(), 1))


class ComputeVentanaDiasDesconocidosTest(unittest.TestCase):
    def test_an_unknown_window_raises(self):
        conn = _mkconn(self)
        with self.assertRaises(ValueError):
            musculo.compute_ventana(conn, DAY.isoformat(), 1, 15)


class ComputeVentanaConMetaTest(unittest.TestCase):
    """Ruling 1's second bullet, hand-verified: a lineal training block (week 2's Monday is the
    window's own start) with a deload week inside the window, and one full week marked 'malestar'
    (excluded from the actual average, exactly as compute()'s own base loop excludes a marked
    day) -- the hand table below is this test's own worked arithmetic, reproduced in the docstring
    so it can be checked without running the code.

    Goal: start_day 2027-01-04 (a Monday), type 'lineal' (+5%/week, a deload at factor 0.6 every
    4th week), target 10.0 series/week for 'pecho'. The window [2027-01-16, 2027-02-14] (30 days)
    touches 5 ISO weeks: wk2 (partial, 1.05x), wk3 (1.10x), wk4 (DELOAD, 0.6x), wk5 (1.15x),
    wk6 (1.20x, ending on V_DAY). Target average = 10*(1.05+1.10+0.6+1.15+1.20) / (30/7)
    = 51.0 * 7/30 = 11.9.

    Actual: 3 sets/day on every window day EXCEPT the 7 days of wk5 (2027-02-01..07), which are
    marked 'malestar' and carry 5 sets/day that must NOT count. 23 non-marked days * 3 = 69.
    Actual average = 69 * 7/30 = 16.1. 16.1 > 1.3*11.9 (15.47) -> sobrecargado."""

    def _goal(self, conn):
        gid = goals.propose(conn, 1, "Bloque de prueba", "2027-01-04", kind="milestone",
                             deadline="2027-12-31")
        goals.activate(conn, gid)
        db.establecer_bloque_tipo(conn, 1, gid, "lineal")
        db.escribir_meta_musculo(conn, 1, gid, "pecho", 10.0)
        conn.commit()
        return gid

    def _poblar(self, conn):
        self._goal(conn)
        sid = 0
        d = V_WINDOW_START
        while d <= V_DAY:
            sid += 1
            if date(2027, 2, 1) <= d <= date(2027, 2, 7):
                _actividad(conn, 1, f"m{sid}", d.isoformat(), "pecho", 5)
            else:
                _actividad(conn, 1, f"s{sid}", d.isoformat(), "pecho", 3)
            d += timedelta(1)
        db.crear_periodo(conn, 1, "malestar", "2027-02-01", "2027-02-07")
        conn.commit()

    def test_hand_table_target_with_deload_and_a_marked_week_excluded(self):
        conn = _mkconn(self)
        self._poblar(conn)
        e = musculo.compute_ventana(conn, V_DAY.isoformat(), 1, 30)["pecho"]
        self.assertAlmostEqual(e.objetivo_series, 11.9)
        self.assertAlmostEqual(e.series_7d, 16.1)
        self.assertEqual(e.base_tipo, "meta")
        self.assertEqual(e.estado, "sobrecargado")
        self.assertEqual(e.version, musculo.VERSION_VENTANA)

    def test_two_people_never_mix(self):
        conn = _mkconn(self)
        conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'Otra persona')")
        conn.commit()
        self._poblar(conn)  # all of it is person 1's own
        e2 = musculo.compute_ventana(conn, V_DAY.isoformat(), 2, 30)["pecho"]
        self.assertEqual(e2.estado, "sin_datos")
        self.assertIsNone(e2.objetivo_series)


class ComputeVentanaSinMetaTest(unittest.TestCase):
    """Ruling 1's 'no target in the window' fallback -- 'biceps' (categoria 'brazo') carries no
    horizon target at all, so it always falls back to the person's own base rate over the chronic
    span ending at V_DAY (musculo.VENTANA['span_cronico'][30] == 90 days, musculo-ventana-v3,
    BODY-GIRO-VENTANAS-COLOR-1). That span INCLUDES the window itself, unlike v2's own span (which
    sat strictly before it) -- a history point 85+ days before the window (built for v2's 12-week
    lookback) now lands OUTSIDE the 90-day chronic span entirely, so both cases below are judged
    from the window's own 20 sets alone and read identically."""

    def _ventana(self, conn):
        sid = 0
        for i in range(10):
            sid += 1
            _actividad(conn, 1, f"w{sid}", (V_WINDOW_START + timedelta(i)).isoformat(), "brazo", 2)

    def test_with_an_older_history_point_outside_the_chronic_span_reads_the_window_alone(self):
        conn = _mkconn(self)
        hist_start = V_WINDOW_START - timedelta(1 + 12 * 7 - 1)
        _actividad(conn, 1, "h1", hist_start.isoformat(), "brazo", 4)
        _actividad(conn, 1, "h2", (hist_start + timedelta(14)).isoformat(), "brazo", 4)
        self._ventana(conn)
        e = musculo.compute_ventana(conn, V_DAY.isoformat(), 1, 30)["biceps"]
        self.assertIsNone(e.objetivo_series)
        self.assertEqual(e.base_tipo, "historial")
        self.assertAlmostEqual(e.base_semanal, 20 / (90 / 7))
        self.assertAlmostEqual(e.series_7d, 20 * 7 / 30)
        self.assertEqual(e.estado, "en_rango")

    def test_window_only_sets_clear_the_chronic_base_alone_not_historial_corto(self):
        """BODY-DESPENSA-PULIDO-1 ruling 2, widened by BODY-GIRO-VENTANAS-COLOR-1: the window's
        OWN 10 days already span musculo.MODELO['min_semanas_base'] (2) ISO weeks, so the chronic
        base is set from the window alone -- 'en_rango', never 'historial_corto' or 'sin_datos'."""
        conn = _mkconn(self)
        self._ventana(conn)  # window has data; nothing else anywhere in the chronic span
        e = musculo.compute_ventana(conn, V_DAY.isoformat(), 1, 30)["biceps"]
        self.assertIsNotNone(e.base_semanal)
        self.assertEqual(e.estado, "en_rango")


if __name__ == "__main__":
    unittest.main()
