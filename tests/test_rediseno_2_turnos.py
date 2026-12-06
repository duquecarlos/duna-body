"""BODY-REDISENO-2-TURNOS (ORCH-CARLOS-DELEGATES-TIER-1-1): the REDISENO-2 mock's new blocks on
/shifts -- the painted hero's own existence-checked fallback, the figure card's state sentence,
the next-14-days strip (turnos_costo.costo_proximos), "nights like last night"
(noche_rasgos.comparar) and the Hogar line (household-gated, level-only). Invented demo data only,
no real health figures.
"""
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

from fastapi.testclient import TestClient

from tests._db import open_conn

from body import config, db, household, noche_rasgos, patron_turnos, turnos_costo, web
from body.i18n import T
from body.rutas import comun, turnos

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


class _WebCase(unittest.TestCase):
    client = TestClient(web.app, follow_redirects=False)

    def setUp(self):
        self.orig_db_path = config.DB_PATH
        self.addCleanup(lambda: setattr(config, "DB_PATH", self.orig_db_path))
        self.addCleanup(web.app.dependency_overrides.clear)
        config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "r2t.db"
        self.conn = db.connect()
        self.addCleanup(self.conn.close)
        db.init(self.conn)
        db.set_trabaja_turnos(self.conn, True, 1)


class HeroImageFallbackTest(_WebCase):
    """Ruling B: the painted hero band renders only once body/static/escenas/turnos.webp actually
    exists, checked once at import -- the fallback is today's plain title row, both tested by
    patching the cached boolean rather than writing a real file into the repository."""

    def test_falls_back_to_the_plain_title_when_the_file_is_not_there(self):
        self.assertFalse(turnos._HERO_TURNOS, "the painted hero has not landed yet -- see ruling B")
        self.conn.commit()
        with mock.patch.object(turnos, "_HERO_TURNOS", False):
            page = self.client.get("/shifts").text
        self.assertIn('<div class="top">', page)
        self.assertNotIn("turnos-hero", page)

    def test_renders_the_image_band_when_the_file_exists(self):
        self.conn.commit()
        with mock.patch.object(turnos, "_HERO_TURNOS", True):
            page = self.client.get("/shifts").text
        self.assertIn('<div class="turnos-hero">', page)
        self.assertIn("escenas/turnos.webp", page)
        self.assertNotIn('<div class="top">', page)


