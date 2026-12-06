"""BODY-DISPOSITIVO-1: device keys (one per linked PC), the Ajustes page that mints/revokes them,
and the two hosted-only API routes they authorize. Invented demo data only, no real health figures.
"""
import contextlib
import io
import json
import logging
import os
import re
import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from unittest import mock

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

from fastapi.testclient import TestClient

from body import config, cuenta, db, dispositivo, fechas, identity, vida_export, web
from body.i18n import T
from body.rutas import comun
from body.rutas import dispositivos as rutas_dispositivos

FIXTURES = Path(__file__).parent / "fixtures"


class _CollectingHandler(logging.Handler):
    def __init__(self):
        super().__init__()
        self.records: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(self.format(record))


# ---- the module itself, no HTTP ------------------------------------------------------------------

class DispositivoModuleTest(unittest.TestCase):
    def setUp(self):
        self.conn = db.connect(Path(tempfile.mkdtemp(dir=TMP)) / "a.db")
        self.addCleanup(self.conn.close)
        db.init(self.conn)
        self.conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'B')")
        self.conn.commit()

    def test_crear_returns_bdy_key_and_stores_only_the_hash(self):
        key = dispositivo.crear(self.conn, 1, "PC de prueba", {"turnos:subir"})
        self.assertTrue(key.startswith("bdy_"))
        rows = self.conn.execute("SELECT * FROM dispositivo").fetchall()
        self.assertEqual(len(rows), 1)
        for row in rows:
            for value in tuple(row):
                self.assertNotEqual(value, key)

    def test_resolver_ok(self):
        key = dispositivo.crear(self.conn, 1, "PC", {"turnos:subir", "vida:leer"})
        self.assertEqual(dispositivo.resolver(self.conn, key), (1, {"turnos:subir", "vida:leer"}))

    def test_resolver_unknown_key(self):
        self.assertIsNone(dispositivo.resolver(self.conn, "bdy_does-not-exist"))

    def test_resolver_revoked_key(self):
        key = dispositivo.crear(self.conn, 1, "PC", {"turnos:subir"})
        row = self.conn.execute("SELECT id FROM dispositivo WHERE person_id = 1").fetchone()
        self.assertTrue(dispositivo.revocar(self.conn, 1, row["id"]))
        self.assertIsNone(dispositivo.resolver(self.conn, key))

    def test_listar_never_returns_the_hash(self):
        dispositivo.crear(self.conn, 1, "PC", {"turnos:subir"})
        items = dispositivo.listar(self.conn, 1)
        self.assertEqual(len(items), 1)
        self.assertNotIn("token_hash", items[0])

    def test_listar_excludes_revoked_rows(self):
        dispositivo.crear(self.conn, 1, "PC1", {"turnos:subir"})
        dispositivo.crear(self.conn, 1, "PC2", {"vida:leer"})
        row1 = self.conn.execute("SELECT id FROM dispositivo WHERE nombre = 'PC1'").fetchone()
        dispositivo.revocar(self.conn, 1, row1["id"])
        self.assertEqual([i["nombre"] for i in dispositivo.listar(self.conn, 1)], ["PC2"])

    def test_alcances_includes_desplazamiento_subir(self):
        self.assertIn("desplazamiento:subir", dispositivo.ALCANCES)

    def test_alcances_includes_hogar_leer(self):
        self.assertIn("hogar:leer", dispositivo.ALCANCES)

    def test_alcances_includes_hogar_escribir(self):
        self.assertIn("hogar:escribir", dispositivo.ALCANCES)

    def test_revocar_on_another_persons_id_changes_nothing(self):
        dispositivo.crear(self.conn, 2, "B's PC", {"turnos:subir"})
        row = self.conn.execute("SELECT id FROM dispositivo WHERE person_id = 2").fetchone()
        self.assertFalse(dispositivo.revocar(self.conn, 1, row["id"]))
        still_live = self.conn.execute(
            "SELECT revocado_en FROM dispositivo WHERE id = ?", (row["id"],)
        ).fetchone()["revocado_en"]
        self.assertIsNone(still_live)


