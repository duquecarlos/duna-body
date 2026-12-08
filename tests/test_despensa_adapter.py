"""BODY-DESPENSA-LECTOR-1: body/despensa_adapter.py -- the one module that talks to Hogar for the
household pantry. No network: the one seam (`_get_json`) is patched in every test. Invented demo
keys and items only, never a real secret, never a real health figure.
"""
from __future__ import annotations

import os
import pathlib
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

from tests._db import open_conn

from body import config, db, despensa_adapter, despensa_llave, garmin_cuenta

TOKEN_KEY_HEX = "44" * 32
LLAVE_DEMO = "llave-de-prueba-lector-1"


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


def _item(id_, nombre, actualizado_en, **extra) -> dict:
    base = {"id": id_, "nombre": nombre, "nombre_es": None, "nombre_en": None, "alias": [],
             "marca": None, "tamano_neto": None, "tamano_unidad": None, "codigo_barras": None,
             "en_despensa": True, "comprado_en": None, "actualizado_en": actualizado_en}
    base.update(extra)
    return base


def _ok(hogar_id: str, items: list[dict]):
    return 200, {"household": hogar_id, "escrito_en": "2026-11-29T00:00:00+00:00", "items": items}, None


class PrimerLecturaCompletaTest(unittest.TestCase):
    def setUp(self):
        self.conn = _conn(self)
        _hogar(self.conn, "hogar-1", 1)
        despensa_llave.guardar(self.conn, 1, LLAVE_DEMO)
        self.conn.commit()

    def test_first_read_has_no_desde_and_writes_every_item(self):
        items = [_item(10, "Huevos", "2026-11-29T08:00:00+00:00"),
                 _item(11, "Leche", "2026-11-29T08:05:00+00:00")]
        with mock.patch("body.despensa_adapter._get_json", return_value=_ok("hogar-1", items)) as m:
            resultado = despensa_adapter.sincronizar(self.conn, 1)
        self.assertEqual(resultado, {"estado": "ok", "items": 2})
        url = m.call_args[0][0]
        self.assertNotIn("desde=", url)
        filas = self.conn.execute(
            "SELECT nombre, en_despensa, hogar_id, origen, origen_ref FROM producto "
            "WHERE origen = 'despensa' ORDER BY origen_ref").fetchall()
        self.assertEqual([dict(f) for f in filas], [
            {"nombre": "Huevos", "en_despensa": 1, "hogar_id": "hogar-1", "origen": "despensa", "origen_ref": "10"},
            {"nombre": "Leche", "en_despensa": 1, "hogar_id": "hogar-1", "origen": "despensa", "origen_ref": "11"},
        ])

    def test_marks_the_key_conectada(self):
        with mock.patch("body.despensa_adapter._get_json", return_value=_ok("hogar-1", [])):
            despensa_adapter.sincronizar(self.conn, 1)
        self.assertEqual(despensa_llave.estado(self.conn, 1)["estado"], "conectada")

    def test_the_key_itself_is_never_sent_in_the_url(self):
        with mock.patch("body.despensa_adapter._get_json", return_value=_ok("hogar-1", [])) as m:
            despensa_adapter.sincronizar(self.conn, 1)
        self.assertNotIn(LLAVE_DEMO, m.call_args[0][0])


