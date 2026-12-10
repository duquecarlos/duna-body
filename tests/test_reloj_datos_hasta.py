"""ORCH-CARLOS-DELEGATES-TIER-1-1. The desk, 6 Dec at about 12:00, checking 3d2cba8 live: every
minute window after the morning came back empty and flagged `dias_parciales`, and leer_estado_reloj
said only "Syncing with Garmin..." while a pull ran, so nobody could tell a watch that had not
uploaded from a fetch that does not work. Its idea: say up to when the watch data goes.

Rulings exercised here: 1 (texto_estado_vivo never hides the last watch sync while syncing), 2
(leer_estado_reloj's own reloj_sincronizo_en field), 3 ("data up to" -- datos_hasta, shared by
leer_serie paso='minuto', leer_intradia and leer_noche), 4 (a newer watch upload skips the 30-minute
wait inside actualizar_intradia_si_corresponde), 5 (the fourth sin_datos reason, reloj_sin_
sincronizar). Invented demo data only, no real health figures, no network -- the Garmin adapter is
faked throughout; every date used is far enough in the past that pull.actualizar_intradia_si_
corresponde's own today-or-yesterday guard refuses to attempt anything for it, except in the
dedicated ruling-4 class below, which patches `pull.fechas.hoy_local` and `pull.traer_intradia`
directly instead.
"""
import json
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

from tests._db import open_conn

from body import db, garmin_adapter, garmin_cuenta, pull
from body.agente import herramientas
from body.i18n import T

TOKEN_KEY_HEX = "11" * 32
ZONA_OFFSET_H = 5  # America/Bogota is UTC-5 year round
DIA = "2026-10-05"  # far enough in the past: never today/yesterday for real, no refresh fires


def _conn(case: unittest.TestCase):
    c = open_conn(case, Path(tempfile.mkdtemp(dir=TMP)) / "a.db")
    db.init(c)
    return c


def _ms(local_iso: str) -> int:
    local = datetime.fromisoformat(local_iso)
    utc = local + timedelta(hours=ZONA_OFFSET_H)
    return int(utc.replace(tzinfo=timezone.utc).timestamp() * 1000)


def _guardar_fc_parcial(conn, person_id: int, day: str, muestras: list,
                         fetched_at: str = "2026-01-01T00:00:00+00:00") -> None:
    """A day fetched too early to count as complete (db.intradia_almacenado) -- unlike
    db.guardar_intradia's own `now`, which a day this far in the past would always read as
    complete."""
    payload = {"heartRateValues": [[_ms(ts), v] for ts, v in muestras]}
    conn.execute(
        "INSERT OR REPLACE INTO raw_payload (person_id, day, kind, source, fetched_at, payload) "
        "VALUES (?, ?, 'intradia_fc', ?, ?, ?)",
        (person_id, day, garmin_adapter.SOURCE, fetched_at, json.dumps(payload)),
    )


def _guardar_estres_parcial(conn, person_id: int, day: str, muestras: list,
                             fetched_at: str = "2026-01-01T00:00:00+00:00") -> None:
    payload = {"stressValuesArray": [[_ms(ts), v] for ts, v in muestras]}
    conn.execute(
        "INSERT OR REPLACE INTO raw_payload (person_id, day, kind, source, fetched_at, payload) "
        "VALUES (?, ?, 'intradia_estres', ?, ?, ?)",
        (person_id, day, garmin_adapter.SOURCE, fetched_at, json.dumps(payload)),
    )


def _guardar_sueno(conn, person_id: int, day: str, hr: list = ()) -> None:
    payload = {"sleepHeartRate": [{"startGMT": _ms(ts), "value": v} for ts, v in hr], "sleepMovement": []}
    conn.execute(
        "INSERT OR REPLACE INTO raw_payload (person_id, day, kind, source, fetched_at, payload) "
        "VALUES (?, ?, 'sleep', ?, ?, ?)",
        (person_id, day, garmin_adapter.SOURCE, "2026-01-01T00:00:00+00:00", json.dumps(payload)),
    )


def _sesion(conn, person_id: int, day: str, start_local: str, end_local: str) -> None:
    conn.execute(
        "INSERT INTO sleep_session (person_id, day, start_local, end_local) VALUES (?, ?, ?, ?)",
        (person_id, day, start_local, end_local),
    )


# ---- ruling 1: the syncing sentence names the watch's own last sync too --------------------------

