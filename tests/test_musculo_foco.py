"""BODY-MUSCULO-FOCO-1: the muscle focus move and the richer panel it opens -- the figure's own
VISTA_FOCO turn and zoom (giro.js, static source checks, the suite cannot run a browser, same
convention tests/test_musculo_detalle.py's own animation tests already use), and
body/musculo_detalle.py's new reads (trend, recovery, volume, verdict, cross-muscle "what else is
free today", and the richer suggestion list). Invented demo data only, every test module imports
tests/_isolate.py first (BODY-WEB-ESTRUCTURA rule).
"""
from __future__ import annotations

import re
import tempfile
import unittest
from datetime import date, datetime, time, timedelta
from pathlib import Path

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

from fastapi.testclient import TestClient

from tests._db import open_conn

from body import anatomia, config, db, garmin_adapter, identity, musculo, musculo_detalle, web
from body.i18n import T
from body.rutas import cuerpo_musculo

ROOT = Path(__file__).resolve().parent.parent

DAY = date(2027, 6, 15)  # a Tuesday, far from any real calendar concern

_REGIONES = [r["clave"] for r in anatomia.REGIONES if r["tipo"] == "musculo"]


def _mkconn(case: unittest.TestCase):
    conn = open_conn(case, Path(tempfile.mkdtemp(dir=TMP)) / "t.db")
    db.init(conn)
    return conn


def _actividad(conn, person_id: int, source_id: str, day: str, categorias, start_local: str | None = None,
                duration_s: float | None = None) -> None:
    """A plain strength activity, `len(categorias)` sets of category each, no weight -- for the
    state/trend/shift-facing tests that don't care about load."""
    conn.execute(
        "INSERT INTO activity (person_id, source_id, day, start_local, duration_s, type, name, source) "
        "VALUES (?, ?, ?, ?, ?, 'strength_training', NULL, 'garmin')",
        (person_id, source_id, day, start_local, duration_s))
    conn.commit()
    sets = [garmin_adapter.ExerciseSet(set_type="active", category=c, exercise="x", reps=8.0, weight_value=None,
                                        weight_unit=None, duration_s=30.0, start_local=start_local or f"{day}T07:00:00")
            for c in categorias]
    db.save_exercise_sets(conn, person_id, "garmin", source_id, sets)
    conn.commit()


def _actividad_cargada(conn, person_id: int, source_id: str, day: str, sets) -> None:
    """A strength activity whose own `sets` carry a real weight (garmin_adapter.ExerciseSet list)
    -- for the volume tests."""
    conn.execute(
        "INSERT INTO activity (person_id, source_id, day, start_local, type, name, source) "
        "VALUES (?, ?, ?, ?, 'strength_training', NULL, 'garmin')",
        (person_id, source_id, day, f"{day}T07:00:00"))
    conn.commit()
    db.save_exercise_sets(conn, person_id, "garmin", source_id, sets)
    conn.commit()


def _set(category="pecho", reps=10.0, weight_value=50.0, weight_unit="kg", start_local="2027-06-15T07:00:00"):
    return garmin_adapter.ExerciseSet(set_type="active", category=category, exercise="x", reps=reps,
                                       weight_value=weight_value, weight_unit=weight_unit, duration_s=30.0,
                                       start_local=start_local)


def _estado(estado: str, series: float = 0.0, base_semanal: float | None = None,
            objetivo_series: float | None = None) -> dict:
    return {"estado": estado, "series": series, "base_semanal": base_semanal, "objetivo_series": objetivo_series,
            "base_tipo": "historial", "dias_desde_ultima": None}


# ---- trend (4 weeks against the 4 before them) -----------------------------------------------------

