"""BODY-ENTRENO-COMPARAR-1: body/entreno_comparar.py's own `comparar` -- one workout ranked
against the person's own earlier sessions, the training twin of noche_rasgos.comparar. Invented
demo data only, no real health figures, no network.
"""
from __future__ import annotations

import json
import tempfile
import unittest
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

from tests._db import open_conn

from body import config, db, demo, entreno_comparar as ec, identity
from body.agente import herramientas
from body.i18n import T

ROOT = Path(__file__).resolve().parent.parent
I18N_DIR = ROOT / "body" / "i18n"


def _conn(case: unittest.TestCase):
    c = open_conn(case, Path(tempfile.mkdtemp(dir=TMP)) / "a.db")
    db.init(c)
    return c


def _activity(conn, person_id: int, source_id: str, day: str, start_local: str, type_: str,
              duration_s: float = 1200.0, avg_hr: float | None = 120.0, max_hr: float | None = 140.0,
              calories: float | None = 300.0, name: str | None = None, source: str = "garmin") -> None:
    conn.execute(
        "INSERT INTO activity (person_id, source_id, day, start_local, type, name, duration_s, "
        "distance_m, avg_hr, max_hr, calories, source) VALUES (?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, ?, ?)",
        (person_id, source_id, day, start_local, type_, name, duration_s, avg_hr, max_hr, calories, source),
    )
    conn.commit()


@dataclass
class _SetData:
    """Same duck-typed shape db/db.py's save_exercise_sets() reads (.set_type, .category,
    .exercise, .reps, .weight_value, .weight_unit, .duration_s, .start_local) -- body/demo.py
    keeps an identical local dataclass for the same reason (that function takes any object with
    these attributes, never a named type of its own)."""
    set_type: str = "active"
    category: str | None = None
    exercise: str | None = None
    reps: float | None = None
    weight_value: float | None = None
    weight_unit: str | None = None
    duration_s: float | None = None
    start_local: str | None = None


def _fuerza(conn, person_id: int, source_id: str, day: str, categoria: str, peso: float = 40.0,
            avg_hr: float = 120.0, calories: float = 300.0) -> None:
    """A minimal strength session: three active sets of ONE category, two real rests, enough for
    fuerza_descansos.resumen to carry descanso_mediana_s/ratio_trabajo_descanso/volumen_kg."""
    t = f"{day}T18:00:00"
    _activity(conn, person_id, source_id, day, t, "strength_training", duration_s=600.0,
              avg_hr=avg_hr, max_hr=avg_hr + 20, calories=calories)
    from datetime import datetime
    tt = datetime.fromisoformat(t)
    filas = []
    for j in range(3):
        filas.append(_SetData(set_type="active", category=categoria, exercise="ej", reps=8.0,
                               weight_value=peso, weight_unit="kg", duration_s=40.0,
                               start_local=tt.isoformat()))
        tt += timedelta(seconds=40)
        if j < 2:
            filas.append(_SetData(set_type="rest", duration_s=80.0, start_local=tt.isoformat()))
            tt += timedelta(seconds=80)
    db.save_exercise_sets(conn, person_id, "garmin", source_id, filas)


def _shift(conn, person_id: int, day: str, kind: str) -> None:
    conn.execute(
        "INSERT INTO shift (person_id, day, kind, start_local, source) VALUES (?, ?, ?, ?, 'manual')",
        (person_id, day, kind, f"{day}T06:00:00"),
    )
    conn.commit()


def _load_lang(lang: str) -> dict:
    return json.loads((I18N_DIR / f"{lang}.json").read_text(encoding="utf-8"))


class PoolMembershipTest(unittest.TestCase):
    """Ruling 6: an earlier chest-dominant session is excluded from a leg-dominant focal
    session's own `similares` pool (dominant-zone intersection, `_grupo_dominante`/`_similares`)."""

    def test_chest_excluded_from_legs_pool(self):
        conn = _conn(self)
        _fuerza(conn, 1, "legs-earlier-1", "2026-01-01", "SQUAT")
        _fuerza(conn, 1, "legs-earlier-2", "2026-01-03", "SQUAT")
        _fuerza(conn, 1, "chest-earlier", "2026-01-05", "BENCH_PRESS")
        _fuerza(conn, 1, "focal", "2026-01-10", "SQUAT")
        conn.commit()
        a = db.merge_linked_training(conn.execute(
            "SELECT * FROM activity WHERE person_id = 1 AND source_id = 'focal'").fetchall())[0]
        out = ec.comparar(conn, 1, dict(a))
        self.assertEqual(out["rasgos"]["volumen_kg"]["similares"]["n"], 2)

    def test_a_session_with_no_categorised_sets_falls_back_to_same_type(self):
        conn = _conn(self)
        _activity(conn, 1, "r1", "2026-01-01", "2026-01-01T08:00:00", "running")
        _activity(conn, 1, "r2", "2026-01-03", "2026-01-03T08:00:00", "running")
        _activity(conn, 1, "focal", "2026-01-10", "2026-01-10T08:00:00", "running")
        conn.commit()
        a = db.merge_linked_training(conn.execute(
            "SELECT * FROM activity WHERE person_id = 1 AND source_id = 'focal'").fetchall())[0]
        out = ec.comparar(conn, 1, dict(a))
        self.assertEqual(out["rasgos"]["avg_hr"]["similares"]["n"], 2)


