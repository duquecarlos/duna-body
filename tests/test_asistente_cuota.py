"""BODY-ASISTENTE-ASPECTO-LOTES-1 ruling 12 (HOGAR-ASISTENTE-CUOTA-3): the monthly counter (200
messages, information only, never refuses) and the daily ceiling, now Lotes' own 40 requests a
day, hidden -- ported from Hogar's uso.py at 8e16f47. Invented demo data only, no real health
figures.
"""
import os
import tempfile
import unittest
from pathlib import Path

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

from fastapi.testclient import TestClient

from body import config, db, identity, web
from body.agente import cliente, uso


def _reset_db():
    orig = config.DB_PATH
    config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "cuota.db"
    conn = db.connect()
    db.init(conn)
    return conn, orig


class CuotaMensualTest(unittest.TestCase):
    def setUp(self):
        self.conn, self.orig_db_path = _reset_db()
        self.addCleanup(self.conn.close)
        self.addCleanup(lambda: setattr(config, "DB_PATH", self.orig_db_path))

    def test_default_monthly_allowance_is_200(self):
        self.assertEqual(uso.cuota_mensual(), 200)

    def test_counts_only_this_persons_questions_this_month(self):
        for _ in range(5):
            uso.registrar(self.conn, 1, "anthropic", "modelo", cliente.Uso(entrada=1, salida=1), 1, "texto", None)
        self.assertEqual(uso.preguntas_mes(self.conn, 1), 5)

    def test_cuota_body_carries_the_lotes_names(self):
        uso.registrar(self.conn, 1, "anthropic", "modelo", cliente.Uso(entrada=1, salida=1), 1, "texto", None)
        cuerpo = uso.cuota(self.conn, 1)
        self.assertEqual(cuerpo["preguntas_mes"], 1)
        self.assertEqual(cuerpo["cuota_mensual"], 200)
        self.assertRegex(cuerpo["reinicia_en"], r"^\d{4}-\d{2}-01$")

    def test_the_monthly_figure_itself_never_appears_in_a_refusal_path(self):
        # The 200/month figure is read only by cuota()/preguntas_mes() (GET /asistente/cuota) --
        # verificar_tope() never reads it; only the daily 40 (TopeDiarioEs40Test) can refuse.
        import inspect
        fuente = inspect.getsource(uso.verificar_tope)
        self.assertNotIn("preguntas_mes", fuente)
        self.assertNotIn("cuota_mensual", fuente)


class CuotaRouteTest(unittest.TestCase):
    def setUp(self):
        self.conn, self.orig_db_path = _reset_db()
        self.addCleanup(self.conn.close)
        self.addCleanup(lambda: setattr(config, "DB_PATH", self.orig_db_path))
        self.addCleanup(web.app.dependency_overrides.clear)
        web.app.dependency_overrides[identity.current_person_id] = lambda: 1
        self.client = TestClient(web.app, follow_redirects=False)

    def test_get_asistente_cuota_returns_the_body(self):
        r = self.client.get("/asistente/cuota")
        self.assertEqual(r.status_code, 200)
        datos = r.json()
        self.assertEqual(datos["preguntas_mes"], 0)
        self.assertEqual(datos["cuota_mensual"], 200)
        self.assertIn("reinicia_en", datos)

    def test_cache_control_is_no_store(self):
        r = self.client.get("/asistente/cuota")
        self.assertEqual(r.headers.get("cache-control"), "no-store")

    def test_another_persons_count_never_leaks_in(self):
        self.conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'B')")
        self.conn.commit()
        uso.registrar(self.conn, 2, "anthropic", "modelo", cliente.Uso(entrada=1, salida=1), 1, "texto", None)
        r = self.client.get("/asistente/cuota")
        self.assertEqual(r.json()["preguntas_mes"], 0)


class TopeDiarioEs40Test(unittest.TestCase):
    """HOGAR-ASISTENTE-CUOTA-1: the daily ceiling is Lotes' own 40 requests a day, and it now
    applies ALWAYS (priced model or not), checked before the spend ceiling."""

    def setUp(self):
        self.conn, self.orig_db_path = _reset_db()
        self.addCleanup(self.conn.close)
        self.addCleanup(lambda: setattr(config, "DB_PATH", self.orig_db_path))
        guardado = os.environ.get("BODY_AGENTE_CONTEO_DIARIO")
        self.addCleanup(lambda: (os.environ.pop("BODY_AGENTE_CONTEO_DIARIO", None) if guardado is None
                                  else os.environ.__setitem__("BODY_AGENTE_CONTEO_DIARIO", guardado)))
        os.environ.pop("BODY_AGENTE_CONTEO_DIARIO", None)

    def test_default_daily_ceiling_is_40(self):
        self.assertEqual(uso.DEFAULT_CONTEO_DIARIO, 40)

    def test_the_41st_question_today_is_refused_on_the_default(self):
        for _ in range(40):
            uso.registrar(self.conn, 1, "anthropic", "modelo-sin-precio", cliente.Uso(entrada=1, salida=1),
                          1, "texto", None)
        with self.assertRaises(uso.TopeRefusal):
            uso.verificar_tope(self.conn, 1, "anthropic", "modelo-sin-precio")

    def test_the_40th_question_today_is_still_allowed(self):
        for _ in range(39):
            uso.registrar(self.conn, 1, "anthropic", "modelo-sin-precio", cliente.Uso(entrada=1, salida=1),
                          1, "texto", None)
        uso.verificar_tope(self.conn, 1, "anthropic", "modelo-sin-precio")  # does not raise

    def test_count_checks_even_for_a_priced_model_under_its_spend_ceiling(self):
        self.conn.execute(
            "INSERT INTO precio_modelo (proveedor, modelo, tipo, micro_usd_por_millon) VALUES "
            "('anthropic', 'modelo-con-precio', 'entrada', 1), ('anthropic', 'modelo-con-precio', 'salida', 1), "
            "('anthropic', 'modelo-con-precio', 'cache_lectura', 1), ('anthropic', 'modelo-con-precio', 'cache_escritura', 1)"
        )
        self.conn.commit()
        for _ in range(40):
            uso.registrar(self.conn, 1, "anthropic", "modelo-con-precio", cliente.Uso(entrada=1, salida=1),
                          1, "texto", None)
        with self.assertRaises(uso.TopeRefusal):
            uso.verificar_tope(self.conn, 1, "anthropic", "modelo-con-precio")


if __name__ == "__main__":
    unittest.main()
