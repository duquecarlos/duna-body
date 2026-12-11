"""The Metas screens: /goals, /goals/<id>, /goals/new, habit check-off, and the Hoy plan card."""
import re
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

from fastapi.testclient import TestClient

from body import config, db, goals, identity, practicas, web
from body.rutas import comun

_STATIC_DIR = Path(__file__).resolve().parent.parent / "body" / "static"

client = TestClient(web.app, follow_redirects=False)


def _reset_db(tc: unittest.TestCase):
    """A fresh db for this test, nested under TMP (other tests guard that config.DB_PATH stays there),
    restored to its prior value on teardown so later test modules see it unchanged."""
    orig = config.DB_PATH
    tc.addCleanup(lambda: setattr(config, "DB_PATH", orig))
    config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "g.db"
    conn = db.connect()
    tc.addCleanup(conn.close)
    db.init(conn)
    return conn


class EmptyStateTest(unittest.TestCase):
    def test_empty_spanish_and_english(self):
        conn = _reset_db(self)
        r = client.get("/goals")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Empieza con la primera.", r.text)

        db.set_language(conn, "en", 1)
        r = client.get("/goals")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Start with your first one.", r.text)


class ListSectionsTest(unittest.TestCase):
    def test_active_proposed_archived(self):
        conn = _reset_db(self)
        today = "2026-11-02"
        gid_active = goals.propose(conn, 1, "Lower resting HR", today, metric_key="resting_hr",
                                   direction="lower", target_value=50.0, baseline_value=60.0,
                                   deadline="2026-12-14")
        goals.activate(conn, gid_active)
        goals.propose(conn, 1, "Walk more", today, metric_key="steps", direction="raise",
                      target_value=9000.0, baseline_value=6000.0, deadline="2026-12-14")
        gid_archived = goals.propose(conn, 1, "Old goal", today, metric_key="steps", direction="raise",
                                     target_value=9000.0, baseline_value=6000.0, deadline="2026-12-14")
        goals.activate(conn, gid_archived)
        goals.pause(conn, gid_archived)

        r = client.get("/goals")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Lower resting HR", r.text)
        self.assertIn("Walk more", r.text)
        self.assertIn("Old goal", r.text)
        self.assertIn("Propuestas", r.text)
        self.assertIn("Archivo", r.text)


class CreateGoalTest(unittest.TestCase):
    def test_create_metric_proposed(self):
        _reset_db(self)
        resp = client.post("/goals/new", data={
            "kind": "metric", "title": "Bajar el pulso", "area": "body",
            "metric_key": "resting_hr", "direction": "lower", "target_value": "52",
            "baseline_value": "60", "deadline": "2027-03-31",
        })
        self.assertEqual(resp.status_code, 303)
        location = resp.headers["location"]
        self.assertRegex(location, r"^/goals/\d+$")
        detail = client.get(location)
        self.assertEqual(detail.status_code, 200)
        self.assertIn("Bajar el pulso", detail.text)
        self.assertIn("Activar", detail.text)

    def test_create_milestone_proposed(self):
        _reset_db(self)
        resp = client.post("/goals/new", data={
            "kind": "milestone", "title": "Subir el Cocuy", "area": "adventure",
            "deadline": "2027-06-01",
        })
        self.assertEqual(resp.status_code, 303)
        location = resp.headers["location"]
        self.assertRegex(location, r"^/goals/\d+$")
        detail = client.get(location)
        self.assertEqual(detail.status_code, 200)
        self.assertIn("Subir el Cocuy", detail.text)
        self.assertIn("Activar", detail.text)