class TendenciaTest(unittest.TestCase):
    @staticmethod
    def _semanas(previas, actuales):
        return [{"semana": "x", "series": s} for s in (previas + actuales)]

    def test_exactly_ten_percent_is_estable(self):
        t = musculo_detalle._tendencia(self._semanas([10, 10, 10, 10], [11, 11, 11, 11]))  # +10% exactly
        self.assertEqual(t["palabra"], "estable")
        self.assertAlmostEqual(t["cambio_pct"], 10.0)

    def test_just_above_ten_percent_is_sube(self):
        t = musculo_detalle._tendencia(self._semanas([10, 10, 10, 10], [12, 11, 11, 11]))  # +12.5%
        self.assertEqual(t["palabra"], "sube")

    def test_just_below_negative_ten_percent_is_baja(self):
        t = musculo_detalle._tendencia(self._semanas([10, 10, 10, 10], [8, 8, 9, 9]))  # -15%
        self.assertEqual(t["palabra"], "baja")

    def test_cambio_pct_is_none_on_an_empty_prior_block(self):
        t = musculo_detalle._tendencia(self._semanas([0, 0, 0, 0], [3, 2, 1, 0]))
        self.assertIsNone(t["cambio_pct"])
        self.assertEqual(t["palabra"], "sube")

    def test_both_blocks_empty_is_estable(self):
        t = musculo_detalle._tendencia(self._semanas([0, 0, 0, 0], [0, 0, 0, 0]))
        self.assertIsNone(t["cambio_pct"])
        self.assertEqual(t["palabra"], "estable")


# ---- recovery: the 48h rule alone, read off the actual constant -----------------------------------

class RecuperacionTest(unittest.TestCase):
    def test_ready_exactly_at_the_recovery_constant(self):
        conn = _mkconn(self)
        horas = musculo.MODELO["horas_recuperacion"]
        ultima_dia = DAY - timedelta(days=2)
        fin = datetime.combine(ultima_dia, time(23, 59, 59))
        _actividad(conn, 1, "a1", ultima_dia.isoformat(), ["pecho"], start_local=fin.isoformat(), duration_s=0)
        datos = musculo_detalle.detalle(conn, 1, "pecho", DAY.isoformat(), 7)
        desde = datetime.fromisoformat(datos["recuperacion"]["desde"])
        self.assertEqual(desde, fin + timedelta(hours=horas))
        self.assertTrue(datos["recuperacion"]["lista"])

    def test_one_second_short_of_the_constant_is_not_ready(self):
        conn = _mkconn(self)
        ultima_dia = DAY - timedelta(days=2)
        fin = datetime.combine(ultima_dia, time(23, 59, 59)) + timedelta(seconds=1)
        _actividad(conn, 1, "a1", ultima_dia.isoformat(), ["pecho"], start_local=fin.isoformat(), duration_s=0)
        datos = musculo_detalle.detalle(conn, 1, "pecho", DAY.isoformat(), 7)
        self.assertFalse(datos["recuperacion"]["lista"])

    def test_no_training_at_all_is_ready_with_no_desde(self):
        conn = _mkconn(self)
        datos = musculo_detalle.detalle(conn, 1, "pecho", DAY.isoformat(), 7)
        self.assertTrue(datos["recuperacion"]["lista"])
        self.assertIsNone(datos["recuperacion"]["desde"])

    def test_no_computable_session_end_falls_back_to_the_days_own_end(self):
        conn = _mkconn(self)
        ultima_dia = DAY - timedelta(days=3)
        _actividad(conn, 1, "a1", ultima_dia.isoformat(), ["pecho"], start_local=f"{ultima_dia}T07:00:00",
                   duration_s=None)
        datos = musculo_detalle.detalle(conn, 1, "pecho", DAY.isoformat(), 7)
        desde = datetime.fromisoformat(datos["recuperacion"]["desde"])
        horas = musculo.MODELO["horas_recuperacion"]
        self.assertEqual(desde, datetime.combine(ultima_dia, time(23, 59)) + timedelta(hours=horas))

    def test_overload_never_adds_time_the_recovery_day_is_the_same_either_way(self):
        """Desk review item 3: the window is the 48h rule alone, read whether or not the region
        also reads `sobrecargado` -- `recuperacion` itself knows nothing about overload."""
        conn = _mkconn(self)
        ultima_dia = DAY - timedelta(days=2)
        fin = datetime.combine(ultima_dia, time(23, 59, 59))
        _actividad(conn, 1, "a1", ultima_dia.isoformat(), ["pecho"], start_local=fin.isoformat(), duration_s=0)
        horas = musculo.MODELO["horas_recuperacion"]
        recuperacion = musculo_detalle._recuperacion(conn, 1, "pecho", ultima_dia.isoformat(), DAY)
        self.assertEqual(datetime.fromisoformat(recuperacion["desde"]), fin + timedelta(hours=horas))


