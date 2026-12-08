"""BODY-MUSCULO-DETALLE-1: the muscle detail pop-up -- body/musculo_detalle.py's own data
(estado, 8-week history, the exercises that train a region with the person's own last time, a
stretch catalogue, one suggestion code), the read-only fragment route body/rutas/cuerpo_musculo.py
serves, and the static checks on the dialog markup and giro.js's own tap-to-fetch wiring. Invented
demo data only.
"""
from __future__ import annotations

import re
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

from fastapi.testclient import TestClient

from tests._db import open_conn

from body import anatomia, config, db, garmin_adapter, goals, identity, musculo, musculo_detalle, web
from body.i18n import T

ROOT = Path(__file__).resolve().parent.parent

DAY = date(2027, 6, 15)  # a Tuesday, far from any real calendar concern


def _mkconn(case: unittest.TestCase):
    conn = open_conn(case, Path(tempfile.mkdtemp(dir=TMP)) / "t.db")
    db.init(conn)
    return conn


def _set(category="pecho", exercise="press", reps=8.0, weight_value=50.0):
    return garmin_adapter.ExerciseSet(
        set_type="active", category=category, exercise=exercise, reps=reps, weight_value=weight_value,
        weight_unit="kg", duration_s=30.0, start_local="2027-01-01T07:00:00")


def _actividad(conn, person_id, source_id, day, categorias, start_local=None):
    conn.execute(
        "INSERT INTO activity (person_id, source_id, day, start_local, type, name, source) "
        "VALUES (?, ?, ?, ?, 'strength_training', NULL, 'garmin')",
        (person_id, source_id, day, start_local or f"{day}T07:00:00"))
    conn.commit()
    db.save_exercise_sets(conn, person_id, "garmin", source_id, [_set(category=c) for c in categorias])
    conn.commit()


class DetalleRegionDesconocidaTest(unittest.TestCase):
    def test_unknown_region_gives_none(self):
        conn = _mkconn(self)
        self.assertIsNone(musculo_detalle.detalle(conn, 1, "no-existe", DAY.isoformat(), 7))

    def test_an_organ_like_key_is_also_unknown(self):
        # BODY-GIRO-SISTEMAS-1 ruling 5: REGIONES is muscle-only now -- corazon/cerebro are gone.
        conn = _mkconn(self)
        self.assertIsNone(musculo_detalle.detalle(conn, 1, "corazon", DAY.isoformat(), 7))


class DetalleEstadoTest(unittest.TestCase):
    """Ruling 1: `estado` is read whole from musculo.compute/compute_ventana, never a second
    formula -- proven by equality with a direct call, for every one of dias in (7, 30, 90)."""

    def test_estado_matches_compute_for_seven_days(self):
        conn = _mkconn(self)
        _actividad(conn, 1, "a1", (DAY - timedelta(1)).isoformat(), ["pecho"] * 3)
        esperado = musculo.compute(conn, DAY.isoformat(), 1)["pecho"]
        datos = musculo_detalle.detalle(conn, 1, "pecho", DAY.isoformat(), 7)
        self.assertEqual(datos["estado"]["estado"], esperado.estado)
        self.assertEqual(datos["estado"]["series"], esperado.series_7d)
        self.assertEqual(datos["estado"]["base_semanal"], esperado.base_semanal)
        self.assertEqual(datos["estado"]["objetivo_series"], esperado.objetivo_series)
        self.assertEqual(datos["estado"]["base_tipo"], esperado.base_tipo)
        self.assertEqual(datos["estado"]["dias_desde_ultima"], esperado.dias_desde_ultima)

    def test_estado_matches_compute_ventana_for_thirty_and_ninety_days(self):
        conn = _mkconn(self)
        _actividad(conn, 1, "a1", (DAY - timedelta(1)).isoformat(), ["pecho"] * 3)
        for dias in (30, 90):
            esperado = musculo.compute_ventana(conn, DAY.isoformat(), 1, dias)["pecho"]
            datos = musculo_detalle.detalle(conn, 1, "pecho", DAY.isoformat(), dias)
            self.assertEqual(datos["estado"]["estado"], esperado.estado, dias)
            self.assertEqual(datos["estado"]["series"], esperado.series_7d, dias)

    def test_no_training_anywhere_gives_sin_datos(self):
        conn = _mkconn(self)
        datos = musculo_detalle.detalle(conn, 1, "cuadriceps", DAY.isoformat(), 7)
        self.assertEqual(datos["estado"]["estado"], "sin_datos")
        self.assertEqual(datos["sugerencia"], "registrar")


