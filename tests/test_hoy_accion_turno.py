"""BODY-HOY-ACCION-TURNO-1: the readiness action line reads today's confirmed shift. On a
night-shift day, "an earlier night tonight" is impossible advice -- the sleep/battery parts take
a new word, `siesta_turno`, instead; every other part and every other shift kind (or no shift)
keep the original words. Invented demo data only, no network."""
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

from fastapi.testclient import TestClient

from body import config, db, identity, readiness, web
from body.i18n import T
from body.rutas import comun, hoy

ES = T("es")
EN = T("en")
PERSON_A = 1


def _esc(s: str) -> str:
    """Jinja autoescapes rendered copy -- "tonight's" comes back as "tonight&#39;s" -- so a page
    assertion compares against the same escaping (tests/test_hoy_turno.py's own convention)."""
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&#34;").replace("'", "&#39;")


def _insert_shift(conn, person_id: int, day: str, kind: str) -> None:
    conn.execute(
        "INSERT INTO shift (person_id, day, kind, start_local, end_local, source) VALUES (?, ?, ?, NULL, NULL, 'manual')",
        (person_id, day, kind),
    )


class AccionPureTest(unittest.TestCase):
    """readiness.accion() alone (ruling 2): a `night` shift overrides sleep/battery to
    `siesta_turno`; every other part, and every other shift kind (or None), keeps the original
    per-part word."""

    def test_no_shift_keeps_original_words(self):
        self.assertEqual(readiness.accion("sleep"), "sueno")
        self.assertEqual(readiness.accion("battery"), "bateria")
        self.assertEqual(readiness.accion("hrv"), "liviano")
        self.assertEqual(readiness.accion("stress"), "liviano")
        self.assertEqual(readiness.accion("resting_hr"), "liviano")

    def test_night_overrides_sleep_and_battery_only(self):
        self.assertEqual(readiness.accion("sleep", "night"), "siesta_turno")
        self.assertEqual(readiness.accion("battery", "night"), "siesta_turno")
        self.assertEqual(readiness.accion("hrv", "night"), "liviano")
        self.assertEqual(readiness.accion("stress", "night"), "liviano")
        self.assertEqual(readiness.accion("resting_hr", "night"), "liviano")

    def test_morning_keeps_original_words(self):
        self.assertEqual(readiness.accion("sleep", "morning"), "sueno")
        self.assertEqual(readiness.accion("battery", "morning"), "bateria")
        self.assertEqual(readiness.accion("hrv", "morning"), "liviano")

    def test_off_keeps_original_words(self):
        self.assertEqual(readiness.accion("sleep", "off"), "sueno")
        self.assertEqual(readiness.accion("battery", "off"), "bateria")
        self.assertEqual(readiness.accion("hrv", "off"), "liviano")


class ReadingTurnoPureTest(unittest.TestCase):
    """body/rutas/hoy.py's own _reading(), direct -- no database, no route."""

    def _r(self, *parts):
        return readiness.Readiness("2026-12-10", None, list(parts), [])

    def test_sleep_weakest_on_a_night_day_uses_the_nap_word(self):
        weak = readiness.Part("sleep", 400.0, 480.0, 40.0, 0.25, "2026-12-10")
        out = hoy._reading(ES, self._r(weak), "night")
        self.assertIn(ES("today.accion.siesta_turno"), out)
        self.assertNotIn(ES("today.accion.sueno"), out)

    def test_battery_weakest_on_a_night_day_uses_the_nap_word(self):
        weak = readiness.Part("battery", 30.0, 65.0, 30.0, 0.20, "2026-12-10")
        out = hoy._reading(ES, self._r(weak), "night")
        self.assertIn(ES("today.accion.siesta_turno"), out)
        self.assertNotIn(ES("today.accion.bateria"), out)

    def test_hrv_weakest_on_a_night_day_keeps_liviano(self):
        weak = readiness.Part("hrv", 30.0, 50.0, 30.0, 0.30, "2026-12-10")
        out = hoy._reading(ES, self._r(weak), "night")
        self.assertIn(ES("today.accion.liviano"), out)
        self.assertNotIn(ES("today.accion.siesta_turno"), out)

    def test_sleep_weakest_with_no_shift_keeps_the_original_word(self):
        weak = readiness.Part("sleep", 400.0, 480.0, 40.0, 0.25, "2026-12-10")
        out = hoy._reading(ES, self._r(weak), None)
        self.assertIn(ES("today.accion.sueno"), out)
        self.assertNotIn(ES("today.accion.siesta_turno"), out)


