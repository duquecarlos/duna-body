"""BODY-PRIVACIDAD-1: consent, export and delete-all (host-deploy-v1-amendment-sensitive-data rule
6, Ley 1581 dato sensible; BODY-HOSTING-PLAN-1 step 6). Invented demo data only, no real health
figures.
"""
import json
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlparse

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

from fastapi.testclient import TestClient

from body import comida_compartida as cc
from body import (
    compartir, config, cuenta, db, dispositivo, fechas, goals, identity, noche_inusual, practicas,
    privacidad, productos as productos_mod, web,
)
from body.agente import conversacion as agente_conversacion
from body.agente import propuestas as agente_propuestas
from body.agente import uso as agente_uso
from body.agente.cliente import Uso
from tests.test_cuenta_rp import CuentaRpTestCase, ISSUER, SUB


class _CloseRecorder:
    """Wraps a real sqlite3.Connection, recording whether close() was ever called on it (same
    technique as tests/test_sesion_conexion_1.py)."""

    def __init__(self, real):
        self._real = real
        self.closed = False

    def __getattr__(self, name):
        return getattr(self._real, name)

    def close(self):
        self.closed = True
        self._real.close()


def _recording_connect():
    real_connect = db.connect
    recorders: list[_CloseRecorder] = []

    def _connect(*a, **kw):
        rec = _CloseRecorder(real_connect(*a, **kw))
        recorders.append(rec)
        return rec

    return _connect, recorders


class HostedConsentGateTest(CuentaRpTestCase):
    def test_page_get_redirects_to_consent_when_none_accepted(self):
        self._sign_in(return_to="/")
        r = self.client.get("/")
        self.assertEqual(r.status_code, 303)
        self.assertTrue(r.headers["location"].startswith("/privacidad/consentimiento?return_to="))

    def test_post_without_consent_is_403(self):
        self._sign_in()
        r = self.client.post("/goals/1/pause")
        self.assertEqual(r.status_code, 403)

    def test_healthz_and_logout_still_work_without_consent(self):
        self._sign_in()
        self.assertEqual(self.client.get("/healthz").status_code, 200)
        self.assertEqual(self.client.post("/logout").status_code, 303)

    def test_accepting_stores_the_version_and_then_the_original_page_renders(self):
        self._sign_in(return_to="/goals")
        r1 = self.client.get("/goals")
        self.assertEqual(r1.status_code, 303)
        location = r1.headers["location"]
        self.assertTrue(location.startswith("/privacidad/consentimiento?"))
        return_to = parse_qs(urlparse(location).query)["return_to"][0]

        r2 = self.client.get(location)
        self.assertEqual(r2.status_code, 200)

        r3 = self.client.post("/privacidad/consentimiento", data={"decision": "acepto", "return_to": return_to})
        self.assertEqual(r3.status_code, 303)
        self.assertEqual(r3.headers["location"], return_to)
        self.assertEqual(
            self._db_count("SELECT COUNT(*) FROM consentimiento WHERE version = ?", privacidad.CONSENT_VERSION), 1
        )

        r4 = self.client.get("/goals")
        self.assertEqual(r4.status_code, 200)

    def test_v1_only_acceptance_is_sent_to_consent_and_accepting_adds_v2_keeping_v1(self):
        """BODY-ENTRENO-PRIVACIDAD-1: CONSENT_VERSION moved to v2 -- a person whose only accepted
        row is the old v1 is not considered consented, and accepting the new text keeps the v1
        row as history rather than replacing it."""
        self._sign_in(return_to="/")
        conn = db.connect()
        person_id = conn.execute("SELECT id FROM person WHERE cuenta_sub = ?", (SUB,)).fetchone()["id"]
        privacidad.record_consent(conn, person_id, "consentimiento-v1")
        conn.close()

        r1 = self.client.get("/")
        self.assertEqual(r1.status_code, 303)
        location = r1.headers["location"]
        self.assertTrue(location.startswith("/privacidad/consentimiento?return_to="))
        return_to = parse_qs(urlparse(location).query)["return_to"][0]

        r2 = self.client.post("/privacidad/consentimiento", data={"decision": "acepto", "return_to": return_to})
        self.assertEqual(r2.status_code, 303)
        self.assertEqual(r2.headers["location"], return_to)

        self.assertEqual(
            self._db_count(
                "SELECT COUNT(*) FROM consentimiento WHERE version = ?", privacidad.CONSENT_VERSION
            ),
            1,
        )
        self.assertEqual(
            self._db_count("SELECT COUNT(*) FROM consentimiento WHERE version = ?", "consentimiento-v1"), 1
        )

        r3 = self.client.get("/")
        self.assertEqual(r3.status_code, 200)

    def test_v2_only_acceptance_is_sent_to_consent_and_accepting_adds_v3_keeping_v2(self):
        """BODY-EXPERIMENTOS-CONSENTIMIENTO-1: CONSENT_VERSION moved to v3 -- a person whose only
        accepted row is the prior v2 is not considered consented, and accepting the new text keeps
        the v2 row as history rather than replacing it."""
        self._sign_in(return_to="/")
        conn = db.connect()
        person_id = conn.execute("SELECT id FROM person WHERE cuenta_sub = ?", (SUB,)).fetchone()["id"]
        privacidad.record_consent(conn, person_id, "consentimiento-v2")
        conn.close()

        r1 = self.client.get("/")
        self.assertEqual(r1.status_code, 303)
        location = r1.headers["location"]
        self.assertTrue(location.startswith("/privacidad/consentimiento?return_to="))
        return_to = parse_qs(urlparse(location).query)["return_to"][0]

        r2 = self.client.post("/privacidad/consentimiento", data={"decision": "acepto", "return_to": return_to})
        self.assertEqual(r2.status_code, 303)
        self.assertEqual(r2.headers["location"], return_to)

        self.assertEqual(
            self._db_count(
                "SELECT COUNT(*) FROM consentimiento WHERE version = ?", privacidad.CONSENT_VERSION
            ),
            1,
        )
        self.assertEqual(
            self._db_count("SELECT COUNT(*) FROM consentimiento WHERE version = ?", "consentimiento-v2"), 1
        )

        r3 = self.client.get("/")
        self.assertEqual(r3.status_code, 200)

    def test_v3_acceptance_is_not_sent_to_consent_again(self):
        self._sign_in(return_to="/")
        conn = db.connect()
        person_id = conn.execute("SELECT id FROM person WHERE cuenta_sub = ?", (SUB,)).fetchone()["id"]
        privacidad.record_consent(conn, person_id, privacidad.CONSENT_VERSION)
        conn.close()

        r = self.client.get("/")
        self.assertEqual(r.status_code, 200)

    def test_declining_signs_out_and_keeps_nothing_new(self):
        self._sign_in(return_to="/")
        location = self.client.get("/").headers["location"]
        return_to = parse_qs(urlparse(location).query)["return_to"][0]

        r = self.client.post("/privacidad/consentimiento", data={"decision": "no", "return_to": return_to})
        self.assertEqual(r.status_code, 303)
        self.assertTrue(r.headers["location"].startswith(f"{ISSUER}/oauth/logout?"))
        self.assertEqual(self._db_count("SELECT COUNT(*) FROM sesion"), 0)
        self.assertEqual(self._db_count("SELECT COUNT(*) FROM consentimiento"), 0)

    def test_declining_closes_its_connection_and_response_is_unchanged(self):
        """BODY-PRIVACIDAD-CONEXION-1: the decline branch now takes its connection from
        comun._ctx(person_id) (the @comun._cierra_conexion_async decorator closes it), rather than
        its own unguarded db.connect()/db.close() -- same recording technique as
        tests/test_sesion_conexion_1.py uses for sesion.py's own direct-connect routes."""
        self._sign_in(return_to="/")
        location = self.client.get("/").headers["location"]
        return_to = parse_qs(urlparse(location).query)["return_to"][0]

        connect, recorders = _recording_connect()
        with mock.patch.object(db, "connect", side_effect=connect):
            r = self.client.post("/privacidad/consentimiento", data={"decision": "no", "return_to": return_to})

        self.assertTrue(recorders)
        self.assertTrue(all(rec.closed for rec in recorders))
        self.assertEqual(r.status_code, 303)
        self.assertTrue(r.headers["location"].startswith(f"{ISSUER}/oauth/logout?"))
        self.assertIn("Max-Age=0", r.headers.get("set-cookie", ""))


class ConsentTextLanguageTest(CuentaRpTestCase):
    def test_both_languages_render_the_consent_text(self):
        self._sign_in()
        conn = db.connect()
        person_id = conn.execute("SELECT id FROM person WHERE cuenta_sub = ?", (SUB,)).fetchone()["id"]

        db.set_language(conn, "es", person_id)
        r_es = self.client.get("/privacidad/consentimiento")
        self.assertEqual(r_es.status_code, 200)
        self.assertIn("Antes de empezar", r_es.text)

        db.set_language(conn, "en", person_id)
        r_en = self.client.get("/privacidad/consentimiento")
        self.assertEqual(r_en.status_code, 200)
        self.assertIn("Before we start", r_en.text)
        conn.close()


class ConsentTextNamesTheNewDataTest(unittest.TestCase):
    """BODY-CONSENTIMIENTO-V4: consentimiento.que names each activity's full detail (heart-rate
    curve, laps, zones), night minute by minute and day minute by minute, plus experiments and
    logged moments, in both catalogs."""

    def _que(self, lang: str) -> str:
        path = Path(__file__).resolve().parent.parent / "body" / "i18n" / f"{lang}.json"
        return json.loads(path.read_text(encoding="utf-8"))["privacidad.consentimiento.que"]

    def test_spanish_names_activity_detail_and_minute_by_minute(self):
        text = self._que("es")
        self.assertIn("curva de pulso", text)
        self.assertIn("vueltas", text)
        self.assertIn("zona de pulso", text)
        self.assertIn("sueño minuto a minuto", text)
        self.assertIn("pulso y estrés minuto a minuto", text)
        self.assertIn("experimento", text)
        self.assertIn("momentos", text)

    def test_english_names_activity_detail_and_minute_by_minute(self):
        text = self._que("en")
        self.assertIn("heart-rate curve", text)
        self.assertIn("laps", text)
        self.assertIn("heart-rate zone", text)
        self.assertIn("sleep minute by minute", text)
        self.assertIn("heart rate and stress minute by minute", text)
        self.assertIn("experiment", text)
        self.assertIn("moments", text)


class LocalModeNoGateTest(unittest.TestCase):
    def setUp(self):
        orig_db_path = config.DB_PATH
        self.addCleanup(lambda: setattr(config, "DB_PATH", orig_db_path))
        config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "local.db"
        conn = db.connect()
        db.init(conn)
        conn.close()
        self.client = TestClient(web.app, follow_redirects=False)

    def test_no_gate_in_local_mode(self):
        self.assertEqual(self.client.get("/").status_code, 200)

    def test_consent_routes_404_in_local_mode(self):
        self.assertEqual(self.client.get("/privacidad/consentimiento").status_code, 404)
        self.assertEqual(self.client.post("/privacidad/consentimiento").status_code, 404)


def _override_person(tc: unittest.TestCase, person_id: int) -> None:
    tc.addCleanup(web.app.dependency_overrides.clear)
    web.app.dependency_overrides[identity.current_person_id] = lambda: person_id


