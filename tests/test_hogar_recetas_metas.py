"""BODY-METAS-HOGAR-RECETAS-1: `body/hogar_recetas_metas.py`'s own pure derivation -- a Hogar meal
is a `comida` row with `origen = 'hogar'`, which only exists once applied (there is no separate
pending state on that table), counts and per-goal `cumplida_en`, None with no relationship.
Invented demo data only, no real health figures.
"""
from __future__ import annotations

import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

from tests._db import open_conn

from body import db, goals, hogar_recetas_metas
from body.i18n import T
from body.rutas import metas

HASTA = date(2026, 11, 12)


def _conn(case: unittest.TestCase) -> "db.sqlite3.Connection":
    conn = open_conn(case, Path(tempfile.mkdtemp(dir=TMP)) / "a.db")
    db.init(conn)
    conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'B')")
    conn.commit()
    return conn


def _dia(offset: int) -> str:
    return (HASTA - timedelta(days=offset)).isoformat()


def _comida_hogar(conn, person_id: int, day: str, protein_g: float | None = None, ref: str = "r") -> int:
    cantidades = [{"metric_key": "protein_g", "amount": protein_g, "estimado": False}] if protein_g else []
    return db.crear_comida(conn, person_id, day, cantidades, origen="hogar", origen_ref=ref)


def _meta_proteina(conn, person_id: int, direction: str, target_value: float, status: str = "active") -> int:
    gid = goals.propose(conn, person_id, "Proteína", _dia(27), kind="metric", metric_key="protein_g",
                         direction=direction, target_value=target_value)
    if status == "active":
        goals.activate(conn, gid)
    return gid


class ModeloTest(unittest.TestCase):
    def test_modelo_is_versioned(self):
        self.assertEqual(hogar_recetas_metas.MODELO, {"version": "hogar-recetas-v1", "dias": 7, "relacion_dias": 28})


class SinRelacionTest(unittest.TestCase):
    def setUp(self):
        self.conn = _conn(self)

    def test_none_with_no_meal_at_all(self):
        self.assertIsNone(hogar_recetas_metas.resumen(self.conn, 1, HASTA))

    def test_none_with_only_non_hogar_meals(self):
        db.crear_comida(self.conn, 1, _dia(1), [{"metric_key": "protein_g", "amount": 80.0, "estimado": False}])
        self.assertIsNone(hogar_recetas_metas.resumen(self.conn, 1, HASTA))

    def test_none_when_the_only_hogar_meal_is_older_than_28_days(self):
        _comida_hogar(self.conn, 1, _dia(29), protein_g=30.0)
        self.assertIsNone(hogar_recetas_metas.resumen(self.conn, 1, HASTA))

    def test_a_pending_shared_meal_with_no_comida_row_is_not_a_relationship(self):
        # BODY-COMIDA-COMPARTIDA-1's own pendiente lifecycle: an eater's own portion row before it
        # is applied carries no comida_id yet, so it is not a `comida` row at all -- resumen()
        # never reads this table, so inserting one changes nothing.
        self.conn.execute(
            "INSERT INTO comida_compartida_porcion (person_id, nutrientes, estado) VALUES (1, '{}', 'pendiente')"
        )
        self.conn.commit()
        self.assertIsNone(hogar_recetas_metas.resumen(self.conn, 1, HASTA))


class ConteosTest(unittest.TestCase):
    def setUp(self):
        self.conn = _conn(self)

    def test_counts_comidas_and_distinct_days(self):
        _comida_hogar(self.conn, 1, _dia(1), protein_g=20.0, ref="a")
        _comida_hogar(self.conn, 1, _dia(1), protein_g=20.0, ref="b")
        _comida_hogar(self.conn, 1, _dia(3), protein_g=20.0, ref="c")
        r = hogar_recetas_metas.resumen(self.conn, 1, HASTA)
        self.assertIsNotNone(r)
        self.assertEqual(r["comidas"], 3)
        self.assertEqual(r["dias_con_hogar"], 2)
        self.assertEqual(r["dias"], [_dia(3), _dia(1)])

    def test_a_non_hogar_meal_is_never_counted(self):
        _comida_hogar(self.conn, 1, _dia(1), protein_g=20.0, ref="a")
        db.crear_comida(self.conn, 1, _dia(1), [{"metric_key": "protein_g", "amount": 999.0, "estimado": False}])
        r = hogar_recetas_metas.resumen(self.conn, 1, HASTA)
        self.assertEqual(r["comidas"], 1)

    def test_a_hogar_meal_outside_the_window_but_inside_the_relationship_is_not_counted_this_week(self):
        _comida_hogar(self.conn, 1, _dia(10), protein_g=20.0, ref="a")
        r = hogar_recetas_metas.resumen(self.conn, 1, HASTA)
        self.assertIsNotNone(r)
        self.assertEqual(r["comidas"], 0)
        self.assertEqual(r["dias_con_hogar"], 0)
        self.assertEqual(r["dias"], [])

    def test_another_persons_hogar_meals_never_counted(self):
        _comida_hogar(self.conn, 2, _dia(1), protein_g=20.0, ref="a")
        self.assertIsNone(hogar_recetas_metas.resumen(self.conn, 1, HASTA))
        r2 = hogar_recetas_metas.resumen(self.conn, 2, HASTA)
        self.assertEqual(r2["comidas"], 1)