class HistoriaTest(unittest.TestCase):
    """BODY-MUSCULO-FOCO-2: 8 rolling 7-day buckets ending at `dia` (never a Monday-start calendar
    week -- every window on the panel ends today), oldest first, a bucket with no sets kept as 0
    (never dropped), plus the block target as a flat reference line when one exists."""

    def test_eight_buckets_oldest_first_zero_buckets_kept(self):
        conn = _mkconn(self)
        ayer = DAY - timedelta(days=1)
        _actividad(conn, 1, "a1", ayer.isoformat(), ["pecho"] * 4)
        datos = musculo_detalle.detalle(conn, 1, "pecho", DAY.isoformat(), 7)
        semanas = datos["historia"]["semanas"]
        self.assertEqual(len(semanas), 8)
        self.assertEqual(semanas[0]["semana"], (DAY - timedelta(days=55)).isoformat())
        self.assertEqual(semanas[-1]["semana"], (DAY - timedelta(days=6)).isoformat())
        self.assertEqual(semanas[-1]["series"], 4)
        for s in semanas[:-1]:
            self.assertEqual(s["series"], 0, s)

    def test_no_training_anywhere_gives_every_week_zero(self):
        conn = _mkconn(self)
        datos = musculo_detalle.detalle(conn, 1, "pecho", DAY.isoformat(), 7)
        self.assertTrue(all(s["series"] == 0 for s in datos["historia"]["semanas"]))
        self.assertIsNone(datos["historia"]["objetivo"])

    def test_target_line_present_when_a_block_target_applies(self):
        conn = _mkconn(self)
        hoy_iso = DAY.isoformat()
        deadline = (DAY + timedelta(60)).isoformat()
        gid = goals.propose(conn, 1, "ZZ-HORIZONTE", hoy_iso, kind="milestone", deadline=deadline)
        goals.activate(conn, gid)
        db.escribir_meta_musculo(conn, 1, gid, "pecho", 10)
        conn.commit()
        datos = musculo_detalle.detalle(conn, 1, "pecho", hoy_iso, 7)
        self.assertEqual(datos["estado"]["objetivo_series"], 10)
        self.assertEqual(datos["historia"]["objetivo"], 10)


class EjerciciosInversionTest(unittest.TestCase):
    """Ruling 1: the inverse of anatomia.EJERCICIO_REGIONES for a region -- main (1.0) movers
    before secondary (0.5) ones, with the person's own last time doing each (one batched read)."""

    def test_main_movers_come_before_secondary_ones(self):
        conn = _mkconn(self)
        datos = musculo_detalle.detalle(conn, 1, "trapecio", DAY.isoformat(), 7)
        pesos = [e["peso"] for e in datos["ejercicios"]]
        self.assertEqual(pesos, sorted(pesos, reverse=True))
        claves = [e["clave"] for e in datos["ejercicios"]]
        self.assertIn("shrug", claves)
        self.assertIn("carry", claves)
        self.assertLess(claves.index("shrug"), claves.index("carry"))

    def test_a_region_with_no_mapped_exercise_gives_an_empty_list(self):
        # cuello/tibiales name no entry in anatomia.EJERCICIO_REGIONES at all (measured).
        conn = _mkconn(self)
        datos = musculo_detalle.detalle(conn, 1, "cuello", DAY.isoformat(), 7)
        self.assertEqual(datos["ejercicios"], [])

    def test_last_time_reads_the_persons_own_most_recent_matching_set(self):
        conn = _mkconn(self)
        _actividad(conn, 1, "a1", "2027-01-10", ["pecho"])
        _actividad(conn, 1, "a2", "2027-03-05", ["pecho"])
        datos = musculo_detalle.detalle(conn, 1, "pecho", DAY.isoformat(), 7)
        por_clave = {e["clave"]: e["ultima_vez"] for e in datos["ejercicios"]}
        self.assertEqual(por_clave["pecho"], "2027-03-05")

    def test_an_exercise_never_done_reads_none(self):
        conn = _mkconn(self)
        datos = musculo_detalle.detalle(conn, 1, "pecho", DAY.isoformat(), 7)
        por_clave = {e["clave"]: e["ultima_vez"] for e in datos["ejercicios"]}
        self.assertIsNone(por_clave["bench_press"])

    def test_another_persons_sets_never_leak_into_last_time(self):
        conn = _mkconn(self)
        conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'Otra')")
        conn.commit()
        _actividad(conn, 2, "a1", "2027-03-05", ["pecho"])
        datos = musculo_detalle.detalle(conn, 1, "pecho", DAY.isoformat(), 7)
        por_clave = {e["clave"]: e["ultima_vez"] for e in datos["ejercicios"]}
        self.assertIsNone(por_clave["pecho"])