class TextoEstadoVivoSincronizandoDesdeTest(unittest.TestCase):
    """The SAME day-aware `hora` the third state (`reloj_vivo.ultimo_sync`) already builds, shared
    by the new `reloj_vivo.sincronizando_desde` -- unknown keeps today's plain sentence."""

    def setUp(self):
        self.conn = _conn(self)
        patcher = mock.patch.dict("os.environ", {garmin_cuenta.KEY_ENV: TOKEN_KEY_HEX})
        patcher.start()
        self.addCleanup(patcher.stop)
        garmin_cuenta.guardar(self.conn, 1, "tok-demo")
        pull._PULL_EN_CURSO.add(1)
        self.addCleanup(pull._PULL_EN_CURSO.discard, 1)

    def test_known_time_today_es(self):
        tz = ZoneInfo("America/Bogota")
        cuando = datetime(2026, 11, 10, 13, 30, tzinfo=timezone.utc)  # 08:30 Bogota
        garmin_cuenta.registrar_reloj_sincronizo(self.conn, 1, cuando)
        hoy = cuando.astimezone(tz).date()
        self.assertEqual(
            pull.texto_estado_vivo(T("es"), self.conn, 1, tz, hoy),
            "Sincronizando con Garmin… Tu reloj sincronizó por última vez a las 08:30.")

    def test_known_time_today_en(self):
        tz = ZoneInfo("America/Bogota")
        cuando = datetime(2026, 11, 10, 13, 30, tzinfo=timezone.utc)
        garmin_cuenta.registrar_reloj_sincronizo(self.conn, 1, cuando)
        hoy = cuando.astimezone(tz).date()
        self.assertEqual(
            pull.texto_estado_vivo(T("en"), self.conn, 1, tz, hoy),
            "Syncing with Garmin… Your watch last synced at 08:30.")

    def test_known_time_an_earlier_day_names_the_day_es(self):
        tz = ZoneInfo("America/Bogota")
        cuando = datetime(2026, 11, 8, 13, 30, tzinfo=timezone.utc)
        garmin_cuenta.registrar_reloj_sincronizo(self.conn, 1, cuando)
        hoy = cuando.astimezone(tz).date() + timedelta(days=2)
        self.assertEqual(
            pull.texto_estado_vivo(T("es"), self.conn, 1, tz, hoy),
            "Sincronizando con Garmin… Tu reloj sincronizó por última vez el 8 nov a las 08:30.")

    def test_known_time_an_earlier_day_names_the_day_en(self):
        tz = ZoneInfo("America/Bogota")
        cuando = datetime(2026, 11, 8, 13, 30, tzinfo=timezone.utc)
        garmin_cuenta.registrar_reloj_sincronizo(self.conn, 1, cuando)
        hoy = cuando.astimezone(tz).date() + timedelta(days=2)
        self.assertEqual(
            pull.texto_estado_vivo(T("en"), self.conn, 1, tz, hoy),
            "Syncing with Garmin… Your watch last synced on 8 Nov at 08:30.")

    def test_unknown_time_keeps_the_plain_sentence_es(self):
        tz = ZoneInfo("America/Bogota")
        self.assertEqual(pull.texto_estado_vivo(T("es"), self.conn, 1, tz, date(2026, 11, 10)),
                          "Sincronizando con Garmin…")

    def test_unknown_time_keeps_the_plain_sentence_en(self):
        tz = ZoneInfo("America/Bogota")
        self.assertEqual(pull.texto_estado_vivo(T("en"), self.conn, 1, tz, date(2026, 11, 10)),
                          "Syncing with Garmin…")


# ---- ruling 2: leer_estado_reloj's own reloj_sincronizo_en field ----------------------------------

class LeerEstadoRelojSincronizoEnTest(unittest.TestCase):
    def setUp(self):
        self.conn = _conn(self)
        patcher = mock.patch.dict("os.environ", {garmin_cuenta.KEY_ENV: TOKEN_KEY_HEX})
        patcher.start()
        self.addCleanup(patcher.stop)
        garmin_cuenta.guardar(self.conn, 1, "tok-demo")

    def test_known_time_in_the_persons_own_zone(self):
        self.conn.execute("UPDATE person SET timezone = ? WHERE id = ?", ("America/Los_Angeles", 1))
        cuando = datetime(2026, 11, 10, 13, 30, tzinfo=timezone.utc)  # 05:30 Los Angeles (PST, UTC-8)
        garmin_cuenta.registrar_reloj_sincronizo(self.conn, 1, cuando)
        out = herramientas.ejecutar(self.conn, 1, "leer_estado_reloj", {}, "ninguno")
        self.assertEqual(out["reloj_sincronizo_en"], "2026-11-10T05:30")

    def test_unknown_time_is_none(self):
        out = herramientas.ejecutar(self.conn, 1, "leer_estado_reloj", {}, "ninguno")
        self.assertIsNone(out["reloj_sincronizo_en"])