class DeltaLecturaTest(unittest.TestCase):
    """Ruling 2: once this person has done a full read today, a later call the same day sends
    `desde` -- the newest `sincronizado_en` this household's own despensa rows hold."""

    def setUp(self):
        self.conn = _conn(self)
        _hogar(self.conn, "hogar-1", 1)
        despensa_llave.guardar(self.conn, 1, LLAVE_DEMO)
        self.conn.commit()
        with mock.patch("body.despensa_adapter._get_json",
                         return_value=_ok("hogar-1", [_item(10, "Huevos", "2026-11-29T08:00:00+00:00")])):
            despensa_adapter.sincronizar(self.conn, 1)

    def test_second_call_the_same_day_sends_desde(self):
        with mock.patch("body.despensa_adapter._get_json",
                         return_value=_ok("hogar-1", [])) as m:
            despensa_adapter.sincronizar(self.conn, 1)
        self.assertIn("desde=2026-11-29T08%3A00%3A00%2B00%3A00", m.call_args[0][0])

    def test_delta_upserts_a_changed_item_in_place(self):
        cambiado = _item(10, "Huevos AA", "2026-11-29T09:00:00+00:00")
        with mock.patch("body.despensa_adapter._get_json", return_value=_ok("hogar-1", [cambiado])):
            despensa_adapter.sincronizar(self.conn, 1)
        filas = self.conn.execute("SELECT nombre FROM producto WHERE origen = 'despensa'").fetchall()
        self.assertEqual([dict(f)["nombre"] for f in filas], ["Huevos AA"])


class ItemAusenteTest(unittest.TestCase):
    """Ruling 3: an item missing from a FULL read goes en_despensa=0, never deleted -- a meal
    already logged keeps naming it."""

    def setUp(self):
        self.conn = _conn(self)
        _hogar(self.conn, "hogar-1", 1)
        despensa_llave.guardar(self.conn, 1, LLAVE_DEMO)
        self.conn.commit()
        with mock.patch("body.despensa_adapter._get_json",
                         return_value=_ok("hogar-1", [_item(10, "Huevos", "2026-11-29T08:00:00+00:00")])):
            despensa_adapter.sincronizar(self.conn, 1)

    def test_item_missing_from_a_later_full_read_is_marked_gone_not_deleted(self):
        # Force the next call to be a full read again, as if a new UTC day had started.
        self.conn.execute("UPDATE despensa_llave SET completa_en = '2000-01-01' WHERE person_id = 1")
        self.conn.commit()
        with mock.patch("body.despensa_adapter._get_json", return_value=_ok("hogar-1", [])):
            despensa_adapter.sincronizar(self.conn, 1)
        fila = self.conn.execute("SELECT en_despensa FROM producto WHERE origen_ref = '10'").fetchone()
        self.assertIsNotNone(fila)
        self.assertEqual(fila["en_despensa"], 0)

    def test_item_missing_survives_in_an_already_logged_meal(self):
        producto_id = self.conn.execute("SELECT id FROM producto WHERE origen_ref = '10'").fetchone()[0]
        db.crear_comida(self.conn, 1, "2026-11-29",
                         [{"metric_key": "protein_g", "amount": 10.0, "estimado": False}], "huevos",
                         productos=[{"producto_id": producto_id, "cantidad": 1.0, "unidad": "unidad",
                                     "nombre": "Huevos"}])
        self.conn.execute("UPDATE despensa_llave SET completa_en = '2000-01-01' WHERE person_id = 1")
        self.conn.commit()
        with mock.patch("body.despensa_adapter._get_json", return_value=_ok("hogar-1", [])):
            despensa_adapter.sincronizar(self.conn, 1)
        fila = self.conn.execute(
            "SELECT 1 FROM comida_producto WHERE producto_id = ?", (producto_id,)).fetchone()
        self.assertIsNotNone(fila)


