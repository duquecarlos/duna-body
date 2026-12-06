"""BODY-REDISENO-2-TENDENCIAS: the Trends screen rebuilt around the mock Carlos approved 3 Dec
2026 (shared ruling A) -- the painted hero (ruling B, fallback when the art is missing), the
figure's own biggest-mover sentence (ruling 2), the measures grid (ruling 3), what pulled
readiness down most often (ruling 4), and the blocks the mock drops (ruling 5/shared ruling G).
Invented demo data only, no real health figures.
"""
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

from fastapi.testclient import TestClient

from body import config, db, identity, profile, web
from body.i18n import T
from body.rutas import comun, tendencias

PERSON_A = 1


def _conn(case: unittest.TestCase):
    orig_db_path = config.DB_PATH
    case.addCleanup(lambda: setattr(config, "DB_PATH", orig_db_path))
    config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "a.db"
    conn = db.connect()
    case.addCleanup(conn.close)
    db.init(conn)
    return conn


def _as(person_id: int) -> None:
    web.app.dependency_overrides[identity.current_person_id] = lambda: person_id


def _fill(conn, key: str, start: date, n: int, value: float, step: float = 0.0,
         source: str = "garmin", person_id: int = PERSON_A) -> None:
    for i in range(n):
        d = start + timedelta(i)
        db.set_metric(conn, d.isoformat(), key, value + (i % 7) * step, source, person_id)


# ------------------------------------------------------------------ ruling B: the painted hero


class HeroFallbackTest(unittest.TestCase):
    """The hero renders only while the art file exists -- checked once at import and patched
    directly here (never a real file write), both ways."""

    def setUp(self):
        self.conn = _conn(self)
        _as(PERSON_A)
        _fill(self.conn, "resting_hr", date(2026, 9, 1), 30, 55)
        self.conn.commit()
        self.client = TestClient(web.app, follow_redirects=False)

    def test_hero_image_renders_when_the_art_exists(self):
        with mock.patch.object(tendencias, "HERO_DISPONIBLE", True):
            page = self.client.get("/trends").text
        self.assertIn('class="hero-tendencias"', page)
        self.assertIn("escenas/tendencias.webp", page)
        self.assertNotIn('<div class="top">', page)

    def test_plain_title_row_renders_when_the_art_is_missing(self):
        with mock.patch.object(tendencias, "HERO_DISPONIBLE", False):
            page = self.client.get("/trends").text
        self.assertNotIn('class="hero-tendencias"', page)
        self.assertIn('<div class="top">', page)


# ------------------------------------------------------------------ _rango_banda (carried over
# from the retired KPI strip's own _kpi_banda -- the band still flags a grid card out of range)


class RangoBandaTest(unittest.TestCase):
    def test_below_the_band(self):
        self.assertEqual(tendencias._rango_banda(10.0, 20.0, 30.0), "abajo")

    def test_above_the_band(self):
        self.assertEqual(tendencias._rango_banda(40.0, 20.0, 30.0), "arriba")

    def test_inside_the_band(self):
        self.assertEqual(tendencias._rango_banda(25.0, 20.0, 30.0), "dentro")

    def test_boundary_values_count_as_inside(self):
        self.assertEqual(tendencias._rango_banda(20.0, 20.0, 30.0), "dentro")
        self.assertEqual(tendencias._rango_banda(30.0, 20.0, 30.0), "dentro")

    def test_no_figure_means_no_banda(self):
        self.assertIsNone(tendencias._rango_banda(None, 20.0, 30.0))


# ------------------------------------------------------------------ ruling 2: the biggest mover,
# pure -- fake profiles/windows built directly, no database at all.


def _perfil(all_mean, low, high, last30, months=None):
    return profile.MetricProfile(key="k", months=months or [], all_mean=all_mean, low=low, high=high,
                                 last30=last30, prev30=None, weekday=[None] * 7, days=30, first_day="2026-01-01")


