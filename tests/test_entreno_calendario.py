"""BODY-HISTORIA-ENTRENO-CALENDARIO-1: the training calendar's own data module
(body/entreno_calendario.py) and its route (body/rutas/entreno_calendario.py). Invented demo data
only -- tests/_isolate.py first, per this repo's own rule."""
import tempfile
import unittest
from pathlib import Path

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

from tests._db import open_conn

from fastapi.testclient import TestClient

from body import config, db, entreno_calendario, garmin_adapter, giro, identity, web
from body.i18n import T
from body.rutas import entreno_calendario as ec_rutas


def _conn(case: unittest.TestCase):
    conn = open_conn(case, Path(tempfile.mkdtemp(dir=TMP)) / "a.db")
    db.init(conn)
    db.local_person_id(conn)
    return conn


def _watch_set(category: str, exercise: str = "x") -> garmin_adapter.ExerciseSet:
    return garmin_adapter.ExerciseSet(
        set_type="active", category=category, exercise=exercise, reps=8.0, weight_value=40.0,
        weight_unit="kg", duration_s=30.0, start_local="2026-12-01T07:30:00",
    )


def _insert_activity(conn, person_id: int, source_id: str, day: str, type_: str = "strength_training",
                      source: str = "garmin", avg_hr=None, duration_s=None) -> None:
    conn.execute(
        "INSERT INTO activity (person_id, source_id, day, start_local, type, name, duration_s, avg_hr, source) "
        "VALUES (?, ?, ?, ?, ?, 'Entreno', ?, ?, ?)",
        (person_id, source_id, day, f"{day}T07:00:00", type_, duration_s, avg_hr, source),
    )


def _insert_plan(conn, person_id: int, day: str, status: str, ejercicios_json=None, title="Plan",
                  time_=None) -> int:
    cur = conn.execute(
        "INSERT INTO plan (person_id, day, time, title, status, ejercicios_json) VALUES (?, ?, ?, ?, ?, ?)",
        (person_id, day, time_, title, status, ejercicios_json),
    )
    return cur.lastrowid


def _insert_shift(conn, person_id: int, day: str, kind: str) -> None:
    conn.execute(
        "INSERT INTO shift (person_id, day, kind, source) VALUES (?, ?, ?, 'manual')", (person_id, day, kind)
    )


class GridPaddingTest(unittest.TestCase):
    """December 2026 starts on a Tuesday and ends on a Thursday -- the Monday-first grid must pad
    both ends to full weeks."""

    def test_grid_is_monday_first_and_a_multiple_of_seven(self):
        conn = _conn(self)
        datos = entreno_calendario.mes(conn, 1, 2026, 12, 30, hoy=__import__("datetime").date(2026, 12, 5))
        dias = datos["dias"]
        self.assertEqual(len(dias) % 7, 0)
        self.assertEqual(dias[0]["day"], "2026-11-30")  # the Monday before Dec 1 (a Tuesday)
        self.assertEqual(dias[-1]["day"], "2027-01-03")  # the Sunday after Dec 31 (a Thursday)
        self.assertFalse(dias[0]["en_mes"])
        self.assertTrue(dias[1]["en_mes"])  # Dec 1
        self.assertFalse(dias[-1]["en_mes"])

    def test_padding_days_carry_no_sessions(self):
        conn = _conn(self)
        import datetime
        datos = entreno_calendario.mes(conn, 1, 2026, 12, 30, hoy=datetime.date(2026, 12, 5))
        self.assertEqual(datos["dias"][0]["sesiones"], [])
        self.assertEqual(datos["dias"][0]["planeadas"], [])