class ExportTest(unittest.TestCase):
    def setUp(self):
        orig_db_path = config.DB_PATH
        self.addCleanup(lambda: setattr(config, "DB_PATH", orig_db_path))
        config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "export.db"
        self.conn = db.connect()
        self.addCleanup(self.conn.close)
        db.init(self.conn)
        self.conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'B')")
        self.conn.commit()
        _override_person(self, 1)
        self.client = TestClient(web.app, follow_redirects=False)

    def test_export_has_attachment_header_and_only_this_persons_rows(self):
        db.set_metric(self.conn, "2026-11-01", "resting_hr", 55.0, "garmin", 1)
        db.set_metric(self.conn, "2026-11-01", "resting_hr", 60.0, "garmin", 2)
        gid_a = goals.propose(self.conn, 1, "A's goal", "2026-11-01", metric_key="resting_hr", direction="lower",
                              target_value=45.0, baseline_value=55.0, deadline="2027-01-01")
        goals.propose(self.conn, 2, "B's goal", "2026-11-01", metric_key="resting_hr", direction="lower",
                      target_value=45.0, baseline_value=55.0, deadline="2027-01-01")
        self.conn.execute(
            "INSERT INTO sesion (id_hash, person_id, created_at, last_seen_at, expires_at) VALUES "
            "('h1', 1, '2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00', '2099-01-01T00:00:00+00:00')"
        )
        self.conn.commit()

        r = self.client.get("/privacidad/exportar")
        self.assertEqual(r.status_code, 200)
        self.assertIn('attachment; filename="body-', r.headers["content-disposition"])

        data = json.loads(r.text)
        self.assertEqual(data["formato"], "body-export-v1")
        titles = {g["title"] for g in data["vida"]["goals"]}
        self.assertIn("A's goal", titles)
        self.assertNotIn("B's goal", titles)
        days = {d["day"] for d in data["dias"]}
        self.assertIn("2026-11-01", days)
        self.assertEqual(len(data["dias"]), 1)
        self.assertNotIn("sesion", data)

    def test_filename_carries_the_persons_local_date_not_the_hosts_utc_date(self):
        """BODY-RELOJ-BOGOTA-2 ruling 2/7: the export filename was `body-{date.today()}.json`, the
        HOST's UTC date -- a person in America/Bogota exporting between 19:00 and 23:59 their own
        time got tomorrow's date in the file name."""
        instant = datetime(2026, 3, 10, 2, 0, tzinfo=timezone.utc)  # 21:00 on the 9th in Bogota
        with mock.patch("body.fechas.datetime", **{
            "now.side_effect": lambda tz=None: instant.astimezone(tz) if tz else instant,
        }):
            r = self.client.get("/privacidad/exportar")
        self.assertEqual(r.status_code, 200)
        self.assertIn('filename="body-2026-03-09.json"', r.headers["content-disposition"])

    def test_every_person_table_is_exported_or_excepted(self):
        found = privacidad.person_tables(self.conn)
        accounted = (
            privacidad.FULLY_HANDLED_TABLES | privacidad.PARTIAL_EXPORT_TABLES | privacidad.NEVER_EXPORTED_TABLES
        )
        self.assertEqual(found, accounted)


class DunaProductosExportTest(unittest.TestCase):
    """BODY-UNA-DUNA-EXPORT-1: the "Duna ▾" menu's own `duna_productos` claim rides along in the
    account export, as a list -- never the stored JSON string -- or null when it was never read."""

    def setUp(self):
        orig_db_path = config.DB_PATH
        self.addCleanup(lambda: setattr(config, "DB_PATH", orig_db_path))
        config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "export-duna.db"
        self.conn = db.connect()
        self.addCleanup(self.conn.close)
        db.init(self.conn)
        self.conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'B')")
        self.conn.commit()
        _override_person(self, 1)
        self.client = TestClient(web.app, follow_redirects=False)

    def test_export_holds_the_list_as_a_list_not_the_stored_json_string(self):
        self.conn.execute(
            "UPDATE person SET duna_productos = ? WHERE id = ?", (json.dumps(["body", "lotes"]), 1)
        )
        self.conn.commit()
        data = json.loads(self.client.get("/privacidad/exportar").text)
        self.assertEqual(data["persona"]["duna_productos"], ["body", "lotes"])

    def test_never_read_is_null(self):
        data = json.loads(self.client.get("/privacidad/exportar").text)
        self.assertIsNone(data["persona"]["duna_productos"])

    def test_a_second_persons_list_never_appears_in_the_first_ones_export(self):
        self.conn.execute(
            "UPDATE person SET duna_productos = ? WHERE id = ?", (json.dumps(["finanzas"]), 2)
        )
        self.conn.commit()
        data = json.loads(self.client.get("/privacidad/exportar").text)
        self.assertIsNone(data["persona"]["duna_productos"])
        self.assertNotIn("finanzas", json.dumps(data))


class GarminExportDeleteTest(unittest.TestCase):
    """BODY-GARMIN-HOST-1: garmin_cuenta is a partial-export table (connected-since date only,
    never the ciphertext) and the generic delete-all removes it."""

    def setUp(self):
        orig_db_path = config.DB_PATH
        self.addCleanup(lambda: setattr(config, "DB_PATH", orig_db_path))
        config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "garmin.db"
        self.conn = db.connect()
        self.addCleanup(self.conn.close)
        db.init(self.conn)

    def _insert_row(self):
        self.conn.execute(
            "INSERT INTO garmin_cuenta (person_id, token_cifrado, nonce, conectado_en) VALUES "
            "(1, ?, ?, '2026-11-01T00:00:00+00:00')",
            (b"not-a-real-ciphertext-marker", b"\x00" * 12),
        )
        self.conn.commit()

    def test_export_shows_connected_date_never_the_ciphertext(self):
        self._insert_row()
        data = privacidad.export_person(self.conn, 1)
        self.assertEqual(data["garmin"], {"conectado_desde": "2026-11-01T00:00:00+00:00"})
        self.assertNotIn("not-a-real-ciphertext-marker", json.dumps(data))

    def test_export_with_no_garmin_row_is_none(self):
        data = privacidad.export_person(self.conn, 1)
        self.assertIsNone(data["garmin"])

    def test_delete_all_removes_the_garmin_row(self):
        self._insert_row()
        privacidad.delete_person(self.conn, 1)
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) FROM garmin_cuenta WHERE person_id = 1").fetchone()[0], 0
        )


class ActividadEstadoSesionExportDeleteTest(unittest.TestCase):
    """BODY-ENTRENO-EN-VIVO-1 ruling 6: activity's own export (a plain `SELECT * FROM activity`)
    and delete-all (a plain `DELETE FROM activity WHERE person_id = ?`) are both already generic
    -- estado_sesion/plan_id ride through with no registry or query change, proven here for an
    `en_curso` row specifically (the one state every reader elsewhere in this slice refuses to
    show, but the person's own export/delete-all still carries in full -- an honest copy of
    everything that is theirs, never filtered by state)."""

    def setUp(self):
        orig_db_path = config.DB_PATH
        self.addCleanup(lambda: setattr(config, "DB_PATH", orig_db_path))
        config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "activity-en-vivo.db"
        self.conn = db.connect()
        self.addCleanup(self.conn.close)
        db.init(self.conn)
        self.conn.commit()

    def test_export_carries_estado_sesion_and_plan_id(self):
        sesion = db.empezar_sesion_en_vivo(self.conn, 1, datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc),
                                            tipo="strength_training", nombre="Fuerza en vivo")
        data = privacidad.export_person(self.conn, 1)
        fila = next(a for a in data["actividades"] if a["source_id"] == sesion["source_id"])
        self.assertEqual(fila["estado_sesion"], "en_curso")
        self.assertIsNone(fila["plan_id"])

    def test_delete_all_removes_an_en_curso_row(self):
        db.empezar_sesion_en_vivo(self.conn, 1, datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc),
                                   tipo="strength_training", nombre="Fuerza en vivo")
        privacidad.delete_person(self.conn, 1)
        self.assertEqual(
            self.conn.execute(
                "SELECT COUNT(*) FROM activity WHERE person_id = 1 AND estado_sesion = 'en_curso'"
            ).fetchone()[0], 0,
        )


class DespensaLlaveExportDeleteTest(unittest.TestCase):
    """BODY-DESPENSA-LLAVE-1 ruling 6: despensa_llave is a partial-export table (whether a key is
    saved, its estado and its guardada_en date -- never llave_cifrada/nonce) and the generic
    delete-all removes it."""

    def setUp(self):
        orig_db_path = config.DB_PATH
        self.addCleanup(lambda: setattr(config, "DB_PATH", orig_db_path))
        config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "despensa.db"
        self.conn = db.connect()
        self.addCleanup(self.conn.close)
        db.init(self.conn)
        self.conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'B')")
        self.conn.commit()

    def _insert_row(self, person_id: int, estado: str = "conectada"):
        self.conn.execute(
            "INSERT INTO despensa_llave (person_id, llave_cifrada, nonce, guardada_en, estado) VALUES "
            "(?, ?, ?, '2026-11-29T00:00:00+00:00', ?)",
            (person_id, b"not-a-real-ciphertext-marker", b"\x00" * 12, estado),
        )
        self.conn.commit()

    def test_export_shows_estado_and_date_never_the_ciphertext(self):
        self._insert_row(1, "conectada")
        data = privacidad.export_person(self.conn, 1)
        self.assertEqual(data["despensa"], {"conectada": True, "estado": "conectada",
                                             "guardada_en": "2026-11-29T00:00:00+00:00", "nivel": None})
        self.assertNotIn("not-a-real-ciphertext-marker", json.dumps(data))

    def test_export_shows_nivel(self):
        self._insert_row(1, "conectada")
        self.conn.execute("UPDATE despensa_llave SET nivel = 'lectura' WHERE person_id = 1")
        self.conn.commit()
        data = privacidad.export_person(self.conn, 1)
        self.assertEqual(data["despensa"]["nivel"], "lectura")

    def test_export_not_connected_state_is_conectada_false(self):
        self._insert_row(1, "rechazada")
        data = privacidad.export_person(self.conn, 1)
        self.assertFalse(data["despensa"]["conectada"])
        self.assertEqual(data["despensa"]["estado"], "rechazada")

    def test_export_with_no_row_is_none(self):
        data = privacidad.export_person(self.conn, 1)
        self.assertIsNone(data["despensa"])

    def test_delete_all_removes_the_row(self):
        self._insert_row(1)
        privacidad.delete_person(self.conn, 1)
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) FROM despensa_llave WHERE person_id = 1").fetchone()[0], 0
        )

    def test_two_people_never_mix(self):
        self._insert_row(1, "conectada")
        self._insert_row(2, "rechazada")
        data_a = privacidad.export_person(self.conn, 1)
        data_b = privacidad.export_person(self.conn, 2)
        self.assertEqual(data_a["despensa"]["estado"], "conectada")
        self.assertEqual(data_b["despensa"]["estado"], "rechazada")
        privacidad.delete_person(self.conn, 1)
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) FROM despensa_llave WHERE person_id = 2").fetchone()[0], 1
        )


class DispositivoExportDeleteTest(unittest.TestCase):
    """BODY-DISPOSITIVO-1: dispositivo is a partial-export table (name, scopes, dates -- never
    token_hash) and the generic delete-all removes it."""

    def setUp(self):
        orig_db_path = config.DB_PATH
        self.addCleanup(lambda: setattr(config, "DB_PATH", orig_db_path))
        config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "dispositivo.db"
        self.conn = db.connect()
        self.addCleanup(self.conn.close)
        db.init(self.conn)

    def test_export_has_the_fields_but_never_token_hash(self):
        key = dispositivo.crear(self.conn, 1, "PC de prueba", {"turnos:subir"})
        data = privacidad.export_person(self.conn, 1)
        self.assertEqual(len(data["dispositivos"]), 1)
        row = data["dispositivos"][0]
        self.assertEqual(row["nombre"], "PC de prueba")
        self.assertEqual(set(row), {"nombre", "alcances", "creado_en", "usado_en"})
        self.assertNotIn(key, json.dumps(data))
        self.assertNotIn("token_hash", json.dumps(data))

    def test_delete_all_removes_the_dispositivo_rows(self):
        dispositivo.crear(self.conn, 1, "PC de prueba", {"turnos:subir"})
        privacidad.delete_person(self.conn, 1)
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) FROM dispositivo WHERE person_id = 1").fetchone()[0], 0
        )


