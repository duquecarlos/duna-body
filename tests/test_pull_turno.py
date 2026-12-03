"""BODY-PULL-TURNO-1: Carlos, relayed verbatim by the Personal desk 2 Dec ~07:00: "For Morning
shift it should start earlier than in Afternoon days, or is it always the same?" -- his own night
was still missing at 05:15 on a morning-shift day because the --hoy sweep's quiet window ended at
a fixed 06:00 for everyone. Covers `pull.inicio_dia` (ruling 1: the person's own wake-based start,
never the fixed 06:00 alone) and the --hoy sweep's widened cadence (ruling 2: 30 minutes normally,
10 minutes while today's night is still missing, within 3 hours of `inicio_dia`). Invented demo
data and a fake clock only -- no network, garminconnect itself is never imported here.
"""
import os
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

from tests._db import open_conn

from body import cuenta, db, garmin_adapter, garmin_cuenta, pull

TOKEN_KEY_HEX = "99" * 32
_HOSTED_ENV = {cuenta.ISSUER_ENV: "https://fake-cuenta.test", cuenta.PUBLIC_URL_ENV: "http://127.0.0.1:8770",
               cuenta.CLIENT_SECRET_ENV: "s3cr3t-test-only", garmin_cuenta.KEY_ENV: TOKEN_KEY_HEX}

TZ = ZoneInfo("America/Bogota")  # UTC-5 year round, same convention test_turno_fc.py uses


def _reloj_fijo(ahora_utc: datetime):
    """A `datetime` subclass whose `.now()` always answers `ahora_utc` (or its own `.astimezone`
    for a given tz) -- a drop-in for `body.pull.datetime` so a test can fix "now" without faking
    the whole clock module. Every other `datetime` behaviour (fromisoformat, arithmetic,
    construction) is inherited, unchanged."""
    class _Reloj(datetime):
        @classmethod
        def now(cls, tz=None):
            return ahora_utc if tz is None else ahora_utc.astimezone(tz)
    return _Reloj


def _local_utc(hora: int, minuto: int, dia=(2026, 12, 2)) -> datetime:
    return datetime(*dia, hora, minuto, tzinfo=TZ).astimezone(timezone.utc)


def _shift(conn, person_id: int, day: str, kind: str, start_local: str | None = None) -> None:
    conn.execute(
        "INSERT INTO shift (person_id, day, kind, start_local, source) VALUES (?, ?, ?, ?, 'manual')",
        (person_id, day, kind, start_local),
    )


def _sleep(conn, person_id: int, day: str, end_local: str) -> None:
    conn.execute(
        "INSERT INTO sleep_session (person_id, day, start_local, end_local) VALUES (?, ?, NULL, ?)",
        (person_id, day, end_local),
    )


def _mkconn(case: unittest.TestCase, name: str):
    conn = open_conn(case, Path(tempfile.mkdtemp(dir=TMP)) / name)
    db.init(conn)
    return conn


# ---- ruling 1: inicio_dia ---------------------------------------------------------------------