# ---- ruling 3: "data up to" -- the shared helper and its three callers ----------------------------

class DatosHastaHelperTest(unittest.TestCase):
    def test_the_later_of_fc_and_estres_wins(self):
        conn = _conn(self)
        fc = [(f"{DIA}T06:00:00", 60.0)]
        estres = [(f"{DIA}T07:00:00", 20.0)]
        self.assertEqual(herramientas._datos_hasta(conn, 1, DIA, "America/Bogota", series=(fc, estres)),
                          f"{DIA}T07:00:00")

    def test_empty_series_given_is_none(self):
        conn = _conn(self)
        self.assertIsNone(herramientas._datos_hasta(conn, 1, DIA, "America/Bogota", series=([], [])))

    def test_with_no_series_given_it_fetches_both_kinds_in_one_statement(self):
        conn = _conn(self)
        _guardar_fc_parcial(conn, 1, DIA, [(f"{DIA}T06:00:00", 60)])
        _guardar_estres_parcial(conn, 1, DIA, [(f"{DIA}T06:05:00", 20)])
        conn.commit()
        statements = []
        conn.set_trace_callback(lambda sql: statements.append(sql))
        try:
            resultado = herramientas._datos_hasta(conn, 1, DIA, "America/Bogota")
        finally:
            conn.set_trace_callback(None)
        self.assertEqual(resultado, f"{DIA}T06:05")
        self.assertEqual(sum(1 for s in statements if "raw_payload" in s), 1)

    def test_a_day_never_stored_is_none(self):
        conn = _conn(self)
        self.assertIsNone(herramientas._datos_hasta(conn, 1, DIA, "America/Bogota"))


