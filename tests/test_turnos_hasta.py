"""BODY-TURNOS-HASTA-1: the /shifts page says how far the confirmed schedule reaches (the same
answer `turnos_alcance.alcance_confirmados` gives, which `body/agente/herramientas.py`'s own
`_leer_turnos` also uses), never the day a file happened to arrive -- invented demo data only.
"""
import ast
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

from fastapi.testclient import TestClient

from body import config, db, identity, shift_import, turnos_alcance, web
from body.i18n import T
from body.rutas import turnos as turnos_ruta

TODAY = date.today()
FUTURE = TODAY + timedelta(days=5)
PAST = TODAY - timedelta(days=5)


def _as(person_id: int) -> None:
    web.app.dependency_overrides[identity.current_person_id] = lambda: person_id


def _fresh_conn(case: unittest.TestCase, name: str = "a.db"):
    orig_db_path = config.DB_PATH
    case.addCleanup(lambda: setattr(config, "DB_PATH", orig_db_path))
    config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / name
    conn = db.connect()
    case.addCleanup(conn.close)
    db.init(conn)
    return conn


def _insert_shift(conn, person_id: int, day: str, kind: str = "night") -> None:
    conn.execute("INSERT INTO shift (person_id, day, kind, source) VALUES (?, ?, ?, 'manual')",
                 (person_id, day, kind))


def _propose_and_confirm(conn, person_id: int, received: str, days: list[str]) -> None:
    """Builds a confirmed batch through the real propose -> confirm flow (never a hand-written
    shift_batch row), so `received` can differ from the days it covers exactly as a real re-sent
    mail would."""
    data = {
        "source": {"mail_subject": "TURNOS", "received": received, "extracted_at": received},
        "person": "demo", "timezone": "America/Bogota",
        "shifts": [{"day": d, "kind": "night", "code": "N", "start_local": f"{d}T22:00",
                    "end_local": None, "holiday": False, "sunday": False, "note": None} for d in days],
    }
    file_name = f"turnos-{received.replace(':', '').replace('-', '')}.json"
    batch_id = shift_import.propose_data(conn, data, file_name, person_id)
    shift_import.confirm(conn, batch_id)


# ================================================================================================
# turnos_alcance.alcance_confirmados: the shared computation
# ================================================================================================

class AlcanceConfirmadosTest(unittest.TestCase):
    def setUp(self):
        self.conn = _fresh_conn(self)

    def test_none_when_no_confirmed_shift(self):
        self.assertIsNone(turnos_alcance.alcance_confirmados(self.conn, 1))

    def test_trailing_off_day_still_counts_toward_ultimo_dia(self):
        """BODY-LEER-TURNOS-ALCANCE-1-M's own ruling: ultimo_dia spans every kind, days off
        included -- the schedule is known through that day, even when the last entry is a rest
        day rather than a work shift."""
        _insert_shift(self.conn, 1, "2026-01-10", kind="night")
        _insert_shift(self.conn, 1, "2026-01-11", kind="off")
        self.conn.commit()
        out = turnos_alcance.alcance_confirmados(self.conn, 1)
        self.assertEqual(out["ultimo_dia"], "2026-01-11")
        self.assertEqual(out["dias"], 1)
        self.assertEqual(out["libres"], 1)


# ================================================================================================
# GET /shifts: the line itself
# ================================================================================================

class ShiftsHastaLineTest(unittest.TestCase):
    client = TestClient(web.app, follow_redirects=False)

    def setUp(self):
        self.conn = _fresh_conn(self)
        db.set_trabaja_turnos(self.conn, True, 1)
        self.addCleanup(web.app.dependency_overrides.clear)
        _as(1)

    def test_future_last_day_prints_date_and_no_second_line(self):
        _insert_shift(self.conn, 1, FUTURE.isoformat(), kind="night")
        self.conn.commit()
        page = self.client.get("/shifts").text
        es = T("es")
        self.assertIn(es("shifts.loaded_through").split("{date}")[0], page)
        self.assertNotIn(es("shifts.no_shifts_after"), page)
        self.assertNotIn("shifts.loaded_through", page)  # the key itself never leaks untranslated

    def test_past_last_day_prints_both_lines(self):
        _insert_shift(self.conn, 1, PAST.isoformat(), kind="night")
        self.conn.commit()
        page = self.client.get("/shifts").text
        es = T("es")
        self.assertIn(es("shifts.loaded_through").split("{date}")[0], page)
        self.assertIn(es("shifts.no_shifts_after"), page)

    def test_no_confirmed_shift_keeps_the_empty_state(self):
        page = self.client.get("/shifts").text
        self.assertIn(T("es")("patron.empty_intro"), page)
        self.assertNotIn("shifts.loaded_through", page)
        self.assertNotIn("shifts.no_shifts_after", page)

    def test_english_future(self):
        db.set_language(self.conn, "en", 1)
        _insert_shift(self.conn, 1, FUTURE.isoformat(), kind="night")
        self.conn.commit()
        page = self.client.get("/shifts").text
        en = T("en")
        self.assertIn(en("shifts.loaded_through").split("{date}")[0], page)
        self.assertNotIn(en("shifts.no_shifts_after"), page)

    def test_english_past(self):
        db.set_language(self.conn, "en", 1)
        _insert_shift(self.conn, 1, PAST.isoformat(), kind="night")
        self.conn.commit()
        page = self.client.get("/shifts").text
        en = T("en")
        self.assertIn(en("shifts.no_shifts_after"), page)

    def test_newer_file_received_with_older_shifts_does_not_move_the_date(self):
        """The old behaviour read `shift_import.latest_confirmed(...)["received"]` -- whichever
        batch was CONFIRMED last. Here the batch confirmed last (B, received well after A) covers
        only a day in the past, while the earlier-received batch (A) covers a day in the future;
        the page must still say the schedule reaches the future day A actually covers."""
        _propose_and_confirm(self.conn, 1, "2026-01-01T08:00:00-05:00", [FUTURE.isoformat()])
        _propose_and_confirm(self.conn, 1, "2026-06-01T08:00:00-05:00", [PAST.isoformat()])
        self.conn.commit()
        confirmado = shift_import.latest_confirmed(self.conn, 1)
        self.assertEqual(confirmado["received"], "2026-06-01T08:00:00-05:00")  # B is the latest FILE
        out = turnos_alcance.alcance_confirmados(self.conn, 1)
        self.assertEqual(out["ultimo_dia"], FUTURE.isoformat())  # but the schedule reaches further
        page = self.client.get("/shifts").text
        es = T("es")
        self.assertIn(es("shifts.loaded_through").split("{date}")[0], page)
        self.assertNotIn(es("shifts.no_shifts_after"), page)  # FUTURE is today or later


# ================================================================================================
# the route never imports from body.agente (ORCH-CARLOS-DELEGATES-TIER-1-1 ruling 1)
# ================================================================================================

class RouteNeverImportsAgenteTest(unittest.TestCase):
    def test_turnos_route_source_has_no_agente_import(self):
        source = Path(turnos_ruta.__file__).read_text(encoding="utf-8")
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                self.assertNotIn("agente", node.module or "")
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    self.assertNotIn("agente", alias.name)


if __name__ == "__main__":
    unittest.main()
