"""BODY-MUSCULO-FOCO-2: five defects in the muscle detail panel (BODY-MUSCULO-FOCO-1, live since
f5af47a on 8 Dec) -- four measured live by the Personal desk at 375px, signed in (fields only,
never values); one measured by the orchestrator on invented demo data. Each fact is said once, the
panel fits at 375px, and every window on it ends today. Invented demo data only, every test module
imports tests/_isolate.py first (BODY-WEB-ESTRUCTURA rule).
"""
from __future__ import annotations

import re
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

from fastapi.testclient import TestClient

from tests._db import open_conn

from body import config, db, garmin_adapter, identity, musculo_detalle, web
from body.i18n import T
from body.rutas import cuerpo_musculo

ROOT = Path(__file__).resolve().parent.parent

DAY = date(2027, 6, 15)  # a Tuesday, far from any real calendar concern


def _mkconn(case: unittest.TestCase):
    conn = open_conn(case, Path(tempfile.mkdtemp(dir=TMP)) / "t.db")
    db.init(conn)
    return conn


def _actividad(conn, person_id: int, source_id: str, day: str, categorias) -> None:
    conn.execute(
        "INSERT INTO activity (person_id, source_id, day, start_local, type, name, source) "
        "VALUES (?, ?, ?, ?, 'strength_training', NULL, 'garmin')",
        (person_id, source_id, day, f"{day}T07:00:00"))
    conn.commit()
    sets = [garmin_adapter.ExerciseSet(set_type="active", category=c, exercise="x", reps=8.0, weight_value=None,
                                        weight_unit=None, duration_s=30.0, start_local=f"{day}T07:00:00")
            for c in categorias]
    db.save_exercise_sets(conn, person_id, "garmin", source_id, sets)
    conn.commit()


def _set(category="pecho", reps=10.0, weight_value=50.0, weight_unit="kg", start_local="2027-06-15T07:00:00"):
    return garmin_adapter.ExerciseSet(set_type="active", category=category, exercise="x", reps=reps,
                                       weight_value=weight_value, weight_unit=weight_unit, duration_s=30.0,
                                       start_local=start_local)


def _actividad_cargada(conn, person_id: int, source_id: str, day: str, sets) -> None:
    conn.execute(
        "INSERT INTO activity (person_id, source_id, day, start_local, type, name, source) "
        "VALUES (?, ?, ?, ?, 'strength_training', NULL, 'garmin')",
        (person_id, source_id, day, f"{day}T07:00:00"))
    conn.commit()
    db.save_exercise_sets(conn, person_id, "garmin", source_id, sets)
    conn.commit()


client = TestClient(web.app, follow_redirects=False)


def _reset_db(tc: unittest.TestCase):
    orig = config.DB_PATH
    tc.addCleanup(lambda: setattr(config, "DB_PATH", orig))
    tc.addCleanup(web.app.dependency_overrides.clear)
    config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "ruta.db"
    conn = db.connect()
    tc.addCleanup(conn.close)
    db.ensure_ready(conn)
    return conn


def _use(person_id: int) -> None:
    web.app.dependency_overrides[identity.current_person_id] = (lambda pid=person_id: pid)


def _mk_person(conn, lang: str = "es") -> int:
    cur = conn.execute(
        "INSERT INTO person (display_name, timezone, language) VALUES (?, 'America/Bogota', ?)", ("P", lang))
    conn.commit()
    return cur.lastrowid


# ---- defect 1/2: two tiles, no Recovery tile, grid fits at 375px ------------------------------------

class TwoTilesNoRecoveryTileTest(unittest.TestCase):
    def test_exactly_two_tiles_render(self):
        conn = _reset_db(self)
        pid = _mk_person(conn)
        _use(pid)
        r = client.get(f"/cuerpo/musculo/pecho?dia={DAY.isoformat()}")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.text.count('<div class="musculo-tile">'), 2)

    def test_no_recovery_tile_title_in_either_language(self):
        conn = _reset_db(self)
        pid = _mk_person(conn)
        _use(pid)
        r = client.get(f"/cuerpo/musculo/pecho?dia={DAY.isoformat()}")
        self.assertEqual(r.status_code, 200)
        self.assertNotIn('<p class="musculo-tile-titulo">Recuperación</p>', r.text)

        conn2 = _reset_db(self)
        pid_en = _mk_person(conn2, lang="en")
        _use(pid_en)
        r_en = client.get(f"/cuerpo/musculo/pecho?dia={DAY.isoformat()}")
        self.assertEqual(r_en.status_code, 200)
        self.assertNotIn('<p class="musculo-tile-titulo">Recovery</p>', r_en.text)

    def test_tile_recuperacion_builder_is_gone(self):
        self.assertFalse(hasattr(cuerpo_musculo, "_tile_recuperacion"))


# ---- defect 2: the verdict carries what the Recovery tile used to say ------------------------------