class AsistenteExportDeleteTest(unittest.TestCase):
    """BODY-ASISTENTE-PROVEEDOR-1: conversations, their messages, usage rows and the per-person
    ceiling override are FULLY exported and deleted -- invented demo content only, no real figures."""

    def setUp(self):
        orig_db_path = config.DB_PATH
        self.addCleanup(lambda: setattr(config, "DB_PATH", orig_db_path))
        config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "asistente.db"
        self.conn = db.connect()
        self.addCleanup(self.conn.close)
        db.init(self.conn)

    def _seed(self):
        cid = agente_conversacion.crear(self.conn, 1, "Mi conversación")
        agente_conversacion.agregar_mensaje(self.conn, cid, 1, "usuario",
                                            [{"tipo": "texto", "texto": "¿cómo dormí anoche?"}])
        agente_conversacion.agregar_mensaje(self.conn, cid, 1, "asistente",
                                            [{"tipo": "texto", "texto": "dormiste bien"}])
        agente_uso.registrar(self.conn, 1, "anthropic", "claude-sonnet-5-5", Uso(entrada=10, salida=4), 1,
                             "texto", None)
        self.conn.execute(
            "INSERT INTO tope_agente (person_id, diario_micro_usd, conteo_diario) VALUES (1, 500000, 50)"
        )
        self.conn.commit()
        return cid

    def test_export_includes_the_conversation_and_usage_counts(self):
        self._seed()
        data = privacidad.export_person(self.conn, 1)
        self.assertEqual(len(data["asistente"]["conversaciones"]), 1)
        self.assertEqual(data["asistente"]["conversaciones"][0]["titulo"], "Mi conversación")
        self.assertEqual(len(data["asistente"]["mensajes"]), 2)
        self.assertEqual(len(data["asistente"]["uso"]), 1)
        self.assertEqual(data["asistente"]["uso"][0]["entrada"], 10)
        self.assertEqual(data["asistente"]["tope"], {"diario_micro_usd": 500000, "conteo_diario": 50})

    def test_export_of_another_person_does_not_see_these_rows(self):
        self._seed()
        self.conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'B')")
        self.conn.commit()
        data = privacidad.export_person(self.conn, 2)
        self.assertEqual(data["asistente"]["conversaciones"], [])
        self.assertEqual(data["asistente"]["mensajes"], [])
        self.assertEqual(data["asistente"]["uso"], [])
        self.assertIsNone(data["asistente"]["tope"])

    def test_delete_all_removes_the_conversation_messages_usage_and_tope(self):
        cid = self._seed()
        privacidad.delete_person(self.conn, 1)
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) FROM conversacion_agente WHERE person_id = 1").fetchone()[0], 0
        )
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) FROM mensaje_agente WHERE conversacion_id = ?", (cid,)).fetchone()[0],
            0,
        )
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) FROM uso_agente WHERE person_id = 1").fetchone()[0], 0
        )
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) FROM tope_agente WHERE person_id = 1").fetchone()[0], 0
        )


class AgenteAdjuntoExportDeleteTest(unittest.TestCase):
    """BODY-AGENTE-ADJUNTOS-1 ruling 4: an attached image stores inside `mensaje_agente`'s own
    `contenido_json`, the same column AsistenteExportDeleteTest's own export/delete already cover
    for a text-only message -- this only confirms the "imagen" block itself (its base64 bytes, not
    just the surrounding row) travels with export and is gone after delete, since that block is new
    with this slice. A tiny invented PNG, never a real photo."""

    _TINY_PNG_B64 = (
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUAIacCr8kAAAAASUVORK5CYII="
    )

    def setUp(self):
        orig_db_path = config.DB_PATH
        self.addCleanup(lambda: setattr(config, "DB_PATH", orig_db_path))
        config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "adjunto.db"
        self.conn = db.connect()
        self.addCleanup(self.conn.close)
        db.init(self.conn)

    def _seed(self):
        cid = agente_conversacion.crear(self.conn, 1, "Mi conversación")
        agente_conversacion.agregar_mensaje(
            self.conn, cid, 1, "usuario",
            [{"tipo": "texto", "texto": "¿qué es esto?"},
             {"tipo": "imagen", "media_type": "image/png", "datos_b64": self._TINY_PNG_B64}],
        )
        self.conn.commit()
        return cid

    def test_export_carries_the_attached_images_own_base64_bytes(self):
        self._seed()
        data = privacidad.export_person(self.conn, 1)
        bloques = data["asistente"]["mensajes"][0]["contenido_json"]
        self.assertIn(self._TINY_PNG_B64, bloques)

    def test_delete_all_leaves_no_message_behind(self):
        cid = self._seed()
        privacidad.delete_person(self.conn, 1)
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) FROM mensaje_agente WHERE conversacion_id = ?", (cid,)).fetchone()[0],
            0,
        )


class PropuestaExportDeleteTest(unittest.TestCase):
    """BODY-ASISTENTE-PROPUESTAS-1: a proposal record is FULLY exported and deleted -- invented
    demo content only, no real figures."""

    def setUp(self):
        orig_db_path = config.DB_PATH
        self.addCleanup(lambda: setattr(config, "DB_PATH", orig_db_path))
        config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "propuesta.db"
        self.conn = db.connect()
        self.addCleanup(self.conn.close)
        db.init(self.conn)

    def _seed(self):
        cid = agente_conversacion.crear(self.conn, 1, "Mi conversación")
        registro = agente_propuestas.crear(self.conn, 1, cid, "proponer_idioma", {"lang": "en"},
                                           antes={"lang": "es"})
        return registro["id"]

    def test_export_includes_the_proposal(self):
        pid = self._seed()
        data = privacidad.export_person(self.conn, 1)
        self.assertEqual(len(data["asistente"]["propuestas"]), 1)
        self.assertEqual(data["asistente"]["propuestas"][0]["id"], pid)
        self.assertEqual(data["asistente"]["propuestas"][0]["accion"], "proponer_idioma")

    def test_export_of_another_person_does_not_see_this_row(self):
        self._seed()
        self.conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'B')")
        self.conn.commit()
        data = privacidad.export_person(self.conn, 2)
        self.assertEqual(data["asistente"]["propuestas"], [])

    def test_delete_all_removes_the_proposal(self):
        self._seed()
        privacidad.delete_person(self.conn, 1)
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) FROM propuesta_agente WHERE person_id = 1").fetchone()[0], 0
        )

    def test_delete_all_removes_a_proposal_pointing_at_a_deleted_goal(self):
        gid = goals.propose(self.conn, 1, "Meta", "2026-10-01", metric_key="resting_hr", direction="lower",
                            target_value=50.0, baseline_value=60.0, deadline="2026-12-01")
        cid = agente_conversacion.crear(self.conn, 1)
        agente_propuestas.crear(self.conn, 1, cid, "proponer_cambio_meta", {"target_value": 48.0},
                                objetivo_id=gid, antes={"target_value": 50.0})
        privacidad.delete_person(self.conn, 1)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM propuesta_agente").fetchone()[0], 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM goal WHERE id = ?", (gid,)).fetchone()[0], 0)


class DespertarCorreccionExportDeleteTest(unittest.TestCase):
    """BODY-DESPERTAR-REAL-4 ruling 1: the person's own correction to one night is FULLY exported,
    beside Garmin's own sleep, and fully deleted -- Garmin's own sleep_session row untouched
    either way, invented demo content only."""

    def setUp(self):
        orig_db_path = config.DB_PATH
        self.addCleanup(lambda: setattr(config, "DB_PATH", orig_db_path))
        config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "despertar.db"
        self.conn = db.connect()
        self.addCleanup(self.conn.close)
        db.init(self.conn)
        self.conn.execute(
            "INSERT INTO sleep_session (person_id, day, start_local, end_local) VALUES "
            "(1, '2026-11-17', '2026-11-16T23:00:00', '2026-11-17T06:00:00')"
        )
        self.conn.commit()

    def test_despertar_correccion_is_a_fully_handled_table(self):
        self.assertIn("despertar_correccion", privacidad.FULLY_HANDLED_TABLES)

    def test_export_includes_the_correction_beside_the_sleep(self):
        db.guardar_despertar_correccion(self.conn, 1, "2026-11-17", "levantado", "06:45",
                                        "despertar-real-v1", "asistente")
        data = privacidad.export_person(self.conn, 1)
        self.assertEqual(len(data["despertar_correcciones"]), 1)
        row = data["despertar_correcciones"][0]
        self.assertEqual((row["day"], row["tipo"], row["hora_local"], row["origen"], row["dia_offset"]),
                         ("2026-11-17", "levantado", "06:45", "asistente", 0))
        self.assertEqual(len(data["sueno"]), 1)  # Garmin's own row, still there, untouched

    def test_export_includes_a_dormido_corrections_own_dia_offset(self):
        """BODY-SUENO-INICIO-2 ruling 7: `dia_offset` never silently drops on export."""
        db.guardar_despertar_correccion(self.conn, 1, "2026-11-17", "dormido", "20:30",
                                        "despertar-real-v3", "asistente", dia_offset=-1)
        data = privacidad.export_person(self.conn, 1)
        row = data["despertar_correcciones"][0]
        self.assertEqual((row["tipo"], row["hora_local"], row["dia_offset"]), ("dormido", "20:30", -1))

    def test_export_of_another_person_sees_nothing(self):
        db.guardar_despertar_correccion(self.conn, 1, "2026-11-17", "levantado", "06:45",
                                        "despertar-real-v1", "asistente")
        self.conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'B')")
        self.conn.commit()
        data = privacidad.export_person(self.conn, 2)
        self.assertEqual(data["despertar_correcciones"], [])

    def test_export_includes_both_kinds_when_both_exist(self):
        """BODY-DESPERTAR-REAL-6A-R2 ruling 1: a morning can hold BOTH a sueno and a levantado
        row -- both exported, both deleted."""
        db.guardar_despertar_correccion(self.conn, 1, "2026-11-17", "sueno", "06:20",
                                        "despertar-real-v2", "persona")
        db.guardar_despertar_correccion(self.conn, 1, "2026-11-17", "levantado", "06:45",
                                        "despertar-real-v2", "asistente")
        data = privacidad.export_person(self.conn, 1)
        self.assertEqual(len(data["despertar_correcciones"]), 2)
        tipos = {row["tipo"] for row in data["despertar_correcciones"]}
        self.assertEqual(tipos, {"sueno", "levantado"})
        privacidad.delete_person(self.conn, 1)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM despertar_correccion").fetchone()[0], 0)

    def test_saving_the_correction_never_touches_garmins_sleep_row(self):
        antes = dict(self.conn.execute("SELECT * FROM sleep_session WHERE person_id = 1").fetchone())
        db.guardar_despertar_correccion(self.conn, 1, "2026-11-17", "levantado", "06:45",
                                        "despertar-real-v1", "asistente")
        despues = dict(self.conn.execute("SELECT * FROM sleep_session WHERE person_id = 1").fetchone())
        self.assertEqual(antes, despues)

    def test_delete_all_removes_the_correction(self):
        db.guardar_despertar_correccion(self.conn, 1, "2026-11-17", "levantado", "06:45",
                                        "despertar-real-v1", "asistente")
        privacidad.delete_person(self.conn, 1)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM despertar_correccion").fetchone()[0], 0)


