"""BODY-RELOJ-HORA-DIA-1. ORCH-CARLOS-DELEGATES-TIER-1-1 ruling 1: the watch's last-contact time
never puts a day inside «a las»/"at" -- today reads a plain HH:MM, an earlier day gets its own
sentence that names the day up front. Three sentences share the one builder (ruling 2,
`pull._hora_reloj_vivo`): `reloj_vivo.ultimo_sync`/`_dia`, `reloj_vivo.sincronizando_desde`/`_dia`,
and the assistant's `asistente.intradia.sin_datos.reloj_sin_sincronizar`/`_dia`. Invented demo data
only, no network -- the Garmin adapter is faked throughout.
"""
import os
import re
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

from tests._isolate import TMP  # noqa: F401,E402  (must come before any body import)

from tests._db import open_conn

from body import config, cuenta, db, fechas, garmin_cuenta, pull
from body.agente import herramientas
from body.i18n import T

TOKEN_KEY_HEX = "11" * 32
_HOSTED_ENV = {cuenta.ISSUER_ENV: "https://fake-cuenta.test", cuenta.PUBLIC_URL_ENV: "http://127.0.0.1:8771",
               cuenta.CLIENT_SECRET_ENV: "s3cr3t-test-only", garmin_cuenta.KEY_ENV: TOKEN_KEY_HEX}

# Catches the exact shape the old builder produced ("a las 8 nov, 08:30." / "at 8 Nov, 08:30.") --
# a digit immediately followed by a word right after "a las"/"at", never matched by a plain
# "a las 08:30" (a digit followed by ':').
_PATRON_FECHA_TRAS_A_LAS = re.compile(r"(?:a las|at) \d{1,2} [A-Za-zÁÉÍÓÚáéíóúñÑ]")


def _sin_fecha_tras_a_las(texto: str) -> bool:
    return _PATRON_FECHA_TRAS_A_LAS.search(texto) is None


def _fresh_db(case: unittest.TestCase, name: str):
    orig = config.DB_PATH
    case.addCleanup(lambda: setattr(config, "DB_PATH", orig))
    config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / name
    conn = db.connect()
    case.addCleanup(conn.close)
    db.ensure_ready(conn)
    return conn


class UltimoSyncHoraDiaTest(unittest.TestCase):
    """`reloj_vivo.ultimo_sync` (today) vs `reloj_vivo.ultimo_sync_dia` (an earlier day), both
    languages, via `pull.texto_estado_vivo`'s third branch (no pull in flight, no backoff)."""

    def setUp(self):
        self.conn = _fresh_db(self, "ultimo_sync.db")
        patcher = mock.patch.dict(os.environ, _HOSTED_ENV)
        patcher.start(); self.addCleanup(patcher.stop)
        garmin_cuenta.guardar(self.conn, 1, "tok-demo")

    def test_today_is_the_plain_hora_only_sentence(self):
        tz = ZoneInfo("America/Bogota")
        cuando = datetime(2026, 11, 10, 13, 30, tzinfo=timezone.utc)  # 08:30 Bogota
        garmin_cuenta.registrar_reloj_sincronizo(self.conn, 1, cuando)
        hoy = cuando.astimezone(tz).date()
        es = pull.texto_estado_vivo(T("es"), self.conn, 1, tz, hoy)
        en = pull.texto_estado_vivo(T("en"), self.conn, 1, tz, hoy)
        self.assertEqual(es, "Tu reloj se sincronizó con Garmin a las 08:30.")
        self.assertEqual(en, "Your watch last synced with Garmin at 08:30.")
        self.assertTrue(_sin_fecha_tras_a_las(es))
        self.assertTrue(_sin_fecha_tras_a_las(en))

    def test_an_earlier_day_names_the_day_up_front(self):
        tz = ZoneInfo("America/Bogota")
        cuando = datetime(2026, 11, 8, 13, 30, tzinfo=timezone.utc)  # 8 Nov, 08:30 Bogota
        garmin_cuenta.registrar_reloj_sincronizo(self.conn, 1, cuando)
        hoy = cuando.astimezone(tz).date() + timedelta(days=2)  # 10 Nov
        es = pull.texto_estado_vivo(T("es"), self.conn, 1, tz, hoy)
        en = pull.texto_estado_vivo(T("en"), self.conn, 1, tz, hoy)
        self.assertEqual(es, "Tu reloj se sincronizó con Garmin el 8 nov a las 08:30.")
        self.assertEqual(en, "Your watch last synced with Garmin on 8 Nov at 08:30.")
        self.assertIn("8 nov", es)
        self.assertIn("8 Nov", en)
        self.assertTrue(_sin_fecha_tras_a_las(es))
        self.assertTrue(_sin_fecha_tras_a_las(en))


