"""GET /admin/usage/daily -- Body's admin plane (BODY-AGENTE-USO-ADMIN-1): admin-plane-v1,
admin-plane-v1-amendment-usage, agent-capabilities-v1 amendment 8 item 3 (the parity floor).
Invented demo data only, no real figure, no network -- every uso_agente row here is built by
hand, never read from the real database.
"""
from __future__ import annotations

import os
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

from fastapi.testclient import TestClient

from body import config, db, identity, web

client = TestClient(web.app, follow_redirects=False)

_ADMIN_ENV = ("BODY_ADMIN_TOKEN",)
_TOKEN = "zz-test-admin-token-not-real"

# A (proveedor, modelo) pair that never collides with body/agente/precios.json's own seeded rows
# (anthropic/claude-sonnet-5-5, openai/gpt-6.1-sol, gemini/gemini-3.8-flash) -- precios.sembrar's
# INSERT OR IGNORE would otherwise race this file's own hand-inserted prices against the real seed,
# depending on which test module happens to run first in the same process.
_PROVEEDOR = "anthropic"
_MODELO_CON_PRECIO = "zz-modelo-prueba-1"
_MODELO_SIN_PRECIO = "zz-modelo-sin-precio-1"


def _borrar_env(*nombres):
    guardado = {n: os.environ.pop(n, None) for n in nombres}

    def _restaurar():
        for n, v in guardado.items():
            if v is not None:
                os.environ[n] = v
            else:
                os.environ.pop(n, None)
    return _restaurar


def _reset_db(tc: unittest.TestCase):
    orig = config.DB_PATH
    tc.addCleanup(lambda: setattr(config, "DB_PATH", orig))
    tc.addCleanup(web.app.dependency_overrides.clear)
    tc.addCleanup(_borrar_env(*_ADMIN_ENV))
    for n in _ADMIN_ENV:
        os.environ.pop(n, None)
    config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "admin-uso.db"
    conn = db.connect()
    tc.addCleanup(conn.close)
    db.init(conn)
    return conn


def _token_on(tc: unittest.TestCase, token: str = _TOKEN) -> str:
    os.environ["BODY_ADMIN_TOKEN"] = token
    return token


def _bearer(token: str = _TOKEN) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _fila(conn, *, person_id=1, creado_en="2026-11-20T15:00:00+00:00", proveedor=_PROVEEDOR,
          modelo=_MODELO_CON_PRECIO, entrada=1000, salida=200, cache_lectura=0, cache_escritura=0,
          rondas=1, motivo_fin="texto", codigo_error=None, es_pregunta=1, superficie="asistente"):
    conn.execute(
        "INSERT INTO uso_agente (person_id, creado_en, proveedor, modelo, entrada, salida, cache_lectura, "
        "cache_escritura, rondas, motivo_fin, codigo_error, es_pregunta, superficie) VALUES "
        "(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (person_id, creado_en, proveedor, modelo, entrada, salida, cache_lectura, cache_escritura,
         rondas, motivo_fin, codigo_error, es_pregunta, superficie))
    conn.commit()


def _precio(conn, *, proveedor=_PROVEEDOR, modelo=_MODELO_CON_PRECIO, desde="2000-01-01",
            entrada=1_000_000, salida=5_000_000, cache_lectura=100_000, cache_escritura=1_250_000):
    for tipo, valor in (("entrada", entrada), ("salida", salida), ("cache_lectura", cache_lectura),
                        ("cache_escritura", cache_escritura)):
        conn.execute(
            "INSERT INTO precio_modelo (proveedor, modelo, tipo, desde, micro_usd_por_millon) "
            "VALUES (?, ?, ?, ?, ?)",
            (proveedor, modelo, tipo, desde, valor))
    conn.commit()


def _get(**params):
    return client.get("/admin/usage/daily", headers=_bearer(), params=params)