# ---- BODY-RELOJ-BOGOTA-2: the host runs in UTC, the person does not ------------------------------

class ResolverUsaLaFechaLocalDeLaPersonaTest(unittest.TestCase):
    """Ruling 1/7: `usado_en` is the KEY'S OWN PERSON's local date, never the host's UTC date -- a
    key used from 19:00 to 23:59 Bogota time was being recorded as used "tomorrow"."""

    def setUp(self):
        self.conn = db.connect(Path(tempfile.mkdtemp(dir=TMP)) / "reloj.db")
        self.addCleanup(self.conn.close)
        db.init(self.conn)

    def _patched_clock(self, instant: datetime):
        return mock.patch("body.fechas.datetime", **{
            "now.side_effect": lambda tz=None: instant.astimezone(tz) if tz else instant,
        })

    def test_usado_en_is_the_persons_local_date_not_the_hosts_utc_date(self):
        key = dispositivo.crear(self.conn, 1, "PC", {"turnos:subir"})
        instant = datetime(2026, 3, 10, 2, 0, tzinfo=timezone.utc)  # 21:00 on the 9th in Bogota
        with self._patched_clock(instant):
            self.assertIsNotNone(dispositivo.resolver(self.conn, key))
        usado_en = self.conn.execute(
            "SELECT usado_en FROM dispositivo WHERE person_id = 1"
        ).fetchone()["usado_en"]
        self.assertEqual(usado_en, "2026-03-09")

    def test_a_different_persons_timezone_is_read_from_the_same_select(self):
        self.conn.execute(
            "INSERT INTO person (id, display_name, timezone) VALUES (2, 'B', 'Asia/Tokyo')"
        )
        self.conn.commit()
        key = dispositivo.crear(self.conn, 2, "PC de B", {"turnos:subir"})
        instant = datetime(2026, 3, 10, 2, 0, tzinfo=timezone.utc)  # already the 10th in Tokyo
        with self._patched_clock(instant):
            self.assertIsNotNone(dispositivo.resolver(self.conn, key))
        usado_en = self.conn.execute(
            "SELECT usado_en FROM dispositivo WHERE person_id = 2"
        ).fetchone()["usado_en"]
        self.assertEqual(usado_en, "2026-03-10")


class DispositivoRowCreadoLocalTest(unittest.TestCase):
    """Ruling 3: `creado_en` is a stored UTC instant (dispositivo.crear writes
    datetime.now(timezone.utc).isoformat(), an explicit offset) -- `_dispositivo_row` must convert
    it to the person's own zone before taking `.date()`, never show the host's UTC date as is."""

    def test_creado_shows_the_persons_local_date_not_the_hosts_utc_date(self):
        t = T("es")
        d = {"id": 1, "nombre": "PC", "alcances": "turnos:subir",
             "creado_en": "2026-03-10T02:00:00+00:00", "usado_en": None}
        person = {"timezone": "America/Bogota"}
        row = rutas_dispositivos._dispositivo_row(t, d, person)
        self.assertEqual(row["creado"], "9 mar 2026")

    def test_usado_is_shown_as_is_already_a_local_date(self):
        t = T("es")
        d = {"id": 1, "nombre": "PC", "alcances": "turnos:subir",
             "creado_en": "2026-03-10T02:00:00+00:00", "usado_en": "2026-03-09"}
        person = {"timezone": "America/Bogota"}
        row = rutas_dispositivos._dispositivo_row(t, d, person)
        self.assertEqual(row["usado"], "9 mar 2026")


# ---- hosted HTTP base: person 1 ("Me", from db.init) and person 2 ("B") --------------------------