class RespuestasDeHogarTest(unittest.TestCase):
    def setUp(self):
        self.conn = _conn(self)
        _hogar(self.conn, "hogar-1", 1)
        despensa_llave.guardar(self.conn, 1, LLAVE_DEMO)
        self.conn.commit()

    def _sincronizar(self, estado_http, body=None, retry_after=None):
        with mock.patch("body.despensa_adapter._get_json",
                         return_value=(estado_http, body or {}, retry_after)):
            return despensa_adapter.sincronizar(self.conn, 1)

    def test_401_marks_rechazada_and_keeps_the_key(self):
        self._sincronizar(401)
        self.assertEqual(despensa_llave.estado(self.conn, 1)["estado"], "rechazada")
        self.assertEqual(despensa_llave.leer(self.conn, 1), LLAVE_DEMO)

    def test_403_marks_rechazada(self):
        self._sincronizar(403)
        self.assertEqual(despensa_llave.estado(self.conn, 1)["estado"], "rechazada")

    def test_503_marks_sin_respuesta_and_honours_retry_after(self):
        self._sincronizar(503, retry_after="120")
        estado = despensa_llave.estado(self.conn, 1)
        self.assertEqual(estado["estado"], "sin_respuesta")
        self.assertIsNotNone(estado["reintentar_despues_de"])

    def test_a_non_503_outcome_clears_a_stale_retry_after(self):
        self._sincronizar(503, retry_after="120")
        self.assertIsNotNone(despensa_llave.estado(self.conn, 1)["reintentar_despues_de"])
        self._sincronizar(401)
        self.assertIsNone(despensa_llave.estado(self.conn, 1)["reintentar_despues_de"])

    def test_network_failure_0_marks_sin_respuesta(self):
        self._sincronizar(0)
        self.assertEqual(despensa_llave.estado(self.conn, 1)["estado"], "sin_respuesta")

    def test_malformed_body_marks_sin_respuesta(self):
        self._sincronizar(200, body={"household": "hogar-1", "items": "not-a-list"})
        self.assertEqual(despensa_llave.estado(self.conn, 1)["estado"], "sin_respuesta")

    def test_no_producto_row_is_ever_written_on_a_failure(self):
        self._sincronizar(503)
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) FROM producto WHERE origen = 'despensa'").fetchone()[0], 0)


class HogarDistintoTest(unittest.TestCase):
    """Body's own household compare (a second guard, never a substitute for Hogar's own)."""

    def setUp(self):
        self.conn = _conn(self)
        _hogar(self.conn, "hogar-1", 1)
        despensa_llave.guardar(self.conn, 1, LLAVE_DEMO)
        self.conn.commit()

    def test_household_mismatch_stores_nothing_and_marks_rechazada(self):
        with mock.patch("body.despensa_adapter._get_json",
                         return_value=_ok("hogar-OTRO", [_item(10, "Huevos", "2026-11-29T08:00:00+00:00")])):
            resultado = despensa_adapter.sincronizar(self.conn, 1)
        self.assertEqual(resultado, {"estado": "error", "motivo": "hogar_distinto"})
        self.assertEqual(despensa_llave.estado(self.conn, 1)["estado"], "rechazada")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM producto").fetchone()[0], 0)


class SinHogarOSinLlaveTest(unittest.TestCase):
    def test_no_household_at_all_makes_no_request(self):
        conn = _conn(self, "sin_hogar.db")
        with mock.patch("body.despensa_adapter._get_json") as m:
            resultado = despensa_adapter.sincronizar(conn, 1)
        self.assertEqual(resultado, {"estado": "sin_hogar"})
        m.assert_not_called()

    def test_no_key_saved_makes_no_request(self):
        conn = _conn(self, "sin_llave.db")
        _hogar(conn, "hogar-1", 1)
        conn.commit()
        with mock.patch("body.despensa_adapter._get_json") as m:
            resultado = despensa_adapter.sincronizar(conn, 1)
        self.assertEqual(resultado, {"estado": "sin_llave"})
        m.assert_not_called()


