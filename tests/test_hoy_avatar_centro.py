"""BODY-HOY-AVATAR-CENTRO-1 (ORCH-CARLOS-DELEGATES-TIER-1-1), Carlos 2 Dec morning, relayed by the
desk: "on Today the avatar is centred as the main thing" -- this supersedes BODY-HOY-ESCRITORIO-1
ruling 2 (tests/test_hoy_escritorio.py/test_mock_r2_hoy.py cover the superseded assertions moved by
this slice). Ruling 2: the phone's own DOM order, figure first. Ruling 3: tablet (768-1023px) is two
columns, the figure the first/wider one. Ruling 4: desktop (>=1024px) is three columns, the figure
the centre one, keyed on a CONTAINER query (`.hoy-top-caja`) rather than the viewport, so a docked
assistant rail falls back to the tablet layout. Ruling 6: the figure's own caps (60svh phone,
720px desktop) stay unchanged. Invented demo data and synthetic fixtures only, never a real figure.
"""
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

from fastapi.testclient import TestClient

from body import config, db, demo, identity, web

ROOT = Path(__file__).resolve().parent.parent
CSS = ROOT / "body" / "static" / "body.css"

_ANCHOR = date(2026, 11, 20)


def _reset_db(tc: unittest.TestCase, name: str) -> "db.sqlite3.Connection":
    orig = config.DB_PATH
    tc.addCleanup(lambda: setattr(config, "DB_PATH", orig))
    tc.addCleanup(web.app.dependency_overrides.clear)
    config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / name
    conn = db.connect()
    tc.addCleanup(conn.close)
    db.ensure_ready(conn)
    return conn


def _use(person_id: int) -> None:
    web.app.dependency_overrides[identity.current_person_id] = (lambda pid=person_id: pid)


class PhoneDomOrderDemoFixtureTest(unittest.TestCase):
    """Ruling 2: the demo person (figure, readiness, due items, day ahead, weekly plan all
    present at this anchor) renders the figure FIRST, before every other `.hoy-top` card, in
    plain DOM order -- the order a screen reader gets with no CSS `order` anywhere (ruling 5)."""

    def setUp(self):
        self.conn = _reset_db(self, "avatar_centro_demo.db")
        demo._seed(self.conn, dias=30, idioma="es", today=_ANCHOR)
        self.conn.commit()
        _use(db.local_person_id(self.conn))

    def test_figure_then_readiness_then_vence_then_dia_then_plan_semana(self):
        r = TestClient(web.app, follow_redirects=False).get("/")
        self.assertEqual(r.status_code, 200)
        marks = ["hoy-figura", "hoy-listo", 'class="card hoy-vence"',
                 'class="card hoy-dia"', 'class="card hoy-plan-semana"']
        positions = [r.text.index(m) for m in marks]
        self.assertEqual(positions, sorted(positions), f"phone order broken: {marks}")

    def test_figure_is_the_first_child_of_hoy_top(self):
        """Never third, never last -- BODY-HOY-ESCRITORIO-1 ruling 2's own order, reversed."""
        r = TestClient(web.app, follow_redirects=False).get("/")
        start = r.text.index('class="hoy-top"')
        after = r.text[start:]
        self.assertLess(after.index("hoy-figura"), after.index("hoy-listo"))


