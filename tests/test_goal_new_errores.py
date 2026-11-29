"""ORCH-CARLOS-DELEGATES-TIER-1-1: POST /goals/new re-renders on a validation failure -- 400,
every submitted value kept, each error on its own field -- following the pattern POST
/shifts/patron already used (now also 400, same body as before). Invented demo data only.
"""
import tempfile
import unittest
from pathlib import Path

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

from fastapi.testclient import TestClient

from body import config, db, identity, web

client = TestClient(web.app, follow_redirects=False)


def _reset_db(tc: unittest.TestCase):
    orig = config.DB_PATH
    tc.addCleanup(lambda: setattr(config, "DB_PATH", orig))
    config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "g.db"
    conn = db.connect()
    tc.addCleanup(conn.close)
    db.init(conn)
    return conn


def _as(tc: unittest.TestCase, person_id: int) -> None:
    web.app.dependency_overrides[identity.current_person_id] = lambda: person_id
    tc.addCleanup(web.app.dependency_overrides.clear)


_VALID_METRIC = {
    "kind": "metric", "title": "Bajar el pulso", "area": "body",
    "metric_key": "resting_hr", "direction": "lower", "target_value": "52",
    "baseline_value": "60", "deadline": "2027-03-31",
}


class GoalNewFieldErrorsTest(unittest.TestCase):
    def setUp(self):
        self.conn = _reset_db(self)

    def _goal_count(self) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM goal").fetchone()[0]

    def test_missing_title_shows_its_own_error_and_keeps_the_rest(self):
        data = dict(_VALID_METRIC, title="")
        resp = client.post("/goals/new", data=data)
        self.assertEqual(resp.status_code, 400)
        self.assertIn("Escribe un título.", resp.text)
        self.assertIn('value="52"', resp.text)
        self.assertIn('value="60"', resp.text)
        self.assertIn('value="2027-03-31"', resp.text)
        self.assertIn('value="resting_hr" data-direction="lower" data-baseline="" selected', resp.text)
        self.assertEqual(self._goal_count(), 0)

    def test_invalid_kind_shows_its_own_error_and_keeps_the_title(self):
        data = {"kind": "bogus", "title": "Algo que escribí", "area": "body", "deadline": "2027-01-01"}
        resp = client.post("/goals/new", data=data)
        self.assertEqual(resp.status_code, 400)
        self.assertIn("Elige un tipo de meta.", resp.text)
        self.assertIn('value="Algo que escribí"', resp.text)
        # kind is invalid, so the deadline branch (gated on a known kind) never ran.
        self.assertNotIn("Elige una fecha.", resp.text)
        self.assertEqual(self._goal_count(), 0)

    def test_missing_metric_key_shows_its_own_error_and_keeps_direction(self):
        data = dict(_VALID_METRIC, metric_key="")
        resp = client.post("/goals/new", data=data)
        self.assertEqual(resp.status_code, 400)
        self.assertIn("Elige una medida.", resp.text)
        self.assertIn('value="Bajar el pulso"', resp.text)
        self.assertIn('value="lower" selected', resp.text)
        self.assertEqual(self._goal_count(), 0)

    def test_invalid_direction_shows_its_own_error_and_keeps_metric_key(self):
        data = dict(_VALID_METRIC, direction="sideways")
        resp = client.post("/goals/new", data=data)
        self.assertEqual(resp.status_code, 400)
        self.assertIn("Elige una dirección.", resp.text)
        self.assertIn('data-baseline="" selected', resp.text)
        self.assertEqual(self._goal_count(), 0)

    def test_missing_deadline_on_a_metric_goal_shows_its_own_error(self):
        data = dict(_VALID_METRIC, deadline="")
        resp = client.post("/goals/new", data=data)
        self.assertEqual(resp.status_code, 400)
        self.assertIn("Elige una fecha.", resp.text)
        self.assertIn('value="52"', resp.text)
        self.assertEqual(self._goal_count(), 0)

    def test_missing_deadline_on_a_milestone_goal_shows_its_own_error(self):
        data = {"kind": "milestone", "title": "Subir el Cocuy", "area": "adventure"}
        resp = client.post("/goals/new", data=data)
        self.assertEqual(resp.status_code, 400)
        self.assertIn("Elige una fecha.", resp.text)
        self.assertIn('value="Subir el Cocuy"', resp.text)
        self.assertEqual(self._goal_count(), 0)

    def test_non_numeric_target_value_shows_its_own_error_and_keeps_the_typed_text(self):
        data = dict(_VALID_METRIC, target_value="abc")
        resp = client.post("/goals/new", data=data)
        self.assertEqual(resp.status_code, 400)
        self.assertIn("Escribe un número para la meta.", resp.text)
        self.assertIn('value="abc"', resp.text)
        self.assertIn('value="60"', resp.text)
        self.assertEqual(self._goal_count(), 0)

    def test_non_numeric_baseline_value_shows_its_own_error_and_keeps_the_typed_text(self):
        data = dict(_VALID_METRIC, baseline_value="xyz")
        resp = client.post("/goals/new", data=data)
        self.assertEqual(resp.status_code, 400)
        self.assertIn("Escribe un número para el punto de partida.", resp.text)
        self.assertIn('value="xyz"', resp.text)
        self.assertIn('value="52"', resp.text)
        self.assertEqual(self._goal_count(), 0)

    def test_two_wrong_fields_at_once_show_both_errors_and_keep_the_rest(self):
        data = dict(_VALID_METRIC, title="", target_value="nope", why="porque sí", area="money")
        resp = client.post("/goals/new", data=data)
        self.assertEqual(resp.status_code, 400)
        self.assertIn("Escribe un título.", resp.text)
        self.assertIn("Escribe un número para la meta.", resp.text)
        self.assertIn('value="60"', resp.text)
        self.assertIn("porque sí", resp.text)
        self.assertIn('value="money" selected', resp.text)
        self.assertEqual(self._goal_count(), 0)

    def test_valid_metric_post_still_redirects(self):
        resp = client.post("/goals/new", data=_VALID_METRIC)
        self.assertEqual(resp.status_code, 303)
        self.assertRegex(resp.headers["location"], r"^/goals/\d+$")
        self.assertEqual(self._goal_count(), 1)

    def test_valid_milestone_post_still_redirects(self):
        data = {"kind": "milestone", "title": "Subir el Cocuy", "area": "adventure", "deadline": "2027-06-01"}
        resp = client.post("/goals/new", data=data)
        self.assertEqual(resp.status_code, 303)
        self.assertRegex(resp.headers["location"], r"^/goals/\d+$")
        self.assertEqual(self._goal_count(), 1)