# ---- training volume: weight x reps x region weight, kg/lb/person-correction ----------------------

class VolumenTest(unittest.TestCase):
    def test_kg_set_lb_set_converted_and_a_set_with_no_weight(self):
        conn = _mkconn(self)
        _actividad_cargada(conn, 1, "a1", DAY.isoformat(),
                            [_set(reps=10.0, weight_value=50.0, weight_unit="kg")])
        _actividad_cargada(conn, 1, "a2", DAY.isoformat(),
                            [_set(reps=5.0, weight_value=100.0, weight_unit="lb")])
        _actividad_cargada(conn, 1, "a3", DAY.isoformat(),
                            [_set(reps=8.0, weight_value=None, weight_unit=None)])
        datos = musculo_detalle.detalle(conn, 1, "pecho", DAY.isoformat(), 7)
        volumen = datos["volumen"]
        self.assertIsNotNone(volumen)
        esperado = 50.0 * 10.0 + round(100.0 * 0.45359237, 1) * 5.0
        self.assertAlmostEqual(volumen["ventana"], esperado, places=1)
        self.assertEqual(volumen["sets_sin_peso"], 1)

    def test_person_correction_wins_over_the_watch_reading(self):
        conn = _mkconn(self)
        _actividad_cargada(conn, 1, "a1", DAY.isoformat(),
                            [_set(reps=10.0, weight_value=999.0, weight_unit="kg")])
        db.correct_exercise_set(conn, 1, "garmin", "a1", 1, category="pecho", reps=6, weight_kg=20.0)
        conn.commit()
        datos = musculo_detalle.detalle(conn, 1, "pecho", DAY.isoformat(), 7)
        self.assertAlmostEqual(datos["volumen"]["ventana"], 20.0 * 6)

    def test_none_when_nothing_carries_a_weight(self):
        conn = _mkconn(self)
        datos = musculo_detalle.detalle(conn, 1, "pecho", DAY.isoformat(), 7)
        self.assertIsNone(datos["volumen"])

    def test_none_when_the_region_has_no_mapped_exercise_at_all(self):
        conn = _mkconn(self)
        datos = musculo_detalle.detalle(conn, 1, "cuello", DAY.isoformat(), 7)
        self.assertIsNone(datos["volumen"])

    def test_window_at_dias_30_is_a_weekly_average_not_a_bare_total(self):
        # BODY-MUSCULO-FOCO-1-M: at 30/90 days, "ventana" is the window's total divided by
        # dias/7 -- the SAME weekly-average divisor musculo.compute_ventana uses, never the raw
        # total a 7-day window reads.
        conn = _mkconn(self)
        hace_10_dias = (DAY - timedelta(days=10)).isoformat()
        _actividad_cargada(conn, 1, "a1", hace_10_dias, [_set(reps=10.0, weight_value=50.0, weight_unit="kg")])
        datos = musculo_detalle.detalle(conn, 1, "pecho", DAY.isoformat(), 30)
        volumen = datos["volumen"]
        self.assertIsNotNone(volumen)
        self.assertAlmostEqual(volumen["ventana"], (50.0 * 10.0) / (30 / 7), places=4)

    def test_a_calendar_week_outside_the_7_day_window_never_reaches_ventana(self):
        # A set 20 days back sits inside the query's own 4-calendar-week span (it counts toward
        # promedio4) but well outside a 7-day rolling window -- it must never reach "ventana".
        conn = _mkconn(self)
        hace_20_dias = (DAY - timedelta(days=20)).isoformat()
        _actividad_cargada(conn, 1, "a1", hace_20_dias, [_set(reps=10.0, weight_value=50.0, weight_unit="kg")])
        datos = musculo_detalle.detalle(conn, 1, "pecho", DAY.isoformat(), 7)
        volumen = datos["volumen"]
        self.assertIsNotNone(volumen)
        self.assertEqual(volumen["ventana"], 0.0)
        self.assertAlmostEqual(volumen["promedio4"], (50.0 * 10.0) / 4)