class ActivateAndHabitTest(unittest.TestCase):
    def test_activate_add_habit_and_check(self):
        conn = _reset_db(self)
        gid = goals.propose(conn, 1, "Dormir mejor", "2026-11-02", metric_key="sleep_minutes",
                            direction="raise", target_value=420.0, baseline_value=350.0,
                            deadline="2026-12-31")
        r = client.post(f"/goals/{gid}/activate")
        self.assertEqual(r.status_code, 303)
        self.assertEqual(r.headers["location"], f"/goals/{gid}")

        r = client.post(f"/goals/{gid}/habits", data={"title": "Dormir temprano", "per": "week", "times": "3"})
        self.assertEqual(r.status_code, 303)
        habit_id = conn.execute("SELECT id FROM habit WHERE goal_id = ?", (gid,)).fetchone()[0]

        today_iso = date.today().isoformat()
        r = client.post(f"/habits/{habit_id}/check", data={"day": today_iso, "done": "1", "back": "/"})
        self.assertEqual(r.status_code, 303)
        self.assertEqual(r.headers["location"], "/")
        checked = conn.execute("SELECT done FROM habit_check WHERE habit_id = ? AND day = ?",
                               (habit_id, today_iso)).fetchone()
        self.assertEqual(checked["done"], 1)

        detail = client.get(f"/goals/{gid}")
        self.assertIn("Dormir temprano", detail.text)

    def test_habit_week_strip_renders_monday_first_letters(self):
        """BODY-HISTORIA-VIDA-4: the weekday-letter helper moved to comun._week_letters, shared
        with the practice day grid header -- the habit week strip still renders the same
        Monday-first letters, in order."""
        conn = _reset_db(self)
        gid = goals.propose(conn, 1, "Dormir mejor", "2026-11-02", metric_key="sleep_minutes",
                            direction="raise", target_value=420.0, baseline_value=350.0,
                            deadline="2026-12-31")
        client.post(f"/goals/{gid}/activate")
        client.post(f"/goals/{gid}/habits", data={"title": "Dormir temprano", "per": "week", "times": "3"})
        r = client.get(f"/goals/{gid}")
        cells = re.findall(r'class="habit-week-cell[^"]*"[^>]*>([^<]*)</span>', r.text)
        self.assertEqual(cells, ["L", "M", "X", "J", "V", "S", "D"])


class ContextHabitOnHoyTest(unittest.TestCase):
    def test_before_night_shown_and_hidden(self):
        conn = _reset_db(self)
        db.set_metric(conn, "2026-11-01", "resting_hr", 55, "garmin", 1)
        gid = goals.propose(conn, 1, "Dormir antes de la noche", "2026-11-02", metric_key="sleep_minutes",
                            direction="raise", target_value=420.0, baseline_value=350.0,
                            deadline="2026-12-31")
        goals.activate(conn, gid)
        goals.add_habit(conn, gid, "Siesta antes de turno", {"per": "day", "times": 1, "context": "before_night"})

        # 2026-11-13 is a night shift -> its before_night due day is 2026-11-12
        conn.execute(
            "INSERT INTO shift (person_id, day, kind, start_local, end_local) VALUES "
            "(1, '2026-11-13', 'night', '2026-11-13T22:00:00', '2026-11-14T06:00:00')")
        conn.commit()

        with mock.patch.object(comun, "_today_local", return_value=date(2026, 11, 12)):
            r = client.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Siesta antes de turno", r.text)

        with mock.patch.object(comun, "_today_local", return_value=date(2026, 11, 9)):
            r = client.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertNotIn("Siesta antes de turno", r.text)


class GoalDetailKindTest(unittest.TestCase):
    def test_metric_and_milestone_detail(self):
        conn = _reset_db(self)
        gid_m = goals.propose(conn, 1, "Bajar pulso", "2026-11-02", metric_key="resting_hr", direction="lower",
                              target_value=52.0, baseline_value=60.0, deadline="2027-03-31")
        goals.activate(conn, gid_m)
        r = client.get(f"/goals/{gid_m}")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Bajar pulso", r.text)

        gid_h = goals.propose(conn, 1, "Subir el Cocuy", "2026-11-02", kind="milestone", deadline="2027-06-01")
        goals.activate(conn, gid_h)
        r = client.get(f"/goals/{gid_h}")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Subir el Cocuy", r.text)
        self.assertIn("Fecha: 1 jun 2027", r.text)