class VerdictFoldsRecoveryTest(unittest.TestCase):
    def test_solo_suave_now_says_recovered_in_both_languages(self):
        es = cuerpo_musculo._veredicto_texto(T("es"), {"codigo": "solo_suave"})
        en = cuerpo_musculo._veredicto_texto(T("en"), {"codigo": "solo_suave"})
        self.assertIn("recuperado", es.lower())
        self.assertIn("liviano", es.lower())
        self.assertIn("recovered", en.lower())
        self.assertIn("light work", en.lower())

    def test_descansar_hasta_still_carries_the_day_and_part_of_day(self):
        veredicto = {"codigo": "descansar_hasta", "desde": "2027-06-20T10:00:00"}  # a Sunday morning
        es = cuerpo_musculo._veredicto_texto(T("es"), veredicto)
        en = cuerpo_musculo._veredicto_texto(T("en"), veredicto)
        self.assertIn("domingo", es.lower())
        self.assertIn("sunday", en.lower())
        self.assertIn("mañana", es.lower())
        self.assertIn("morning", en.lower())


# ---- defect 2: the why-line is gone from the panel ---------------------------------------------------

class WhyLineAbsentTest(unittest.TestCase):
    def test_frase_builder_is_gone(self):
        self.assertFalse(hasattr(cuerpo_musculo, "_frase_estado"))

    def test_the_old_why_line_sentence_never_renders(self):
        conn = _reset_db(self)
        pid = _mk_person(conn)
        _use(pid)
        r = client.get(f"/cuerpo/musculo/pecho?dia={DAY.isoformat()}")
        self.assertEqual(r.status_code, 200)
        self.assertNotIn("series en los últimos 7 días", r.text)
        self.assertNotIn("series por semana en promedio", r.text)


# ---- defect 3: no stray night-shift chip -------------------------------------------------------------

class NoNightShiftChipTest(unittest.TestCase):
    def test_chip_key_removed_from_both_languages(self):
        es = T("es")
        en = T("en")
        self.assertEqual(es("musculo.detalle.sug.dia_turno.chip"), "musculo.detalle.sug.dia_turno.chip")
        self.assertEqual(en("musculo.detalle.sug.dia_turno.chip"), "musculo.detalle.sug.dia_turno.chip")

    def test_css_rule_is_gone(self):
        css = (ROOT / "body" / "static" / "body.css").read_text(encoding="utf-8")
        self.assertNotIn("musculo-sugerencia-chip", css)

    def test_dia_turno_suggestion_renders_with_no_chip_markup(self):
        conn = _reset_db(self)
        pid = _mk_person(conn)
        _use(pid)
        _actividad(conn, pid, "a1", DAY.isoformat(), ["pecho"])  # recuperando: trained today
        conn.execute("INSERT INTO shift (person_id, day, kind, code, start_local, end_local, source) "
                     "VALUES (?, ?, 'off', NULL, NULL, NULL, 'manual')", (pid, (DAY + timedelta(1)).isoformat()))
        conn.commit()
        r = client.get(f"/cuerpo/musculo/pecho?dia={DAY.isoformat()}")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Buen día para entrenar", r.text)
        self.assertNotIn("chip night", r.text)
        self.assertNotIn("musculo-sugerencia-chip", r.text)


# ---- defect 4: a muscle with nothing ever logged says so once ---------------------------------------

class NuncaEntrenadoTest(unittest.TestCase):
    def _seed_never_trained_pecho(self, conn, pid):
        # hay_datos globally true (a recent set elsewhere), but nothing ever logged for pecho's own
        # exercises (bench_press/flye/push_up/pecho).
        _actividad(conn, pid, "a1", (DAY - timedelta(days=2)).isoformat(), ["pierna"])

    def test_detalle_flags_nunca_entrenado_and_picks_the_first_two_exercises(self):
        conn = _mkconn(self)
        self._seed_never_trained_pecho(conn, 1)
        datos = musculo_detalle.detalle(conn, 1, "pecho", DAY.isoformat(), 7)
        self.assertTrue(datos["nunca_entrenado"])
        empezar = next(s for s in datos["sugerencias"] if s["codigo"] == "empezar")
        self.assertEqual(empezar["a"], "bench_press")
        self.assertEqual(empezar["b"], "flye")
        self.assertNotIn("ejercicio_olvidado", [s["codigo"] for s in datos["sugerencias"]])

    def test_one_start_with_line_and_no_per_row_never_logged_in_spanish(self):
        conn = _reset_db(self)
        pid = _mk_person(conn, lang="es")
        _use(pid)
        self._seed_never_trained_pecho(conn, pid)
        r = client.get(f"/cuerpo/musculo/pecho?dia={DAY.isoformat()}")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.text.count("empieza con"), 1)
        # "sin registrar" still names the Last trained tile exactly once -- never once per row too.
        self.assertEqual(r.text.count("sin registrar"), 1)
        self.assertIn("Press de banca", r.text)
        self.assertIn("Aperturas (flye)", r.text)

    def test_one_start_with_line_and_no_per_row_never_logged_in_english(self):
        conn = _reset_db(self)
        pid = _mk_person(conn, lang="en")
        _use(pid)
        self._seed_never_trained_pecho(conn, pid)
        r = client.get(f"/cuerpo/musculo/pecho?dia={DAY.isoformat()}")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.text.count("start with"), 1)
        self.assertEqual(r.text.count("never logged"), 1)


