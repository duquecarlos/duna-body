"""BODY-MUSCULO-19-1 (BODY-MUSCULO-INDIVIDUAL-1-INV): the ONE exercise/categoria -> muscle table
(anatomia.EJERCICIO_REGIONES) read by both the watch path and the manual path, musculo.
series_por_dia's own weighted counting, all 19 of anatomia.REGIONES' muscles judged by
musculo.compute/compute_ventana, and musculo.categorias_sin_mapa's own honest, counted gap.
"""
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

from tests._db import open_conn

from body import anatomia, db, garmin_adapter, musculo

# An arbitrary anchor day, far from any real calendar concern -- only the deltas below matter.
DAY = date(2027, 3, 15)
ACUTE_START = DAY - timedelta(6)

MUSCLE_CLAVES = frozenset(r["clave"] for r in anatomia.REGIONES if r["tipo"] == "musculo")


def _mkconn(case: unittest.TestCase) -> "db.sqlite3.Connection":
    conn = open_conn(case, Path(tempfile.mkdtemp(dir=TMP)) / "t19.db")
    db.init(conn)
    return conn


def _insert_activity(conn, person_id, source_id, day, type_="strength_training"):
    conn.execute(
        "INSERT INTO activity (person_id, source_id, day, start_local, type, name, source) "
        "VALUES (?, ?, ?, ?, ?, NULL, 'garmin')",
        (person_id, source_id, day, f"{day}T07:00:00", type_))


def _set(category, set_type="active", exercise="ejercicio", reps=8.0, weight_value=50.0,
         weight_unit="kg", duration_s=30.0, start_local="2027-01-01T07:00:00"):
    return garmin_adapter.ExerciseSet(
        set_type=set_type, category=category, exercise=exercise, reps=reps,
        weight_value=weight_value, weight_unit=weight_unit, duration_s=duration_s, start_local=start_local)


def _actividad_con_sets(conn, person_id, source_id, day, categorias):
    """One watch activity on `day` with one active set per entry in `categorias` (garmin_category,
    never corrected) -- the watch path."""
    _insert_activity(conn, person_id, source_id, day)
    conn.commit()
    db.save_exercise_sets(conn, person_id, "garmin", source_id, [_set(c) for c in categorias])
    conn.commit()


class SetsEnReloj(unittest.TestCase):
    """Ruling 5: a real watch category, Garmin's FIT vocabulary (exactly as exercises[].category
    reaches db.save_exercise_sets -- BODY-MUSCULO-INDIVIDUAL-1-INV's own bug: this used to light
    nothing at all)."""

    def test_bench_press_counts_pecho_1_triceps_half_hombros_half(self):
        conn = _mkconn(self)
        _actividad_con_sets(conn, 1, "a1", ACUTE_START.isoformat(), ["BENCH_PRESS"])
        estados = musculo.compute(conn, DAY.isoformat(), 1)
        self.assertEqual(estados["pecho"].series_7d, 1.0)
        self.assertEqual(estados["triceps"].series_7d, 0.5)
        self.assertEqual(estados["hombros"].series_7d, 0.5)

    def test_mixed_case_with_a_space_normalizes_the_same(self):
        conn = _mkconn(self)
        _actividad_con_sets(conn, 1, "a1", ACUTE_START.isoformat(), ["Bench Press"])
        estados = musculo.compute(conn, DAY.isoformat(), 1)
        self.assertEqual(estados["pecho"].series_7d, 1.0)
        self.assertEqual(estados["triceps"].series_7d, 0.5)
        self.assertEqual(estados["hombros"].series_7d, 0.5)

    def test_shrug_lights_trapecio_only(self):
        conn = _mkconn(self)
        _actividad_con_sets(conn, 1, "a1", ACUTE_START.isoformat(), ["SHRUG"])
        estados = musculo.compute(conn, DAY.isoformat(), 1)
        self.assertEqual(estados["trapecio"].series_7d, 1.0)
        for clave in MUSCLE_CLAVES - {"trapecio"}:
            self.assertEqual(estados[clave].series_7d, 0, clave)

    def test_cardio_lights_nothing(self):
        conn = _mkconn(self)
        _actividad_con_sets(conn, 1, "a1", ACUTE_START.isoformat(), ["CARDIO"])
        estados = musculo.compute(conn, DAY.isoformat(), 1)
        for e in estados.values():
            self.assertEqual(e.series_7d, 0)

    def test_an_unknown_category_lights_nothing(self):
        conn = _mkconn(self)
        _actividad_con_sets(conn, 1, "a1", ACUTE_START.isoformat(), ["ZERCHER_THING"])
        estados = musculo.compute(conn, DAY.isoformat(), 1)
        for e in estados.values():
            self.assertEqual(e.series_7d, 0)