class DispositivoHostedTestCase(unittest.TestCase):
    def setUp(self):
        orig_db_path = config.DB_PATH
        self.addCleanup(lambda: setattr(config, "DB_PATH", orig_db_path))
        config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "dispositivo.db"
        self.conn = db.connect()
        self.addCleanup(self.conn.close)
        db.init(self.conn)
        self.conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'B')")
        self.conn.commit()

        patcher_env = mock.patch.dict(os.environ, {cuenta.ISSUER_ENV: "https://fake-cuenta.test"})
        patcher_env.start()
        self.addCleanup(patcher_env.stop)

        self.addCleanup(web.app.dependency_overrides.clear)
        self.client = TestClient(web.app, follow_redirects=False)


class LocalModeDeviceRoutesTest(unittest.TestCase):
    def setUp(self):
        orig_db_path = config.DB_PATH
        self.addCleanup(lambda: setattr(config, "DB_PATH", orig_db_path))
        config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "local.db"
        conn = db.connect()
        db.init(conn)
        conn.close()
        self.client = TestClient(web.app, follow_redirects=False)

    def test_ajustes_dispositivos_404(self):
        self.assertEqual(self.client.get("/ajustes/dispositivos").status_code, 404)

    def test_api_turnos_404(self):
        self.assertEqual(self.client.post("/api/turnos", content=b"{}").status_code, 404)

    def test_api_vida_semana_404(self):
        self.assertEqual(self.client.get("/api/vida/semana").status_code, 404)

    def test_api_desplazamiento_404(self):
        self.assertEqual(self.client.post("/api/desplazamiento", content=b"a,b\n").status_code, 404)

    def test_api_hogar_manana_404(self):
        self.assertEqual(self.client.get("/api/hogar/manana").status_code, 404)

    def test_api_hogar_serie_404(self):
        self.assertEqual(
            self.client.get("/api/hogar/serie?metric_key=resting_hr&desde=2026-01-01&hasta=2026-01-02").status_code,
            404)

    def test_api_hogar_herramientas_404(self):
        self.assertEqual(self.client.get("/api/hogar/herramientas").status_code, 404)

    def test_api_hogar_registrar_404(self):
        self.assertEqual(self.client.post("/api/hogar/registrar", content=b"{}").status_code, 404)