class FiguraEstadoTest(unittest.TestCase):
    """Ruling 2: the figure card's own state sentence -- five honest states, never a sixth guess,
    and the ≈N tile is gone (no isolated big digit anywhere in its own markup)."""

    def _conn(self, name: str):
        conn = open_conn(self, Path(tempfile.mkdtemp(dir=TMP)) / name)
        db.init(conn)
        return conn

    def test_night_shift_today_reads_en_turno(self):
        conn = self._conn("fig_en_turno.db")
        today = date(2026, 6, 10)
        _insert_shift(conn, 1, today.isoformat(), kind="night")
        conn.commit()
        resumen = turnos_costo.resumen(conn, 1, hoy=today)
        ctx = turnos._figura_estado_ctx(T("es"), conn, 1, today, resumen)
        self.assertEqual(ctx["estado"], "en_turno")

    def test_inside_the_recovery_window_reads_recuperando(self):
        conn = self._conn("fig_recuperando.db")
        today = date(2026, 6, 10)
        _fill_range(conn, 1, today - timedelta(140), today - timedelta(1), CONST)
        for back in (100, 70, 40):
            start = today - timedelta(back)
            for i in range(3):
                _insert_shift(conn, 1, (start + timedelta(i)).isoformat())
            for i in range(1, 4):
                day = start + timedelta(2 + i)
                for m, v in CONST.items():
                    db.set_metric(conn, day.isoformat(), m, v, "garmin", 1)
        # the most recent block ended yesterday -- today sits inside its own recovery window,
        # never a night shift itself.
        start = today - timedelta(2)
        for i in range(2):
            _insert_shift(conn, 1, (start + timedelta(i)).isoformat())
        conn.commit()
        resumen = turnos_costo.resumen(conn, 1, hoy=today)
        ctx = turnos._figura_estado_ctx(T("es"), conn, 1, today, resumen)
        self.assertEqual(ctx["estado"], "recuperando")
        self.assertIn("chip", ctx)
        self.assertEqual(ctx["chip"], T("es")("shifts.figura.chip.recuperando"))

    def test_no_turnos_at_all_reads_sin_datos(self):
        conn = self._conn("fig_sin_datos.db")
        today = date(2026, 6, 10)
        resumen = turnos_costo.resumen(conn, 1, hoy=today)
        ctx = turnos._figura_estado_ctx(T("es"), conn, 1, today, resumen)
        self.assertEqual(ctx["estado"], "sin_datos")
        self.assertIsNone(ctx["hrv_pct"])

    def test_no_approx_tile_anywhere_on_the_rendered_page(self):
        """The isolated '<span class="approx big">' tile ruling 2 retires never reappears, in
        either hero card or figure card, on the real page."""
        orig_db_path = config.DB_PATH
        self.addCleanup(lambda: setattr(config, "DB_PATH", orig_db_path))
        self.addCleanup(web.app.dependency_overrides.clear)
        config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "fig_notile.db"
        conn = db.connect()
        self.addCleanup(conn.close)
        db.init(conn)
        db.set_trabaja_turnos(conn, True, 1)
        today = date(2026, 6, 10)
        _fill_range(conn, 1, today - timedelta(140), today - timedelta(1), CONST)
        for back in (100, 40):
            start = today - timedelta(back)
            for i in range(3):
                _insert_shift(conn, 1, (start + timedelta(i)).isoformat())
        conn.commit()
        client = TestClient(web.app, follow_redirects=False)
        with mock.patch.object(comun, "_today_local", return_value=today):
            page = client.get("/shifts").text
        self.assertNotIn('class="approx big"', page)


class CostoProximosTest(unittest.TestCase):
    """Ruling 4: the next-14-days strip -- absent with no pattern and no future confirmed shift,
    present from a saved pattern, each day's own band from perfil_por_dia's historical offsets,
    and the lone-heaviest-day sentence."""

    def _conn(self, name: str):
        conn = open_conn(self, Path(tempfile.mkdtemp(dir=TMP)) / name)
        db.init(conn)
        return conn

    def _seed_historia(self, conn, today: date) -> None:
        _fill_range(conn, 1, today - timedelta(140), today, CONST)
        for back in (100, 70, 40, 20):
            start = today - timedelta(back)
            for i in range(2):
                day = start + timedelta(i)
                _insert_shift(conn, 1, day.isoformat())
                db.set_metric(conn, day.isoformat(), "hrv_last_night", 40.0, "garmin", 1)
            for i in range(1, 5):
                day = start + timedelta(1 + i)
                db.set_metric(conn, day.isoformat(), "hrv_last_night", 48.0, "garmin", 1)

    def test_absent_with_no_pattern_and_no_future_shifts(self):
        conn = self._conn("prox_ausente.db")
        today = date(2026, 6, 10)
        self._seed_historia(conn, today)
        conn.commit()
        self.assertIsNone(turnos._proximos_ctx(T("es"), conn, 1, today))

    def test_present_from_a_saved_pattern_with_letters_and_bands(self):
        conn = self._conn("prox_patron.db")
        today = date(2026, 6, 10)
        self._seed_historia(conn, today)
        cycle = ([{"kind": "night", "start": "22:00", "end": "06:00"}] * 2
                 + [{"kind": "off", "start": None, "end": None}] * 5)
        patron_turnos.guardar(conn, 1, today.isoformat(), cycle, 8)
        conn.commit()
        ctx = turnos._proximos_ctx(T("es"), conn, 1, today)
        self.assertIsNotNone(ctx)
        self.assertEqual(len(ctx["filas"]), 14)
        self.assertEqual(ctx["filas"][0]["kind"], "night")
        self.assertEqual(ctx["filas"][0]["letra"], T("es")("shift.kind.letra.night"))
        self.assertIn(ctx["filas"][0]["banda"], ("bajo", "leve", "medio", "alto"))

    def test_heaviest_names_the_lone_top_band_day(self):
        conn = self._conn("prox_heaviest.db")
        today = date(2026, 6, 10)
        # One single, short night (noche_1 == noche_ultima -> the worst historical offset) stands
        # alone against a flat, no-impact pattern otherwise -- the single clearest "alto" day.
        _fill_range(conn, 1, today - timedelta(140), today, CONST)
        for back in (100, 70, 40, 20):
            day = today - timedelta(back)
            _insert_shift(conn, 1, day.isoformat())
            db.set_metric(conn, day.isoformat(), "hrv_last_night", 20.0, "garmin", 1)
            for i in range(1, 5):
                d = day + timedelta(i)
                db.set_metric(conn, d.isoformat(), "hrv_last_night", 58.0, "garmin", 1)
        cycle = [{"kind": "night", "start": "22:00", "end": "06:00"}] + \
            [{"kind": "off", "start": None, "end": None}] * 13
        patron_turnos.guardar(conn, 1, today.isoformat(), cycle, 8)
        conn.commit()
        ctx = turnos._proximos_ctx(T("es"), conn, 1, today)
        self.assertIsNotNone(ctx)
        self.assertIsNotNone(ctx["heaviest"])
        self.assertIn(str(today.day), ctx["heaviest"])