class EstiramientosTest(unittest.TestCase):
    def test_every_muscle_region_has_at_least_one_stretch(self):
        conn = _mkconn(self)
        for r in anatomia.REGIONES:
            datos = musculo_detalle.detalle(conn, 1, r["clave"], DAY.isoformat(), 7)
            self.assertGreaterEqual(len(datos["estiramientos"]), 1, r["clave"])


class SugerenciaTest(unittest.TestCase):
    """Ruling 1: ONE code per state, data, never prose."""

    def test_every_state_musculo_can_return_maps_to_a_code(self):
        codigos = {"subentrenado": "sumar_series", "en_rango": "mantener", "recuperando": "descansar",
                   "sobrecargado": "descansar", "sin_datos": "registrar", "historial_corto": "registrar",
                   "no_medido": "registrar"}
        self.assertEqual(musculo_detalle._SUGERENCIA_POR_ESTADO, codigos)


# ---- the route -----------------------------------------------------------------------------------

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


class RutaTest(unittest.TestCase):
    def setUp(self):
        self.conn = _reset_db(self)

    def test_known_region_returns_a_200_fragment(self):
        pid = _mk_person(self.conn)
        _use(pid)
        r = client.get("/cuerpo/musculo/pecho")
        self.assertEqual(r.status_code, 200)
        self.assertIn("text/html", r.headers.get("content-type", ""))
        self.assertIn("musculo-chip", r.text)

    def test_unknown_region_404s(self):
        pid = _mk_person(self.conn)
        _use(pid)
        r = client.get("/cuerpo/musculo/no-existe")
        self.assertEqual(r.status_code, 404)

    def test_unknown_window_404s(self):
        pid = _mk_person(self.conn)
        _use(pid)
        r = client.get("/cuerpo/musculo/pecho?dias=14")
        self.assertEqual(r.status_code, 404)

    def test_malformed_day_404s(self):
        pid = _mk_person(self.conn)
        _use(pid)
        r = client.get("/cuerpo/musculo/pecho?dia=no-es-una-fecha")
        self.assertEqual(r.status_code, 404)

    def test_route_writes_nothing(self):
        pid = _mk_person(self.conn)
        _use(pid)

        def _dump():
            tablas = [row[0] for row in self.conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")]
            return {t: tuple(self.conn.execute(f"SELECT * FROM {t}").fetchall()) for t in tablas}

        antes = _dump()
        r = client.get("/cuerpo/musculo/pecho?dias=30")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(_dump(), antes)

    def test_english_renders_english_strings(self):
        pid = _mk_person(self.conn, lang="en")
        _use(pid)
        r = client.get("/cuerpo/musculo/pecho")
        self.assertEqual(r.status_code, 200)
        self.assertIn("What trains it", r.text)
        self.assertIn("Stretches", r.text)

    def test_spanish_renders_spanish_strings(self):
        pid = _mk_person(self.conn, lang="es")
        _use(pid)
        r = client.get("/cuerpo/musculo/pecho")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Qué la trabaja", r.text)
        self.assertIn("Estiramientos", r.text)

    def test_heading_capitalises_a_lower_case_stored_name_es(self):
        # cuadriceps -> es "cuádriceps" (cuerpo.grupo.cuadriceps), stored lower case.
        pid = _mk_person(self.conn, lang="es")
        _use(pid)
        r = client.get("/cuerpo/musculo/cuadriceps")
        self.assertEqual(r.status_code, 200)
        self.assertIn("<h1>Cuádriceps</h1>", r.text)

    def test_heading_capitalises_a_lower_case_stored_name_en(self):
        # cuadriceps -> en "quads" (cuerpo.grupo.cuadriceps), stored lower case.
        pid = _mk_person(self.conn, lang="en")
        _use(pid)
        r = client.get("/cuerpo/musculo/cuadriceps")
        self.assertEqual(r.status_code, 200)
        self.assertIn("<h1>Quads</h1>", r.text)

    def test_one_persons_data_never_reaches_anothers_fragment(self):
        pid1 = _mk_person(self.conn)
        self.conn.execute("UPDATE person SET display_name = 'ZZ-SOLO-UNO' WHERE id = ?", (pid1,))
        self.conn.commit()
        pid2 = _mk_person(self.conn)
        _use(pid2)
        r = client.get("/cuerpo/musculo/pecho")
        self.assertEqual(r.status_code, 200)
        self.assertNotIn("ZZ-SOLO-UNO", r.text)


# ---- dialog markup --------------------------------------------------------------------------------

class DialogMarkupTest(unittest.TestCase):
    """Ruling 4: a centred native <dialog>, a close button in the assistant's own `x` icon
    pattern, aria «Cerrar»/"Close"."""

    def setUp(self):
        self.html = (ROOT / "body" / "templates" / "_cuerpo_vista.html").read_text(encoding="utf-8")

    def test_dialog_element_present(self):
        self.assertIn('<dialog class="musculo-dialog"', self.html)

    def test_close_button_reuses_the_assistant_icon_pattern(self):
        self.assertIn('class="asis-icon-btn musculo-dialog-cerrar"', self.html)
        self.assertIn("M6 6l12 12M18 6L6 18", self.html)  # the assistant's own x-icon path

    def test_dialog_aria_label_in_both_languages(self):
        es = T("es")("musculo.detalle.aria")
        en = T("en")("musculo.detalle.aria")
        self.assertTrue(es.strip())
        self.assertTrue(en.strip())
        self.assertNotEqual(es, en)

    def test_close_aria_label_in_both_languages(self):
        es = T("es")("musculo.detalle.cerrar")
        en = T("en")("musculo.detalle.cerrar")
        self.assertTrue(es.strip())
        self.assertTrue(en.strip())
        self.assertNotEqual(es, en)

    def test_caption_promises_what_the_detail_now_does(self):
        # Ruling 5: the initial caption no longer promises only "what it did this week" -- it now
        # names the load/history/what-trains-it the dialog actually shows.
        self.assertIn('{{ t(\'cuerpo.detalle3d.inicial\') }}', self.html)
        self.assertIn("historia", T("es")("cuerpo.detalle3d.inicial"))
        self.assertIn("history", T("en")("cuerpo.detalle3d.inicial"))


# ---- giro.js static checks ------------------------------------------------------------------------

class GiroJsStaticTest(unittest.TestCase):
    def setUp(self):
        self.js = (ROOT / "body" / "static" / "giro.js").read_text(encoding="utf-8")

    def test_tocar_fetches_the_detail_route(self):
        self.assertIn('"/cuerpo/musculo/"', self.js)

    def test_opens_the_dialog_with_show_modal(self):
        self.assertIn("dialogo.showModal()", self.js)

    def test_caption_control_is_a_real_button(self):
        self.assertIn('botonDetalle.type = "button"', self.js)
        self.assertIn('botonDetalle.className = "cuerpo3d-ver-detalle"', self.js)

    def test_fetch_is_cancelled_on_a_newer_tap(self):
        self.assertIn("pedidoDetalle.abort()", self.js)

    def test_close_returns_focus_to_the_figure(self):
        self.assertIn('dialogo.addEventListener("close"', self.js)
        self.assertIn("escena.focus()", self.js)


# ---- BODY-MUSCULO-ANIMACION-1: the tap highlight and the pop-up's own motion ----------------------

class MusculoAnimacionStaticTest(unittest.TestCase):
    """Ruling 1/2/4: the tap highlight reuses the training calendar's own hook and pulse is gated
    on reduced motion; ruling 3/4: the pop-up opens with a keyframe animation that reduced motion
    turns off. The suite cannot run a browser, so these are static source checks."""

    def setUp(self):
        self.js = (ROOT / "body" / "static" / "giro.js").read_text(encoding="utf-8")
        self.css = (ROOT / "body" / "static" / "body.css").read_text(encoding="utf-8")

    def test_abrir_detalle_highlights_before_the_fetch(self):
        pos_resaltar = self.js.find("track.__giroResaltar([clave]);")
        pos_fetch = self.js.find('fetch(url,')
        self.assertNotEqual(pos_resaltar, -1, "abrirDetalle never calls the existing __giroResaltar hook")
        self.assertNotEqual(pos_fetch, -1, "abrirDetalle no longer fetches the detail route")
        self.assertLess(pos_resaltar, pos_fetch,
                         "the highlight must be called before the fetch starts, not after")

    def test_no_second_highlight_path_is_built(self):
        # Ruling 1's own PREFLIGHT: reuse track.__giroResaltar/__giroLimpiar, never a new one.
        self.assertEqual(self.js.count("function iniciarPulso"), 1)
        self.assertNotIn("function resaltarMusculo", self.js)
        self.assertNotIn("function limpiarMusculo", self.js)

    def test_failed_fetch_clears_the_highlight(self):
        self.assertIn("track.__giroLimpiar();", self.js)
        # the success path's own null-fragment branch and the catch branch each clear it.
        self.assertIn('if (html === null) { track.__giroLimpiar(); return; }', self.js)

    def test_dialog_close_still_returns_focus(self):
        # BODY-MUSCULO-ANIMACION-2 ruling 1 supersedes ANIMACION-1 on this one point: closing no
        # longer clears the highlight (the caption still names the muscle), but focus still
        # returns to the figure.
        cierre = self.js.find('dialogo.addEventListener("close"')
        self.assertNotEqual(cierre, -1)
        tramo = self.js[cierre:cierre + 200]
        self.assertIn("escena.focus();", tramo, "the dialog's close listener must still return focus")
        self.assertNotIn("track.__giroLimpiar();", tramo,
                          "closing the pop-up must no longer clear the figure's highlight")

    def test_pulse_is_gated_on_reduced_motion(self):
        self.assertIn("pulsoPendiente = !!(resaltadas && !mismo && !(quieto && quieto.matches));", self.js,
                       "the pulse must be skipped under prefers-reduced-motion (quieto.matches)")

    def test_pulse_runs_two_cycles_about_900ms(self):
        self.assertIn("PULSO_DURACION_MS = 900", self.js)
        self.assertIn("PULSO_CICLOS = 2", self.js)

    def test_dialog_open_keyframes_present(self):
        self.assertIn("@keyframes musculo-dialog-abrir", self.css,
                       "body.css is missing the pop-up's own entrance keyframes")
        self.assertIn(".musculo-dialog[open]{animation:musculo-dialog-abrir", self.css,
                       "the dialog itself must play the entrance keyframes on [open]")

    def test_dialog_backdrop_keyframes_present(self):
        self.assertIn("@keyframes musculo-dialog-fondo-abrir", self.css,
                       "body.css is missing the backdrop's own fade-in keyframes")
        self.assertIn(".musculo-dialog[open]::backdrop{animation:musculo-dialog-fondo-abrir", self.css,
                       "the ::backdrop must play its own fade-in keyframes on [open]")

    def test_reduced_motion_turns_off_both_animations(self):
        m = re.search(r"@media \(prefers-reduced-motion:reduce\)\{[^}]*\.musculo-dialog\[open\][^{]*\{([^}]*)\}",
                      self.css)
        self.assertIsNotNone(m, "no reduced-motion rule found for .musculo-dialog[open]")
        self.assertIn("animation:none", m.group(1))
        self.assertIn(".musculo-dialog[open],.musculo-dialog[open]::backdrop", self.css,
                       "the dialog AND its ::backdrop must both be named in the reduced-motion rule")


# ---- BODY-MUSCULO-ANIMACION-2: the highlight moves to the tap itself ------------------------------

class MusculoAnimacion2StaticTest(unittest.TestCase):
    """Carlos, 5 Dec, relayed by the desk: "the muscle distinction is done, but there's no
    animation in it" -- the pop-up's entrance already animated (ANIMACION-1), but the figure's
    own answer to a tap was invisible behind the dialog. Ruling 1-3: the tap itself highlights
    the figure, the hook never restarts an already-running pulse for the same region, and the
    caption's name starts with a capital. Static source checks, same reason as
    MusculoAnimacionStaticTest above: the suite cannot run a browser."""

    def setUp(self):
        self.js = (ROOT / "body" / "static" / "giro.js").read_text(encoding="utf-8")
        self.css = (ROOT / "body" / "static" / "body.css").read_text(encoding="utf-8")

    def _tocar(self):
        inicio = self.js.index("function tocar(cx, cy)")
        fin = self.js.index("track.__giroResaltar = function", inicio)
        return self.js[inicio:fin]

    def test_tocar_highlights_the_resolved_region(self):
        self.assertIn("track.__giroResaltar([clave]);", self._tocar(),
                       "tocar must highlight the figure as soon as a tap resolves to a region")

    def test_tocar_clears_on_a_tap_resolving_to_no_region(self):
        cuerpo = self._tocar()
        self.assertIn("if (x < 0 || y < 0 || x >= L.w || y >= L.h) { track.__giroLimpiar(); return; }",
                       cuerpo, "a tap off the figure's bounds must clear the highlight")
        self.assertIn("if (!ganador) { track.__giroLimpiar(); return; }", cuerpo,
                       "a tap on the background (no winning region) must clear the highlight")

    def test_layer_switch_away_from_muscle_clears_the_highlight(self):
        inicio = self.js.index("botonesCapa.forEach")
        fin = self.js.index("botonesPeriodo.forEach")
        cuerpo = self.js[inicio:fin]
        self.assertIn("if (capaAnterior === CAPA_TINTADA) track.__giroLimpiar();", cuerpo)

    def test_period_switch_clears_the_highlight_before_repainting(self):
        """BODY-GIRO-FLUIDO-2: `pintar()` takes no argument any more."""
        inicio = self.js.index("botonesPeriodo.forEach")
        fin = self.js.index("/* Ruling 1: the hatch/outline scale")
        cuerpo = self.js[inicio:fin]
        pos_limpiar = cuerpo.find("track.__giroLimpiar();")
        pos_pintar = cuerpo.find("if (capa === CAPA_TINTADA || capasSistemaSet[capa]) pintar();")
        self.assertNotEqual(pos_limpiar, -1, "the period switch must clear the stale highlight")
        self.assertNotEqual(pos_pintar, -1)
        self.assertLess(pos_limpiar, pos_pintar, "the clear must happen before the repaint")

    def test_hook_does_not_restart_the_pulse_for_the_same_region(self):
        inicio = self.js.index("track.__giroResaltar = function")
        fin = self.js.index("track.__giroLimpiar = function")
        cuerpo = self.js[inicio:fin]
        self.assertIn("var mismo = !!(nuevo && mismaResalte(nuevo, resaltadas));", cuerpo)
        self.assertIn("pulsoPendiente = !!(resaltadas && !mismo && !(quieto && quieto.matches));", cuerpo)

    def test_misma_resalte_compares_region_sets_not_identity(self):
        self.assertIn("function mismaResalte(a, b) {", self.js)

    def test_caption_name_upper_cases_only_the_first_character(self):
        self.assertIn(
            'var nombre = nombreCrudo.charAt(0).toUpperCase() + nombreCrudo.slice(1);', self.js,
            "the caption must sentence-case the region's name, not the cuerpo3d-nombres map itself")

    def test_ambient_breathing_is_off_under_the_highlight_class(self):
        self.assertIn(".giro-escena.con-meta.con-resalte .giro-meta{animation:none;opacity:1}", self.css,
                       "a highlight must scope off the ambient giro-latido breathing")

    def test_ambient_breathing_still_runs_for_con_meta_without_a_highlight(self):
        self.assertIn(".giro-escena.con-meta .giro-meta{animation:giro-latido 1.6s ease-in-out infinite}",
                       self.css, "an objetivo ring/injury hatch/system halo with no highlight must"
                       " keep breathing exactly as before")

    def test_pintar_toggles_the_highlight_class_on_hayresalte(self):
        self.assertIn('escena.classList.toggle("con-resalte", hayResalte);', self.js)


if __name__ == "__main__":
    unittest.main()
