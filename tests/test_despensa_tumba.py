"""BODY-DESPENSA-TUMBA-1: deleting a whole meal whose pantry cut is already LIVE at Hogar used to
fire one best-effort DELETE (now removed) and forget it if Hogar was down at that moment; the
shared-pot author undo fired none at all (BODY-DESPENSA-DESHACER-DURABLE-1-INV's own finding).
This slice gives that DELETE a durable, person-scoped tombstone (`despensa_tumba`) the drain
retries until Hogar answers. Invented demo data only, never a real health figure.
"""
from __future__ import annotations

import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

from tests._db import open_conn

from body import comida_compartida as cc
from body import compartir, db, despensa_envio, despensa_llave, garmin_cuenta, mudanza, privacidad

TOKEN_KEY_HEX = "55" * 32
LLAVE_DEMO = "llave-de-prueba-tumba-1"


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
            "INSERT INTO hogar_miembro (person_id, hogar_id, actualizado_at) VALUES (?, ?, "
            "'2026-01-01T00:00:00+00:00')", (pid, hogar_id))


def _producto_despensa(conn, hogar_id: str, item_id: int, nombre: str) -> int:
    cur = conn.execute(
        "INSERT INTO producto (hogar_id, origen, origen_ref, nombre, en_despensa, created_at) "
        "VALUES (?, 'despensa', ?, ?, 1, '2026-01-01T00:00:00+00:00')",
        (hogar_id, str(item_id), nombre),
    )
    return cur.lastrowid


def _elegible(conn, person_id: int = 1) -> None:
    despensa_llave.guardar(conn, person_id, LLAVE_DEMO)


def _fila_envio(conn, comida_id: int) -> dict | None:
    row = conn.execute(
        "SELECT * FROM comida_despensa_envio WHERE comida_id = ? ORDER BY revision DESC LIMIT 1",
        (comida_id,),
    ).fetchone()
    return dict(row) if row else None


def _tumbas(conn, person_id: int = 1) -> list[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT * FROM despensa_tumba WHERE person_id = ? ORDER BY id", (person_id,))]


def _insertar_tumba(conn, person_id: int, origen_id: str, dia: str = "2026-11-29",
                     creada_en: str | None = None) -> int:
    creada_en = creada_en or "2026-11-29T08:00:00+00:00"
    cur = conn.execute(
        "INSERT INTO despensa_tumba (person_id, origen_id, dia, creada_en) VALUES (?, ?, ?, ?)",
        (person_id, origen_id, dia, creada_en),
    )
    conn.commit()
    return cur.lastrowid


# ---- (a) migration: a database that predates despensa_tumba gains it, keeping old rows ----------

class MigracionDesdeBase49c015dTest(unittest.TestCase):
    """BODY-DESPENSA-DESHACER-DURABLE-1-INV's own base commit (49c015d) has no `despensa_tumba`
    table at all -- confirmed (`git show 49c015d:body/db.py` names it nowhere). Dropping the table
    from an otherwise-current database reproduces 49c015d's own schema exactly for every OTHER
    table (this slice touches none of them), without pasting its own ~3000-line SCHEMA string
    verbatim the way tests/test_despensa_migracion_vieja.py does for a table that actually changed
    shape. `_conn` above calls db.init() directly (never ensure_ready), so ensure_ready's own
    per-file memo has not yet seen this database -- its first call here is a genuine first call."""

    def setUp(self):
        self.conn = _conn(self)
        _hogar(self.conn, "hogar-1", 1)
        _elegible(self.conn)
        self.huevos = _producto_despensa(self.conn, "hogar-1", 10, "Huevos")
        self.comida_id = db.crear_comida(
            self.conn, 1, "2026-11-29", [{"metric_key": "protein_g", "amount": 10.0, "estimado": False}],
            "huevos", en_casa=True, productos=[{"producto_id": self.huevos, "cantidad": 2.0,
                                                  "unidad": "unidad", "nombre": "Huevos"}])
        fila = _fila_envio(self.conn, self.comida_id)
        self.conn.execute("UPDATE comida_despensa_envio SET estado = 'aplicada' WHERE id = ?", (fila["id"],))
        self.conn.execute("DROP TABLE despensa_tumba")
        self.conn.commit()

    def test_table_is_gone_before_the_fix(self):
        tablas = {r[0] for r in self.conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        self.assertNotIn("despensa_tumba", tablas)

    def test_ensure_ready_adds_the_table_keeping_every_old_row(self):
        db.ensure_ready(self.conn)
        tablas = {r[0] for r in self.conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        self.assertIn("despensa_tumba", tablas)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM despensa_tumba").fetchone()[0], 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM comida").fetchone()[0], 1)
        fila = _fila_envio(self.conn, self.comida_id)
        self.assertEqual(fila["estado"], "aplicada")

    def test_running_it_twice_is_a_no_op(self):
        db.init(self.conn)
        db.init(self.conn)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM despensa_tumba").fetchone()[0], 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM comida").fetchone()[0], 1)