_DEFS = {
    "a": {"better": "higher", "origen": "garmin"},
    "b": {"better": "lower", "origen": "garmin"},
    "n": {"better": "neutral", "origen": "garmin"},
    "s": {"better": "higher", "origen": "self"},
}


class BiggestMoverPureTest(unittest.TestCase):
    def test_above_threshold_is_picked_as_better(self):
        profiles = {"a": _perfil(all_mean=50, low=45, high=55, last30=65)}  # spread 10, 1.5x away, higher is better
        mover = tendencias._biggest_mover(_DEFS, profiles, {}, ["a"], None)
        self.assertEqual(mover["key"], "a")
        self.assertTrue(mover["mejor"])

    def test_above_threshold_is_picked_as_worse_for_a_lower_is_better_metric(self):
        profiles = {"b": _perfil(all_mean=50, low=45, high=55, last30=65)}  # higher figure, but lower is better
        mover = tendencias._biggest_mover(_DEFS, profiles, {}, ["b"], None)
        self.assertEqual(mover["key"], "b")
        self.assertFalse(mover["mejor"])

    def test_below_the_minimum_spread_is_no_mover_at_all(self):
        profiles = {"a": _perfil(all_mean=50, low=45, high=55, last30=52)}  # 0.2x the spread
        self.assertIsNone(tendencias._biggest_mover(_DEFS, profiles, {}, ["a"], None))

    def test_neutral_direction_metric_is_never_a_mover(self):
        profiles = {"n": _perfil(all_mean=50, low=45, high=55, last30=70)}
        self.assertIsNone(tendencias._biggest_mover(_DEFS, profiles, {}, ["n"], None))

    def test_sparse_self_measured_metric_is_excluded(self):
        profiles = {"s": profile.MetricProfile(key="s", months=[], all_mean=50, low=45, high=55, last30=70,
                                               prev30=None, weekday=[None] * 7, days=2, first_day="2026-01-01")}
        self.assertIsNone(tendencias._biggest_mover(_DEFS, profiles, {}, ["s"], None))

    def test_the_largest_distance_among_candidates_wins(self):
        profiles = {"a": _perfil(all_mean=50, low=45, high=55, last30=65),   # 1.5x
                    "b": _perfil(all_mean=50, low=45, high=55, last30=90)}  # 4.0x
        mover = tendencias._biggest_mover(_DEFS, profiles, {}, ["a", "b"], None)
        self.assertEqual(mover["key"], "b")

    def test_a_window_mean_is_used_when_start_is_given(self):
        w = profile.Window(start=date(2026, 9, 1), end=date(2026, 9, 7), values={}, mean=65, prev_mean=None)
        profiles = {"a": _perfil(all_mean=50, low=45, high=55, last30=50)}  # last30 alone would show no mover
        mover = tendencias._biggest_mover(_DEFS, profiles, {"a": w}, ["a"], date(2026, 9, 1))
        self.assertEqual(mover["key"], "a")

    def test_no_profile_at_all_is_skipped(self):
        self.assertIsNone(tendencias._biggest_mover(_DEFS, {}, {}, ["a"], None))


# ------------------------------------------------------------------ ruling 2: the mover sentence,
# rendered through the real /trends route.

HOY = date(2026, 12, 1)