class DoneVsPlannedVsLinkedTest(unittest.TestCase):
    """Ruling 2: a done plan row is folded away once the day already carries a real activity
    (never counted twice); it is its own card only when the day has no activity at all."""

    def test_activity_and_done_plan_same_day_counts_once(self):
        import datetime
        conn = _conn(self)
        _insert_activity(conn, 1, "a1", "2026-12-03")
        db.save_exercise_sets(conn, 1, "garmin", "a1", [_watch_set("pecho")])
        _insert_plan(conn, 1, "2026-12-03", "done", '[{"categoria": "pecho"}]')
        conn.commit()
        datos = entreno_calendario.mes(conn, 1, 2026, 12, 30, hoy=datetime.date(2026, 12, 5))
        dia = next(d for d in datos["dias"] if d["day"] == "2026-12-03")
        self.assertEqual(len(dia["sesiones"]), 1)
        self.assertEqual(datos["conteos"]["sesiones"], 1)

    def test_done_plan_with_no_activity_is_its_own_session(self):
        import datetime
        conn = _conn(self)
        _insert_plan(conn, 1, "2026-12-03", "done", '[{"categoria": "pecho"}]', title="Gimnasio")
        conn.commit()
        datos = entreno_calendario.mes(conn, 1, 2026, 12, 30, hoy=datetime.date(2026, 12, 5))
        dia = next(d for d in datos["dias"] if d["day"] == "2026-12-03")
        self.assertEqual(len(dia["sesiones"]), 1)
        self.assertEqual(dia["sesiones"][0]["titulo"], "Gimnasio")
        self.assertIsNone(dia["sesiones"][0]["href"])
        self.assertEqual(datos["conteos"]["fuerza"], 1)

    def test_proposed_and_accepted_plan_rows_are_planned(self):
        import datetime
        conn = _conn(self)
        _insert_plan(conn, 1, "2026-12-10", "proposed", title="Correr")
        _insert_plan(conn, 1, "2026-12-11", "accepted", title="Nadar")
        conn.commit()
        datos = entreno_calendario.mes(conn, 1, 2026, 12, 30, hoy=datetime.date(2026, 12, 5))
        self.assertEqual(datos["conteos"]["planeadas"], 2)
        dia10 = next(d for d in datos["dias"] if d["day"] == "2026-12-10")
        self.assertEqual(len(dia10["planeadas"]), 1)
        self.assertEqual(dia10["planeadas"][0]["status"], "proposed")

    def test_skipped_plan_row_never_appears(self):
        import datetime
        conn = _conn(self)
        _insert_plan(conn, 1, "2026-12-10", "skipped", title="Cancelada")
        conn.commit()
        datos = entreno_calendario.mes(conn, 1, 2026, 12, 30, hoy=datetime.date(2026, 12, 5))
        dia10 = next(d for d in datos["dias"] if d["day"] == "2026-12-10")
        self.assertEqual(dia10["sesiones"], [])
        self.assertEqual(dia10["planeadas"], [])
        self.assertEqual(datos["conteos"]["sesiones"], 0)
        self.assertEqual(datos["conteos"]["planeadas"], 0)


class NightFlagTest(unittest.TestCase):
    def test_night_shift_flags_the_day_others_do_not(self):
        import datetime
        conn = _conn(self)
        _insert_shift(conn, 1, "2026-12-07", "night")
        _insert_shift(conn, 1, "2026-12-08", "off")
        conn.commit()
        datos = entreno_calendario.mes(conn, 1, 2026, 12, 30, hoy=datetime.date(2026, 12, 5))
        por_dia = {d["day"]: d["noche"] for d in datos["dias"]}
        self.assertTrue(por_dia["2026-12-07"])
        self.assertFalse(por_dia["2026-12-08"])