class InicioDiaTest(unittest.TestCase):
    def setUp(self):
        self.conn = _mkconn(self, "inicio_dia.db")

    def test_no_shift_and_no_sleep_history_is_the_fixed_0600(self):
        self.assertEqual(pull.inicio_dia(self.conn, 1, "2026-12-02"), pull.dtime(6, 0))

    def test_shift_with_no_history_starts_90_minutes_before_its_own_start(self):
        _shift(self.conn, 1, "2026-12-02", "morning", "2026-12-02T05:30:00")
        self.conn.commit()
        self.assertEqual(pull.inicio_dia(self.conn, 1, "2026-12-02"), pull.dtime(4, 0))

    def test_three_or_more_same_kind_days_use_their_own_median_wake(self):
        """Ruling 4's own case: a person waking at 04:10 on 3+ morning-shift days -- the next
        morning-shift day starts 15 minutes ahead of that same 04:10 (BODY-PULL-TURNO-2 ruling 2),
        not the fixed 06:00. Today's own shift has no start_local, so there is no shift ceiling
        (BODY-PULL-TURNO-2 ruling 1) to compare against."""
        for day in ("2026-11-11", "2026-11-18", "2026-11-25"):
            _shift(self.conn, 1, day, "morning")
            _sleep(self.conn, 1, day, f"{day}T04:10:00")
        _shift(self.conn, 1, "2026-12-02", "morning")
        self.conn.commit()
        self.assertEqual(pull.inicio_dia(self.conn, 1, "2026-12-02"), pull.dtime(3, 55))

    def test_fewer_than_three_same_kind_days_falls_through_to_the_shift_start(self):
        for day in ("2026-11-18", "2026-11-25"):
            _shift(self.conn, 1, day, "morning")
            _sleep(self.conn, 1, day, f"{day}T04:10:00")
        _shift(self.conn, 1, "2026-12-02", "morning", "2026-12-02T05:00:00")
        self.conn.commit()
        self.assertEqual(pull.inicio_dia(self.conn, 1, "2026-12-02"), pull.dtime(3, 30))

    def test_an_afternoon_day_with_a_later_median_wake_still_clamps_to_0600(self):
        for day in ("2026-11-11", "2026-11-18", "2026-11-25"):
            _shift(self.conn, 1, day, "afternoon")
            _sleep(self.conn, 1, day, f"{day}T07:30:00")
        _shift(self.conn, 1, "2026-12-02", "afternoon")
        self.conn.commit()
        self.assertEqual(pull.inicio_dia(self.conn, 1, "2026-12-02"), pull.dtime(6, 0))

    def test_a_very_early_median_wake_clamps_to_0300(self):
        for day in ("2026-11-11", "2026-11-18", "2026-11-25"):
            _shift(self.conn, 1, day, "morning")
            _sleep(self.conn, 1, day, f"{day}T02:00:00")
        _shift(self.conn, 1, "2026-12-02", "morning")
        self.conn.commit()
        self.assertEqual(pull.inicio_dia(self.conn, 1, "2026-12-02"), pull.dtime(3, 0))

    def test_no_shift_today_falls_to_the_plain_wake_history(self):
        """BODY-PULL-TURNO-2 ruling 2: the plain median wake (rule c) is also moved 15 minutes
        earlier -- 05:00 becomes 04:45."""
        for i in range(5):
            day = (datetime(2026, 11, 20) + timedelta(i)).date().isoformat()
            _sleep(self.conn, 1, day, f"{day}T05:00:00")
        self.conn.commit()
        self.assertEqual(pull.inicio_dia(self.conn, 1, "2026-12-02"), pull.dtime(4, 45))

    def test_no_shift_plain_median_0510_leads_by_15_minutes(self):
        for i in range(5):
            day = (datetime(2026, 11, 20) + timedelta(i)).date().isoformat()
            _sleep(self.conn, 1, day, f"{day}T05:10:00")
        self.conn.commit()
        self.assertEqual(pull.inicio_dia(self.conn, 1, "2026-12-02"), pull.dtime(4, 55))

    def test_fewer_than_five_plain_wakes_and_no_shift_is_the_fixed_0600(self):
        for i in range(4):
            day = (datetime(2026, 11, 20) + timedelta(i)).date().isoformat()
            _sleep(self.conn, 1, day, f"{day}T05:00:00")
        self.conn.commit()
        self.assertEqual(pull.inicio_dia(self.conn, 1, "2026-12-02"), pull.dtime(6, 0))

    def test_shift_ceiling_yields_to_an_earlier_median_wake(self):
        """BODY-PULL-TURNO-2 ruling 1: a 06:00 shift day whose same-kind median wake is 04:40 --
        the median (moved 15 min earlier to 04:25, ruling 2) is earlier than the shift ceiling
        (06:00 - 90min = 04:30), so the median wins and the result is never later than 04:30."""
        for day in ("2026-11-11", "2026-11-18", "2026-11-25"):
            _shift(self.conn, 1, day, "morning")
            _sleep(self.conn, 1, day, f"{day}T04:40:00")
        _shift(self.conn, 1, "2026-12-02", "morning", "2026-12-02T06:00:00")
        self.conn.commit()
        self.assertEqual(pull.inicio_dia(self.conn, 1, "2026-12-02"), pull.dtime(4, 25))

    def test_shift_ceiling_wins_over_a_later_median_wake(self):
        """Same 06:00 shift, but a same-kind median wake of 05:20 (moved to 05:05) is LATER than
        the shift ceiling (04:30) -- the ceiling wins."""
        for day in ("2026-11-11", "2026-11-18", "2026-11-25"):
            _shift(self.conn, 1, day, "morning")
            _sleep(self.conn, 1, day, f"{day}T05:20:00")
        _shift(self.conn, 1, "2026-12-02", "morning", "2026-12-02T06:00:00")
        self.conn.commit()
        self.assertEqual(pull.inicio_dia(self.conn, 1, "2026-12-02"), pull.dtime(4, 30))

    def test_a_late_shift_with_an_early_median_wake_still_clamps_to_0600(self):
        """A 14:00 shift day whose same-kind median wake is 06:30 (moved to 06:15) -- the shift
        ceiling (14:00 - 90min = 12:30) never bites, and the clamp caps the result at 06:00."""
        for day in ("2026-11-11", "2026-11-18", "2026-11-25"):
            _shift(self.conn, 1, day, "afternoon")
            _sleep(self.conn, 1, day, f"{day}T06:30:00")
        _shift(self.conn, 1, "2026-12-02", "afternoon", "2026-12-02T14:00:00")
        self.conn.commit()
        self.assertEqual(pull.inicio_dia(self.conn, 1, "2026-12-02"), pull.dtime(6, 0))

    def test_a_night_shift_with_a_late_median_wake_clamps_to_0600(self):
        """A 22:00 shift day whose same-kind median wake is 07:30 (moved to 07:15) -- the shift
        ceiling (22:00 - 90min = 20:30) never bites either; the wake rule and then the clamp
        decide, landing at 06:00."""
        for day in ("2026-11-11", "2026-11-18", "2026-11-25"):
            _shift(self.conn, 1, day, "night")
            _sleep(self.conn, 1, day, f"{day}T07:30:00")
        _shift(self.conn, 1, "2026-12-02", "night", "2026-12-02T22:00:00")
        self.conn.commit()
        self.assertEqual(pull.inicio_dia(self.conn, 1, "2026-12-02"), pull.dtime(6, 0))

    def test_history_outside_the_8_week_window_is_not_counted(self):
        vieja = date.fromisoformat("2026-12-02") - timedelta(days=pull.INICIO_DIA_VENTANA_TURNO_DIAS + 7)
        for i in range(3):
            day = (vieja - timedelta(i)).isoformat()
            _shift(self.conn, 1, day, "morning")
            _sleep(self.conn, 1, day, f"{day}T04:10:00")
        _shift(self.conn, 1, "2026-12-02", "morning", "2026-12-02T05:30:00")
        self.conn.commit()
        self.assertEqual(pull.inicio_dia(self.conn, 1, "2026-12-02"), pull.dtime(4, 0))