# ---- (b) borrar_para_comida: one tombstone exactly when the cut was live at Hogar ---------------

class BorrarParaComidaEscribeTumbaTest(unittest.TestCase):
    def setUp(self):
        self.conn = _conn(self)
        _hogar(self.conn, "hogar-1", 1)
        _elegible(self.conn)
        self.huevos = _producto_despensa(self.conn, "hogar-1", 10, "Huevos")
        self.conn.commit()

    def _comida_casa(self, day: str = "2026-11-29") -> int:
        return db.crear_comida(
            self.conn, 1, day, [{"metric_key": "protein_g", "amount": 10.0, "estimado": False}],
            "huevos", en_casa=True, productos=[{"producto_id": self.huevos, "cantidad": 2.0,
                                                  "unidad": "unidad", "nombre": "Huevos"}])

    def test_deleting_an_applied_meal_writes_one_tombstone_and_returns_true(self):
        comida_id = self._comida_casa("2026-11-29")
        fila = _fila_envio(self.conn, comida_id)
        self.conn.execute("UPDATE comida_despensa_envio SET estado = 'aplicada' WHERE id = ?", (fila["id"],))
        self.conn.commit()

        resultado = db.borrar_comida(self.conn, 1, comida_id)

        self.assertTrue(resultado)
        tumbas = _tumbas(self.conn, 1)
        self.assertEqual(len(tumbas), 1)
        self.assertEqual(tumbas[0]["origen_id"], fila["origen_id"])
        self.assertEqual(tumbas[0]["dia"], "2026-11-29")
        self.assertEqual(tumbas[0]["estado"], "pendiente")
        self.assertEqual(tumbas[0]["intentos"], 0)
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) FROM comida_despensa_envio WHERE comida_id = ?",
                               (comida_id,)).fetchone()[0], 0)

    def test_deleting_a_meal_waiting_on_a_decision_in_hogar_writes_a_tombstone(self):
        comida_id = self._comida_casa()
        fila = _fila_envio(self.conn, comida_id)
        self.conn.execute("UPDATE comida_despensa_envio SET estado = 'decide_en_hogar' WHERE id = ?",
                           (fila["id"],))
        self.conn.commit()

        resultado = db.borrar_comida(self.conn, 1, comida_id)

        self.assertTrue(resultado)
        self.assertEqual(len(_tumbas(self.conn, 1)), 1)

    def test_deleting_a_meal_never_sent_writes_no_tombstone(self):
        comida_id = self._comida_casa()
        resultado = db.borrar_comida(self.conn, 1, comida_id)
        self.assertFalse(resultado)
        self.assertEqual(_tumbas(self.conn, 1), [])

    def test_a_hogar_origin_meal_writes_no_tombstone(self):
        comida_id = db.crear_comida(
            self.conn, 1, "2026-11-29", [{"metric_key": "protein_g", "amount": 10.0, "estimado": False}],
            "huevos", en_casa=True, origen="hogar", origen_ref="ref-1")
        resultado = db.borrar_comida(self.conn, 1, comida_id)
        self.assertFalse(resultado)
        self.assertEqual(_tumbas(self.conn, 1), [])