# ---- verdict: can I train it today -----------------------------------------------------------------

class VeredictoTest(unittest.TestCase):
    def test_recuperando_is_descansar_hasta(self):
        v = musculo_detalle._veredicto("recuperando", {"lista": False, "desde": "2027-01-01T00:00:00"})
        self.assertEqual(v, {"codigo": "descansar_hasta", "desde": "2027-01-01T00:00:00"})

    def test_sobrecargado_inside_the_window_is_also_descansar_hasta(self):
        v = musculo_detalle._veredicto("sobrecargado", {"lista": False, "desde": "2027-01-01T00:00:00"})
        self.assertEqual(v["codigo"], "descansar_hasta")

    def test_sobrecargado_past_the_window_is_solo_suave(self):
        v = musculo_detalle._veredicto("sobrecargado", {"lista": True, "desde": "2027-01-01T00:00:00"})
        self.assertEqual(v, {"codigo": "solo_suave"})

    def test_subentrenado_and_en_rango_are_listo(self):
        for palabra in ("subentrenado", "en_rango"):
            self.assertEqual(musculo_detalle._veredicto(palabra, {"lista": True, "desde": None}),
                              {"codigo": "listo"}, palabra)

    def test_no_reading_states_are_sin_lectura(self):
        for palabra in ("sin_datos", "historial_corto", "no_medido"):
            self.assertEqual(musculo_detalle._veredicto(palabra, {"lista": True, "desde": None}),
                              {"codigo": "sin_lectura"}, palabra)


# ---- cross-muscle "what else can I train today" ----------------------------------------------------

class LibresHoyCrossMuscleTest(unittest.TestCase):
    def test_no_panel_ever_offers_a_group_holding_a_resting_region(self):
        conn = _mkconn(self)
        # Quads (cuadriceps, via "pierna") recovering: one set today, no base at all.
        _actividad(conn, 1, "aq", DAY.isoformat(), ["pierna"])
        # Lats (dorsales/espalda_alta/deltoides_post, via "espalda") overloaded: a base over two
        # distinct base-window weeks, then a burst in the acute week.
        base1 = DAY - timedelta(weeks=4)
        base2 = DAY - timedelta(weeks=2)
        _actividad(conn, 1, "ab1", base1.isoformat(), ["espalda"] * 4)
        _actividad(conn, 1, "ab2", base2.isoformat(), ["espalda"] * 4)
        _actividad(conn, 1, "aa", DAY.isoformat(), ["espalda"] * 4)

        paneles = {r: musculo_detalle.detalle(conn, 1, r, DAY.isoformat(), 7) for r in _REGIONES}

        descansando = {r for r, d in paneles.items() if d["veredicto"]["codigo"] in ("descansar_hasta", "solo_suave")}
        self.assertIn("cuadriceps", descansando)
        self.assertIn("dorsales", descansando)

        grupos = musculo_detalle.MODELO["grupos"]
        for region, datos in paneles.items():
            for g in datos["libres_hoy"]:
                for miembro in grupos[g]:
                    self.assertNotIn(miembro, descansando,
                                      f"{region}'s panel offers group {g}, which holds resting {miembro}")

        self.assertIn("dorsales", grupos["tiron"])
        self.assertNotIn("tiron", paneles["cuadriceps"]["libres_hoy"])
        self.assertIn("cuadriceps", grupos["piernas"])
        self.assertNotIn("piernas", paneles["dorsales"]["libres_hoy"])

    def test_every_region_belongs_to_exactly_one_group(self):
        grupos = musculo_detalle.MODELO["grupos"]
        todas = [m for miembros in grupos.values() for m in miembros]
        self.assertEqual(sorted(todas), sorted(_REGIONES))
        self.assertEqual(len(todas), len(set(todas)))


# ---- the suggestion list -----------------------------------------------------------------------------

