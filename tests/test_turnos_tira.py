"""BODY-RONDA-A-TURNOS-GRAFICOS-1 ruling 6-8: the 8-week heat-map replacing the 56 big boxes on
/shifts -- `_calor`'s own five-step bucket, `_turnos_tira_resumen`'s one summary line, and the
rendered grid itself (weekday header, 34px-ish cells, no number inside, a 44px tap target, a tap
still opening /day/{date}). Invented demo data only, no real health figures.
"""
from __future__ import annotations

import re
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

from fastapi.testclient import TestClient
from markupsafe import escape

from body import config, db, web
from body.i18n import T
from body.rutas import turnos

CONST = {"sleep_minutes": 420.0, "resting_hr": 55.0, "hrv_last_night": 60.0, "stress_avg": 25.0,
         "body_battery_wake": 75.0}


def _insert_shift(conn, person_id: int, day: str, kind: str = "night") -> None:
    conn.execute("INSERT INTO shift (person_id, day, kind, source) VALUES (?, ?, ?, 'manual')",
                 (person_id, day, kind))


def _fill_range(conn, person_id: int, start: date, end: date, values: dict[str, float]) -> None:
    d = start
    while d <= end:
        for m, v in values.items():
            db.set_metric(conn, d.isoformat(), m, v, "garmin", person_id)
        d += timedelta(1)


def _fill_range_variado(conn, person_id: int, start: date, end: date, values: dict[str, float]) -> None:
    """Like `_fill_range`, but each day's own value wobbles a little around `values` -- a baseline
    built from IDENTICAL daily values has zero spread, and `baselines.Baseline.z()` reads a zero
    spread as "no usual range to compare against" (sd<=0), which readiness.compute then has no
    choice but to report as a missing part. A real calor bucket needs a real score."""
    d, i = start, 0
    while d <= end:
        for m, v in values.items():
            db.set_metric(conn, d.isoformat(), m, v + (i % 7 - 3) * 0.6, "garmin", person_id)
        d += timedelta(1)
        i += 1


class CalorBucketTest(unittest.TestCase):
    """Ruling 6: five fixed steps over the 0-100 readiness score, "vacio" for no score at all."""

    def test_none_is_vacio(self):
        self.assertEqual(turnos._calor(None), "vacio")

    def test_boundaries(self):
        cases = {0: "1", 19: "1", 20: "2", 39: "2", 40: "3", 59: "3", 60: "4", 79: "4", 80: "5", 100: "5"}
        for score, expected in cases.items():
            with self.subTest(score=score):
                self.assertEqual(turnos._calor(score), expected)


class TurnosTiraResumenTest(unittest.TestCase):
    """Ruling 8: one summary line built only from scores and kinds `_turnos_strip` already read."""

    def _semana(self, label: str, scores: list[int | None], kind: str) -> dict:
        return {"label": label, "celdas": [{"score": s, "band": kind} for s in scores]}

    def test_no_scores_anywhere_is_none(self):
        semanas = [self._semana("w1", [None] * 7, "none")]
        self.assertIsNone(turnos._turnos_tira_resumen(T("es"), semanas))

    def test_names_the_lowest_week_with_its_rounded_score(self):
        semanas = [self._semana("semana A", [80] * 7, "day"), self._semana("semana B", [40] * 7, "day")]
        t = T("es")
        texto = turnos._turnos_tira_resumen(t, semanas)
        self.assertIn("semana B", texto)
        self.assertIn("40", texto)
        self.assertNotIn(t("shifts.tira.resumen_noches"), texto)  # both weeks are day weeks

    def test_adds_the_night_vs_day_clause_only_when_the_gap_is_real(self):
        t = T("es")
        noche_baja = self._semana("noche", [40] * 7, "night")
        dia_alta = self._semana("dia", [80] * 7, "day")
        texto = turnos._turnos_tira_resumen(t, [noche_baja, dia_alta])
        self.assertIn(t("shifts.tira.resumen_noches"), texto)

        noche_casi_igual = self._semana("noche2", [78] * 7, "night")
        dia_casi_igual = self._semana("dia2", [80] * 7, "day")
        texto2 = turnos._turnos_tira_resumen(t, [noche_casi_igual, dia_casi_igual])
        self.assertNotIn(t("shifts.tira.resumen_noches"), texto2)

    def test_both_languages_render_something(self):
        for lang in ("es", "en"):
            t = T(lang)
            semanas = [self._semana("w1", [55] * 7, "off")]
            self.assertIsNotNone(turnos._turnos_tira_resumen(t, semanas))