class CurrentWeekLiveTest(unittest.TestCase):
    """BODY-SEGURIDAD-3 defect (a): the current week's verdict must never freeze at the first
    view -- it is computed live on every GET, never stored by one."""

    def test_verdict_changes_as_data_arrives_mid_week(self):
        conn = _reset_db(self)
        gid = goals.propose(conn, 1, "Caminar más", "2026-11-02", metric_key="steps", direction="raise",
                            target_value=9000.0, baseline_value=6000.0, deadline="2026-12-14")
        goals.activate(conn, gid)
        db.set_metric(conn, "2026-11-02", "steps", 9500, "garmin", 1)
        db.set_metric(conn, "2026-11-03", "steps", 9500, "garmin", 1)
        conn.commit()

        with mock.patch.object(comun, "_today_local", return_value=date(2026, 11, 3)):
            r1 = client.get(f"/goals/{gid}")
        self.assertEqual(r1.status_code, 200)
        self.assertIn("Aún sin datos suficientes", r1.text)  # fewer than MIN_METRIC_DAYS days of data
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM goal_check").fetchone()[0], 0)

        db.set_metric(conn, "2026-11-04", "steps", 9500, "garmin", 1)
        db.set_metric(conn, "2026-11-05", "steps", 9500, "garmin", 1)
        conn.commit()

        with mock.patch.object(comun, "_today_local", return_value=date(2026, 11, 5)):
            r2 = client.get(f"/goals/{gid}")
        self.assertEqual(r2.status_code, 200)
        self.assertNotIn("Aún sin datos suficientes", r2.text)
        self.assertIn("En camino", r2.text)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM goal_check").fetchone()[0], 0)


class NewGoalFormKindTest(unittest.TestCase):
    def test_metric_only_group_and_both_kind_radios(self):
        _reset_db(self)
        r = client.get("/goals/new")
        self.assertEqual(r.status_code, 200)
        self.assertIn("metric-only", r.text)
        self.assertIn('name="kind" value="metric"', r.text)
        self.assertIn('name="kind" value="milestone"', r.text)


class FormTapTargetCssTest(unittest.TestCase):
    def test_buttons_and_inputs_are_44px(self):
        css = (_STATIC_DIR / "body.css").read_text(encoding="utf-8")
        self.assertIn(".btn{display:inline-flex;align-items:center;justify-content:center;"
                      "white-space:nowrap;min-width:44px;min-height:44px", css)
        self.assertIn(".field{display:block;width:100%;min-height:44px", css)


class GoalDetailLinkedRowTapTargetTest(unittest.TestCase):
    """BODY-REVISION-GRAFICOS-FIGURA-1 ruling 5: the goal detail's linked goal/experiment rows
    (a.row.k.py-4) were a 28-30px tap target -- `row-tap` carries the 44px floor, added only to
    the two <a> rows (never the plain, non-link rows that share the same base classes)."""

    def test_css_row_tap_is_44px(self):
        css = (_STATIC_DIR / "body.css").read_text(encoding="utf-8")
        self.assertIn(".row-tap{min-height:44px}", css)

    def test_linked_target_and_experiment_rows_carry_row_tap(self):
        tpl = (_STATIC_DIR.parent / "templates" / "goal.html").read_text(encoding="utf-8")
        self.assertIn('<a class="row k py-4 row-tap" href="/goals/{{ ta.id }}">', tpl)
        self.assertIn('<a class="row k py-4 row-tap" href="/experiments/{{ e.id }}">', tpl)
        self.assertNotIn('<div class="row k py-4 row-tap">', tpl)  # non-link rows stay as they were


class HouseholdGoalDetailTest(unittest.TestCase):
    def test_member_check_shown(self):
        conn = _reset_db(self)
        conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'Partner')")
        conn.executemany(
            "INSERT INTO hogar_miembro (person_id, hogar_id, actualizado_at) VALUES (?, ?, '2026-01-01T00:00:00+00:00')",
            [(1, "h-1"), (2, "h-1")])
        conn.commit()
        gid = goals.propose(conn, 1, "Caminar juntos", "2026-11-02", kind="milestone", deadline="2026-12-14",
                            hogar_id="h-1", visibility="household")
        goals.activate(conn, gid)
        goals.weekly_check(conn, gid, 2, "2026-11-02")

        r = client.get(f"/goals/{gid}")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Partner", r.text)