class PeriodExportDeleteTest(unittest.TestCase):
    """BODY-PERIODO-1: a marked period (illness, travel, injury) is FULLY exported, with its own
    note, and fully deleted -- invented demo content only, no real figures."""

    def setUp(self):
        orig_db_path = config.DB_PATH
        self.addCleanup(lambda: setattr(config, "DB_PATH", orig_db_path))
        config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "periodo.db"
        self.conn = db.connect()
        self.addCleanup(self.conn.close)
        db.init(self.conn)

    def test_period_is_a_fully_handled_table(self):
        self.assertIn("period", privacidad.FULLY_HANDLED_TABLES)

    def test_export_includes_the_period_and_its_note(self):
        db.crear_periodo(self.conn, 1, "malestar", "2026-11-01", "2026-11-03", "gripe")
        self.conn.commit()
        data = privacidad.export_person(self.conn, 1)
        self.assertEqual(len(data["periodos"]), 1)
        row = data["periodos"][0]
        self.assertEqual((row["kind"], row["start_day"], row["end_day"], row["note"]),
                         ("malestar", "2026-11-01", "2026-11-03", "gripe"))

    def test_export_of_another_person_sees_nothing(self):
        db.crear_periodo(self.conn, 1, "malestar", "2026-11-01", "2026-11-03", "gripe")
        self.conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'B')")
        self.conn.commit()
        data = privacidad.export_person(self.conn, 2)
        self.assertEqual(data["periodos"], [])

    def test_export_includes_zonas(self):
        # BODY-LESION-ZONA-1 ruling 5.
        db.crear_periodo(self.conn, 1, "lesion", "2026-11-01", None, zonas=["hombro"])
        self.conn.commit()
        data = privacidad.export_person(self.conn, 1)
        self.assertEqual(json.loads(data["periodos"][0]["zonas"]), ["hombro"])

    def test_export_shows_no_zonas_as_null(self):
        db.crear_periodo(self.conn, 1, "malestar", "2026-11-01", "2026-11-03")
        self.conn.commit()
        data = privacidad.export_person(self.conn, 1)
        self.assertIsNone(data["periodos"][0]["zonas"])

    def test_delete_all_removes_the_period(self):
        db.crear_periodo(self.conn, 1, "viaje", "2026-11-01", note="secreto")
        self.conn.commit()
        privacidad.delete_person(self.conn, 1)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM period").fetchone()[0], 0)


class EntrenoDolorExportDeleteTest(unittest.TestCase):
    """BODY-PLAN-FASES-5: entreno_dolor is a PARTIAL-export table -- every number and the exercise/
    zona naming it export, `movimiento` (the person's own words) never does -- and delete-all
    removes every row. Invented demo content only, no real figures."""

    def setUp(self):
        orig_db_path = config.DB_PATH
        self.addCleanup(lambda: setattr(config, "DB_PATH", orig_db_path))
        config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "dolor.db"
        self.conn = db.connect()
        self.addCleanup(self.conn.close)
        db.init(self.conn)

    def test_entreno_dolor_is_a_partial_export_table(self):
        self.assertIn("entreno_dolor", privacidad.PARTIAL_EXPORT_TABLES)

    def test_export_includes_the_numbers_never_the_movement_words(self):
        db.registrar_dolor_entreno(self.conn, 1, "2026-11-17", "garmin", "s1", [
            {"ejercicio": "press militar", "zona": "hombro", "dolor_durante": 3, "dolor_despues": 2,
             "movimiento": "al bajar la barra, palabras del dueño de los datos"},
        ])
        self.conn.commit()
        data = privacidad.export_person(self.conn, 1)
        self.assertEqual(len(data["dolor_entreno"]), 1)
        row = data["dolor_entreno"][0]
        self.assertEqual((row["ejercicio"], row["zona"], row["dolor_durante"], row["dolor_despues"]),
                          ("press militar", "hombro", 3, 2))
        self.assertNotIn("movimiento", row)
        self.assertNotIn("al bajar la barra", json.dumps(data))

    def test_export_of_another_person_sees_nothing(self):
        db.registrar_dolor_entreno(self.conn, 1, "2026-11-17", "garmin", "s1", [
            {"ejercicio": "press militar", "zona": "hombro", "dolor_durante": 3, "dolor_despues": 2,
             "movimiento": None},
        ])
        self.conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'B')")
        self.conn.commit()
        data = privacidad.export_person(self.conn, 2)
        self.assertEqual(data["dolor_entreno"], [])

    def test_delete_all_removes_every_row(self):
        db.registrar_dolor_entreno(self.conn, 1, "2026-11-17", "garmin", "s1", [
            {"ejercicio": "press militar", "zona": "hombro", "dolor_durante": 3, "dolor_despues": 2,
             "movimiento": "secreto"},
        ])
        self.conn.commit()
        privacidad.delete_person(self.conn, 1)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM entreno_dolor").fetchone()[0], 0)


class CheckinSesionExportDeleteTest(unittest.TestCase):
    """BODY-PARTIDO-2: set_pregunta and set_pregunta_respuesta are FULLY-exported tables;
    set_pregunta_item carries no literal person_id (reached through set_pregunta_id, like habit)
    and is exported/deleted by hand -- all three go on delete-all. Invented demo content only."""

    def setUp(self):
        orig_db_path = config.DB_PATH
        self.addCleanup(lambda: setattr(config, "DB_PATH", orig_db_path))
        config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "checkin_sesion.db"
        self.conn = db.connect()
        self.addCleanup(self.conn.close)
        db.init(self.conn)

    def _seed(self, person_id: int) -> None:
        db.guardar_set_pregunta(self.conn, person_id, "other", "zz-baloncesto", [
            {"clave": "sensacion", "tipo_pregunta": "escala",
             "texto": "checkin_sesion.pregunta.sensacion", "opciones": None},
        ])
        db.registrar_respuestas_sesion(self.conn, person_id, "garmin", "s1", {"sensacion": "4"})
        self.conn.commit()

    def test_set_pregunta_and_respuesta_are_fully_handled_tables(self):
        self.assertIn("set_pregunta", privacidad.FULLY_HANDLED_TABLES)
        self.assertIn("set_pregunta_respuesta", privacidad.FULLY_HANDLED_TABLES)
        self.assertNotIn("set_pregunta_item", privacidad.FULLY_HANDLED_TABLES)

    def test_export_includes_the_set_its_item_and_the_answer(self):
        self._seed(1)
        data = privacidad.export_person(self.conn, 1)
        self.assertEqual(len(data["checkin_sesion"]["sets"]), 1)
        self.assertEqual(data["checkin_sesion"]["items"][0]["clave"], "sensacion")
        self.assertEqual(data["checkin_sesion"]["respuestas"],
                          [{"sets_source": "garmin", "sets_source_id": "s1", "pregunta_clave": "sensacion",
                            "valor": "4", "creado_en": data["checkin_sesion"]["respuestas"][0]["creado_en"],
                            "actualizado_en": data["checkin_sesion"]["respuestas"][0]["actualizado_en"]}])

    def test_export_of_another_person_sees_nothing(self):
        self._seed(1)
        self.conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'B')")
        self.conn.commit()
        data = privacidad.export_person(self.conn, 2)
        self.assertEqual(data["checkin_sesion"], {"sets": [], "items": [], "respuestas": []})

    def test_delete_all_removes_every_row(self):
        self._seed(1)
        privacidad.delete_person(self.conn, 1)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM set_pregunta").fetchone()[0], 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM set_pregunta_item").fetchone()[0], 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM set_pregunta_respuesta").fetchone()[0], 0)


class NutrientTargetExportDeleteTest(unittest.TestCase):
    """BODY-NUTRIENTE-OBJETIVO-1: a daily nutrient target is FULLY exported and fully deleted --
    invented demo amounts only, no real figures."""

    def setUp(self):
        orig_db_path = config.DB_PATH
        self.addCleanup(lambda: setattr(config, "DB_PATH", orig_db_path))
        config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "nutriente.db"
        self.conn = db.connect()
        self.addCleanup(self.conn.close)
        db.init(self.conn)

    def test_nutrient_target_is_a_fully_handled_table(self):
        self.assertIn("nutrient_target", privacidad.FULLY_HANDLED_TABLES)

    def test_export_includes_the_target(self):
        db.set_nutrient_target(self.conn, 1, "protein_g", "2026-11-01", "per_kg", 1.6, "al_menos")
        self.conn.commit()
        data = privacidad.export_person(self.conn, 1)
        self.assertEqual(len(data["objetivos_nutriente"]), 1)
        row = data["objetivos_nutriente"][0]
        self.assertEqual((row["metric_key"], row["start_day"], row["kind"], row["amount"], row["sentido"]),
                         ("protein_g", "2026-11-01", "per_kg", 1.6, "al_menos"))

    def test_export_of_another_person_sees_nothing(self):
        db.set_nutrient_target(self.conn, 1, "protein_g", "2026-11-01", "per_kg", 1.6, "al_menos")
        self.conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'B')")
        self.conn.commit()
        data = privacidad.export_person(self.conn, 2)
        self.assertEqual(data["objetivos_nutriente"], [])

    def test_delete_all_removes_the_target(self):
        db.set_nutrient_target(self.conn, 1, "caffeine_mg", "2026-11-01", "absolute", 400.0, "como_maximo")
        self.conn.commit()
        privacidad.delete_person(self.conn, 1)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM nutrient_target").fetchone()[0], 0)


class RecuperacionExportDeleteTest(unittest.TestCase):
    """BODY-RECUPERACION-1: a derived recovery-after-training row is FULLY exported and deleted --
    invented demo content only, no real figures."""

    def setUp(self):
        orig_db_path = config.DB_PATH
        self.addCleanup(lambda: setattr(config, "DB_PATH", orig_db_path))
        config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "recuperacion.db"
        self.conn = db.connect()
        self.addCleanup(self.conn.close)
        db.init(self.conn)
        self.conn.execute(
            "INSERT INTO activity (person_id, source, source_id, day, start_local, duration_s, avg_hr) "
            "VALUES (1, 'garmin', 'act-1', '2026-11-01', '2026-11-01T18:00:00', 1800, 130)"
        )
        self.conn.execute(
            "INSERT INTO recuperacion_actividad (person_id, activity_source, activity_source_id, "
            "modelo_version, minutos, motivo, computed_at) VALUES "
            "(1, 'garmin', 'act-1', 'recuperacion-v1', 22, NULL, '2026-11-02T00:00:00+00:00')"
        )
        self.conn.commit()

    def test_recuperacion_actividad_is_a_fully_handled_table(self):
        self.assertIn("recuperacion_actividad", privacidad.FULLY_HANDLED_TABLES)

    def test_export_includes_the_row(self):
        data = privacidad.export_person(self.conn, 1)
        self.assertEqual(len(data["recuperacion_actividades"]), 1)
        row = data["recuperacion_actividades"][0]
        self.assertEqual((row["activity_source_id"], row["modelo_version"], row["minutos"]),
                         ("act-1", "recuperacion-v1", 22))

    def test_export_of_another_person_sees_nothing(self):
        self.conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'B')")
        self.conn.commit()
        data = privacidad.export_person(self.conn, 2)
        self.assertEqual(data["recuperacion_actividades"], [])

    def test_delete_all_removes_the_row(self):
        privacidad.delete_person(self.conn, 1)
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) FROM recuperacion_actividad").fetchone()[0], 0
        )