class AjustesPageTest(DispositivoHostedTestCase):
    def test_key_renders_once_then_not_on_a_later_get(self):
        web.app.dependency_overrides[identity.current_person_id] = lambda: 1
        r1 = self.client.post(
            "/ajustes/dispositivos",
            data={"nombre": "Mi PC", "alcance_turnos": "1", "alcance_vida": "1"},
        )
        self.assertEqual(r1.status_code, 200)
        m = re.search(r"bdy_[A-Za-z0-9_-]+", r1.text)
        self.assertIsNotNone(m, "the new key never appeared in the creation response")
        key = m.group(0)
        self.assertEqual(dispositivo.resolver(self.conn, key), (1, {"turnos:subir", "vida:leer"}))

        r2 = self.client.get("/ajustes/dispositivos")
        self.assertEqual(r2.status_code, 200)
        self.assertNotIn(key, r2.text)

    def test_desplazamiento_scope_can_be_granted_at_creation(self):
        web.app.dependency_overrides[identity.current_person_id] = lambda: 1
        r = self.client.post(
            "/ajustes/dispositivos",
            data={"nombre": "Mi PC", "alcance_desplazamiento": "1"},
        )
        self.assertEqual(r.status_code, 200)
        key = re.search(r"bdy_[A-Za-z0-9_-]+", r.text).group(0)
        self.assertEqual(dispositivo.resolver(self.conn, key), (1, {"desplazamiento:subir"}))

    def test_desplazamiento_scope_checkbox_and_fixed_note_are_offered(self):
        web.app.dependency_overrides[identity.current_person_id] = lambda: 1
        r = self.client.get("/ajustes/dispositivos")
        self.assertIn('name="alcance_desplazamiento"', r.text)
        self.assertIn("Subir desplazamiento", r.text)

    def test_hogar_scope_can_be_granted_at_creation(self):
        web.app.dependency_overrides[identity.current_person_id] = lambda: 1
        r = self.client.post(
            "/ajustes/dispositivos",
            data={"nombre": "Mi PC", "alcance_hogar": "1"},
        )
        self.assertEqual(r.status_code, 200)
        key = re.search(r"bdy_[A-Za-z0-9_-]+", r.text).group(0)
        self.assertEqual(dispositivo.resolver(self.conn, key), (1, {"hogar:leer"}))

    def test_hogar_scope_checkbox_and_explanation_are_offered(self):
        web.app.dependency_overrides[identity.current_person_id] = lambda: 1
        r = self.client.get("/ajustes/dispositivos")
        self.assertIn('name="alcance_hogar"', r.text)
        self.assertIn("Hogar: leer tus datos", r.text)
        self.assertIn("Hogar, tu app de la casa", r.text)

    def test_hogar_escribir_scope_is_separate_from_hogar_leer(self):
        web.app.dependency_overrides[identity.current_person_id] = lambda: 1
        r = self.client.post(
            "/ajustes/dispositivos",
            data={"nombre": "Mi PC", "alcance_hogar_escribir": "1"},
        )
        self.assertEqual(r.status_code, 200)
        key = re.search(r"bdy_[A-Za-z0-9_-]+", r.text).group(0)
        self.assertEqual(dispositivo.resolver(self.conn, key), (1, {"hogar:escribir"}))

    def test_hogar_escribir_scope_checkbox_and_explanation_are_offered(self):
        web.app.dependency_overrides[identity.current_person_id] = lambda: 1
        r = self.client.get("/ajustes/dispositivos")
        self.assertIn('name="alcance_hogar_escribir"', r.text)
        self.assertIn("Hogar: registrar comidas y notas de entreno", r.text)
        self.assertIn("Hogar anota en Body lo que le cuentas en casa", r.text)

    def test_revocar_only_affects_the_callers_own_row(self):
        web.app.dependency_overrides[identity.current_person_id] = lambda: 2
        key_b = dispositivo.crear(self.conn, 2, "B's PC", {"turnos:subir"})
        row_b = self.conn.execute("SELECT id FROM dispositivo WHERE person_id = 2").fetchone()

        web.app.dependency_overrides[identity.current_person_id] = lambda: 1
        r = self.client.post(f"/ajustes/dispositivos/{row_b['id']}/revocar")
        self.assertEqual(r.status_code, 303)
        self.assertIsNotNone(dispositivo.resolver(self.conn, key_b))

    def test_creado_date_shown_is_the_persons_local_date_not_the_hosts_utc_date(self):
        """BODY-RELOJ-BOGOTA-2 ruling 3/7, end to end through the real route."""
        web.app.dependency_overrides[identity.current_person_id] = lambda: 1
        self.conn.execute(
            "INSERT INTO dispositivo (person_id, nombre, token_hash, alcances, creado_en) "
            "VALUES (1, 'PC vieja', 'x', 'turnos:subir', '2026-03-10T02:00:00+00:00')"
        )
        self.conn.commit()
        r = self.client.get("/ajustes/dispositivos")
        self.assertIn("9 mar 2026", r.text)

    def test_get_never_cached(self):
        web.app.dependency_overrides[identity.current_person_id] = lambda: 1
        r = self.client.get("/ajustes/dispositivos")
        self.assertEqual(r.headers.get("cache-control"), "no-store")

    def test_post_never_cached(self):
        web.app.dependency_overrides[identity.current_person_id] = lambda: 1
        r = self.client.post("/ajustes/dispositivos", data={"nombre": "Mi PC"})
        self.assertEqual(r.headers.get("cache-control"), "no-store")


# ---- POST /api/turnos ------------------------------------------------------------------------------