class MetricHouseholdFormTest(unittest.TestCase):
    """BODY-HOGAR-MIEMBRO-1-M fix 1: the server decides, not the form -- a metric goal is always
    private, even if the form (tampered, or submitted with JavaScript off) asked for household."""

    def test_metric_kind_with_household_in_form_still_stores_private(self):
        conn = _reset_db(self)
        conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'Partner')")
        conn.executemany(
            "INSERT INTO hogar_miembro (person_id, hogar_id, actualizado_at) VALUES (?, ?, '2026-01-01T00:00:00+00:00')",
            [(1, "h-1"), (2, "h-1")])
        conn.commit()
        resp = client.post("/goals/new", data={
            "kind": "metric", "title": "Bajar el pulso", "area": "body",
            "metric_key": "resting_hr", "direction": "lower", "target_value": "52",
            "baseline_value": "60", "deadline": "2027-03-31", "visibility": "household",
        })
        self.assertEqual(resp.status_code, 303)
        gid = int(resp.headers["location"].rsplit("/", 1)[1])
        row = conn.execute("SELECT visibility, hogar_id FROM goal WHERE id = ?", (gid,)).fetchone()
        self.assertEqual(row["visibility"], "private")
        self.assertIsNone(row["hogar_id"])

    def test_milestone_kind_with_household_in_form_stores_household(self):
        conn = _reset_db(self)
        conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'Partner')")
        conn.executemany(
            "INSERT INTO hogar_miembro (person_id, hogar_id, actualizado_at) VALUES (?, ?, '2026-01-01T00:00:00+00:00')",
            [(1, "h-1"), (2, "h-1")])
        conn.commit()
        resp = client.post("/goals/new", data={
            "kind": "milestone", "title": "Subir el Cocuy", "area": "adventure",
            "deadline": "2027-06-01", "visibility": "household",
        })
        self.assertEqual(resp.status_code, 303)
        gid = int(resp.headers["location"].rsplit("/", 1)[1])
        self.assertEqual(conn.execute("SELECT visibility FROM goal WHERE id = ?", (gid,)).fetchone()[0],
                         "household")


class PracticaRetomarPrefillTest(unittest.TestCase):
    """BODY-HISTORIA-VIDA-2 ruling 4: /goals/new?practica_id=X prefills the goal/habit title and
    links the new habit's practica_id, but only for the person's own, active practice."""

    def test_own_active_practica_prefills_the_form(self):
        conn = _reset_db(self)
        pid = practicas.crear(conn, 1, "Correr", "actividad", {"tipos": ["running"]})
        r = client.get(f"/goals/new?practica_id={pid}")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Correr", r.text)
        self.assertIn(f'name="habit_practica_id" value="{pid}"', r.text)

    def test_unknown_practica_id_shows_the_plain_empty_form(self):
        _reset_db(self)
        r = client.get("/goals/new?practica_id=999")
        self.assertEqual(r.status_code, 200)
        self.assertNotIn("habit_practica_id", r.text)

    def test_submitting_the_prefilled_form_links_the_new_habit(self):
        conn = _reset_db(self)
        pid = practicas.crear(conn, 1, "Correr", "actividad", {"tipos": ["running"]})
        resp = client.post("/goals/new", data={
            "kind": "milestone", "title": "Retomar correr", "area": "body", "deadline": "2027-03-31",
            "habit_title": "Correr", "habit_times": "3", "habit_per": "week", "habit_practica_id": str(pid),
        })
        self.assertEqual(resp.status_code, 303)
        gid = int(resp.headers["location"].rsplit("/", 1)[1])
        habit = conn.execute("SELECT practica_id FROM habit WHERE goal_id = ?", (gid,)).fetchone()
        self.assertEqual(habit["practica_id"], pid)

    def test_a_tampered_practica_id_on_submit_is_dropped_not_rejected(self):
        conn = _reset_db(self)
        resp = client.post("/goals/new", data={
            "kind": "milestone", "title": "Retomar correr", "area": "body", "deadline": "2027-03-31",
            "habit_title": "Correr", "habit_times": "3", "habit_per": "week", "habit_practica_id": "999",
        })
        self.assertEqual(resp.status_code, 303)
        gid = int(resp.headers["location"].rsplit("/", 1)[1])
        habit = conn.execute("SELECT practica_id FROM habit WHERE goal_id = ?", (gid,)).fetchone()
        self.assertIsNone(habit["practica_id"])


