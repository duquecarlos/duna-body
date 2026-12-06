"""BODY-TENDENCIAS-ARREGLO-1: Trends crashing (Carlos, 1 Dec, relayed by the desk: "Trends right
now is crashed ... for some of them there's two buttons changing the period of time. I don't know
why there's two filter buttons") and its own duplicated period control.

Three findings, each pinned here:
  1. the figure's own active layer was hardcoded to "giro" (the muscle layer) even on screens
     whose own `capas_ids` never offer it (Trends, Turnos) -- its frame list was then empty, so
     the spin's two `img.giro-cuadro` never got a `src` (the blank figure), while the figure still
     believed a muscle layer was showing and painted it from undefined sources (one of the two
     console 404s: a request for the literal string "undefined"). Fixed in body/static/giro.js by
     reading the template's own first ("on") layer button instead of assuming "giro".
  2. Trends rendered the figure's own giro-periodo-seg row (7/30/90) ABOVE its own page-level range
     row (7/30/90/Historial) -- two controls for the same three days. Fixed by never rendering the
     figure's own row on Trends (body/rutas/comun.py's giro_ctx_base + _cuerpo_vista.html), passing
     the page's own picked window to the figure through a data attribute instead.
  3. /trends?r=90 carried roughly 130 near-identical <rect> hit/shading targets on its heavier
     cards, each repeating the SAME width/height; collapsed into one <defs><rect> per card,
     referenced by <use>, in body/rutas/tendencias.py (profile.py, which draws them, is out of
     this slice's own touches).

Every fixture below is invented data, built with db.set_metric/db.crear_periodo etc. directly
(never body.demo, never a real figure) -- the demo-seed reproduction that found the above lives
only in the slice's own report, never in a committed test.
"""
import re
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

from fastapi.testclient import TestClient

from body import config, db, identity, web
from body.rutas import tendencias

PERSON_A = db.DEFAULT_PERSON_ID
HOY = date(2026, 12, 1)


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
    conn.commit()


def _rich(conn) -> None:
    """A hand-built stand-in for the orchestrator's own demo-seed reproduction (ruling 1): five of
    the default nine cards, a weekly self-measured one (BODY-ENTRENO-MEDIDA-1), a night-shift week,
    a 3-day trip and a long-open marked period -- enough to exercise the night/marcas/viajes
    shading and the "Ver todas las medidas" self group over a plain 150-day span."""
    start = HOY - timedelta(149)
    _fill(conn, "resting_hr", start, 150, 55, step=1.2)
    _fill(conn, "hrv_last_night", start, 150, 45, step=0.8)
    _fill(conn, "sleep_minutes", start, 150, 410, step=3)
    _fill(conn, "body_battery_wake", start, 150, 70, step=1)
    _fill(conn, "steps", start, 150, 8000, step=120)
    for i in range(0, 150, 7):
        d = start + timedelta(i)
        db.set_metric(conn, d.isoformat(), "body_weight_kg", 78 - i * 0.01, "self", PERSON_A)
    conn.commit()
    db.set_trabaja_turnos(conn, True, PERSON_A)
    night_week = HOY - timedelta(20)
    for i in range(5):
        d = night_week + timedelta(i)
        conn.execute(
            "INSERT INTO shift (person_id, day, kind, start_local, end_local, source) "
            "VALUES (?, ?, 'night', ?, ?, 'manual')",
            (PERSON_A, d.isoformat(), f"{d.isoformat()}T22:00:00", (d + timedelta(1)).isoformat() + "T06:00:00"),
        )
    conn.commit()
    trip_start = HOY - timedelta(40)
    conn.execute(
        "INSERT INTO viaje_lugares (person_id, ref, starts_at, ends_at, fetched_at) VALUES (?, ?, ?, ?, ?)",
        (PERSON_A, "viaje-1", trip_start.isoformat(), (trip_start + timedelta(3)).isoformat(),
         datetime.now(timezone.utc).isoformat()),
    )
    conn.commit()
    db.crear_periodo(conn, PERSON_A, "malestar", (HOY - timedelta(139)).isoformat())