class ApiTurnosTest(DispositivoHostedTestCase):
    def setUp(self):
        super().setUp()
        self.key = dispositivo.crear(self.conn, 1, "PC de Carlos", {"turnos:subir", "vida:leer"})

    def _post(self, body: bytes, *, auth: str | None = None, file_name: str = "turnos-demo-a.json"):
        headers = {"X-Body-Archivo": file_name}
        if auth is not None:
            headers["Authorization"] = auth
        return self.client.post("/api/turnos", content=body, headers=headers)

    def test_no_header_401(self):
        r = self._post(b"{}")
        self.assertEqual(r.status_code, 401)
        self.assertEqual(r.json(), {"error": "no_autorizado"})
        self.assertEqual(r.headers.get("www-authenticate"), "Bearer")

    def test_bad_key_401(self):
        r = self._post(b"{}", auth="Bearer bdy_does-not-exist")
        self.assertEqual(r.status_code, 401)

    def test_revoked_key_401(self):
        row = self.conn.execute("SELECT id FROM dispositivo WHERE person_id = 1").fetchone()
        dispositivo.revocar(self.conn, 1, row["id"])
        r = self._post(b"{}", auth=f"Bearer {self.key}")
        self.assertEqual(r.status_code, 401)

    def test_key_without_scope_403(self):
        key_sin_alcance = dispositivo.crear(self.conn, 1, "sin alcance", {"vida:leer"})
        r = self._post(b"{}", auth=f"Bearer {key_sin_alcance}")
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.json(), {"error": "alcance"})

    def test_wrong_file_name_header_400(self):
        r = self._post(b"{}", auth=f"Bearer {self.key}", file_name="codigos.json")
        self.assertEqual(r.status_code, 400)

    def test_over_256kb_413(self):
        r = self._post(b"x" * (257 * 1024), auth=f"Bearer {self.key}")
        self.assertEqual(r.status_code, 413)

    def test_oversized_content_length_413_without_reading_the_body(self):
        # the actual body is tiny; only a lying Content-Length header claims it is too big. A 413
        # here proves the header was checked before the (small, otherwise-acceptable) body was read.
        headers = {"X-Body-Archivo": "turnos-demo-a.json", "Authorization": f"Bearer {self.key}",
                   "Content-Length": str(300 * 1024)}
        r = self.client.post("/api/turnos", content=b"{}", headers=headers)
        self.assertEqual(r.status_code, 413)

    def test_lying_small_content_length_still_capped_by_the_stream(self):
        # Content-Length under-reports a body that is actually oversized. The header check alone
        # would let this through, so the streaming cap must still catch it.
        headers = {"X-Body-Archivo": "turnos-demo-a.json", "Authorization": f"Bearer {self.key}",
                   "Content-Length": "2"}
        r = self.client.post("/api/turnos", content=b"x" * (257 * 1024), headers=headers)
        self.assertEqual(r.status_code, 413)

    def test_valid_file_proposes_a_batch_for_the_keys_person_only(self):
        body = (FIXTURES / "turnos-demo-a.json").read_bytes()
        r = self._post(body, auth=f"Bearer {self.key}")
        self.assertEqual(r.status_code, 200)
        out = r.json()
        self.assertEqual(out["turnos"], 4)
        self.assertTrue(out["nuevo"])
        self.assertIn("lote", out)
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) FROM shift_batch WHERE person_id = 1").fetchone()[0], 1
        )
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) FROM shift_batch WHERE person_id = 2").fetchone()[0], 0
        )

        web.app.dependency_overrides[identity.current_person_id] = lambda: 1
        self.assertEqual(self.client.get("/shifts").status_code, 200)
        # a shift worker whose shifts have not arrived yet (ruling BODY-TURNOS-OPCIONAL-1)
        db.set_trabaja_turnos(self.conn, True, 2)
        web.app.dependency_overrides[identity.current_person_id] = lambda: 2
        self.assertEqual(self.client.get("/shifts").status_code, 200)

    def test_the_same_file_again_is_not_new(self):
        body = (FIXTURES / "turnos-demo-a.json").read_bytes()
        r1 = self._post(body, auth=f"Bearer {self.key}")
        r2 = self._post(body, auth=f"Bearer {self.key}")
        self.assertTrue(r1.json()["nuevo"])
        self.assertFalse(r2.json()["nuevo"])
        self.assertEqual(r1.json()["lote"], r2.json()["lote"])

    def test_malformed_file_422_with_no_date_in_the_body(self):
        data = json.loads((FIXTURES / "turnos-demo-a.json").read_text())
        data["shifts"][0]["kind"] = "nope"
        r = self._post(json.dumps(data).encode(), auth=f"Bearer {self.key}")
        self.assertEqual(r.status_code, 422)
        out = r.json()
        self.assertEqual(out["error"], "archivo_rechazado")
        self.assertIn(out["motivo"], {"dia_malformado", "turno_duplicado", "esquema"})
        self.assertIsNone(re.search(r"\d{4}-\d{2}-\d{2}", r.text))