class DosHogaresTest(unittest.TestCase):
    def test_two_households_never_mix(self):
        conn = _conn(self, "dos.db")
        conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'B')")
        _hogar(conn, "hogar-1", 1)
        _hogar(conn, "hogar-2", 2)
        despensa_llave.guardar(conn, 1, "llave-a")
        despensa_llave.guardar(conn, 2, "llave-b")
        conn.commit()
        with mock.patch("body.despensa_adapter._get_json",
                         return_value=_ok("hogar-1", [_item(10, "Solo de hogar 1", "2026-11-29T08:00:00+00:00")])):
            despensa_adapter.sincronizar(conn, 1)
        with mock.patch("body.despensa_adapter._get_json",
                         return_value=_ok("hogar-2", [_item(20, "Solo de hogar 2", "2026-11-29T08:00:00+00:00")])):
            despensa_adapter.sincronizar(conn, 2)
        nombres_1 = {r["nombre"] for r in conn.execute("SELECT nombre FROM producto WHERE hogar_id = 'hogar-1'")}
        nombres_2 = {r["nombre"] for r in conn.execute("SELECT nombre FROM producto WHERE hogar_id = 'hogar-2'")}
        self.assertEqual(nombres_1, {"Solo de hogar 1"})
        self.assertEqual(nombres_2, {"Solo de hogar 2"})


class CamposYAliasTest(unittest.TestCase):
    def setUp(self):
        self.conn = _conn(self)
        _hogar(self.conn, "hogar-1", 1)
        despensa_llave.guardar(self.conn, 1, LLAVE_DEMO)
        self.conn.commit()

    def test_stores_alias_as_json_and_tamano_unidad_outside_the_set_as_null(self):
        item = _item(10, "Churrasco", "2026-11-29T08:00:00+00:00", alias=["Districarnes"],
                     tamano_unidad="litros", marca="Zenu")
        with mock.patch("body.despensa_adapter._get_json", return_value=_ok("hogar-1", [item])):
            despensa_adapter.sincronizar(self.conn, 1)
        fila = self.conn.execute("SELECT alias, tamano_unidad, marca FROM producto WHERE origen_ref = '10'").fetchone()
        import json
        self.assertEqual(json.loads(fila["alias"]), ["Districarnes"])
        self.assertIsNone(fila["tamano_unidad"])
        self.assertEqual(fila["marca"], "Zenu")

    def test_invalid_item_is_skipped_not_raised(self):
        with mock.patch("body.despensa_adapter._get_json",
                         return_value=_ok("hogar-1", [{"id": 10}])):  # no nombre, no actualizado_en
            resultado = despensa_adapter.sincronizar(self.conn, 1)
        self.assertEqual(resultado, {"estado": "ok", "items": 0})