class SugerenciasTest(unittest.TestCase):
    def test_registrar_alone_for_every_no_reading_state(self):
        conn = _mkconn(self)
        for palabra in ("sin_datos", "historial_corto", "no_medido"):
            out = musculo_detalle._sugerencias(conn, 1, "pecho", DAY, _estado(palabra), [], [],
                                                {"lista": True, "desde": None})
            self.assertEqual(out, [{"codigo": "registrar"}], palabra)

    def test_subentrenado_asks_for_the_rounded_up_shortfall(self):
        conn = _mkconn(self)
        out = musculo_detalle._sugerencias(conn, 1, "pecho", DAY, _estado("subentrenado", series=3.0,
                                                                           objetivo_series=10.0),
                                            [], [], {"lista": True, "desde": None})
        self.assertEqual(out[0], {"codigo": "sumar_series", "faltan": 7})

    def test_sobrecargado_names_the_target_to_ease_to(self):
        conn = _mkconn(self)
        out = musculo_detalle._sugerencias(conn, 1, "pecho", DAY, _estado("sobrecargado", series=20.0,
                                                                           base_semanal=8.0),
                                            [], [], {"lista": True, "desde": None})
        self.assertEqual(out[0], {"codigo": "bajar_a", "objetivo": 8.0})

    def test_recuperando_offers_entrenar_otro_only_when_something_is_free(self):
        conn = _mkconn(self)
        sin_libres = musculo_detalle._sugerencias(conn, 1, "pecho", DAY, _estado("recuperando"), [], [],
                                                   {"lista": False, "desde": "2027-01-01T00:00:00"})
        self.assertFalse(any(s["codigo"] == "entrenar_otro" for s in sin_libres))
        con_libres = musculo_detalle._sugerencias(conn, 1, "pecho", DAY, _estado("recuperando"), ["piernas"], [],
                                                   {"lista": False, "desde": "2027-01-01T00:00:00"})
        self.assertIn({"codigo": "entrenar_otro", "grupos": ["piernas"]}, con_libres)

    def test_ejercicio_olvidado_only_for_subentrenado_and_en_rango(self):
        conn = _mkconn(self)
        ejercicios = [{"clave": "bench_press", "peso": 1.0, "ultima_vez": None},
                      {"clave": "flye", "peso": 1.0, "ultima_vez": "2027-01-01"}]
        for palabra in ("subentrenado", "en_rango"):
            out = musculo_detalle._sugerencias(conn, 1, "pecho", DAY, _estado(palabra, base_semanal=5.0), [],
                                                ejercicios, {"lista": True, "desde": None})
            olvidado = next(s for s in out if s["codigo"] == "ejercicio_olvidado")
            self.assertEqual(olvidado["clave"], "bench_press")  # never done outranks an old date
            self.assertNotIn("dias", olvidado)
        out_sobre = musculo_detalle._sugerencias(conn, 1, "pecho", DAY, _estado("sobrecargado", base_semanal=5.0),
                                                  [], ejercicios, {"lista": True, "desde": None})
        self.assertNotIn("ejercicio_olvidado", [s["codigo"] for s in out_sobre])

    def test_estiramiento_only_when_short_and_the_state_calls_for_rest(self):
        conn = _mkconn(self)
        out = musculo_detalle._sugerencias(conn, 1, "pecho", DAY, _estado("sobrecargado", base_semanal=5.0),
                                            [], [], {"lista": True, "desde": None})
        self.assertIn("estiramiento", [s["codigo"] for s in out])
        out_en_rango = musculo_detalle._sugerencias(conn, 1, "pecho", DAY, _estado("en_rango"), [], [],
                                                     {"lista": True, "desde": None})
        self.assertNotIn("estiramiento", [s["codigo"] for s in out_en_rango])

    def test_never_more_than_three(self):
        conn = _mkconn(self)
        ejercicios = [{"clave": "bench_press", "peso": 1.0, "ultima_vez": None}]
        out = musculo_detalle._sugerencias(conn, 1, "pecho", DAY, _estado("sobrecargado", series=20.0,
                                                                           base_semanal=8.0),
                                            [], ejercicios, {"lista": True, "desde": None})
        self.assertLessEqual(len(out), 3)