class MetasTest(unittest.TestCase):
    def setUp(self):
        self.conn = _conn(self)
        # No protein amount on the Hogar meal itself (ingesta.suma_ingesta amounts are set
        # separately below, per test, to isolate the direction logic from the meal's own figure).
        _comida_hogar(self.conn, 1, _dia(1), ref="a")
        _comida_hogar(self.conn, 1, _dia(3), ref="b")

    def test_no_intake_goal_means_empty_metas(self):
        r = hogar_recetas_metas.resumen(self.conn, 1, HASTA)
        self.assertEqual(r["metas"], [])

    def test_cumplida_en_al_menos_direction(self):
        # protein_g totals: day _dia(1) = 150 (raise target met, >= 120); day _dia(3) = 60 (not met).
        db.registrar_ingesta(self.conn, 1, _dia(1), "protein_g", 150.0, False)
        db.registrar_ingesta(self.conn, 1, _dia(3), "protein_g", 60.0, False)
        _meta_proteina(self.conn, 1, "raise", 120.0)
        r = hogar_recetas_metas.resumen(self.conn, 1, HASTA)
        self.assertEqual(r["metas"], [{"metric_key": "protein_g", "cumplida_en": 1}])

    def test_cumplida_en_como_maximo_direction(self):
        # Reusing protein_g as a "limit" goal to isolate the direction logic, invented data only.
        db.registrar_ingesta(self.conn, 1, _dia(1), "protein_g", 30.0, False)
        db.registrar_ingesta(self.conn, 1, _dia(3), "protein_g", 200.0, False)
        _meta_proteina(self.conn, 1, "lower", 50.0)
        r = hogar_recetas_metas.resumen(self.conn, 1, HASTA)
        self.assertEqual(r["metas"], [{"metric_key": "protein_g", "cumplida_en": 1}])

    def test_a_proposed_not_yet_active_goal_is_excluded(self):
        _meta_proteina(self.conn, 1, "raise", 120.0, status="proposed")
        r = hogar_recetas_metas.resumen(self.conn, 1, HASTA)
        self.assertEqual(r["metas"], [])

    def test_a_goal_on_a_non_intake_metric_is_excluded(self):
        gid = goals.propose(self.conn, 1, "Dormir más", _dia(27), kind="metric", metric_key="sleep_minutes",
                             direction="raise", target_value=420.0)
        goals.activate(self.conn, gid)
        r = hogar_recetas_metas.resumen(self.conn, 1, HASTA)
        self.assertEqual(r["metas"], [])

    def test_a_keep_direction_goal_is_excluded(self):
        gid = goals.propose(self.conn, 1, "Proteína estable", _dia(27), kind="metric", metric_key="protein_g",
                             direction="keep", target_value=100.0)
        goals.activate(self.conn, gid)
        r = hogar_recetas_metas.resumen(self.conn, 1, HASTA)
        self.assertEqual(r["metas"], [])


class MetricaParaMetaNuevaTest(unittest.TestCase):
    """ORCH-CARLOS-DELEGATES-TIER-1-1 ruling 2: the derivation `/goals/new?desde=hogar_recetas`
    seeds from -- catalogue order wins among keys with data, a value outside the window does not
    count, and another person's data does not count."""

    def setUp(self):
        self.conn = _conn(self)

    def test_none_with_no_intake_data_at_all(self):
        self.assertIsNone(hogar_recetas_metas.metrica_para_meta_nueva(self.conn, 1, HASTA))

    def test_catalogue_order_wins_over_insertion_order(self):
        # carbs_g inserted first but kcal sits earlier in db.INGESTA_METRIC_KEYS.
        db.registrar_ingesta(self.conn, 1, _dia(1), "carbs_g", 200.0, False)
        db.registrar_ingesta(self.conn, 1, _dia(1), "kcal", 1800.0, False)
        self.assertEqual(hogar_recetas_metas.metrica_para_meta_nueva(self.conn, 1, HASTA), "kcal")

    def test_a_value_outside_the_window_does_not_count(self):
        db.registrar_ingesta(self.conn, 1, _dia(10), "kcal", 1800.0, False)
        self.assertIsNone(hogar_recetas_metas.metrica_para_meta_nueva(self.conn, 1, HASTA))
        db.registrar_ingesta(self.conn, 1, _dia(1), "protein_g", 90.0, False)
        self.assertEqual(hogar_recetas_metas.metrica_para_meta_nueva(self.conn, 1, HASTA), "protein_g")

    def test_another_persons_data_does_not_count(self):
        db.registrar_ingesta(self.conn, 2, _dia(1), "kcal", 1800.0, False)
        self.assertIsNone(hogar_recetas_metas.metrica_para_meta_nueva(self.conn, 1, HASTA))