class AplicarOProponerTest(unittest.TestCase):
    """BODY-DESPENSA-EN-CASA-1 ruling 3: the sender's own three calls, same seam-patching
    discipline as `sincronizar` above -- body/despensa_envio.py never reads the key itself."""

    def setUp(self):
        self.conn = _conn(self)
        _hogar(self.conn, "hogar-1", 1)
        despensa_llave.guardar(self.conn, 1, LLAVE_DEMO)
        self.conn.commit()

    def test_posts_the_body_and_resolves_propuesta_id(self):
        with mock.patch("body.despensa_adapter._post_json",
                         return_value=(201, {"propuesta_id": "abc-1", "estado": "aplicada", "aplicadas": 1,
                                             "lineas": [], "por_revisar": [], "aplicada_en": "2026-11-29T08:00:00+00:00"},
                                       None)) as m:
            status, cuerpo, reintentar = despensa_adapter.aplicar_o_proponer(
                self.conn, 1, {"origen": "body", "origen_id": "x", "momento": "2026-11-29T08:00:00+00:00",
                                "comida": "desayuno: huevos", "usados": [{"item_id": 10}], "aplicar": True})
        self.assertEqual(status, 201)
        self.assertEqual(cuerpo["propuesta_id"], "abc-1")
        self.assertEqual(cuerpo["aplicadas"], 1)
        self.assertIsNone(reintentar)
        self.assertTrue(m.call_args[0][0].endswith("/api/hogar/despensa/propuestas"))
        self.assertNotIn(LLAVE_DEMO, m.call_args[0][0])

    def test_a_200_or_201_marks_the_key_escritura(self):
        with mock.patch("body.despensa_adapter._post_json",
                         return_value=(201, {"propuesta_id": "abc-1", "estado": "aplicada"}, None)):
            despensa_adapter.aplicar_o_proponer(self.conn, 1, {"aplicar": True})
        self.assertEqual(despensa_llave.estado(self.conn, 1)["nivel"], "escritura")

    def test_403_aplicar_requiere_escritura_marks_the_key_lectura(self):
        with mock.patch("body.despensa_adapter._post_json",
                         return_value=(403, {"error": "aplicar_requiere_escritura"}, None)):
            status, cuerpo, _reintentar = despensa_adapter.aplicar_o_proponer(self.conn, 1, {"aplicar": True})
        self.assertEqual(status, 403)
        self.assertEqual(cuerpo["error"], "aplicar_requiere_escritura")
        self.assertEqual(despensa_llave.estado(self.conn, 1)["nivel"], "lectura")

    def test_with_no_key_saved_makes_no_request(self):
        conn = _conn(self, "sin_llave_proponer.db")
        _hogar(conn, "hogar-1", 1)
        conn.commit()
        with mock.patch("body.despensa_adapter._post_json") as m:
            status, cuerpo, reintentar = despensa_adapter.aplicar_o_proponer(conn, 1, {})
        self.assertEqual((status, cuerpo, reintentar), (0, {}, None))
        m.assert_not_called()

    def test_422_is_returned_as_is(self):
        with mock.patch("body.despensa_adapter._post_json",
                         return_value=(422, {"error": "lineas_invalidas"}, None)):
            status, cuerpo, _reintentar = despensa_adapter.aplicar_o_proponer(self.conn, 1, {})
        self.assertEqual(status, 422)
        self.assertEqual(cuerpo["error"], "lineas_invalidas")

    def test_503_resolves_retry_after(self):
        with mock.patch("body.despensa_adapter._post_json", return_value=(503, {}, "120")):
            status, _cuerpo, reintentar = despensa_adapter.aplicar_o_proponer(self.conn, 1, {})
        self.assertEqual(status, 503)
        self.assertIsNotNone(reintentar)

    def test_200_with_estado_pendiente_is_a_plain_proposal(self):
        with mock.patch("body.despensa_adapter._post_json",
                         return_value=(200, {"propuesta_id": "abc-1", "estado": "pendiente", "enlace": "https://x"},
                                       None)):
            status, cuerpo, _reintentar = despensa_adapter.aplicar_o_proponer(self.conn, 1, {})
        self.assertEqual(status, 200)
        self.assertEqual(cuerpo["estado"], "pendiente")
        self.assertEqual(cuerpo["enlace"], "https://x")

    def test_null_antes_despues_in_lineas_parses_without_error(self):
        """Main 3 Dec, duna-hogar 2f6838c: item_desconocido carries antes/despues null."""
        with mock.patch("body.despensa_adapter._post_json", return_value=(201, {
            "propuesta_id": "abc-1", "estado": "aplicada", "aplicadas": 1,
            "lineas": [{"item_id": 99, "hizo": "por_revisar", "antes": None, "despues": None,
                        "motivo": "item_desconocido"}],
            "por_revisar": [{"lista": "usados", "linea": 0, "motivo": "item_desconocido"}],
        }, None)):
            status, cuerpo, _reintentar = despensa_adapter.aplicar_o_proponer(self.conn, 1, {"aplicar": True})
        self.assertEqual(status, 201)
        self.assertEqual(cuerpo["lineas"][0]["antes"], None)
        self.assertEqual(cuerpo["por_revisar"][0]["motivo"], "item_desconocido")