# ---- (c) the drain: tombstones first, sharing the cap and the key's own backoff -----------------

class ProcesarPendientesTumbaTest(unittest.TestCase):
    def setUp(self):
        self.conn = _conn(self)
        _elegible(self.conn)
        self.conn.commit()

    def test_200_deletes_the_row(self):
        _insertar_tumba(self.conn, 1, "body-a")
        with mock.patch("body.despensa_adapter.eliminar",
                         return_value=(200, {"estado": "deshecha"}, None)) as m:
            resultado = despensa_envio.procesar_pendientes(self.conn, 1)
        m.assert_called_once_with(self.conn, 1, "body-a")
        self.assertEqual(resultado, {"procesadas": 1, "en_espera": 0})
        self.assertEqual(_tumbas(self.conn, 1), [])

    def test_404_also_deletes_the_row(self):
        """The contract's own repeat-DELETE answer (docs/contracts/despensa-v1.md:278-282: '200
        ... also on a repeat'); a 404 is Hogar saying the cut is already gone either way."""
        _insertar_tumba(self.conn, 1, "body-a")
        with mock.patch("body.despensa_adapter.eliminar",
                         return_value=(404, {"error": "no_encontrada"}, None)):
            resultado = despensa_envio.procesar_pendientes(self.conn, 1)
        self.assertEqual(resultado, {"procesadas": 1, "en_espera": 0})
        self.assertEqual(_tumbas(self.conn, 1), [])

    def test_a_network_failure_keeps_it_with_intentos_1_and_a_backoff(self):
        _insertar_tumba(self.conn, 1, "body-a")
        with mock.patch("body.despensa_adapter.eliminar",
                         return_value=(503, {}, "2026-11-30T01:00:00+00:00")):
            resultado = despensa_envio.procesar_pendientes(self.conn, 1)
        self.assertEqual(resultado["en_espera"], 1)
        tumbas = _tumbas(self.conn, 1)
        self.assertEqual(len(tumbas), 1)
        self.assertEqual(tumbas[0]["estado"], "pendiente")
        self.assertEqual(tumbas[0]["intentos"], 1)
        self.assertEqual(tumbas[0]["ultimo_error"], "503")
        estado = despensa_llave.estado(self.conn, 1)
        self.assertEqual(estado["estado"], "sin_respuesta")
        self.assertIsNotNone(estado["reintentar_despues_de"])

    def test_a_401_keeps_it_and_marks_the_key_rechazada(self):
        _insertar_tumba(self.conn, 1, "body-a")
        with mock.patch("body.despensa_adapter.eliminar", return_value=(401, {}, None)):
            resultado = despensa_envio.procesar_pendientes(self.conn, 1)
        self.assertEqual(resultado["en_espera"], 1)
        tumbas = _tumbas(self.conn, 1)
        self.assertEqual(len(tumbas), 1)
        self.assertEqual(tumbas[0]["estado"], "pendiente")
        self.assertEqual(despensa_llave.estado(self.conn, 1)["estado"], "rechazada")

    def test_a_403_keeps_it_pendiente_with_the_code_and_does_not_stop_the_run(self):
        _insertar_tumba(self.conn, 1, "body-a")
        with mock.patch("body.despensa_adapter.eliminar",
                         return_value=(403, {"error": "requiere_escritura"}, None)):
            resultado = despensa_envio.procesar_pendientes(self.conn, 1)
        self.assertEqual(resultado, {"procesadas": 1, "en_espera": 0})
        tumbas = _tumbas(self.conn, 1)
        self.assertEqual(tumbas[0]["estado"], "pendiente")
        self.assertEqual(tumbas[0]["ultimo_error"], "403")

    def test_a_15_day_old_pending_row_becomes_perdida_and_is_never_sent(self):
        vieja = (datetime.now(timezone.utc) - timedelta(days=15)).isoformat(timespec="seconds")
        _insertar_tumba(self.conn, 1, "body-a", creada_en=vieja)
        with mock.patch("body.despensa_adapter.eliminar") as m:
            resultado = despensa_envio.procesar_pendientes(self.conn, 1)
        m.assert_not_called()
        self.assertEqual(resultado, {"procesadas": 0, "en_espera": 0})
        tumbas = _tumbas(self.conn, 1)
        self.assertEqual(len(tumbas), 1)
        self.assertEqual(tumbas[0]["estado"], "perdida")

    def test_a_13_day_old_pending_row_is_still_sent(self):
        reciente = (datetime.now(timezone.utc) - timedelta(days=13)).isoformat(timespec="seconds")
        _insertar_tumba(self.conn, 1, "body-a", creada_en=reciente)
        with mock.patch("body.despensa_adapter.eliminar",
                         return_value=(200, {"estado": "deshecha"}, None)) as m:
            despensa_envio.procesar_pendientes(self.conn, 1)
        m.assert_called_once()

    def test_tombstones_are_sent_before_outbox_rows(self):
        _insertar_tumba(self.conn, 1, "body-tumba")
        _hogar(self.conn, "hogar-1", 1)
        huevos = _producto_despensa(self.conn, "hogar-1", 10, "Huevos")
        db.crear_comida(
            self.conn, 1, "2026-11-29", [{"metric_key": "protein_g", "amount": 10.0, "estimado": False}],
            "huevos", en_casa=True, productos=[{"producto_id": huevos, "cantidad": 2.0,
                                                  "unidad": "unidad", "nombre": "Huevos"}])
        orden: list[str] = []

        def _eliminar(conn, person_id, origen_id):
            orden.append(f"delete:{origen_id}")
            return 200, {"estado": "deshecha"}, None

        def _post(conn, person_id, cuerpo):
            orden.append("post")
            return 201, {"propuesta_id": "p", "estado": "aplicada"}, None

        with mock.patch("body.despensa_adapter.eliminar", side_effect=_eliminar), \
             mock.patch("body.despensa_adapter.aplicar_o_proponer", side_effect=_post):
            despensa_envio.procesar_pendientes(self.conn, 1)

        self.assertEqual(orden, ["delete:body-tumba", "post"])

    def test_the_cap_is_shared_between_tombstones_and_the_outbox(self):
        for i in range(despensa_envio.CAP_ENVIO_POR_PERSONA):
            _insertar_tumba(self.conn, 1, f"body-tumba-{i}")
        _hogar(self.conn, "hogar-1", 1)
        huevos = _producto_despensa(self.conn, "hogar-1", 10, "Huevos")
        db.crear_comida(
            self.conn, 1, "2026-11-29", [{"metric_key": "protein_g", "amount": 10.0, "estimado": False}],
            "huevos", en_casa=True, productos=[{"producto_id": huevos, "cantidad": 2.0,
                                                  "unidad": "unidad", "nombre": "Huevos"}])

        with mock.patch("body.despensa_adapter.eliminar",
                         return_value=(200, {"estado": "deshecha"}, None)) as m_del, \
             mock.patch("body.despensa_adapter.aplicar_o_proponer") as m_post:
            resultado = despensa_envio.procesar_pendientes(self.conn, 1)

        self.assertEqual(m_del.call_count, despensa_envio.CAP_ENVIO_POR_PERSONA)
        m_post.assert_not_called()
        self.assertEqual(resultado["procesadas"], despensa_envio.CAP_ENVIO_POR_PERSONA)


