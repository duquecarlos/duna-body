"""ORCH-CARLOS-DELEGATES-TIER-1-1: Hoy's own read-and-answer check-in card. BODY-BLOQUE-ENTRENO-
1-INV found the post-session check-in (BODY-PARTIDO-2) rendered only on the session page, with
nothing to open it from Hoy -- the orchestrator's ruling: the next time the person opens Today.

Ruling 1: the person's own most recent activity whose check-in set is non-empty, has no stored
answer, and ended within CHECKIN_HOY_HORAS (36h) -- at most one card, an honest gap otherwise.
Ruling 2: one builder (entreno_sesion_rutas._checkin_ctx) for both screens, posting to the SAME
save route with an added `volver` so the person lands back on Hoy. Invented data only, no real
health figure."""
from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

from tests._db import open_conn

from fastapi.testclient import TestClient

from body import config, db, identity, web
from body.i18n import T
from body.rutas import hoy

ROOT = Path(__file__).resolve().parent.parent
I18N_DIR = ROOT / "body" / "i18n"

ES = T("es")
EN = T("en")
client = TestClient(web.app, follow_redirects=False)


def _load_lang(lang: str) -> dict:
    return json.loads((I18N_DIR / f"{lang}.json").read_text(encoding="utf-8"))


def _es(key: str) -> str:
    return _load_lang("es")[key]


def _en(key: str) -> str:
    return _load_lang("en")[key]


def _mkconn(case: unittest.TestCase) -> "db.sqlite3.Connection":
    conn = open_conn(case, Path(tempfile.mkdtemp(dir=TMP)) / "t.db")
    db.init(conn)
    return conn