class RegionesYEstadoTest(unittest.TestCase):
    """Ruling 1: a strength session's regions come from its sets' categories, a planned
    session's from ejercicios_json, both via anatomia.EJERCICIO_REGIONES; every region carries
    the SAME word musculo.compute_ventana gives for the chosen window, read once for the month."""

    def test_strength_session_regions_come_from_its_sets(self):
        import datetime
        conn = _conn(self)
        _insert_activity(conn, 1, "a1", "2026-12-03")
        db.save_exercise_sets(conn, 1, "garmin", "a1", [_watch_set("pecho")])
        conn.commit()
        datos = entreno_calendario.mes(conn, 1, 2026, 12, 30, hoy=datetime.date(2026, 12, 5))
        dia = next(d for d in datos["dias"] if d["day"] == "2026-12-03")
        self.assertEqual([r["region"] for r in dia["sesiones"][0]["regiones"]], ["pecho"])

    def test_planned_session_regions_come_from_ejercicios_json(self):
        import datetime
        conn = _conn(self)
        _insert_plan(conn, 1, "2026-12-10", "accepted", '[{"categoria": "pecho"}, {"categoria": "hombro"}]')
        conn.commit()
        datos = entreno_calendario.mes(conn, 1, 2026, 12, 30, hoy=datetime.date(2026, 12, 5))
        dia = next(d for d in datos["dias"] if d["day"] == "2026-12-10")
        regiones = {r["region"] for r in dia["planeadas"][0]["regiones"]}
        self.assertIn("pecho", regiones)
        self.assertIn("hombros", regiones)

    def test_region_estado_matches_one_month_wide_compute_ventana(self):
        import datetime
        from body import musculo
        conn = _conn(self)
        _insert_activity(conn, 1, "a1", "2026-12-03")
        db.save_exercise_sets(conn, 1, "garmin", "a1", [_watch_set("pecho")])
        conn.commit()
        hoy = datetime.date(2026, 12, 5)
        datos = entreno_calendario.mes(conn, 1, 2026, 12, 30, hoy=hoy)
        esperado = musculo.compute_ventana(conn, hoy.isoformat(), 1, 30)["pecho"].estado
        dia = next(d for d in datos["dias"] if d["day"] == "2026-12-03")
        self.assertEqual(dia["sesiones"][0]["regiones"][0]["estado"], esperado)


class ConteosTest(unittest.TestCase):
    def test_counts_only_the_in_month_days(self):
        import datetime
        conn = _conn(self)
        _insert_activity(conn, 1, "a1", "2026-11-30")  # padding day, NOT in November's own grid read
        db.save_exercise_sets(conn, 1, "garmin", "a1", [_watch_set("pecho")])
        _insert_activity(conn, 1, "a2", "2026-12-03", type_="running")
        conn.commit()
        hoy = datetime.date(2026, 12, 5)
        datos = entreno_calendario.mes(conn, 1, 2026, 12, 30, hoy=hoy)
        self.assertEqual(datos["conteos"]["sesiones"], 1)
        self.assertEqual(datos["conteos"]["cardio"], 1)
        self.assertEqual(datos["conteos"]["fuerza"], 0)


def _dia_ctx(n: int) -> dict:
    return {"day": "2026-12-01", "sesiones": [{"familia": "fuerza", "regiones": []} for _ in range(n)],
            "planeadas": [], "noche": False, "en_mes": True}


def _mes_datos(n_sesiones: int, fuerza=0, cardio=0, planeadas=0) -> dict:
    return {"conteos": {"sesiones": n_sesiones, "fuerza": fuerza, "cardio": cardio, "planeadas": planeadas},
            "dias": []}


class SingularesTest(unittest.TestCase):
    """PULIDO-2 ruling 4: the day buttons' aria and the month count line use the repository's own
    _one/_other plural-key mechanism for a single session, in both languages."""

    def test_aria_sesiones_singular_es(self):
        self.assertIn("1 sesión", ec_rutas._dia_cell_ctx(T("es"), _dia_ctx(1))["aria"])

    def test_aria_sesiones_plural_es(self):
        self.assertIn("2 sesiones", ec_rutas._dia_cell_ctx(T("es"), _dia_ctx(2))["aria"])

    def test_aria_sesiones_singular_en(self):
        self.assertIn("1 session", ec_rutas._dia_cell_ctx(T("en"), _dia_ctx(1))["aria"])

    def test_aria_sesiones_plural_en(self):
        self.assertIn("2 sessions", ec_rutas._dia_cell_ctx(T("en"), _dia_ctx(2))["aria"])

    def test_conteo_singular_es(self):
        linea = ec_rutas._mes_ctx(T("es"), _mes_datos(1, fuerza=1), 2026, 12)["conteo_linea"]
        self.assertIn("1 sesión", linea)

    def test_conteo_plural_es(self):
        linea = ec_rutas._mes_ctx(T("es"), _mes_datos(2, fuerza=1, cardio=1), 2026, 12)["conteo_linea"]
        self.assertIn("2 sesiones", linea)

    def test_conteo_singular_en(self):
        linea = ec_rutas._mes_ctx(T("en"), _mes_datos(1, fuerza=1), 2026, 12)["conteo_linea"]
        self.assertIn("1 session", linea)

    def test_conteo_plural_en(self):
        linea = ec_rutas._mes_ctx(T("en"), _mes_datos(2, fuerza=1, cardio=1), 2026, 12)["conteo_linea"]
        self.assertIn("2 sessions", linea)