# ---- (d) the shared-pot author undo now writes a tombstone too (the gap the INV found) ----------

class CompartidaDeshacerAutorEscribeTumbaTest(unittest.TestCase):
    def setUp(self):
        self.conn = _conn(self)
        self.conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'Ana')")
        self.conn.commit()
        _hogar(self.conn, "hogar-1", 1, 2)
        _elegible(self.conn, 1)
        compartir.activar_recibir_comidas(self.conn, 2)
        self.huevos = _producto_despensa(self.conn, "hogar-1", 10, "Huevos")
        self.conn.commit()
        self.resultado = cc.compartir_comida(
            self.conn, 1, day="2026-11-29",
            comensales=[{"person_id": 1, "nutrientes": {"protein_g": 30.0}},
                        {"person_id": 2, "nutrientes": {"protein_g": 15.0}}],
            origen="body", en_casa=True,
            productos=[{"producto_id": self.huevos, "cantidad": 2.0, "unidad": "unidad",
                        "nombre": "Huevos"}])

    def _autor_comida_id(self) -> int:
        porcion = self.conn.execute(
            "SELECT comida_id FROM comida_compartida_porcion WHERE comida_compartida_id = ? "
            "AND person_id = 1", (self.resultado["comida_compartida_id"],),
        ).fetchone()
        return porcion["comida_id"]

    def test_undoing_an_applied_shared_meal_writes_a_tombstone(self):
        comida_id = self._autor_comida_id()
        fila = _fila_envio(self.conn, comida_id)
        self.conn.execute("UPDATE comida_despensa_envio SET estado = 'aplicada' WHERE id = ?", (fila["id"],))
        self.conn.commit()

        resultado = cc.deshacer_autor(self.conn, 1, self.resultado["comida_compartida_id"])

        self.assertTrue(resultado)
        tumbas = _tumbas(self.conn, 1)
        self.assertEqual(len(tumbas), 1)
        self.assertEqual(tumbas[0]["origen_id"], fila["origen_id"])

    def test_undoing_a_shared_meal_never_sent_writes_no_tombstone(self):
        resultado = cc.deshacer_autor(self.conn, 1, self.resultado["comida_compartida_id"])
        self.assertFalse(resultado)
        self.assertEqual(_tumbas(self.conn, 1), [])