class PartlyLoggedUnchangedTest(unittest.TestCase):
    def test_rows_keep_their_own_per_row_text(self):
        conn = _reset_db(self)
        pid = _mk_person(conn, lang="es")
        _use(pid)
        _actividad(conn, pid, "a1", (DAY - timedelta(days=2)).isoformat(), ["pierna"])  # hay_datos
        _actividad(conn, pid, "a2", (DAY - timedelta(days=100)).isoformat(), ["pecho"])  # one exercise, long ago
        datos = musculo_detalle.detalle(conn, pid, "pecho", DAY.isoformat(), 7)
        self.assertFalse(datos["nunca_entrenado"])
        r = client.get(f"/cuerpo/musculo/pecho?dia={DAY.isoformat()}")
        self.assertEqual(r.status_code, 200)
        self.assertIn("última vez:", r.text)
        self.assertIn("sin registrar", r.text)


# ---- defect 5: every window ends today, and a positive average never prints as zero -----------------

class RollingBucketsTest(unittest.TestCase):
    def test_a_session_27_days_back_reaches_the_first_bar_and_a_positive_four_week_average(self):
        conn = _mkconn(self)
        hace_27_dias = (DAY - timedelta(days=27)).isoformat()
        _actividad_cargada(conn, 1, "a1", hace_27_dias, [_set(start_local=f"{hace_27_dias}T07:00:00")] * 3)
        for dias in (7, 30, 90):
            with self.subTest(dias=dias):
                datos = musculo_detalle.detalle(conn, 1, "pecho", DAY.isoformat(), dias)
                self.assertGreater(datos["semanas4"][0]["series"], 0)
                self.assertIsNotNone(datos["volumen"])
                self.assertGreater(datos["volumen"]["promedio4"], 0)

    def test_last_bar_label_is_a_plain_last_7_days_not_this_week_so_far(self):
        conn = _reset_db(self)
        pid = _mk_person(conn)
        _use(pid)
        _actividad(conn, pid, "a1", DAY.isoformat(), ["pecho"])
        r = client.get(f"/cuerpo/musculo/pecho?dia={DAY.isoformat()}")
        self.assertEqual(r.status_code, 200)
        self.assertNotIn("Esta semana (en curso)", r.text)
        # the tile's own title and the chart's last-bar label both read "Últimos 7 días" now.
        self.assertEqual(r.text.count("Últimos 7 días"), 2)


class NumSeriesNeverZeroTest(unittest.TestCase):
    """BODY-MUSCULO-FOCO-2 (defect 5): a weekly set average between 0 and 1 keeps its one decimal,
    never collapses to the bare "0" a true zero prints."""

    def test_point_seven_prints_with_one_decimal(self):
        self.assertEqual(cuerpo_musculo._num_series(T("es"), 0.7), "0,7")
        self.assertEqual(cuerpo_musculo._num_series(T("en"), 0.7), "0.7")

    def test_true_zero_prints_as_a_bare_zero(self):
        self.assertEqual(cuerpo_musculo._num_series(T("es"), 0.0), "0")
        self.assertEqual(cuerpo_musculo._num_series(T("en"), 0.0), "0")

    def test_a_tiny_positive_average_never_prints_as_a_bare_zero(self):
        self.assertNotEqual(cuerpo_musculo._num_series(T("en"), 0.03), "0")
        self.assertNotEqual(cuerpo_musculo._num_series(T("es"), 0.03), "0")

    def test_a_value_that_rounds_to_a_whole_number_still_prints_whole(self):
        self.assertEqual(cuerpo_musculo._num_series(T("en"), 13.96), "14")


class MusculoFoco2CssStaticTest(unittest.TestCase):
    """The static convention tests/test_musculo_foco.py's own MusculoFocoCssStaticTest already
    uses: the suite cannot run a browser, so the grid rule is pinned on the source text."""

    @classmethod
    def setUpClass(cls):
        cls.css = (ROOT / "body" / "static" / "body.css").read_text(encoding="utf-8")

    def test_two_column_wrapping_grid(self):
        self.assertIn(
            ".musculo-tiles{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px;margin-top:10px}",
            self.css)

    def test_tile_has_no_min_width(self):
        inicio = self.css.index(".musculo-tile{")
        fin = self.css.index("}", inicio)
        self.assertIn("min-width:0", self.css[inicio:fin])

    def test_tile_value_wraps_instead_of_overflowing(self):
        inicio = self.css.index(".musculo-tile-valor{")
        fin = self.css.index("}", inicio)
        self.assertIn("overflow-wrap:anywhere", self.css[inicio:fin])


if __name__ == "__main__":
    unittest.main()
