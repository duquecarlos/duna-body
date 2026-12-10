"""BODY-SUENO-SONDEO-1-TIMER: Carlos, dictated 10 Dec, relayed by the desk -- look for the night
more often right after he usually wakes, so it reaches Body sooner. Covers CADENCIA_HOY's own
three-phase floor for the --hoy sweep (`pull._piso_cadencia_hoy`, read through `pull.pull_hoy_todos`)
and PAUSE_S's own "only between people actually pulled" rule (ruling 3). Invented demo data and a
fake clock only -- no network, garminconnect itself is never imported here, never a real figure.
"""
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

from tests._db import open_conn

from body import cuenta, db, garmin_adapter, garmin_cuenta, pull

TOKEN_KEY_HEX = "ab" * 32
_HOSTED_ENV = {cuenta.ISSUER_ENV: "https://fake-cuenta.test", cuenta.PUBLIC_URL_ENV: "http://127.0.0.1:8770",
               cuenta.CLIENT_SECRET_ENV: "s3cr3t-test-only", garmin_cuenta.KEY_ENV: TOKEN_KEY_HEX}

TZ = ZoneInfo("America/Bogota")  # UTC-5 year round, same convention test_pull_turno.py uses
DIA = (2026, 12, 10)
INICIO = pull.dtime(4, 0)  # fixed inicio_dia for every test here -- only the clock moves


def _reloj_fijo(ahora_utc: datetime):
    """The same drop-in for `body.pull.datetime` test_pull_turno.py uses -- `.now()` always
    answers `ahora_utc` (or its own `.astimezone` for a given tz)."""
    class _Reloj(datetime):
        @classmethod
        def now(cls, tz=None):
            return ahora_utc if tz is None else ahora_utc.astimezone(tz)
    return _Reloj


def _local_utc(hora: int, minuto: int) -> datetime:
    return datetime(*DIA, hora, minuto, tzinfo=TZ).astimezone(timezone.utc)


def _fetch_sin_sueno(day, token_str=None):
    return garmin_adapter.DayData(day=day, raw={"resumen": {}}, metrics={"resting_hr": 55.0}), token_str


def _marcar_noche_llegada(conn, person_id: int, dia_local: str) -> None:
    conn.execute(
        "INSERT INTO sleep_session (person_id, day, start_local, end_local) VALUES (?, ?, NULL, ?)",
        (person_id, dia_local, f"{dia_local}T23:30:00"),
    )
    conn.commit()


class _CadenciaHoyTestCase(unittest.TestCase):
    """Hosted, person 1 connected, `inicio_dia` fixed to 04:00 -- same fixture shape
    tests/test_sync_vivo_timer.py and tests/test_pull_turno.py already use."""

    def setUp(self):
        self.conn = open_conn(self, Path(tempfile.mkdtemp(dir=TMP)) / "cadencia_hoy.db")
        db.init(self.conn)
        env_patcher = mock.patch.dict(os.environ, _HOSTED_ENV)
        env_patcher.start(); self.addCleanup(env_patcher.stop)
        reloj_patcher = mock.patch(
            "body.pull.garmin_adapter.fetch_device_last_sync", side_effect=lambda token_str=None: (None, token_str))
        reloj_patcher.start(); self.addCleanup(reloj_patcher.stop)
        sleep_patcher = mock.patch("body.pull.time.sleep")
        self.m_sleep = sleep_patcher.start(); self.addCleanup(sleep_patcher.stop)
        inicio_patcher = mock.patch("body.pull.inicio_dia", return_value=INICIO)
        inicio_patcher.start(); self.addCleanup(inicio_patcher.stop)
        garmin_cuenta.guardar(self.conn, 1, "tok-demo")
        self.conn.commit()

    def _correr(self, ahora_utc: datetime, *, fetch=_fetch_sin_sueno, detalle=None):
        with mock.patch("body.pull.datetime", _reloj_fijo(ahora_utc)), \
             mock.patch("body.pull.garmin_adapter.fetch_day", side_effect=fetch) as m:
            resultado = pull.pull_hoy_todos(self.conn, detalle=detalle)
        return resultado, m


# ---- the dense phase: 3-minute floor in the first 90 min of inicio_dia, night missing ------------

class DensoWindowTest(_CadenciaHoyTestCase):
    def test_three_minutes_since_last_attempt_pulls(self):
        ahora = _local_utc(4, 13)  # 13 min after inicio (04:00): inside the 90-min dense window
        garmin_cuenta.registrar_intento(self.conn, 1, ahora - timedelta(minutes=3), ok=True)
        detalle: dict = {}
        (ok, espera, fuera, fallidas, vacios, noche, _), m = self._correr(ahora, detalle=detalle)
        self.assertEqual((ok, espera, noche), (1, 0, 1))
        self.assertEqual(detalle["densos"], 1)
        m.assert_called_once()

    def test_two_minutes_since_last_attempt_waits(self):
        ahora = _local_utc(4, 12)
        garmin_cuenta.registrar_intento(self.conn, 1, ahora - timedelta(minutes=2), ok=True)
        (ok, espera, fuera, fallidas, vacios, noche, _), m = self._correr(ahora)
        self.assertEqual((ok, espera, noche), (0, 1, 0))
        m.assert_not_called()


# ---- the urgent phase: 10-minute floor from 90 min to 3h after inicio_dia, night missing ----------