# ---- POST /api/desplazamiento --------------------------------------------------------------------

def _commute_csv(day="2026-01-01", vm=30, vt=2, wm=10, cm=0, computed_at="2026-11-01T06:00:00+00:00"):
    return (
        "day,vehicle_minutes,vehicle_trips,walking_minutes,cycling_minutes,computed_at\n"
        f"{day},{vm},{vt},{wm},{cm},{computed_at}\n"
    ).encode("utf-8")


class ApiDesplazamientoTest(DispositivoHostedTestCase):
    def setUp(self):
        super().setUp()
        self.key = dispositivo.crear(self.conn, 1, "PC de Carlos", {"desplazamiento:subir"})

    def _post(self, body: bytes, *, auth: str | None = None):
        headers = {}
        if auth is not None:
            headers["Authorization"] = auth
        return self.client.post("/api/desplazamiento", content=body, headers=headers)

    def test_no_header_401(self):
        r = self._post(_commute_csv())
        self.assertEqual(r.status_code, 401)

    def test_key_without_scope_403(self):
        key_sin_alcance = dispositivo.crear(self.conn, 1, "sin alcance", {"turnos:subir"})
        r = self._post(_commute_csv(), auth=f"Bearer {key_sin_alcance}")
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.json(), {"error": "alcance"})

    def test_over_1mb_413(self):
        r = self._post(b"x" * (1024 * 1024 + 1), auth=f"Bearer {self.key}")
        self.assertEqual(r.status_code, 413)

    def test_valid_file_writes_the_persons_values_and_returns_counts(self):
        r = self._post(_commute_csv(day="2026-01-01", vm=30), auth=f"Bearer {self.key}")
        self.assertEqual(r.status_code, 200)
        out = r.json()
        self.assertEqual(out["dias"], 1)
        self.assertEqual(out["primer_dia"], "2026-01-01")
        self.assertEqual(out["ultimo_dia"], "2026-01-01")
        self.assertFalse(out["sin_cambios"])
        row = self.conn.execute(
            "SELECT value FROM daily_metric WHERE person_id = 1 AND day = '2026-01-01' "
            "AND metric_key = 'vehicle_minutes'"
        ).fetchone()
        self.assertEqual(row["value"], 30.0)

    def test_malformed_file_422_with_a_reason_class(self):
        r = self._post(b"not,the,right,header\n1,2,3,4\n", auth=f"Bearer {self.key}")
        self.assertEqual(r.status_code, 422)
        out = r.json()
        self.assertEqual(out["error"], "archivo_rechazado")
        self.assertEqual(out["motivo"], "esquema")


# ---- GET /api/vida/semana -------------------------------------------------------------------------

