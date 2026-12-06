"""BODY-TENDENCIAS-UN-VALOR-1: a live outage -- /trends answered 500 for Carlos on every range
because a self-measured key (min_days=1, body/rutas/tendencias.py) can have exactly one reading,
and `statistics.quantiles(vals, n=4)` raises StatisticsError below two data points on Python 3.12
(the server's own version), while 3.13 (this PC's) does not. Invented demo data only, no real
health figures.
"""
import statistics
import tempfile
import unittest
from contextlib import contextmanager
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

from fastapi.testclient import TestClient

from body import config, db, identity, web
from body.agente import herramientas

PERSON_A = 1
SELF_KEY = "body_weight_kg"  # a self-measured key: min_days=1 on Tendencias, min_days=1 in herramientas


@contextmanager
def _comportamiento_312():
    """Patches `statistics.quantiles` to behave as Python 3.12 does: StatisticsError below two
    data points, the real answer otherwise. Makes the bug reproduce on ANY Python version running
    this test, including 3.13 (this PC's), where the unpatched function quietly answers a single
    value three times over and never raises."""
    real = statistics.quantiles

    def _como_312(data, *, n=4, method="exclusive"):
        datos = list(data)
        if len(datos) < 2:
            raise statistics.StatisticsError("must have at least two data points")
        return real(datos, n=n, method=method)

    with mock.patch("statistics.quantiles", side_effect=_como_312):
        yield


def _conn(case: unittest.TestCase):
    orig_db_path = config.DB_PATH
    case.addCleanup(lambda: setattr(config, "DB_PATH", orig_db_path))
    config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "un_valor.db"
    conn = db.connect()
    case.addCleanup(conn.close)
    db.init(conn)
    return conn


def _as(person_id: int) -> None:
    web.app.dependency_overrides[identity.current_person_id] = lambda: person_id


def _seed_watch_metric(conn, start: date, n: int = 20) -> None:
    """Enough days of a default-grid, Garmin-origin key (resting_hr, >= TREND_MIN_DAYS) that
    /trends renders its main card grid at all -- `body_weight_kg` alone, behind "Ver todas las
    medidas", would otherwise never reach a page: with zero main cards /trends returns its own
    empty/soon-page early, before the self-measured group is even built."""
    for i in range(n):
        db.set_metric(conn, (start + timedelta(i)).isoformat(), "resting_hr", 55.0, "garmin", PERSON_A)


class Py312GuardReproducesTheOutageTest(unittest.TestCase):
    """The fixture itself: confirms it raises StatisticsError below two values, on this PC's own
    3.13, so it is a faithful stand-in for the server's 3.12 in every other test below."""

    def test_guard_raises_under_two_values(self):
        with _comportamiento_312():
            with self.assertRaises(statistics.StatisticsError):
                statistics.quantiles([1.0], n=4)

    def test_guard_answers_normally_from_two_values(self):
        with _comportamiento_312():
            self.assertEqual(list(statistics.quantiles([1.0, 2.0], n=4)),
                              list(statistics.quantiles([1.0, 2.0], n=4, method="exclusive")))


class OneReadingDoesNotTakeTrendsDownTest(unittest.TestCase):
    """A single reading of a self-measured key used to 500 every range (body/profile.py's
    `_build_profile`, called from `metric_profiles`) on Python 3.12 -- reproduced here by forcing
    that same StatisticsError on any Python version."""

    def setUp(self):
        self.conn = _conn(self)
        _as(PERSON_A)
        _seed_watch_metric(self.conn, date(2026, 10, 10))
        db.set_metric(self.conn, date(2026, 11, 1).isoformat(), SELF_KEY, 80.0, "manual", PERSON_A)
        self.conn.commit()
        self.client = TestClient(web.app, follow_redirects=False)

    def test_every_range_answers_200_with_one_reading(self):
        for r in (None, "7", "30", "90", "all"):
            with _comportamiento_312():
                params = {"r": r} if r else {}
                resp = self.client.get("/trends", params=params)
            self.assertEqual(resp.status_code, 200, f"r={r!r}")
            self.assertIn(f'id="{SELF_KEY}"', resp.text, f"r={r!r}: card missing")

    def test_assistant_metric_profile_reader_does_not_raise(self):
        with _comportamiento_312():
            out = herramientas.ejecutar(self.conn, PERSON_A, "leer_tendencias",
                                         {"metric": SELF_KEY}, "resumen")
        self.assertIn(SELF_KEY, out["metricas"])
        self.assertEqual(out["metricas"][SELF_KEY]["dias_con_datos"], 1)


class TwoReadingsAlsoAnswerTest(unittest.TestCase):
    """Two readings exercise the >= 2 branch -- `statistics.quantiles` itself runs, under the
    3.12 guard too, confirming the fix does not depend on skipping it outright."""

    def setUp(self):
        self.conn = _conn(self)
        _as(PERSON_A)
        _seed_watch_metric(self.conn, date(2026, 10, 10))
        db.set_metric(self.conn, date(2026, 11, 1).isoformat(), SELF_KEY, 80.0, "manual", PERSON_A)
        db.set_metric(self.conn, date(2026, 11, 2).isoformat(), SELF_KEY, 79.5, "manual", PERSON_A)
        self.conn.commit()
        self.client = TestClient(web.app, follow_redirects=False)

    def test_every_range_answers_200_with_two_readings(self):
        for r in (None, "7", "30", "90", "all"):
            with _comportamiento_312():
                params = {"r": r} if r else {}
                resp = self.client.get("/trends", params=params)
            self.assertEqual(resp.status_code, 200, f"r={r!r}")
            self.assertIn(f'id="{SELF_KEY}"', resp.text, f"r={r!r}: card missing")


if __name__ == "__main__":
    unittest.main()