class TurnoFcExportDeleteTest(unittest.TestCase):
    """BODY-TURNO-FC-1: a derived shift-heart-rate row is FULLY exported and deleted -- invented
    demo content only, no real figures."""

    def setUp(self):
        orig_db_path = config.DB_PATH
        self.addCleanup(lambda: setattr(config, "DB_PATH", orig_db_path))
        config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "turno_fc.db"
        self.conn = db.connect()
        self.addCleanup(self.conn.close)
        db.init(self.conn)
        self.conn.execute(
            "INSERT INTO turno_fc (person_id, day, kind, modelo_version, fc_mediana, estres_mediana, "
            "bajo_usual_pct, referencia_fc, cobertura, motivo, computed_at) VALUES "
            "(1, '2026-11-01', 'morning', 'turno-fc-v1', 60.0, 22.0, 70, 70.0, 0.95, NULL, "
            "'2026-11-02T00:00:00+00:00')"
        )
        self.conn.commit()

    def test_turno_fc_is_a_fully_handled_table(self):
        self.assertIn("turno_fc", privacidad.FULLY_HANDLED_TABLES)

    def test_export_includes_the_row(self):
        data = privacidad.export_person(self.conn, 1)
        self.assertEqual(len(data["turno_fc"]), 1)
        row = data["turno_fc"][0]
        self.assertEqual((row["day"], row["kind"], row["modelo_version"], row["fc_mediana"]),
                         ("2026-11-01", "morning", "turno-fc-v1", 60.0))

    def test_export_of_another_person_sees_nothing(self):
        self.conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'B')")
        self.conn.commit()
        data = privacidad.export_person(self.conn, 2)
        self.assertEqual(data["turno_fc"], [])

    def test_delete_all_removes_the_row(self):
        privacidad.delete_person(self.conn, 1)
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) FROM turno_fc").fetchone()[0], 0
        )


class EscrituraExternaExportDeleteTest(unittest.TestCase):
    """BODY-HOGAR-REGISTRAR-IDEMPOTENTE-1 ruling 3: an outside writer's own idempotency key is
    FULLY exported and deleted (before propuesta_agente, since it references that row) -- invented
    demo content only, no real figures."""

    def setUp(self):
        orig_db_path = config.DB_PATH
        self.addCleanup(lambda: setattr(config, "DB_PATH", orig_db_path))
        config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "escritura_externa.db"
        self.conn = db.connect()
        self.addCleanup(self.conn.close)
        db.init(self.conn)
        conv_id = agente_conversacion.crear(self.conn, 1, titulo="Chat Hogar", origen="hogar")
        registro = agente_propuestas.crear(self.conn, 1, conv_id, "registrar_comida",
                                            {"descripcion": "Arroz"})
        self.propuesta_id = registro["id"]
        db.registrar_escritura_externa(self.conn, 1, "hogar", "zz-ref-1", "registrar_comida",
                                        self.propuesta_id)

    def test_escritura_externa_is_a_fully_handled_table(self):
        self.assertIn("escritura_externa", privacidad.FULLY_HANDLED_TABLES)

    def test_export_includes_the_row(self):
        data = privacidad.export_person(self.conn, 1)
        self.assertEqual(len(data["asistente"]["escrituras_externas"]), 1)
        row = data["asistente"]["escrituras_externas"][0]
        self.assertEqual((row["origen"], row["ref"], row["herramienta"], row["propuesta_id"]),
                         ("hogar", "zz-ref-1", "registrar_comida", self.propuesta_id))

    def test_export_of_another_person_sees_nothing(self):
        self.conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'B')")
        self.conn.commit()
        data = privacidad.export_person(self.conn, 2)
        self.assertEqual(data["asistente"]["escrituras_externas"], [])

    def test_delete_all_removes_the_row(self):
        privacidad.delete_person(self.conn, 1)
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) FROM escritura_externa").fetchone()[0], 0
        )


class CompartidoExportDeleteTest(unittest.TestCase):
    """BODY-HOGAR-COMPARTIR-1: a person's own shares (including withdrawn ones) are FULLY exported
    and deleted -- the metric key and the share's own dates only, never a health figure."""

    def setUp(self):
        orig_db_path = config.DB_PATH
        self.addCleanup(lambda: setattr(config, "DB_PATH", orig_db_path))
        config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "compartido.db"
        self.conn = db.connect()
        self.addCleanup(self.conn.close)
        db.init(self.conn)
        self.conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'B')")
        self.conn.executemany(
            "INSERT INTO hogar_miembro (person_id, hogar_id, actualizado_at) VALUES (?, ?, '2026-01-01T00:00:00+00:00')",
            [(1, "h-1"), (2, "h-1")])
        self.conn.commit()

    def test_export_includes_metric_key_and_dates_never_a_figure(self):
        compartir.compartir(self.conn, 1, "resting_hr")
        data = privacidad.export_person(self.conn, 1)
        self.assertEqual(len(data["figuras_compartidas"]), 1)
        row = data["figuras_compartidas"][0]
        self.assertEqual(row["metric_key"], "resting_hr")
        self.assertIsNone(row["withdrawn_at"])
        self.assertEqual(set(row), {"metric_key", "hogar_id", "shared_at", "withdrawn_at"})

    def test_export_keeps_a_withdrawn_row_as_history(self):
        compartir.compartir(self.conn, 1, "resting_hr")
        compartir.retirar(self.conn, 1, "resting_hr")
        data = privacidad.export_person(self.conn, 1)
        self.assertEqual(len(data["figuras_compartidas"]), 1)
        self.assertIsNotNone(data["figuras_compartidas"][0]["withdrawn_at"])

    def test_delete_all_removes_the_rows(self):
        compartir.compartir(self.conn, 1, "resting_hr")
        privacidad.delete_person(self.conn, 1)
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) FROM figura_compartida WHERE person_id = 1").fetchone()[0], 0
        )


class ComidaCompartidaExportDeleteTest(unittest.TestCase):
    """BODY-COMIDA-COMPARTIDA-1 ruling 6: a shared meal's parent link, this person's own portion
    rows and their consent are FULLY exported and deleted; an applied portion that belongs to
    someone else keeps its own comida and only loses the link back to the parent."""

    def setUp(self):
        orig_db_path = config.DB_PATH
        self.addCleanup(lambda: setattr(config, "DB_PATH", orig_db_path))
        config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "comida_compartida.db"
        self.conn = db.connect()
        self.addCleanup(self.conn.close)
        db.init(self.conn)
        self.conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'B')")
        self.conn.executemany(
            "INSERT INTO hogar_miembro (person_id, hogar_id, actualizado_at) VALUES (?, ?, '2026-01-01T00:00:00+00:00')",
            [(1, "h-1"), (2, "h-1")])
        self.conn.commit()
        compartir.activar_recibir_comidas(self.conn, 2)

    def _compartir(self):
        return cc.compartir_comida(
            self.conn, 1, day="2026-11-10", descripcion="pollo con arroz",
            comensales=[{"person_id": 1, "nutrientes": {"protein_g": 30.0}},
                        {"person_id": 2, "nutrientes": {"protein_g": 15.0}}],
            origen="body")

    def test_consent_is_a_fully_handled_table(self):
        self.assertIn("consentimiento_comida_compartida", privacidad.FULLY_HANDLED_TABLES)
        self.assertIn("comida_compartida_porcion", privacidad.FULLY_HANDLED_TABLES)

    def test_export_includes_the_authors_parent_link(self):
        self._compartir()
        data = privacidad.export_person(self.conn, 1)
        self.assertEqual(len(data["comidas_compartidas_mias"]), 1)
        self.assertEqual(data["comidas_compartidas_mias"][0]["day"], "2026-11-10")

    def test_export_includes_this_persons_own_portion_never_someone_elses(self):
        self._compartir()
        data = privacidad.export_person(self.conn, 2)
        self.assertEqual(len(data["comidas_compartidas_porciones"]), 1)
        self.assertEqual(json.loads(data["comidas_compartidas_porciones"][0]["nutrientes"]),
                          {"protein_g": 15.0})
        self.assertEqual(data["comidas_compartidas_mias"], [])

    def test_export_includes_the_consent(self):
        data = privacidad.export_person(self.conn, 2)
        self.assertTrue(any(
            row["withdrawn_at"] is None for row in data["consentimiento_comidas_compartidas"]))

    def test_delete_all_removes_the_authors_own_rows(self):
        self._compartir()
        privacidad.delete_person(self.conn, 1)
        self.assertEqual(
            self.conn.execute(
                "SELECT COUNT(*) FROM comida_compartida WHERE autor_person_id = 1").fetchone()[0], 0)

    def test_delete_all_of_the_author_keeps_the_other_eaters_already_applied_comida(self):
        self._compartir()
        porcion_id = self.conn.execute(
            "SELECT id FROM comida_compartida_porcion WHERE person_id = 2").fetchone()["id"]
        cc.aplicar_porcion(self.conn, 2, porcion_id)
        privacidad.delete_person(self.conn, 1)
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) FROM comida WHERE person_id = 2").fetchone()[0], 1)
        row = self.conn.execute(
            "SELECT comida_compartida_id FROM comida_compartida_porcion WHERE person_id = 2").fetchone()
        self.assertIsNone(row["comida_compartida_id"])

    def test_delete_all_of_the_author_drops_the_other_eaters_still_pending_portion(self):
        self._compartir()
        privacidad.delete_person(self.conn, 1)
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) FROM comida_compartida_porcion WHERE person_id = 2").fetchone()[0], 0)

    def test_delete_all_removes_this_persons_own_portion_rows(self):
        self._compartir()
        privacidad.delete_person(self.conn, 2)
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) FROM comida_compartida_porcion WHERE person_id = 2").fetchone()[0], 0)

    def test_delete_all_removes_the_consent(self):
        privacidad.delete_person(self.conn, 2)
        self.assertEqual(
            self.conn.execute(
                "SELECT COUNT(*) FROM consentimiento_comida_compartida WHERE person_id = 2").fetchone()[0], 0)


class ProductoExportDeleteTest(unittest.TestCase):
    """BODY-COMIDA-PRODUCTO-1 ruling 6: a person's own MANUAL product and its nutrition are fully
    exported and deleted with them; a household product is neither exported nor deleted with one
    member. `producto_nutricion` and `comida_producto` carry no literal person_id -- handled by
    hand, the same pattern comida_compartida_porcion's own autor_person_id already uses."""

    def setUp(self):
        orig_db_path = config.DB_PATH
        self.addCleanup(lambda: setattr(config, "DB_PATH", orig_db_path))
        config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "producto.db"
        self.conn = db.connect()
        self.addCleanup(self.conn.close)
        db.init(self.conn)
        self.conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'B')")
        self.conn.commit()
        self.producto_id = productos_mod.crear_producto_manual(self.conn, 1, "Pechuga de pollo")
        productos_mod.establecer_nutricion(self.conn, self.producto_id, "protein_g", 31.0, "100g", "etiqueta")
        self.conn.commit()

    def test_producto_is_a_fully_handled_table(self):
        self.assertIn("producto", privacidad.FULLY_HANDLED_TABLES)

    def test_export_includes_the_persons_own_manual_product_and_its_nutrition(self):
        data = privacidad.export_person(self.conn, 1)
        self.assertEqual(len(data["productos"]), 1)
        self.assertEqual(data["productos"][0]["nombre"], "Pechuga de pollo")
        self.assertEqual(len(data["productos_nutricion"]), 1)
        self.assertEqual(data["productos_nutricion"][0]["metric_key"], "protein_g")

    def test_export_of_another_person_sees_nothing(self):
        data = privacidad.export_person(self.conn, 2)
        self.assertEqual(data["productos"], [])
        self.assertEqual(data["productos_nutricion"], [])

    def test_export_includes_this_persons_own_meal_product_lines(self):
        db.crear_comida(self.conn, 1, "2026-11-10",
                         [{"metric_key": "protein_g", "amount": 62.0, "estimado": False}],
                         productos=[{"producto_id": self.producto_id, "cantidad": 200.0, "unidad": "g",
                                     "nombre": "Pechuga de pollo"}])
        data = privacidad.export_person(self.conn, 1)
        self.assertEqual(len(data["comida_producto"]), 1)
        self.assertEqual(data["comida_producto"][0]["producto_id"], self.producto_id)

    def test_delete_all_removes_the_product_and_its_nutrition(self):
        privacidad.delete_person(self.conn, 1)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM producto WHERE person_id = 1").fetchone()[0], 0)
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) FROM producto_nutricion WHERE producto_id = ?",
                               (self.producto_id,)).fetchone()[0], 0)

    def test_delete_all_removes_this_persons_own_meal_product_lines(self):
        cid = db.crear_comida(self.conn, 1, "2026-11-10",
                               [{"metric_key": "protein_g", "amount": 62.0, "estimado": False}],
                               productos=[{"producto_id": self.producto_id, "cantidad": 200.0, "unidad": "g",
                                           "nombre": "Pechuga de pollo"}])
        privacidad.delete_person(self.conn, 1)
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) FROM comida_producto WHERE comida_id = ?", (cid,)).fetchone()[0], 0)

    def test_a_household_product_is_neither_exported_nor_deleted_with_one_member(self):
        self.conn.execute(
            "INSERT INTO hogar_miembro (person_id, hogar_id, actualizado_at) VALUES "
            "(1, 'hogar-1', '2026-01-01T00:00:00+00:00')")
        self.conn.execute(
            "INSERT INTO producto (hogar_id, origen, nombre, created_at) VALUES "
            "('hogar-1', 'despensa', 'Leche entera', '2026-01-01T00:00:00+00:00')")
        self.conn.commit()
        data = privacidad.export_person(self.conn, 1)
        self.assertEqual([p["nombre"] for p in data["productos"]], ["Pechuga de pollo"])
        privacidad.delete_person(self.conn, 1)
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) FROM producto WHERE hogar_id = 'hogar-1'").fetchone()[0], 1)