class NochesLikeLastNightTest(unittest.TestCase):
    """Ruling 5: last night (ayer) ranked against the person's own earlier nights after a night
    block -- absent below noche_rasgos' own MIN_NOCHES_GRUPO floor, present with enough history."""

    def _conn(self, name: str):
        conn = open_conn(self, Path(tempfile.mkdtemp(dir=TMP)) / name)
        db.init(conn)
        return conn

    def test_absent_with_no_data_at_all(self):
        conn = self._conn("noches_vacio.db")
        today = date(2026, 6, 10)
        defs = comun._defs(conn)
        self.assertIsNone(turnos._noches_like_ctx(T("es"), conn, 1, today, defs))

    def test_present_with_enough_comparable_nights(self):
        conn = self._conn("noches_presente.db")
        today = date(2026, 6, 10)
        ayer = today - timedelta(1)
        # Six 2-night blocks (12 nights, each "tras_turno_noche"), the most recent ending at
        # `ayer` -- comfortably past noche_rasgos.MIN_NOCHES_GRUPO (5).
        for back in (2, 20, 40, 60, 80, 100):
            fin = ayer - timedelta(back - 2) if back > 2 else ayer
            inicio = fin - timedelta(1)
            for i in range(2):
                d = inicio + timedelta(i)
                _insert_shift(conn, 1, d.isoformat())
                db.set_metric(conn, d.isoformat(), "hrv_last_night", 55.0, "garmin", 1)
                db.set_metric(conn, d.isoformat(), "sleep_hr_avg", 62.0, "garmin", 1)
                db.set_metric(conn, d.isoformat(), "sleep_score", 70.0, "garmin", 1)
        conn.commit()
        defs = comun._defs(conn)
        ctx = turnos._noches_like_ctx(T("es"), conn, 1, today, defs)
        self.assertIsNotNone(ctx)
        self.assertTrue(ctx["filas"])
        self.assertIn("count", ctx)