class MoverRenderedTest(unittest.TestCase):
    def setUp(self):
        self.conn = _conn(self)
        _as(PERSON_A)
        # resting_hr stable (never a mover); hrv_last_night spikes far above its own all-history
        # mean on the last 30 days -- higher is better, so this reads as "better than usual".
        _fill(self.conn, "resting_hr", HOY - timedelta(119), 120, 55)
        _fill(self.conn, "hrv_last_night", HOY - timedelta(119), 90, 45)
        _fill(self.conn, "hrv_last_night", HOY - timedelta(29), 30, 75)
        self.conn.commit()
        patcher = mock.patch.object(comun, "_today_local", return_value=HOY)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.client = TestClient(web.app, follow_redirects=False)

    def test_mover_sentence_names_the_metric_and_reads_better(self):
        page = self.client.get("/trends").text
        t = T("es")
        self.assertIn(t("metric.hrv_last_night"), page.split("tendencias-mover")[1][:400])
        self.assertIn("mejor que tu habitual", page)

    def test_mover_sentence_absent_when_nothing_moved_enough(self):
        config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "flat.db"
        conn = db.connect()
        self.addCleanup(conn.close)
        db.init(conn)
        _fill(conn, "resting_hr", HOY - timedelta(119), 120, 55)
        conn.commit()
        page = self.client.get("/trends").text
        self.assertNotIn('class="read tendencias-mover"', page)

    def test_english_reads_moved_the_most(self):
        db.set_language(self.conn, "en", PERSON_A)
        self.conn.commit()
        page = self.client.get("/trends").text
        self.assertIn("moved the most", page)


# ------------------------------------------------------------------ ruling 3: the measures grid


class GridCardsTest(unittest.TestCase):
    def setUp(self):
        self.conn = _conn(self)
        _as(PERSON_A)
        _fill(self.conn, "resting_hr", HOY - timedelta(29), 30, 55)
        _fill(self.conn, "sleep_minutes", HOY - timedelta(29), 30, 410)
        self.conn.commit()
        patcher = mock.patch.object(comun, "_today_local", return_value=HOY)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.client = TestClient(web.app, follow_redirects=False)

    def test_grid_present_before_the_full_cards_each_linking_to_its_own_full_card(self):
        page = self.client.get("/trends").text
        grid_at = page.index('class="grid2 medidas-grid')
        full_at = page.index('class="cols-tendencias"')
        self.assertLess(grid_at, full_at)
        for key in ("resting_hr", "sleep_minutes"):
            self.assertIn(f'href="#{key}"', page)
            self.assertIn(f'id="{key}"', page)
            self.assertGreater(page.index(f'id="{key}"'), full_at)

    def test_grid_card_carries_a_sparkline_svg_not_a_chart_figure(self):
        # r=30 picks a day-level window (>= 2 plotted points); "all"'s own monthly line needs
        # two full calendar months to draw at all, which this fixture's own 30 flat days do not
        # reach (profile.month_svg's own `len(pts) < 2` rule, mirrored here by `_mini_svg`).
        # BODY-REDISENO-2-TENDENCIAS: never through profile.chart_figure -- tests/test_pulido_2.py
        # (outside this slice's own touches) sweeps every figure.chart on /trends and expects
        # each one's points to carry a real "day", true of every chart this sparkline is not.
        page = self.client.get("/trends", params={"r": "30"}).text
        grid = page[page.index('class="grid2 medidas-grid'):page.index('class="cols-tendencias"')]
        self.assertIn('class="chart-svg medida-mini-svg"', grid)
        self.assertNotIn('class="chart"', grid)
        self.assertNotIn("data-points=", grid)

    def test_a_card_outside_its_own_band_is_outlined(self):
        # 29 days flat at 55, then today's own value pushed far above the normal range.
        config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "fuera.db"
        conn = db.connect()
        self.addCleanup(conn.close)
        db.init(conn)
        _fill(conn, "resting_hr", HOY - timedelta(29), 29, 55)
        db.set_metric(conn, HOY.isoformat(), "resting_hr", 95.0, "garmin", PERSON_A)
        conn.commit()
        page = self.client.get("/trends", params={"r": "7"}).text
        grid = page[page.index('class="grid2 medidas-grid'):page.index('class="cols-tendencias"')]
        self.assertIn("medida-mini fuera", grid)


# ------------------------------------------------------------------ ruling 4: what pulled
# readiness down most often