# ---- ruling 2: the --hoy sweep's own cadence --------------------------------------------------

class _CadenciaTestCase(unittest.TestCase):
    """Hosted, person 1 connected -- the watch's own last-sync read stubbed to a no-op, time.sleep
    stubbed, same shape as tests/test_sync_vivo_timer.py's own fixture."""

    def setUp(self):
        self.conn = _mkconn(self, "cadencia.db")
        env_patcher = mock.patch.dict(os.environ, _HOSTED_ENV)
        env_patcher.start(); self.addCleanup(env_patcher.stop)
        reloj_patcher = mock.patch(
            "body.pull.garmin_adapter.fetch_device_last_sync", side_effect=lambda token_str=None: (None, token_str))
        reloj_patcher.start(); self.addCleanup(reloj_patcher.stop)
        sleep_patcher = mock.patch("body.pull.time.sleep")
        sleep_patcher.start(); self.addCleanup(sleep_patcher.stop)
        garmin_cuenta.guardar(self.conn, 1, "tok-demo")
        self.conn.commit()


def _fetch_sin_sueno(day, token_str=None):
    return garmin_adapter.DayData(day=day, raw={"resumen": {}}, metrics={"resting_hr": 55.0}), token_str


class CadenciaUrgenteTest(_CadenciaTestCase):
    def test_pulls_every_ten_minutes_while_night_missing_then_resumes_normal_spacing(self):
        llego = {"val": False}

        def _fetch(day, token_str=None):
            sleep_end = "2026-12-02T04:00:00" if llego["val"] else None
            return garmin_adapter.DayData(day=day, raw={"resumen": {}}, metrics={"resting_hr": 55.0},
                                           sleep_end=sleep_end), token_str

        with mock.patch("body.pull.inicio_dia", return_value=pull.dtime(4, 0)), \
             mock.patch("body.pull.garmin_adapter.fetch_day", side_effect=_fetch):
            with mock.patch("body.pull.datetime", _reloj_fijo(_local_utc(4, 20))):
                ok, espera, fuera, fallidas, vacios, noche, _ = pull.pull_hoy_todos(self.conn)
            self.assertEqual((ok, espera, noche), (1, 0, 0))  # first attempt ever: plain cadence

            with mock.patch("body.pull.datetime", _reloj_fijo(_local_utc(4, 30))):
                ok, espera, fuera, fallidas, vacios, noche, _ = pull.pull_hoy_todos(self.conn)
            self.assertEqual((ok, espera, noche), (1, 0, 1))  # 10 min later, night still missing

            llego["val"] = True  # this fetch is the one that finally brings the night in
            with mock.patch("body.pull.datetime", _reloj_fijo(_local_utc(4, 40))):
                ok, espera, fuera, fallidas, vacios, noche, _ = pull.pull_hoy_todos(self.conn)
            self.assertEqual((ok, espera, noche), (1, 0, 1))

            with mock.patch("body.pull.datetime", _reloj_fijo(_local_utc(4, 50))):
                ok, espera, fuera, fallidas, vacios, noche, _ = pull.pull_hoy_todos(self.conn)
            self.assertEqual((ok, espera, noche), (0, 1, 0))  # night stored now: back to 30 min

            with mock.patch("body.pull.datetime", _reloj_fijo(_local_utc(5, 10))):
                ok, espera, fuera, fallidas, vacios, noche, _ = pull.pull_hoy_todos(self.conn)
            self.assertEqual((ok, espera, noche), (1, 0, 0))  # 30 min since 04:40: normal cadence

    def test_the_ten_minute_rule_stops_after_the_window_even_if_the_night_never_arrives(self):
        with mock.patch("body.pull.inicio_dia", return_value=pull.dtime(4, 0)), \
             mock.patch("body.pull.garmin_adapter.fetch_day", side_effect=_fetch_sin_sueno):
            with mock.patch("body.pull.datetime", _reloj_fijo(_local_utc(6, 50))):
                pull.pull_hoy_todos(self.conn)  # first attempt ever, sets ultimo_intento_en
            with mock.patch("body.pull.datetime", _reloj_fijo(_local_utc(7, 0))):  # inicio + 3h
                ok, espera, fuera, fallidas, vacios, noche, _ = pull.pull_hoy_todos(self.conn)
        self.assertEqual((ok, espera, noche), (0, 1, 0))  # 10 min elapsed, window closed: waits

    def test_a_429_backoff_blocks_the_ten_minute_rule(self):
        ahora = _local_utc(4, 20)
        garmin_cuenta.registrar_intento(self.conn, 1, ahora - timedelta(minutes=5), ok=False, estado_http=429)
        with mock.patch("body.pull.inicio_dia", return_value=pull.dtime(4, 0)), \
             mock.patch("body.pull.datetime", _reloj_fijo(ahora)), \
             mock.patch("body.pull.garmin_adapter.fetch_day") as m:
            ok, espera, fuera, fallidas, vacios, noche, _ = pull.pull_hoy_todos(self.conn)
        self.assertEqual((ok, espera, noche), (0, 1, 0))
        m.assert_not_called()


if __name__ == "__main__":
    unittest.main()