class ApiVidaSemanaTest(DispositivoHostedTestCase):
    def setUp(self):
        super().setUp()
        self.key_a = dispositivo.crear(self.conn, 1, "PC A", {"vida:leer"})
        self.key_b = dispositivo.crear(self.conn, 2, "PC B", {"vida:leer"})
        monday = vida_export.current_week_monday(hoy=fechas.hoy_local({"timezone": "America/Bogota"}))
        db.set_metric(self.conn, monday.isoformat(), "resting_hr", 58.0, "garmin", 1)
        db.set_metric(self.conn, monday.isoformat(), "resting_hr", 70.0, "garmin", 2)
        self.conn.commit()

    def _metric(self, resp, key: str):
        return next(m for m in resp.json()["metrics"] if m["key"] == key)

    def test_scope_enforced(self):
        key_sin_alcance = dispositivo.crear(self.conn, 1, "sin alcance", {"turnos:subir"})
        r = self.client.get("/api/vida/semana", headers={"Authorization": f"Bearer {key_sin_alcance}"})
        self.assertEqual(r.status_code, 403)

    def test_returns_only_the_keys_own_person_section(self):
        r_a = self.client.get("/api/vida/semana", headers={"Authorization": f"Bearer {self.key_a}"})
        self.assertEqual(r_a.status_code, 200)
        self.assertEqual(self._metric(r_a, "body.resting_hr")["value"], 58.0)

        r_b = self.client.get("/api/vida/semana", headers={"Authorization": f"Bearer {self.key_b}"})
        self.assertEqual(r_b.status_code, 200)
        self.assertEqual(self._metric(r_b, "body.resting_hr")["value"], 70.0)

    def test_no_store_header(self):
        r = self.client.get("/api/vida/semana", headers={"Authorization": f"Bearer {self.key_a}"})
        self.assertEqual(r.headers.get("cache-control"), "no-store")


class ApiVidaSemanaClockTest(DispositivoHostedTestCase):
    """BODY-TIER1-LIMPIEZA-1: the default week comes from the route's own local-time clock
    (comun._today_local, patchable like every other route's), never a bare date.today() -- the
    defect this slice fixes. Frozen at a Sunday the person's own clock still reports, proving the
    route honours that clock rather than some other (e.g. the server's UTC) day."""

    def test_default_week_uses_the_route_clock_not_a_bare_today(self):
        key = dispositivo.crear(self.conn, 1, "PC A", {"vida:leer"})
        sunday = date(2026, 11, 8)
        with mock.patch.object(comun, "_today_local", return_value=sunday):
            r = self.client.get("/api/vida/semana", headers={"Authorization": f"Bearer {key}"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["week_start"], "2026-11-02")


# ---- vida_export's hosted refusal -----------------------------------------------------------------

class VidaExportHostedRefusalTest(unittest.TestCase):
    def setUp(self):
        orig_db_path = config.DB_PATH
        self.addCleanup(lambda: setattr(config, "DB_PATH", orig_db_path))
        config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "hosted.db"
        conn = db.connect()
        db.init(conn)
        conn.close()
        patcher_env = mock.patch.dict(os.environ, {cuenta.ISSUER_ENV: "https://fake-cuenta.test"})
        patcher_env.start()
        self.addCleanup(patcher_env.stop)

    def test_main_refuses_and_writes_nothing(self):
        out_dir = config.BODY_HOME / "vida"
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = vida_export.main([])
        self.assertEqual(rc, 1)
        self.assertIn("hosted:", buf.getvalue())
        self.assertFalse(out_dir.exists())


# ---- request log privacy ---------------------------------------------------------------------------

class RequestLogPrivacyTest(DispositivoHostedTestCase):
    def test_no_authorization_value_or_body_in_the_log(self):
        key = dispositivo.crear(self.conn, 1, "PC de prueba", {"turnos:subir"})
        logger = logging.getLogger("body.request")
        handler = _CollectingHandler()
        handler.setFormatter(logging.Formatter("%(message)s"))
        logger.addHandler(handler)
        old_level = logger.level
        logger.setLevel(logging.INFO)
        self.addCleanup(logger.removeHandler, handler)
        self.addCleanup(logger.setLevel, old_level)

        self.client.post(
            "/api/turnos", content=b"not json, just a probe body",
            headers={"Authorization": f"Bearer {key}", "X-Body-Archivo": "turnos-x.json"},
        )

        self.assertTrue(handler.records)
        for line in handler.records:
            self.assertNotIn(key, line)
            self.assertNotIn("Bearer", line)
            self.assertNotIn("probe body", line)
        self.assertIn("/api/turnos", handler.records[-1])


if __name__ == "__main__":
    unittest.main()
