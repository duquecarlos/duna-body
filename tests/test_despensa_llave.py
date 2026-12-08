"""BODY-DESPENSA-LLAVE-1: each person's own Hogar reader key (Main's despensa-v1 contract, section
2b: "each person holds their own reader key ... never one server-wide key"), encrypted with
body/garmin_cuenta.py's own AES-256-GCM primitive under its own associated-data string. Invented
demo keys only (e.g. "llave-de-prueba-1"), never a real secret; no network.
"""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from fastapi.testclient import TestClient

from body import config, db, despensa_llave, garmin_cuenta, mudanza, web

TOKEN_KEY_HEX = "33" * 32

LLAVE_DEMO = "llave-de-prueba-1"


def _fresh_db(case: unittest.TestCase, name: str):
    orig_db_path = config.DB_PATH
    case.addCleanup(lambda: setattr(config, "DB_PATH", orig_db_path))
    config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / name
    conn = db.connect()
    case.addCleanup(conn.close)
    db.init(conn)
    return conn


class RoundTripTest(unittest.TestCase):
    def setUp(self):
        self.conn = _fresh_db(self, "despensa.db")
        self.conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'B')")
        self.conn.commit()
        patcher = mock.patch.dict(os.environ, {garmin_cuenta.KEY_ENV: TOKEN_KEY_HEX})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_round_trip(self):
        despensa_llave.guardar(self.conn, 1, LLAVE_DEMO)
        self.assertEqual(despensa_llave.leer(self.conn, 1), LLAVE_DEMO)

    def test_db_never_holds_the_plain_key(self):
        despensa_llave.guardar(self.conn, 1, LLAVE_DEMO)
        row = self.conn.execute("SELECT llave_cifrada FROM despensa_llave WHERE person_id = 1").fetchone()
        self.assertNotIn(LLAVE_DEMO.encode(), bytes(row["llave_cifrada"]))

    def test_trims_surrounding_whitespace(self):
        despensa_llave.guardar(self.conn, 1, f"  {LLAVE_DEMO}  ")
        self.assertEqual(despensa_llave.leer(self.conn, 1), LLAVE_DEMO)

    def test_empty_refused(self):
        with self.assertRaises(despensa_llave.LlaveInvalida):
            despensa_llave.guardar(self.conn, 1, "   ")

    def test_oversized_refused(self):
        with self.assertRaises(despensa_llave.LlaveInvalida):
            despensa_llave.guardar(self.conn, 1, "a" * (despensa_llave.MAX_LEN + 1))

    def test_at_max_len_accepted(self):
        llave = "a" * despensa_llave.MAX_LEN
        despensa_llave.guardar(self.conn, 1, llave)
        self.assertEqual(despensa_llave.leer(self.conn, 1), llave)

    def test_internal_whitespace_refused(self):
        with self.assertRaises(despensa_llave.LlaveInvalida):
            despensa_llave.guardar(self.conn, 1, "llave con espacio")

    def test_two_people_never_mix(self):
        despensa_llave.guardar(self.conn, 1, "llave-de-prueba-a")
        despensa_llave.guardar(self.conn, 2, "llave-de-prueba-b")
        self.assertEqual(despensa_llave.leer(self.conn, 1), "llave-de-prueba-a")
        self.assertEqual(despensa_llave.leer(self.conn, 2), "llave-de-prueba-b")

    def test_ciphertext_moved_to_another_person_fails(self):
        despensa_llave.guardar(self.conn, 1, LLAVE_DEMO)
        row = self.conn.execute(
            "SELECT llave_cifrada, nonce FROM despensa_llave WHERE person_id = 1"
        ).fetchone()
        self.conn.execute(
            "INSERT INTO despensa_llave (person_id, llave_cifrada, nonce, guardada_en) VALUES "
            "(2, ?, ?, '2026-01-01T00:00:00+00:00')",
            (row["llave_cifrada"], row["nonce"]),
        )
        self.conn.commit()
        with self.assertRaises(InvalidTag):
            despensa_llave.leer(self.conn, 2)

    def test_marcar_nivel_round_trip(self):
        despensa_llave.guardar(self.conn, 1, LLAVE_DEMO)
        despensa_llave.marcar_nivel(self.conn, 1, "lectura")
        self.assertEqual(despensa_llave.estado(self.conn, 1)["nivel"], "lectura")
        despensa_llave.marcar_nivel(self.conn, 1, "escritura")
        self.assertEqual(despensa_llave.estado(self.conn, 1)["nivel"], "escritura")

    def test_marcar_nivel_refuses_an_unknown_value(self):
        despensa_llave.guardar(self.conn, 1, LLAVE_DEMO)
        with self.assertRaises(ValueError):
            despensa_llave.marcar_nivel(self.conn, 1, "admin")

    def test_saving_a_new_key_resets_estado_to_sin_probar(self):
        despensa_llave.guardar(self.conn, 1, LLAVE_DEMO)
        despensa_llave.marcar(self.conn, 1, "rechazada", error="403")
        self.assertEqual(despensa_llave.estado(self.conn, 1)["estado"], "rechazada")
        despensa_llave.guardar(self.conn, 1, "llave-de-prueba-nueva")
        estado = despensa_llave.estado(self.conn, 1)
        self.assertEqual(estado["estado"], "sin_probar")
        self.assertIsNone(estado["estado_en"])
        self.assertIsNone(estado["ultimo_error"])
        self.assertEqual(despensa_llave.leer(self.conn, 1), "llave-de-prueba-nueva")

    def test_saving_a_new_key_also_resets_completa_en_and_reintentar_despues_de(self):
        despensa_llave.guardar(self.conn, 1, LLAVE_DEMO)
        despensa_llave.avanzar_completa(self.conn, 1, "2026-11-20")
        despensa_llave.marcar(self.conn, 1, "sin_respuesta", error="503",
                               reintentar_despues_de="2026-11-20T01:00:00+00:00")
        despensa_llave.guardar(self.conn, 1, "llave-de-prueba-nueva")
        estado = despensa_llave.estado(self.conn, 1)
        self.assertIsNone(estado["completa_en"])
        self.assertIsNone(estado["reintentar_despues_de"])

    def test_quitar_removes_the_row(self):
        despensa_llave.guardar(self.conn, 1, LLAVE_DEMO)
        despensa_llave.quitar(self.conn, 1)
        self.assertIsNone(despensa_llave.leer(self.conn, 1))
        self.assertIsNone(despensa_llave.estado(self.conn, 1)["estado"])

    def test_estado_with_no_row_is_all_none(self):
        self.assertEqual(
            despensa_llave.estado(self.conn, 1),
            {"estado": None, "guardada_en": None, "estado_en": None, "ultimo_error": None,
             "completa_en": None, "reintentar_despues_de": None, "proponer": None, "nivel": None},
        )

    def test_saving_a_new_key_also_resets_nivel(self):
        despensa_llave.guardar(self.conn, 1, LLAVE_DEMO)
        despensa_llave.marcar_nivel(self.conn, 1, "escritura")
        despensa_llave.guardar(self.conn, 1, "llave-de-prueba-nueva")
        self.assertIsNone(despensa_llave.estado(self.conn, 1)["nivel"])

    def test_proponer_defaults_true_once_a_key_is_saved(self):
        despensa_llave.guardar(self.conn, 1, LLAVE_DEMO)
        self.assertIs(despensa_llave.estado(self.conn, 1)["proponer"], True)

    def test_establecer_proponer_toggles(self):
        despensa_llave.guardar(self.conn, 1, LLAVE_DEMO)
        despensa_llave.establecer_proponer(self.conn, 1, False)
        self.assertIs(despensa_llave.estado(self.conn, 1)["proponer"], False)
        despensa_llave.establecer_proponer(self.conn, 1, True)
        self.assertIs(despensa_llave.estado(self.conn, 1)["proponer"], True)

    def test_establecer_proponer_with_no_row_is_a_no_op(self):
        despensa_llave.establecer_proponer(self.conn, 1, False)
        self.assertIsNone(despensa_llave.estado(self.conn, 1)["proponer"])

    def test_establecer_proponer_does_not_touch_another_person(self):
        despensa_llave.guardar(self.conn, 1, "llave-de-prueba-a")
        despensa_llave.guardar(self.conn, 2, "llave-de-prueba-b")
        despensa_llave.establecer_proponer(self.conn, 1, False)
        self.assertIs(despensa_llave.estado(self.conn, 1)["proponer"], False)
        self.assertIs(despensa_llave.estado(self.conn, 2)["proponer"], True)

    def test_guardar_a_new_key_leaves_proponer_untouched(self):
        despensa_llave.guardar(self.conn, 1, LLAVE_DEMO)
        despensa_llave.establecer_proponer(self.conn, 1, False)
        despensa_llave.guardar(self.conn, 1, "llave-de-prueba-nueva")
        self.assertIs(despensa_llave.estado(self.conn, 1)["proponer"], False)

    def test_marcar_rechazada_never_deletes_the_row(self):
        despensa_llave.guardar(self.conn, 1, LLAVE_DEMO)
        despensa_llave.marcar(self.conn, 1, "rechazada", error="401")
        self.assertEqual(despensa_llave.leer(self.conn, 1), LLAVE_DEMO)
        estado = despensa_llave.estado(self.conn, 1)
        self.assertEqual(estado["estado"], "rechazada")
        self.assertEqual(estado["ultimo_error"], "401")

    def test_marcar_sin_respuesta(self):
        despensa_llave.guardar(self.conn, 1, LLAVE_DEMO)
        despensa_llave.marcar(self.conn, 1, "sin_respuesta", error="0")
        self.assertEqual(despensa_llave.estado(self.conn, 1)["estado"], "sin_respuesta")

    def test_marcar_unknown_estado_raises(self):
        despensa_llave.guardar(self.conn, 1, LLAVE_DEMO)
        with self.assertRaises(ValueError):
            despensa_llave.marcar(self.conn, 1, "desconocido")

    def test_marcar_with_no_row_is_a_no_op(self):
        despensa_llave.marcar(self.conn, 1, "conectada")
        self.assertEqual(despensa_llave.estado(self.conn, 1)["estado"], None)

    def test_marcar_sin_respuesta_records_the_retry_after_instant(self):
        despensa_llave.guardar(self.conn, 1, LLAVE_DEMO)
        despensa_llave.marcar(self.conn, 1, "sin_respuesta", error="503",
                               reintentar_despues_de="2026-11-20T01:00:00+00:00")
        self.assertEqual(despensa_llave.estado(self.conn, 1)["reintentar_despues_de"],
                          "2026-11-20T01:00:00+00:00")

    def test_marcar_any_other_outcome_clears_a_stale_retry_after(self):
        despensa_llave.guardar(self.conn, 1, LLAVE_DEMO)
        despensa_llave.marcar(self.conn, 1, "sin_respuesta", error="503",
                               reintentar_despues_de="2026-11-20T01:00:00+00:00")
        despensa_llave.marcar(self.conn, 1, "conectada")
        self.assertIsNone(despensa_llave.estado(self.conn, 1)["reintentar_despues_de"])

    def test_avanzar_completa_records_the_date(self):
        despensa_llave.guardar(self.conn, 1, LLAVE_DEMO)
        despensa_llave.avanzar_completa(self.conn, 1, "2026-11-20")
        self.assertEqual(despensa_llave.estado(self.conn, 1)["completa_en"], "2026-11-20")

    def test_avanzar_completa_with_no_row_is_a_no_op(self):
        despensa_llave.avanzar_completa(self.conn, 1, "2026-11-20")
        self.assertIsNone(despensa_llave.estado(self.conn, 1)["completa_en"])

    def test_intento_reciente_false_with_no_rows(self):
        self.assertFalse(despensa_llave.intento_reciente(self.conn, [1, 2], 10))

    def test_intento_reciente_false_with_an_empty_person_list(self):
        self.assertFalse(despensa_llave.intento_reciente(self.conn, [], 10))

    def test_intento_reciente_true_right_after_marcar(self):
        despensa_llave.guardar(self.conn, 1, LLAVE_DEMO)
        despensa_llave.marcar(self.conn, 1, "conectada")
        self.assertTrue(despensa_llave.intento_reciente(self.conn, [1, 2], 10))

    def test_intento_reciente_sees_any_member_of_the_list(self):
        despensa_llave.guardar(self.conn, 2, LLAVE_DEMO)
        despensa_llave.marcar(self.conn, 2, "conectada")
        self.assertTrue(despensa_llave.intento_reciente(self.conn, [1, 2], 10))

    def test_intento_reciente_false_once_the_window_has_passed(self):
        despensa_llave.guardar(self.conn, 1, LLAVE_DEMO)
        despensa_llave.marcar(self.conn, 1, "conectada")
        self.conn.execute(
            "UPDATE despensa_llave SET estado_en = '2000-01-01T00:00:00+00:00' WHERE person_id = 1")
        self.conn.commit()
        self.assertFalse(despensa_llave.intento_reciente(self.conn, [1], 10))