class WebRenderTest(unittest.TestCase):
    """The route: today() reads turno_de_hoy's own `["hoy"]` once and passes its kind into
    _reading -- the same shift already shown two lines above on the page. Three parts always
    present (sleep, battery, hrv -- readiness.MIN_PARTS) so r.score is computed and the reading
    line actually renders (the honest-gap branch otherwise takes over); the weakest one is set
    low, the other two high, so `min(r.parts, ...)` always lands on the part under test."""

    client = TestClient(web.app, follow_redirects=False)

    def _reset_db(self, name: str):
        orig = config.DB_PATH
        self.addCleanup(lambda: setattr(config, "DB_PATH", orig))
        self.addCleanup(web.app.dependency_overrides.clear)
        config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / name
        conn = db.connect()
        self.addCleanup(conn.close)
        db.init(conn)
        web.app.dependency_overrides[identity.current_person_id] = lambda: PERSON_A
        conn.commit()
        return conn

    def _hrv_baseline(self, conn, hoy_day: date) -> None:
        """7 days of alternating values before `hoy_day` so the baseline has a non-zero spread
        (readiness._vs_baseline needs sd > 0 to produce a subscore at all)."""
        for i in range(1, 8):
            day = (hoy_day - timedelta(i)).isoformat()
            db.set_metric(conn, day, "hrv_last_night", 45.0 if i % 2 else 55.0, "garmin", PERSON_A)

    def _three_parts(self, conn, hoy_day: date, *, weak: str) -> None:
        """sleep, battery and hrv all present, with exactly `weak` low and the other two high."""
        self._hrv_baseline(conn, hoy_day)
        db.set_metric(conn, hoy_day.isoformat(), "sleep_minutes", 300.0 if weak == "sleep" else 460.0, "garmin", PERSON_A)
        db.set_metric(conn, hoy_day.isoformat(), "sleep_need_min", 480.0, "garmin", PERSON_A)
        db.set_metric(conn, hoy_day.isoformat(), "body_battery_wake", 15.0 if weak == "battery" else 85.0,
                      "garmin", PERSON_A)
        db.set_metric(conn, hoy_day.isoformat(), "hrv_last_night", 20.0 if weak == "hrv" else 55.0, "garmin", PERSON_A)

    def test_night_shift_sleep_weakest_shows_nap_not_earlier_night_es(self):
        conn = self._reset_db("night_sleep_es.db")
        hoy_day = date(2026, 6, 10)
        self._three_parts(conn, hoy_day, weak="sleep")
        _insert_shift(conn, PERSON_A, hoy_day.isoformat(), "night")
        conn.commit()
        with mock.patch.object(comun, "_today_local", return_value=hoy_day):
            r = self.client.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertIn(_esc(ES("today.accion.siesta_turno")), r.text)
        self.assertNotIn(_esc(ES("today.accion.sueno")), r.text)

    def test_night_shift_sleep_weakest_shows_nap_not_earlier_night_en(self):
        conn = self._reset_db("night_sleep_en.db")
        hoy_day = date(2026, 6, 10)
        self._three_parts(conn, hoy_day, weak="sleep")
        _insert_shift(conn, PERSON_A, hoy_day.isoformat(), "night")
        db.set_language(conn, "en", PERSON_A)
        conn.commit()
        with mock.patch.object(comun, "_today_local", return_value=hoy_day):
            r = self.client.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertIn(_esc(EN("today.accion.siesta_turno")), r.text)
        self.assertNotIn(_esc(EN("today.accion.sueno")), r.text)

    def test_night_shift_battery_weakest_shows_nap_es(self):
        conn = self._reset_db("night_battery_es.db")
        hoy_day = date(2026, 6, 11)
        self._three_parts(conn, hoy_day, weak="battery")
        _insert_shift(conn, PERSON_A, hoy_day.isoformat(), "night")
        conn.commit()
        with mock.patch.object(comun, "_today_local", return_value=hoy_day):
            r = self.client.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertIn(_esc(ES("today.accion.siesta_turno")), r.text)
        self.assertNotIn(_esc(ES("today.accion.bateria")), r.text)

    def test_night_shift_battery_weakest_shows_nap_en(self):
        conn = self._reset_db("night_battery_en.db")
        hoy_day = date(2026, 6, 11)
        self._three_parts(conn, hoy_day, weak="battery")
        _insert_shift(conn, PERSON_A, hoy_day.isoformat(), "night")
        db.set_language(conn, "en", PERSON_A)
        conn.commit()
        with mock.patch.object(comun, "_today_local", return_value=hoy_day):
            r = self.client.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertIn(_esc(EN("today.accion.siesta_turno")), r.text)
        self.assertNotIn(_esc(EN("today.accion.bateria")), r.text)

    def test_morning_shift_sleep_weakest_keeps_the_old_sentence(self):
        conn = self._reset_db("morning_sleep.db")
        hoy_day = date(2026, 6, 12)
        self._three_parts(conn, hoy_day, weak="sleep")
        _insert_shift(conn, PERSON_A, hoy_day.isoformat(), "morning")
        conn.commit()
        with mock.patch.object(comun, "_today_local", return_value=hoy_day):
            r = self.client.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertIn(_esc(ES("today.accion.sueno")), r.text)
        self.assertNotIn(_esc(ES("today.accion.siesta_turno")), r.text)

    def test_no_shift_sleep_weakest_keeps_the_old_sentence(self):
        conn = self._reset_db("no_shift_sleep.db")
        hoy_day = date(2026, 6, 13)
        self._three_parts(conn, hoy_day, weak="sleep")
        conn.commit()
        with mock.patch.object(comun, "_today_local", return_value=hoy_day):
            r = self.client.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertIn(_esc(ES("today.accion.sueno")), r.text)
        self.assertNotIn(_esc(ES("today.accion.siesta_turno")), r.text)

    def test_night_shift_hrv_weakest_keeps_keep_today_easy(self):
        conn = self._reset_db("night_hrv.db")
        hoy_day = date(2026, 6, 14)
        self._three_parts(conn, hoy_day, weak="hrv")
        _insert_shift(conn, PERSON_A, hoy_day.isoformat(), "night")
        conn.commit()
        with mock.patch.object(comun, "_today_local", return_value=hoy_day):
            r = self.client.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertIn(_esc(ES("today.accion.liviano")), r.text)
        self.assertNotIn(_esc(ES("today.accion.siesta_turno")), r.text)
