"""BODY-DESPENSA-PULIDO-1: two honest-state fixes, measured on main.

Ruling 1: the Ajustes -> "Despensa del hogar" card's "/settings/despensa/quitar" form renders
only when a key is actually saved -- the same `despensa_llave_guardada` condition the "Proponer a
Hogar" block below it already uses. Ruling 2: body.musculo.compute_ventana's own window version
names "historial_corto" (never "sin_datos") for a region that HAS sets in the 30/90-day window but
too few prior weeks of history to compare against -- Body has the data, it lacks the history.
BODY-GIRO-VENTANAS-COLOR-1 (musculo-ventana-v3) widened that history to a chronic span that
INCLUDES the window, so "historial_corto" is now the rarer case of the two -- see
VentanaHistorialCortoTest's own updated docstring below for the new numbers.
Invented demo data only; no network.
"""
import json
import os
import re
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

from tests._db import open_conn

from fastapi.testclient import TestClient

from body import config, db, despensa_llave, fechas, garmin_adapter, garmin_cuenta, identity, \
    musculo, web

TOKEN_KEY_HEX = "33" * 32
LLAVE_DEMO = "llave-de-prueba-pulido-1"

client = TestClient(web.app, follow_redirects=False)


def _bloque_json(html: str, clase: str):
    m = re.search(rf'<script type="application/json" class="{clase}">(.*?)</script>', html, re.S)
    return json.loads(m.group(1)) if m else None


# ---------------------------------------------------------------------------------------------
# Ruling 1: the "quitar" form shows only when there is a key to remove.
# ---------------------------------------------------------------------------------------------

class QuitarFormHiddenWithNoKeyTest(unittest.TestCase):
    def setUp(self):
        orig_db_path = config.DB_PATH
        self.addCleanup(lambda: setattr(config, "DB_PATH", orig_db_path))
        config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "pulido_quitar.db"
        self.conn = db.connect()
        self.addCleanup(self.conn.close)
        db.init(self.conn)
        patcher = mock.patch.dict(os.environ, {garmin_cuenta.KEY_ENV: TOKEN_KEY_HEX})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_no_key_saved_hides_the_quitar_form(self):
        r = client.get("/settings")
        self.assertEqual(r.status_code, 200)
        self.assertNotIn("/settings/despensa/quitar", r.text)

    def test_key_saved_shows_the_quitar_form(self):
        despensa_llave.guardar(self.conn, 1, LLAVE_DEMO)
        self.conn.commit()
        r = client.get("/settings")
        self.assertEqual(r.status_code, 200)
        self.assertIn("/settings/despensa/quitar", r.text)


# ---------------------------------------------------------------------------------------------
# Ruling 2/5: musculo.compute_ventana's own new state word.
# ---------------------------------------------------------------------------------------------

ANCHOR = date(2027, 6, 20)
WINDOW_START = ANCHOR - timedelta(29)


def _mkconn(case: unittest.TestCase):
    conn = open_conn(case, Path(tempfile.mkdtemp(dir=TMP)) / "pulido_musculo.db")
    db.init(conn)
    return conn


def _actividad(conn, person_id, source_id, day, category, n):
    """One activity on `day` with `n` active sets, all of `category`."""
    conn.execute(
        "INSERT INTO activity (person_id, source_id, day, start_local, type, name, source) "
        "VALUES (?, ?, ?, ?, 'strength_training', NULL, 'garmin')",
        (person_id, source_id, day, f"{day}T07:00:00"))
    conn.commit()
    db.save_exercise_sets(conn, person_id, "garmin", source_id, [garmin_adapter.ExerciseSet(
        set_type="active", category=category, exercise="press", reps=8.0, weight_value=50.0,
        weight_unit="kg", duration_s=30.0, start_local=f"{day}T07:00:00")] * n)
    conn.commit()