class GoalNewDesdeHogarRecetasTest(unittest.TestCase):
    """ORCH-CARLOS-DELEGATES-TIER-1-1 ruling 2-3: /goals/new?desde=hogar_recetas seeds kind/area
    and the first intake key with data in the card's own window; any other `desde` (or none)
    renders the plain form, with no source line."""

    HOY = date(2027, 6, 10)

    def _mock_today(self, tc: unittest.TestCase):
        patcher = mock.patch.object(comun, "_today_local", return_value=self.HOY)
        patcher.start()
        tc.addCleanup(patcher.stop)

    @staticmethod
    def _metric_select_html(page: str) -> str:
        m = re.search(r'id="metric-select".*?</select>', page, re.DOTALL)
        assert m is not None
        return m.group(0)

    def test_seeds_kind_area_and_the_first_key_with_data_in_the_window(self):
        conn = _reset_db(self)
        self._mock_today(self)
        db.registrar_ingesta(conn, 1, self.HOY.isoformat(), "carbs_g", 200.0, False)
        db.registrar_ingesta(conn, 1, self.HOY.isoformat(), "kcal", 1800.0, False)

        r = client.get("/goals/new?desde=hogar_recetas")
        self.assertEqual(r.status_code, 200)
        self.assertIn('value="metric" checked', r.text)
        select = self._metric_select_html(r.text)
        self.assertIsNotNone(re.search(r'<option value="kcal"[^>]*selected', select))
        self.assertIsNone(re.search(r'<option value="carbs_g"[^>]*selected', select))

    def test_no_intake_data_in_the_window_seeds_no_metric(self):
        conn = _reset_db(self)
        self._mock_today(self)
        r = client.get("/goals/new?desde=hogar_recetas")
        self.assertEqual(r.status_code, 200)
        self.assertIn('value="metric" checked', r.text)
        select = self._metric_select_html(r.text)
        self.assertNotIn("selected", select)

    def test_a_different_desde_value_renders_the_plain_form(self):
        _reset_db(self)
        self._mock_today(self)
        r = client.get("/goals/new?desde=otra")
        self.assertEqual(r.status_code, 200)
        self.assertNotIn("Desde tus comidas de Hogar.", r.text)
        self.assertNotIn("From your Hogar meals.", r.text)

    def test_no_desde_param_renders_the_plain_form(self):
        _reset_db(self)
        self._mock_today(self)
        r = client.get("/goals/new")
        self.assertEqual(r.status_code, 200)
        self.assertNotIn("Desde tus comidas de Hogar.", r.text)

    def test_source_line_shows_in_spanish(self):
        conn = _reset_db(self)
        self._mock_today(self)
        r = client.get("/goals/new?desde=hogar_recetas")
        self.assertIn("Desde tus comidas de Hogar.", r.text)

    def test_source_line_shows_in_english(self):
        conn = _reset_db(self)
        self._mock_today(self)
        db.set_language(conn, "en", 1)
        r = client.get("/goals/new?desde=hogar_recetas")
        self.assertIn("From your Hogar meals.", r.text)


class HabitEvidenceLineTest(unittest.TestCase):
    """BODY-HISTORIA-VIDA-2 ruling 4: a habit that cites a practice shows that practice's own latest
    week on the goal page -- what the watch shows, never a reason to mark the habit."""

    def test_linked_habit_shows_the_watch_evidence_line(self):
        conn = _reset_db(self)
        pid = practicas.crear(conn, 1, "Correr", "actividad", {"tipos": ["running"]})
        conn.execute(
            "INSERT INTO activity (person_id, source_id, day, start_local, type, name, duration_s, "
            "distance_m, avg_hr, max_hr, calories, source) VALUES "
            "(1, 'a1', '2026-11-02', '2026-11-02T07:00:00', 'running', 'Carrera', 1800, 5000, 140, 160, 300, 'garmin')")
        conn.commit()
        gid = goals.propose(conn, 1, "Retomar correr", "2026-11-02", kind="milestone", deadline="2027-03-31")
        goals.activate(conn, gid)
        goals.add_habit(conn, gid, "Correr", {"per": "week", "times": 3}, practica_id=pid)

        r = client.get(f"/goals/{gid}")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Tu reloj: 1 de 5 días esta semana", r.text)

    def test_an_archived_practica_stops_showing_evidence(self):
        conn = _reset_db(self)
        pid = practicas.crear(conn, 1, "Correr", "actividad", {"tipos": ["running"]})
        conn.execute(
            "INSERT INTO activity (person_id, source_id, day, start_local, type, name, duration_s, "
            "distance_m, avg_hr, max_hr, calories, source) VALUES "
            "(1, 'a1', '2026-11-02', '2026-11-02T07:00:00', 'running', 'Carrera', 1800, 5000, 140, 160, 300, 'garmin')")
        conn.commit()
        gid = goals.propose(conn, 1, "Retomar correr", "2026-11-02", kind="milestone", deadline="2027-03-31")
        goals.activate(conn, gid)
        goals.add_habit(conn, gid, "Correr", {"per": "week", "times": 3}, practica_id=pid)
        practicas.archivar(conn, 1, pid)

        r = client.get(f"/goals/{gid}")
        self.assertEqual(r.status_code, 200)
        self.assertNotIn("Tu reloj:", r.text)