class RevisarTest(unittest.TestCase):
    """PUT /api/hogar/despensa/propuestas/origen/body/{origen_id} -- an edit after the cut."""

    def setUp(self):
        self.conn = _conn(self)
        _hogar(self.conn, "hogar-1", 1)
        despensa_llave.guardar(self.conn, 1, LLAVE_DEMO)
        self.conn.commit()

    def test_put_hits_the_origen_path_with_the_right_method(self):
        with mock.patch("body.despensa_adapter._post_json",
                         return_value=(200, {"estado": "aplicada", "aplicadas": 1}, None)) as m:
            status, cuerpo, _reintentar = despensa_adapter.revisar(self.conn, 1, "body-abc", {"usados": []})
        self.assertEqual(status, 200)
        self.assertEqual(cuerpo["aplicadas"], 1)
        self.assertTrue(m.call_args[0][0].endswith("/api/hogar/despensa/propuestas/origen/body/body-abc"))
        self.assertEqual(m.call_args.kwargs.get("metodo"), "PUT")

    def test_409_cambio_is_returned_as_is(self):
        with mock.patch("body.despensa_adapter._post_json",
                         return_value=(409, {"error": "cambio", "items": [10, 11]}, None)):
            status, cuerpo, _reintentar = despensa_adapter.revisar(self.conn, 1, "body-abc", {})
        self.assertEqual(status, 409)
        self.assertEqual(cuerpo["items"], [10, 11])

    def test_409_cerrada_is_returned_as_is(self):
        with mock.patch("body.despensa_adapter._post_json",
                         return_value=(409, {"error": "cerrada", "estado": "vencida"}, None)):
            status, cuerpo, _reintentar = despensa_adapter.revisar(self.conn, 1, "body-abc", {})
        self.assertEqual(status, 409)
        self.assertEqual(cuerpo["estado"], "vencida")

    def test_403_requiere_escritura_marks_the_key_lectura(self):
        with mock.patch("body.despensa_adapter._post_json",
                         return_value=(403, {"error": "requiere_escritura"}, None)):
            despensa_adapter.revisar(self.conn, 1, "body-abc", {})
        self.assertEqual(despensa_llave.estado(self.conn, 1)["nivel"], "lectura")

    def test_404_is_returned_as_is(self):
        with mock.patch("body.despensa_adapter._post_json", return_value=(404, {"error": "no_encontrada"}, None)):
            status, cuerpo, _reintentar = despensa_adapter.revisar(self.conn, 1, "body-abc", {})
        self.assertEqual(status, 404)

    def test_with_no_key_saved_makes_no_request(self):
        conn = _conn(self, "sin_llave_revisar.db")
        _hogar(conn, "hogar-1", 1)
        conn.commit()
        with mock.patch("body.despensa_adapter._post_json") as m:
            status, cuerpo, reintentar = despensa_adapter.revisar(conn, 1, "body-abc", {})
        self.assertEqual((status, cuerpo, reintentar), (0, {}, None))
        m.assert_not_called()


class EliminarTest(unittest.TestCase):
    """DELETE /api/hogar/despensa/propuestas/origen/body/{origen_id} -- bought, or deleted."""

    def setUp(self):
        self.conn = _conn(self)
        _hogar(self.conn, "hogar-1", 1)
        despensa_llave.guardar(self.conn, 1, LLAVE_DEMO)
        self.conn.commit()

    def test_delete_hits_the_origen_path_with_the_right_method(self):
        with mock.patch("body.despensa_adapter._post_json",
                         return_value=(200, {"estado": "deshecha"}, None)) as m:
            status, cuerpo, _reintentar = despensa_adapter.eliminar(self.conn, 1, "body-abc")
        self.assertEqual(status, 200)
        self.assertEqual(cuerpo["estado"], "deshecha")
        self.assertTrue(m.call_args[0][0].endswith("/api/hogar/despensa/propuestas/origen/body/body-abc"))
        self.assertEqual(m.call_args.kwargs.get("metodo"), "DELETE")

    def test_404_is_returned_as_is_and_counts_as_done(self):
        with mock.patch("body.despensa_adapter._post_json", return_value=(404, {"error": "no_encontrada"}, None)):
            status, cuerpo, _reintentar = despensa_adapter.eliminar(self.conn, 1, "body-abc")
        self.assertEqual(status, 404)

    def test_403_requiere_escritura_marks_the_key_lectura(self):
        with mock.patch("body.despensa_adapter._post_json",
                         return_value=(403, {"error": "requiere_escritura"}, None)):
            despensa_adapter.eliminar(self.conn, 1, "body-abc")
        self.assertEqual(despensa_llave.estado(self.conn, 1)["nivel"], "lectura")

    def test_with_no_key_saved_makes_no_request(self):
        conn = _conn(self, "sin_llave_eliminar.db")
        _hogar(conn, "hogar-1", 1)
        conn.commit()
        with mock.patch("body.despensa_adapter._post_json") as m:
            status, cuerpo, reintentar = despensa_adapter.eliminar(conn, 1, "body-abc")
        self.assertEqual((status, cuerpo, reintentar), (0, {}, None))
        m.assert_not_called()