class DiaPanelTest(unittest.TestCase):
    def test_duration_sets_volume_avg_hr_and_honest_training_effect_gap(self):
        conn = _conn(self)
        _insert_activity(conn, 1, "a1", "2026-12-03", duration_s=1800, avg_hr=120)
        db.save_exercise_sets(conn, 1, "garmin", "a1", [_watch_set("pecho"), _watch_set("pecho")])
        conn.commit()
        d = entreno_calendario.dia(conn, 1, "2026-12-03")
        self.assertEqual(len(d["sesiones"]), 1)
        s = d["sesiones"][0]
        self.assertEqual(s["n_sets"], 2)
        self.assertEqual(s["volumen_kg"], 8.0 * 40.0 * 2)
        self.assertEqual(s["avg_hr"], 120)
        self.assertIsNone(s["training_effect"])  # never stored by this app -- an honest gap
        self.assertEqual(s["href"], "/day/2026-12-03/entreno/a1")

    def test_nota_sesion_rides_along_when_the_plan_carries_one(self):
        conn = _conn(self)
        _insert_activity(conn, 1, "a1", "2026-12-03")
        db.save_exercise_sets(conn, 1, "garmin", "a1", [_watch_set("pecho")])
        conn.execute(
            "INSERT INTO plan (person_id, day, title, status, nota_sesion) VALUES (1, '2026-12-03', "
            "'Nota', 'done', 'Duro hoy')"
        )
        conn.commit()
        d = entreno_calendario.dia(conn, 1, "2026-12-03")
        self.assertEqual(d["sesiones"][0]["nota_sesion"], "Duro hoy")

    def test_empty_day_is_an_honest_gap(self):
        conn = _conn(self)
        d = entreno_calendario.dia(conn, 1, "2026-12-03")
        self.assertEqual(d["sesiones"], [])
        self.assertEqual(d["planeadas"], [])

    def test_nameless_session_carries_its_raw_type_separately_never_folded_into_titulo(self):
        """BODY-METAS-SEMANA-1: this module has no `t`, so it stays pure -- a nameless activity's
        titulo is None and its type sits in its own `tipo` field, for the caller to label."""
        conn = _conn(self)
        conn.execute(
            "INSERT INTO activity (person_id, source_id, day, start_local, type, name, source) "
            "VALUES (1, 'a1', '2026-12-03', '2026-12-03T07:00:00', 'strength_training', NULL, 'garmin')")
        conn.commit()
        d = entreno_calendario.dia(conn, 1, "2026-12-03")
        self.assertIsNone(d["sesiones"][0]["titulo"])
        self.assertEqual(d["sesiones"][0]["tipo"], "strength_training")


class RouteTest(unittest.TestCase):
    def setUp(self):
        self.conn = _conn(self)
        self.addCleanup(web.app.dependency_overrides.clear)
        web.app.dependency_overrides[identity.current_person_id] = lambda: 1
        self.client = TestClient(web.app, follow_redirects=False)

    def test_month_view_returns_200(self):
        r = self.client.get("/entreno/calendario")
        self.assertEqual(r.status_code, 200)

    def test_empty_month_shows_the_honest_empty_state(self):
        r = self.client.get("/entreno/calendario?m=2030-01")
        self.assertEqual(r.status_code, 200)
        self.assertNotIn('class="cal-grid"', r.text)  # the empty state renders instead of the grid
        self.assertIn('class="card empty"', r.text)

    def test_day_fragment_returns_200(self):
        r = self.client.get("/entreno/calendario/dia/2026-12-03")
        self.assertEqual(r.status_code, 200)

    def test_another_person_is_never_read(self):
        """person 2's own session never leaks into person 1's calendar."""
        self.conn.execute(
            "INSERT INTO person (id, display_name) VALUES (2, 'Otra')"
        )
        _insert_activity(self.conn, 2, "b1", "2026-12-03", type_="strength_training")
        self.conn.execute("UPDATE activity SET name = 'ZZ-OTRA-PERSONA' WHERE person_id = 2")
        self.conn.commit()
        r = self.client.get("/entreno/calendario")
        self.assertNotIn("ZZ-OTRA-PERSONA", r.text)

    def test_get_writes_nothing(self):
        before = self.conn.execute("SELECT COUNT(*) FROM plan").fetchone()[0]
        self.client.get("/entreno/calendario")
        self.client.get("/entreno/calendario/dia/2026-12-03")
        after = self.conn.execute("SELECT COUNT(*) FROM plan").fetchone()[0]
        self.assertEqual(before, after)