class DatosHastaWiringTest(unittest.TestCase):
    """leer_serie paso='minuto', leer_intradia and leer_noche each add `datos_hasta` for a day not
    yet stored complete, never for one that is, and never move it off a sleep-array minute that
    happens to fall later than the last real heart-rate/stress minute."""

    def test_leer_intradia_partial_day_names_the_last_real_minute(self):
        conn = _conn(self)
        _guardar_fc_parcial(conn, 1, DIA, [(f"{DIA}T06:00:00", 60), (f"{DIA}T06:10:00", 61)])
        conn.commit()
        out = herramientas.ejecutar(
            conn, 1, "leer_intradia", {"fecha": DIA, "desde": "06:00", "hasta": "06:05"}, "completo")
        self.assertEqual(out["datos_hasta"], {DIA: f"{DIA}T06:10"})

    def test_leer_intradia_a_sleep_minute_later_than_fc_never_moves_it(self):
        conn = _conn(self)
        _guardar_fc_parcial(conn, 1, DIA, [(f"{DIA}T06:00:00", 60)])
        _sesion(conn, 1, DIA, f"{DIA}T05:00:00", f"{DIA}T07:00:00")
        _guardar_sueno(conn, 1, DIA, hr=[(f"{DIA}T06:30:00", 55)])  # later than the fc minute
        conn.commit()
        out = herramientas.ejecutar(
            conn, 1, "leer_intradia", {"fecha": DIA, "desde": "05:55", "hasta": "06:05"}, "completo")
        self.assertEqual(out["datos_hasta"], {DIA: f"{DIA}T06:00"})

    def test_leer_intradia_only_an_empty_marker_is_none(self):
        conn = _conn(self)
        _guardar_fc_parcial(conn, 1, DIA, [])
        conn.commit()
        out = herramientas.ejecutar(
            conn, 1, "leer_intradia", {"fecha": DIA, "desde": "06:00", "hasta": "06:30"}, "completo")
        self.assertEqual(out["datos_hasta"], {DIA: None})

    def test_leer_intradia_a_complete_day_carries_no_datos_hasta(self):
        conn = _conn(self)
        db.guardar_intradia(conn, 1, DIA, "intradia_fc", {"heartRateValues": [[_ms(f"{DIA}T06:00:00"), 60]]})
        conn.commit()
        out = herramientas.ejecutar(
            conn, 1, "leer_intradia", {"fecha": DIA, "desde": "06:00", "hasta": "06:05"}, "completo")
        self.assertNotIn("datos_hasta", out)

    def test_leer_noche_names_the_last_minute_per_partial_day(self):
        conn = _conn(self)
        prev = "2026-10-04"
        _sesion(conn, 1, DIA, f"{prev}T23:00:00", f"{DIA}T06:00:00")
        _guardar_fc_parcial(conn, 1, prev, [(f"{prev}T22:30:00", 62)])
        _guardar_fc_parcial(conn, 1, DIA, [(f"{DIA}T05:00:00", 58), (f"{DIA}T05:30:00", 57)])
        conn.commit()
        out = herramientas.ejecutar(conn, 1, "leer_noche", {"fecha": DIA}, "completo")
        self.assertEqual(out["datos_hasta"], {prev: f"{prev}T22:30", DIA: f"{DIA}T05:30"})

    def test_leer_noche_a_complete_night_carries_no_datos_hasta(self):
        conn = _conn(self)
        prev = "2026-10-04"
        _sesion(conn, 1, DIA, f"{prev}T23:00:00", f"{DIA}T06:00:00")
        db.guardar_intradia(conn, 1, prev, "intradia_fc", {"heartRateValues": [[_ms(f"{prev}T22:30:00"), 62]]})
        db.guardar_intradia(conn, 1, DIA, "intradia_fc", {"heartRateValues": [[_ms(f"{DIA}T05:30:00"), 57]]})
        conn.commit()
        out = herramientas.ejecutar(conn, 1, "leer_noche", {"fecha": DIA}, "completo")
        self.assertNotIn("datos_hasta", out)

    def test_leer_noche_sin_datos_branch_names_the_last_minute_too(self):
        conn = _conn(self)
        _guardar_fc_parcial(conn, 1, DIA, [(f"{DIA}T06:00:00", 60)])
        conn.commit()
        out = herramientas.ejecutar(conn, 1, "leer_noche", {"fecha": DIA}, "completo")
        self.assertIn("sin_datos", out)
        self.assertEqual(out["datos_hasta"], {DIA: f"{DIA}T06:00"})

    def test_leer_serie_minuto_dias_parciales_carries_the_last_real_minute(self):
        conn = _conn(self)
        _guardar_fc_parcial(conn, 1, DIA, [(f"{DIA}T07:55:00", 58), (f"{DIA}T07:58:00", 59)])
        conn.commit()
        out = herramientas.ejecutar(
            conn, 1, "leer_serie",
            {"metricas": ["fc"], "desde": f"{DIA}T08:00:00", "hasta": f"{DIA}T08:10:00", "paso": "minuto"},
            "completo")
        self.assertEqual(out["dias_parciales"], [DIA])
        self.assertEqual(out["datos_hasta"], {DIA: f"{DIA}T07:58"})

    def test_leer_serie_minuto_a_complete_day_carries_neither_key(self):
        conn = _conn(self)
        db.guardar_intradia(conn, 1, DIA, "intradia_fc", {"heartRateValues": [[_ms(f"{DIA}T08:00:00"), 60]]})
        conn.commit()
        out = herramientas.ejecutar(
            conn, 1, "leer_serie",
            {"metricas": ["fc"], "desde": f"{DIA}T08:00:00", "hasta": f"{DIA}T08:10:00", "paso": "minuto"},
            "completo")
        self.assertNotIn("dias_parciales", out)
        self.assertNotIn("datos_hasta", out)


# ---- ruling 5: the fourth sin_datos reason, reloj_sin_sincronizar ---------------------------------