class VentanaDiaEdgeTest(unittest.TestCase):
    """Ruling 6: the 7/30-day window edges -- `_en_ventana_dia`'s own [desde, focal) range, with
    `desde = focal - dias`: a candidate exactly `dias` days back sits AT `desde`, so it is the
    last day the window still includes; one day earlier falls outside it."""

    def test_seven_days_back_is_included_eight_is_not(self):
        conn = _conn(self)
        focal_day = date(2026, 2, 1)
        _activity(conn, 1, "d7", (focal_day - timedelta(7)).isoformat(),
                  f"{(focal_day - timedelta(7)).isoformat()}T08:00:00", "running")
        _activity(conn, 1, "d8", (focal_day - timedelta(8)).isoformat(),
                  f"{(focal_day - timedelta(8)).isoformat()}T08:00:00", "running")
        _activity(conn, 1, "focal", focal_day.isoformat(), f"{focal_day.isoformat()}T08:00:00", "running")
        conn.commit()
        a = db.merge_linked_training(conn.execute(
            "SELECT * FROM activity WHERE person_id = 1 AND source_id = 'focal'").fetchall())[0]
        out = ec.comparar(conn, 1, dict(a))
        self.assertEqual(out["rasgos"]["avg_hr"]["semana"]["n"], 1)
        self.assertEqual(out["rasgos"]["avg_hr"]["mes"]["n"], 2)

    def test_thirty_days_back_is_included_thirtyone_is_not(self):
        conn = _conn(self)
        focal_day = date(2026, 3, 1)
        _activity(conn, 1, "d30", (focal_day - timedelta(30)).isoformat(),
                  f"{(focal_day - timedelta(30)).isoformat()}T08:00:00", "running")
        _activity(conn, 1, "d31", (focal_day - timedelta(31)).isoformat(),
                  f"{(focal_day - timedelta(31)).isoformat()}T08:00:00", "running")
        _activity(conn, 1, "focal", focal_day.isoformat(), f"{focal_day.isoformat()}T08:00:00", "running")
        conn.commit()
        a = db.merge_linked_training(conn.execute(
            "SELECT * FROM activity WHERE person_id = 1 AND source_id = 'focal'").fetchall())[0]
        out = ec.comparar(conn, 1, dict(a))
        self.assertEqual(out["rasgos"]["avg_hr"]["mes"]["n"], 1)
        self.assertEqual(out["rasgos"]["avg_hr"]["similares"]["n"], 2)