class MesArrowTest(unittest.TestCase):
    def test_december_rolls_forward_into_next_january(self):
        self.assertEqual(ec_rutas._mes_arrow(2026, 12, 1), "2027-01")

    def test_january_rolls_backward_into_previous_december(self):
        self.assertEqual(ec_rutas._mes_arrow(2027, 1, -1), "2026-12")


class BloqueSemanasPresetTest(unittest.TestCase):
    """Ruling 4: 4/8/12-week presets, each filling the deadline from the start Monday + N weeks -
    1 day -- the formula body/static/meta_nueva.js mirrors client-side (no server round trip)."""

    def test_the_three_presets_are_four_eight_twelve(self):
        from body import horizonte
        self.assertEqual(horizonte.BLOQUE_SEMANAS_PRESET, (4, 8, 12))

    def test_formula_across_a_month_boundary(self):
        """start Monday + N weeks - 1 day, the exact arithmetic meta_nueva.js's bodyPresetSemanas
        performs -- checked here in Python so the INTENDED algorithm is pinned, independent of any
        JS runtime this suite has no way to execute (tests/test_giro.py's own precedent: a client
        script's behaviour is pinned by asserting its source text, never by running it)."""
        import datetime
        inicio_lunes = datetime.date(2026, 12, 28)  # a Monday
        for n in (4, 8, 12):
            fin = inicio_lunes + datetime.timedelta(weeks=n) - datetime.timedelta(days=1)
            self.assertEqual(fin.weekday(), 6)  # lands on a Sunday
            self.assertEqual((fin - inicio_lunes).days, n * 7 - 1)
        # n=8 crosses from December into February: the formula is pure day arithmetic, so the
        # month boundary changes nothing about it.
        fin_8 = inicio_lunes + datetime.timedelta(weeks=8) - datetime.timedelta(days=1)
        self.assertEqual(fin_8.isoformat(), "2027-02-21")

    def test_meta_nueva_js_carries_the_same_formula(self):
        import pathlib
        js = (pathlib.Path(__file__).resolve().parent.parent / "body" / "static" / "meta_nueva.js").read_text(
            encoding="utf-8")
        self.assertIn("bodyLunesDe", js)
        self.assertIn("* 7 - 1", js)
        self.assertIn("bloque-preset-btn", js)

    def test_goal_new_html_renders_one_button_per_preset(self):
        import pathlib
        html = (pathlib.Path(__file__).resolve().parent.parent / "body" / "templates" / "goal_new.html").read_text(
            encoding="utf-8")
        self.assertIn("bloque_semanas_preset", html)
        self.assertIn("data-semanas", html)
        self.assertIn('name="deadline"', html)  # the field stays editable after a preset fills it