def _activity(conn, person_id: int, source_id: str, start_local: str, type_: str | None,
              name: str | None, duration_s: float, source: str = "garmin") -> None:
    conn.execute(
        "INSERT INTO activity (person_id, source_id, day, start_local, type, name, duration_s, source) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (person_id, source_id, start_local[:10], start_local, type_, name, duration_s, source))
    conn.commit()


# ---- hoy._checkin_hoy_ctx, direct -----------------------------------------------------------

class CheckinHoyCtxTest(unittest.TestCase):
    def setUp(self):
        self.conn = _mkconn(self)
        self.person = db.person(self.conn, 1)
        self.tz = ZoneInfo(self.person["timezone"])

    def _start_for_fin(self, horas_atras: float, duracion_s: float = 1800.0) -> tuple[str, datetime]:
        fin = datetime.now(self.tz) - timedelta(hours=horas_atras)
        inicio = fin - timedelta(seconds=duracion_s)
        return inicio.strftime("%Y-%m-%dT%H:%M:%S"), fin

    def test_recent_unanswered_cardio_session_shows_its_own_questions(self):
        inicio, fin = self._start_for_fin(2)
        _activity(self.conn, 1, "b1", inicio, "other", "Baloncesto", 1800.0)
        ctx = hoy._checkin_hoy_ctx(ES, self.conn, 1, self.person)
        self.assertIsNotNone(ctx)
        self.assertEqual(ctx["source_id"], "b1")
        self.assertEqual([p["clave"] for p in ctx["checkin"]["preguntas"]],
                          ["formato", "sensacion", "calentamiento", "comida"])
        self.assertEqual(ctx["hora"], fin.strftime("%H:%M"))
        self.assertEqual(ctx["minutos"], "30")

    def test_recent_unanswered_strength_session_shows_its_own_questions(self):
        inicio, _ = self._start_for_fin(2)
        _activity(self.conn, 1, "s1", inicio, "strength_training", None, 1800.0)
        ctx = hoy._checkin_hoy_ctx(ES, self.conn, 1, self.person)
        self.assertIsNotNone(ctx)
        self.assertEqual([p["clave"] for p in ctx["checkin"]["preguntas"]],
                          ["enfoque", "sensacion", "calentamiento"])

    def test_session_40h_old_shows_nothing(self):
        inicio, _ = self._start_for_fin(40)
        _activity(self.conn, 1, "b1", inicio, "other", "Baloncesto", 1800.0)
        self.assertIsNone(hoy._checkin_hoy_ctx(ES, self.conn, 1, self.person))

    def test_answered_session_shows_nothing(self):
        inicio, _ = self._start_for_fin(2)
        _activity(self.conn, 1, "b1", inicio, "other", "Baloncesto", 1800.0)
        db.registrar_respuestas_sesion(self.conn, 1, "garmin", "b1", {"sensacion": "4"})
        self.assertIsNone(hoy._checkin_hoy_ctx(ES, self.conn, 1, self.person))

    def test_session_with_an_empty_question_set_shows_nothing(self):
        inicio, _ = self._start_for_fin(2)
        _activity(self.conn, 1, "c1", inicio, "cycling", None, 1800.0)
        db.guardar_set_pregunta(self.conn, 1, "cycling", "", [])
        self.assertIsNone(hoy._checkin_hoy_ctx(ES, self.conn, 1, self.person))

    def test_two_sessions_only_the_newest(self):
        inicio_vieja, _ = self._start_for_fin(10)
        inicio_nueva, fin_nueva = self._start_for_fin(1)
        _activity(self.conn, 1, "old1", inicio_vieja, "other", "Baloncesto", 1800.0)
        _activity(self.conn, 1, "new1", inicio_nueva, "other", "Baloncesto", 1800.0)
        ctx = hoy._checkin_hoy_ctx(ES, self.conn, 1, self.person)
        self.assertIsNotNone(ctx)
        self.assertEqual(ctx["source_id"], "new1")
        self.assertEqual(ctx["hora"], fin_nueva.strftime("%H:%M"))

    def test_newest_already_answered_falls_back_to_an_older_unanswered_one(self):
        inicio_vieja, _ = self._start_for_fin(10)
        inicio_nueva, _ = self._start_for_fin(1)
        _activity(self.conn, 1, "old1", inicio_vieja, "other", "Baloncesto", 1800.0)
        _activity(self.conn, 1, "new1", inicio_nueva, "other", "Baloncesto", 1800.0)
        db.registrar_respuestas_sesion(self.conn, 1, "garmin", "new1", {"sensacion": "4"})
        ctx = hoy._checkin_hoy_ctx(ES, self.conn, 1, self.person)
        self.assertIsNotNone(ctx)
        self.assertEqual(ctx["source_id"], "old1")

    def test_another_persons_session_never_shows(self):
        self.conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'B')")
        self.conn.commit()
        inicio, _ = self._start_for_fin(2)
        _activity(self.conn, 2, "b2", inicio, "other", "Baloncesto", 1800.0)
        self.assertIsNone(hoy._checkin_hoy_ctx(ES, self.conn, 1, self.person))

    def test_non_utc_timezone_just_under_the_36h_edge_shows(self):
        self.conn.execute("UPDATE person SET timezone = 'Pacific/Auckland' WHERE id = 1")
        self.conn.commit()
        self.person = db.person(self.conn, 1)
        self.tz = ZoneInfo(self.person["timezone"])
        inicio, _ = self._start_for_fin(35.9)
        _activity(self.conn, 1, "b1", inicio, "other", "Baloncesto", 1800.0)
        self.assertIsNotNone(hoy._checkin_hoy_ctx(ES, self.conn, 1, self.person))

    def test_non_utc_timezone_just_over_the_36h_edge_shows_nothing(self):
        self.conn.execute("UPDATE person SET timezone = 'Pacific/Auckland' WHERE id = 1")
        self.conn.commit()
        self.person = db.person(self.conn, 1)
        self.tz = ZoneInfo(self.person["timezone"])
        inicio, _ = self._start_for_fin(36.1)
        _activity(self.conn, 1, "b1", inicio, "other", "Baloncesto", 1800.0)
        self.assertIsNone(hoy._checkin_hoy_ctx(ES, self.conn, 1, self.person))


# ---- route: the card renders on Hoy, saves through the shared route, and clears -------------

