"""BODY-DESPENSA-ENVIO-1: the outbox of pantry draw-down proposals a logged meal makes to Hogar
(body/despensa_envio.py). No network -- every Hogar call goes through the seam
body/despensa_adapter.py's own tests already patch (`_post_json`/`_get_json`); here the SAME
module-level functions (`despensa_adapter.proponer`/`consultar`) are patched directly, since
despensa_envio.py never reads a key itself (tests/test_despensa_adapter.py's own UnicoModuloTest
guards that). Invented demo keys and items only, never a real secret.
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

from tests._db import open_conn

from fastapi.testclient import TestClient

from body import config, db, despensa_envio, despensa_llave, garmin_cuenta, identity, web

TOKEN_KEY_HEX = "55" * 32
LLAVE_DEMO = "llave-de-prueba-envio-1"
client = TestClient(web.app, follow_redirects=False)


def _conn(case: unittest.TestCase, name: str = "a.db"):
    conn = open_conn(case, Path(tempfile.mkdtemp(dir=TMP)) / name)
    db.init(conn)
    patcher = mock.patch.dict(os.environ, {garmin_cuenta.KEY_ENV: TOKEN_KEY_HEX})
    patcher.start()
    case.addCleanup(patcher.stop)
    return conn


def _hogar(conn, hogar_id: str, *person_ids: int) -> None:
    for pid in person_ids:
        conn.execute(
            "INSERT INTO hogar_miembro (person_id, hogar_id, fuente, actualizado_at) "
            "VALUES (?, ?, 'local', '2026-01-01T00:00:00+00:00')", (pid, hogar_id))


def _producto_despensa(conn, hogar_id: str, item_id: int, nombre: str) -> int:
    cur = conn.execute(
        "INSERT INTO producto (hogar_id, origen, origen_ref, nombre, en_despensa, created_at) "
        "VALUES (?, 'despensa', ?, ?, 1, '2026-01-01T00:00:00+00:00')",
        (hogar_id, str(item_id), nombre),
    )
    return cur.lastrowid


def _producto_manual(conn, person_id: int, nombre: str) -> int:
    cur = conn.execute(
        "INSERT INTO producto (person_id, origen, nombre, created_at) VALUES (?, 'manual', ?, "
        "'2026-01-01T00:00:00+00:00')", (person_id, nombre),
    )
    return cur.lastrowid


def _elegible(conn, person_id: int = 1) -> None:
    despensa_llave.guardar(conn, person_id, LLAVE_DEMO)


def _filas(conn, comida_id: int) -> list:
    return conn.execute(
        "SELECT * FROM comida_despensa_envio WHERE comida_id = ? ORDER BY revision", (comida_id,)
    ).fetchall()


class ElegibleTest(unittest.TestCase):
    def setUp(self):
        self.conn = _conn(self)

    def test_false_with_no_key(self):
        self.assertFalse(despensa_envio.elegible(self.conn, 1))

    def test_true_once_a_key_is_saved(self):
        _elegible(self.conn)
        self.conn.commit()
        self.assertTrue(despensa_envio.elegible(self.conn, 1))

    def test_false_once_proponer_is_turned_off(self):
        _elegible(self.conn)
        despensa_llave.establecer_proponer(self.conn, 1, False)
        self.conn.commit()
        self.assertFalse(despensa_envio.elegible(self.conn, 1))

    def test_true_even_with_a_rejected_key(self):
        _elegible(self.conn)
        despensa_llave.marcar(self.conn, 1, "rechazada", "401")
        self.conn.commit()
        self.assertTrue(despensa_envio.elegible(self.conn, 1))


class ActualizarParaComidaTest(unittest.TestCase):
    """Ruling 5: db.crear_comida/corregir_comida/borrar_comida's own hooks into the outbox, in the
    SAME transaction as the meal."""

    def setUp(self):
        self.conn = _conn(self)
        _hogar(self.conn, "hogar-1", 1)
        _elegible(self.conn)
        self.huevos = _producto_despensa(self.conn, "hogar-1", 10, "Huevos")
        self.conn.commit()

    def test_creating_a_meal_with_a_despensa_product_writes_one_pending_row(self):
        comida_id = db.crear_comida(
            self.conn, 1, "2026-11-29", [{"metric_key": "protein_g", "amount": 10.0, "estimado": False}],
            "huevos", productos=[{"producto_id": self.huevos, "cantidad": 2.0, "unidad": "unidad",
                                   "nombre": "Huevos"}])
        filas = _filas(self.conn, comida_id)
        self.assertEqual(len(filas), 1)
        self.assertEqual(filas[0]["estado"], "pendiente")
        self.assertEqual(filas[0]["revision"], 1)
        self.assertEqual(filas[0]["origen"], "comida")
        lineas = json.loads(filas[0]["lineas_json"])
        self.assertEqual(lineas, [{"item_id": 10, "cantidad": 2, "unidad": "un", "se_acabo": False}])

    def test_creating_a_meal_with_only_a_manual_product_writes_nothing(self):
        manual = _producto_manual(self.conn, 1, "Algo casero")
        comida_id = db.crear_comida(
            self.conn, 1, "2026-11-29", [{"metric_key": "protein_g", "amount": 5.0, "estimado": True}],
            "casero", productos=[{"producto_id": manual, "cantidad": 1.0, "unidad": "unidad",
                                   "nombre": "Algo casero"}])
        self.assertEqual(_filas(self.conn, comida_id), [])

    def test_creating_a_meal_with_no_products_writes_nothing(self):
        comida_id = db.crear_comida(
            self.conn, 1, "2026-11-29", [{"metric_key": "kcal", "amount": 200.0, "estimado": True}], "algo")
        self.assertEqual(_filas(self.conn, comida_id), [])

    def test_not_elegible_writes_nothing(self):
        despensa_llave.establecer_proponer(self.conn, 1, False)
        self.conn.commit()
        comida_id = db.crear_comida(
            self.conn, 1, "2026-11-29", [{"metric_key": "protein_g", "amount": 10.0, "estimado": False}],
            "huevos", productos=[{"producto_id": self.huevos, "cantidad": 2.0, "unidad": "unidad",
                                   "nombre": "Huevos"}])
        self.assertEqual(_filas(self.conn, comida_id), [])

    def test_fractional_amount_is_sent_as_unknown(self):
        comida_id = db.crear_comida(
            self.conn, 1, "2026-11-29", [{"metric_key": "protein_g", "amount": 5.0, "estimado": False}],
            "medio huevo", productos=[{"producto_id": self.huevos, "cantidad": 0.5, "unidad": "unidad",
                                        "nombre": "Huevos"}])
        lineas = json.loads(_filas(self.conn, comida_id)[0]["lineas_json"])
        self.assertEqual(lineas, [{"item_id": 10, "cantidad": None, "unidad": None, "se_acabo": False}])

    def test_editing_an_unsent_row_replaces_it_with_a_new_revision(self):
        comida_id = db.crear_comida(
            self.conn, 1, "2026-11-29", [{"metric_key": "protein_g", "amount": 10.0, "estimado": False}],
            "huevos", productos=[{"producto_id": self.huevos, "cantidad": 2.0, "unidad": "unidad",
                                   "nombre": "Huevos"}])
        db.corregir_comida(self.conn, 1, comida_id, descripcion="huevos",
                            cantidades=[{"metric_key": "protein_g", "amount": 15.0, "estimado": False}],
                            productos=[{"producto_id": self.huevos, "cantidad": 3.0, "unidad": "unidad",
                                        "nombre": "Huevos"}])
        filas = _filas(self.conn, comida_id)
        self.assertEqual(len(filas), 1)
        self.assertEqual(filas[0]["revision"], 2)
        self.assertEqual(filas[0]["estado"], "pendiente")
        lineas = json.loads(filas[0]["lineas_json"])
        self.assertEqual(lineas[0]["cantidad"], 3)

    def test_editing_a_row_already_sent_adds_a_held_revision_on_top(self):
        comida_id = db.crear_comida(
            self.conn, 1, "2026-11-29", [{"metric_key": "protein_g", "amount": 10.0, "estimado": False}],
            "huevos", productos=[{"producto_id": self.huevos, "cantidad": 2.0, "unidad": "unidad",
                                   "nombre": "Huevos"}])
        self.conn.execute(
            "UPDATE comida_despensa_envio SET estado = 'enviada', estado_hogar = 'pendiente' "
            "WHERE comida_id = ?", (comida_id,))
        self.conn.commit()
        db.corregir_comida(self.conn, 1, comida_id, descripcion="huevos",
                            cantidades=[{"metric_key": "protein_g", "amount": 15.0, "estimado": False}],
                            productos=[{"producto_id": self.huevos, "cantidad": 3.0, "unidad": "unidad",
                                        "nombre": "Huevos"}])
        filas = _filas(self.conn, comida_id)
        self.assertEqual(len(filas), 2)
        self.assertEqual(filas[0]["estado"], "enviada")
        self.assertEqual(filas[1]["estado"], "retenida")
        self.assertEqual(filas[1]["revision"], 2)

    def test_editing_away_every_despensa_product_deletes_an_unsent_row(self):
        manual = _producto_manual(self.conn, 1, "Algo casero")
        comida_id = db.crear_comida(
            self.conn, 1, "2026-11-29", [{"metric_key": "protein_g", "amount": 10.0, "estimado": False}],
            "huevos", productos=[{"producto_id": self.huevos, "cantidad": 2.0, "unidad": "unidad",
                                   "nombre": "Huevos"}])
        db.corregir_comida(self.conn, 1, comida_id, descripcion="casero",
                            cantidades=[{"metric_key": "protein_g", "amount": 5.0, "estimado": True}],
                            productos=[{"producto_id": manual, "cantidad": 1.0, "unidad": "unidad",
                                        "nombre": "Algo casero"}])
        self.assertEqual(_filas(self.conn, comida_id), [])

    def test_editing_away_products_of_a_row_already_sent_leaves_it_untouched(self):
        comida_id = db.crear_comida(
            self.conn, 1, "2026-11-29", [{"metric_key": "protein_g", "amount": 10.0, "estimado": False}],
            "huevos", productos=[{"producto_id": self.huevos, "cantidad": 2.0, "unidad": "unidad",
                                   "nombre": "Huevos"}])
        self.conn.execute(
            "UPDATE comida_despensa_envio SET estado = 'enviada', estado_hogar = 'pendiente' "
            "WHERE comida_id = ?", (comida_id,))
        self.conn.commit()
        manual = _producto_manual(self.conn, 1, "Algo casero")
        db.corregir_comida(self.conn, 1, comida_id, descripcion="casero",
                            cantidades=[{"metric_key": "protein_g", "amount": 5.0, "estimado": True}],
                            productos=[{"producto_id": manual, "cantidad": 1.0, "unidad": "unidad",
                                        "nombre": "Algo casero"}])
        filas = _filas(self.conn, comida_id)
        self.assertEqual(len(filas), 1)
        self.assertEqual(filas[0]["estado"], "enviada")

    def test_deleting_a_meal_deletes_every_outbox_row_whatever_its_estado(self):
        comida_id = db.crear_comida(
            self.conn, 1, "2026-11-29", [{"metric_key": "protein_g", "amount": 10.0, "estimado": False}],
            "huevos", productos=[{"producto_id": self.huevos, "cantidad": 2.0, "unidad": "unidad",
                                   "nombre": "Huevos"}])
        self.conn.execute(
            "UPDATE comida_despensa_envio SET estado = 'enviada', estado_hogar = 'pendiente' "
            "WHERE comida_id = ?", (comida_id,))
        self.conn.commit()
        db.borrar_comida(self.conn, 1, comida_id)
        self.assertEqual(
            self.conn.execute(
                "SELECT COUNT(*) FROM comida_despensa_envio WHERE comida_id = ?", (comida_id,)
            ).fetchone()[0], 0)

    def test_two_despensa_lines_of_the_same_item_merge(self):
        comida_id = db.crear_comida(
            self.conn, 1, "2026-11-29", [{"metric_key": "protein_g", "amount": 20.0, "estimado": False}],
            "huevos y mas huevos",
            productos=[{"producto_id": self.huevos, "cantidad": 2.0, "unidad": "unidad", "nombre": "Huevos"},
                       {"producto_id": self.huevos, "cantidad": 1.0, "unidad": "unidad", "nombre": "Huevos"}])
        lineas = json.loads(_filas(self.conn, comida_id)[0]["lineas_json"])
        self.assertEqual(lineas, [{"item_id": 10, "cantidad": 3, "unidad": "un", "se_acabo": False}])


class CandidatosPasadosTest(unittest.TestCase):
    """Ruling 7: the past-meals matching."""

    def setUp(self):
        self.conn = _conn(self)
        _hogar(self.conn, "hogar-1", 1)
        _elegible(self.conn)
        self.huevos = _producto_despensa(self.conn, "hogar-1", 10, "Huevos")
        self.conn.commit()

    def test_validar_desde_refuses_a_future_date(self):
        with self.assertRaises(despensa_envio.FechaInvalida):
            despensa_envio.validar_desde(date(2026, 12, 1), date(2026, 11, 30))

    def test_validar_desde_refuses_more_than_60_days_back(self):
        with self.assertRaises(despensa_envio.FechaInvalida):
            despensa_envio.validar_desde(date(2026, 9, 1), date(2026, 11, 30))

    def test_validar_desde_accepts_today_and_60_days_back(self):
        despensa_envio.validar_desde(date(2026, 11, 30), date(2026, 11, 30))
        despensa_envio.validar_desde(date(2026, 10, 1), date(2026, 11, 30))

    def test_a_despensa_product_line_is_a_candidate(self):
        comida_id = db.crear_comida(
            self.conn, 1, "2026-11-25", [{"metric_key": "protein_g", "amount": 10.0, "estimado": False}],
            "huevos", productos=None)
        self.conn.execute(
            "INSERT INTO comida_producto (comida_id, producto_id, cantidad, unidad, created_at) "
            "VALUES (?, ?, 2.0, 'unidad', '2026-01-01T00:00:00+00:00')", (comida_id, self.huevos))
        self.conn.commit()
        candidatos = despensa_envio.candidatos_pasados(self.conn, 1, date(2026, 11, 20), date(2026, 11, 30))
        self.assertEqual([c["comida_id"] for c in candidatos], [comida_id])
        self.assertEqual(candidatos[0]["items"], ["Huevos"])

    def test_a_meal_with_no_products_matches_its_description_against_the_pantry(self):
        db.crear_comida(self.conn, 1, "2026-11-25",
                         [{"metric_key": "kcal", "amount": 100.0, "estimado": True}], "Comi Huevos al almuerzo")
        candidatos = despensa_envio.candidatos_pasados(self.conn, 1, date(2026, 11, 20), date(2026, 11, 30))
        self.assertEqual(len(candidatos), 1)
        self.assertEqual(candidatos[0]["items"], ["Huevos"])

    def test_accent_and_case_insensitive_match(self):
        db.crear_comida(self.conn, 1, "2026-11-25",
                         [{"metric_key": "kcal", "amount": 100.0, "estimado": True}], "comí HUEVOS fritos")
        candidatos = despensa_envio.candidatos_pasados(self.conn, 1, date(2026, 11, 20), date(2026, 11, 30))
        self.assertEqual(len(candidatos), 1)

    def test_a_meal_already_in_the_outbox_is_not_a_candidate_again(self):
        comida_id = db.crear_comida(
            self.conn, 1, "2026-11-25", [{"metric_key": "protein_g", "amount": 10.0, "estimado": False}],
            "huevos", productos=[{"producto_id": self.huevos, "cantidad": 2.0, "unidad": "unidad",
                                   "nombre": "Huevos"}])
        candidatos = despensa_envio.candidatos_pasados(self.conn, 1, date(2026, 11, 20), date(2026, 11, 30))
        self.assertEqual([c["comida_id"] for c in candidatos], [])
        self.assertIsNotNone(
            self.conn.execute("SELECT 1 FROM comida_despensa_envio WHERE comida_id = ?",
                               (comida_id,)).fetchone())

    def test_a_meal_naming_nothing_from_the_pantry_is_not_a_candidate(self):
        db.crear_comida(self.conn, 1, "2026-11-25",
                         [{"metric_key": "kcal", "amount": 100.0, "estimado": True}], "arroz con pollo")
        candidatos = despensa_envio.candidatos_pasados(self.conn, 1, date(2026, 11, 20), date(2026, 11, 30))
        self.assertEqual(candidatos, [])

    def test_with_no_household_returns_no_candidates(self):
        conn2 = _conn(self, "sin_hogar.db")
        despensa_llave.guardar(conn2, 1, LLAVE_DEMO)
        conn2.commit()
        db.crear_comida(conn2, 1, "2026-11-25",
                         [{"metric_key": "kcal", "amount": 100.0, "estimado": True}], "huevos")
        candidatos = despensa_envio.candidatos_pasados(conn2, 1, date(2026, 11, 20), date(2026, 11, 30))
        self.assertEqual(candidatos, [])

    # ---- BODY-DESPENSA-ENVIO-2 ruling 3: item names in the person's own language -------------

    def _comida_sin_outbox(self, descripcion: str) -> int:
        """Inserts the comida_producto line directly (bypassing crear_comida's own `productos`
        hook into the outbox) so the meal stays a past-meals CANDIDATE instead of being written
        straight to comida_despensa_envio -- same technique as
        test_a_despensa_product_line_is_a_candidate above."""
        comida_id = db.crear_comida(
            self.conn, 1, "2026-11-25", [{"metric_key": "protein_g", "amount": 10.0, "estimado": False}],
            descripcion, productos=None)
        self.conn.execute(
            "INSERT INTO comida_producto (comida_id, producto_id, cantidad, unidad, created_at) "
            "VALUES (?, ?, 2.0, 'unidad', '2026-01-01T00:00:00+00:00')", (comida_id, self.huevos))
        self.conn.commit()
        return comida_id

    def test_item_name_shown_in_english_when_person_is_english(self):
        self.conn.execute("UPDATE producto SET nombre_es = 'Huevos', nombre_en = 'Eggs' WHERE id = ?",
                           (self.huevos,))
        self.conn.execute("UPDATE person SET language = 'en' WHERE id = 1")
        comida_id = self._comida_sin_outbox("ate eggs")
        candidatos = despensa_envio.candidatos_pasados(self.conn, 1, date(2026, 11, 20), date(2026, 11, 30))
        self.assertEqual([c["items"] for c in candidatos if c["comida_id"] == comida_id], [["Eggs"]])

    def test_item_name_shown_in_spanish_when_person_is_spanish(self):
        self.conn.execute(
            "UPDATE producto SET nombre_es = 'Huevos frescos', nombre_en = 'Eggs' WHERE id = ?",
            (self.huevos,))
        comida_id = self._comida_sin_outbox("huevos")
        candidatos = despensa_envio.candidatos_pasados(self.conn, 1, date(2026, 11, 20), date(2026, 11, 30))
        self.assertEqual([c["items"] for c in candidatos if c["comida_id"] == comida_id], [["Huevos frescos"]])

    def test_item_with_neither_translation_falls_back_to_nombre(self):
        comida_id = self._comida_sin_outbox("huevos")
        candidatos = despensa_envio.candidatos_pasados(self.conn, 1, date(2026, 11, 20), date(2026, 11, 30))
        self.assertEqual([c["items"] for c in candidatos if c["comida_id"] == comida_id], [["Huevos"]])


class EnviarPasadasTest(unittest.TestCase):
    def setUp(self):
        self.conn = _conn(self)
        _hogar(self.conn, "hogar-1", 1)
        _elegible(self.conn)
        self.huevos = _producto_despensa(self.conn, "hogar-1", 10, "Huevos")
        self.conn.commit()

    def _candidato(self, day="2026-11-25", texto="comi huevos"):
        db.crear_comida(self.conn, 1, day, [{"metric_key": "kcal", "amount": 100.0, "estimado": True}], texto)
        self.conn.commit()
        return despensa_envio.candidatos_pasados(self.conn, 1, date(2026, 11, 20), date(2026, 11, 30))[0]

    def test_a_ticked_candidate_is_written_as_origen_pasada(self):
        candidato = self._candidato()
        n = despensa_envio.enviar_pasadas(
            self.conn, 1, [{"comida_id": candidato["comida_id"], "lineas_json": candidato["lineas_json"]}])
        self.assertEqual(n, 1)
        fila = _filas(self.conn, candidato["comida_id"])[0]
        self.assertEqual(fila["origen"], "pasada")
        self.assertEqual(fila["estado"], "pendiente")

    def test_an_untouched_candidate_is_not_written(self):
        self._candidato()
        n = despensa_envio.enviar_pasadas(self.conn, 1, [])
        self.assertEqual(n, 0)

    def test_a_meal_already_sent_is_skipped_not_duplicated(self):
        candidato = self._candidato()
        filas_arg = [{"comida_id": candidato["comida_id"], "lineas_json": candidato["lineas_json"]}]
        despensa_envio.enviar_pasadas(self.conn, 1, filas_arg)
        n = despensa_envio.enviar_pasadas(self.conn, 1, filas_arg)
        self.assertEqual(n, 0)
        self.assertEqual(len(_filas(self.conn, candidato["comida_id"])), 1)


class _DrainBase(unittest.TestCase):
    def setUp(self):
        self.conn = _conn(self)
        _hogar(self.conn, "hogar-1", 1)
        _elegible(self.conn)
        self.huevos = _producto_despensa(self.conn, "hogar-1", 10, "Huevos")
        self.conn.commit()

    def _pendiente(self, antiguedad_min: int = despensa_envio.VENTANA_DESHACER_MIN + 1) -> int:
        comida_id = db.crear_comida(
            self.conn, 1, "2026-11-29", [{"metric_key": "protein_g", "amount": 10.0, "estimado": False}],
            "huevos", productos=[{"producto_id": self.huevos, "cantidad": 2.0, "unidad": "unidad",
                                   "nombre": "Huevos"}])
        vieja = (datetime.now(timezone.utc) - timedelta(minutes=antiguedad_min)).isoformat(timespec="seconds")
        self.conn.execute("UPDATE comida_despensa_envio SET creada_en = ? WHERE comida_id = ?",
                           (vieja, comida_id))
        self.conn.commit()
        return comida_id


class EnviarPendientesTest(_DrainBase):
    def test_a_fresh_row_is_not_sent_yet(self):
        self._pendiente(antiguedad_min=0)
        with mock.patch("body.despensa_adapter.proponer") as m:
            resultado = despensa_envio.enviar_pendientes(self.conn, 1)
        m.assert_not_called()
        self.assertEqual(resultado, {"enviadas": 0, "rechazadas": 0, "en_espera": 0})

    def test_a_200_marks_the_row_enviada_with_its_propuesta_id(self):
        comida_id = self._pendiente()
        with mock.patch("body.despensa_adapter.proponer",
                         return_value=(201, {"propuesta_id": "p-1"}, None)):
            resultado = despensa_envio.enviar_pendientes(self.conn, 1)
        self.assertEqual(resultado, {"enviadas": 1, "rechazadas": 0, "en_espera": 0})
        fila = _filas(self.conn, comida_id)[0]
        self.assertEqual(fila["estado"], "enviada")
        self.assertEqual(fila["propuesta_id"], "p-1")
        self.assertEqual(fila["estado_hogar"], "pendiente")

    def test_a_422_marks_the_row_rechazada_with_a_code_only(self):
        self._pendiente()
        with mock.patch("body.despensa_adapter.proponer",
                         return_value=(422, {"error": "item_no_encontrado", "lineas": []}, None)):
            resultado = despensa_envio.enviar_pendientes(self.conn, 1)
        self.assertEqual(resultado["rechazadas"], 1)
        fila = self.conn.execute("SELECT estado, ultimo_error FROM comida_despensa_envio").fetchone()
        self.assertEqual(fila["estado"], "rechazada")
        self.assertEqual(fila["ultimo_error"], "item_no_encontrado")

    def test_a_401_stops_the_run_and_marks_the_key_rechazada(self):
        self._pendiente()
        with mock.patch("body.despensa_adapter.proponer", return_value=(401, {}, None)):
            resultado = despensa_envio.enviar_pendientes(self.conn, 1)
        self.assertEqual(resultado["en_espera"], 1)
        self.assertEqual(despensa_llave.estado(self.conn, 1)["estado"], "rechazada")

    def test_a_network_failure_stops_the_run_and_sets_a_backoff(self):
        self._pendiente()
        with mock.patch("body.despensa_adapter.proponer", return_value=(503, {}, "2026-11-30T01:00:00+00:00")):
            resultado = despensa_envio.enviar_pendientes(self.conn, 1)
        self.assertEqual(resultado["en_espera"], 1)
        estado = despensa_llave.estado(self.conn, 1)
        self.assertEqual(estado["estado"], "sin_respuesta")
        self.assertIsNotNone(estado["reintentar_despues_de"])

    def test_a_pending_backoff_makes_no_request_at_all(self):
        self._pendiente()
        despensa_llave.marcar(self.conn, 1, "sin_respuesta", "503",
                               reintentar_despues_de="2099-01-01T00:00:00+00:00")
        self.conn.commit()
        with mock.patch("body.despensa_adapter.proponer") as m:
            despensa_envio.enviar_pendientes(self.conn, 1)
        m.assert_not_called()

    def test_with_no_key_at_all_makes_no_request(self):
        conn2 = _conn(self, "sin_llave.db")
        resultado = despensa_envio.enviar_pendientes(conn2, 1)
        self.assertEqual(resultado, {"enviadas": 0, "rechazadas": 0, "en_espera": 0})

    def test_respects_the_per_person_cap(self):
        for i in range(despensa_envio.CAP_ENVIO_POR_PERSONA + 3):
            self._pendiente()
        with mock.patch("body.despensa_adapter.proponer",
                         return_value=(201, {"propuesta_id": "p"}, None)) as m:
            resultado = despensa_envio.enviar_pendientes(self.conn, 1)
        self.assertEqual(m.call_count, despensa_envio.CAP_ENVIO_POR_PERSONA)
        self.assertEqual(resultado["enviadas"], despensa_envio.CAP_ENVIO_POR_PERSONA)


class LeerResultadosTest(_DrainBase):
    def _enviada(self) -> int:
        comida_id = self._pendiente()
        self.conn.execute(
            "UPDATE comida_despensa_envio SET estado = 'enviada', estado_hogar = 'pendiente', "
            "propuesta_id = 'p-1' WHERE comida_id = ?", (comida_id,))
        self.conn.commit()
        return comida_id

    def test_a_200_updates_estado_hogar(self):
        comida_id = self._enviada()
        with mock.patch("body.despensa_adapter.consultar", return_value=(200, {"estado": "aplicada"}, None)):
            resultado = despensa_envio.leer_resultados(self.conn, 1)
        self.assertEqual(resultado["consultadas"], 1)
        fila = _filas(self.conn, comida_id)[0]
        self.assertEqual(fila["estado_hogar"], "aplicada")
        self.assertIsNotNone(fila["consultada_en"])

    def test_a_404_marks_vencida(self):
        self._enviada()
        with mock.patch("body.despensa_adapter.consultar", return_value=(404, {}, None)):
            resultado = despensa_envio.leer_resultados(self.conn, 1)
        self.assertEqual(resultado["vencidas"], 1)
        fila = self.conn.execute("SELECT estado_hogar FROM comida_despensa_envio").fetchone()
        self.assertEqual(fila["estado_hogar"], "vencida")

    def test_a_401_stops_and_marks_the_key_rechazada(self):
        self._enviada()
        with mock.patch("body.despensa_adapter.consultar", return_value=(401, {}, None)):
            despensa_envio.leer_resultados(self.conn, 1)
        self.assertEqual(despensa_llave.estado(self.conn, 1)["estado"], "rechazada")

    def test_an_already_queried_row_is_not_queried_again_within_the_window(self):
        self._enviada()
        with mock.patch("body.despensa_adapter.consultar", return_value=(200, {"estado": "pendiente"}, None)):
            despensa_envio.leer_resultados(self.conn, 1)
        with mock.patch("body.despensa_adapter.consultar") as m:
            despensa_envio.leer_resultados(self.conn, 1)
        m.assert_not_called()

    def test_with_no_key_at_all_makes_no_request(self):
        conn2 = _conn(self, "sin_llave2.db")
        resultado = despensa_envio.leer_resultados(conn2, 1)
        self.assertEqual(resultado, {"consultadas": 0, "vencidas": 0})


class EstadoDiaTest(unittest.TestCase):
    """Ruling 8: built and tested standalone -- wiring it into /day/{day} lives in
    body/rutas/hoy.py, outside this slice's touches."""

    def setUp(self):
        self.conn = _conn(self)
        _hogar(self.conn, "hogar-1", 1)
        _elegible(self.conn)
        self.huevos = _producto_despensa(self.conn, "hogar-1", 10, "Huevos")
        self.conn.commit()

    def _comida(self) -> int:
        return db.crear_comida(
            self.conn, 1, "2026-11-29", [{"metric_key": "protein_g", "amount": 10.0, "estimado": False}],
            "huevos", productos=[{"producto_id": self.huevos, "cantidad": 2.0, "unidad": "unidad",
                                   "nombre": "Huevos"}])

    def test_pendiente(self):
        comida_id = self._comida()
        self.assertEqual(despensa_envio.estado_dia(self.conn, 1, "2026-11-29"),
                          {comida_id: "despensa_envio.dia.pendiente"})

    def test_enviada_en_hogar(self):
        comida_id = self._comida()
        self.conn.execute(
            "UPDATE comida_despensa_envio SET estado = 'enviada', estado_hogar = 'pendiente' "
            "WHERE comida_id = ?", (comida_id,))
        self.conn.commit()
        self.assertEqual(despensa_envio.estado_dia(self.conn, 1, "2026-11-29"),
                          {comida_id: "despensa_envio.dia.en_hogar"})

    def test_newest_revision_wins(self):
        comida_id = self._comida()
        self.conn.execute(
            "UPDATE comida_despensa_envio SET estado = 'enviada', estado_hogar = 'pendiente' "
            "WHERE comida_id = ?", (comida_id,))
        self.conn.commit()
        db.corregir_comida(self.conn, 1, comida_id, descripcion="mas huevos",
                            cantidades=[{"metric_key": "protein_g", "amount": 15.0, "estimado": False}],
                            productos=[{"producto_id": self.huevos, "cantidad": 3.0, "unidad": "unidad",
                                        "nombre": "Huevos"}])
        self.assertEqual(despensa_envio.estado_dia(self.conn, 1, "2026-11-29"),
                          {comida_id: "despensa_envio.dia.retenida"})

    def test_empty_day_is_an_empty_dict(self):
        self.assertEqual(despensa_envio.estado_dia(self.conn, 1, "2026-11-29"), {})

    def test_every_estado_hogar_pair_has_a_key_in_both_languages(self):
        from body.i18n import _table
        es, en = _table("es"), _table("en")
        for key in despensa_envio._ESTADOS_DIA_TEXTO.values():
            self.assertIn(key, es, f"{key} missing from es.json")
            self.assertIn(key, en, f"{key} missing from en.json")