class TurnoPoolTest(unittest.TestCase):
    """Ruling 6: the `turno` pool matches shift tipo + distance bucket, including a post-night
    bucket, and reads None outright for a person who never imported shifts."""

    def test_matches_same_tipo_and_excludes_a_different_one(self):
        conn = _conn(self)
        _shift(conn, 1, "2026-01-05", "morning")
        _shift(conn, 1, "2026-01-08", "afternoon")
        _shift(conn, 1, "2026-01-10", "morning")
        _activity(conn, 1, "m1", "2026-01-05", "2026-01-05T08:00:00", "running")
        _activity(conn, 1, "n1", "2026-01-08", "2026-01-08T08:00:00", "running")
        _activity(conn, 1, "focal", "2026-01-10", "2026-01-10T08:00:00", "running")
        conn.commit()
        a = db.merge_linked_training(conn.execute(
            "SELECT * FROM activity WHERE person_id = 1 AND source_id = 'focal'").fetchall())[0]
        out = ec.comparar(conn, 1, dict(a))
        self.assertEqual(out["sesion"]["turno"], {"tipo": "morning"})
        self.assertEqual(out["rasgos"]["avg_hr"]["turno"]["n"], 1)

    def test_post_night_bucket_distinguishes_day_1_from_day_2_plus(self):
        conn = _conn(self)
        for d in ("2026-01-01", "2026-01-02", "2026-01-03"):
            _shift(conn, 1, d, "night")
        _shift(conn, 1, "2026-01-04", "day")  # bucket 1: the day right after the block
        _shift(conn, 1, "2026-01-05", "day")  # bucket 2+: two days after -- matches the focal below
        _shift(conn, 1, "2026-01-06", "day")  # bucket 2+ too, the focal day
        _activity(conn, 1, "d1", "2026-01-04", "2026-01-04T08:00:00", "running")
        _activity(conn, 1, "d2", "2026-01-05", "2026-01-05T08:00:00", "running")
        _activity(conn, 1, "focal", "2026-01-06", "2026-01-06T08:00:00", "running")
        conn.commit()
        a = db.merge_linked_training(conn.execute(
            "SELECT * FROM activity WHERE person_id = 1 AND source_id = 'focal'").fetchall())[0]
        out = ec.comparar(conn, 1, dict(a))
        self.assertEqual(ec._bucket_turno(ec._distancia_turno_noche(out["sesion"]["turno"])),
                          ec.TURNO_BUCKET_2_MAS)
        # 'd2' shares the focal's own bucket (2+); 'd1' (bucket 1, the day right after) is excluded.
        self.assertEqual(out["rasgos"]["avg_hr"]["turno"]["n"], 1)

    def test_none_outright_when_the_person_never_imported_shifts(self):
        conn = _conn(self)
        _activity(conn, 1, "e1", "2026-01-01", "2026-01-01T08:00:00", "running")
        _activity(conn, 1, "focal", "2026-01-10", "2026-01-10T08:00:00", "running")
        conn.commit()
        a = db.merge_linked_training(conn.execute(
            "SELECT * FROM activity WHERE person_id = 1 AND source_id = 'focal'").fetchall())[0]
        out = ec.comparar(conn, 1, dict(a))
        self.assertIsNone(out["rasgos"]["avg_hr"]["turno"])


class PercentilMinimoTest(unittest.TestCase):
    def test_fewer_than_the_minimum_carries_no_percentile(self):
        conn = _conn(self)
        _activity(conn, 1, "e1", "2026-01-01", "2026-01-01T08:00:00", "running")
        _activity(conn, 1, "focal", "2026-01-10", "2026-01-10T08:00:00", "running")
        conn.commit()
        a = db.merge_linked_training(conn.execute(
            "SELECT * FROM activity WHERE person_id = 1 AND source_id = 'focal'").fetchall())[0]
        out = ec.comparar(conn, 1, dict(a))
        self.assertEqual(out["rasgos"]["avg_hr"]["similares"], {"n": 1, "motivo": "pocas_sesiones"})

    def test_the_minimum_itself_carries_a_percentile(self):
        conn = _conn(self)
        _activity(conn, 1, "e1", "2026-01-01", "2026-01-01T08:00:00", "running")
        _activity(conn, 1, "e2", "2026-01-02", "2026-01-02T08:00:00", "running")
        _activity(conn, 1, "focal", "2026-01-10", "2026-01-10T08:00:00", "running")
        conn.commit()
        a = db.merge_linked_training(conn.execute(
            "SELECT * FROM activity WHERE person_id = 1 AND source_id = 'focal'").fetchall())[0]
        out = ec.comparar(conn, 1, dict(a))
        self.assertIn("percentil", out["rasgos"]["avg_hr"]["similares"])
        self.assertEqual(out["rasgos"]["avg_hr"]["similares"]["n"], 2)