class PulldownTest(unittest.TestCase):
    """resting_hr spikes on every test day while every other part sits at its own baseline mean
    (z=0) -- the weakest part every day of the range, deterministically."""

    DESDE_HISTORIA = HOY - timedelta(8 + 35)
    DESDE_RANGO = HOY - timedelta(6)  # the r=7 window this fixture is read through

    def _seed_historia(self, conn):
        # Oscillating baselines (never a flat, zero-variance series -- Baseline.z() refuses sd<=0)
        # for 35 days, ending the day before the readiness-down range starts.
        d = self.DESDE_HISTORIA
        fin = self.DESDE_RANGO - timedelta(1)
        i = 0
        while d <= fin:
            db.set_metric(conn, d.isoformat(), "hrv_last_night", 49.0 if i % 2 else 51.0, "garmin", PERSON_A)
            db.set_metric(conn, d.isoformat(), "resting_hr", 54.0 if i % 2 else 56.0, "garmin", PERSON_A)
            db.set_metric(conn, d.isoformat(), "stress_avg", 24.0 if i % 2 else 26.0, "garmin", PERSON_A)
            d += timedelta(1)
            i += 1

    def _seed_rango(self, conn):
        d = self.DESDE_RANGO
        for _ in range(7):
            db.set_metric(conn, d.isoformat(), "hrv_last_night", 50.0, "garmin", PERSON_A)
            db.set_metric(conn, d.isoformat(), "resting_hr", 75.0, "garmin", PERSON_A)  # the spike
            db.set_metric(conn, d.isoformat(), "sleep_minutes", 400.0, "garmin", PERSON_A)
            db.set_metric(conn, d.isoformat(), "body_battery_wake", 70.0, "garmin", PERSON_A)
            db.set_metric(conn, (d - timedelta(1)).isoformat(), "stress_avg", 25.0, "garmin", PERSON_A)
            d += timedelta(1)

    def setUp(self):
        self.conn = _conn(self)
        _as(PERSON_A)
        self._seed_historia(self.conn)
        self._seed_rango(self.conn)
        patcher = mock.patch.object(comun, "_today_local", return_value=HOY)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.client = TestClient(web.app, follow_redirects=False)

    def test_bars_and_sentence_name_resting_hr_on_all_seven_days(self):
        db.set_trabaja_turnos(self.conn, False, PERSON_A)
        self.conn.commit()
        page = self.client.get("/trends", params={"r": "7"}).text
        t = T("es")
        self.assertIn('id="pulldown"', page)
        # BODY-REDISENO-2-TENDENCIAS-M: both the bar label and the sentence upper-case only their
        # own first character; the `part.*` key itself (read mid-sentence on Today) stays lowercase.
        self.assertEqual(t("part.resting_hr"), "pulso en reposo")
        block = page[page.index('id="pulldown"'):page.index('id="pulldown"') + 2000]
        self.assertIn("Pulso en reposo", block)
        self.assertNotIn("pulso en reposo", block)
        self.assertIn("en 7 de 7 días", page)

    def test_turnos_sub_sentence_counts_only_night_and_afternoon_the_day_before(self):
        # Night before day 0, afternoon before day 1, a plain day shift before day 2 (not counted).
        dias = [self.DESDE_RANGO + timedelta(i) for i in range(7)]
        for dia, kind in ((dias[0], "night"), (dias[1], "afternoon"), (dias[2], "day")):
            self.conn.execute("INSERT INTO shift (person_id, day, kind, source) VALUES (?, ?, ?, 'manual')",
                              (PERSON_A, (dia - timedelta(1)).isoformat(), kind))
        db.set_trabaja_turnos(self.conn, True, PERSON_A)
        self.conn.commit()
        page = self.client.get("/trends", params={"r": "7"}).text
        self.assertIn("2 de esos días llegaron", page)

    def test_turnos_sub_sentence_absent_without_shift_data(self):
        db.set_trabaja_turnos(self.conn, False, PERSON_A)
        self.conn.commit()
        page = self.client.get("/trends", params={"r": "7"}).text
        self.assertNotIn("llegaron justo después", page)

    def test_pulldown_absent_with_no_computable_score_at_all(self):
        config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "sin_datos.db"
        conn = db.connect()
        self.addCleanup(conn.close)
        db.init(conn)
        conn.commit()
        page = self.client.get("/trends").text
        self.assertNotIn('id="pulldown"', page)