class DiaTurnoTest(unittest.TestCase):
    def test_absent_with_no_shift_rows_at_all(self):
        conn = _mkconn(self)
        self.assertIsNone(musculo_detalle._dia_turno(conn, 1, DAY, None))

    def test_skips_a_night_and_the_day_after_it(self):
        conn = _mkconn(self)
        conn.execute("INSERT INTO shift (person_id, day, kind, code, start_local, end_local, source) "
                     "VALUES (1, ?, 'night', NULL, NULL, NULL, 'manual')", ((DAY + timedelta(1)).isoformat(),))
        conn.commit()
        resultado = musculo_detalle._dia_turno(conn, 1, DAY, None)
        self.assertEqual(resultado, (DAY + timedelta(3)).isoformat())

    def test_respects_the_recovery_floor(self):
        conn = _mkconn(self)
        conn.execute("INSERT INTO shift (person_id, day, kind, code, start_local, end_local, source) "
                     "VALUES (1, ?, 'off', NULL, NULL, NULL, 'manual')", ((DAY + timedelta(1)).isoformat(),))
        conn.commit()
        piso = datetime.combine(DAY + timedelta(3), time(0, 0))
        resultado = musculo_detalle._dia_turno(conn, 1, DAY, piso)
        self.assertEqual(resultado, (DAY + timedelta(3)).isoformat())


# ---- the route: every section present, no leak ------------------------------------------------------

client = TestClient(web.app, follow_redirects=False)


def _reset_db(tc: unittest.TestCase):
    orig = config.DB_PATH
    tc.addCleanup(lambda: setattr(config, "DB_PATH", orig))
    tc.addCleanup(web.app.dependency_overrides.clear)
    config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "ruta.db"
    conn = db.connect()
    tc.addCleanup(conn.close)
    db.ensure_ready(conn)
    return conn


def _use(person_id: int) -> None:
    web.app.dependency_overrides[identity.current_person_id] = (lambda pid=person_id: pid)


def _mk_person(conn, lang: str = "es") -> int:
    cur = conn.execute(
        "INSERT INTO person (display_name, timezone, language) VALUES (?, 'America/Bogota', ?)", ("P", lang))
    conn.commit()
    return cur.lastrowid


class RouteSectionsTest(unittest.TestCase):
    def test_sin_datos_state_renders_every_new_section(self):
        conn = _reset_db(self)
        pid = _mk_person(conn)
        _use(pid)
        r = client.get("/cuerpo/musculo/pecho")
        self.assertEqual(r.status_code, 200)
        self.assertIn("musculo-veredicto", r.text)
        self.assertIn("musculo-tiles", r.text)
        self.assertIn("musculo-sugerencias", r.text)
        self.assertIn("<details>", r.text)
        self.assertNotIn("<details open", r.text)

    def test_every_state_answers_200_with_every_new_section(self):
        casos = {
            "subentrenado": [],
            "sobrecargado": [("a1", DAY - timedelta(weeks=4), 4), ("a2", DAY - timedelta(weeks=2), 4),
                              ("a3", DAY, 4)],
            "recuperando": [("a1", DAY, 1)],
        }
        for estado_deseado, actividades in casos.items():
            with self.subTest(estado_deseado):
                conn = _reset_db(self)
                pid = _mk_person(conn)
                _use(pid)
                for source_id, dia, n in actividades:
                    _actividad(conn, pid, source_id, dia.isoformat(), ["pecho"] * n)
                r = client.get(f"/cuerpo/musculo/pecho?dia={DAY.isoformat()}")
                self.assertEqual(r.status_code, 200, estado_deseado)
                self.assertIn("musculo-veredicto", r.text, estado_deseado)
                self.assertIn("musculo-tiles", r.text, estado_deseado)
                self.assertIn("musculo-sugerencias", r.text, estado_deseado)
                self.assertNotIn("<details open", r.text, estado_deseado)

    def test_a_number_seeded_for_another_person_never_reaches_this_fragment(self):
        conn = _reset_db(self)
        pid1 = _mk_person(conn)
        _actividad_cargada(conn, pid1, "a1", DAY.isoformat(), [_set(reps=77.0, weight_value=777.0)])
        pid2 = _mk_person(conn)
        _use(pid2)
        r = client.get(f"/cuerpo/musculo/pecho?dia={DAY.isoformat()}")
        self.assertEqual(r.status_code, 200)
        self.assertNotIn("777", r.text)
        self.assertNotIn("77", r.text)