class SincronizandoDesdeHoraDiaTest(unittest.TestCase):
    """`reloj_vivo.sincronizando_desde`/`_dia`: a pull in flight that also knows the watch's own
    last-contact instant (`texto_estado_vivo`'s first branch, ORCH-CARLOS-DELEGATES-TIER-1-1
    ruling 1 widening `_PULL_EN_CURSO`'s own state)."""

    def setUp(self):
        self.conn = _fresh_db(self, "sincronizando_desde.db")
        patcher = mock.patch.dict(os.environ, _HOSTED_ENV)
        patcher.start(); self.addCleanup(patcher.stop)
        garmin_cuenta.guardar(self.conn, 1, "tok-demo")
        pull._PULL_EN_CURSO.add(1)
        self.addCleanup(pull._PULL_EN_CURSO.clear)

    def test_today_is_the_plain_hora_only_sentence(self):
        tz = ZoneInfo("America/Bogota")
        cuando = datetime(2026, 11, 10, 13, 30, tzinfo=timezone.utc)  # 08:30 Bogota
        garmin_cuenta.registrar_reloj_sincronizo(self.conn, 1, cuando)
        hoy = cuando.astimezone(tz).date()
        es = pull.texto_estado_vivo(T("es"), self.conn, 1, tz, hoy)
        en = pull.texto_estado_vivo(T("en"), self.conn, 1, tz, hoy)
        self.assertEqual(es, "Sincronizando con Garmin… Tu reloj sincronizó por última vez a las 08:30.")
        self.assertEqual(en, "Syncing with Garmin… Your watch last synced at 08:30.")
        self.assertTrue(_sin_fecha_tras_a_las(es))
        self.assertTrue(_sin_fecha_tras_a_las(en))

    def test_an_earlier_day_names_the_day_up_front(self):
        tz = ZoneInfo("America/Bogota")
        cuando = datetime(2026, 11, 8, 13, 30, tzinfo=timezone.utc)  # 8 Nov, 08:30 Bogota
        garmin_cuenta.registrar_reloj_sincronizo(self.conn, 1, cuando)
        hoy = cuando.astimezone(tz).date() + timedelta(days=2)  # 10 Nov
        es = pull.texto_estado_vivo(T("es"), self.conn, 1, tz, hoy)
        en = pull.texto_estado_vivo(T("en"), self.conn, 1, tz, hoy)
        self.assertEqual(es, "Sincronizando con Garmin… Tu reloj sincronizó por última vez el 8 nov a las 08:30.")
        self.assertEqual(en, "Syncing with Garmin… Your watch last synced on 8 Nov at 08:30.")
        self.assertIn("8 nov", es)
        self.assertIn("8 Nov", en)
        self.assertTrue(_sin_fecha_tras_a_las(es))
        self.assertTrue(_sin_fecha_tras_a_las(en))