def _reset_web_db(tc: unittest.TestCase):
    """BODY-DESPENSA-ENVIO-2: /comida/despensa/enviar's own route-level checks (rulings 1, 2, 4
    and 5) live here rather than in tests/test_comida.py, which is not in this slice's `touches`
    -- the same precedent that file's own PickerRouteTest comment set for a route module whose
    test file is not touched."""
    orig = config.DB_PATH
    tc.addCleanup(lambda: setattr(config, "DB_PATH", orig))
    tc.addCleanup(web.app.dependency_overrides.clear)
    config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "despensa-envio-web.db"
    conn = db.connect()
    tc.addCleanup(conn.close)
    db.init(conn)
    conn.commit()
    web.app.dependency_overrides[identity.current_person_id] = lambda: 1
    return conn


class EnviarPasadasRouteRulingsTest(unittest.TestCase):
    def setUp(self):
        self.conn = _reset_web_db(self)
        patcher = mock.patch.dict(os.environ, {garmin_cuenta.KEY_ENV: TOKEN_KEY_HEX})
        patcher.start()
        self.addCleanup(patcher.stop)
        _hogar(self.conn, "hogar-1", 1)
        _elegible(self.conn)
        now = "2026-01-01T00:00:00+00:00"
        self.conn.execute(
            "INSERT INTO producto (hogar_id, origen, origen_ref, nombre, nombre_es, nombre_en, "
            "en_despensa, created_at) VALUES ('hogar-1', 'despensa', '10', 'Huevos', 'Huevos', "
            "'Eggs', 1, ?)", (now,))
        self.conn.commit()

    # ---- ruling 1: unchecked by default --------------------------------------------------------

    def test_get_shows_two_unchecked_checkboxes(self):
        db.crear_comida(self.conn, 1, "2026-11-01",
                         [{"metric_key": "kcal", "amount": 100.0, "estimado": True}], "comi huevos")
        db.crear_comida(self.conn, 1, "2026-11-02",
                         [{"metric_key": "kcal", "amount": 100.0, "estimado": True}], "comi mas huevos")
        self.conn.commit()
        r = client.get("/comida/despensa/enviar?desde=2026-10-25")
        self.assertEqual(r.text.count('name="marcar"'), 2)
        self.assertNotIn("checked", r.text)

    def test_post_with_nothing_ticked_writes_nothing_and_shows_no_success_line(self):
        db.crear_comida(self.conn, 1, "2026-11-01",
                         [{"metric_key": "kcal", "amount": 100.0, "estimado": True}], "comi huevos")
        self.conn.commit()
        r = client.post("/comida/despensa/enviar", data={"desde": "2026-10-25"})
        self.assertEqual(r.status_code, 303)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM comida_despensa_envio").fetchone()[0], 0)
        page = client.get(r.headers["location"])
        self.assertNotIn("en camino a Hogar", page.text)

    # ---- ruling 2: date and time, in the person's language -------------------------------------

    def test_row_shows_short_date_and_time_in_spanish(self):
        db.crear_comida(self.conn, 1, "2026-11-28",
                         [{"metric_key": "kcal", "amount": 100.0, "estimado": True}], "comi huevos",
                         ts_local="2026-11-28T08:15:00")
        self.conn.commit()
        r = client.get("/comida/despensa/enviar?desde=2026-11-20")
        self.assertIn("28 nov 2026&nbsp;· 08:15&nbsp;— comi huevos", r.text)

    def test_row_shows_short_date_and_time_in_english(self):
        self.conn.execute("UPDATE person SET language = 'en' WHERE id = 1")
        self.conn.commit()
        db.crear_comida(self.conn, 1, "2026-11-28",
                         [{"metric_key": "kcal", "amount": 100.0, "estimado": True}], "ate eggs",
                         ts_local="2026-11-28T08:15:00")
        self.conn.commit()
        r = client.get("/comida/despensa/enviar?desde=2026-11-20")
        self.assertIn("28 Nov 2026&nbsp;· 08:15&nbsp;— ate eggs", r.text)

    def test_row_with_no_ts_local_omits_the_time(self):
        db.crear_comida(self.conn, 1, "2026-11-28",
                         [{"metric_key": "kcal", "amount": 100.0, "estimado": True}], "comi huevos")
        self.conn.commit()
        r = client.get("/comida/despensa/enviar?desde=2026-11-20")
        self.assertIn("28 nov 2026&nbsp;— comi huevos", r.text)
        self.assertNotIn("28 nov 2026&nbsp;· ", r.text)

    # ---- ruling 4: the words -------------------------------------------------------------------

    def test_explica_no_longer_repeats_the_tick_sentence(self):
        r = client.get("/comida/despensa/enviar")
        self.assertIn(
            "Elige comidas que ya registraste y pide a Hogar que las descuente de tu despensa.", r.text)
        self.assertNotIn("Solo se envían las que marques abajo.", r.text)

    def test_nota_marcadas_shown_once_above_the_list(self):
        db.crear_comida(self.conn, 1, "2026-11-01",
                         [{"metric_key": "kcal", "amount": 100.0, "estimado": True}], "comi huevos")
        self.conn.commit()
        r = client.get("/comida/despensa/enviar?desde=2026-10-25")
        nota = "Solo se envían las que marques. Si ya bajaste algo de la despensa a mano, no lo marques."
        self.assertEqual(r.text.count(nota), 1)
        self.assertLess(r.text.index(nota), r.text.index('name="marcar"'))

    def test_empty_state_text(self):
        r = client.get("/comida/despensa/enviar")
        self.assertIn("No hay comidas con productos de tu despensa en esas fechas.", r.text)

    # ---- ruling 5: singular and plural -----------------------------------------------------------

    def test_success_line_is_singular_for_one_meal(self):
        comida_id = db.crear_comida(self.conn, 1, "2026-11-01",
                                     [{"metric_key": "kcal", "amount": 100.0, "estimado": True}], "comi huevos")
        self.conn.commit()
        lineas_json = '[{"item_id": 10, "cantidad": null, "unidad": null, "se_acabo": false}]'
        r = client.post("/comida/despensa/enviar", data={
            "marcar": [str(comida_id)], f"lineas_{comida_id}": lineas_json,
        })
        page = client.get(r.headers["location"])
        self.assertIn("1 comida en camino a Hogar.", page.text)
        self.assertNotIn("1 comidas en camino a Hogar.", page.text)

    def test_success_line_stays_plural_for_more_than_one_meal(self):
        ids = [db.crear_comida(self.conn, 1, day,
                                [{"metric_key": "kcal", "amount": 100.0, "estimado": True}], "comi huevos")
               for day in ("2026-11-01", "2026-11-02")]
        self.conn.commit()
        lineas_json = '[{"item_id": 10, "cantidad": null, "unidad": null, "se_acabo": false}]'
        data = {"marcar": [str(i) for i in ids]}
        for i in ids:
            data[f"lineas_{i}"] = lineas_json
        r = client.post("/comida/despensa/enviar", data=data)
        page = client.get(r.headers["location"])
        self.assertIn("2 comidas en camino a Hogar.", page.text)


if __name__ == "__main__":
    unittest.main()