class HogarLineaTest(unittest.TestCase):
    """Ruling 7: only the level Body already offers Hogar (a shift's own day and kind) -- never a
    figure, and only when this person has a household and a night block within the next 7 days."""

    def _conn(self, name: str):
        conn = open_conn(self, Path(tempfile.mkdtemp(dir=TMP)) / name)
        db.init(conn)
        return conn

    def test_absent_without_a_household(self):
        conn = self._conn("hogar_sin_hogar.db")
        today = date(2026, 6, 10)
        _insert_shift(conn, 1, (today + timedelta(3)).isoformat())
        conn.commit()
        self.assertIsNone(turnos._hogar_linea_ctx(T("es"), conn, 1, today))

    def test_absent_without_a_block_ahead(self):
        conn = self._conn("hogar_sin_bloque.db")
        today = date(2026, 6, 10)
        conn.execute(
            "INSERT INTO hogar_miembro (person_id, hogar_id, actualizado_at) VALUES (1, 'h1', ?)",
            (today.isoformat(),),
        )
        conn.commit()
        self.assertIsNone(turnos._hogar_linea_ctx(T("es"), conn, 1, today))

    def test_present_with_a_household_and_a_block_ahead_never_carries_a_figure(self):
        conn = self._conn("hogar_presente.db")
        today = date(2026, 6, 10)
        conn.execute(
            "INSERT INTO hogar_miembro (person_id, hogar_id, actualizado_at) VALUES (1, 'h1', ?)",
            (today.isoformat(),),
        )
        inicio = today + timedelta(3)
        _insert_shift(conn, 1, inicio.isoformat())
        _insert_shift(conn, 1, (inicio + timedelta(1)).isoformat())
        conn.commit()
        self.assertIsNotNone(household.household_of(conn, 1))
        ctx = turnos._hogar_linea_ctx(T("es"), conn, 1, today)
        self.assertIsNotNone(ctx)
        # Only the shift's own calendar dates -- never a health figure (no decimal, no unit word).
        self.assertNotIn(".", ctx["linea"].rstrip("."))
        for metric_word in ("ms", "bpm", "lpm", "pts"):
            self.assertNotIn(metric_word, ctx["linea"])


class PerfilChartFigureTest(unittest.TestCase):
    """Ruling 3: the cost chart is _perfil_svg wrapped through profile.chart_figure (charts.js
    tap/drag) -- the svg stays byte-identical, data-points carries one point per offset drawn."""

    def _perfil(self) -> dict:
        return {
            "metric": "hrv_last_night", "motivo": None, "centro": 60.0,
            "banda": {"bajo": -14.2, "alto": 12.3},
            "offsets": [
                {"offset": "antes", "media": 2.0, "n": 3},
                {"offset": "noche_1", "media": -18.0, "n": 3},
                {"offset": "noche_ultima", "media": -24.0, "n": 3},
                {"offset": "post_1", "media": -16.0, "n": 3},
            ],
            "mas_bajo": "noche_ultima", "vuelta": None, "noches_tipicas": 2, "n_bloques": 3,
        }

    def test_chart_figure_wraps_the_byte_identical_svg_with_one_point_per_offset(self):
        t = T("es")
        perfil = self._perfil()
        caption = turnos._perfil_caption(t, perfil)
        bare_svg = turnos._perfil_svg(t, perfil, caption, "ms")
        defs = {"hrv_last_night": {"key": "hrv_last_night", "unit": "ms", "kind": "number"}}
        ctx = turnos._perfil_hrv_ctx(t, perfil, defs)
        self.assertIn(bare_svg, ctx["svg"])
        self.assertIn('data-points="', ctx["svg"])
        self.assertIn('<figure class="chart"', ctx["svg"])

    def test_points_x_fractions_are_ordered_and_within_0_1(self):
        t = T("es")
        perfil = self._perfil()
        points = turnos._perfil_points(t, perfil, "ms")
        self.assertEqual(len(points), len(perfil["offsets"]))
        xs = [p["x"] for p in points]
        self.assertEqual(xs, sorted(xs))
        for x in xs:
            self.assertGreaterEqual(x, 0.0)
            self.assertLessEqual(x, 1.0)


if __name__ == "__main__":
    unittest.main()