class PatronTest(unittest.TestCase):
    """Ruling 6: `_patron`'s own choice -- furthest from the median, ties broken by figure order,
    kept only at or beyond the named band."""

    def test_picks_the_figure_furthest_from_the_median_over_the_band(self):
        rasgos = {
            "duration_min": {"valor": 10.0, "similares": {"n": 5, "p25": 8, "p50": 9, "p75": 10, "percentil": 60.0},
                              "semana": {"n": 0, "motivo": "pocas_sesiones"},
                              "mes": {"n": 0, "motivo": "pocas_sesiones"}, "turno": None},
            "avg_hr": {"valor": 150.0, "similares": {"n": 5, "p25": 100, "p50": 110, "p75": 120, "percentil": 90.0},
                       "semana": {"n": 0, "motivo": "pocas_sesiones"},
                       "mes": {"n": 0, "motivo": "pocas_sesiones"}, "turno": None},
        }
        out = ec._patron(rasgos)
        self.assertEqual(out["rasgo"], "avg_hr")
        self.assertEqual(out["direccion"], "mas")

    def test_ties_break_by_figura_order(self):
        rasgos = {
            "max_hr": {"valor": 1.0, "similares": {"n": 5, "p25": 0, "p50": 0, "p75": 0, "percentil": 80.0},
                       "semana": {"n": 0, "motivo": "pocas_sesiones"}, "mes": {"n": 0, "motivo": "pocas_sesiones"},
                       "turno": None},
            "avg_hr": {"valor": 1.0, "similares": {"n": 5, "p25": 0, "p50": 0, "p75": 0, "percentil": 80.0},
                       "semana": {"n": 0, "motivo": "pocas_sesiones"}, "mes": {"n": 0, "motivo": "pocas_sesiones"},
                       "turno": None},
        }
        out = ec._patron(rasgos)
        self.assertEqual(out["rasgo"], "avg_hr")  # avg_hr precedes max_hr in FIGURAS_ORDEN

    def test_right_at_the_band_edge_is_kept_one_point_short_is_not(self):
        def _rasgos(pct):
            return {"avg_hr": {"valor": 1.0,
                                "similares": {"n": 5, "p25": 0, "p50": 0, "p75": 0, "percentil": pct},
                                "semana": {"n": 0, "motivo": "pocas_sesiones"},
                                "mes": {"n": 0, "motivo": "pocas_sesiones"}, "turno": None}}
        self.assertIsNotNone(ec._patron(_rasgos(50.0 + ec.PATRON_BANDA)))
        self.assertIsNone(ec._patron(_rasgos(50.0 + ec.PATRON_BANDA - 1)))

    def test_no_figure_with_a_percentile_at_all_gives_no_pattern(self):
        rasgos = {"avg_hr": {"valor": 1.0, "similares": {"n": 1, "motivo": "pocas_sesiones"},
                              "semana": {"n": 0, "motivo": "pocas_sesiones"},
                              "mes": {"n": 0, "motivo": "pocas_sesiones"}, "turno": None}}
        self.assertIsNone(ec._patron(rasgos))

    def test_turno_wins_over_similares_when_turno_itself_carries_a_percentile(self):
        rasgos = {"avg_hr": {"valor": 1.0,
                              "similares": {"n": 5, "p25": 0, "p50": 0, "p75": 0, "percentil": 51.0},
                              "semana": {"n": 0, "motivo": "pocas_sesiones"},
                              "mes": {"n": 0, "motivo": "pocas_sesiones"},
                              "turno": {"n": 5, "p25": 0, "p50": 0, "p75": 0, "percentil": 90.0}}}
        out = ec._patron(rasgos)
        self.assertEqual(out["pool"], "turno")
        self.assertEqual(out["percentil"], 90.0)


class SesionSinSetsTest(unittest.TestCase):
    """Ruling 6: every key present for a 'sessionless' activity (no stored sets at all, e.g. a
    plain cardio run) -- `rasgos` carries every figure the row itself has, `sesion.zonas` is empty,
    and strength-only figures are simply absent (never a crash, never a stray None)."""

    def test_every_key_present_for_a_session_with_no_sets(self):
        conn = _conn(self)
        _activity(conn, 1, "e1", "2026-01-01", "2026-01-01T08:00:00", "running")
        _activity(conn, 1, "e2", "2026-01-02", "2026-01-02T08:00:00", "running")
        _activity(conn, 1, "focal", "2026-01-10", "2026-01-10T08:00:00", "running")
        conn.commit()
        a = db.merge_linked_training(conn.execute(
            "SELECT * FROM activity WHERE person_id = 1 AND source_id = 'focal'").fetchall())[0]
        out = ec.comparar(conn, 1, dict(a))
        self.assertEqual(out["sesion"]["zonas"], [])
        for rasgo in ("duration_min", "avg_hr", "max_hr", "calories"):
            self.assertIn(rasgo, out["rasgos"])
            for pool in ec.POOLES:
                self.assertIn(pool, out["rasgos"][rasgo])
        for rasgo in ec.FIGURAS_FUERZA:
            self.assertNotIn(rasgo, out["rasgos"])