class RelojSinSincronizarHoraDiaTest(unittest.TestCase):
    """The assistant's own `asistente.intradia.sin_datos.reloj_sin_sincronizar`/`_dia`, via
    `herramientas.ejecutar('leer_intradia', ...)` -- tests/test_reloj_datos_hasta.py's own
    ruling-5 fixture, widened for the day-naming sibling. Local mode (`garmin_adapter.has_token`),
    never hosted, matching that file's own pattern. The on-demand refresh
    (`pull.actualizar_intradia_si_corresponde`) is patched to a no-op throughout -- it is a
    read-only motivo check, never the refresh itself."""

    def setUp(self):
        self.conn = open_conn(self, Path(tempfile.mkdtemp(dir=TMP)) / "sin_sincronizar.db")
        db.init(self.conn)
        patcher = mock.patch.dict(os.environ, {garmin_cuenta.KEY_ENV: TOKEN_KEY_HEX})
        patcher.start(); self.addCleanup(patcher.stop)
        garmin_cuenta.guardar(self.conn, 1, "tok-demo")
        token_patcher = mock.patch.object(herramientas.garmin_adapter, "has_token", return_value=True)
        token_patcher.start(); self.addCleanup(token_patcher.stop)
        refresh_patcher = mock.patch.object(herramientas.pull, "actualizar_intradia_si_corresponde",
                                             return_value=False)
        refresh_patcher.start(); self.addCleanup(refresh_patcher.stop)

    def test_today_names_only_the_hora(self):
        persona = db.person(self.conn, 1)
        hoy = fechas.hoy_local(persona)
        tz = ZoneInfo(persona["timezone"])
        # 00:30 local today, before the 06:00 window the call below asks about.
        cuando_local = datetime.combine(hoy, datetime.min.time()).replace(hour=0, minute=30, tzinfo=tz)
        garmin_cuenta.registrar_reloj_sincronizo(self.conn, 1, cuando_local.astimezone(timezone.utc))
        self.conn.commit()

        out_es = herramientas.ejecutar(
            self.conn, 1, "leer_intradia", {"fecha": hoy.isoformat(), "desde": "06:00", "hasta": "07:00"},
            "completo")
        self.assertEqual(out_es["sin_datos"]["motivo"], "reloj_sin_sincronizar")
        self.assertIn("00:30", out_es["sin_datos"]["mensaje"])
        self.assertTrue(_sin_fecha_tras_a_las(out_es["sin_datos"]["mensaje"]))

        self.conn.execute("UPDATE person SET language = 'en' WHERE id = 1")
        self.conn.commit()
        out_en = herramientas.ejecutar(
            self.conn, 1, "leer_intradia", {"fecha": hoy.isoformat(), "desde": "06:00", "hasta": "07:00"},
            "completo")
        self.assertEqual(out_en["sin_datos"]["motivo"], "reloj_sin_sincronizar")
        self.assertIn("00:30", out_en["sin_datos"]["mensaje"])
        self.assertTrue(_sin_fecha_tras_a_las(out_en["sin_datos"]["mensaje"]))

    def test_an_earlier_day_names_the_day(self):
        dia = "2026-10-05"  # far enough in the past: never today/yesterday for real
        cuando = datetime(2026, 10, 5, 5, 0, tzinfo=timezone.utc)  # 00:00 Bogota, before 06:00
        garmin_cuenta.registrar_reloj_sincronizo(self.conn, 1, cuando)
        self.conn.commit()

        out_es = herramientas.ejecutar(
            self.conn, 1, "leer_intradia", {"fecha": dia, "desde": "06:00", "hasta": "07:00"}, "completo")
        self.assertEqual(out_es["sin_datos"]["motivo"], "reloj_sin_sincronizar_dia")
        self.assertIn("5 oct", out_es["sin_datos"]["mensaje"])
        self.assertIn("00:00", out_es["sin_datos"]["mensaje"])
        self.assertTrue(_sin_fecha_tras_a_las(out_es["sin_datos"]["mensaje"]))

        self.conn.execute("UPDATE person SET language = 'en' WHERE id = 1")
        self.conn.commit()
        out_en = herramientas.ejecutar(
            self.conn, 1, "leer_intradia", {"fecha": dia, "desde": "06:00", "hasta": "07:00"}, "completo")
        self.assertEqual(out_en["sin_datos"]["motivo"], "reloj_sin_sincronizar_dia")
        self.assertIn("5 Oct", out_en["sin_datos"]["mensaje"])
        self.assertIn("00:00", out_en["sin_datos"]["mensaje"])
        self.assertTrue(_sin_fecha_tras_a_las(out_en["sin_datos"]["mensaje"]))


if __name__ == "__main__":
    unittest.main()
