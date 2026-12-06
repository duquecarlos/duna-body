"""BODY-GIRO-VENTANAS-COLOR-1: musculo.compute_ventana's musculo-ventana-v3 fallback base -- a
CHRONIC span that ENDS at the anchor day and INCLUDES the window (musculo.VENTANA['span_cronico']),
instead of v2's span strictly before the window. Carlos's own words, relayed 1 Dec after a full pass
over Body: "right now in 30 days, 90 days, there's no colors in the muscles, so we have to fix
that" -- the longer the window, the MORE grey it showed, because the fallback base starved for
history exactly as the window grew. Invented demo data only; no network.

BODY-GIRO-VENTANAS-COLOR-2: the desk, judging that slice live on Carlos's own data, where 30 and
90 read the same -- "Please confirm with one test that the two windows can differ (a muscle
trained only 31-90 days ago reads differently), so we know the 90 isn't silently reusing the 30."
DosVentanasDifierenTest (unit) and DosVentanasDifierenEnPaginaTest (page) are that confirmation --
both green on this branch with NO code change, which is itself the answer: musculo-ventana-v3
already builds each window (`ventana_start`, `span_start`) from its OWN `dias`, so the 90-day
figure was never reusing the 30-day one.
"""
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

from fastapi.testclient import TestClient

from tests._db import open_conn

from body import anatomia, config, db, demo, garmin_adapter, giro, goals, identity, musculo, web

MUSCLE_CLAVES = frozenset(r["clave"] for r in anatomia.REGIONES if r["tipo"] == "musculo")

# An arbitrary anchor, far from any real calendar concern -- only the deltas below matter.
ANCHOR = date(2027, 9, 12)


def _mkconn(case: unittest.TestCase) -> "db.sqlite3.Connection":
    conn = open_conn(case, Path(tempfile.mkdtemp(dir=TMP)) / "t.db")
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


class OchoSemanasSinHistorialTest(unittest.TestCase):
    """Ruling 4's first case: 8 weeks (56 days) of 'pecho' sets ending at ANCHOR, nothing older --
    the exact shape of "a newer account" v2 starved grey. Every window colours it, including the
    30/90-day ones v2 left grey."""

    def setUp(self):
        self.conn = _mkconn(self)
        d = ANCHOR - timedelta(55)
        while d <= ANCHOR:
            _actividad(self.conn, 1, f"s{d.isoformat()}", d.isoformat(), "pecho", 1)
            d += timedelta(1)

    def test_every_window_colours_the_trained_region(self):
        e7 = musculo.compute(self.conn, ANCHOR.isoformat(), 1)["pecho"]
        self.assertNotIn(e7.estado, ("sin_datos", "historial_corto"))
        for dias in (30, 90):
            e = musculo.compute_ventana(self.conn, ANCHOR.isoformat(), 1, dias)["pecho"]
            self.assertNotIn(e.estado, ("sin_datos", "historial_corto"), dias)

    def test_30_and_90_never_both_read_sin_datos_for_every_region(self):
        for dias in (30, 90):
            estados = musculo.compute_ventana(self.conn, ANCHOR.isoformat(), 1, dias)
            self.assertFalse(all(e.estado == "sin_datos" for e in estados.values()), dias)


class RegionSinEntrenarTest(unittest.TestCase):
    """Ruling 4's second case: a region with no sets at all, while the person trains another, is
    'subentrenado' at 30/90 -- the same word compute() already gives it at 7 days (series_7d == 0
    while hay_datos is true), never 'sin_datos'."""

    def setUp(self):
        self.conn = _mkconn(self)
        d = ANCHOR - timedelta(55)
        while d <= ANCHOR:
            _actividad(self.conn, 1, f"s{d.isoformat()}", d.isoformat(), "pecho", 1)
            d += timedelta(1)

    def test_untrained_region_is_subentrenado_at_30_and_90(self):
        for dias in (30, 90):
            e = musculo.compute_ventana(self.conn, ANCHOR.isoformat(), 1, dias)["hombros"]
            self.assertEqual(e.series_7d, 0)
            self.assertEqual(e.estado, "subentrenado", dias)


class SinSeriesEnAbsolutoTest(unittest.TestCase):
    """Ruling 4's third case: a person with no strength sets anywhere is 'sin_datos' for every
    region, at every window -- the one case `hay_datos` is actually false."""

    def test_no_sets_at_all_is_sin_datos_everywhere(self):
        conn = _mkconn(self)
        for dias in (30, 90):
            estados = musculo.compute_ventana(conn, ANCHOR.isoformat(), 1, dias)
            self.assertEqual(set(estados), MUSCLE_CLAVES)
            for clave, e in estados.items():
                self.assertEqual(e.estado, "sin_datos", clave)
                self.assertIsNone(e.base_semanal)