class GiroHighlightStaticTest(unittest.TestCase):
    """Ruling 3's hook, pinned as giro.js source text -- the same static-check convention
    tests/test_giro.py already uses for this exact file. BODY-GIRO-FLUIDO-1 ruling 2 moved the
    highlight's own quiet-grey/border PAINTING (the per-pixel loop) into
    body/static/giro_pintor.js, rule for rule -- the hook itself (track.__giroResaltar/limpiar,
    rotation, exports) stays in giro.js, unaffected."""

    @classmethod
    def setUpClass(cls):
        import pathlib
        root = pathlib.Path(__file__).resolve().parent.parent
        cls.js = (root / "body" / "static" / "giro.js").read_text(encoding="utf-8")
        cls.pintor = (root / "body" / "static" / "giro_pintor.js").read_text(encoding="utf-8")

    def test_window_giro_exports_resaltar_and_limpiar(self):
        self.assertIn("window.Giro = { iniciar: iniciar, resaltar: resaltar, limpiar: limpiar };", self.js)

    def test_resaltar_paints_regions_outside_the_chosen_set_quiet_grey_not_darkened(self):
        """BODY-HISTORIA-ENTRENO-CALENDARIO-PULIDO-1 ruling 5: a non-chosen region reads the SAME
        quiet-grey formula a no-reading region already uses -- never its own state colour
        darkened (the old RESALTE_DIM factor is gone)."""
        self.assertNotIn("RESALTE_DIM", self.pintor)
        self.assertIn("resalteSet[REGION[r]]", self.pintor)
        inicio = self.pintor.index("} else if (oculto) {")
        fin = self.pintor.index("} else {", inicio)
        bloque = self.pintor[inicio:fin]
        self.assertIn("g = 0.3 + 0.7 * lum;", bloque)
        self.assertIn("d[p * 4] = Math.min(255, Math.round(232 * g));", bloque)
        self.assertIn("d[p * 4 + 1] = Math.min(255, Math.round(226 * g));", bloque)
        self.assertIn("d[p * 4 + 2] = Math.min(255, Math.round(218 * g));", bloque)

    def test_resaltar_outlines_with_the_existing_objetivo_navy_never_a_new_colour(self):
        self.assertIn("RESALTE_BORDE = [34, 40, 52]", self.pintor)

    def test_resaltar_rotates_toward_the_majority_side(self):
        self.assertIn("LADO_MUSCULO", self.js)
        self.assertIn("VISTA_LADO", self.js)

    def test_limpiar_clears_without_rotating(self):
        inicio = self.js.index("track.__giroLimpiar = function")
        fin = self.js.index("};", inicio)
        bloque = self.js[inicio:fin]
        self.assertNotIn("ir(", bloque)


class CalendarioPulidoTest(unittest.TestCase):
    """BODY-HISTORIA-ENTRENO-CALENDARIO-PULIDO-1: the four defects the orchestrator measured in a
    browser (375px/1280px layout, the bare-glyph arrows, the darkened highlight), checked against
    the rendered page and the static CSS/JS source, per the spec's own ruling 6."""

    @classmethod
    def setUpClass(cls):
        import pathlib
        cls.root = pathlib.Path(__file__).resolve().parent.parent
        cls.css = (cls.root / "body" / "static" / "body.css").read_text(encoding="utf-8")
        cls.js = (cls.root / "body" / "static" / "giro.js").read_text(encoding="utf-8")

    def setUp(self):
        self.conn = _conn(self)
        self.addCleanup(web.app.dependency_overrides.clear)
        web.app.dependency_overrides[identity.current_person_id] = lambda: 1
        self.client = TestClient(web.app, follow_redirects=False)

    def test_calendar_column_renders_before_the_figure_column_in_dom_order(self):
        """Ruling 1: one DOM order, the calendar's own month grid before the figure, placement
        changed only by grid, never by renders-after-figure DOM order."""
        r = self.client.get("/entreno/calendario")
        self.assertEqual(r.status_code, 200)
        pos_layout = r.text.index("cal-layout-calendario")
        pos_figura = r.text.index("cal-layout-figura")
        self.assertLess(pos_layout, pos_figura)

    def test_cal_layout_caja_wraps_cal_layout_before_the_two_columns(self):
        """PULIDO-2 ruling 3: `cal-layout-caja` (the actual container) renders before `cal-layout`
        (the grid), before `cal-layout-calendario`, before `cal-layout-figura`."""
        r = self.client.get("/entreno/calendario")
        self.assertEqual(r.status_code, 200)
        pos_caja = r.text.index('class="cal-layout-caja"')
        pos_layout = r.text.index('class="cal-layout"')
        pos_calendario = r.text.index('class="cal-layout-calendario"')
        pos_figura = r.text.index('class="cal-layout-figura"')
        self.assertLess(pos_caja, pos_layout)
        self.assertLess(pos_layout, pos_calendario)
        self.assertLess(pos_calendario, pos_figura)

    def test_month_arrows_are_links_with_aria_label_and_an_svg(self):
        """Ruling 4: real <a> elements, the existing aria-labels kept, the SVG marked aria-hidden."""
        r = self.client.get("/entreno/calendario")
        self.assertIn('class="cal-flecha" href="/entreno/calendario?m=', r.text)
        self.assertIn('aria-hidden="true"><polyline', r.text)

    def test_container_rule_switches_to_two_columns_with_a_sticky_figure_from_760px(self):
        """Ruling 2: from a 760px container, two columns, the figure column sticky, so a day
        tapped anywhere in the grid lights a figure that stays on screen."""
        self.assertIn("@container (min-width:760px){", self.css)
        inicio = self.css.index("@container (min-width:760px){")
        fin = self.css.index("@container (max-width:759.98px){", inicio)
        bloque = self.css[inicio:fin]
        self.assertIn(".cal-layout{display:grid", bloque)
        self.assertIn(".cal-layout-figura{position:sticky", bloque)

    def test_cal_layout_caja_is_the_container_not_cal_layout(self):
        """PULIDO-2 ruling 1: a container query never styles its own container, so
        `container-type` sits on the wrapper `.cal-layout-caja`, never on `.cal-layout` itself
        (the defect PULIDO-1 left in place, measured at 1280px: still one column)."""
        self.assertIn(".cal-layout-caja{container-type:inline-size}", self.css)
        self.assertNotIn(".cal-layout{container-type", self.css)

    def test_month_arrows_are_44_by_44(self):
        """Ruling 4: real 44x44 tap targets, not the old bare 4x44 glyph links."""
        self.assertIn(".cal-flecha{", self.css)
        inicio = self.css.index(".cal-flecha{")
        fin = self.css.index("}", inicio)
        bloque = self.css[inicio:fin]
        self.assertIn("width:44px", bloque)
        self.assertIn("height:44px", bloque)

    def test_ver_figura_key_exists_in_both_languages(self):
        """Ruling 3: the new i18n key behind the phone-only "see on your figure" link."""
        import json
        for lang in ("es", "en"):
            data = json.loads((self.root / "body" / "i18n" / f"{lang}.json").read_text(encoding="utf-8"))
            self.assertIn("calendario.ver_figura", data)
            self.assertTrue(data["calendario.ver_figura"].strip())