class UrgenteWindowTest(_CadenciaHoyTestCase):
    def test_ten_minutes_since_last_attempt_pulls(self):
        ahora = _local_utc(5, 45)  # 105 min after inicio (04:00): past the 90-min dense window
        garmin_cuenta.registrar_intento(self.conn, 1, ahora - timedelta(minutes=10), ok=True)
        detalle: dict = {}
        (ok, espera, fuera, fallidas, vacios, noche, _), m = self._correr(ahora, detalle=detalle)
        self.assertEqual((ok, espera, noche), (1, 0, 1))
        self.assertEqual(detalle["densos"], 0)
        m.assert_called_once()

    def test_nine_minutes_since_last_attempt_waits(self):
        ahora = _local_utc(5, 45)
        garmin_cuenta.registrar_intento(self.conn, 1, ahora - timedelta(minutes=9), ok=True)
        (ok, espera, fuera, fallidas, vacios, noche, _), m = self._correr(ahora)
        self.assertEqual((ok, espera, noche), (0, 1, 0))
        m.assert_not_called()


# ---- past both windows, or the night already landed: the plain 30-minute floor -------------------

class EstableWindowTest(_CadenciaHoyTestCase):
    def test_past_three_hours_with_the_night_still_missing_needs_thirty_minutes(self):
        ahora = _local_utc(7, 5)  # inicio (04:00) + 3h05: past the urgent window too
        garmin_cuenta.registrar_intento(self.conn, 1, ahora - timedelta(minutes=10), ok=True)
        (ok, espera, fuera, fallidas, vacios, noche, _), m = self._correr(ahora)
        self.assertEqual((ok, espera, noche), (0, 1, 0))
        m.assert_not_called()

    def test_past_three_hours_with_thirty_minutes_elapsed_pulls_without_the_exception(self):
        ahora = _local_utc(7, 5)
        garmin_cuenta.registrar_intento(self.conn, 1, ahora - timedelta(minutes=30), ok=True)
        (ok, espera, fuera, fallidas, vacios, noche, _), m = self._correr(ahora)
        self.assertEqual((ok, espera, noche), (1, 0, 0))
        m.assert_called_once()

    def test_night_already_landed_five_minutes_in_still_needs_thirty_minutes(self):
        """Ruling 2's own 'whichever comes first': the night landing ends the dense/urgent
        exception AT ONCE, even five minutes after inicio_dia, well inside the dense window's own
        clock range."""
        ahora = _local_utc(4, 5)
        dia_local = ahora.astimezone(TZ).date().isoformat()
        _marcar_noche_llegada(self.conn, 1, dia_local)
        garmin_cuenta.registrar_intento(self.conn, 1, ahora - timedelta(minutes=10), ok=True)
        (ok, espera, fuera, fallidas, vacios, noche, _), m = self._correr(ahora)
        self.assertEqual((ok, espera, noche), (0, 1, 0))
        m.assert_not_called()

    def test_night_already_landed_with_thirty_minutes_elapsed_pulls(self):
        ahora = _local_utc(4, 35)
        dia_local = ahora.astimezone(TZ).date().isoformat()
        _marcar_noche_llegada(self.conn, 1, dia_local)
        garmin_cuenta.registrar_intento(self.conn, 1, ahora - timedelta(minutes=30), ok=True)
        detalle: dict = {}
        (ok, espera, fuera, fallidas, vacios, noche, _), m = self._correr(ahora, detalle=detalle)
        self.assertEqual((ok, espera, noche), (1, 0, 0))
        self.assertEqual(detalle["densos"], 0)
        m.assert_called_once()


# ---- quiet hours and a recorded backoff still skip, even inside the dense/urgent windows ---------

class SafetyChecksStillApplyTest(_CadenciaHoyTestCase):
    def test_quiet_hours_skip_even_inside_the_dense_window(self):
        ahora = _local_utc(23, 30)  # inside QUIETA_DESDE_HORA, whatever inicio_dia says
        (ok, espera, fuera, fallidas, vacios, noche, _), m = self._correr(ahora)
        self.assertEqual((ok, fuera, noche), (0, 1, 0))
        m.assert_not_called()

    def test_a_recorded_429_backoff_skips_even_inside_the_dense_window(self):
        ahora = _local_utc(4, 13)
        garmin_cuenta.registrar_intento(self.conn, 1, ahora - timedelta(hours=1), ok=False, estado_http=429)
        (ok, espera, fuera, fallidas, vacios, noche, _), m = self._correr(ahora)
        self.assertEqual((ok, espera, noche), (0, 1, 0))
        m.assert_not_called()


# ---- ruling 3: PAUSE_S only between people this tick actually pulled -----------------------------

class PauseOnlyBetweenActualPullsTest(_CadenciaHoyTestCase):
    def test_three_people_one_skipped_sleeps_exactly_once(self):
        """Person 2 is skipped (fuera de horario, its own fixed `_en_horas_quietas` override);
        persons 1 and 3 are both pulled -- exactly one PAUSE_S sleep, between the two actual
        pulls, never because of the skip."""
        self.conn.execute(
            "INSERT INTO person (id, display_name, timezone) VALUES (2, 'Dos', 'America/Bogota')")
        self.conn.execute(
            "INSERT INTO person (id, display_name, timezone) VALUES (3, 'Tres', 'America/Bogota')")
        garmin_cuenta.guardar(self.conn, 2, "tok-demo-2")
        garmin_cuenta.guardar(self.conn, 3, "tok-demo-3")
        self.conn.commit()
        respuestas = iter([False, True, False])  # person 1 pulled, 2 fuera de horario, 3 pulled
        with mock.patch("body.pull._en_horas_quietas", side_effect=lambda *a, **k: next(respuestas)), \
             mock.patch("body.pull.garmin_adapter.fetch_day", side_effect=_fetch_sin_sueno):
            ok, espera, fuera, fallidas, vacios, noche, _ = pull.pull_hoy_todos(self.conn)
        self.assertEqual((ok, fuera), (2, 1))
        self.m_sleep.assert_called_once_with(pull.PAUSE_S)


if __name__ == "__main__":
    unittest.main()