class SinCifradoTest(unittest.TestCase):
    """Local mode with no BODY_TOKEN_KEY -- guardar raises SinCifrado, never a bare RuntimeError
    that would surface as a 500."""

    def setUp(self):
        self.conn = _fresh_db(self, "sin_cifrado.db")
        self._guardado = os.environ.pop(garmin_cuenta.KEY_ENV, None)
        if self._guardado is not None:
            self.addCleanup(lambda: os.environ.__setitem__(garmin_cuenta.KEY_ENV, self._guardado))

    def test_guardar_raises_sin_cifrado(self):
        with self.assertRaises(despensa_llave.SinCifrado):
            despensa_llave.guardar(self.conn, 1, LLAVE_DEMO)

    def test_nothing_is_stored_after_sin_cifrado(self):
        try:
            despensa_llave.guardar(self.conn, 1, LLAVE_DEMO)
        except despensa_llave.SinCifrado:
            pass
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) FROM despensa_llave WHERE person_id = 1").fetchone()[0], 0
        )


class GarminCifradoCompatibleTest(unittest.TestCase):
    """BODY-DESPENSA-LLAVE-1 ruling 2: body/garmin_cuenta.py's own guardar/leer now go through the
    shared cifrar/descifrar, with exactly the same associated data as before
    (b"body-garmin:" + person_id) -- an old-shape ciphertext, built the same way the pre-refactor
    code built it, still decrypts byte for byte."""

    def setUp(self):
        self.conn = _fresh_db(self, "compat.db")
        patcher = mock.patch.dict(os.environ, {garmin_cuenta.KEY_ENV: TOKEN_KEY_HEX})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_old_shape_ciphertext_still_decrypts(self):
        aesgcm = AESGCM(bytes.fromhex(TOKEN_KEY_HEX))
        nonce = os.urandom(12)
        ciphertext = aesgcm.encrypt(nonce, b"a-pre-refactor-token", b"body-garmin:1")
        self.conn.execute(
            "INSERT INTO garmin_cuenta (person_id, token_cifrado, nonce, conectado_en) VALUES "
            "(1, ?, ?, '2026-01-01T00:00:00+00:00')",
            (ciphertext, nonce),
        )
        self.conn.commit()
        self.assertEqual(garmin_cuenta.leer(self.conn, 1), "a-pre-refactor-token")