class SinRedODeEscrituraTest(unittest.TestCase):
    """Ruling 4: nothing here ever sends anything to Hogar, or writes anything at all -- a pure
    read over `conn`."""

    def setUp(self):
        self.conn = _conn(self)
        _comida_hogar(self.conn, 1, _dia(1), protein_g=20.0, ref="a")

    def test_makes_no_network_call(self):
        import socket

        def _refuse(*a, **k):
            raise AssertionError("hogar_recetas_metas.resumen must never open a socket")

        original = socket.socket
        socket.socket = _refuse
        try:
            hogar_recetas_metas.resumen(self.conn, 1, HASTA)
        finally:
            socket.socket = original

    def test_writes_nothing(self):
        before = {name: [dict(r) for r in self.conn.execute(f"SELECT * FROM {name}")]
                  for name in ("comida", "goal", "daily_metric")}
        hogar_recetas_metas.resumen(self.conn, 1, HASTA)
        after = {name: [dict(r) for r in self.conn.execute(f"SELECT * FROM {name}")]
                 for name in ("comida", "goal", "daily_metric")}
        self.assertEqual(before, after)


class WordingTest(unittest.TestCase):
    """The three 375px-review wording fixes on `_goals_hogar_recetas_ctx`'s own sentences, both
    languages: the window is a ROLLING 7 days, never "this week"; a metric label sits mid-sentence
    lower-cased, never editing `metric.*`; a day link names day-and-month, never a noisy year."""

    def setUp(self):
        self.conn = _conn(self)

    def test_resumen_names_a_rolling_window_not_this_week(self):
        _comida_hogar(self.conn, 1, _dia(1), protein_g=20.0, ref="a")
        _comida_hogar(self.conn, 1, _dia(3), protein_g=20.0, ref="b")
        for lang, esperado in (("es", "2 comidas de Hogar en los últimos 7 días, en 2 días."),
                               ("en", "2 meals from Hogar in the last 7 days, on 2 days.")):
            ctx = metas._goals_hogar_recetas_ctx(self.conn, T(lang), 1, HASTA)
            self.assertEqual(ctx["lineas"][0], esperado)

    def test_sin_comidas_semana_names_a_rolling_window_not_this_week(self):
        _comida_hogar(self.conn, 1, _dia(10), ref="a")
        for lang, esperado in (("es", "En los últimos 7 días no hay comidas de Hogar."),
                               ("en", "No meals from Hogar in the last 7 days.")):
            ctx = metas._goals_hogar_recetas_ctx(self.conn, T(lang), 1, HASTA)
            self.assertEqual(ctx["lineas"], [esperado])

    def test_meta_linea_lowercases_the_metric_label_mid_sentence(self):
        _comida_hogar(self.conn, 1, _dia(1), ref="a")
        db.registrar_ingesta(self.conn, 1, _dia(1), "protein_g", 150.0, False)
        _meta_proteina(self.conn, 1, "raise", 120.0)
        for lang, esperado in (("es", "En esos días cumpliste tu meta de proteína 1 de 1."),
                               ("en", "On those days you met your protein goal 1 of 1.")):
            ctx = metas._goals_hogar_recetas_ctx(self.conn, T(lang), 1, HASTA)
            self.assertEqual(ctx["lineas"][1], esperado)
        # metric.protein_g itself stays capitalised in both catalogs -- never edited.
        self.assertEqual(T("es")("metric.protein_g"), "Proteína")
        self.assertEqual(T("en")("metric.protein_g"), "Protein")

    def test_day_links_name_day_and_month_never_a_year(self):
        _comida_hogar(self.conn, 1, _dia(1), protein_g=20.0, ref="a")
        for lang, esperado in (("es", "11 nov"), ("en", "11 Nov")):
            ctx = metas._goals_hogar_recetas_ctx(self.conn, T(lang), 1, HASTA)
            self.assertEqual(ctx["dias"], [{"href": f"/day/{_dia(1)}", "texto": esperado}])


if __name__ == "__main__":
    unittest.main()