# ---- BODY-MUSCULO-FOCO-2: the rolling window and the "last 4 weeks" bars now agree -----------------

class VentanaVsSemanaCalendarioTest(unittest.TestCase):
    """Carlos's own measured bug (browser, 8 Dec) was that the panel mixed a rolling 7-day window
    with a Monday-start calendar week under one "this week" word -- a person trained on the Sunday
    before a Tuesday built exactly that divergence, since the Sunday counted toward the rolling 7
    days but fell in the PREVIOUS calendar week, leaving the chart's own last bar empty.
    BODY-MUSCULO-FOCO-2 fixes this at the source: the bars are rolling 7-day buckets ending today
    too, so the same Sunday session now reaches both figures -- these tests pin the fix, not the
    old bug."""

    def test_the_rolling_window_and_the_last_bar_now_agree(self):
        conn = _mkconn(self)
        domingo = (DAY - timedelta(days=2)).isoformat()  # the Sunday before DAY's Tuesday
        _actividad_cargada(conn, 1, "a1", domingo, [_set()] * 4)
        datos = musculo_detalle.detalle(conn, 1, "pecho", DAY.isoformat(), 7)
        self.assertEqual(datos["estado"]["series"], 4.0)  # the rolling 7-day window sees it
        self.assertEqual(datos["semanas4"][-1]["series"], 4.0)  # the last rolling bucket does too

    def test_the_tile_the_volume_and_the_last_bar_all_name_the_same_window(self):
        conn = _reset_db(self)
        pid = _mk_person(conn)
        _use(pid)
        domingo = (DAY - timedelta(days=2)).isoformat()
        _actividad_cargada(conn, pid, "a1", domingo, [_set()] * 4)
        r = client.get(f"/cuerpo/musculo/pecho?dia={DAY.isoformat()}")
        self.assertEqual(r.status_code, 200)
        texto = r.text
        self.assertIn("Últimos 7 días", texto)  # the tile's own title, and the chart's last-bar label
        self.assertEqual(texto.count("Últimos 7 días"), 2)
        self.assertIn("en los últimos 7 días · promedio", texto)  # the volume line, the same window
        self.assertNotIn("esta semana", texto)  # the rolling window is never called "this week"
        self.assertNotIn("Esta semana (en curso)", texto)  # FOCO-1-M's partial-week label is gone


# ---- giro.js: VISTA_FOCO, static source checks (the suite cannot run a browser) --------------------

class VistaFocoJsStaticTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.js = (ROOT / "body" / "static" / "giro.js").read_text(encoding="utf-8")

    def test_vista_foco_names_every_region_with_a_frame_and_fractions(self):
        inicio = self.js.index("var VISTA_FOCO = {")
        fin = self.js.index("var ZOOM_FOCO")
        bloque = self.js[inicio:fin]
        for clave in _REGIONES:
            m = re.search(r"\b" + re.escape(clave) + r":\s*\[(\d+),\s*([0-9.]+),\s*([0-9.]+)\]", bloque)
            self.assertIsNotNone(m, f"{clave} missing from VISTA_FOCO")
            vista, cx, cy = int(m.group(1)), float(m.group(2)), float(m.group(3))
            self.assertIn(vista, range(16), clave)
            self.assertGreater(cx, 0, clave)
            self.assertLess(cx, 1, clave)
            self.assertGreater(cy, 0, clave)
            self.assertLess(cy, 1, clave)

    def test_calendars_multi_region_path_still_uses_lado_musculo(self):
        self.assertIn("LADO_MUSCULO[r]", self.js)
        self.assertIn("VISTA_LADO[ladoObjetivo]", self.js)

    def test_single_region_highlight_turns_to_its_own_vista_foco(self):
        self.assertIn("if (resaltadas.length === 1 && VISTA_FOCO[resaltadas[0]])", self.js)

    def test_enfocar_and_desenfocar_are_exposed_on_the_track(self):
        self.assertIn("track.__musculoEnfocar = musculoEnfocar;", self.js)
        self.assertIn("track.__musculoDesenfocar = musculoDesenfocar;", self.js)

    def test_zoom_starts_before_the_fetch_same_as_the_highlight(self):
        pos_enfocar = self.js.find("musculoEnfocar(clave);")
        pos_fetch = self.js.find("fetch(url,")
        self.assertNotEqual(pos_enfocar, -1)
        self.assertNotEqual(pos_fetch, -1)
        self.assertLess(pos_enfocar, pos_fetch)

    def test_closing_the_sheet_resets_the_zoom_but_not_the_highlight(self):
        cierre = self.js.find('dialogo.addEventListener("close"')
        self.assertNotEqual(cierre, -1)
        tramo = self.js[cierre:cierre + 200]
        self.assertIn("musculoDesenfocar();", tramo)
        self.assertNotIn("track.__giroLimpiar();", tramo)

    def test_zoom_is_inert_for_drag_and_keyboard(self):
        self.assertIn("if (enfocado) return;", self.js)

    def test_backdrop_tap_closes_the_sheet(self):
        self.assertIn('dialogo.addEventListener("click", function (e) { if (e.target === dialogo) dialogo.close(); });',
                      self.js)


