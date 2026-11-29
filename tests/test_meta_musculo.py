"""BODY-ENTRENO-BLOQUE-MUSCULO-1: the training block's own weekly target per muscle region --
horizonte_meta_musculo (ruling 1), musculo-v2's target-aware state (ruling 2), the week view
(ruling 3), the proposal tool `proponer_meta_musculo` (ruling 4) and the plan screen's own card
(ruling 5). Invented demo data only, two persons, never a real figure.
"""
import sqlite3
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

from fastapi.testclient import TestClient

from body import anatomia, config, db, fechas, garmin_adapter, goals, horizonte, musculo, web
from body.agente import conversacion as agente_conversacion
from body.agente import herramientas, propuestas
from body.rutas import comun

client = TestClient(web.app, follow_redirects=False)

# An arbitrary Monday-anchored week, far from any real calendar concern -- only the deltas below
# matter.
HOY = date(2027, 4, 8)  # a Thursday
MONDAY = fechas.lunes_de(HOY)


def _mkconn(case: unittest.TestCase) -> "db.sqlite3.Connection":
    conn = db.connect(Path(tempfile.mkdtemp(dir=TMP)) / "t.db")
    case.addCleanup(conn.close)
    db.init(conn)
    return conn


def _horizonte(conn, person_id: int = 1, *, start_day: str = "2027-01-01",
               deadline: str = "2027-12-31") -> int:
    gid = goals.propose(conn, person_id, "Bloque de prueba", start_day, kind="milestone", deadline=deadline)
    goals.activate(conn, gid)
    conn.commit()
    return gid


def _insert_activity(conn, person_id, source_id, day, start_local=None):
    conn.execute(
        "INSERT INTO activity (person_id, source_id, day, start_local, type, name, source) "
        "VALUES (?, ?, ?, ?, 'strength_training', NULL, 'garmin')",
        (person_id, source_id, day, start_local or f"{day}T07:00:00"))


def _set(category):
    return garmin_adapter.ExerciseSet(
        set_type="active", category=category, exercise="ejercicio", reps=8.0,
        weight_value=50.0, weight_unit="kg", duration_s=30.0, start_local="2027-01-01T07:00:00")


def _series(conn, person_id, source_id, day, categoria, n):
    """`n` effective sets of `categoria` (CATEGORIA_ENUM, never a REGIONES clave) on `day`."""
    _insert_activity(conn, person_id, source_id, day)
    conn.commit()
    db.save_exercise_sets(conn, person_id, "garmin", source_id, [_set(categoria) for _ in range(n)])
    conn.commit()


class TablaTest(unittest.TestCase):
    """Ruling 1/6: the table's own CHECK and partial unique index."""

    def test_series_semana_check_refuses_non_positive(self):
        conn = _mkconn(self)
        gid = _horizonte(conn)
        with self.assertRaises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO horizonte_meta_musculo (horizonte_goal_id, person_id, region, fase_id, "
                "series_semana, vigente, creado_en) VALUES (?, 1, 'pecho', NULL, 0, 1, '2027-01-01T00:00:00')",
                (gid,))

    def test_partial_unique_index_refuses_two_vigente_rows_same_key(self):
        conn = _mkconn(self)
        gid = _horizonte(conn)
        conn.execute(
            "INSERT INTO horizonte_meta_musculo (horizonte_goal_id, person_id, region, fase_id, "
            "series_semana, vigente, creado_en) VALUES (?, 1, 'pecho', NULL, 10, 1, '2027-01-01T00:00:00')",
            (gid,))
        conn.commit()
        with self.assertRaises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO horizonte_meta_musculo (horizonte_goal_id, person_id, region, fase_id, "
                "series_semana, vigente, creado_en) VALUES (?, 1, 'pecho', NULL, 12, 1, '2027-01-02T00:00:00')",
                (gid,))

    def test_escribir_meta_musculo_refuses_non_positive_in_python(self):
        conn = _mkconn(self)
        gid = _horizonte(conn)
        with self.assertRaises(ValueError):
            db.escribir_meta_musculo(conn, 1, gid, "pecho", 0)