# ---- (e) account deletion: this person's own tombstones go, Hogar is never called ----------------

class PrivacidadBorraCuentaTumbaTest(unittest.TestCase):
    def setUp(self):
        self.conn = _conn(self)
        self.conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'Otra')")
        self.conn.commit()

    def test_delete_person_removes_their_own_tombstones_and_calls_hogar_for_none_of_them(self):
        _insertar_tumba(self.conn, 1, "body-mia")
        _insertar_tumba(self.conn, 2, "body-ajena")

        with mock.patch("body.despensa_adapter.eliminar") as m:
            privacidad.delete_person(self.conn, 1)

        m.assert_not_called()
        self.assertEqual(_tumbas(self.conn, 1), [])
        self.assertEqual(len(_tumbas(self.conn, 2)), 1)

    def test_export_is_counts_per_estado_only_never_the_origen_id(self):
        _insertar_tumba(self.conn, 1, "body-mia")
        self.conn.execute("UPDATE despensa_tumba SET estado = 'perdida' WHERE origen_id = 'body-mia'")
        self.conn.commit()
        _insertar_tumba(self.conn, 1, "body-mia-2")

        data = privacidad.export_person(self.conn, 1)

        self.assertEqual(data["despensa_tumba_estados"], {"perdida": 1, "pendiente": 1})
        self.assertNotIn("body-mia", str(data["despensa_tumba_estados"]))

    def test_export_of_another_person_sees_nothing(self):
        _insertar_tumba(self.conn, 1, "body-mia")
        data = privacidad.export_person(self.conn, 2)
        self.assertEqual(data["despensa_tumba_estados"], {})


# ---- (f) moving hosts: despensa_tumba is a skipped table -----------------------------------------

class MudanzaCensoTumbaTest(unittest.TestCase):
    def test_despensa_tumba_is_a_skipped_table_never_moved(self):
        self.assertEqual(
            mudanza.SKIPPED_TABLES["despensa_tumba"],
            "pending DELETEs to the source host's Hogar; never moved",
        )

    def test_despensa_tumba_is_covered_by_the_person_table_census(self):
        conn = _conn(self)
        self.assertIn("despensa_tumba", privacidad.person_tables(conn))
        covered = set(mudanza.REGISTRY_BY_NAME) | set(mudanza.SKIPPED_TABLES)
        self.assertIn("despensa_tumba", covered)


if __name__ == "__main__":
    unittest.main()