class MudanzaTest(unittest.TestCase):
    """Ruling 1 (ORCH-CARLOS-DELEGATES-TIER-1-1): a key encrypted under one host's BODY_TOKEN_KEY is
    not portable and is never moved, exactly like garmin_cuenta's token."""

    def setUp(self):
        self._orig_home, self._orig_db = config.BODY_HOME, config.DB_PATH
        self.tmp = Path(tempfile.mkdtemp(dir=TMP, prefix="body-despensa-mudanza-"))
        config.BODY_HOME = self.tmp
        config.DB_PATH = self.tmp / "host.db"
        self.source_path = self.tmp / "pc.db"
        patcher = mock.patch.dict(os.environ, {garmin_cuenta.KEY_ENV: TOKEN_KEY_HEX})
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        config.BODY_HOME, config.DB_PATH = self._orig_home, self._orig_db

    def test_despensa_llave_is_skipped_and_no_row_moves(self):
        source = db.connect(path=self.source_path)
        db.init(source)
        despensa_llave.guardar(source, db.DEFAULT_PERSON_ID, LLAVE_DEMO)
        source.commit()
        source.close()

        reports, ok = mudanza.importar(self.source_path, "sub-despensa-mudanza-test", apply=True)
        self.assertTrue(ok)
        by_name = {r.name: r for r in reports}
        self.assertTrue(by_name["despensa_llave"].skipped_table)
        self.assertIsNone(by_name["despensa_llave"].counts)
        self.assertEqual(
            mudanza.SKIPPED_TABLES["despensa_llave"],
            "key (encrypted under the source host's BODY_TOKEN_KEY; never moved -- the person "
            "pastes it again)",
        )

        dest = db.connect()
        self.addCleanup(dest.close)
        self.assertEqual(dest.execute("SELECT COUNT(*) FROM despensa_llave").fetchone()[0], 0)