class DespensaEnvioExportDeleteTest(unittest.TestCase):
    """BODY-DESPENSA-ENVIO-1 ruling 9: comida_despensa_envio carries no literal person_id (reached
    through comida_id -> comida's own person_id, like comida_producto above) -- exported as COUNTS
    PER ESTADO only, never a line's own content or the Hogar proposal id; deleted with its own
    meal, by hand, same FK-order reasoning."""

    def setUp(self):
        orig_db_path = config.DB_PATH
        self.addCleanup(lambda: setattr(config, "DB_PATH", orig_db_path))
        config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "despensa_envio.db"
        self.conn = db.connect()
        self.addCleanup(self.conn.close)
        db.init(self.conn)
        self.conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'B')")
        self.comida_id = db.crear_comida(
            self.conn, 1, "2026-11-10", [{"metric_key": "kcal", "amount": 100.0, "estimado": True}], "huevos")
        self.conn.commit()

    def _fila(self, comida_id: int, revision: int, estado: str, origen_id: str) -> None:
        self.conn.execute(
            "INSERT INTO comida_despensa_envio (comida_id, revision, origen_id, origen, estado, "
            "lineas_json, comida_txt, momento, creada_en) VALUES (?, ?, ?, 'comida', ?, '[]', "
            "'huevos', '2026-11-10T08:00:00+00:00', '2026-11-10T08:00:00+00:00')",
            (comida_id, revision, origen_id, estado))
        self.conn.commit()

    def test_export_is_counts_per_estado_only(self):
        self._fila(self.comida_id, 1, "enviada", "body-a")
        otro = db.crear_comida(
            self.conn, 1, "2026-11-11", [{"metric_key": "kcal", "amount": 100.0, "estimado": True}], "leche")
        self._fila(otro, 1, "pendiente", "body-b")
        data = privacidad.export_person(self.conn, 1)
        self.assertEqual(data["despensa_envio_estados"], {"enviada": 1, "pendiente": 1})
        self.assertNotIn("origen_id", str(data["despensa_envio_estados"]))

    def test_export_of_another_person_sees_nothing(self):
        self._fila(self.comida_id, 1, "enviada", "body-a")
        data = privacidad.export_person(self.conn, 2)
        self.assertEqual(data["despensa_envio_estados"], {})

    def test_delete_all_removes_this_persons_own_outbox_rows(self):
        self._fila(self.comida_id, 1, "enviada", "body-a")
        privacidad.delete_person(self.conn, 1)
        self.assertEqual(
            self.conn.execute(
                "SELECT COUNT(*) FROM comida_despensa_envio WHERE comida_id = ?", (self.comida_id,)
            ).fetchone()[0], 0)


class UsoHerramientaExternaExportDeleteTest(unittest.TestCase):
    """BODY-MCP-LOCAL-1: one row per call an outside caller (the local MCP server) made against the
    tool registry -- tool name, UTC time, caller id only -- FULLY exported and deleted."""

    def setUp(self):
        orig_db_path = config.DB_PATH
        self.addCleanup(lambda: setattr(config, "DB_PATH", orig_db_path))
        config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "uso_externo.db"
        self.conn = db.connect()
        self.addCleanup(self.conn.close)
        db.init(self.conn)

    def test_is_a_fully_handled_table(self):
        self.assertIn("uso_herramienta_externa", privacidad.FULLY_HANDLED_TABLES)

    def test_export_includes_the_row(self):
        db.registrar_uso_herramienta_externa(self.conn, 1, "leer_hoy", "mcp-local")
        data = privacidad.export_person(self.conn, 1)
        self.assertEqual(len(data["asistente"]["uso_externo"]), 1)
        row = data["asistente"]["uso_externo"][0]
        self.assertEqual(row["herramienta"], "leer_hoy")
        self.assertEqual(row["caller"], "mcp-local")

    def test_export_of_another_person_sees_nothing(self):
        db.registrar_uso_herramienta_externa(self.conn, 1, "leer_hoy", "mcp-local")
        self.conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'B')")
        self.conn.commit()
        data = privacidad.export_person(self.conn, 2)
        self.assertEqual(data["asistente"]["uso_externo"], [])

    def test_delete_all_removes_the_row(self):
        db.registrar_uso_herramienta_externa(self.conn, 1, "leer_hoy", "mcp-local")
        privacidad.delete_person(self.conn, 1)
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) FROM uso_herramienta_externa").fetchone()[0], 0
        )


class AplicarMcpExportDeleteTest(unittest.TestCase):
    """BODY-MCP-APLICAR-1, ORCH-CARLOS-DELEGATES-TIER-1-1 ruling 7: the person's own `aplicar_mcp`
    setting is in their export, and delete-all removes it with the rest of ajuste_agente (already
    a FULLY_HANDLED_TABLES member -- this only proves that stays true for this one new column)."""

    def setUp(self):
        orig_db_path = config.DB_PATH
        self.addCleanup(lambda: setattr(config, "DB_PATH", orig_db_path))
        config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "aplicar_mcp.db"
        self.conn = db.connect()
        self.addCleanup(self.conn.close)
        db.init(self.conn)

    def test_export_shows_off_by_default(self):
        data = privacidad.export_person(self.conn, 1)
        self.assertFalse(data["ajustes"]["aplicar_mcp"])

    def test_export_shows_on_once_set(self):
        db.set_aplicar_mcp(self.conn, 1, True)
        data = privacidad.export_person(self.conn, 1)
        self.assertTrue(data["ajustes"]["aplicar_mcp"])

    def test_delete_all_removes_the_setting_row(self):
        db.set_aplicar_mcp(self.conn, 1, True)
        privacidad.delete_person(self.conn, 1)
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) FROM ajuste_agente WHERE person_id = 1").fetchone()[0], 0
        )


class NocheInusualVistaExportDeleteTest(unittest.TestCase):
    """BODY-NOCHE-INUSUAL-1 ruling 6: the "Ya lo vi" dismissal reuses `moment` -- already a fully
    exported/deleted table -- instead of a new one, so export and delete-all already cover it with
    no code change here; this only proves that stays true for its own `kind`."""

    def setUp(self):
        orig_db_path = config.DB_PATH
        self.addCleanup(lambda: setattr(config, "DB_PATH", orig_db_path))
        config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "noche_inusual.db"
        self.conn = db.connect()
        self.addCleanup(self.conn.close)
        db.init(self.conn)

    def test_export_includes_the_dismissal(self):
        noche_inusual.marcar_vista(self.conn, 1, "2026-11-09")
        data = privacidad.export_person(self.conn, 1)
        kinds = {m["kind"] for m in data["experimentos"]["momentos"]}
        self.assertIn(noche_inusual.DISMISS_KIND, kinds)

    def test_delete_all_removes_the_dismissal(self):
        noche_inusual.marcar_vista(self.conn, 1, "2026-11-09")
        privacidad.delete_person(self.conn, 1)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM moment WHERE person_id = 1").fetchone()[0], 0)


class DeleteAllTest(unittest.TestCase):
    def setUp(self):
        orig_db_path = config.DB_PATH
        self.addCleanup(lambda: setattr(config, "DB_PATH", orig_db_path))
        config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "delete.db"
        self.conn = db.connect()
        self.addCleanup(self.conn.close)
        db.init(self.conn)
        self.conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'B')")
        self.conn.commit()
        _override_person(self, 1)
        self.client = TestClient(web.app, follow_redirects=False)

    def test_wrong_word_is_refused_and_nothing_is_deleted(self):
        r = self.client.post("/privacidad/borrar", data={"confirmacion": "nope"})
        self.assertEqual(r.status_code, 303)
        self.assertIn("error=confirmacion", r.headers["location"])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM person WHERE id = 1").fetchone()[0], 1)

    def test_right_word_deletes_every_row_of_a_and_takes_bs_check_on_as_shared_goal(self):
        gid_a = goals.propose(self.conn, 1, "Shared goal", "2026-11-01", kind="milestone",
                              deadline="2027-01-01", hogar_id="h-1", visibility="household")
        goals.activate(self.conn, gid_a)
        hid = goals.add_habit(self.conn, gid_a, "shared habit", {"per": "day", "times": 1})
        goals.check_habit(self.conn, hid, 1, "2026-11-01", True, hoy=date(2026, 11, 1))
        goals.check_habit(self.conn, hid, 2, "2026-11-01", True, hoy=date(2026, 11, 1))
        self.conn.execute(
            "INSERT INTO goal_check (goal_id, person_id, week_start, metric_avg, on_track, habits_done, "
            "habits_due, rule_version) VALUES (?, 2, '2026-11-02', NULL, 1, 1, 1, 'test')", (gid_a,)
        )
        gid_b = goals.propose(self.conn, 2, "B's own goal", "2026-11-01", metric_key="resting_hr",
                              direction="lower", target_value=45.0, baseline_value=55.0, deadline="2027-01-01")
        goals.activate(self.conn, gid_b)
        db.set_metric(self.conn, "2026-11-01", "resting_hr", 55.0, "garmin", 1)
        db.set_metric(self.conn, "2026-11-01", "resting_hr", 60.0, "garmin", 2)
        self.conn.execute(
            "INSERT INTO sesion (id_hash, person_id, created_at, last_seen_at, expires_at) VALUES "
            "('h1', 1, '2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00', '2099-01-01T00:00:00+00:00')"
        )
        self.conn.commit()

        r = self.client.post("/privacidad/borrar", data={"confirmacion": "BORRAR"})
        self.assertEqual(r.status_code, 303)
        self.assertEqual(r.headers["location"], "/")

        for table in sorted(privacidad.person_tables(self.conn)):
            n = self.conn.execute(f"SELECT COUNT(*) FROM {table} WHERE person_id = 1").fetchone()[0]
            self.assertEqual(n, 0, f"{table} still has a row for the deleted person")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM person WHERE id = 1").fetchone()[0], 0)

        # The household consequence: the shared goal A created, and B's own check on it, go too.
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM goal WHERE id = ?", (gid_a,)).fetchone()[0], 0)
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) FROM goal_check WHERE goal_id = ?", (gid_a,)).fetchone()[0], 0
        )
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) FROM habit_check WHERE habit_id = ?", (hid,)).fetchone()[0], 0
        )

        # B's own goal and metric are untouched.
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM goal WHERE id = ?", (gid_b,)).fetchone()[0], 1)
        self.assertEqual(
            self.conn.execute(
                "SELECT COUNT(*) FROM daily_metric WHERE person_id = 2 AND day = '2026-11-01'"
            ).fetchone()[0],
            1,
        )