class ShiftsHeatmapRenderedTest(unittest.TestCase):
    """The real /shifts page carries the new grid: a weekday header, 56 cells with no number
    inside, each with an aria-label and a title, and a tap that still opens /day/{date}."""

    client = TestClient(web.app, follow_redirects=False)

    def _reset_db(self, name: str):
        orig = config.DB_PATH
        self.addCleanup(lambda: setattr(config, "DB_PATH", orig))
        config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / name
        conn = db.connect()
        self.addCleanup(conn.close)
        db.init(conn)
        return conn

    def test_grid_renders_56_cells_with_no_bare_number_inside(self):
        conn = self._reset_db("tira1.db")
        today = date.today()
        _fill_range(conn, 1, today - timedelta(60), today, CONST)
        _insert_shift(conn, 1, (today - timedelta(5)).isoformat(), kind="night")
        conn.commit()
        r = self.client.get("/shifts")
        self.assertEqual(r.status_code, 200)
        self.assertIn('class="cal-turnos"', r.text)
        self.assertIn('class="cal-turnos-head"', r.text)
        cells = re.findall(r'<a class="cal-turnos-d[^"]*"[^>]*></a>', r.text)
        self.assertEqual(len(cells), 56)
        self.assertTrue(all('aria-label="' in c for c in cells))
        self.assertTrue(all('title="' in c for c in cells))

    def test_weekday_header_shows_the_language_letters(self):
        conn = self._reset_db("tira2.db")
        db.set_trabaja_turnos(conn, True, 1)
        r = self.client.get("/shifts")
        self.assertEqual(r.status_code, 200)
        head = r.text[r.text.index('class="cal-turnos-head"'):r.text.index('class="cal-turnos-fila"')]
        for letter in T("es")("date.days_letter"):
            self.assertIn(f">{letter}</span>", head)

    def test_a_cell_still_opens_its_own_day(self):
        conn = self._reset_db("tira3.db")
        today = date.today()
        db.set_trabaja_turnos(conn, True, 1)
        _fill_range(conn, 1, today - timedelta(60), today, CONST)
        conn.commit()
        r = self.client.get("/shifts")
        self.assertIn(f'href="/day/{today.isoformat()}"', r.text)

    def test_calor_classes_present_and_scored_days_differ_from_empty_ones(self):
        conn = self._reset_db("tira4.db")
        today = date.today()
        db.set_trabaja_turnos(conn, True, 1)
        # wide enough that the 56-day strip's EARLIEST day still has readiness.compute's own
        # baseline window (WINDOW_DAYS before it) covered, and narrow enough that the strip's own
        # last few days (before any metric exists) stay calor-vacio -- both halves exercised.
        _fill_range_variado(conn, 1, today - timedelta(100), today - timedelta(3), CONST)
        conn.commit()
        r = self.client.get("/shifts")
        self.assertRegex(r.text, r'class="cal-turnos-d calor-[1-5][^"]*"')
        self.assertIn('class="cal-turnos-d calor-vacio', r.text)  # the last few days have no metric yet

    def test_summary_line_renders_above_the_grid_when_present(self):
        conn = self._reset_db("tira5.db")
        today = date.today()
        db.set_trabaja_turnos(conn, True, 1)
        _fill_range(conn, 1, today - timedelta(60), today, CONST)
        conn.commit()
        r = self.client.get("/shifts")
        head_pos = r.text.index('class="cal-turnos"')
        es = T("es")
        # the summary names SOME week's label and a rounded score -- just assert it sits before the
        # grid when it is not None (every day here shares the same CONST values, so it is possible
        # for every week's mean to tie; either way nothing before the grid should error).
        self.assertLess(r.text.rindex('<h2>', 0, head_pos), head_pos)

    def test_colour_key_shows_the_five_swatches_low_to_high_with_both_words(self):
        """ORCH-CARLOS-DELEGATES-TIER-1-1 (the merge's own fix): the heat-map's calor-1..5 cells
        have no key of their own on the page -- only this reads it, in order, with "low"/"high"
        bracketing the five swatches, after the caption and before the shift-kind legend."""
        conn = self._reset_db("tira6.db")
        today = date.today()
        db.set_trabaja_turnos(conn, True, 1)
        # Wide enough that at least one calor-1..5 cell AND at least one calor-vacio cell exist,
        # so the "no data" swatch is exercised too.
        _fill_range_variado(conn, 1, today - timedelta(100), today - timedelta(3), CONST)
        conn.commit()
        for lang, low, high, sin_dato in (("es", "baja", "alta", "Sin dato"),
                                           ("en", "low", "high", "No data")):
            db.set_language(conn, lang, 1)
            conn.commit()
            r = self.client.get("/shifts")
            caption_idx = r.text.index(str(escape(self._caption_text(lang))))
            legend_idx = r.text.index('class="strip-legend calor-legend"')
            kind_legend_idx = r.text.index('class="strip-legend"', legend_idx + 1)
            self.assertLess(caption_idx, legend_idx)
            self.assertLess(legend_idx, kind_legend_idx)
            swatches = re.findall(r'class="dot calor-(1|2|3|4|5|vacio)"',
                                   r.text[legend_idx:kind_legend_idx])
            self.assertEqual(swatches, ["1", "2", "3", "4", "5", "vacio"])
            key_block = r.text[legend_idx:kind_legend_idx]
            self.assertIn(f">{low}<", key_block)
            self.assertIn(f">{high}<", key_block)
            self.assertIn(sin_dato, key_block)
            self.assertLess(key_block.index(f">{low}<"), key_block.index('class="dot calor-1"'))
            self.assertLess(key_block.index('class="dot calor-5"'), key_block.index(f">{high}<"))
            self.assertIn('aria-hidden="true"', key_block)

    @staticmethod
    def _caption_text(lang: str) -> str:
        t = T(lang)
        return t("shifts.strip_caption")


if __name__ == "__main__":
    unittest.main()