# ------------------------------------------------------------------ ruling 5: removed is removed


class RemovedBlocksGoneTest(unittest.TestCase):
    def setUp(self):
        self.conn = _conn(self)
        _as(PERSON_A)
        _fill(self.conn, "resting_hr", HOY - timedelta(29), 30, 55)
        _fill(self.conn, "hrv_last_night", HOY - timedelta(29), 30, 50)
        _fill(self.conn, "sleep_minutes", HOY - timedelta(29), 30, 420)
        _fill(self.conn, "stress_avg", HOY - timedelta(29), 30, 25)
        self.conn.commit()
        patcher = mock.patch.object(comun, "_today_local", return_value=HOY)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.client = TestClient(web.app, follow_redirects=False)

    def test_no_kpi_strip_markup_or_strings(self):
        page = self.client.get("/trends").text
        self.assertNotIn('href="#hrv_last_night"><div class="k mb-4">', page)
        self.assertNotIn("en tu rango", page)  # trends.kpi.estado.dentro, gone with the strip

    def test_no_week_table(self):
        page = self.client.get("/trends", params={"r": "all"}).text
        t = T("es")
        self.assertNotIn("¿Cómo es tu semana típica?", page)
        self.assertNotIn('<table class="parts">', page)

    def test_removed_names_are_gone_from_the_module(self):
        for name in ("KPI_KEYS", "WEEK_KEYS", "_kpi_tile", "_kpi_label", "_kpi_estado",
                     "_fuerza_mini", "_kpi_fuerza_faltan_txt"):
            self.assertFalse(hasattr(tendencias, name), name)

    def test_racha_mini_tiles_markup_gone_but_chart_and_picker_stay(self):
        habit_fixture_conn = self.conn
        from tests.test_tendencias_racha import _habit, _racha_de_tres_semanas  # reuse, not copy
        import body.fechas as fechas
        habit_id = _habit(habit_fixture_conn, PERSON_A, "Entrenar fuerza")
        db.set_racha_piso(habit_fixture_conn, PERSON_A, habit_id)
        _racha_de_tres_semanas(habit_fixture_conn, PERSON_A, fechas.lunes_de(HOY))
        habit_fixture_conn.commit()
        page = self.client.get("/trends").text
        self.assertIn('name="habit_id"', page)  # the picker stays
        self.assertNotIn("Fuerza esta semana", page)  # the old strip's own strength tile title


# ------------------------------------------------------------------ ruling 5: the racha chart now
# goes through profile.chart_figure too


class RachaChartFigureTest(unittest.TestCase):
    def test_racha_svg_is_wrapped_in_a_chart_figure_with_points(self):
        conn = _conn(self)
        _as(PERSON_A)
        _fill(conn, "resting_hr", HOY - timedelta(29), 30, 55)
        from tests.test_tendencias_racha import _habit, _racha_de_tres_semanas
        import body.fechas as fechas
        habit_id = _habit(conn, PERSON_A, "Entrenar fuerza")
        db.set_racha_piso(conn, PERSON_A, habit_id)
        _racha_de_tres_semanas(conn, PERSON_A, fechas.lunes_de(HOY))
        conn.commit()
        with mock.patch.object(comun, "_today_local", return_value=HOY):
            page = TestClient(web.app, follow_redirects=False).get("/trends").text
        racha = page[page.index('id="racha"'):page.index('id="racha"') + 4000]
        self.assertIn('class="chart"', racha)
        self.assertIn("data-points=", racha)


# ------------------------------------------------------------------ BODY-REDISENO-2-TENDENCIAS-M:
# sentence-case the readiness sentence and its bar labels; the measures grid gets a heading.