class RelojSinSincronizarMotivoTest(unittest.TestCase):
    """Chosen only when the watch is connected, its last sync is known, and earlier than the
    window's own start; wins over no_traido, never over fuera_de_alcance or reloj_apagado."""

    def setUp(self):
        self.conn = _conn(self)
        patcher = mock.patch.dict("os.environ", {garmin_cuenta.KEY_ENV: TOKEN_KEY_HEX})
        patcher.start()
        self.addCleanup(patcher.stop)
        garmin_cuenta.guardar(self.conn, 1, "tok-demo")
        # Local mode's own "connected" check is garmin_adapter.has_token(), never the garmin_cuenta
        # table above (that one only matters hosted) -- tests/test_leer_intradia.py's own pattern.
        token_patcher = mock.patch.object(herramientas.garmin_adapter, "has_token", return_value=True)
        token_patcher.start()
        self.addCleanup(token_patcher.stop)

    def test_chosen_when_the_watch_synced_before_the_windows_start(self):
        cuando = datetime(2026, 10, 5, 5, 0, tzinfo=timezone.utc)  # 00:00 Bogota, before 06:00
        garmin_cuenta.registrar_reloj_sincronizo(self.conn, 1, cuando)
        self.conn.commit()
        out = herramientas.ejecutar(
            self.conn, 1, "leer_intradia", {"fecha": DIA, "desde": "06:00", "hasta": "07:00"}, "completo")
        self.assertEqual(out["sin_datos"]["motivo"], "reloj_sin_sincronizar_dia")
        self.assertIn("00:00", out["sin_datos"]["mensaje"])

    def test_not_chosen_when_the_watch_synced_at_or_after_the_windows_start(self):
        cuando = datetime(2026, 10, 5, 11, 0, tzinfo=timezone.utc)  # 06:00 Bogota, the window's own start
        garmin_cuenta.registrar_reloj_sincronizo(self.conn, 1, cuando)
        self.conn.commit()
        out = herramientas.ejecutar(
            self.conn, 1, "leer_intradia", {"fecha": DIA, "desde": "06:00", "hasta": "07:00"}, "completo")
        self.assertEqual(out["sin_datos"]["motivo"], "no_traido")

    def test_unknown_sync_time_falls_back_to_no_traido(self):
        out = herramientas.ejecutar(
            self.conn, 1, "leer_intradia", {"fecha": DIA, "desde": "06:00", "hasta": "07:00"}, "completo")
        self.assertEqual(out["sin_datos"]["motivo"], "no_traido")

    def test_never_wins_over_reloj_apagado(self):
        conn = _conn(self)  # never connected, regardless of this class's own has_token patch
        with mock.patch.object(herramientas.garmin_adapter, "has_token", return_value=False):
            out = herramientas.ejecutar(
                conn, 1, "leer_intradia", {"fecha": DIA, "desde": "06:00", "hasta": "07:00"}, "completo")
        self.assertEqual(out["sin_datos"]["motivo"], "reloj_apagado")

    def test_never_wins_over_fuera_de_alcance(self):
        garmin_cuenta.registrar_reloj_sincronizo(self.conn, 1, datetime(2020, 1, 1, tzinfo=timezone.utc))
        self.conn.commit()
        vieja = (date.today() - timedelta(days=pull.INTRADIA_ALCANCE_DIAS + 10)).isoformat()
        out = herramientas.ejecutar(
            self.conn, 1, "leer_intradia", {"fecha": vieja, "desde": "06:00", "hasta": "07:00"}, "completo")
        self.assertEqual(out["sin_datos"]["motivo"], "fuera_de_alcance")


# ---- ruling 4: a newer watch upload skips the 30-minute wait --------------------------------------

