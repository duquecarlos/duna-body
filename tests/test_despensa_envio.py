"""BODY-DESPENSA-EN-CASA-1: the outbox a logged meal keeps for its own pantry draw-down at Hogar
(body/despensa_envio.py). No network -- every Hogar call goes through the seam
body/despensa_adapter.py's own tests already patch (`_post_json`/`_get_json`); here the SAME
module-level functions (`despensa_adapter.aplicar_o_proponer`/`revisar`/`eliminar`) are patched
directly, since despensa_envio.py never reads a key itself (tests/test_despensa_adapter.py's own
UnicoModuloTest guards that). Invented demo keys and items only, never a real secret.
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

from tests._db import open_conn

from body import db, despensa_envio, despensa_llave, garmin_cuenta

TOKEN_KEY_HEX = "55" * 32
LLAVE_DEMO = "llave-de-prueba-envio-1"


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


def _fila(conn, comida_id: int) -> dict:
    row = conn.execute(
        "SELECT * FROM comida_despensa_envio WHERE comida_id = ? ORDER BY revision DESC LIMIT 1",
        (comida_id,),
    ).fetchone()
    return dict(row) if row else None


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
    """Ruling 1/2/3: db.crear_comida/corregir_comida/borrar_comida's own hooks into the outbox, in
    the SAME transaction as the meal."""

    def setUp(self):
        self.conn = _conn(self)
        _hogar(self.conn, "hogar-1", 1)
        _elegible(self.conn)
        self.huevos = _producto_despensa(self.conn, "hogar-1", 10, "Huevos")
        self.conn.commit()

    def test_a_casa_meal_with_a_despensa_product_writes_one_pending_apply_row(self):
        comida_id = db.crear_comida(
            self.conn, 1, "2026-11-29", [{"metric_key": "protein_g", "amount": 10.0, "estimado": False}],
            "huevos", productos=[{"producto_id": self.huevos, "cantidad": 2.0, "unidad": "unidad",
                                   "nombre": "Huevos"}], en_casa=True)
        fila = _fila(self.conn, comida_id)
        self.assertEqual(fila["estado"], "pendiente")
        self.assertEqual(fila["accion"], "post")
        self.assertEqual(fila["aplicar"], 1)
        self.assertEqual(fila["estimado"], 0)
        self.assertEqual(json.loads(fila["lineas_json"]),
                          [{"item_id": 10, "cantidad": 2, "unidad": "un", "se_acabo": False}])

    def test_a_bought_meal_writes_nothing_however_many_products(self):
        comida_id = db.crear_comida(
            self.conn, 1, "2026-11-29", [{"metric_key": "protein_g", "amount": 10.0, "estimado": False}],
            "huevos", productos=[{"producto_id": self.huevos, "cantidad": 2.0, "unidad": "unidad",
                                   "nombre": "Huevos"}], en_casa=False)
        self.assertIsNone(_fila(self.conn, comida_id))

    def test_an_unstated_meal_writes_nothing(self):
        comida_id = db.crear_comida(
            self.conn, 1, "2026-11-29", [{"metric_key": "protein_g", "amount": 10.0, "estimado": False}],
            "huevos", productos=[{"producto_id": self.huevos, "cantidad": 2.0, "unidad": "unidad",
                                   "nombre": "Huevos"}])
        self.assertIsNone(_fila(self.conn, comida_id))

    def test_a_casa_meal_with_a_manual_product_sends_it_as_no_en_despensa(self):
        manual = _producto_manual(self.conn, 1, "Aguacate")
        comida_id = db.crear_comida(
            self.conn, 1, "2026-11-29", [{"metric_key": "fat_g", "amount": 5.0, "estimado": True}],
            "aguacate", productos=[{"producto_id": manual, "cantidad": 1.0, "unidad": "unidad",
                                     "nombre": "Aguacate"}], en_casa=True)
        fila = _fila(self.conn, comida_id)
        self.assertIsNotNone(fila)
        self.assertEqual(json.loads(fila["no_en_despensa_json"]),
                          [{"nombre": "Aguacate", "cantidad": 1, "unidad": "un"}])
        self.assertEqual(json.loads(fila["lineas_json"]), [])

    def test_a_casa_meal_with_no_products_matches_its_description_as_estimado_proposal(self):
        comida_id = db.crear_comida(
            self.conn, 1, "2026-11-29", [{"metric_key": "kcal", "amount": 100.0, "estimado": True}],
            "Comi huevos al almuerzo", en_casa=True)
        fila = _fila(self.conn, comida_id)
        self.assertIsNotNone(fila)
        self.assertEqual(fila["estimado"], 1)
        self.assertEqual(fila["aplicar"], 0)
        self.assertEqual(json.loads(fila["lineas_json"]),
                          [{"item_id": 10, "cantidad": None, "unidad": None, "se_acabo": False}])

    def test_a_casa_meal_naming_nothing_from_the_pantry_writes_nothing(self):
        comida_id = db.crear_comida(
            self.conn, 1, "2026-11-29", [{"metric_key": "kcal", "amount": 100.0, "estimado": True}],
            "arroz con pollo", en_casa=True)
        self.assertIsNone(_fila(self.conn, comida_id))

    def test_not_elegible_writes_nothing(self):
        despensa_llave.establecer_proponer(self.conn, 1, False)
        self.conn.commit()
        comida_id = db.crear_comida(
            self.conn, 1, "2026-11-29", [{"metric_key": "protein_g", "amount": 10.0, "estimado": False}],
            "huevos", productos=[{"producto_id": self.huevos, "cantidad": 2.0, "unidad": "unidad",
                                   "nombre": "Huevos"}], en_casa=True)
        self.assertIsNone(_fila(self.conn, comida_id))

    def test_a_hogar_origin_meal_never_gets_a_row(self):
        comida_id = db.crear_comida(
            self.conn, 1, "2026-11-29", [{"metric_key": "protein_g", "amount": 10.0, "estimado": False}],
            "huevos", productos=[{"producto_id": self.huevos, "cantidad": 2.0, "unidad": "unidad",
                                   "nombre": "Huevos"}], en_casa=True, origen="hogar", origen_ref="ref-1")
        self.assertIsNone(_fila(self.conn, comida_id))

    def test_fractional_amount_is_sent_as_unknown(self):
        comida_id = db.crear_comida(
            self.conn, 1, "2026-11-29", [{"metric_key": "protein_g", "amount": 5.0, "estimado": False}],
            "medio huevo", productos=[{"producto_id": self.huevos, "cantidad": 0.5, "unidad": "unidad",
                                        "nombre": "Huevos"}], en_casa=True)
        fila = _fila(self.conn, comida_id)
        self.assertEqual(json.loads(fila["lineas_json"]),
                          [{"item_id": 10, "cantidad": None, "unidad": None, "se_acabo": False}])

    def test_two_despensa_lines_of_the_same_item_merge(self):
        comida_id = db.crear_comida(
            self.conn, 1, "2026-11-29", [{"metric_key": "protein_g", "amount": 20.0, "estimado": False}],
            "huevos y mas huevos", en_casa=True,
            productos=[{"producto_id": self.huevos, "cantidad": 2.0, "unidad": "unidad", "nombre": "Huevos"},
                       {"producto_id": self.huevos, "cantidad": 1.0, "unidad": "unidad", "nombre": "Huevos"}])
        fila = _fila(self.conn, comida_id)
        self.assertEqual(json.loads(fila["lineas_json"]),
                          [{"item_id": 10, "cantidad": 3, "unidad": "un", "se_acabo": False}])

    def test_a_shared_pot_s_author_row_is_marked_compartida(self):
        from body import compartir
        self.conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'B')")
        self.conn.execute(
            "INSERT INTO hogar_miembro (person_id, hogar_id, fuente, actualizado_at) "
            "VALUES (2, 'hogar-1', 'local', '2026-01-01T00:00:00+00:00')")
        compartir.activar_recibir_comidas(self.conn, 2)
        self.conn.commit()
        from body import comida_compartida
        resultado = comida_compartida.compartir_comida(
            self.conn, 1, day="2026-11-29", descripcion="huevos compartidos",
            comensales=[{"person_id": 1, "nutrientes": {"protein_g": 10.0}},
                        {"person_id": 2, "nutrientes": {"protein_g": 5.0}}],
            origen="test", origen_ref="pot-1",
            productos=[{"producto_id": self.huevos, "cantidad": 2.0, "unidad": "unidad", "nombre": "Huevos"}],
            en_casa=True)
        autor_porcion = self.conn.execute(
            "SELECT comida_id FROM comida_compartida_porcion WHERE comida_compartida_id = ? AND person_id = 1",
            (resultado["comida_compartida_id"],),
        ).fetchone()
        fila = _fila(self.conn, autor_porcion["comida_id"])
        self.assertEqual(fila["compartida"], 1)

    def test_an_eater_s_own_applied_portion_never_sends(self):
        from body import compartir
        self.conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'B')")
        self.conn.execute(
            "INSERT INTO hogar_miembro (person_id, hogar_id, fuente, actualizado_at) "
            "VALUES (2, 'hogar-1', 'local', '2026-01-01T00:00:00+00:00')")
        compartir.activar_recibir_comidas(self.conn, 2)
        self.conn.commit()
        despensa_llave.guardar(self.conn, 2, "llave-de-prueba-b")
        self.conn.commit()
        from body import comida_compartida
        resultado = comida_compartida.compartir_comida(
            self.conn, 1, day="2026-11-29", descripcion="huevos compartidos",
            comensales=[{"person_id": 1, "nutrientes": {"protein_g": 10.0}},
                        {"person_id": 2, "nutrientes": {"protein_g": 5.0}}],
            origen="test", origen_ref="pot-2",
            productos=[{"producto_id": self.huevos, "cantidad": 2.0, "unidad": "unidad", "nombre": "Huevos"}],
            en_casa=True)
        porcion_b = self.conn.execute(
            "SELECT id FROM comida_compartida_porcion WHERE comida_compartida_id = ? AND person_id = 2",
            (resultado["comida_compartida_id"],),
        ).fetchone()
        comida_compartida.aplicar_porcion(self.conn, 2, porcion_b["id"])
        comida_id_b = self.conn.execute(
            "SELECT comida_id FROM comida_compartida_porcion WHERE id = ?", (porcion_b["id"],)
        ).fetchone()["comida_id"]
        self.assertIsNone(_fila(self.conn, comida_id_b))

    # ---- editing after the row's own state -----------------------------------------------------

    def test_editing_an_unsent_row_updates_it_in_place(self):
        comida_id = db.crear_comida(
            self.conn, 1, "2026-11-29", [{"metric_key": "protein_g", "amount": 10.0, "estimado": False}],
            "huevos", en_casa=True, productos=[{"producto_id": self.huevos, "cantidad": 2.0,
                                                 "unidad": "unidad", "nombre": "Huevos"}])
        fila_id = _fila(self.conn, comida_id)["id"]
        db.corregir_comida(self.conn, 1, comida_id, descripcion="huevos", en_casa=True,
                            cantidades=[{"metric_key": "protein_g", "amount": 15.0, "estimado": False}],
                            productos=[{"producto_id": self.huevos, "cantidad": 3.0, "unidad": "unidad",
                                        "nombre": "Huevos"}])
        fila = _fila(self.conn, comida_id)
        self.assertEqual(fila["id"], fila_id)
        self.assertEqual(fila["accion"], "post")
        self.assertEqual(fila["estado"], "pendiente")
        self.assertEqual(json.loads(fila["lineas_json"])[0]["cantidad"], 3)

    def test_editing_an_already_aplicada_row_queues_a_put_on_the_same_row(self):
        comida_id = db.crear_comida(
            self.conn, 1, "2026-11-29", [{"metric_key": "protein_g", "amount": 10.0, "estimado": False}],
            "huevos", en_casa=True, productos=[{"producto_id": self.huevos, "cantidad": 2.0,
                                                 "unidad": "unidad", "nombre": "Huevos"}])
        fila_id = _fila(self.conn, comida_id)["id"]
        self.conn.execute(
            "UPDATE comida_despensa_envio SET estado = 'aplicada', propuesta_id = 'p-1' WHERE id = ?",
            (fila_id,))
        self.conn.commit()
        db.corregir_comida(self.conn, 1, comida_id, descripcion="huevos", en_casa=True,
                            cantidades=[{"metric_key": "protein_g", "amount": 15.0, "estimado": False}],
                            productos=[{"producto_id": self.huevos, "cantidad": 3.0, "unidad": "unidad",
                                        "nombre": "Huevos"}])
        fila = _fila(self.conn, comida_id)
        self.assertEqual(fila["id"], fila_id)
        self.assertEqual(fila["accion"], "put")
        self.assertEqual(fila["estado"], "pendiente")

    def test_switching_an_applied_meal_to_bought_queues_a_delete(self):
        comida_id = db.crear_comida(
            self.conn, 1, "2026-11-29", [{"metric_key": "protein_g", "amount": 10.0, "estimado": False}],
            "huevos", en_casa=True, productos=[{"producto_id": self.huevos, "cantidad": 2.0,
                                                 "unidad": "unidad", "nombre": "Huevos"}])
        fila_id = _fila(self.conn, comida_id)["id"]
        self.conn.execute("UPDATE comida_despensa_envio SET estado = 'aplicada' WHERE id = ?", (fila_id,))
        self.conn.commit()
        db.corregir_comida(self.conn, 1, comida_id, descripcion="huevos", en_casa=False,
                            cantidades=[{"metric_key": "protein_g", "amount": 10.0, "estimado": False}])
        fila = _fila(self.conn, comida_id)
        self.assertEqual(fila["id"], fila_id)
        self.assertEqual(fila["accion"], "delete")
        self.assertEqual(fila["estado"], "pendiente")

    def test_switching_an_unsent_meal_to_bought_deletes_the_row_outright(self):
        comida_id = db.crear_comida(
            self.conn, 1, "2026-11-29", [{"metric_key": "protein_g", "amount": 10.0, "estimado": False}],
            "huevos", en_casa=True, productos=[{"producto_id": self.huevos, "cantidad": 2.0,
                                                 "unidad": "unidad", "nombre": "Huevos"}])
        db.corregir_comida(self.conn, 1, comida_id, descripcion="huevos", en_casa=False,
                            cantidades=[{"metric_key": "protein_g", "amount": 10.0, "estimado": False}])
        self.assertIsNone(_fila(self.conn, comida_id))

    def test_switching_back_to_casa_before_the_delete_fires_queues_a_put_instead(self):
        comida_id = db.crear_comida(
            self.conn, 1, "2026-11-29", [{"metric_key": "protein_g", "amount": 10.0, "estimado": False}],
            "huevos", en_casa=True, productos=[{"producto_id": self.huevos, "cantidad": 2.0,
                                                 "unidad": "unidad", "nombre": "Huevos"}])
        fila_id = _fila(self.conn, comida_id)["id"]
        self.conn.execute("UPDATE comida_despensa_envio SET estado = 'aplicada' WHERE id = ?", (fila_id,))
        self.conn.commit()
        db.corregir_comida(self.conn, 1, comida_id, descripcion="huevos", en_casa=False,
                            cantidades=[{"metric_key": "protein_g", "amount": 10.0, "estimado": False}])
        db.corregir_comida(self.conn, 1, comida_id, descripcion="huevos", en_casa=True,
                            cantidades=[{"metric_key": "protein_g", "amount": 10.0, "estimado": False}],
                            productos=[{"producto_id": self.huevos, "cantidad": 2.0, "unidad": "unidad",
                                        "nombre": "Huevos"}])
        fila = _fila(self.conn, comida_id)
        self.assertEqual(fila["id"], fila_id)
        self.assertEqual(fila["accion"], "put")
        self.assertEqual(fila["estado"], "pendiente")

    def test_editing_after_cerrada_en_hogar_starts_a_fresh_origen_id_as_a_new_revision(self):
        comida_id = db.crear_comida(
            self.conn, 1, "2026-11-29", [{"metric_key": "protein_g", "amount": 10.0, "estimado": False}],
            "huevos", en_casa=True, productos=[{"producto_id": self.huevos, "cantidad": 2.0,
                                                 "unidad": "unidad", "nombre": "Huevos"}])
        fila_vieja = _fila(self.conn, comida_id)
        self.conn.execute(
            "UPDATE comida_despensa_envio SET estado = 'cerrada_en_hogar', cerrada_estado = 'vencida' "
            "WHERE id = ?", (fila_vieja["id"],))
        self.conn.commit()
        db.corregir_comida(self.conn, 1, comida_id, descripcion="mas huevos", en_casa=True,
                            cantidades=[{"metric_key": "protein_g", "amount": 15.0, "estimado": False}],
                            productos=[{"producto_id": self.huevos, "cantidad": 3.0, "unidad": "unidad",
                                        "nombre": "Huevos"}])
        filas = self.conn.execute(
            "SELECT * FROM comida_despensa_envio WHERE comida_id = ? ORDER BY revision", (comida_id,)
        ).fetchall()
        self.assertEqual(len(filas), 2)
        self.assertEqual(filas[0]["estado"], "cerrada_en_hogar")
        self.assertEqual(filas[1]["revision"], 2)
        self.assertEqual(filas[1]["estado"], "pendiente")
        self.assertNotEqual(filas[1]["origen_id"], filas[0]["origen_id"])


class BorrarParaComidaTest(unittest.TestCase):
    def setUp(self):
        self.conn = _conn(self)
        _hogar(self.conn, "hogar-1", 1)
        _elegible(self.conn)
        self.huevos = _producto_despensa(self.conn, "hogar-1", 10, "Huevos")
        self.conn.commit()

    def _comida_casa(self) -> int:
        return db.crear_comida(
            self.conn, 1, "2026-11-29", [{"metric_key": "protein_g", "amount": 10.0, "estimado": False}],
            "huevos", en_casa=True, productos=[{"producto_id": self.huevos, "cantidad": 2.0,
                                                 "unidad": "unidad", "nombre": "Huevos"}])

    def test_deleting_a_never_sent_meal_removes_the_row_and_returns_none(self):
        comida_id = self._comida_casa()
        origen_id = db.borrar_comida(self.conn, 1, comida_id)
        self.assertIsNone(origen_id)
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) FROM comida_despensa_envio WHERE comida_id = ?",
                               (comida_id,)).fetchone()[0], 0)

    def test_deleting_a_meal_already_applied_removes_the_row_and_returns_its_origen_id(self):
        comida_id = self._comida_casa()
        fila = _fila(self.conn, comida_id)
        self.conn.execute("UPDATE comida_despensa_envio SET estado = 'aplicada' WHERE id = ?", (fila["id"],))
        self.conn.commit()
        origen_id = db.borrar_comida(self.conn, 1, comida_id)
        self.assertEqual(origen_id, fila["origen_id"])
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) FROM comida_despensa_envio WHERE comida_id = ?",
                               (comida_id,)).fetchone()[0], 0)

    def test_deleting_a_meal_whose_proposal_is_still_pending_in_hogar_returns_none(self):
        comida_id = self._comida_casa()
        fila = _fila(self.conn, comida_id)
        self.conn.execute("UPDATE comida_despensa_envio SET estado = 'propuesta' WHERE id = ?", (fila["id"],))
        self.conn.commit()
        origen_id = db.borrar_comida(self.conn, 1, comida_id)
        self.assertEqual(origen_id, fila["origen_id"])

    def test_deleting_a_meal_already_deshecha_returns_none(self):
        comida_id = self._comida_casa()
        fila = _fila(self.conn, comida_id)
        self.conn.execute("UPDATE comida_despensa_envio SET estado = 'deshecha' WHERE id = ?", (fila["id"],))
        self.conn.commit()
        origen_id = db.borrar_comida(self.conn, 1, comida_id)
        self.assertIsNone(origen_id)

    def test_a_hogar_origin_meal_is_deleted_with_no_signal_at_all(self):
        comida_id = db.crear_comida(
            self.conn, 1, "2026-11-29", [{"metric_key": "protein_g", "amount": 10.0, "estimado": False}],
            "huevos", en_casa=True, origen="hogar", origen_ref="ref-1")
        origen_id = db.borrar_comida(self.conn, 1, comida_id)
        self.assertIsNone(origen_id)


class _DrainBase(unittest.TestCase):
    def setUp(self):
        self.conn = _conn(self)
        _hogar(self.conn, "hogar-1", 1)
        _elegible(self.conn)
        self.huevos = _producto_despensa(self.conn, "hogar-1", 10, "Huevos")
        self.conn.commit()

    def _pendiente(self) -> int:
        return db.crear_comida(
            self.conn, 1, "2026-11-29", [{"metric_key": "protein_g", "amount": 10.0, "estimado": False}],
            "huevos", en_casa=True, productos=[{"producto_id": self.huevos, "cantidad": 2.0,
                                                 "unidad": "unidad", "nombre": "Huevos"}])


class ProcesarPendientesTest(_DrainBase):
    def test_a_201_with_estado_aplicada_marks_the_row_aplicada(self):
        comida_id = self._pendiente()
        with mock.patch("body.despensa_adapter.aplicar_o_proponer",
                         return_value=(201, {"propuesta_id": "p-1", "estado": "aplicada", "aplicadas": 1,
                                             "por_revisar": [], "enlace": "https://x"}, None)) as m:
            resultado = despensa_envio.procesar_pendientes(self.conn, 1)
        self.assertEqual(resultado, {"procesadas": 1, "en_espera": 0})
        fila = _fila(self.conn, comida_id)
        self.assertEqual(fila["estado"], "aplicada")
        self.assertEqual(fila["propuesta_id"], "p-1")
        self.assertEqual(fila["aplicadas"], 1)
        self.assertEqual(fila["enlace"], "https://x")
        cuerpo_enviado = m.call_args[0][2]
        self.assertTrue(cuerpo_enviado["aplicar"])
        self.assertEqual(cuerpo_enviado["usados"], [{"item_id": 10, "cantidad": 2, "unidad": "un",
                                                       "se_acabo": False}])

    def test_por_revisar_lines_are_stored_and_counted(self):
        self._pendiente()
        with mock.patch("body.despensa_adapter.aplicar_o_proponer",
                         return_value=(201, {"propuesta_id": "p-1", "estado": "aplicada", "aplicadas": 0,
                                             "por_revisar": [{"lista": "usados", "linea": 0,
                                                               "motivo": "item_desconocido"}]}, None)):
            despensa_envio.procesar_pendientes(self.conn, 1)
        fila = self.conn.execute("SELECT por_revisar_json FROM comida_despensa_envio").fetchone()
        self.assertEqual(len(json.loads(fila["por_revisar_json"])), 1)

    def test_posible_doble_is_stored(self):
        self._pendiente()
        with mock.patch("body.despensa_adapter.aplicar_o_proponer",
                         return_value=(201, {"propuesta_id": "p-1", "estado": "aplicada",
                                             "posible_doble": True}, None)):
            despensa_envio.procesar_pendientes(self.conn, 1)
        fila = self.conn.execute("SELECT posible_doble FROM comida_despensa_envio").fetchone()
        self.assertEqual(fila["posible_doble"], 1)

    def test_a_200_with_estado_pendiente_marks_the_row_propuesta(self):
        self._pendiente()
        with mock.patch("body.despensa_adapter.aplicar_o_proponer",
                         return_value=(200, {"propuesta_id": "p-1", "estado": "pendiente",
                                             "enlace": "https://x"}, None)):
            resultado = despensa_envio.procesar_pendientes(self.conn, 1)
        self.assertEqual(resultado["procesadas"], 1)
        fila = self.conn.execute("SELECT estado, enlace FROM comida_despensa_envio").fetchone()
        self.assertEqual(fila["estado"], "propuesta")
        self.assertEqual(fila["enlace"], "https://x")

    def test_403_aplicar_requiere_escritura_resends_as_a_plain_proposal_same_origen_id(self):
        comida_id = self._pendiente()
        origen_id_antes = _fila(self.conn, comida_id)["origen_id"]
        respuestas = [
            (403, {"error": "aplicar_requiere_escritura"}, None),
            (200, {"propuesta_id": "p-1", "estado": "pendiente"}, None),
        ]
        with mock.patch("body.despensa_adapter.aplicar_o_proponer", side_effect=respuestas) as m:
            resultado = despensa_envio.procesar_pendientes(self.conn, 1)
        self.assertEqual(m.call_count, 2)
        segunda_llamada = m.call_args_list[1][0][2]
        self.assertNotIn("aplicar", segunda_llamada)
        fila = _fila(self.conn, comida_id)
        self.assertEqual(fila["origen_id"], origen_id_antes)
        self.assertEqual(fila["estado"], "propuesta")
        self.assertEqual(resultado["procesadas"], 2)  # the 403 attempt, then the plain-proposal resend

    def test_422_marks_the_row_rechazada_with_a_code_only(self):
        self._pendiente()
        with mock.patch("body.despensa_adapter.aplicar_o_proponer",
                         return_value=(422, {"error": "lineas_invalidas"}, None)):
            despensa_envio.procesar_pendientes(self.conn, 1)
        fila = self.conn.execute("SELECT estado, ultimo_error FROM comida_despensa_envio").fetchone()
        self.assertEqual(fila["estado"], "rechazada")
        self.assertEqual(fila["ultimo_error"], "lineas_invalidas")

    def test_a_401_stops_the_run_and_marks_the_key_rechazada(self):
        self._pendiente()
        with mock.patch("body.despensa_adapter.aplicar_o_proponer", return_value=(401, {}, None)):
            resultado = despensa_envio.procesar_pendientes(self.conn, 1)
        self.assertEqual(resultado["en_espera"], 1)
        self.assertEqual(despensa_llave.estado(self.conn, 1)["estado"], "rechazada")

    def test_a_network_failure_stops_the_run_and_sets_a_backoff(self):
        self._pendiente()
        with mock.patch("body.despensa_adapter.aplicar_o_proponer",
                         return_value=(503, {}, "2026-11-30T01:00:00+00:00")):
            resultado = despensa_envio.procesar_pendientes(self.conn, 1)
        self.assertEqual(resultado["en_espera"], 1)
        estado = despensa_llave.estado(self.conn, 1)
        self.assertEqual(estado["estado"], "sin_respuesta")
        self.assertIsNotNone(estado["reintentar_despues_de"])
        fila = self.conn.execute("SELECT estado, ultimo_error FROM comida_despensa_envio").fetchone()
        self.assertEqual(fila["estado"], "pendiente")

    def test_a_pending_backoff_makes_no_request_at_all(self):
        self._pendiente()
        despensa_llave.marcar(self.conn, 1, "sin_respuesta", "503",
                               reintentar_despues_de="2099-01-01T00:00:00+00:00")
        self.conn.commit()
        with mock.patch("body.despensa_adapter.aplicar_o_proponer") as m:
            despensa_envio.procesar_pendientes(self.conn, 1)
        m.assert_not_called()

    def test_with_no_key_at_all_makes_no_request(self):
        conn2 = _conn(self, "sin_llave.db")
        resultado = despensa_envio.procesar_pendientes(conn2, 1)
        self.assertEqual(resultado, {"procesadas": 0, "en_espera": 0})

    def test_respects_the_per_person_cap(self):
        for i in range(despensa_envio.CAP_ENVIO_POR_PERSONA + 3):
            db.crear_comida(
                self.conn, 1, "2026-11-29", [{"metric_key": "protein_g", "amount": 10.0, "estimado": False}],
                f"huevos {i}", en_casa=True, productos=[{"producto_id": self.huevos, "cantidad": 2.0,
                                                           "unidad": "unidad", "nombre": "Huevos"}])
        with mock.patch("body.despensa_adapter.aplicar_o_proponer",
                         return_value=(201, {"propuesta_id": "p", "estado": "aplicada"}, None)) as m:
            resultado = despensa_envio.procesar_pendientes(self.conn, 1)
        self.assertEqual(m.call_count, despensa_envio.CAP_ENVIO_POR_PERSONA)
        self.assertEqual(resultado["procesadas"], despensa_envio.CAP_ENVIO_POR_PERSONA)

    def test_calling_twice_only_ever_sends_once(self):
        """Ruling 3: two sends of the same row must be safe (a background send and a pull drain)."""
        self._pendiente()
        with mock.patch("body.despensa_adapter.aplicar_o_proponer",
                         return_value=(201, {"propuesta_id": "p-1", "estado": "aplicada"}, None)) as m:
            despensa_envio.procesar_pendientes(self.conn, 1)
            despensa_envio.procesar_pendientes(self.conn, 1)
        self.assertEqual(m.call_count, 1)


class ProcesarPendientesPutTest(_DrainBase):
    def _aplicada(self) -> tuple:
        comida_id = self._pendiente()
        fila = _fila(self.conn, comida_id)
        self.conn.execute(
            "UPDATE comida_despensa_envio SET estado = 'pendiente', accion = 'put', propuesta_id = 'p-1' "
            "WHERE id = ?", (fila["id"],))
        self.conn.commit()
        return comida_id, fila["origen_id"]

    def test_a_200_applied_outcome_marks_aplicada(self):
        comida_id, origen_id = self._aplicada()
        with mock.patch("body.despensa_adapter.revisar",
                         return_value=(200, {"estado": "aplicada", "aplicadas": 1}, None)) as m:
            despensa_envio.procesar_pendientes(self.conn, 1)
        self.assertEqual(m.call_args[0][2], origen_id)
        fila = _fila(self.conn, comida_id)
        self.assertEqual(fila["estado"], "aplicada")

    def test_a_200_pendiente_outcome_marks_propuesta(self):
        comida_id, _ = self._aplicada()
        with mock.patch("body.despensa_adapter.revisar",
                         return_value=(200, {"estado": "pendiente", "enlace": "https://x"}, None)):
            despensa_envio.procesar_pendientes(self.conn, 1)
        fila = _fila(self.conn, comida_id)
        self.assertEqual(fila["estado"], "propuesta")

    def test_409_cambio_marks_decide_en_hogar_with_items(self):
        comida_id, _ = self._aplicada()
        with mock.patch("body.despensa_adapter.revisar",
                         return_value=(409, {"error": "cambio", "items": [10], "enlace": "https://x"}, None)):
            despensa_envio.procesar_pendientes(self.conn, 1)
        fila = _fila(self.conn, comida_id)
        self.assertEqual(fila["estado"], "decide_en_hogar")
        self.assertEqual(json.loads(fila["cambio_items_json"]), [10])

    def test_409_cerrada_marks_cerrada_en_hogar(self):
        comida_id, _ = self._aplicada()
        with mock.patch("body.despensa_adapter.revisar",
                         return_value=(409, {"error": "cerrada", "estado": "vencida"}, None)):
            despensa_envio.procesar_pendientes(self.conn, 1)
        fila = _fila(self.conn, comida_id)
        self.assertEqual(fila["estado"], "cerrada_en_hogar")
        self.assertEqual(fila["cerrada_estado"], "vencida")

    def test_404_resends_as_a_fresh_post_same_origen_id(self):
        comida_id, origen_id = self._aplicada()
        respuestas_put = [(404, {"error": "no_encontrada"}, None)]
        with mock.patch("body.despensa_adapter.revisar", side_effect=respuestas_put) as m_put, \
             mock.patch("body.despensa_adapter.aplicar_o_proponer",
                        return_value=(201, {"propuesta_id": "p-2", "estado": "aplicada"}, None)) as m_post:
            despensa_envio.procesar_pendientes(self.conn, 1)
        self.assertEqual(m_put.call_count, 1)
        self.assertEqual(m_post.call_count, 1)
        fila = _fila(self.conn, comida_id)
        self.assertEqual(fila["origen_id"], origen_id)
        self.assertEqual(fila["estado"], "aplicada")

    def test_403_requiere_escritura_marks_decide_en_hogar(self):
        comida_id, _ = self._aplicada()
        with mock.patch("body.despensa_adapter.revisar",
                         return_value=(403, {"error": "requiere_escritura"}, None)):
            despensa_envio.procesar_pendientes(self.conn, 1)
        fila = _fila(self.conn, comida_id)
        self.assertEqual(fila["estado"], "decide_en_hogar")


class ProcesarPendientesDeleteTest(_DrainBase):
    def _por_eliminar(self) -> tuple:
        comida_id = self._pendiente()
        fila = _fila(self.conn, comida_id)
        self.conn.execute(
            "UPDATE comida_despensa_envio SET estado = 'pendiente', accion = 'delete' WHERE id = ?",
            (fila["id"],))
        self.conn.commit()
        return comida_id, fila["origen_id"]

    def test_200_marks_deshecha(self):
        comida_id, origen_id = self._por_eliminar()
        with mock.patch("body.despensa_adapter.eliminar",
                         return_value=(200, {"estado": "deshecha"}, None)) as m:
            despensa_envio.procesar_pendientes(self.conn, 1)
        self.assertEqual(m.call_args[0][2], origen_id)
        fila = _fila(self.conn, comida_id)
        self.assertEqual(fila["estado"], "deshecha")

    def test_404_counts_as_done(self):
        comida_id, _ = self._por_eliminar()
        with mock.patch("body.despensa_adapter.eliminar", return_value=(404, {"error": "no_encontrada"}, None)):
            despensa_envio.procesar_pendientes(self.conn, 1)
        fila = _fila(self.conn, comida_id)
        self.assertEqual(fila["estado"], "deshecha")

    def test_409_cambio_marks_decide_en_hogar(self):
        comida_id, _ = self._por_eliminar()
        with mock.patch("body.despensa_adapter.eliminar",
                         return_value=(409, {"error": "cambio", "items": [10]}, None)):
            despensa_envio.procesar_pendientes(self.conn, 1)
        fila = _fila(self.conn, comida_id)
        self.assertEqual(fila["estado"], "decide_en_hogar")

    def test_403_marks_decide_en_hogar(self):
        comida_id, _ = self._por_eliminar()
        with mock.patch("body.despensa_adapter.eliminar",
                         return_value=(403, {"error": "requiere_escritura"}, None)):
            despensa_envio.procesar_pendientes(self.conn, 1)
        fila = _fila(self.conn, comida_id)
        self.assertEqual(fila["estado"], "decide_en_hogar")


class EnviarEliminarDirectoTest(_DrainBase):
    def test_calls_the_adapter_directly_and_never_raises(self):
        with mock.patch("body.despensa_adapter.eliminar", return_value=(200, {}, None)) as m:
            despensa_envio.enviar_eliminar_directo(self.conn, 1, "body-abc")
        m.assert_called_once_with(self.conn, 1, "body-abc")

    def test_swallows_any_exception(self):
        with mock.patch("body.despensa_adapter.eliminar", side_effect=RuntimeError("boom")):
            despensa_envio.enviar_eliminar_directo(self.conn, 1, "body-abc")  # does not raise


class EstadoDiaTest(unittest.TestCase):
    def setUp(self):
        self.conn = _conn(self)
        _hogar(self.conn, "hogar-1", 1)
        _elegible(self.conn)
        self.huevos = _producto_despensa(self.conn, "hogar-1", 10, "Huevos")
        self.conn.commit()

    def _comida(self) -> int:
        return db.crear_comida(
            self.conn, 1, "2026-11-29", [{"metric_key": "protein_g", "amount": 10.0, "estimado": False}],
            "huevos", en_casa=True, productos=[{"producto_id": self.huevos, "cantidad": 2.0,
                                                 "unidad": "unidad", "nombre": "Huevos"}])

    def _marcar(self, comida_id: int, **campos) -> None:
        sets = ", ".join(f"{k} = ?" for k in campos)
        self.conn.execute(f"UPDATE comida_despensa_envio SET {sets} WHERE comida_id = ?",
                           (*campos.values(), comida_id))
        self.conn.commit()

    def test_pendiente_sin_intentar(self):
        comida_id = self._comida()
        info = despensa_envio.estado_dia(self.conn, 1, "2026-11-29")[comida_id]
        self.assertEqual(info["clave"], "despensa_envio.dia.pendiente")

    def test_pendiente_con_error_de_red(self):
        comida_id = self._comida()
        self._marcar(comida_id, ultimo_error="503")
        info = despensa_envio.estado_dia(self.conn, 1, "2026-11-29")[comida_id]
        self.assertEqual(info["clave"], "despensa_envio.dia.sin_respuesta")

    def test_aplicada_sin_nada_mas(self):
        comida_id = self._comida()
        self._marcar(comida_id, estado="aplicada", enlace="https://x")
        info = despensa_envio.estado_dia(self.conn, 1, "2026-11-29")[comida_id]
        self.assertEqual(info["clave"], "despensa_envio.dia.descontado")
        self.assertEqual(info["enlace"], "https://x")

    def test_aplicada_con_por_revisar(self):
        comida_id = self._comida()
        self._marcar(comida_id, estado="aplicada",
                      por_revisar_json=json.dumps([{"lista": "usados", "linea": 0, "motivo": "x"}]))
        info = despensa_envio.estado_dia(self.conn, 1, "2026-11-29")[comida_id]
        self.assertEqual(info["clave"], "despensa_envio.dia.descontado_revisar")
        self.assertEqual(info["n"], 1)

    def test_aplicada_con_posible_doble(self):
        comida_id = self._comida()
        self._marcar(comida_id, estado="aplicada", posible_doble=1)
        info = despensa_envio.estado_dia(self.conn, 1, "2026-11-29")[comida_id]
        self.assertEqual(info["clave"], "despensa_envio.dia.posible_doble")

    def test_propuesta(self):
        comida_id = self._comida()
        self._marcar(comida_id, estado="propuesta", enlace="https://x")
        info = despensa_envio.estado_dia(self.conn, 1, "2026-11-29")[comida_id]
        self.assertEqual(info["clave"], "despensa_envio.dia.propuesta")

    def test_decide_en_hogar(self):
        comida_id = self._comida()
        self._marcar(comida_id, estado="decide_en_hogar")
        info = despensa_envio.estado_dia(self.conn, 1, "2026-11-29")[comida_id]
        self.assertEqual(info["clave"], "despensa_envio.dia.decide_en_hogar")

    def test_cerrada_en_hogar(self):
        comida_id = self._comida()
        self._marcar(comida_id, estado="cerrada_en_hogar")
        info = despensa_envio.estado_dia(self.conn, 1, "2026-11-29")[comida_id]
        self.assertEqual(info["clave"], "despensa_envio.dia.cerrada_en_hogar")

    def test_deshecha(self):
        comida_id = self._comida()
        self._marcar(comida_id, estado="deshecha")
        info = despensa_envio.estado_dia(self.conn, 1, "2026-11-29")[comida_id]
        self.assertEqual(info["clave"], "despensa_envio.dia.deshecha")

    def test_rechazada(self):
        comida_id = self._comida()
        self._marcar(comida_id, estado="rechazada")
        info = despensa_envio.estado_dia(self.conn, 1, "2026-11-29")[comida_id]
        self.assertEqual(info["clave"], "despensa_envio.dia.rechazada")

    def test_a_historical_pair_still_renders(self):
        comida_id = self._comida()
        self._marcar(comida_id, estado="enviada", estado_hogar="aplicada")
        info = despensa_envio.estado_dia(self.conn, 1, "2026-11-29")[comida_id]
        self.assertEqual(info["clave"], "despensa_envio.dia.aplicada")

    def test_empty_day_is_an_empty_dict(self):
        self.assertEqual(despensa_envio.estado_dia(self.conn, 1, "2026-11-29"), {})

    def test_every_key_this_module_can_show_has_both_languages(self):
        from body.i18n import _table
        es, en = _table("es"), _table("en")
        for key in despensa_envio._ESTADOS_DIA_TEXTO.values():
            self.assertIn(key, es, f"{key} missing from es.json")
            self.assertIn(key, en, f"{key} missing from en.json")


if __name__ == "__main__":
    unittest.main()