class TrendsStatusMatrixTest(unittest.TestCase):
    """Ruling 1: every /trends combination the route accepts, on the rich fixture, in both
    languages -- answers 200, never a 500."""

    def setUp(self):
        self.conn = _conn(self)
        _as(PERSON_A)
        _rich(self.conn)
        self.client = TestClient(web.app)

    def test_every_range_with_todas_and_desde_in_both_languages(self):
        for lang in ("es", "en"):
            db.set_language(self.conn, lang, PERSON_A)
            for r in tendencias.RANGES:
                for extra in ({}, {"todas": "1"}, {"desde": "turnos"}):
                    params = {"r": r, **extra}
                    resp = self.client.get("/trends", params=params)
                    self.assertEqual(resp.status_code, 200, (lang, params))

    def test_a_month_drill_down_is_200(self):
        resp = self.client.get("/trends", params={"m": (HOY - timedelta(30)).strftime("%Y-%m")})
        self.assertEqual(resp.status_code, 200)

    def test_back_links_from_dia_and_como_are_200(self):
        dia = (HOY - timedelta(10)).isoformat()
        for desde in ("dia", "como"):
            resp = self.client.get("/trends", params={"r": "30", "desde": desde, "dia": dia})
            self.assertEqual(resp.status_code, 200)


class TrendsSparseAndEmptyHomeTest(unittest.TestCase):
    """Ruling 1: a sparse home (a few days of data) and an empty one (none at all) -- the "not
    enough yet" and "nothing synced yet" screens, never a 500."""

    def setUp(self):
        self.conn = _conn(self)
        _as(PERSON_A)
        self.client = TestClient(web.app)

    def test_sparse_home_is_200(self):
        _fill(self.conn, "resting_hr", HOY - timedelta(4), 5, 55)
        for r in tendencias.RANGES:
            resp = self.client.get("/trends", params={"r": r})
            self.assertEqual(resp.status_code, 200, r)

    def test_empty_home_is_200(self):
        for r in tendencias.RANGES:
            resp = self.client.get("/trends", params={"r": r})
            self.assertEqual(resp.status_code, 200, r)


class TrendsEdgeShapesTest(unittest.TestCase):
    """Ruling 1's named edge shapes, each its own invented fixture."""

    def setUp(self):
        self.conn = _conn(self)
        _as(PERSON_A)
        self.client = TestClient(web.app)

    def test_self_measured_metric_with_a_single_day_and_no_baseline_yet_is_200(self):
        _fill(self.conn, "resting_hr", HOY - timedelta(29), 30, 55)
        db.set_metric(self.conn, HOY.isoformat(), "body_weight_kg", 80.0, "self", PERSON_A)
        self.conn.commit()
        resp = self.client.get("/trends", params={"r": "30", "todas": "1"})
        self.assertEqual(resp.status_code, 200)
        self.assertIn("body_weight_kg", resp.text)

    def test_metric_with_every_value_absent_from_the_picked_window_is_200(self):
        # resting_hr has enough TOTAL days for a profile, all of them long before the window the
        # page actually picks (sleep_minutes alone anchors "last" to a recent day) -- the window is
        # honestly empty for resting_hr, never a crash in window_svg/_compare over an empty window.
        _fill(self.conn, "resting_hr", HOY - timedelta(250), 30, 55)
        _fill(self.conn, "sleep_minutes", HOY - timedelta(9), 10, 410)
        for r in ("7", "30", "90"):
            resp = self.client.get("/trends", params={"r": r})
            self.assertEqual(resp.status_code, 200, r)

    def test_a_period_still_open_after_139_days_is_200(self):
        _fill(self.conn, "resting_hr", HOY - timedelta(149), 150, 55)
        db.crear_periodo(self.conn, PERSON_A, "malestar", (HOY - timedelta(139)).isoformat())
        for r in ("30", "90", "all"):
            resp = self.client.get("/trends", params={"r": r})
            self.assertEqual(resp.status_code, 200, r)

    def test_shift_data_absent_is_200(self):
        _fill(self.conn, "resting_hr", HOY - timedelta(29), 30, 55)
        db.set_trabaja_turnos(self.conn, False, PERSON_A)
        resp = self.client.get("/trends", params={"r": "30"})
        self.assertEqual(resp.status_code, 200)

    def test_trip_days_absent_is_200(self):
        _fill(self.conn, "resting_hr", HOY - timedelta(29), 30, 55)
        resp = self.client.get("/trends", params={"r": "30"})
        self.assertEqual(resp.status_code, 200)

    def test_a_person_whose_language_is_en_is_200(self):
        _fill(self.conn, "resting_hr", HOY - timedelta(29), 30, 55)
        db.set_language(self.conn, "en", PERSON_A)
        resp = self.client.get("/trends", params={"r": "30"})
        self.assertEqual(resp.status_code, 200)