class ActualizarIntradiaNewerUploadSkipsWaitTest(unittest.TestCase):
    """Inside the 30-minute guard, a new try is allowed anyway once the watch's own stored last
    sync is later than this (person, day)'s own last try AND at least 2 minutes have passed since
    that try -- read-only, no new Garmin call to find out. No upload since, or less than 2 minutes,
    keeps the wait; a failed try is retried the same way; another person's upload never opens this
    person's own wait."""

    HOY = date(2026, 11, 18)

    def setUp(self):
        self.db_path = Path(tempfile.mkdtemp(dir=TMP)) / "frescura_sync.db"
        self.conn = open_conn(self, self.db_path)
        db.init(self.conn)
        self.person_id = db.local_person_id(self.conn)
        self.conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'Otra')")
        key_patcher = mock.patch.dict("os.environ", {garmin_cuenta.KEY_ENV: TOKEN_KEY_HEX})
        key_patcher.start()
        self.addCleanup(key_patcher.stop)
        garmin_cuenta.guardar(self.conn, self.person_id, "tok-demo")
        garmin_cuenta.guardar(self.conn, 2, "tok-demo-2")
        self.conn.commit()
        pull._ULTIMO_INTENTO_FRESCURA_INTRADIA.clear()
        self.addCleanup(pull._ULTIMO_INTENTO_FRESCURA_INTRADIA.clear)
        # Same pattern as tests/test_pull.py's own ActualizarIntradiaSiCorrespondeTest: a FRESH
        # connection to this same db file on every body.pull.db.connect() call, never the same
        # object twice, so the function's own open/close pair never hands back a closed one.
        conectar_real = db.connect
        connect_patcher = mock.patch("body.pull.db.connect", side_effect=lambda: conectar_real(self.db_path))
        connect_patcher.start()
        self.addCleanup(connect_patcher.stop)
        hoy_patcher = mock.patch("body.pull.fechas.hoy_local", return_value=self.HOY)
        hoy_patcher.start()
        self.addCleanup(hoy_patcher.stop)

    def _clave(self, dia):
        return (self.person_id, dia)

    def test_no_upload_since_keeps_the_wait(self):
        dia = self.HOY.isoformat()
        clave = self._clave(dia)
        with mock.patch("body.pull.traer_intradia") as m_traer:
            pull.actualizar_intradia_si_corresponde(self.person_id, dia)
            pull._ULTIMO_INTENTO_FRESCURA_INTRADIA[clave] -= timedelta(minutes=5)
            pull.actualizar_intradia_si_corresponde(self.person_id, dia)
        self.assertEqual(m_traer.call_count, 1)

    def test_an_upload_after_the_try_and_2_minutes_later_lifts_the_wait(self):
        dia = self.HOY.isoformat()
        clave = self._clave(dia)
        with mock.patch("body.pull.traer_intradia") as m_traer:
            pull.actualizar_intradia_si_corresponde(self.person_id, dia)
            pull._ULTIMO_INTENTO_FRESCURA_INTRADIA[clave] -= timedelta(minutes=3)
            ultimo = pull._ULTIMO_INTENTO_FRESCURA_INTRADIA[clave]
            garmin_cuenta.registrar_reloj_sincronizo(self.conn, self.person_id, ultimo + timedelta(seconds=10))
            self.conn.commit()
            pull.actualizar_intradia_si_corresponde(self.person_id, dia)
        self.assertEqual(m_traer.call_count, 2)

    def test_an_upload_less_than_2_minutes_after_the_try_still_waits(self):
        dia = self.HOY.isoformat()
        clave = self._clave(dia)
        with mock.patch("body.pull.traer_intradia") as m_traer:
            pull.actualizar_intradia_si_corresponde(self.person_id, dia)
            pull._ULTIMO_INTENTO_FRESCURA_INTRADIA[clave] -= timedelta(seconds=90)
            ultimo = pull._ULTIMO_INTENTO_FRESCURA_INTRADIA[clave]
            garmin_cuenta.registrar_reloj_sincronizo(self.conn, self.person_id, ultimo + timedelta(seconds=10))
            self.conn.commit()
            pull.actualizar_intradia_si_corresponde(self.person_id, dia)
        self.assertEqual(m_traer.call_count, 1)

    def test_a_failed_try_followed_by_an_upload_is_tried_again(self):
        dia = self.HOY.isoformat()
        clave = self._clave(dia)
        with mock.patch("body.pull.traer_intradia", side_effect=garmin_adapter.NotSignedIn("x")):
            pull.actualizar_intradia_si_corresponde(self.person_id, dia)
        pull._ULTIMO_INTENTO_FRESCURA_INTRADIA[clave] -= timedelta(minutes=3)
        ultimo = pull._ULTIMO_INTENTO_FRESCURA_INTRADIA[clave]
        garmin_cuenta.registrar_reloj_sincronizo(self.conn, self.person_id, ultimo + timedelta(seconds=10))
        self.conn.commit()
        with mock.patch("body.pull.traer_intradia") as m_traer:
            pull.actualizar_intradia_si_corresponde(self.person_id, dia)
        m_traer.assert_called_once()

    def test_another_persons_upload_never_opens_this_persons_wait(self):
        dia = self.HOY.isoformat()
        clave = self._clave(dia)
        with mock.patch("body.pull.traer_intradia") as m_traer:
            pull.actualizar_intradia_si_corresponde(self.person_id, dia)
            pull._ULTIMO_INTENTO_FRESCURA_INTRADIA[clave] -= timedelta(minutes=3)
            ultimo = pull._ULTIMO_INTENTO_FRESCURA_INTRADIA[clave]
            garmin_cuenta.registrar_reloj_sincronizo(self.conn, 2, ultimo + timedelta(seconds=10))
            self.conn.commit()
            pull.actualizar_intradia_si_corresponde(self.person_id, dia)
        self.assertEqual(m_traer.call_count, 1)


if __name__ == "__main__":
    unittest.main()