class NumSeriesFormatTest(unittest.TestCase):
    """BODY-MUSCULO-FOCO-1-M fix 3: a whole set count prints with no decimal, a fractional one
    keeps one -- in both languages, since t.num's own thousands/decimal separators differ by
    language but the decimals-or-not choice must not."""

    def test_whole_number_prints_with_no_decimal(self):
        self.assertEqual(cuerpo_musculo._num_series(T("es"), 14.0), "14")
        self.assertEqual(cuerpo_musculo._num_series(T("en"), 14.0), "14")

    def test_fractional_number_keeps_one_decimal(self):
        self.assertEqual(cuerpo_musculo._num_series(T("es"), 3.8), "3,8")
        self.assertEqual(cuerpo_musculo._num_series(T("en"), 3.8), "3.8")

    def test_a_value_that_rounds_to_whole_prints_with_no_decimal(self):
        self.assertEqual(cuerpo_musculo._num_series(T("es"), 13.96), "14")
        self.assertEqual(cuerpo_musculo._num_series(T("en"), 13.96), "14")


class MusculoFocoCssStaticTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.css = (ROOT / "body" / "static" / "body.css").read_text(encoding="utf-8")

    def test_phone_bottom_sheet_breakpoint_present(self):
        self.assertIn("@media (max-width:599.98px){", self.css)

    def test_zoom_blocks_pointer_events(self):
        self.assertIn(".giro-escena.musculo-enfocado{pointer-events:none}", self.css)

    def test_giro_escena_carries_a_transition_for_the_zoom(self):
        inicio = self.css.index(".giro-escena{")
        fin = self.css.index("}", inicio)
        self.assertIn("transition:transform", self.css[inicio:fin])

    def test_giro_escena_marco_clips_the_zoomed_scene(self):
        # BODY-MUSCULO-FOCO-1-M: measured in a browser -- with no clip here the zoomed
        # `.giro-escena` (scale(1.7)) spills past the card and widens the page. The clip sits on
        # this wrapper, never on `.cuerpo3d-track` itself (tests/test_giro.py's own pin on it).
        inicio = self.css.index(".giro-escena-marco{")
        fin = self.css.index("}", inicio)
        regla = self.css[inicio:fin]
        self.assertTrue("overflow:hidden" in regla or "overflow:clip" in regla)

    def test_the_wrapper_never_appears_inside_the_pinned_unclipped_track_rule(self):
        # tests/test_giro.py pins ".cuerpo3d-track" as carrying no clip of its own -- this new
        # wrapper must stay its own standalone selector, never folded into that rule.
        inicio = self.css.index(".cuerpo3d-track{")
        fin = self.css.index("}", inicio)
        self.assertNotIn("overflow", self.css[inicio:fin])


if __name__ == "__main__":
    unittest.main()