class AuthTest(unittest.TestCase):
    def setUp(self):
        self.conn = _reset_db(self)

    def test_503_when_token_unset(self):
        r = client.get("/admin/usage/daily", params={"from": "2026-11-20", "to": "2026-11-20"})
        self.assertEqual(r.status_code, 503)

    def test_401_on_missing_header(self):
        _token_on(self)
        r = client.get("/admin/usage/daily", params={"from": "2026-11-20", "to": "2026-11-20"})
        self.assertEqual(r.status_code, 401)

    def test_401_on_wrong_token(self):
        _token_on(self)
        r = client.get("/admin/usage/daily", headers=_bearer("wrong-token"),
                        params={"from": "2026-11-20", "to": "2026-11-20"})
        self.assertEqual(r.status_code, 401)

    def test_200_on_the_right_token(self):
        _token_on(self)
        r = _get(**{"from": "2026-11-20", "to": "2026-11-20"})
        self.assertEqual(r.status_code, 200)


class ValidationTest(unittest.TestCase):
    def setUp(self):
        self.conn = _reset_db(self)
        _token_on(self)

    def test_422_on_an_inverted_range(self):
        r = _get(**{"from": "2026-11-21", "to": "2026-11-20"})
        self.assertEqual(r.status_code, 422)

    def test_422_on_a_93_day_range(self):
        r = _get(**{"from": "2026-01-01", "to": "2026-04-04"})  # 94 days inclusive
        self.assertEqual(r.status_code, 422)

    def test_92_day_range_is_accepted(self):
        r = _get(**{"from": "2026-01-01", "to": "2026-04-02"})  # 92 days inclusive
        self.assertEqual(r.status_code, 200)

    def test_404_on_a_foreign_tenant_id(self):
        r = _get(**{"from": "2026-11-20", "to": "2026-11-20", "tenant_id": "lotes"})
        self.assertEqual(r.status_code, 404)

    def test_own_tenant_id_is_accepted(self):
        r = _get(**{"from": "2026-11-20", "to": "2026-11-20", "tenant_id": "body"})
        self.assertEqual(r.status_code, 200)

    def test_empty_range_answers_200_with_no_rows(self):
        r = _get(**{"from": "2026-01-01", "to": "2026-01-02"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["rows"], [])


class BucketingTest(unittest.TestCase):
    """Bogota day boundaries, not UTC -- America/Bogota is UTC-5, with no DST."""

    def setUp(self):
        self.conn = _reset_db(self)
        _token_on(self)
        _precio(self.conn)

    def test_a_call_just_after_utc_midnight_lands_on_the_previous_bogota_day(self):
        # 2026-11-21T04:30:00Z is 2026-11-20T23:30:00-05:00 in Bogota -- still the 20th there.
        _fila(self.conn, creado_en="2026-11-21T04:30:00+00:00")
        r = _get(**{"from": "2026-11-20", "to": "2026-11-20"})
        self.assertEqual(r.status_code, 200)
        rows = r.json()["rows"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["day"], "2026-11-20")

    def test_the_same_call_does_not_appear_on_the_utc_day(self):
        _fila(self.conn, creado_en="2026-11-21T04:30:00+00:00")
        r = _get(**{"from": "2026-11-21", "to": "2026-11-21"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["rows"], [])


class TokenArithmeticTest(unittest.TestCase):
    def setUp(self):
        self.conn = _reset_db(self)
        _token_on(self)
        _precio(self.conn, entrada=1_000_000, salida=5_000_000, cache_lectura=100_000,
                cache_escritura=1_250_000)

    def test_input_output_and_cached_token_counts(self):
        _fila(self.conn, entrada=1000, salida=200, cache_lectura=300, cache_escritura=50)
        r = _get(**{"from": "2026-11-20", "to": "2026-11-20"})
        row = r.json()["rows"][0]
        self.assertEqual(row["input_tokens"], 1000 + 300 + 50)
        self.assertEqual(row["output_tokens"], 200)
        self.assertEqual(row["cached_tokens"], 300)
        self.assertEqual(row["cache_write_tokens"], 50)

    def test_cost_shares_sum_exactly_to_the_total(self):
        _fila(self.conn, entrada=1000, salida=200, cache_lectura=300, cache_escritura=50)
        row = _get(**{"from": "2026-11-20", "to": "2026-11-20"}).json()["rows"][0]
        self.assertFalse(row["unpriced"])
        self.assertEqual(row["precio_fuente"], "tabla")
        suma = (row["input_cost_usd_micro"] + row["output_cost_usd_micro"]
                + row["cached_cost_usd_micro"] + row["cache_write_cost_usd_micro"])
        self.assertEqual(suma, row["cost_usd_micro"])
        # entrada priced at 1_000_000 micro/million -> 1000 * 1_000_000 // 1_000_000 = 1000
        self.assertEqual(row["input_cost_usd_micro"], 1000)
        self.assertEqual(row["output_cost_usd_micro"], 200 * 5_000_000 // 1_000_000)
        self.assertEqual(row["cached_cost_usd_micro"], 300 * 100_000 // 1_000_000)
        self.assertEqual(row["cache_write_cost_usd_micro"], 50 * 1_250_000 // 1_000_000)

    def test_ahorro_and_costo_sin_cache(self):
        _fila(self.conn, entrada=1000, salida=0, cache_lectura=300, cache_escritura=0)
        row = _get(**{"from": "2026-11-20", "to": "2026-11-20"}).json()["rows"][0]
        ahorro_esperado = 300 * (1_000_000 - 100_000) // 1_000_000
        self.assertEqual(row["ahorro_cache_usd_micro"], ahorro_esperado)
        self.assertEqual(row["costo_sin_cache_usd_micro"], row["cost_usd_micro"] + ahorro_esperado)

    def test_no_cache_read_gives_zero_ahorro(self):
        _fila(self.conn, entrada=1000, salida=0, cache_lectura=0, cache_escritura=0)
        row = _get(**{"from": "2026-11-20", "to": "2026-11-20"}).json()["rows"][0]
        self.assertEqual(row["ahorro_cache_usd_micro"], 0)
        self.assertEqual(row["costo_sin_cache_usd_micro"], row["cost_usd_micro"])

    def test_errores_counts_only_rows_with_a_codigo_error(self):
        _fila(self.conn, creado_en="2026-11-20T10:00:00+00:00", codigo_error=None)
        _fila(self.conn, creado_en="2026-11-20T11:00:00+00:00", codigo_error="proveedor")
        row = _get(**{"from": "2026-11-20", "to": "2026-11-20"}).json()["rows"][0]
        self.assertEqual(row["requests"], 2)
        self.assertEqual(row["errores"], 1)


class UnpricedTest(unittest.TestCase):
    def setUp(self):
        self.conn = _reset_db(self)
        _token_on(self)

    def test_a_model_with_no_price_is_null_cost_not_zero(self):
        _fila(self.conn, modelo=_MODELO_SIN_PRECIO)
        row = _get(**{"from": "2026-11-20", "to": "2026-11-20"}).json()["rows"][0]
        self.assertTrue(row["unpriced"])
        self.assertEqual(row["precio_fuente"], "sin_precio")
        for campo in ("cost_usd_micro", "input_cost_usd_micro", "output_cost_usd_micro",
                      "cached_cost_usd_micro", "cache_write_cost_usd_micro",
                      "ahorro_cache_usd_micro", "costo_sin_cache_usd_micro"):
            self.assertIsNone(row[campo], campo)


class MixedPriceSourceTest(unittest.TestCase):
    """Ruling 2b: a bucket mixing a priced call with an unpriced one is 'mixto', never silently
    'tabla' or 'sin_precio' -- and still unpriced overall (ANY unpriced call unprices the bucket).
    Bogota day 2026-11-20 spans two UTC calendar dates (2026-11-20 and 2026-11-21, America/Bogota
    is UTC-5 with no DST) -- a price whose `desde` falls exactly between them prices one of the
    two UTC dates and not the other, so both calls still land in the SAME bucket."""

    _MODELO = "zz-modelo-mixto-1"

    def setUp(self):
        self.conn = _reset_db(self)
        _token_on(self)
        _precio(self.conn, modelo=self._MODELO, desde="2026-11-21")

    def test_same_bucket_mixing_priced_and_unpriced_calls_is_mixto(self):
        _fila(self.conn, modelo=self._MODELO, creado_en="2026-11-20T10:00:00+00:00")  # UTC date 11-20: unpriced
        _fila(self.conn, modelo=self._MODELO, creado_en="2026-11-21T03:00:00+00:00")  # UTC date 11-21: priced
        rows = _get(**{"from": "2026-11-20", "to": "2026-11-20"}).json()["rows"]
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["requests"], 2)
        self.assertTrue(row["unpriced"])
        self.assertEqual(row["precio_fuente"], "mixto")


class GroupByUserTest(unittest.TestCase):
    def setUp(self):
        self.conn = _reset_db(self)
        _token_on(self)
        _precio(self.conn)
        self.conn.execute("INSERT INTO person (id, display_name, timezone, language) "
                           "VALUES (2, 'ZZ-OTRO', 'America/Bogota', 'es')")
        self.conn.commit()

    def test_without_group_by_user_is_null_and_persons_are_merged(self):
        _fila(self.conn, person_id=1, creado_en="2026-11-20T10:00:00+00:00")
        _fila(self.conn, person_id=2, creado_en="2026-11-20T11:00:00+00:00")
        row = _get(**{"from": "2026-11-20", "to": "2026-11-20"}).json()["rows"][0]
        self.assertIsNone(row["user"])
        self.assertEqual(row["requests"], 2)

    def test_group_by_user_splits_rows_and_name_is_always_null(self):
        _fila(self.conn, person_id=1, creado_en="2026-11-20T10:00:00+00:00")
        _fila(self.conn, person_id=2, creado_en="2026-11-20T11:00:00+00:00")
        rows = _get(**{"from": "2026-11-20", "to": "2026-11-20", "group_by": "user"}).json()["rows"]
        self.assertEqual(len(rows), 2)
        ids = {row["user"]["id"] for row in rows}
        self.assertEqual(ids, {"1", "2"})
        for row in rows:
            self.assertIsNone(row["user"]["name"])


class SurfacesTest(unittest.TestCase):
    def setUp(self):
        self.conn = _reset_db(self)
        _token_on(self)
        _precio(self.conn)

    def test_every_surface_present_in_the_rows_carries_a_label(self):
        _fila(self.conn, creado_en="2026-11-20T10:00:00+00:00", superficie="asistente")
        _fila(self.conn, creado_en="2026-11-20T11:00:00+00:00", superficie="asistente_voz")
        _fila(self.conn, creado_en="2026-11-20T12:00:00+00:00", superficie="etiqueta")
        body = _get(**{"from": "2026-11-20", "to": "2026-11-20"}).json()
        claves_filas = {row["surface"] for row in body["rows"]}
        self.assertEqual(claves_filas, {"assistant", "assistant_voice", "food_label"})
        claves_surfaces = {s["key"]: s["label_es"] for s in body["surfaces"]}
        for clave in claves_filas:
            self.assertIn(clave, claves_surfaces)
            self.assertTrue(claves_surfaces[clave])

    def test_no_surface_is_invented_when_nothing_used_it(self):
        _fila(self.conn, creado_en="2026-11-20T10:00:00+00:00", superficie="asistente")
        body = _get(**{"from": "2026-11-20", "to": "2026-11-20"}).json()
        self.assertEqual({s["key"] for s in body["surfaces"]}, {"assistant"})


class NoContentLeakTest(unittest.TestCase):
    """Ruling 2: a test builds rows whose conversations carry invented health numbers and question
    text, then asserts that none of those strings and no conversacion/mensaje key appears anywhere
    in the JSON -- this read carries counts, provider, model, tokens, cost and outcome ONLY."""

    _MARCADOR_PREGUNTA = "ZZ-PREGUNTA-INVENTADA-no-debe-salir-93217"
    _MARCADOR_FIGURA = "ZZ-FC-INVENTADA-184"

    def setUp(self):
        self.conn = _reset_db(self)
        _token_on(self)
        _precio(self.conn)

    def test_no_question_answer_or_health_figure_ever_appears(self):
        cid = self.conn.execute(
            "INSERT INTO conversacion_agente (person_id, creada_en) VALUES (1, '2026-11-20T10:00:00+00:00')"
        ).lastrowid
        self.conn.execute(
            "INSERT INTO mensaje_agente (conversacion_id, person_id, rol, contenido_json, creado_en) "
            "VALUES (?, 1, 'usuario', ?, '2026-11-20T10:00:00+00:00')",
            (cid, f'[{{"tipo": "texto", "texto": "{self._MARCADOR_PREGUNTA} {self._MARCADOR_FIGURA}"}}]'))
        _fila(self.conn, creado_en="2026-11-20T10:00:01+00:00")
        r = _get(**{"from": "2026-11-20", "to": "2026-11-20", "group_by": "user"})
        self.assertEqual(r.status_code, 200)
        texto = r.text
        self.assertNotIn(self._MARCADOR_PREGUNTA, texto)
        self.assertNotIn(self._MARCADOR_FIGURA, texto)
        self.assertNotIn("conversacion", texto)
        self.assertNotIn("mensaje", texto)
        for row in r.json()["rows"]:
            self.assertNotIn("conversacion_id", row)
            self.assertNotIn("mensaje", row)


class EtiquetaMeteringTest(unittest.TestCase):
    """BODY-AGENTE-USO-ADMIN-1 ruling 3: the food-label photo call is metered like every other --
    one uso_agente row with superficie='etiqueta', written after the provider call, never before
    it. Demo provider only, no network."""

    _JPEG_HEADERS = {"Content-Type": "image/jpeg"}
    _PROVIDER_ENV_VARS = ("BODY_AGENTE_PROVEEDOR", "BODY_AGENTE_MODELO", "BODY_AGENTE_ANTHROPIC_API_KEY",
                          "BODY_AGENTE_OPENAI_API_KEY", "BODY_AGENTE_GEMINI_API_KEY")

    def setUp(self):
        self.conn = _reset_db(self)
        self.addCleanup(_borrar_env(*self._PROVIDER_ENV_VARS))
        for n in self._PROVIDER_ENV_VARS:
            os.environ.pop(n, None)
        os.environ["BODY_AGENTE_PROVEEDOR"] = "demo"
        web.app.dependency_overrides[identity.current_person_id] = lambda: 1

    def _filas_etiqueta(self):
        return self.conn.execute(
            "SELECT superficie, es_pregunta, motivo_fin, codigo_error FROM uso_agente "
            "WHERE superficie = 'etiqueta'"
        ).fetchall()

    def test_a_successful_read_writes_exactly_one_row(self):
        r = client.post("/comida/productos/etiqueta", content=b"x" * 1000, headers=self._JPEG_HEADERS)
        self.assertEqual(r.status_code, 200)
        filas = self._filas_etiqueta()
        self.assertEqual(len(filas), 1)
        self.assertEqual(filas[0]["es_pregunta"], 0)
        self.assertIsNone(filas[0]["codigo_error"])

    def test_a_pre_call_refusal_writes_no_row(self):
        from body.rutas import comida
        r = client.post("/comida/productos/etiqueta", content=b"x" * (comida.MAX_ETIQUETA_BYTES + 1),
                         headers=self._JPEG_HEADERS)
        self.assertEqual(r.status_code, 413)
        self.assertEqual(self._filas_etiqueta(), [])

    def test_the_metered_row_is_readable_from_the_admin_plane(self):
        r = client.post("/comida/productos/etiqueta", content=b"x" * 1000, headers=self._JPEG_HEADERS)
        self.assertEqual(r.status_code, 200)
        hoy = self.conn.execute("SELECT creado_en FROM uso_agente WHERE superficie = 'etiqueta'").fetchone()
        # Query a day either side of the UTC date too: the Bogota bucketing (BucketingTest) can
        # land a call near UTC midnight on the Bogota day before its own UTC calendar date.
        dia_utc = date.fromisoformat(hoy["creado_en"][:10])
        _token_on(self)
        body = _get(**{"from": (dia_utc - timedelta(days=1)).isoformat(),
                        "to": (dia_utc + timedelta(days=1)).isoformat()}).json()
        filas = [row for row in body["rows"] if row["surface"] == "food_label"]
        self.assertEqual(len(filas), 1)
        self.assertEqual(filas[0]["requests"], 1)


if __name__ == "__main__":
    unittest.main()