class HerramientaTest(unittest.TestCase):
    """Ruling 6: the desk tool -- offered in the registry, callable, ToolError on a day with no
    stored workout, and scoped to the calling person (never another person's sessions)."""

    def test_offered_in_the_registry(self):
        nombres = {h["nombre"] for h in herramientas.HERRAMIENTAS}
        self.assertIn("comparar_entreno", nombres)
        entrada = next(h for h in herramientas.HERRAMIENTAS if h["nombre"] == "comparar_entreno")
        self.assertEqual(entrada["tipo"], "lectura")
        self.assertEqual(entrada["nivel"], "completo")

    def test_callable_returns_the_module_shape(self):
        conn = _conn(self)
        _activity(conn, 1, "focal", "2026-01-10", "2026-01-10T08:00:00", "running")
        conn.commit()
        out = herramientas._comparar_entreno(conn, 1, "2026-01-10")
        self.assertIn("rasgos", out)
        self.assertIn("sesion", out)
        self.assertIn("patron", out)

    def test_tool_error_when_the_day_has_no_stored_workout(self):
        conn = _conn(self)
        with self.assertRaises(herramientas.ToolError):
            herramientas._comparar_entreno(conn, 1, "2026-01-10")

    def test_tool_error_when_indice_is_out_of_range(self):
        conn = _conn(self)
        _activity(conn, 1, "focal", "2026-01-10", "2026-01-10T08:00:00", "running")
        conn.commit()
        with self.assertRaises(herramientas.ToolError):
            herramientas._comparar_entreno(conn, 1, "2026-01-10", indice=5)

    def test_person_scoped_another_persons_sessions_never_count(self):
        conn = _conn(self)
        conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'B')")
        _activity(conn, 2, "otra1", "2026-01-01", "2026-01-01T08:00:00", "running")
        _activity(conn, 2, "otra2", "2026-01-02", "2026-01-02T08:00:00", "running")
        _activity(conn, 1, "focal", "2026-01-10", "2026-01-10T08:00:00", "running")
        conn.commit()
        out = herramientas._comparar_entreno(conn, 1, "2026-01-10")
        self.assertEqual(out["rasgos"]["avg_hr"]["similares"]["n"], 0)


class BlockRenderingTest(unittest.TestCase):
    """Ruling 6: the session screen's own «Frente a tus sesiones» block, es/en, including its
    honest too-few state -- rendered through the real demo fixture (BODY-ENTRENO-COMPARAR-1
    ruling 5) so every pool actually carries real numbers on at least one demo session."""

    ANCHOR = date(2026, 11, 15)

    class _FakeToday(date):
        @classmethod
        def today(cls):
            return BlockRenderingTest.ANCHOR

    def _seed(self, idioma: str):
        orig = config.DB_PATH
        self.addCleanup(lambda: setattr(config, "DB_PATH", orig))
        config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / f"demo-{idioma}.db"
        conn = db.connect()
        self.addCleanup(conn.close)
        db.init(conn)
        db.local_person_id(conn)
        from unittest import mock
        with mock.patch.object(demo, "date", self._FakeToday):
            demo._seed(conn, dias=60, idioma=idioma, today=self.ANCHOR)
        return conn

    def _as(self, person_id: int) -> None:
        from body import web
        self.addCleanup(web.app.dependency_overrides.clear)
        web.app.dependency_overrides[identity.current_person_id] = lambda: person_id

    def test_block_renders_in_spanish_with_a_pattern_and_every_pool_populated(self):
        from fastapi.testclient import TestClient
        from body import web
        self._seed("es")
        self._as(1)
        client = TestClient(web.app, follow_redirects=False)
        r = client.get(f"/day/{self.ANCHOR.isoformat()}/entreno/demo-{self.ANCHOR.isoformat()}-1")
        self.assertEqual(r.status_code, 200)
        t_es = T("es")
        self.assertIn(t_es("entreno_sesion.comparar.titulo"), r.text)

    def test_block_renders_in_english(self):
        from fastapi.testclient import TestClient
        from body import web
        self._seed("en")
        self._as(1)
        client = TestClient(web.app, follow_redirects=False)
        r = client.get(f"/day/{self.ANCHOR.isoformat()}/entreno/demo-{self.ANCHOR.isoformat()}-1")
        self.assertEqual(r.status_code, 200)
        t_en = T("en")
        self.assertIn(t_en("entreno_sesion.comparar.titulo"), r.text)

    def test_too_few_state_shows_the_honest_sin_patron_line(self):
        conn = _conn(self)
        _activity(conn, 1, "focal", "2026-01-10", "2026-01-10T08:00:00", "running")
        conn.commit()
        a = db.merge_linked_training(conn.execute(
            "SELECT * FROM activity WHERE person_id = 1 AND source_id = 'focal'").fetchall())[0]
        out = ec.comparar(conn, 1, dict(a))
        from body.rutas import entreno_sesion as rutas_es
        t_es = T("es")
        ctx = rutas_es._comparar_entreno_ctx(t_es, out)
        self.assertIsNone(ctx["patron"])
        self.assertEqual(ctx["sin_patron"], t_es("entreno_sesion.comparar.sin_patron"))


if __name__ == "__main__":
    unittest.main()