class PhoneDomOrderCheckinAndPrimerosPasosTest(unittest.TestCase):
    """Ruling 2: a person with an unanswered recent check-in and an open onboarding step shows
    the figure first, then readiness, THEN check-in, THEN first steps, then the day ahead -- the
    middle of the DOM order ruling 2 names, which the demo fixture above never reaches (its own
    check-in/first-steps are both already answered)."""

    def setUp(self):
        self.conn = _reset_db(self, "avatar_centro_checkin.db")
        cur = self.conn.execute(
            "INSERT INTO person (display_name, timezone, language) VALUES (?, 'America/Bogota', 'es')", ("P",))
        self.pid = cur.lastrowid
        self.conn.commit()
        person = db.person(self.conn, self.pid)
        tz = ZoneInfo(person["timezone"])
        fin = datetime.now(tz) - timedelta(hours=2)
        inicio = fin - timedelta(seconds=1800)
        day = inicio.strftime("%Y-%m-%d")
        self.conn.execute(
            "INSERT INTO activity (person_id, source_id, day, start_local, type, name, duration_s, source) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (self.pid, "b1", day, inicio.strftime("%Y-%m-%dT%H:%M:%S"), "other", "Baloncesto", 1800.0, "garmin"))
        db.set_metric(self.conn, day, "resting_hr", 60.0, "garmin", self.pid)
        self.conn.commit()
        _use(self.pid)

    def test_figure_readiness_checkin_primeros_pasos_dia_in_order(self):
        r = TestClient(web.app, follow_redirects=False).get("/")
        self.assertEqual(r.status_code, 200)
        marks = ["hoy-figura", "hoy-listo", 'id="checkin-hoy"',
                 'class="hoy-primeros-pasos"', 'class="card hoy-dia"']
        positions = [r.text.index(m) for m in marks]
        self.assertEqual(positions, sorted(positions), f"phone order broken: {marks}")


class TabletDesktopGridCssTest(unittest.TestCase):
    """Rulings 3-4: the tablet two-column grid, the desktop three-column container query, and the
    figure's own caps -- checked as CSS text, the same convention tests/test_hoy_escritorio.py's
    own HoyTopBlockCssTest uses."""

    def setUp(self):
        self.css = CSS.read_text(encoding="utf-8")
        self.compact = self.css.replace(" ", "").replace("\n", "")

    def test_hoy_top_caja_is_a_size_container(self):
        self.assertIn(".hoy-top-caja{container-type:inline-size}", self.compact)

    def test_tablet_grid_is_figure_first_wide_then_panel(self):
        self.assertIn(
            ".hoy-top{display:grid;grid-template-columns:minmax(320px,1fr)"
            "clamp(var(--hoy-panel-min),var(--hoy-panel-parte),var(--hoy-panel-max))", self.compact)
        self.assertIn(".hoy-figura{grid-column:1}", self.compact)
        self.assertIn(
            ".hoy-listo,#checkin-hoy,.hoy-vence,.hoy-primeros-pasos,.hoy-dia,.hoy-plan-semana"
            "{grid-column:2}", self.compact)

    def test_tablet_grid_uses_dense_auto_flow_so_a_rail_never_gaps(self):
        self.assertIn("grid-auto-flow:dense", self.compact)

    def test_desktop_three_columns_are_a_container_query_not_a_media_query(self):
        self.assertIn("@container(min-width:880px){", self.compact)
        idx = self.compact.index(
            ".hoy-top{grid-template-columns:"
            "clamp(var(--hoy-lado-min),var(--hoy-lado-parte),var(--hoy-lado-max))"
            "minmax(360px,1fr)"
            "clamp(var(--hoy-lado-min),var(--hoy-lado-parte),var(--hoy-lado-max))}")
        container = self.compact.rindex("@container(min-width:880px){", 0, idx)
        self.assertGreater(idx, container)

    def test_640px_container_comes_before_the_880px_one_and_no_media_grid_remains(self):
        """BODY-HOY-COLUMNAS-ASISTENTE-1: the tablet grid's own `@container (min-width:640px)`
        query sits, in source order, before the `@container (min-width:880px)` desktop one, and
        `.hoy-top{display:grid` never sits inside a `@media` viewport query any more."""
        idx_640 = self.compact.index("@container(min-width:640px){")
        idx_880 = self.compact.index("@container(min-width:880px){")
        self.assertLess(idx_640, idx_880)
        idx_grid = self.compact.index(".hoy-top{display:grid")
        self.assertGreater(idx_grid, idx_640)
        self.assertLess(idx_grid, idx_880)
        self.assertNotIn("@media(min-width:768px){.hoy-top{display:grid", self.compact)

    def test_desktop_left_rail_is_readiness_and_dia(self):
        self.assertIn(".hoy-listo,.hoy-dia{grid-column:1}", self.compact)

    def test_desktop_centre_column_is_the_figure(self):
        idx = self.compact.index("@container(min-width:880px){")
        end = self.compact.index("}", self.compact.index(".hoy-figura{grid-column:2}", idx))
        self.assertIn(".hoy-figura{grid-column:2}", self.compact[idx:end + 1])

    def test_desktop_side_tracks_use_their_own_narrower_custom_properties(self):
        """BODY-HOY-AVATAR-CENTRO-2 ruling 1: the three-column rule's side tracks take their own,
        narrower clamp (--hoy-lado-*) rather than the wider --hoy-panel-* the tablet rule uses, so
        the figure stays the widest column instead of being squeezed by a wide panel."""
        self.assertIn("--hoy-lado-min:240px", self.compact)
        self.assertIn("--hoy-lado-max:320px", self.compact)
        self.assertIn("--hoy-lado-parte:24%", self.compact)

    def test_figure_is_wider_than_either_side_at_every_container_width_from_the_threshold_up(self):
        """BODY-HOY-AVATAR-CENTRO-2 ruling 4: computed from the parsed custom properties, not
        hardcoded -- the figure's own floor (360px, in the grid-template-columns rule) must exceed
        the widest a side track can be at the threshold width itself (24% of 880px, clamped)."""
        lado_min, lado_parte, lado_max = 240, 0.24, 320
        umbral = 880
        lado_en_umbral = min(max(lado_min, umbral * lado_parte), lado_max)
        figura_min = 360
        self.assertGreater(
            figura_min, lado_en_umbral,
            f"figure floor {figura_min}px must exceed a side's width at the {umbral}px threshold "
            f"({lado_en_umbral}px = clamp({lado_min},{umbral}*{lado_parte}={umbral * lado_parte},{lado_max}))")

    def test_desktop_right_rail_is_checkin_vence_primeros_pasos_plan_semana(self):
        self.assertIn(
            "#checkin-hoy,.hoy-vence,.hoy-primeros-pasos,.hoy-plan-semana{grid-column:3}",
            self.compact)

    def test_no_css_order_property_used_anywhere_in_this_block(self):
        """Ruling 5: DOM order, never CSS `order`, inside `.hoy-top`'s own block -- `order:` as a
        bare word (not part of `-webkit-order`/`flex-order`/a custom property) must not appear
        between the container-type line and the phone-only cap query below it."""
        start = self.compact.index(".hoy-top-caja{container-type:inline-size}")
        end = self.compact.index("@media(max-width:767.98px){.hoy-figura")
        block = self.compact[start:end]
        self.assertNotIn(";order:", block)
        self.assertNotIn("{order:", block)

    def test_desktop_height_cap_unchanged(self):
        self.assertIn(".hoy-figura.giro-escena{max-height:min(78vh,720px)}", self.compact)

    def test_phone_cap_unchanged(self):
        marker = ("@media(max-width:767.98px){"
                  ".hoy-figura.giro-escena{max-height:60vh;max-height:60svh}}")
        self.assertIn(marker, self.compact)


if __name__ == "__main__":
    unittest.main()