class ValidarRegionTest(unittest.TestCase):
    """Ruling 1/6: region validation refuses an organ and an unknown key, reading anatomia.REGIONES
    directly rather than a copied list."""

    def test_every_muscle_region_is_accepted(self):
        for r in anatomia.REGIONES:
            if r["tipo"] == "musculo":
                horizonte.validar_region_musculo(r["clave"])  # must not raise

    def test_an_organ_is_refused(self):
        with self.assertRaises(ValueError):
            horizonte.validar_region_musculo("corazon")
        with self.assertRaises(ValueError):
            horizonte.validar_region_musculo("cerebro")

    def test_an_unknown_key_is_refused(self):
        with self.assertRaises(ValueError):
            horizonte.validar_region_musculo("nope")
        # "espalda" is a training-exercise CATEGORIA (anatomia.CATEGORIA_ENUM), never a REGIONES
        # clave -- the two vocabularies are distinct, and this validator speaks only the second.
        with self.assertRaises(ValueError):
            horizonte.validar_region_musculo("espalda")


class SupersedeTest(unittest.TestCase):
    """Ruling 1/6: a change supersedes -- vigente = 0 on the old row, a new row -- keeping exactly
    one vigente row for the same key."""

    def test_a_second_write_supersedes_the_first(self):
        conn = _mkconn(self)
        gid = _horizonte(conn)
        r1 = db.escribir_meta_musculo(conn, 1, gid, "pecho", 10.0)
        self.assertIsNone(r1["reemplaza_id"])
        r2 = db.escribir_meta_musculo(conn, 1, gid, "pecho", 12.0)
        self.assertEqual(r2["reemplaza_id"], r1["id"])
        self.assertEqual(r2["series_semana_anterior"], 10.0)
        vigentes = conn.execute(
            "SELECT COUNT(*) FROM horizonte_meta_musculo WHERE horizonte_goal_id = ? AND region = 'pecho' "
            "AND vigente = 1", (gid,)).fetchone()[0]
        self.assertEqual(vigentes, 1)
        total = conn.execute(
            "SELECT COUNT(*) FROM horizonte_meta_musculo WHERE horizonte_goal_id = ? AND region = 'pecho'",
            (gid,)).fetchone()[0]
        self.assertEqual(total, 2)

    def test_a_different_phase_is_a_different_key_never_superseded(self):
        conn = _mkconn(self)
        gid = _horizonte(conn)
        fid = db.crear_fase_horizonte(conn, 1, gid, "Fase", "2027-02-01", "2027-02-28")
        db.escribir_meta_musculo(conn, 1, gid, "pecho", 10.0)  # NULL -- whole block
        db.escribir_meta_musculo(conn, 1, gid, "pecho", 14.0, fase_id=fid)  # scoped to the phase
        vigentes = conn.execute(
            "SELECT COUNT(*) FROM horizonte_meta_musculo WHERE horizonte_goal_id = ? AND region = 'pecho' "
            "AND vigente = 1", (gid,)).fetchone()[0]
        self.assertEqual(vigentes, 2)


class LecturaTest(unittest.TestCase):
    """Ruling 1/6: the phase row overrides the NULL row for that phase's own weeks only."""

    def test_phase_row_overrides_inside_the_phase_only(self):
        conn = _mkconn(self)
        gid = _horizonte(conn)
        fid = db.crear_fase_horizonte(conn, 1, gid, "Fase pico", "2027-04-01", "2027-04-14")
        db.escribir_meta_musculo(conn, 1, gid, "pecho", 10.0)
        db.escribir_meta_musculo(conn, 1, gid, "pecho", 14.0, fase_id=fid)
        dentro = db.metas_musculo_vigentes_de_goal(conn, gid, "2027-04-05")
        self.assertEqual(dentro["pecho"]["series_semana"], 14.0)
        fuera = db.metas_musculo_vigentes_de_goal(conn, gid, "2027-05-01")
        self.assertEqual(fuera["pecho"]["series_semana"], 10.0)

    def test_no_target_at_all_is_left_out_of_the_dict(self):
        conn = _mkconn(self)
        gid = _horizonte(conn)
        self.assertEqual(db.metas_musculo_vigentes_de_goal(conn, gid, "2027-04-05"), {})

    def test_two_people_never_mix(self):
        conn = _mkconn(self)
        conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'Otra persona')")
        conn.commit()
        gid1 = _horizonte(conn, person_id=1)
        gid2 = _horizonte(conn, person_id=2)
        db.escribir_meta_musculo(conn, 1, gid1, "pecho", 10.0)
        db.escribir_meta_musculo(conn, 2, gid2, "pecho", 20.0)
        self.assertEqual(db.metas_musculo_vigentes_de_goal(conn, gid1, "2027-04-05")["pecho"]["series_semana"], 10.0)
        self.assertEqual(db.metas_musculo_vigentes_de_goal(conn, gid2, "2027-04-05")["pecho"]["series_semana"], 20.0)