class LlavePermisoTest(unittest.TestCase):
    """BODY-DESPENSA-EN-CASA-1 ruling 5: GET /api/hogar/despensa gains llave_permiso."""

    def setUp(self):
        self.conn = _conn(self)
        _hogar(self.conn, "hogar-1", 1)
        despensa_llave.guardar(self.conn, 1, LLAVE_DEMO)
        self.conn.commit()

    def test_llave_permiso_lectura_is_stored(self):
        cuerpo = _ok("hogar-1", [])[1]
        cuerpo["llave_permiso"] = "lectura"
        with mock.patch("body.despensa_adapter._get_json", return_value=(200, cuerpo, None)):
            despensa_adapter.sincronizar(self.conn, 1)
        self.assertEqual(despensa_llave.estado(self.conn, 1)["nivel"], "lectura")

    def test_llave_permiso_escritura_is_stored(self):
        cuerpo = _ok("hogar-1", [])[1]
        cuerpo["llave_permiso"] = "escritura"
        with mock.patch("body.despensa_adapter._get_json", return_value=(200, cuerpo, None)):
            despensa_adapter.sincronizar(self.conn, 1)
        self.assertEqual(despensa_llave.estado(self.conn, 1)["nivel"], "escritura")

    def test_an_absent_llave_permiso_leaves_nivel_unchanged(self):
        despensa_llave.marcar_nivel(self.conn, 1, "escritura")
        with mock.patch("body.despensa_adapter._get_json", return_value=_ok("hogar-1", [])):
            despensa_adapter.sincronizar(self.conn, 1)
        self.assertEqual(despensa_llave.estado(self.conn, 1)["nivel"], "escritura")

    def test_an_unknown_llave_permiso_leaves_nivel_unchanged(self):
        cuerpo = _ok("hogar-1", [])[1]
        cuerpo["llave_permiso"] = "algo_raro"
        with mock.patch("body.despensa_adapter._get_json", return_value=(200, cuerpo, None)):
            despensa_adapter.sincronizar(self.conn, 1)
        self.assertIsNone(despensa_llave.estado(self.conn, 1)["nivel"])


class UnicoModuloTest(unittest.TestCase):
    """Ruling 1: despensa_adapter.py is the only module that calls Hogar's base URL or reads a
    person's own despensa key."""

    def test_only_despensa_adapter_reads_hogar_url_or_the_key(self):
        body_dir = pathlib.Path(__file__).resolve().parent.parent / "body"
        ofensores = []
        for path in body_dir.rglob("*.py"):
            if path.name == "despensa_adapter.py":
                continue
            texto = path.read_text(encoding="utf-8")
            if "config.hogar_url(" in texto or "despensa_llave.leer(" in texto:
                ofensores.append(str(path.relative_to(body_dir.parent)))
        self.assertEqual(ofensores, [])


if __name__ == "__main__":
    unittest.main()