class TwoPeopleNeverMixTest(unittest.TestCase):
    """Each failed render is built only from its own request's form data -- a second person's
    failed submission never echoes back the first person's typed text."""

    def test_a_failed_submission_never_leaks_into_another_persons_render(self):
        conn = _reset_db(self)
        conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'Compañera')")
        conn.commit()

        _as(self, 1)
        data_one = dict(_VALID_METRIC, title="Meta de Uno", target_value="nope")
        resp_one = client.post("/goals/new", data=data_one)
        self.assertEqual(resp_one.status_code, 400)
        self.assertIn('value="Meta de Uno"', resp_one.text)

        _as(self, 2)
        data_two = dict(_VALID_METRIC, title="Meta de Dos", target_value="nope")
        resp_two = client.post("/goals/new", data=data_two)
        self.assertEqual(resp_two.status_code, 400)
        self.assertIn('value="Meta de Dos"', resp_two.text)
        self.assertNotIn("Meta de Uno", resp_two.text)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM goal").fetchone()[0], 0)


class ShiftPatternFailureIsNowA400Test(unittest.TestCase):
    """ORCH-CARLOS-DELEGATES-TIER-1-1 ruling 2: the body /shifts/patron already rendered on a
    validation failure (every value kept, the error on its row) was always right -- only the
    status code was wrong."""

    def test_bad_row_rerenders_400_with_message_and_input_kept(self):
        conn = _reset_db(self)
        db.set_trabaja_turnos(conn, True, 1)
        conn.commit()
        data = {"dias": "2", "start_day": "2026-01-01", "horizon_weeks": "4",
                "kind_0": "morning", "start_0": "", "end_0": "",
                "kind_1": "off", "start_1": "", "end_1": ""}
        resp = client.post("/shifts/patron", data=data)
        self.assertEqual(resp.status_code, 400)
        self.assertIn('value="2026-01-01"', resp.text)
        self.assertIn('value="morning" selected', resp.text)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM shift_pattern").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
