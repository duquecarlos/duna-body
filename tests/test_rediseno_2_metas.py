"""BODY-REDISENO-2-METAS: the Goals screen rebuilt around the mock Carlos approved 3 Dec 2026
(shared ruling A) -- the painted hero (ruling B, fallback when the art is missing), the figure lit
by the active block's own weekly per-muscle targets (ruling 2), this week's sessions with muscle
dots (ruling 4), and each active metric goal's own "why" sentence (ruling 5). Invented demo data
only, no real health figures.
"""
import json
import re
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

from fastapi.testclient import TestClient

from body import config, db, fechas, garmin_adapter, goals, identity, web
from body.rutas import comun, metas

client = TestClient(web.app, follow_redirects=False)
PERSON_A = 1

HOY = date(2027, 6, 10)  # a Thursday
MONDAY = fechas.lunes_de(HOY)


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


def _insert_activity(conn, person_id, source_id, day):
    conn.execute(
        "INSERT INTO activity (person_id, source_id, day, start_local, type, name, source) "
        "VALUES (?, ?, ?, ?, 'strength_training', NULL, 'garmin')",
        (person_id, source_id, day, f"{day}T07:00:00"))


def _set(category):
    return garmin_adapter.ExerciseSet(
        set_type="active", category=category, exercise="ejercicio", reps=8.0,
        weight_value=50.0, weight_unit="kg", duration_s=30.0, start_local="2027-01-01T07:00:00")


def _series(conn, person_id, source_id, day, categoria, n):
    """`n` effective sets of `categoria` (CATEGORIA_ENUM, never a REGIONES clave) on `day` -- the
    same shape tests/test_meta_musculo.py's own fixture already builds."""
    _insert_activity(conn, person_id, source_id, day)
    conn.commit()
    db.save_exercise_sets(conn, person_id, "garmin", source_id, [_set(categoria) for _ in range(n)])
    conn.commit()


def _horizonte_con_bloque(conn, person_id=PERSON_A, *, start_day="2027-01-01", deadline="2027-12-31"):
    gid = goals.propose(conn, person_id, "Bloque de prueba", start_day, kind="milestone", deadline=deadline)
    goals.activate(conn, gid)
    conn.commit()
    return gid


def _goal_check(conn, goal_id, person_id, week_start, on_track):
    conn.execute(
        "INSERT INTO goal_check (goal_id, person_id, week_start, metric_avg, on_track, "
        "habits_done, habits_due, rule_version) VALUES (?, ?, ?, NULL, ?, 0, 0, ?)",
        (goal_id, person_id, week_start, 1 if on_track else 0, goals.RULE_VERSION))


def _night_shift(conn, person_id, day):
    conn.execute("INSERT INTO shift (person_id, day, kind, source) VALUES (?, ?, 'night', 'manual')",
                  (person_id, day))


# ------------------------------------------------------------------ ruling B: the painted hero


class HeroFallbackTest(unittest.TestCase):
    """The hero renders only while the art file exists -- checked once at import and patched
    directly here (never a real file write), both ways."""

    def setUp(self):
        self.conn = _conn(self)
        _as(PERSON_A)
        self.client = TestClient(web.app, follow_redirects=False)

    def test_hero_image_renders_when_the_art_exists(self):
        with mock.patch.object(metas, "HERO_DISPONIBLE", True):
            page = self.client.get("/goals").text
        self.assertIn('class="hero-metas"', page)
        self.assertIn("escenas/metas.webp", page)
        self.assertNotIn('<div class="top">', page)

    def test_plain_title_row_renders_when_the_art_is_missing(self):
        with mock.patch.object(metas, "HERO_DISPONIBLE", False):
            page = self.client.get("/goals").text
        self.assertNotIn('class="hero-metas"', page)
        self.assertIn('<div class="top">', page)


# ------------------------------------------------------------------ ruling 1-2: the active-block
# figure, lit by the block's own weekly per-muscle targets