class BloqueMetaGanaAlHistorialTest(unittest.TestCase):
    """Ruling 4's fourth case: an active training-block target wins over the chronic-base
    fallback, even when the two disagree -- 30 days of 1 set/day 'pecho' reads 'sobrecargado'
    against its own chronic base (no goal), but 'subentrenado' against a 10.0 series/week target
    the SAME window average falls under (ratio_meta_corto 0.8 * 10 == 8.0 > 7.0)."""

    def setUp(self):
        self.conn = _mkconn(self)
        d = ANCHOR - timedelta(29)
        while d <= ANCHOR:
            _actividad(self.conn, 1, f"t{d.isoformat()}", d.isoformat(), "pecho", 1)
            d += timedelta(1)

    def test_without_a_goal_the_chronic_base_calls_it_sobrecargado(self):
        e = musculo.compute_ventana(self.conn, ANCHOR.isoformat(), 1, 30)["pecho"]
        self.assertIsNone(e.objetivo_series)
        self.assertEqual(e.base_tipo, "historial")
        self.assertEqual(e.estado, "sobrecargado")

    def test_with_a_goal_the_target_wins_and_disagrees(self):
        gid = goals.propose(self.conn, 1, "Bloque", (ANCHOR - timedelta(60)).isoformat(),
                             kind="milestone", deadline=(ANCHOR + timedelta(60)).isoformat())
        goals.activate(self.conn, gid)
        db.escribir_meta_musculo(self.conn, 1, gid, "pecho", 10.0)
        self.conn.commit()
        e = musculo.compute_ventana(self.conn, ANCHOR.isoformat(), 1, 30)["pecho"]
        self.assertIsNotNone(e.objetivo_series)
        self.assertEqual(e.base_tipo, "meta")
        self.assertEqual(e.estado, "subentrenado")


class Dias7IgualAComputeTest(unittest.TestCase):
    """Ruling 4's fifth case: dias == 7 still returns compute()'s own states, byte for byte --
    musculo-ventana-v3's wider fallback base never touches this branch at all."""

    def test_dias_7_equals_compute_byte_for_byte(self):
        conn = _mkconn(self)
        d = ANCHOR - timedelta(55)
        while d <= ANCHOR:
            _actividad(conn, 1, f"s{d.isoformat()}", d.isoformat(), "pecho", 1)
            d += timedelta(1)
        self.assertEqual(musculo.compute_ventana(conn, ANCHOR.isoformat(), 1, 7),
                          musculo.compute(conn, ANCHOR.isoformat(), 1))


class DemoSeedColorTest(unittest.TestCase):
    """Ruling 4's sixth case: the invented demo seed (the surface Carlos actually saw grey on) --
    at 30 and 90 days, at most the regions with no mapping in the demo's own invented history are
    ungrey -- measured on this exact pinned anchor/seed: zero of the 19 regions read 'sin_datos'
    or 'historial_corto' at either window."""

    HOY = date(2026, 1, 8)

    def test_demo_seed_colours_every_region_at_30_and_90(self):
        conn = _mkconn(self)
        demo._seed(conn, dias=demo.DIAS_DEFAULT, idioma="es", today=self.HOY)
        for dias in (30, 90):
            estados = musculo.compute_ventana(conn, self.HOY.isoformat(), 1, dias)
            grises = sum(1 for e in estados.values() if e.estado in ("sin_datos", "historial_corto"))
            self.assertEqual(grises, 0, f"dias={dias}: {[c for c, e in estados.items() if e.estado in ('sin_datos', 'historial_corto')]}")