class GoalNewFormMilestoneOnlyVisibilityTest(unittest.TestCase):
    def test_visibility_card_is_milestone_only_with_its_note(self):
        conn = _reset_db(self)
        conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'Partner')")
        conn.executemany(
            "INSERT INTO hogar_miembro (person_id, hogar_id, actualizado_at) VALUES (?, ?, '2026-01-01T00:00:00+00:00')",
            [(1, "h-1"), (2, "h-1")])
        conn.commit()
        r = client.get("/goals/new")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Las metas compartidas son hitos", r.text)
        self.assertIn('<fieldset class="milestone-only">', r.text)


class ListCardSharedLineTest(unittest.TestCase):
    """BODY-HOGAR-MIEMBRO-1-M fix 2: Metas' list card carries the same shared line as the goal page."""

    def test_shared_line_for_creator_and_member_es_and_en(self):
        conn = _reset_db(self)
        conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'Owner')")
        conn.executemany(
            "INSERT INTO hogar_miembro (person_id, hogar_id, actualizado_at) VALUES (?, ?, '2026-01-01T00:00:00+00:00')",
            [(1, "h-1"), (2, "h-1")])
        conn.commit()
        gid = goals.propose(conn, 2, "Subir el Cocuy", "2026-11-02", kind="milestone", deadline="2027-06-01",
                            hogar_id="h-1", visibility="household")
        goals.activate(conn, gid)

        r = client.get("/goals")  # person 1 (default): a member, not the creator
        self.assertEqual(r.status_code, 200)
        self.assertIn("Compartida con tu hogar", r.text)
        self.assertIn("la creó Owner", r.text)

        self.addCleanup(web.app.dependency_overrides.clear)
        web.app.dependency_overrides[identity.current_person_id] = lambda: 2
        r = client.get("/goals")
        self.assertIn("Compartida con tu hogar", r.text)
        self.assertNotIn("la creó", r.text)

        web.app.dependency_overrides.clear()
        db.set_language(conn, "en", 1)
        r = client.get("/goals")
        self.assertIn("Shared with your household", r.text)
        self.assertIn("created by Owner", r.text)


class LegacyMetricHouseholdRowWebTest(unittest.TestCase):
    """A metric goal marked household from before this slice (goals.propose now refuses to create
    one) stays creator-only on every surface: Metas' list, the goal page, Hoy's habits, and
    habit check-off."""

    def test_member_cannot_reach_a_legacy_metric_household_goal(self):
        conn = _reset_db(self)
        conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'Partner')")
        conn.executemany(
            "INSERT INTO hogar_miembro (person_id, hogar_id, actualizado_at) VALUES (?, ?, '2026-01-01T00:00:00+00:00')",
            [(1, "h-1"), (2, "h-1")])
        gid = goals.propose(conn, 1, "Old shared metric goal", "2026-11-02", metric_key="steps",
                            direction="raise", target_value=9000.0, baseline_value=6000.0,
                            deadline="2026-12-14")
        conn.execute("UPDATE goal SET hogar_id = 'h-1', visibility = 'household' WHERE id = ?", (gid,))
        goals.activate(conn, gid)
        hid = goals.add_habit(conn, gid, "Caminar", {"per": "day", "times": 1})
        conn.commit()

        web.app.dependency_overrides[identity.current_person_id] = lambda: 2
        self.addCleanup(web.app.dependency_overrides.clear)

        r_list = client.get("/goals")
        self.assertEqual(r_list.status_code, 200)
        self.assertNotIn("Old shared metric goal", r_list.text)

        r_page = client.get(f"/goals/{gid}")
        self.assertEqual(r_page.status_code, 404)

        with mock.patch.object(comun, "_today_local", return_value=date(2026, 11, 2)):
            r_hoy = client.get("/")
        self.assertEqual(r_hoy.status_code, 200)
        self.assertNotIn("Caminar", r_hoy.text)

        r_check = client.post(f"/habits/{hid}/check", data={"day": "2026-11-02", "done": "1", "back": "/"})
        self.assertEqual(r_check.status_code, 404)