class VentanaHistorialCortoTest(unittest.TestCase):
    """Ruling 2/5's four cases, hand-picked demo data, invented. BODY-GIRO-VENTANAS-COLOR-1
    (musculo-ventana-v3) widened the fallback base from a 12-week span strictly before the window
    to a chronic span that ENDS at the anchor and INCLUDES the window -- test_i and test_ii below
    are updated for that (named in the ledger entry): with 30 days of sets inside the 90-day
    chronic span, 'pecho' now clears min_semanas_base and is judged against that base instead of
    reading 'historial_corto'; 'hombros', untouched all along, is 'subentrenado' now (ruling 1's
    own "no sets in the window while the person trains something" case), never 'sin_datos'."""

    def test_i_sets_only_in_the_window_still_clears_the_chronic_base(self):
        """30 days of 'pecho' sets, all inside the window, nothing older -- the 90-day chronic base
        (musculo.VENTANA['span_cronico'][30]) INCLUDES those same 30 days, so base_semanal is set
        from them: 60 total sets / (90/7) = 4.667, and the window's own average (14.0) is well over
        MODELO['ratio_sobrecarga'] (1.5) times that -- 'sobrecargado', never 'historial_corto'."""
        conn = _mkconn(self)
        for i in range(30):
            _actividad(conn, 1, f"w{i}", (WINDOW_START + timedelta(i)).isoformat(), "pecho", 2)
        e = musculo.compute_ventana(conn, ANCHOR.isoformat(), 1, 30)["pecho"]
        self.assertGreater(e.series_7d, 0)
        self.assertIsNotNone(e.base_semanal)
        self.assertEqual(e.estado, "sobrecargado")

    def test_ii_no_sets_at_all_in_window_is_subentrenado_not_sin_datos(self):
        """Another muscle ("pecho") has window data, so the global `hay_datos` flag is true --
        ruling 1's own rule: a region with NO sets in the window, while the person trains
        something in the chronic span, is 'subentrenado', the same word compute() already gives a
        region with zero sets in its own 7-day acute total."""
        conn = _mkconn(self)
        for i in range(30):
            _actividad(conn, 1, f"w{i}", (WINDOW_START + timedelta(i)).isoformat(), "pecho", 2)
        e = musculo.compute_ventana(conn, ANCHOR.isoformat(), 1, 30)["hombros"]
        self.assertEqual(e.series_7d, 0)
        self.assertEqual(e.estado, "subentrenado")

    def test_iii_enough_prior_weeks_is_unchanged_from_main(self):
        """With MODELO['min_semanas_base'] or more prior weeks of data, base_semanal is set and
        the estado is judged exactly as main always judged it -- never 'historial_corto'."""
        conn = _mkconn(self)
        for i in range(10):
            _actividad(conn, 1, f"w{i}", (WINDOW_START + timedelta(i)).isoformat(), "brazo", 2)
        hist_start = WINDOW_START - timedelta(1 + 12 * 7 - 1)
        _actividad(conn, 1, "h1", hist_start.isoformat(), "brazo", 4)
        _actividad(conn, 1, "h2", (hist_start + timedelta(14)).isoformat(), "brazo", 4)
        e = musculo.compute_ventana(conn, ANCHOR.isoformat(), 1, 30)["biceps"]
        self.assertIsNotNone(e.base_semanal)
        self.assertIn(e.estado, ("en_rango", "subentrenado", "sobrecargado"))

    def test_iv_7day_version_is_byte_identical_to_main_for_the_same_data(self):
        conn = _mkconn(self)
        for i in range(30):
            _actividad(conn, 1, f"w{i}", (WINDOW_START + timedelta(i)).isoformat(), "pecho", 2)
        self.assertEqual(musculo.compute_ventana(conn, ANCHOR.isoformat(), 1, 7),
                          musculo.compute(conn, ANCHOR.isoformat(), 1))


class PeriodoVentanaHistorialCortoRenderTest(unittest.TestCase):
    """Ruling 5's rendered-page case, updated for musculo-ventana-v3 (BODY-GIRO-VENTANAS-COLOR-1):
    30 days of 'pecho' sets, all inside the window, now clear the WIDER 90-day chronic base (it
    includes the window itself) -- 'pecho' reads 'sobrecargado', never 'historial_corto' or
    'sin_datos', the same number VentanaHistorialCortoTest.test_i works out by hand."""

    def setUp(self):
        orig = config.DB_PATH
        self.addCleanup(lambda: setattr(config, "DB_PATH", orig))
        self.addCleanup(web.app.dependency_overrides.clear)
        config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "pulido_render.db"
        self.conn = db.connect()
        self.addCleanup(self.conn.close)
        db.ensure_ready(self.conn)

    def _mk_person(self) -> int:
        cur = self.conn.execute(
            "INSERT INTO person (display_name, timezone, language) VALUES (?, 'America/Bogota', 'en')",
            ("P",))
        self.conn.commit()
        return cur.lastrowid

    def test_30_day_map_shows_sobrecargado_not_historial_corto(self):
        pid = self._mk_person()
        hoy = fechas.hoy_local(db.person(self.conn, pid))
        db.set_metric(self.conn, hoy.isoformat(), "resting_hr", 55.0, "garmin", pid)
        self.conn.commit()
        for i in range(30):
            dia = (hoy - timedelta(29 - i)).isoformat()
            self.conn.execute(
                "INSERT INTO activity (person_id, source_id, day, start_local, type, name, source) "
                "VALUES (?, ?, ?, ?, 'strength_training', NULL, 'garmin')",
                (pid, f"w{i}", dia, f"{dia}T07:00:00"))
            self.conn.commit()
            db.save_exercise_sets(self.conn, pid, "garmin", f"w{i}", [garmin_adapter.ExerciseSet(
                set_type="active", category="pecho", exercise="press", reps=8.0, weight_value=50.0,
                weight_unit="kg", duration_s=30.0, start_local=f"{dia}T07:00:00")])
            self.conn.commit()
        web.app.dependency_overrides[identity.current_person_id] = (lambda pid=pid: pid)
        r = client.get("/")
        self.assertEqual(r.status_code, 200)
        ventana_30 = _bloque_json(r.text, "cuerpo3d-ventana-30")
        self.assertEqual(ventana_30["pecho"], "sobrecargado")
        estados_texto = _bloque_json(r.text, "cuerpo3d-estados-texto")
        self.assertIn("historial_corto", estados_texto)
        self.assertEqual(estados_texto["historial_corto"], "Not enough history to compare yet")


if __name__ == "__main__":
    unittest.main()