class LocalPersonRecreatedAfterDeleteTest(unittest.TestCase):
    """BODY-RENDIMIENTO-1: local mode (identity.current_person_id -> db.local_person_id) can reach
    /privacidad/borrar -- privacidad_borrar (body/rutas/privacidad.py) carries no cuenta.hosted()
    gate, unlike the consent routes. Before this slice, the next request's db.init(conn) (run
    unconditionally on every request) silently recreated the deleted local person row 1; now that
    db.ensure_ready only runs init() once per process per DB file, nothing would otherwise notice
    the row is gone. db.local_person_id's own SELECT-then-INSERT-if-absent is what recreates it."""

    def setUp(self):
        orig_db_path = config.DB_PATH
        self.addCleanup(lambda: setattr(config, "DB_PATH", orig_db_path))
        config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "local_borrar.db"
        self.client = TestClient(web.app, follow_redirects=False)

    def test_get_after_local_delete_still_works(self):
        r1 = self.client.get("/")
        self.assertEqual(r1.status_code, 200)

        conn = db.connect()
        self.addCleanup(conn.close)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM person WHERE id = 1").fetchone()[0], 1)

        r2 = self.client.post("/privacidad/borrar", data={"confirmacion": "BORRAR"})
        self.assertEqual(r2.status_code, 303)
        self.assertEqual(r2.headers["location"], "/")
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM person WHERE id = 1").fetchone()[0], 0)

        r3 = self.client.get("/")
        self.assertEqual(r3.status_code, 200)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM person WHERE id = 1").fetchone()[0], 1)


class HostedDeleteRedirectTest(CuentaRpTestCase):
    def test_delete_redirects_through_cuenta_logout_and_removes_the_session(self):
        self._sign_in()
        pid = self._db_count("SELECT id FROM person WHERE cuenta_sub = ?", SUB)
        conn = db.connect()
        privacidad.record_consent(conn, pid)
        conn.close()

        r = self.client.post("/privacidad/borrar", data={"confirmacion": "BORRAR"})
        self.assertEqual(r.status_code, 303)
        self.assertTrue(r.headers["location"].startswith(f"{ISSUER}/oauth/logout?"))
        self.assertEqual(self._db_count("SELECT COUNT(*) FROM person WHERE id = ?", pid), 0)
        self.assertEqual(self._db_count("SELECT COUNT(*) FROM sesion"), 0)


class RachaPisoExportDeleteTest(unittest.TestCase):
    """BODY-TENDENCIAS-RACHA-GRAFICO-1 ruling 1: the person's own chosen floor habit -- a habit id
    and nothing else -- FULLY exported and deleted."""

    def setUp(self):
        orig_db_path = config.DB_PATH
        self.addCleanup(lambda: setattr(config, "DB_PATH", orig_db_path))
        config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "racha_piso.db"
        self.conn = db.connect()
        self.addCleanup(self.conn.close)
        db.init(self.conn)
        gid = goals.propose(self.conn, 1, "Lower resting HR", "2026-10-01", kind="metric",
                             metric_key="resting_hr", direction="lower", target_value=55.0, baseline_value=60.0)
        self.habit_id = goals.add_habit(self.conn, gid, "Strength training", {"per": "week", "times": 3})
        db.set_racha_piso(self.conn, 1, self.habit_id)
        self.conn.commit()

    def test_is_a_fully_handled_table(self):
        self.assertIn("racha_piso", privacidad.FULLY_HANDLED_TABLES)

    def test_export_includes_the_row(self):
        data = privacidad.export_person(self.conn, 1)
        self.assertEqual(data["vida"]["racha_piso"]["habit_id"], self.habit_id)

    def test_export_with_no_pick_is_none(self):
        self.conn.execute("DELETE FROM racha_piso")
        self.conn.commit()
        data = privacidad.export_person(self.conn, 1)
        self.assertIsNone(data["vida"]["racha_piso"])

    def test_export_of_another_person_sees_nothing(self):
        self.conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'B')")
        self.conn.commit()
        data = privacidad.export_person(self.conn, 2)
        self.assertIsNone(data["vida"]["racha_piso"])

    def test_delete_all_removes_the_row(self):
        privacidad.delete_person(self.conn, 1)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM racha_piso").fetchone()[0], 0)

    def test_delete_all_nulls_another_persons_pick_of_this_persons_habit_instead_of_failing(self):
        """A household member's own racha_piso may name a shared milestone's habit this person
        created -- deleting this person must clear that OTHER row's habit_id, never fail with an
        IntegrityError against the about-to-be-deleted habit."""
        self.conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'B')")
        db.set_racha_piso(self.conn, 2, self.habit_id)
        self.conn.commit()
        privacidad.delete_person(self.conn, 1)
        row = self.conn.execute("SELECT habit_id FROM racha_piso WHERE person_id = 2").fetchone()
        self.assertIsNone(row["habit_id"])


class HorizonteExportDeleteTest(unittest.TestCase):
    """BODY-PLAN-ESQUEMA-1: the plan's own parts (horizonte_regla, horizonte_semana,
    horizonte_meta_semanal, horizonte_checkpoint) are FULLY exported and deleted -- invented demo
    content only, no real figures. BODY-PLAN-FASES-2 ruling 1: horizonte_fase joins them."""

    def setUp(self):
        orig_db_path = config.DB_PATH
        self.addCleanup(lambda: setattr(config, "DB_PATH", orig_db_path))
        config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "horizonte.db"
        self.conn = db.connect()
        self.addCleanup(self.conn.close)
        db.init(self.conn)
        self.gid = goals.propose(self.conn, 1, "Lower resting HR before night shifts", "2026-10-01",
                                 kind="milestone", deadline="2027-03-01")
        goals.activate(self.conn, self.gid)
        self.conn.commit()

    def _seed(self):
        fid = db.crear_fase_horizonte(self.conn, 1, self.gid, "Re-entry", "2026-11-01", "2026-11-14")
        db.crear_regla_horizonte(self.conn, 1, self.gid, "turno", "night", "Dormir 20 min antes de un turno de noche",
                                  fase_id=fid)
        db.crear_semana_horizonte(self.conn, 1, self.gid, "2026-11-09", titulo="Semana 1")
        mid = db.crear_meta_semanal(self.conn, 1, self.gid, "2026-11-09", "resting_hr", "al_menos", 50.0)
        db.crear_checkpoint_horizonte(self.conn, 1, self.gid, "2026-11-15", "Chequeo semana 1", ["a"])
        return mid

    def test_is_a_fully_handled_table(self):
        for t in ("horizonte_regla", "horizonte_semana", "horizonte_meta_semanal", "horizonte_checkpoint",
                  "horizonte_fase"):
            self.assertIn(t, privacidad.FULLY_HANDLED_TABLES)

    def test_export_includes_this_persons_own_rows(self):
        self._seed()
        data = privacidad.export_person(self.conn, 1)
        self.assertEqual(len(data["horizonte"]["reglas"]), 1)
        self.assertEqual(data["horizonte"]["reglas"][0]["texto"], "Dormir 20 min antes de un turno de noche")
        self.assertEqual(len(data["horizonte"]["semanas"]), 1)
        self.assertEqual(data["horizonte"]["semanas"][0]["titulo"], "Semana 1")
        self.assertEqual(len(data["horizonte"]["metas_semanales"]), 1)
        self.assertEqual(data["horizonte"]["metas_semanales"][0]["valor"], 50.0)
        self.assertEqual(len(data["horizonte"]["checkpoints"]), 1)
        self.assertEqual(data["horizonte"]["checkpoints"][0]["titulo"], "Chequeo semana 1")
        self.assertEqual(len(data["horizonte"]["fases"]), 1)
        self.assertEqual(data["horizonte"]["fases"][0]["titulo"], "Re-entry")

    def test_export_of_another_person_sees_nothing(self):
        self._seed()
        self.conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'B')")
        self.conn.commit()
        data = privacidad.export_person(self.conn, 2)
        self.assertEqual(data["horizonte"],
                         {"reglas": [], "semanas": [], "metas_semanales": [], "checkpoints": [], "fases": [],
                          "metas_musculo": []})

    def test_delete_all_removes_the_rows(self):
        self._seed()
        privacidad.delete_person(self.conn, 1)
        for t in ("horizonte_regla", "horizonte_semana", "horizonte_meta_semanal", "horizonte_checkpoint",
                  "horizonte_fase"):
            self.assertEqual(self.conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0], 0, t)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM goal WHERE id = ?", (self.gid,)).fetchone()[0], 0)

    def test_delete_all_removes_a_household_members_rows_on_this_shared_horizon_goal(self):
        """The horizon goal's own deletion follows the household goal rule (DeleteAllTest above):
        when it goes, a member's own rows under it must go too, never fail with an
        IntegrityError against the about-to-be-deleted goal."""
        self.conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'B')")
        self.conn.commit()
        db.crear_regla_horizonte(self.conn, 2, self.gid, "siempre", None, "regla de B sobre la meta de A")
        db.crear_fase_horizonte(self.conn, 2, self.gid, "Fase de B", "2026-11-01", "2026-11-14")
        privacidad.delete_person(self.conn, 1)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM horizonte_regla").fetchone()[0], 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM horizonte_fase").fetchone()[0], 0)

    def test_delete_all_clears_a_cross_person_reference_instead_of_failing(self):
        """experimento.goal_id and goal.horizonte_goal_id can point at a goal this person created
        from ANOTHER person's own row -- cleared to NULL before the referenced goal goes."""
        self.conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'B')")
        sub_gid = goals.propose(self.conn, 2, "B's own plan goal", "2026-11-01", metric_key="resting_hr",
                                direction="lower", target_value=50.0, baseline_value=60.0)
        self.conn.execute("UPDATE goal SET horizonte_goal_id = ? WHERE id = ?", (self.gid, sub_gid))
        eid = db.crear_experimento(
            self.conn, 2, titulo="Experimento de B bajo la meta de A",
            metricas=["resting_hr"], ventana={"tipo": "dia"},
            filtro_dias={"turno_en": None, "turno_fuera": None, "excluir_tras_noche": False},
        )
        self.conn.execute("UPDATE experimento SET goal_id = ? WHERE id = ?", (self.gid, eid))
        self.conn.commit()
        privacidad.delete_person(self.conn, 1)
        self.assertIsNone(
            self.conn.execute("SELECT horizonte_goal_id FROM goal WHERE id = ?", (sub_gid,)).fetchone()[0]
        )
        self.assertIsNone(
            self.conn.execute("SELECT goal_id FROM experimento WHERE id = ?", (eid,)).fetchone()[0]
        )
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM goal WHERE id = ?", (sub_gid,)).fetchone()[0], 1)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM experimento WHERE id = ?", (eid,)).fetchone()[0], 1)