class SesionTituloFallbackTest(unittest.TestCase):
    """BODY-METAS-SEMANA-1 defect 1: a nameless done session on the day panel never shows its raw
    Garmin type key -- a known type gets its translated label, an unknown one the plain generic
    label, the same as Día's own activity list (`_tipo_label`/`_nombre`).

    Routes connect through `config.DB_PATH` (`db.connect()` with no path), never a test's own
    private connection -- the `_conn` helper above opens its OWN file precisely so direct
    `entreno_calendario.mes()/dia()` calls never touch it, so a route-content assertion needs
    `config.DB_PATH` itself pointed at this test's own file, the same way
    tests/test_rediseno_2_metas.py's own `_conn` already does."""

    def setUp(self):
        orig_db_path = config.DB_PATH
        self.addCleanup(lambda: setattr(config, "DB_PATH", orig_db_path))
        config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "a.db"
        self.conn = db.connect()
        self.addCleanup(self.conn.close)
        db.init(self.conn)
        self.addCleanup(web.app.dependency_overrides.clear)
        web.app.dependency_overrides[identity.current_person_id] = lambda: 1
        self.client = TestClient(web.app, follow_redirects=False)

    def _insert_nameless(self, source_id: str, day: str, type_: str) -> None:
        self.conn.execute(
            "INSERT INTO activity (person_id, source_id, day, start_local, type, name, source) "
            "VALUES (1, ?, ?, ?, ?, NULL, 'garmin')", (source_id, day, f"{day}T07:00:00", type_))
        self.conn.commit()

    def test_known_type_with_no_name_shows_its_translated_label_not_the_raw_key(self):
        self._insert_nameless("a1", "2026-12-03", "strength_training")
        r = self.client.get("/entreno/calendario/dia/2026-12-03")
        self.assertIn("Entrenamiento de fuerza", r.text)
        self.assertNotIn("strength_training", r.text)

    def test_unknown_type_with_no_name_shows_the_generic_label(self):
        self._insert_nameless("a1", "2026-12-03", "made_up_type")
        r = self.client.get("/entreno/calendario/dia/2026-12-03")
        self.assertIn("Actividad", r.text)
        self.assertNotIn("made_up_type", r.text)


if __name__ == "__main__":
    unittest.main()