class SetCorregido(unittest.TestCase):
    def test_a_corrected_set_counts_through_the_persons_categoria(self):
        conn = _mkconn(self)
        _insert_activity(conn, 1, "a1", ACUTE_START.isoformat())
        conn.commit()
        db.save_exercise_sets(conn, 1, "garmin", "a1", [_set("BENCH_PRESS")])
        db.correct_exercise_set(conn, 1, "garmin", "a1", 1, category="pierna")
        conn.commit()
        estados = musculo.compute(conn, DAY.isoformat(), 1)
        self.assertEqual(estados["cuadriceps"].series_7d, 1.0)
        self.assertEqual(estados["isquios"].series_7d, 1.0)
        # The watch's own raw category (pecho/triceps/hombros) never counts once corrected.
        self.assertEqual(estados["pecho"].series_7d, 0)
        self.assertEqual(estados["triceps"].series_7d, 0)
        self.assertEqual(estados["hombros"].series_7d, 0)


class TodasLasDiecinueveRegiones(unittest.TestCase):
    """Ruling 2: compute and compute_ventana both carry a state for all 19 muscles, every time."""

    def test_compute_returns_all_nineteen(self):
        conn = _mkconn(self)
        estados = musculo.compute(conn, DAY.isoformat(), 1)
        self.assertEqual(set(estados), MUSCLE_CLAVES)
        self.assertEqual(len(MUSCLE_CLAVES), 19)

    def test_compute_ventana_returns_all_nineteen_for_every_window(self):
        conn = _mkconn(self)
        for dias in (7, 30, 90):
            estados = musculo.compute_ventana(conn, DAY.isoformat(), 1, dias)
            self.assertEqual(set(estados), MUSCLE_CLAVES, dias)


class CategoriasSinMapa(unittest.TestCase):
    """Ruling 4: every normalized categoria on an active, not-excluded set that is NOT a key of
    anatomia.EJERCICIO_REGIONES, with its set count -- a known-empty categoria (cardio) never
    appears, a mapped one (bench_press) never appears, only the truly unknown ones do."""

    def test_unmapped_category_is_counted(self):
        conn = _mkconn(self)
        _actividad_con_sets(conn, 1, "a1", ACUTE_START.isoformat(), ["ZERCHER_THING", "ZERCHER_THING"])
        gap = musculo.categorias_sin_mapa(conn, 1, ACUTE_START, DAY)
        self.assertEqual(gap, {"zercher_thing": 2})

    def test_cardio_known_empty_is_never_in_the_gap(self):
        conn = _mkconn(self)
        _actividad_con_sets(conn, 1, "a1", ACUTE_START.isoformat(), ["CARDIO"])
        gap = musculo.categorias_sin_mapa(conn, 1, ACUTE_START, DAY)
        self.assertEqual(gap, {})

    def test_mapped_category_is_never_in_the_gap(self):
        conn = _mkconn(self)
        _actividad_con_sets(conn, 1, "a1", ACUTE_START.isoformat(), ["BENCH_PRESS"])
        gap = musculo.categorias_sin_mapa(conn, 1, ACUTE_START, DAY)
        self.assertEqual(gap, {})

    def test_excluded_and_rest_sets_never_count_toward_the_gap(self):
        conn = _mkconn(self)
        _insert_activity(conn, 1, "a1", ACUTE_START.isoformat())
        conn.commit()
        db.save_exercise_sets(conn, 1, "garmin", "a1", [
            _set("ZERCHER_THING"),
            _set(None, set_type="rest", exercise=None, reps=None, weight_value=None, weight_unit=None),
        ])
        db.set_series_excluida(conn, 1, "garmin", "a1", 1, True)
        conn.commit()
        gap = musculo.categorias_sin_mapa(conn, 1, ACUTE_START, DAY)
        self.assertEqual(gap, {})

    def test_no_sets_at_all_gives_an_empty_gap(self):
        conn = _mkconn(self)
        gap = musculo.categorias_sin_mapa(conn, 1, ACUTE_START, DAY)
        self.assertEqual(gap, {})


if __name__ == "__main__":
    unittest.main()