def _as(tc: unittest.TestCase, person_id: int) -> None:
    tc.addCleanup(web.app.dependency_overrides.clear)
    web.app.dependency_overrides[identity.current_person_id] = lambda: person_id


def _reset_db(tc: unittest.TestCase, name: str) -> "db.sqlite3.Connection":
    orig = config.DB_PATH
    tc.addCleanup(lambda: setattr(config, "DB_PATH", orig))
    config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / name
    conn = db.connect()
    tc.addCleanup(conn.close)
    db.init(conn)
    conn.commit()
    return conn


class HoyCardRouteTest(unittest.TestCase):
    def setUp(self):
        self.conn = _reset_db(self, "hoy_checkin.db")
        _as(self, 1)
        person = db.person(self.conn, 1)
        tz = ZoneInfo(person["timezone"])
        fin = datetime.now(tz) - timedelta(hours=2)
        inicio = fin - timedelta(seconds=1800)
        self.day = inicio.strftime("%Y-%m-%d")
        _activity(self.conn, 1, "b1", inicio.strftime("%Y-%m-%dT%H:%M:%S"), "other", "Baloncesto", 1800.0)
        db.set_metric(self.conn, self.day, "resting_hr", 60.0, "garmin", 1)
        self.conn.commit()

    def test_card_appears_on_hoy_with_its_own_questions(self):
        r = client.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertIn('id="checkin-hoy"', r.text)
        self.assertIn(_es("checkin_hoy.chip_nueva"), r.text)
        self.assertIn('name="formato"', r.text)
        self.assertIn(_es("checkin_hoy.ver_sesion"), r.text)
        self.assertIn(_es("checkin_sesion.guardar"), r.text)

    def test_saving_through_hoy_returns_to_hoy_and_the_card_is_gone(self):
        r = client.post(f"/day/{self.day}/entreno/b1/checkin", data={
            "formato": "media_cancha", "sensacion": "4", "volver": "/",
        })
        self.assertEqual(r.status_code, 303)
        self.assertEqual(r.headers["location"], "/")
        self.assertEqual(db.respuestas_de_sesion(self.conn, 1, "garmin", "b1"),
                          {"formato": "media_cancha", "sensacion": "4"})
        r2 = client.get("/")
        self.assertNotIn('id="checkin-hoy"', r2.text)

    def test_no_volver_keeps_the_session_pages_own_redirect(self):
        r = client.post(f"/day/{self.day}/entreno/b1/checkin", data={"sensacion": "4"})
        self.assertEqual(r.status_code, 303)
        self.assertTrue(r.headers["location"].endswith("#checkin"))

    def test_external_volver_falls_back_to_home(self):
        r = client.post(f"/day/{self.day}/entreno/b1/checkin",
                        data={"sensacion": "4", "volver": "https://evil.example/"})
        self.assertEqual(r.headers["location"], "/")

    def test_protocol_relative_volver_falls_back_to_home(self):
        r = client.post(f"/day/{self.day}/entreno/b1/checkin",
                        data={"sensacion": "4", "volver": "//evil.example"})
        self.assertEqual(r.headers["location"], "/")

    def test_renders_in_english(self):
        self.conn.execute("UPDATE person SET language = 'en' WHERE id = 1")
        self.conn.commit()
        r = client.get("/")
        self.assertIn(_en("checkin_hoy.chip_nueva"), r.text)
        self.assertIn(_en("checkin_hoy.ver_sesion"), r.text)


class HeaderWordingTest(unittest.TestCase):
    """BODY-CUERPO-GIRO-LESION-1 ruling 4: `{hora}` is the session's own END time, never a sync
    timestamp -- the header says so ("terminó"/"ended"), not "sincronizada"/"synced"."""

    def test_header_says_ended_not_synced(self):
        self.assertIn("terminó", _es("checkin_hoy.titulo"))
        self.assertNotIn("sincroniz", _es("checkin_hoy.titulo"))
        self.assertIn("ended", _en("checkin_hoy.titulo"))
        self.assertNotIn("sync", _en("checkin_hoy.titulo"))


if __name__ == "__main__":
    unittest.main()