class ActivityDetailExportDeleteTest(unittest.TestCase):
    """BODY-ENTRENO-DETALLE-1 ruling 1: unlike raw_payload (a PARTIAL_EXPORT_TABLE, kind/date
    only), activity_detail is FULLY exported -- the payload too, since it is this person's own
    watch-measured detail of their own activity. Invented demo content only, no real figures."""

    def setUp(self):
        orig_db_path = config.DB_PATH
        self.addCleanup(lambda: setattr(config, "DB_PATH", orig_db_path))
        config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "activity_detail.db"
        self.conn = db.connect()
        self.addCleanup(self.conn.close)
        db.init(self.conn)
        self.conn.execute(
            "INSERT INTO activity (person_id, source_id, day, start_local, type, name, source) "
            "VALUES (1, 'a1', '2026-11-01', '2026-11-01T07:00:00', 'running', NULL, 'garmin')"
        )
        db.guardar_detalle_actividad(self.conn, 1, "garmin", "a1", "detalle", {"v": 1})
        self.conn.commit()

    def test_is_a_fully_handled_table(self):
        self.assertIn("activity_detail", privacidad.FULLY_HANDLED_TABLES)

    def test_export_includes_the_row_and_its_payload(self):
        data = privacidad.export_person(self.conn, 1)
        self.assertEqual(len(data["detalle_actividades"]), 1)
        row = data["detalle_actividades"][0]
        self.assertEqual((row["activity_source"], row["activity_source_id"], row["kind"]),
                          ("garmin", "a1", "detalle"))
        self.assertEqual(json.loads(row["payload"]), {"v": 1})

    def test_export_of_another_person_sees_nothing(self):
        self.conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'B')")
        self.conn.commit()
        data = privacidad.export_person(self.conn, 2)
        self.assertEqual(data["detalle_actividades"], [])

    def test_delete_all_removes_the_row(self):
        privacidad.delete_person(self.conn, 1)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM activity_detail").fetchone()[0], 0)


class PlanSesionNotaExportDeleteTest(unittest.TestCase):
    """BODY-HOGAR-ESCRIBE-1 ruling 4/5: nota_sesion/nota_sesion_en are ordinary plan columns,
    not checkin_nota -- they flow through plan's existing export/delete, generically."""

    def setUp(self):
        orig_db_path = config.DB_PATH
        self.addCleanup(lambda: setattr(config, "DB_PATH", orig_db_path))
        config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "plan_sesion_nota.db"
        self.conn = db.connect()
        self.addCleanup(self.conn.close)
        db.init(self.conn)
        self.conn.execute(
            "INSERT INTO plan (person_id, day, title, status, nota_sesion, nota_sesion_en) "
            "VALUES (1, '2026-11-16', 'Run', 'done', 'fue dura', '2026-11-16T07:00:00')"
        )
        self.plan_id = self.conn.execute("SELECT id FROM plan WHERE person_id = 1").fetchone()[0]
        self.conn.commit()

    def test_export_includes_the_note_and_its_timestamp(self):
        data = privacidad.export_person(self.conn, 1)
        row = next(p for p in data["vida"]["plans"] if p["id"] == self.plan_id)
        self.assertEqual(row["nota_sesion"], "fue dura")
        self.assertEqual(row["nota_sesion_en"], "2026-11-16T07:00:00")

    def test_export_of_another_person_sees_nothing(self):
        self.conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'B')")
        self.conn.commit()
        data = privacidad.export_person(self.conn, 2)
        self.assertEqual(data["vida"]["plans"], [])

    def test_delete_all_removes_the_plan_row(self):
        privacidad.delete_person(self.conn, 1)
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) FROM plan WHERE id = ?", (self.plan_id,)).fetchone()[0], 0
        )


class PlanMoverCancelarExportDeleteTest(unittest.TestCase):
    """BODY-PLAN-MOVER-1 ruling 7: movido_desde_day/movido_desde_time/movido_en/movido_origen and
    cancelado_en/cancelado_motivo/cancelado_origen are ordinary plan columns -- they flow through
    plan's existing export/delete, generically, with no code change to privacidad.py.

    BODY-TESTS-RELOJ-1 ruling 1 (BODY-TESTS-RELOJ-PRIVACIDAD-PLAN-FIX-1): every date here is
    anchored to `fechas.hoy_local` plus fixed offsets, never a literal calendar date --
    `db.mover_sesion_plan` refuses a target day before the person's real local today, so a pinned
    day eventually falls behind that clock."""

    def setUp(self):
        orig_db_path = config.DB_PATH
        self.addCleanup(lambda: setattr(config, "DB_PATH", orig_db_path))
        config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "plan_mover_cancelar.db"
        self.conn = db.connect()
        self.addCleanup(self.conn.close)
        db.init(self.conn)
        anchor = fechas.hoy_local(db.person(self.conn, 1))
        self.movido_day = (anchor + timedelta(days=1)).isoformat()
        self.cancelado_day = (anchor + timedelta(days=2)).isoformat()
        self.target_day = (anchor + timedelta(days=6)).isoformat()
        self.movido_id = self.conn.execute(
            "INSERT INTO plan (person_id, day, title, status) VALUES (1, ?, 'Gimnasio', "
            "'proposed')", (self.movido_day,)
        ).lastrowid
        self.cancelado_id = self.conn.execute(
            "INSERT INTO plan (person_id, day, title, status) VALUES (1, ?, 'Natación', "
            "'proposed')", (self.cancelado_day,)
        ).lastrowid
        self.conn.commit()
        db.mover_sesion_plan(self.conn, 1, self.movido_id, self.target_day, "07:00", origen="persona")
        db.cancelar_sesion_plan(self.conn, 1, self.cancelado_id, "turno", origen="persona")

    def test_export_includes_the_move_and_cancel_columns(self):
        data = privacidad.export_person(self.conn, 1)
        movida = next(p for p in data["vida"]["plans"] if p["id"] == self.movido_id)
        self.assertEqual(movida["movido_desde_day"], self.movido_day)
        self.assertEqual(movida["movido_origen"], "persona")
        self.assertIsNotNone(movida["movido_en"])
        cancelada = next(p for p in data["vida"]["plans"] if p["id"] == self.cancelado_id)
        self.assertEqual(cancelada["cancelado_motivo"], "turno")
        self.assertEqual(cancelada["cancelado_origen"], "persona")
        self.assertIsNotNone(cancelada["cancelado_en"])

    def test_export_of_another_person_sees_nothing(self):
        self.conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'B')")
        self.conn.commit()
        data = privacidad.export_person(self.conn, 2)
        self.assertEqual(data["vida"]["plans"], [])

    def test_delete_all_removes_both_rows(self):
        privacidad.delete_person(self.conn, 1)
        self.assertEqual(
            self.conn.execute(
                "SELECT COUNT(*) FROM plan WHERE id IN (?, ?)", (self.movido_id, self.cancelado_id)
            ).fetchone()[0],
            0,
        )


class MomentoComidaExportDeleteTest(unittest.TestCase):
    """BODY-HOGAR-ESCRIBE-1-W ruling 2/6: a person's own meal-moment settings are fully exported and
    deleted -- the same FULLY_HANDLED_TABLES membership ajuste_agente already has."""

    def setUp(self):
        orig_db_path = config.DB_PATH
        self.addCleanup(lambda: setattr(config, "DB_PATH", orig_db_path))
        config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "momento_comida.db"
        self.conn = db.connect()
        self.addCleanup(self.conn.close)
        db.init(self.conn)
        self.conn.execute(
            "INSERT INTO momento_comida (person_id, clave, desde_hora, hasta_hora, esperado, orden) "
            "VALUES (1, 'brunch', 9, 12, 1, 1)"
        )
        self.conn.commit()

    def test_is_a_fully_handled_table(self):
        self.assertIn("momento_comida", privacidad.FULLY_HANDLED_TABLES)

    def test_export_includes_the_row(self):
        data = privacidad.export_person(self.conn, 1)
        self.assertEqual(len(data["momentos_comida"]), 1)
        row = data["momentos_comida"][0]
        self.assertEqual(row["clave"], "brunch")
        self.assertEqual((row["desde_hora"], row["hasta_hora"], row["esperado"], row["orden"]), (9, 12, 1, 1))

    def test_export_of_another_person_sees_nothing(self):
        self.conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'B')")
        self.conn.commit()
        data = privacidad.export_person(self.conn, 2)
        self.assertEqual(data["momentos_comida"], [])

    def test_delete_all_removes_the_row(self):
        privacidad.delete_person(self.conn, 1)
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) FROM momento_comida WHERE person_id = 1").fetchone()[0], 0
        )


class PracticaExportDeleteTest(unittest.TestCase):
    """BODY-HISTORIA-VIDA-1 ruling 8: a person's own practices are fully exported and deleted,
    the same FULLY_HANDLED_TABLES membership every other person-owned table already has."""

    def setUp(self):
        orig_db_path = config.DB_PATH
        self.addCleanup(lambda: setattr(config, "DB_PATH", orig_db_path))
        config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "practica.db"
        self.conn = db.connect()
        self.addCleanup(self.conn.close)
        db.init(self.conn)
        self.pid = practicas.crear(self.conn, 1, "ZZ-PRACTICA", "actividad", {"tipos": ["running"]})
        self.conn.commit()

    def test_is_a_fully_handled_table(self):
        self.assertIn("practica", privacidad.FULLY_HANDLED_TABLES)

    def test_export_includes_the_row(self):
        data = privacidad.export_person(self.conn, 1)
        self.assertEqual(len(data["practicas"]), 1)
        self.assertEqual(data["practicas"][0]["titulo"], "ZZ-PRACTICA")

    def test_export_of_another_person_sees_nothing(self):
        self.conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'B')")
        self.conn.commit()
        data = privacidad.export_person(self.conn, 2)
        self.assertEqual(data["practicas"], [])

    def test_delete_all_removes_the_row(self):
        privacidad.delete_person(self.conn, 1)
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) FROM practica WHERE person_id = 1").fetchone()[0], 0
        )

    def test_delete_all_with_a_habit_linked_to_the_practica_raises_no_fk_violation(self):
        """BODY-HISTORIA-VIDA-2 ruling 4: habit's own delete (scoped by this person's goals) runs
        before practica's -- by the time practica goes, no row still references it."""
        self.conn.execute(
            "INSERT INTO goal (person_id, hogar_id, area, title, kind, metric_key, direction, "
            "target_value, baseline_value, start_day, status, visibility) VALUES "
            "(1, NULL, 'body', 'ZZ-META', 'metric', 'resting_hr', 'lower', 55, 60, "
            "'2026-11-09', 'active', 'private')"
        )
        gid = self.conn.execute("SELECT id FROM goal WHERE title = 'ZZ-META'").fetchone()["id"]
        self.conn.execute(
            "INSERT INTO habit (goal_id, title, cadence, active, practica_id) VALUES "
            "(?, 'ZZ-HABITO', '{\"per\": \"week\", \"times\": 3}', 1, ?)", (gid, self.pid),
        )
        self.conn.commit()
        privacidad.delete_person(self.conn, 1)
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) FROM practica WHERE person_id = 1").fetchone()[0], 0
        )
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM habit").fetchone()[0], 0)


class AltitudEstanciaExportDeleteTest(unittest.TestCase):
    """BODY-MINUTO-ANALISIS-6-ALTITUD ruling 1: a person's own home and stay rows are fully
    exported and deleted, the same FULLY_HANDLED_TABLES membership every other person-owned table
    already has -- an altitude and dates only, never a place name or coordinates."""

    def setUp(self):
        orig_db_path = config.DB_PATH
        self.addCleanup(lambda: setattr(config, "DB_PATH", orig_db_path))
        config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "altitud.db"
        self.conn = db.connect()
        self.addCleanup(self.conn.close)
        db.init(self.conn)
        self.aid = db.crear_altitud_estancia(self.conn, 1, True, "2020-01-01", 2600, "manual")
        self.conn.commit()

    def test_is_a_fully_handled_table(self):
        self.assertIn("altitud_estancia", privacidad.FULLY_HANDLED_TABLES)

    def test_export_includes_the_row(self):
        data = privacidad.export_person(self.conn, 1)
        self.assertEqual(len(data["altitudes"]), 1)
        self.assertEqual(data["altitudes"][0]["altitud_m"], 2600)

    def test_export_of_another_person_sees_nothing(self):
        self.conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'B')")
        self.conn.commit()
        data = privacidad.export_person(self.conn, 2)
        self.assertEqual(data["altitudes"], [])

    def test_delete_all_removes_the_row(self):
        privacidad.delete_person(self.conn, 1)
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) FROM altitud_estancia WHERE person_id = 1").fetchone()[0], 0
        )


if __name__ == "__main__":
    unittest.main()