client = TestClient(web.app, follow_redirects=False)


class SettingsPageTest(unittest.TestCase):
    """The Ajustes screen: status strings in es and en, the key never shown once saved, quitar,
    and the refusal lines. Local mode (TestClient's default here), no sign-in needed."""

    def setUp(self):
        self.conn = _fresh_db(self, "settings.db")
        patcher = mock.patch.dict(os.environ, {garmin_cuenta.KEY_ENV: TOKEN_KEY_HEX})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_not_connected_status_es(self):
        r = client.get("/settings")
        self.assertIn("Sin conectar", r.text)

    def test_not_connected_status_en(self):
        db.set_language(self.conn, "en", 1)
        self.conn.commit()
        r = client.get("/settings")
        self.assertIn("Not connected", r.text)

    def test_saving_a_key_shows_guardada_status_and_never_the_key(self):
        r = client.post("/settings/despensa", data={"llave": LLAVE_DEMO})
        self.assertEqual(r.status_code, 303)
        self.assertEqual(r.headers["location"], "/settings")
        page = client.get("/settings")
        self.assertIn("Llave guardada el", page.text)
        self.assertNotIn(LLAVE_DEMO, page.text)
        self.assertEqual(despensa_llave.leer(self.conn, 1), LLAVE_DEMO)

    def test_saving_a_key_shows_guardada_status_en(self):
        db.set_language(self.conn, "en", 1)
        self.conn.commit()
        client.post("/settings/despensa", data={"llave": LLAVE_DEMO})
        page = client.get("/settings")
        self.assertIn("Key saved on", page.text)
        self.assertNotIn(LLAVE_DEMO, page.text)

    def test_conectada_status(self):
        despensa_llave.guardar(self.conn, 1, LLAVE_DEMO)
        despensa_llave.marcar(self.conn, 1, "conectada")
        self.conn.commit()
        r = client.get("/settings")
        self.assertIn("Conectada", r.text)

    def test_rechazada_status_es_and_en(self):
        despensa_llave.guardar(self.conn, 1, LLAVE_DEMO)
        despensa_llave.marcar(self.conn, 1, "rechazada", error="403")
        self.conn.commit()
        r = client.get("/settings")
        self.assertIn("Hogar no aceptó la llave. Pega una nueva.", r.text)
        db.set_language(self.conn, "en", 1)
        self.conn.commit()
        r = client.get("/settings")
        self.assertIn("Hogar did not accept the key. Paste a new one.", r.text)

    def test_sin_respuesta_status(self):
        despensa_llave.guardar(self.conn, 1, LLAVE_DEMO)
        despensa_llave.marcar(self.conn, 1, "sin_respuesta", error="0")
        self.conn.commit()
        r = client.get("/settings")
        self.assertIn("Hogar no respondió la última vez.", r.text)

    def test_empty_key_shows_refusal_never_a_500(self):
        r = client.post("/settings/despensa", data={"llave": "   "})
        self.assertEqual(r.status_code, 303)
        self.assertIn("despensa_error=invalida", r.headers["location"])
        page = client.get(r.headers["location"])
        self.assertIn("Esa llave no parece válida.", page.text)
        self.assertIsNone(despensa_llave.leer(self.conn, 1))

    def test_whitespace_inside_key_refused(self):
        r = client.post("/settings/despensa", data={"llave": "llave con espacio"})
        self.assertIn("despensa_error=invalida", r.headers["location"])

    def test_no_cifrado_shows_refusal_never_a_500(self):
        guardado = os.environ.pop(garmin_cuenta.KEY_ENV, None)
        try:
            r = client.post("/settings/despensa", data={"llave": LLAVE_DEMO})
            self.assertEqual(r.status_code, 303)
            self.assertIn("despensa_error=sin_cifrado", r.headers["location"])
            page = client.get(r.headers["location"])
            self.assertIn("Este equipo no puede guardar llaves todavía.", page.text)
        finally:
            if guardado is not None:
                os.environ[garmin_cuenta.KEY_ENV] = guardado

    def test_quitar_route_removes_the_key_and_get_never_writes(self):
        despensa_llave.guardar(self.conn, 1, LLAVE_DEMO)
        self.conn.commit()
        r = client.post("/settings/despensa/quitar")
        self.assertEqual(r.status_code, 303)
        self.assertEqual(r.headers["location"], "/settings")
        self.assertIsNone(despensa_llave.leer(self.conn, 1))
        page = client.get("/settings")
        self.assertIn("Sin conectar", page.text)

    def test_get_settings_never_writes_a_despensa_row(self):
        client.get("/settings")
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) FROM despensa_llave").fetchone()[0], 0
        )

    def test_proponer_toggle_hidden_with_no_key_saved(self):
        r = client.get("/settings")
        self.assertNotIn("/settings/despensa/proponer", r.text)

    def test_proponer_toggle_shown_once_a_key_is_saved(self):
        despensa_llave.guardar(self.conn, 1, LLAVE_DEMO)
        self.conn.commit()
        r = client.get("/settings")
        self.assertIn("Descontar de la despensa las comidas hechas en casa", r.text)
        self.assertIn("/settings/despensa/proponer", r.text)

    def test_nivel_lectura_warning_shown_only_with_a_lectura_key(self):
        despensa_llave.guardar(self.conn, 1, LLAVE_DEMO)
        self.conn.commit()
        r = client.get("/settings")
        self.assertNotIn("Esta llave solo permite leer", r.text)
        despensa_llave.marcar_nivel(self.conn, 1, "lectura")
        self.conn.commit()
        r = client.get("/settings")
        self.assertIn("Esta llave solo permite leer", r.text)

    def test_proponer_toggle_posts_si(self):
        despensa_llave.guardar(self.conn, 1, LLAVE_DEMO)
        self.conn.commit()
        r = client.post("/settings/despensa/proponer", data={"valor": "no"})
        self.assertEqual(r.status_code, 303)
        self.assertIs(despensa_llave.estado(self.conn, 1)["proponer"], False)
        r = client.post("/settings/despensa/proponer", data={"valor": "si"})
        self.assertIs(despensa_llave.estado(self.conn, 1)["proponer"], True)


if __name__ == "__main__":
    unittest.main()