class DosVentanasDifierenTest(unittest.TestCase):
    """BODY-GIRO-VENTANAS-COLOR-2: 'pecho' trains every day of the 180-day span (keeps hay_datos
    true and gives the chronic-base fallback something to compare against); 'hombros' trains only
    on the days 31-90 before ANCHOR (d-90 through d-31), never inside the last 30 days. Measured on
    this exact setup (.venv/Scripts/python.exe -m unittest
    tests.test_giro_ventanas_color.DosVentanasDifierenTest -v): at 30 days 'hombros' has zero sets
    in the window (series_7d/promedio == 0.0) while 'pecho' does, so 'hombros' reads
    'subentrenado'; at 90 days 'hombros' DOES have sets in the window (its 59-89 day's reach into
    the 90-day window, promedio == 4.588...) and reads 'sobrecargado' against its own chronic-span
    base (2.333...) -- a different state from the 30-day one, proving the 90-day window is not
    silently reusing the 30-day one."""

    def setUp(self):
        self.conn = _mkconn(self)
        d = ANCHOR - timedelta(179)
        while d <= ANCHOR:
            _actividad(self.conn, 1, f"a{d.isoformat()}", d.isoformat(), "pecho", 1)
            d += timedelta(1)
        d = ANCHOR - timedelta(90)
        fin = ANCHOR - timedelta(31)
        while d <= fin:
            _actividad(self.conn, 1, f"b{d.isoformat()}", d.isoformat(), "hombro", 1)
            d += timedelta(1)

    def test_30_and_90_day_windows_differ_for_a_region_trained_only_31_to_90_days_ago(self):
        e30 = musculo.compute_ventana(self.conn, ANCHOR.isoformat(), 1, 30)["hombros"]
        e90 = musculo.compute_ventana(self.conn, ANCHOR.isoformat(), 1, 90)["hombros"]
        self.assertEqual(e30.series_7d, 0.0)
        self.assertEqual(e30.estado, "subentrenado")
        self.assertGreater(e90.series_7d, 0.0)
        self.assertEqual(e90.estado, "sobrecargado")
        self.assertNotEqual(e30.estado, e90.estado)


def _reset_app_db(tc: unittest.TestCase):
    orig = config.DB_PATH
    tc.addCleanup(lambda: setattr(config, "DB_PATH", orig))
    tc.addCleanup(web.app.dependency_overrides.clear)
    config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "t.db"
    conn = db.connect()
    tc.addCleanup(conn.close)
    db.ensure_ready(conn)
    return conn


def _bloque_json(html: str, clase: str):
    import json
    import re
    m = re.search(rf'<script type="application/json" class="{clase}">(.*?)</script>', html, re.S)
    return json.loads(m.group(1)) if m else None


class DosVentanasDifierenEnPaginaTest(unittest.TestCase):
    """BODY-GIRO-VENTANAS-COLOR-2: the same case, through Hoy -- the test client reads
    `cuerpo3d-ventana-30` and `cuerpo3d-ventana-90` the way tests/test_avatar3d.py's own
    PeriodoControlTest already does. Measured: the 90-day blob's `hombros` entry
    ('sobrecargado') is not the 30-day one ('subentrenado')."""

    def setUp(self):
        self.conn = _reset_app_db(self)
        self.client = TestClient(web.app, follow_redirects=False)
        from body import fechas
        cur = self.conn.execute(
            "INSERT INTO person (display_name, timezone, language) VALUES (?, 'America/Bogota', 'es')",
            ("P",))
        self.conn.commit()
        self.pid = cur.lastrowid
        self.today_local = fechas.hoy_local(db.person(self.conn, self.pid))
        db.set_metric(self.conn, self.today_local.isoformat(), "resting_hr", 55.0, "garmin", self.pid)
        self.conn.commit()
        d = self.today_local - timedelta(179)
        while d <= self.today_local:
            _actividad(self.conn, self.pid, f"a{d.isoformat()}", d.isoformat(), "pecho", 1)
            d += timedelta(1)
        d = self.today_local - timedelta(90)
        fin = self.today_local - timedelta(31)
        while d <= fin:
            _actividad(self.conn, self.pid, f"b{d.isoformat()}", d.isoformat(), "hombro", 1)
            d += timedelta(1)
        web.app.dependency_overrides[identity.current_person_id] = (lambda pid=self.pid: pid)

    def test_hoy_ventana_30_and_90_blobs_carry_different_states_for_hombros(self):
        r = self.client.get("/")
        self.assertEqual(r.status_code, 200)
        ventana_30 = _bloque_json(r.text, "cuerpo3d-ventana-30")
        ventana_90 = _bloque_json(r.text, "cuerpo3d-ventana-90")
        self.assertIsNotNone(ventana_30)
        self.assertIsNotNone(ventana_90)
        self.assertNotEqual(ventana_30["hombros"], ventana_90["hombros"])
        self.assertEqual(ventana_30, giro.construir_estados(
            {c: e.estado for c, e in
             musculo.compute_ventana(self.conn, self.today_local.isoformat(), self.pid, 30).items()}))
        self.assertEqual(ventana_90, giro.construir_estados(
            {c: e.estado for c, e in
             musculo.compute_ventana(self.conn, self.today_local.isoformat(), self.pid, 90).items()}))


if __name__ == "__main__":
    unittest.main()
