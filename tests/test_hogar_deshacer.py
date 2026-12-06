"""BODY-HOGAR-DESHACER-1: POST /api/hogar/deshacer, the hogar:escribir door's own undo for a write
Hogar itself made through POST /api/hogar/registrar -- found again by the same `ref`, undone
through the SAME `agente_propuestas.deshacer` the assistant's own card uses. Through the real
route only. Invented demo data, no real figures.
"""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

from fastapi.testclient import TestClient

from body import config, cuenta, db, dispositivo, web


def _reset_db(tc: unittest.TestCase, name: str):
    orig = config.DB_PATH
    tc.addCleanup(lambda: setattr(config, "DB_PATH", orig))
    config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / name
    conn = db.connect()
    tc.addCleanup(conn.close)
    db.ensure_ready(conn)
    return conn


class HogarDeshacerTest(unittest.TestCase):
    def setUp(self):
        self.conn = _reset_db(self, "deshacer.db")
        self.conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'B')")
        self.conn.commit()
        patcher_env = mock.patch.dict(os.environ, {cuenta.ISSUER_ENV: "https://fake-cuenta.test"})
        patcher_env.start()
        self.addCleanup(patcher_env.stop)
        self.client = TestClient(web.app, follow_redirects=False)
        self.key = dispositivo.crear(self.conn, 1, "PC", {"hogar:escribir"})

    def _registrar(self, ref: str, descripcion: str = "Arroz con pollo", amount: float = 35,
                    key: str | None = None) -> dict:
        body = {"herramienta": "registrar_comida",
                "argumentos": {"descripcion": descripcion,
                                "cantidades": [{"metric_key": "protein_g", "amount": amount}]},
                "ref": ref}
        return self.client.post("/api/hogar/registrar", json=body,
                                 headers={"Authorization": f"Bearer {key or self.key}"}).json()

    def _deshacer(self, ref, key: str | None = None):
        headers = {"Authorization": f"Bearer {key}"} if key else {"Authorization": f"Bearer {self.key}"}
        return self.client.post("/api/hogar/deshacer", json={"ref": ref}, headers=headers)

    def _n(self, sql: str, *params) -> int:
        return self.conn.execute(sql, params).fetchone()["n"]

    def test_undo_removes_the_meal_and_its_amounts(self):
        self._registrar("meal-1")
        self.assertEqual(self._n("SELECT COUNT(*) AS n FROM comida WHERE person_id = 1"), 1)
        comida_id = self.conn.execute("SELECT id FROM comida WHERE person_id = 1").fetchone()["id"]
        self.assertEqual(self._n("SELECT COUNT(*) AS n FROM ingesta WHERE comida_id = ?", comida_id), 1)

        r = self._deshacer("meal-1")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers.get("cache-control"), "no-store")
        self.assertEqual(r.json(), {"ok": True, "estado": "deshecha"})
        self.assertEqual(self._n("SELECT COUNT(*) AS n FROM comida WHERE person_id = 1"), 0)
        self.assertEqual(self._n("SELECT COUNT(*) AS n FROM ingesta WHERE comida_id = ?", comida_id), 0)
        # the row is never deleted, so the original ref keeps answering ya_estaba
        self.assertEqual(
            self._n("SELECT COUNT(*) AS n FROM escritura_externa WHERE person_id = 1 AND ref = 'meal-1'"), 1)

    def test_repeat_is_200_deshecha_and_touches_nothing_again(self):
        self._registrar("meal-2")
        self._deshacer("meal-2")
        r2 = self._deshacer("meal-2")
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(r2.json(), {"ok": True, "estado": "deshecha"})
        self.assertEqual(self._n("SELECT COUNT(*) AS n FROM comida WHERE person_id = 1"), 0)

    def test_a_retried_write_after_undo_never_recreates_the_meal(self):
        self._registrar("meal-3")
        self._deshacer("meal-3")
        retried = self._registrar("meal-3")
        self.assertTrue(retried["ok"])
        self.assertEqual(retried["estado"], "ya_estaba")
        self.assertEqual(self._n("SELECT COUNT(*) AS n FROM comida WHERE person_id = 1"), 0)

    def test_unknown_ref_404(self):
        r = self._deshacer("never-existed")
        self.assertEqual(r.status_code, 404)
        self.assertEqual(r.json(), {"ok": False, "motivo": "no_encontrada"})

    def test_another_persons_ref_404_never_403(self):
        key_b = dispositivo.crear(self.conn, 2, "PC de B", {"hogar:escribir"})
        self._registrar("only-a")
        r = self._deshacer("only-a", key=key_b)
        self.assertEqual(r.status_code, 404)
        self.assertEqual(r.json(), {"ok": False, "motivo": "no_encontrada"})
        self.assertEqual(self._n("SELECT COUNT(*) AS n FROM comida WHERE person_id = 1"), 1)

    def test_meal_edited_in_body_first_is_409_cambio(self):
        self._registrar("meal-4")
        comida_id = self.conn.execute("SELECT id FROM comida WHERE person_id = 1").fetchone()["id"]
        self.conn.execute("UPDATE comida SET descripcion = 'Otra cosa' WHERE id = ?", (comida_id,))
        self.conn.commit()

        r = self._deshacer("meal-4")
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.json(), {"ok": False, "motivo": "cambio"})
        self.assertEqual(self._n("SELECT COUNT(*) AS n FROM comida WHERE person_id = 1"), 1)

    def test_no_header_401(self):
        r = self.client.post("/api/hogar/deshacer", json={"ref": "x"})
        self.assertEqual(r.status_code, 401)

    def test_hogar_leer_only_key_403(self):
        key = dispositivo.crear(self.conn, 2, "PC leer", {"hogar:leer"})
        r = self._deshacer("x", key=key)
        self.assertEqual(r.status_code, 403)

    def test_malformed_ref_refused(self):
        for bad_ref in (123, "", "x" * 129, [], {}, True, None):
            r = self.client.post("/api/hogar/deshacer", json={"ref": bad_ref},
                                  headers={"Authorization": f"Bearer {self.key}"})
            self.assertEqual(r.status_code, 400, f"ref={bad_ref!r} should be refused")

    def test_missing_ref_400(self):
        r = self.client.post("/api/hogar/deshacer", json={},
                              headers={"Authorization": f"Bearer {self.key}"})
        self.assertEqual(r.status_code, 400)

    def test_malformed_json_body_400(self):
        r = self.client.post("/api/hogar/deshacer", content=b"not json",
                              headers={"Authorization": f"Bearer {self.key}"})
        self.assertEqual(r.status_code, 400)


if __name__ == "__main__":
    unittest.main()