class PulldownSentenceCaseTest(unittest.TestCase):
    """Only the first character is upper-cased -- the `part.*` keys themselves (read mid-sentence
    on Today) stay lowercase; the fix lives in one small helper, never a second copy of them."""

    DESDE_HISTORIA = HOY - timedelta(8 + 35)
    DESDE_RANGO = HOY - timedelta(6)

    def _seed(self, conn):
        d = self.DESDE_HISTORIA
        fin = self.DESDE_RANGO - timedelta(1)
        i = 0
        while d <= fin:
            db.set_metric(conn, d.isoformat(), "hrv_last_night", 49.0 if i % 2 else 51.0, "garmin", PERSON_A)
            db.set_metric(conn, d.isoformat(), "resting_hr", 54.0 if i % 2 else 56.0, "garmin", PERSON_A)
            d += timedelta(1)
            i += 1
        d = self.DESDE_RANGO
        for _ in range(7):
            db.set_metric(conn, d.isoformat(), "hrv_last_night", 50.0, "garmin", PERSON_A)
            db.set_metric(conn, d.isoformat(), "resting_hr", 75.0, "garmin", PERSON_A)  # the spike
            d += timedelta(1)

    def setUp(self):
        self.conn = _conn(self)
        _as(PERSON_A)
        self._seed(self.conn)
        db.set_trabaja_turnos(self.conn, False, PERSON_A)
        self.conn.commit()
        patcher = mock.patch.object(comun, "_today_local", return_value=HOY)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.client = TestClient(web.app, follow_redirects=False)

    @staticmethod
    def _pulldown_block(page: str) -> str:
        return page[page.index('id="pulldown"'):page.index('id="pulldown"') + 2000]

    def test_es_sentence_and_bar_label_start_upper_case(self):
        page = self.client.get("/trends", params={"r": "7"}).text
        t = T("es")
        self.assertEqual(t("part.resting_hr"), "pulso en reposo")  # the key itself stays lowercase
        block = self._pulldown_block(page)
        self.assertIn("Pulso en reposo fue el motivo principal en 7 de 7 días.", block)
        self.assertNotIn("pulso en reposo", block)

    def test_en_sentence_and_bar_label_start_upper_case(self):
        db.set_language(self.conn, "en", PERSON_A)
        self.conn.commit()
        page = self.client.get("/trends", params={"r": "7"}).text
        t = T("en")
        self.assertEqual(t("part.resting_hr"), "resting heart rate")
        block = self._pulldown_block(page)
        self.assertIn("Resting heart rate was the main reason on 7 of 7 days.", block)
        self.assertNotIn("resting heart rate", block)


class MedidasTituloTest(unittest.TestCase):
    def setUp(self):
        self.conn = _conn(self)
        _as(PERSON_A)
        _fill(self.conn, "resting_hr", HOY - timedelta(29), 30, 55)
        self.conn.commit()
        patcher = mock.patch.object(comun, "_today_local", return_value=HOY)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.client = TestClient(web.app, follow_redirects=False)

    def test_heading_present_before_the_grid_in_spanish(self):
        page = self.client.get("/trends").text
        self.assertIn("Frente a tu propio rango", page)
        self.assertLess(page.index("Frente a tu propio rango"), page.index('class="grid2 medidas-grid'))

    def test_heading_present_before_the_grid_in_english(self):
        db.set_language(self.conn, "en", PERSON_A)
        self.conn.commit()
        page = self.client.get("/trends").text
        self.assertIn("Against your own range", page)
        self.assertLess(page.index("Against your own range"), page.index('class="grid2 medidas-grid'))

    def test_key_exists_in_both_languages(self):
        self.assertEqual(T("es")("trends.medidas_titulo"), "Frente a tu propio rango")
        self.assertEqual(T("en")("trends.medidas_titulo"), "Against your own range")


if __name__ == "__main__":
    unittest.main()