class GiroInitialLayerTest(unittest.TestCase):
    """Finding 1: Trends' own capas_ids never include "giro" -- the figure's frame list and its
    rendered first ("on") layer button must agree, so giro.js never starts on a layer with no
    frames (the blank-figure cause)."""

    def setUp(self):
        self.conn = _conn(self)
        _as(PERSON_A)
        _fill(self.conn, "resting_hr", HOY - timedelta(29), 30, 55)
        self.client = TestClient(web.app)

    def test_giro_is_never_one_of_trends_own_layers(self):
        html = self.client.get("/trends", params={"r": "30"}).text
        m = re.search(r'class="cuerpo3d-rutas-capas">(.*?)</script>', html)
        self.assertIsNotNone(m)
        self.assertNotIn('"giro"', m.group(1))

    def test_the_first_on_layer_button_has_frames_in_rutas_capas(self):
        html = self.client.get("/trends", params={"r": "30"}).text
        boton = re.search(r'class="giro-capa-btn[^"]*\bon\b[^"]*"[^>]*data-capa="([a-z]+)"', html)
        self.assertIsNotNone(boton)
        blob = re.search(r'class="cuerpo3d-rutas-capas">(.*?)</script>', html).group(1)
        self.assertIn(f'"{boton.group(1)}"', blob)


class PeriodoControlTest(unittest.TestCase):
    """Finding 2: one period control on Trends; Today and Shifts keep their own (BODY-PERIODO-
    UNICO-1 rules every screen next, not this slice)."""

    def setUp(self):
        self.conn = _conn(self)
        _as(PERSON_A)
        _fill(self.conn, "resting_hr", HOY - timedelta(29), 30, 55)
        self.client = TestClient(web.app)

    def test_trends_never_renders_the_figures_own_period_row(self):
        for r in tendencias.RANGES:
            html = self.client.get("/trends", params={"r": r}).text
            self.assertNotIn("giro-periodo-seg", html, r)

    def test_trends_carries_the_figures_window_as_a_data_attribute(self):
        # BODY-TENDENCIAS-COHERENCIA-1 ruling 3: History shows the last 30 days, not 90.
        for r, esperado in (("7", "7"), ("30", "30"), ("90", "90"), ("all", "30")):
            html = self.client.get("/trends", params={"r": r}).text
            self.assertIn(f'data-periodo-inicial="{esperado}"', html, r)

    def test_today_and_shifts_still_carry_the_figures_own_period_row(self):
        db.set_trabaja_turnos(self.conn, True, PERSON_A)
        for path in ("/", "/shifts"):
            html = self.client.get(path).text
            self.assertIn("giro-periodo-seg", html, path)
            self.assertNotIn("data-periodo-inicial", html, path)


class PeriodoGiroDesdeRTest(unittest.TestCase):
    def test_7_30_90_map_to_themselves(self):
        self.assertEqual(tendencias._periodo_giro_desde_r("7"), "7")
        self.assertEqual(tendencias._periodo_giro_desde_r("30"), "30")
        self.assertEqual(tendencias._periodo_giro_desde_r("90"), "90")

    def test_all_and_month_map_to_30(self):
        # BODY-TENDENCIAS-COHERENCIA-1 ruling 3: History shows the last 30 days, not 90.
        self.assertEqual(tendencias._periodo_giro_desde_r("all"), "30")
        self.assertEqual(tendencias._periodo_giro_desde_r("month"), "30")