class ComputeConMetaTest(unittest.TestCase):
    """Ruling 2/6: musculo-v2's two ratio edges, and objetivo_series/base_tipo present."""

    DAY = date(2027, 4, 20)

    def _conn_con_meta(self, series_semana=10.0):
        conn = _mkconn(self)
        gid = _horizonte(conn, start_day="2027-01-01", deadline="2027-12-31")
        db.escribir_meta_musculo(conn, 1, gid, "pecho", series_semana)
        return conn

    def _con_series_7d(self, n):
        """`n` effective sets two days before self.DAY -- inside the 7-day acute window, but far
        enough back that dias_desde_ultima (2) never trips the recovery branch (horas_recuperacion
        is 48h = 2 days, and the check is `<`, not `<=`)."""
        conn = self._conn_con_meta()
        _series(conn, 1, "a1", (self.DAY - timedelta(2)).isoformat(), "pecho", n)
        return conn

    def test_just_under_the_short_ratio_is_subentrenado(self):
        conn = self._con_series_7d(7)  # 7 < 0.8 * 10 = 8
        estado = musculo.compute(conn, self.DAY.isoformat(), 1)["pecho"]
        self.assertEqual(estado.estado, "subentrenado")
        self.assertEqual(estado.objetivo_series, 10.0)
        self.assertEqual(estado.base_tipo, "meta")

    def test_exactly_at_the_short_ratio_is_en_rango(self):
        conn = self._con_series_7d(8)  # 8 == 0.8 * 10 -- not strictly under
        estado = musculo.compute(conn, self.DAY.isoformat(), 1)["pecho"]
        self.assertEqual(estado.estado, "en_rango")

    def test_exactly_at_the_over_ratio_is_en_rango(self):
        conn = self._con_series_7d(13)  # 13 == 1.3 * 10 -- not strictly over
        estado = musculo.compute(conn, self.DAY.isoformat(), 1)["pecho"]
        self.assertEqual(estado.estado, "en_rango")

    def test_just_over_the_over_ratio_is_sobrecargado(self):
        conn = self._con_series_7d(14)  # 14 > 1.3 * 10 = 13
        estado = musculo.compute(conn, self.DAY.isoformat(), 1)["pecho"]
        self.assertEqual(estado.estado, "sobrecargado")
        self.assertEqual(estado.objetivo_series, 10.0)
        self.assertEqual(estado.base_tipo, "meta")


class ComputeSinMetaTest(unittest.TestCase):
    """Ruling 2/6: a region with no target keeps the v1 result, byte for byte -- the same fixture
    tests/test_musculo.py's own SobrecargaTest pins against v1."""

    DAY = date(2027, 3, 15)
    ACUTE_START = DAY - timedelta(6)
    BASE_END = ACUTE_START - timedelta(1)
    BASE_START = BASE_END - timedelta(27)

    def test_no_target_pins_the_v1_sobrecargado_fixture(self):
        conn = _mkconn(self)
        for i in range(4):
            d = self.BASE_START + timedelta(7 * i)
            _series(conn, 1, f"base{i}", d.isoformat(), "pecho", 2)
        for i, d in enumerate([self.ACUTE_START, self.ACUTE_START + timedelta(1)]):
            _series(conn, 1, f"spike{i}", d.isoformat(), "pecho", 5)
        estado = musculo.compute(conn, self.DAY.isoformat(), 1)["pecho"]
        self.assertEqual(estado.base_semanal, 2.0)
        self.assertEqual(estado.series_7d, 10)
        self.assertEqual(estado.estado, "sobrecargado")
        self.assertIsNone(estado.objetivo_series)
        self.assertEqual(estado.base_tipo, "historial")
        self.assertEqual(estado.version, musculo.VERSION)