class OtherMemberHabitRowTest(unittest.TestCase):
    """BODY-HOGAR-MIEMBRO-1-M fix 3: another member's habit row draws no checkbox/button."""

    def test_other_members_habit_row_has_no_checkbox_or_button(self):
        conn = _reset_db(self)
        conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'Ana')")
        conn.executemany(
            "INSERT INTO hogar_miembro (person_id, hogar_id, actualizado_at) VALUES (?, ?, '2026-01-01T00:00:00+00:00')",
            [(1, "h-1"), (2, "h-1")])
        conn.commit()
        gid = goals.propose(conn, 1, "Aventura compartida", "2026-11-02", kind="milestone",
                            deadline="2027-06-01", hogar_id="h-1", visibility="household")
        goals.activate(conn, gid)
        goals.add_habit(conn, gid, "Entrenar", {"per": "week", "times": 1}, assignee_person_id=2)

        r = client.get(f"/goals/{gid}")
        self.assertEqual(r.status_code, 200)
        self.assertIn("De Ana", r.text)
        idx = r.text.index("Entrenar")
        row_html = r.text[max(0, idx - 400):idx + 200]
        self.assertNotIn('type="checkbox"', row_html)
        self.assertNotIn("<button", row_html)
        self.assertNotIn('class="box"', row_html)
        self.assertIn("boxbtn-spacer", row_html)


class HabitCheckLateCorrectionTest(unittest.TestCase):
    """BODY-SEMANAS-TARDIAS-1: cerrar_semanas (the daily pull) only ever re-closes the current and
    previous week, so a habit check POSTed for an OLDER week must re-close that one week itself,
    in the same request; a check for the current week writes no goal_check row at all -- that
    week is still the daily pull's alone."""

    def test_check_for_an_older_week_updates_its_stored_goal_check_row(self):
        conn = _reset_db(self)
        gid = goals.propose(conn, 1, "Steps", "2026-09-01", kind="milestone", deadline="2027-01-01")
        goals.activate(conn, gid)
        hid = goals.add_habit(conn, gid, "Caminar", {"per": "day", "times": 1})
        conn.commit()
        # A stale row, as if the daily pull had closed this week once already, three weeks before
        # "today" (2026-11-05, a Thursday; this week's Monday is 2026-11-02).
        goals.weekly_check(conn, gid, 1, "2026-10-12")
        stale = conn.execute("SELECT habits_done FROM goal_check WHERE goal_id = ? AND week_start = ?",
                             (gid, "2026-10-12")).fetchone()
        self.assertEqual(stale["habits_done"], 0)

        with mock.patch.object(comun, "_today_local", return_value=date(2026, 11, 5)):
            r = client.post(f"/habits/{hid}/check", data={"day": "2026-10-13", "done": "1", "back": "/"})
        self.assertEqual(r.status_code, 303)

        row = conn.execute("SELECT habits_done FROM goal_check WHERE goal_id = ? AND week_start = ?",
                           (gid, "2026-10-12")).fetchone()
        self.assertEqual(row["habits_done"], 1)

    def test_check_for_the_current_week_writes_no_goal_check_row(self):
        conn = _reset_db(self)
        gid = goals.propose(conn, 1, "Steps", "2026-09-01", kind="milestone", deadline="2027-01-01")
        goals.activate(conn, gid)
        hid = goals.add_habit(conn, gid, "Caminar", {"per": "day", "times": 1})
        conn.commit()

        with mock.patch.object(comun, "_today_local", return_value=date(2026, 11, 5)):
            r = client.post(f"/habits/{hid}/check", data={"day": "2026-11-05", "done": "1", "back": "/"})
        self.assertEqual(r.status_code, 303)

        n = conn.execute("SELECT COUNT(*) FROM goal_check WHERE goal_id = ?", (gid,)).fetchone()[0]
        self.assertEqual(n, 0)


if __name__ == "__main__":
    unittest.main()