class CompactarSvgTest(unittest.TestCase):
    """Finding 3's own helper, in isolation -- no request, no fixture."""

    def test_collapses_a_shared_rect_geometry_into_defs_and_use(self):
        svg = ('<svg viewBox="0 0 320 106"><rect x="0" y="48.3" width="320" height="22.9" class="c-inset"/>'
               '<rect x="1.0" y="0" width="3.6" height="106.0" class="c-night op-18"/>'
               '<rect x="5.0" y="0" width="3.6" height="106.0" class="fill-transparent"/></svg>')
        out = tendencias._compactar_svg(svg)
        self.assertIn("<defs><rect id=", out)
        self.assertEqual(out.count("<use href="), 2)
        self.assertEqual(out.count("<rect"), 2)  # the band rect, plus the one now inside <defs>
        self.assertIn('class="c-inset"', out)  # the band rect (y != "0") is left untouched
        self.assertIn('class="c-night op-18"', out)
        self.assertIn('class="fill-transparent"', out)

    def test_leaves_mismatched_geometries_untouched(self):
        svg = ('<svg><rect x="0" y="0" width="3.6" height="106.0" class="a"/>'
               '<rect x="1" y="0" width="5.0" height="50.0" class="b"/></svg>')
        self.assertEqual(tendencias._compactar_svg(svg), svg)

    def test_leaves_no_rect_or_a_single_rect_untouched(self):
        self.assertEqual(tendencias._compactar_svg(""), "")
        svg = '<svg><rect x="0" y="0" width="3.6" height="106.0" class="a"/></svg>'
        self.assertEqual(tendencias._compactar_svg(svg), svg)


class TrendsWeightCeilingTest(unittest.TestCase):
    """Ruling 3: pins the after-fix size at this fixture's own measured size plus 10 %, so a later
    change that undoes the <defs>/<use> collapse (or adds weight some other way) is caught. These
    absolute numbers are this test's OWN fixture's floor -- the before/after sizes against the
    demo seed (a different, richer dataset) are in the slice's own report, not here."""

    # BODY-GIRO-SISTEMAS-1: corazon/pulmones' own 32 mask URLs plus their nivel/lectura/fuente
    # blobs are the SAME fixed cost on every range (Tendencias lights those two systems regardless
    # of r) -- "all" was the only range close enough to its own ceiling for that fixed addition to
    # cross it. Measured 31635, ceil(31635 * 1.1) rounded up to the nearest 100.
    # BODY-GIRO-IMAGENES-1: the new rutas_imagenes_estado blob is the same fixed per-request cost
    # (every capa_con_imagenes URL, every view) regardless of r -- "7" was the only range close
    # enough to its own ceiling to cross it. Measured 36991, ceil(36991 * 1.1) rounded up to the
    # nearest 100.
    # BODY-MUSCULO-DETALLE-1-M: the figure's own always-rendered <dialog> (ruling 4, shared by
    # every screen that renders the figure, Trends included) pushed "all" from a measured
    # 34907-ish to a re-measured 35139 bytes, over its old ceiling of 34800 -- raised to
    # ceil(35139 * 1.1) = 38700, rounded up to the nearest 100. "7" (37689), "30" (82313) and "90"
    # (189897) stay unchanged, still comfortably under their own ceilings.
    # BODY-REDISENO-2-TENDENCIAS: the measures grid (one small bare-svg sparkline card per
    # default key, never through profile.chart_figure -- this test file's own
    # TrendsWeightCeilingTest sits beside TrendsWindowChartTest, which sweeps every
    # figure.chart and would catch a sparkline with no "day" on its points), the figure's own
    # biggest-mover sentence, and the racha chart's new chart_figure wrapping are the same
    # fixed-ish per-request addition on every range. Re-measured on this test's own `_rich`
    # fixture: "7" 41155 (ceil(41155*1.1)=45271, rounded up to 45300), "30" 86937
    # (ceil(*1.1)=95631 -> 95700), "90" 197526 (ceil(*1.1)=217279 -> 217300), "all" 38963
    # (ceil(*1.1)=42860 -> 42900).
    CEILINGS = {"7": 45300, "30": 95700, "90": 217300, "all": 42900}

    def setUp(self):
        self.conn = _conn(self)
        _as(PERSON_A)
        _rich(self.conn)
        self.client = TestClient(web.app)

    def test_every_range_stays_under_its_own_ceiling(self):
        for r, ceiling in self.CEILINGS.items():
            resp = self.client.get("/trends", params={"r": r})
            self.assertEqual(resp.status_code, 200, r)
            self.assertLessEqual(len(resp.content), ceiling, (r, len(resp.content)))

    def test_the_shared_defs_use_collapse_actually_fires(self):
        resp = self.client.get("/trends", params={"r": "90"})
        self.assertGreater(resp.text.count("<use href="), 0)