class SeriesPorMusculoSemanaTest(unittest.TestCase):
    """Ruling 3/6: the week view counts Monday..day, never the whole week when `day` is earlier."""

    def test_counts_monday_to_day_only(self):
        conn = _mkconn(self)
        gid = _horizonte(conn)
        db.escribir_meta_musculo(conn, 1, gid, "pecho", 10.0)
        _series(conn, 1, "mon", MONDAY.isoformat(), "pecho", 3)
        _series(conn, 1, "tue", (MONDAY + timedelta(1)).isoformat(), "pecho", 2)
        # Thursday is AFTER the `day` cutoff below (Wednesday) and must never be counted.
        _series(conn, 1, "thu", (MONDAY + timedelta(3)).isoformat(), "pecho", 100)
        filas = horizonte.series_por_musculo_semana(
            conn, gid, 1, MONDAY.isoformat(), (MONDAY + timedelta(2)).isoformat())
        fila = next(f for f in filas if f["region"] == "pecho")
        self.assertEqual(fila["hechas"], 5)
        self.assertEqual(fila["meta"], 10.0)
        self.assertEqual(fila["estado"], "corto")  # 5 < 0.8 * 10 = 8

    def test_a_region_with_no_target_is_left_out(self):
        conn = _mkconn(self)
        gid = _horizonte(conn)
        self.assertEqual(horizonte.series_por_musculo_semana(conn, gid, 1, MONDAY.isoformat(), HOY.isoformat()), [])

    def test_week_start_must_be_a_monday(self):
        conn = _mkconn(self)
        gid = _horizonte(conn)
        with self.assertRaises(ValueError):
            horizonte.series_por_musculo_semana(conn, gid, 1, (MONDAY + timedelta(1)).isoformat(), HOY.isoformat())


class ToolTest(unittest.TestCase):
    """Ruling 4/6: the proposal tool stores nothing until applied, and refuses another person's
    goal and a phase of another goal."""

    def test_creates_a_proposal_and_stores_nothing_until_applied(self):
        conn = _mkconn(self)
        gid = _horizonte(conn)
        cid = agente_conversacion.crear(conn, 1)
        out = herramientas.ejecutar(conn, 1, "proponer_meta_musculo",
                                     {"goal_id": gid, "region": "pecho", "series_semana": 10.0}, "ninguno", cid)
        self.assertEqual(out["estado"], "propuesta")
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM horizonte_meta_musculo").fetchone()[0], 0)

        resultado = propuestas.aplicar(conn, 1, out["propuesta_id"])
        self.assertEqual(resultado["estado"], "aplicada")
        fila = conn.execute(
            "SELECT region, series_semana, vigente FROM horizonte_meta_musculo WHERE horizonte_goal_id = ?",
            (gid,)).fetchone()
        self.assertEqual((fila["region"], fila["series_semana"], fila["vigente"]), ("pecho", 10.0, 1))

    def test_a_fresh_proposal_undoes_with_a_plain_delete(self):
        conn = _mkconn(self)
        gid = _horizonte(conn)
        cid = agente_conversacion.crear(conn, 1)
        out = herramientas.ejecutar(conn, 1, "proponer_meta_musculo",
                                     {"goal_id": gid, "region": "pecho", "series_semana": 10.0}, "ninguno", cid)
        propuestas.aplicar(conn, 1, out["propuesta_id"])
        resultado = propuestas.deshacer(conn, 1, out["propuesta_id"])
        self.assertEqual(resultado["estado"], "deshecha")
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM horizonte_meta_musculo").fetchone()[0], 0)

    def test_a_superseding_proposal_undoes_with_another_append(self):
        conn = _mkconn(self)
        gid = _horizonte(conn)
        db.escribir_meta_musculo(conn, 1, gid, "pecho", 10.0)
        cid = agente_conversacion.crear(conn, 1)
        out = herramientas.ejecutar(conn, 1, "proponer_meta_musculo",
                                     {"goal_id": gid, "region": "pecho", "series_semana": 14.0}, "ninguno", cid)
        propuestas.aplicar(conn, 1, out["propuesta_id"])
        resultado = propuestas.deshacer(conn, 1, out["propuesta_id"])
        self.assertEqual(resultado["estado"], "deshecha")
        vigente = conn.execute(
            "SELECT series_semana FROM horizonte_meta_musculo WHERE horizonte_goal_id = ? AND vigente = 1",
            (gid,)).fetchone()
        self.assertEqual(vigente["series_semana"], 10.0)
        total = conn.execute("SELECT COUNT(*) FROM horizonte_meta_musculo").fetchone()[0]
        self.assertEqual(total, 3)  # original, the superseding apply, the restoring undo

    def test_refuses_another_persons_goal(self):
        conn = _mkconn(self)
        conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'Otra persona')")
        conn.commit()
        gid_ajeno = _horizonte(conn, person_id=2)
        cid = agente_conversacion.crear(conn, 1)
        with self.assertRaises(herramientas.ToolError):
            herramientas.ejecutar(conn, 1, "proponer_meta_musculo",
                                   {"goal_id": gid_ajeno, "region": "pecho", "series_semana": 10.0},
                                   "ninguno", cid)

    def test_refuses_a_phase_of_another_goal(self):
        conn = _mkconn(self)
        gid = _horizonte(conn)
        gid_ajeno = _horizonte(conn)
        fid_ajena = db.crear_fase_horizonte(conn, 1, gid_ajeno, "Fase", "2027-02-01", "2027-02-28")
        cid = agente_conversacion.crear(conn, 1)
        with self.assertRaises(herramientas.ToolError):
            herramientas.ejecutar(
                conn, 1, "proponer_meta_musculo",
                {"goal_id": gid, "region": "pecho", "series_semana": 10.0, "fase_id": fid_ajena},
                "ninguno", cid)

    def test_is_offered_and_known_as_a_propuesta_tool(self):
        entrada = next(h for h in herramientas.HERRAMIENTAS if h["nombre"] == "proponer_meta_musculo")
        self.assertEqual(entrada["tipo"], "propuesta")
        self.assertEqual(entrada["nivel"], "ninguno")