class FiguraBloqueTest(unittest.TestCase):
    def setUp(self):
        self.conn = _conn(self)
        _as(PERSON_A)
        self.client = TestClient(web.app, follow_redirects=False)
        patcher = mock.patch.object(comun, "_today_local", return_value=HOY)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_absent_without_an_active_horizon(self):
        page = self.client.get("/goals").text
        self.assertNotIn('class="metas-cols-caja"', page)

    def test_figure_states_from_a_seeded_horizon(self):
        """Ruling 2: a region with 12 'pecho' sets against an 8-set target reads 'pasado'
        (musculo.MODELO's own ratio_meta_pasado=1.3 * 8 = 10.4, cleared) -> giro's own
        'recuperando'; a region with no target at all stays unlit ('sin_datos')."""
        gid = _horizonte_con_bloque(self.conn, start_day=(MONDAY - timedelta(21)).isoformat())
        db.escribir_meta_musculo(self.conn, PERSON_A, gid, "pecho", 8.0)
        self.conn.commit()
        _series(self.conn, PERSON_A, "s1", MONDAY.isoformat(), "pecho", 12)

        page = self.client.get("/goals").text
        self.assertIn('class="metas-cols-caja"', page)
        m = re.search(r'<script type="application/json" class="cuerpo3d-regiones">(.*?)</script>', page)
        self.assertIsNotNone(m)
        estados = json.loads(m.group(1))
        self.assertEqual(estados["pecho"], "recuperando")
        self.assertEqual(estados["cuadriceps"], "sin_datos")

    def test_figure_reads_subentrenado_for_a_region_well_under_target(self):
        gid = _horizonte_con_bloque(self.conn, start_day=(MONDAY - timedelta(21)).isoformat())
        db.escribir_meta_musculo(self.conn, PERSON_A, gid, "pecho", 8.0)
        self.conn.commit()
        _series(self.conn, PERSON_A, "s1", MONDAY.isoformat(), "pecho", 2)

        page = self.client.get("/goals").text
        m = re.search(r'<script type="application/json" class="cuerpo3d-regiones">(.*?)</script>', page)
        estados = json.loads(m.group(1))
        self.assertEqual(estados["pecho"], "subentrenado")


# ------------------------------------------------------------------ ruling 4: this week's sessions


class SesionesSemanaTest(unittest.TestCase):
    def setUp(self):
        self.conn = _conn(self)
        _as(PERSON_A)
        self.client = TestClient(web.app, follow_redirects=False)
        patcher = mock.patch.object(comun, "_today_local", return_value=HOY)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_real_session_this_week_shows_a_coloured_dot(self):
        gid = _horizonte_con_bloque(self.conn, start_day=(MONDAY - timedelta(21)).isoformat())
        db.escribir_meta_musculo(self.conn, PERSON_A, gid, "pecho", 8.0)
        self.conn.commit()
        _series(self.conn, PERSON_A, "s1", MONDAY.isoformat(), "pecho", 8)

        page = self.client.get("/goals").text
        self.assertIn('class="metas-dot" data-estado="en_rango"', page)
        self.assertIn(f'href="/day/{MONDAY.isoformat()}"', page)

    def test_night_shift_this_week_is_named(self):
        gid = _horizonte_con_bloque(self.conn, start_day=(MONDAY - timedelta(21)).isoformat())
        db.escribir_meta_musculo(self.conn, PERSON_A, gid, "pecho", 8.0)
        self.conn.commit()
        _night_shift(self.conn, PERSON_A, MONDAY.isoformat())
        self.conn.commit()

        page = self.client.get("/goals").text
        self.assertIn('class="metas-dia noche"', page)


# ------------------------------------------------------------------ ruling 5: the "why" sentence


class GoalWhyTest(unittest.TestCase):
    def setUp(self):
        self.conn = _conn(self)
        _as(PERSON_A)
        self.client = TestClient(web.app, follow_redirects=False)

    def _metric_goal(self):
        gid = goals.propose(self.conn, PERSON_A, "Bajar el pulso en reposo", "2027-01-01",
                            kind="metric", metric_key="resting_hr", direction="lower",
                            target_value=52.0, baseline_value=60.0, deadline="2027-12-31")
        goals.activate(self.conn, gid)
        self.conn.commit()
        return gid

    def test_fires_when_a_factor_clears_the_floor_over_four_evaluated_weeks(self):
        gid = self._metric_goal()
        weeks = [date(2027, 1, 4), date(2027, 1, 11), date(2027, 1, 18), date(2027, 1, 25)]
        for w, on in zip(weeks, (True, True, False, False)):
            _goal_check(self.conn, gid, PERSON_A, w.isoformat(), on)
        # The two off-track weeks each carry 2 night shifts; the two on-track weeks carry none --
        # the only factor with any measurable difference (no cardio/strength/sleep data seeded at
        # all, so those three factors read a flat 0/None and never clear RAZON_MODELO's floor).
        for w in weeks[2:]:
            _night_shift(self.conn, PERSON_A, w.isoformat())
            _night_shift(self.conn, PERSON_A, (w + timedelta(1)).isoformat())
        self.conn.commit()

        page = self.client.get("/goals").text
        self.assertIn("Por qué:", page)
        self.assertIn("turnos de noche", page)

    def test_absent_with_fewer_than_four_evaluated_weeks(self):
        gid = self._metric_goal()
        weeks = [date(2027, 1, 4), date(2027, 1, 11), date(2027, 1, 18)]
        for w, on in zip(weeks, (True, True, False)):
            _goal_check(self.conn, gid, PERSON_A, w.isoformat(), on)
        self.conn.commit()

        page = self.client.get("/goals").text
        self.assertNotIn("Por qué:", page)