class CardTemplateTest(unittest.TestCase):
    def setUp(self):
        self.orig = config.DB_PATH
        config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "card.db"
        self.conn = db.connect()
        self.addCleanup(self.conn.close)
        self.addCleanup(lambda: setattr(config, "DB_PATH", self.orig))
        db.init(self.conn)

    def test_empty_line_when_the_plan_has_no_muscle_target(self):
        gid = _horizonte(self.conn)
        # A plan row other than a muscle target, so the goal counts as a horizon at all
        # (horizonte.es_horizonte) and its plan screen -- including this card -- renders.
        db.crear_regla_horizonte(self.conn, 1, gid, "siempre", None, "Regla de prueba")
        self.conn.commit()
        with mock.patch.object(comun, "_today_local", return_value=HOY):
            r = client.get(f"/goals/{gid}")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Esta semana, series por músculo", r.text)
        self.assertIn("Este plan aún no tiene metas por músculo. Pídeselas al asistente.", r.text)

    def test_three_states_in_spanish_and_english(self):
        gid = _horizonte(self.conn)
        db.escribir_meta_musculo(self.conn, 1, gid, "pecho", 10.0)
        db.escribir_meta_musculo(self.conn, 1, gid, "dorsales", 10.0)
        db.escribir_meta_musculo(self.conn, 1, gid, "biceps", 10.0)
        _series(self.conn, 1, "a1", MONDAY.isoformat(), "pecho", 5)      # 5/10 -> corto
        _series(self.conn, 1, "a2", MONDAY.isoformat(), "espalda", 9)    # dorsales 9/10 -> en_meta
        _series(self.conn, 1, "a3", MONDAY.isoformat(), "brazo", 15)     # biceps 15/10 -> pasado
        self.conn.commit()

        with mock.patch.object(comun, "_today_local", return_value=HOY):
            r = client.get(f"/goals/{gid}")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Esta semana, series por músculo", r.text)
        self.assertIn("5 / 10 series", r.text)
        self.assertIn("9 / 10 series", r.text)
        self.assertIn("15 / 10 series", r.text)
        self.assertIn("corto", r.text)
        self.assertIn("de más", r.text)

        db.set_language(self.conn, "en", 1)
        with mock.patch.object(comun, "_today_local", return_value=HOY):
            r = client.get(f"/goals/{gid}")
        self.assertEqual(r.status_code, 200)
        self.assertIn("This week, sets per muscle", r.text)
        self.assertIn("5 / 10 sets", r.text)
        self.assertIn("short", r.text)
        self.assertIn("over", r.text)


if __name__ == "__main__":
    unittest.main()