# ------------------------------------------------------------------ BODY-METAS-HOGAR-RECETAS-1


class HogarRecetasCardTest(unittest.TestCase):
    def setUp(self):
        self.conn = _conn(self)
        _as(PERSON_A)
        self.client = TestClient(web.app, follow_redirects=False)
        patcher = mock.patch.object(comun, "_today_local", return_value=HOY)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_absent_with_no_hogar_meal(self):
        page = self.client.get("/goals").text
        self.assertNotIn("De Hogar:", page)

    def test_shows_counts_and_the_metas_goal_line(self):
        db.crear_comida(self.conn, PERSON_A, HOY.isoformat(),
                         [{"metric_key": "protein_g", "amount": 150.0, "estimado": False}],
                         origen="hogar", origen_ref="r1")
        db.crear_comida(self.conn, PERSON_A, (HOY - timedelta(1)).isoformat(),
                         [{"metric_key": "protein_g", "amount": 20.0, "estimado": False}],
                         origen="hogar", origen_ref="r2")
        gid = goals.propose(self.conn, PERSON_A, "Proteína", "2027-01-01", kind="metric",
                            metric_key="protein_g", direction="raise", target_value=100.0)
        goals.activate(self.conn, gid)
        self.conn.commit()

        page = self.client.get("/goals").text
        self.assertIn("De Hogar:", page)
        self.assertIn("2 comidas de Hogar en los últimos 7 días, en 2 días.", page)
        self.assertIn("meta de proteína 1 de 2", page)
        self.assertIn(f'href="/day/{HOY.isoformat()}"', page)

    def test_shows_the_no_meals_this_week_line_when_the_relationship_is_older(self):
        db.crear_comida(self.conn, PERSON_A, (HOY - timedelta(10)).isoformat(), [], origen="hogar", origen_ref="r1")
        self.conn.commit()

        page = self.client.get("/goals").text
        self.assertIn("De Hogar:", page)
        self.assertIn("En los últimos 7 días no hay comidas de Hogar.", page)

    def test_hidden_for_another_household_members_own_view(self):
        """Ruling 4: per-person -- another member's own Hogar meals never show on this person's
        page."""
        self.conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'B')")
        self.conn.commit()
        db.crear_comida(self.conn, 2, HOY.isoformat(), [], origen="hogar", origen_ref="r1")
        self.conn.commit()

        page = self.client.get("/goals").text
        self.assertNotIn("De Hogar:", page)


# ------------------------------------------------------------- ORCH-CARLOS-DELEGATES-TIER-1-1


class HogarRecetasMetaCtaTest(unittest.TestCase):
    """The "make a goal from these meals" taplink -- only when the card shows AND there is no
    active raise/lower intake goal; no card means no link."""

    def setUp(self):
        self.conn = _conn(self)
        _as(PERSON_A)
        self.client = TestClient(web.app, follow_redirects=False)
        patcher = mock.patch.object(comun, "_today_local", return_value=HOY)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _hogar_meal(self):
        db.crear_comida(self.conn, PERSON_A, HOY.isoformat(),
                         [{"metric_key": "protein_g", "amount": 20.0, "estimado": False}],
                         origen="hogar", origen_ref="r1")
        self.conn.commit()

    def test_link_shows_when_the_card_shows_and_no_qualifying_goal_es(self):
        self._hogar_meal()
        page = self.client.get("/goals").text
        self.assertIn('href="/goals/new?desde=hogar_recetas"', page)
        self.assertIn("Hacer una meta con estas comidas", page)

    def test_link_shows_when_the_card_shows_and_no_qualifying_goal_en(self):
        self._hogar_meal()
        db.set_language(self.conn, "en", PERSON_A)
        page = self.client.get("/goals").text
        self.assertIn('href="/goals/new?desde=hogar_recetas"', page)
        self.assertIn("Make a goal from these meals", page)

    def test_link_absent_with_an_active_raise_lower_intake_goal(self):
        self._hogar_meal()
        gid = goals.propose(self.conn, PERSON_A, "Proteína", "2027-01-01", kind="metric",
                            metric_key="protein_g", direction="raise", target_value=100.0)
        goals.activate(self.conn, gid)
        self.conn.commit()

        page = self.client.get("/goals").text
        self.assertIn("De Hogar:", page)
        self.assertNotIn('href="/goals/new?desde=hogar_recetas"', page)

    def test_link_absent_with_no_card_at_all(self):
        page = self.client.get("/goals").text
        self.assertNotIn("De Hogar:", page)
        self.assertNotIn('href="/goals/new?desde=hogar_recetas"', page)


if __name__ == "__main__":
    unittest.main()
