"""BODY-ENTRENO-BLOQUE-TIPO-1: the training block's own TYPE vocabulary -- bloque_tipo (ruling 1),
goal.bloque_tipo (ruling 3), the muscle reader's own factor (ruling 4), the proposal tool
`proponer_tipo_bloque` and `bloque_tipo` on proponer_plan/ampliar_plan (ruling 5), the plan
screen's own subtitle/strip/chip (ruling 6), and the start-of-line capitalisation fix (ruling 9).
Invented demo data only, two persons, never a real figure.
"""
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

from fastapi.testclient import TestClient

from body import config, db, fechas, goals, horizonte, musculo, web
from body.agente import conversacion as agente_conversacion
from body.agente import herramientas, propuestas
from body.i18n import T, capitalizar
from body.rutas import asistente, comun, metas

ROOT = Path(__file__).resolve().parent.parent
client = TestClient(web.app, follow_redirects=False)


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


class SeedTest(unittest.TestCase):
    """Ruling 1: the four seeded rows, and re-running init() never overwrites a person's own
    edit (activo/orden) -- INSERT OR IGNORE, unlike PERIOD_KINDS' own ON CONFLICT DO UPDATE, on
    purpose (the ruling's own wording: a person's deactivation/reorder is never overwritten)."""

    def test_four_rows_seeded_active_in_orden_order(self):
        conn = _mkconn(self)
        filas = conn.execute("SELECT clave, activo, orden FROM bloque_tipo ORDER BY orden").fetchall()
        self.assertEqual([f["clave"] for f in filas], ["lineal", "ondulante", "bloques", "mantenimiento"])
        self.assertTrue(all(f["activo"] == 1 for f in filas))

    def test_rerunning_init_never_overwrites_a_persons_own_edit(self):
        conn = _mkconn(self)
        conn.execute("UPDATE bloque_tipo SET activo = 0, orden = 99 WHERE clave = 'lineal'")
        conn.commit()
        db.init(conn)
        fila = conn.execute("SELECT activo, orden FROM bloque_tipo WHERE clave = 'lineal'").fetchone()
        self.assertEqual((fila["activo"], fila["orden"]), (0, 99))
        total = conn.execute("SELECT COUNT(*) FROM bloque_tipo").fetchone()[0]
        self.assertEqual(total, 4)

    def test_a_fifth_row_needs_no_code_change(self):
        """Ruling 1: Carlos's own words, relayed by the desk -- "Just A, whatever we need later."
        A row inserted only into the table is immediately a valid `tipo` everywhere this app
        validates one."""
        conn = _mkconn(self)
        conn.execute(
            "INSERT INTO bloque_tipo (clave, nombre_i18n, progresion_json, version, activo, orden) "
            "VALUES ('piramidal', 'bloque_tipo.piramidal', '{\"modo\": \"plano\", \"factor\": 1.0}', 1, 1, 4)")
        conn.commit()
        horizonte.validar_bloque_tipo_clave(conn, "piramidal")  # must not raise


class FactorInterpreterTest(unittest.TestCase):
    """Ruling 1/2: factor_bloque_tipo's own small closed set of `modo` values, hand-verified week
    by week."""

    LINEAL = {"modo": "lineal", "incremento_semana": 0.05, "descarga_cada": 4, "factor_descarga": 0.6}
    ONDULANTE = {"modo": "patron", "patron": [1.0, 0.85, 1.1], "descarga_cada": 4, "factor_descarga": 0.6}
    BLOQUES = {"modo": "fases", "por_fase": [1.15, 0.9, 0.7]}
    MANTENIMIENTO = {"modo": "plano", "factor": 0.8}

    def test_lineal_weeks_1_to_9(self):
        esperado = {
            1: (1.0, False), 2: (1.05, False), 3: (1.10, False), 4: (0.6, True),
            5: (1.15, False), 6: (1.20, False), 7: (1.25, False), 8: (0.6, True),
            9: (1.30, False),
        }
        for semana, (factor, descarga) in esperado.items():
            with self.subTest(semana=semana):
                f, d = db.factor_bloque_tipo(self.LINEAL, semana, None)
                self.assertAlmostEqual(f, factor)
                self.assertEqual(d, descarga)

    def test_ondulante_weeks_1_to_9(self):
        esperado = {
            1: (1.0, False), 2: (0.85, False), 3: (1.1, False), 4: (0.6, True),
            5: (1.0, False), 6: (0.85, False), 7: (1.1, False), 8: (0.6, True),
            9: (1.0, False),
        }
        for semana, (factor, descarga) in esperado.items():
            with self.subTest(semana=semana):
                f, d = db.factor_bloque_tipo(self.ONDULANTE, semana, None)
                self.assertAlmostEqual(f, factor)
                self.assertEqual(d, descarga)

    def test_bloques_reads_the_phase_orden_never_deloads_on_its_own(self):
        """orden is the SAME 0-based column crear_plan_horizonte/ampliar_plan_horizonte populate
        with `enumerate` -- the first phase (orden 0) is por_fase[0]."""
        self.assertEqual(db.factor_bloque_tipo(self.BLOQUES, 5, 0), (1.15, False))
        self.assertEqual(db.factor_bloque_tipo(self.BLOQUES, 5, 1), (0.9, False))
        self.assertEqual(db.factor_bloque_tipo(self.BLOQUES, 5, 2), (0.7, False))
        self.assertEqual(db.factor_bloque_tipo(self.BLOQUES, 5, 3), (0.7, False))  # past the end -> last value
        self.assertEqual(db.factor_bloque_tipo(self.BLOQUES, 5, None), (1.0, False))  # no phase -> 1.0

    def test_mantenimiento_is_flat_every_week(self):
        for semana in (1, 2, 8, 20):
            self.assertEqual(db.factor_bloque_tipo(self.MANTENIMIENTO, semana, None), (0.8, False))

    def test_unknown_modo_is_refused(self):
        with self.assertRaises(ValueError):
            db.factor_bloque_tipo({"modo": "nope"}, 1, None)


class SemanaNBloqueTest(unittest.TestCase):
    def test_week_one_is_the_goals_own_start_week(self):
        self.assertEqual(db.semana_n_bloque("2027-01-04", "2027-01-04"), 1)  # a Monday
        self.assertEqual(db.semana_n_bloque("2027-01-04", "2027-01-08"), 1)  # same week, a Friday

    def test_counts_mondays_not_calendar_days(self):
        self.assertEqual(db.semana_n_bloque("2027-01-04", "2027-01-11"), 2)
        self.assertEqual(db.semana_n_bloque("2027-01-04", "2027-02-01"), 5)


class ValidarBloqueTipoTest(unittest.TestCase):
    """Ruling 3/5: the goal must be horizon-SHAPED, and `tipo` an ACTIVE row."""

    def test_an_unknown_clave_is_refused(self):
        conn = _mkconn(self)
        with self.assertRaises(ValueError):
            horizonte.validar_bloque_tipo_clave(conn, "nope")

    def test_an_inactive_clave_is_refused(self):
        conn = _mkconn(self)
        conn.execute("UPDATE bloque_tipo SET activo = 0 WHERE clave = 'mantenimiento'")
        conn.commit()
        with self.assertRaises(ValueError):
            horizonte.validar_bloque_tipo_clave(conn, "mantenimiento")

    def test_a_metric_goal_is_refused(self):
        conn = _mkconn(self)
        gid = goals.propose(conn, 1, "Meta de metrica", "2027-01-01", kind="metric",
                             metric_key="resting_hr", direction="lower", deadline="2027-06-01")
        conn.commit()
        goal = conn.execute("SELECT kind, horizonte_goal_id FROM goal WHERE id = ?", (gid,)).fetchone()
        with self.assertRaises(ValueError):
            horizonte.validar_bloque_tipo(conn, goal, "lineal")

    def test_a_child_goal_of_another_horizon_is_refused(self):
        conn = _mkconn(self)
        padre = _horizonte(conn)
        conn.execute(
            "INSERT INTO goal (person_id, area, title, kind, start_day, deadline, status, visibility, "
            "horizonte_goal_id) VALUES (1, 'body', 'Hijo', 'milestone', '2027-01-01', '2027-06-01', "
            "'active', 'private', ?)", (padre,))
        conn.commit()
        hijo_id = conn.execute("SELECT id FROM goal WHERE title = 'Hijo'").fetchone()["id"]
        goal = conn.execute("SELECT kind, horizonte_goal_id FROM goal WHERE id = ?", (hijo_id,)).fetchone()
        with self.assertRaises(ValueError):
            horizonte.validar_bloque_tipo(conn, goal, "lineal")

    def test_a_horizon_goal_with_an_active_clave_is_accepted(self):
        conn = _mkconn(self)
        gid = _horizonte(conn)
        goal = conn.execute("SELECT kind, horizonte_goal_id FROM goal WHERE id = ?", (gid,)).fetchone()
        horizonte.validar_bloque_tipo(conn, goal, "lineal")  # must not raise


class MetasMusculoConTipoTest(unittest.TestCase):
    """Ruling 4: series_semana x factor(type, week, phase), plus factor/semana_n/es_descarga."""

    def test_no_type_gives_musculo_1s_own_numbers_byte_for_byte(self):
        conn = _mkconn(self)
        gid = _horizonte(conn)
        db.escribir_meta_musculo(conn, 1, gid, "pecho", 10.0)
        meta = db.metas_musculo_vigentes_de_goal(conn, gid, "2027-04-05")["pecho"]
        self.assertEqual(meta, {"series_semana": 10.0, "factor": 1.0, "semana_n": 0, "es_descarga": False})

    def test_lineal_type_scales_series_semana_by_the_weeks_factor(self):
        conn = _mkconn(self)
        gid = _horizonte(conn, start_day="2027-01-04")  # a Monday
        db.establecer_bloque_tipo(conn, 1, gid, "lineal")
        db.escribir_meta_musculo(conn, 1, gid, "pecho", 10.0)
        # Week 2 (2027-01-11): factor 1.05.
        meta = db.metas_musculo_vigentes_de_goal(conn, gid, "2027-01-12")["pecho"]
        self.assertEqual(meta["semana_n"], 2)
        self.assertAlmostEqual(meta["factor"], 1.05)
        self.assertAlmostEqual(meta["series_semana"], 10.5)
        self.assertFalse(meta["es_descarga"])
        # Week 4 (2027-01-25): a deload, factor 0.6.
        meta4 = db.metas_musculo_vigentes_de_goal(conn, gid, "2027-01-26")["pecho"]
        self.assertEqual(meta4["semana_n"], 4)
        self.assertAlmostEqual(meta4["series_semana"], 6.0)
        self.assertTrue(meta4["es_descarga"])

    def test_bloques_type_reads_the_phase_covering_the_day(self):
        conn = _mkconn(self)
        gid = _horizonte(conn, start_day="2027-01-04")
        db.establecer_bloque_tipo(conn, 1, gid, "bloques")
        fid = db.crear_fase_horizonte(conn, 1, gid, "Intensificar", "2027-01-18", "2027-01-31", orden=1)
        db.escribir_meta_musculo(conn, 1, gid, "pecho", 10.0)
        meta = db.metas_musculo_vigentes_de_goal(conn, gid, "2027-01-20")["pecho"]
        self.assertAlmostEqual(meta["series_semana"], 9.0)  # por_fase[1] = 0.9

    def test_two_people_never_mix(self):
        conn = _mkconn(self)
        conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'Otra persona')")
        conn.commit()
        gid1 = _horizonte(conn, person_id=1, start_day="2027-01-04")
        gid2 = _horizonte(conn, person_id=2, start_day="2027-01-04")
        db.establecer_bloque_tipo(conn, 1, gid1, "lineal")
        db.establecer_bloque_tipo(conn, 2, gid2, "mantenimiento")
        db.escribir_meta_musculo(conn, 1, gid1, "pecho", 10.0)
        db.escribir_meta_musculo(conn, 2, gid2, "pecho", 10.0)
        m1 = db.metas_musculo_vigentes_de_goal(conn, gid1, "2027-01-12")["pecho"]
        m2 = db.metas_musculo_vigentes_de_goal(conn, gid2, "2027-01-12")["pecho"]
        self.assertAlmostEqual(m1["series_semana"], 10.5)
        self.assertAlmostEqual(m2["series_semana"], 8.0)

    def test_series_por_musculo_semana_uses_the_adjusted_target(self):
        conn = _mkconn(self)
        gid = _horizonte(conn, start_day="2027-01-04")
        db.establecer_bloque_tipo(conn, 1, gid, "mantenimiento")
        db.escribir_meta_musculo(conn, 1, gid, "pecho", 10.0)
        monday = fechas.lunes_de(date(2027, 1, 18))
        filas = horizonte.series_por_musculo_semana(conn, gid, 1, monday.isoformat(), monday.isoformat())
        fila = next(f for f in filas if f["region"] == "pecho")
        self.assertEqual(fila["meta"], 8.0)  # 10 * 0.8


class MusculoComputeConTipoTest(unittest.TestCase):
    """Ruling 4: musculo.compute's own objetivo_series reads the type-adjusted figure too, through
    objetivo_musculo_por_region's forwarded dict."""

    def test_compute_reads_the_type_adjusted_series_semana(self):
        conn = _mkconn(self)
        gid = _horizonte(conn, start_day="2027-01-04", deadline="2027-12-31")
        db.establecer_bloque_tipo(conn, 1, gid, "mantenimiento")
        db.escribir_meta_musculo(conn, 1, gid, "pecho", 10.0)
        estado = musculo.compute(conn, "2027-01-18", 1)["pecho"]
        self.assertEqual(estado.objetivo_series, 8.0)
        self.assertEqual(estado.version, musculo.VERSION)
        self.assertEqual(musculo.VERSION, "musculo-v3")


class ToolTest(unittest.TestCase):
    """Ruling 5: proponer_tipo_bloque stores nothing until applied, refuses another person's goal,
    an inactive type and a non-horizon goal."""

    def test_creates_a_proposal_and_stores_nothing_until_applied(self):
        conn = _mkconn(self)
        gid = _horizonte(conn)
        cid = agente_conversacion.crear(conn, 1)
        out = herramientas.ejecutar(conn, 1, "proponer_tipo_bloque", {"goal_id": gid, "tipo": "lineal"},
                                     "ninguno", cid)
        self.assertEqual(out["estado"], "propuesta")
        self.assertIsNone(conn.execute("SELECT bloque_tipo FROM goal WHERE id = ?", (gid,)).fetchone()[0])

        resultado = propuestas.aplicar(conn, 1, out["propuesta_id"])
        self.assertEqual(resultado["estado"], "aplicada")
        self.assertEqual(conn.execute("SELECT bloque_tipo FROM goal WHERE id = ?", (gid,)).fetchone()[0], "lineal")

    def test_undo_restores_the_goals_previous_type_including_none(self):
        conn = _mkconn(self)
        gid = _horizonte(conn)
        cid = agente_conversacion.crear(conn, 1)
        out = herramientas.ejecutar(conn, 1, "proponer_tipo_bloque", {"goal_id": gid, "tipo": "lineal"},
                                     "ninguno", cid)
        propuestas.aplicar(conn, 1, out["propuesta_id"])
        resultado = propuestas.deshacer(conn, 1, out["propuesta_id"])
        self.assertEqual(resultado["estado"], "deshecha")
        self.assertIsNone(conn.execute("SELECT bloque_tipo FROM goal WHERE id = ?", (gid,)).fetchone()[0])

    def test_refuses_another_persons_goal(self):
        conn = _mkconn(self)
        conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'Otra persona')")
        conn.commit()
        gid_ajeno = _horizonte(conn, person_id=2)
        cid = agente_conversacion.crear(conn, 1)
        with self.assertRaises(herramientas.ToolError):
            herramientas.ejecutar(conn, 1, "proponer_tipo_bloque", {"goal_id": gid_ajeno, "tipo": "lineal"},
                                   "ninguno", cid)

    def test_refuses_an_inactive_type(self):
        conn = _mkconn(self)
        gid = _horizonte(conn)
        conn.execute("UPDATE bloque_tipo SET activo = 0 WHERE clave = 'lineal'")
        conn.commit()
        cid = agente_conversacion.crear(conn, 1)
        with self.assertRaises(herramientas.ToolError):
            herramientas.ejecutar(conn, 1, "proponer_tipo_bloque", {"goal_id": gid, "tipo": "lineal"},
                                   "ninguno", cid)

    def test_refuses_a_non_horizon_goal(self):
        conn = _mkconn(self)
        gid = goals.propose(conn, 1, "Meta de metrica", "2027-01-01", kind="metric",
                             metric_key="resting_hr", direction="lower", deadline="2027-06-01")
        conn.commit()
        cid = agente_conversacion.crear(conn, 1)
        with self.assertRaises(herramientas.ToolError):
            herramientas.ejecutar(conn, 1, "proponer_tipo_bloque", {"goal_id": gid, "tipo": "lineal"},
                                   "ninguno", cid)

    def test_a_fifth_type_works_through_the_tool_with_no_code_change(self):
        conn = _mkconn(self)
        gid = _horizonte(conn)
        conn.execute(
            "INSERT INTO bloque_tipo (clave, nombre_i18n, progresion_json, version, activo, orden) "
            "VALUES ('piramidal', 'bloque_tipo.piramidal', '{\"modo\": \"plano\", \"factor\": 1.0}', 1, 1, 4)")
        conn.commit()
        cid = agente_conversacion.crear(conn, 1)
        out = herramientas.ejecutar(conn, 1, "proponer_tipo_bloque", {"goal_id": gid, "tipo": "piramidal"},
                                     "ninguno", cid)
        self.assertEqual(out["estado"], "propuesta")
        resultado = propuestas.aplicar(conn, 1, out["propuesta_id"])
        self.assertEqual(resultado["estado"], "aplicada")
        self.assertEqual(conn.execute("SELECT bloque_tipo FROM goal WHERE id = ?", (gid,)).fetchone()[0],
                          "piramidal")

    def test_is_offered_and_known_as_a_propuesta_tool(self):
        entrada = next(h for h in herramientas.HERRAMIENTAS if h["nombre"] == "proponer_tipo_bloque")
        self.assertEqual(entrada["tipo"], "propuesta")
        self.assertEqual(entrada["nivel"], "ninguno")


class ProponerPlanBloqueTipoTest(unittest.TestCase):
    """Ruling 5: proponer_plan/ampliar_plan accept an optional bloque_tipo."""

    def test_proponer_plan_sets_the_type_at_creation(self):
        conn = _mkconn(self)
        cid = agente_conversacion.crear(conn, 1)
        out = herramientas.ejecutar(conn, 1, "proponer_plan", {
            "titulo": "Plan con tipo", "start_day": "2027-01-04", "deadline": "2027-12-31",
            "bloque_tipo": "ondulante",
        }, "completo", cid)
        resultado = propuestas.aplicar(conn, 1, out["propuesta_id"])
        self.assertEqual(resultado["estado"], "aplicada")
        fila = conn.execute("SELECT objetivo_id FROM propuesta_agente WHERE id = ?",
                             (out["propuesta_id"],)).fetchone()
        gid = fila["objetivo_id"]
        self.assertEqual(conn.execute("SELECT bloque_tipo FROM goal WHERE id = ?", (gid,)).fetchone()[0],
                          "ondulante")

    def test_proponer_plan_refuses_an_unknown_type(self):
        conn = _mkconn(self)
        cid = agente_conversacion.crear(conn, 1)
        with self.assertRaises(herramientas.ToolError):
            herramientas.ejecutar(conn, 1, "proponer_plan", {
                "titulo": "Plan con tipo malo", "start_day": "2027-01-04", "deadline": "2027-12-31",
                "bloque_tipo": "nope",
            }, "completo", cid)

    def test_ampliar_plan_sets_the_type_and_undo_restores_the_previous_one(self):
        conn = _mkconn(self)
        gid = _horizonte(conn)
        db.establecer_bloque_tipo(conn, 1, gid, "lineal")
        cid = agente_conversacion.crear(conn, 1)
        out = herramientas.ejecutar(conn, 1, "ampliar_plan", {"goal_id": gid, "bloque_tipo": "mantenimiento"},
                                     "completo", cid)
        resultado = propuestas.aplicar(conn, 1, out["propuesta_id"])
        self.assertEqual(resultado["estado"], "aplicada")
        self.assertEqual(conn.execute("SELECT bloque_tipo FROM goal WHERE id = ?", (gid,)).fetchone()[0],
                          "mantenimiento")
        deshecho = propuestas.deshacer(conn, 1, out["propuesta_id"])
        self.assertEqual(deshecho["estado"], "deshecha")
        self.assertEqual(conn.execute("SELECT bloque_tipo FROM goal WHERE id = ?", (gid,)).fetchone()[0], "lineal")


class InfoBloqueTest(unittest.TestCase):
    """Ruling 6: the plan screen's own subtitle/strip/chip data."""

    def test_none_when_the_goal_carries_no_type(self):
        conn = _mkconn(self)
        gid = _horizonte(conn)
        self.assertIsNone(horizonte.info_bloque(conn, gid, "2027-01-10"))

    def test_week_total_current_week_and_deload_weeks(self):
        conn = _mkconn(self)
        gid = _horizonte(conn, start_day="2027-01-04", deadline="2027-02-28")  # 8 weeks
        db.establecer_bloque_tipo(conn, 1, gid, "lineal")
        info = horizonte.info_bloque(conn, gid, "2027-01-25")  # week 4 -- a deload
        self.assertEqual(info["semana_n"], 4)
        self.assertEqual(info["semana_total"], 8)
        self.assertTrue(info["es_descarga"])
        self.assertAlmostEqual(info["factor"], 0.6)
        self.assertEqual(len(info["semanas"]), 8)
        estados = {s["n"]: s["estado"] for s in info["semanas"]}
        self.assertEqual(estados[1], "hecha")
        self.assertEqual(estados[4], "actual")
        self.assertEqual(estados[5], "futura")
        descargas = {s["n"] for s in info["semanas"] if s["es_descarga"]}
        self.assertEqual(descargas, {4, 8})


class CardTemplateTest(unittest.TestCase):
    def setUp(self):
        self.orig = config.DB_PATH
        config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "card.db"
        self.conn = db.connect()
        self.addCleanup(self.conn.close)
        self.addCleanup(lambda: setattr(config, "DB_PATH", self.orig))
        db.init(self.conn)

    def test_subtitle_strip_and_deload_chip_in_spanish_and_english(self):
        hoy = date(2027, 1, 25)  # week 4 of an 8-week lineal block -- a deload
        gid = goals.propose(self.conn, 1, "Bloque con tipo", "2027-01-04", kind="milestone",
                             deadline="2027-02-28")
        goals.activate(self.conn, gid)
        db.establecer_bloque_tipo(self.conn, 1, gid, "lineal")
        db.crear_regla_horizonte(self.conn, 1, gid, "siempre", None, "Regla de prueba")
        self.conn.commit()

        with mock.patch.object(comun, "_today_local", return_value=hoy):
            r = client.get(f"/goals/{gid}")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Progresión lineal", r.text)
        self.assertIn("semana 4 de 8", r.text)
        self.assertIn("Semana de descarga", r.text)
        self.assertIn("Metas al 60% esta semana.", r.text)
        self.assertIn("bloque-semanas", r.text)
        # BODY-ENTRENO-BLOQUE-PULIDO-1 ruling 1: every cell's own number, week 4 (current AND a
        # deload week) says "descarga" -- never "ahora" (ruling 1's own precedence). Ruling 3:
        # the legend names "hecha"/"descarga" with swatches from the same classes.
        for n in range(1, 9):
            self.assertIn(f'class="bloque-semana-num">{n}</span>', r.text)
        self.assertIn('class="bloque-semana-mini">descarga</span>', r.text)
        self.assertNotIn('class="bloque-semana-mini">ahora</span>', r.text)
        self.assertIn('<span><i class="hecha"></i>hecha</span>', r.text)
        self.assertIn('<span><i class="descarga"></i>descarga</span>', r.text)

        db.set_language(self.conn, "en", 1)
        with mock.patch.object(comun, "_today_local", return_value=hoy):
            r = client.get(f"/goals/{gid}")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Linear progression", r.text)
        self.assertIn("week 4 of 8", r.text)
        self.assertIn("Deload week", r.text)
        self.assertIn("Targets at 60% this week.", r.text)
        self.assertIn('class="bloque-semana-mini">deload</span>', r.text)
        self.assertIn('<span><i class="hecha"></i>done</span>', r.text)
        self.assertIn('<span><i class="descarga"></i>deload</span>', r.text)

    def test_no_subtitle_or_strip_when_the_goal_carries_no_type(self):
        hoy = date(2027, 1, 10)
        gid = goals.propose(self.conn, 1, "Bloque sin tipo", "2027-01-04", kind="milestone",
                             deadline="2027-02-28")
        goals.activate(self.conn, gid)
        db.crear_regla_horizonte(self.conn, 1, gid, "siempre", None, "Regla de prueba")
        self.conn.commit()
        with mock.patch.object(comun, "_today_local", return_value=hoy):
            r = client.get(f"/goals/{gid}")
        self.assertEqual(r.status_code, 200)
        self.assertNotIn("bloque-semanas", r.text)


class PlanBloqueCtxTest(unittest.TestCase):
    """BODY-ENTRENO-BLOQUE-PULIDO-1 ruling 1: metas._plan_bloque_ctx's own per-cell number and
    mini word, as a pure unit (never through the goal/date machinery)."""

    @staticmethod
    def _info(n_semanas: int, actual: int, descargas: set) -> dict:
        return {
            "nombre_i18n": "bloque_tipo.lineal", "semana_n": actual, "semana_total": n_semanas,
            "factor": 1.0, "es_descarga": actual in descargas,
            "semanas": [{"n": n, "estado": "hecha" if n < actual else ("actual" if n == actual else "futura"),
                         "es_descarga": n in descargas} for n in range(1, n_semanas + 1)],
        }

    def test_numbers_render_for_every_week(self):
        ctx = metas._plan_bloque_ctx(T("es"), self._info(5, 2, set()))
        self.assertEqual([s["numero"] for s in ctx["strip"]], ["1", "2", "3", "4", "5"])

    def test_current_week_gets_ahora_others_get_nothing(self):
        ctx = metas._plan_bloque_ctx(T("es"), self._info(5, 2, set()))
        self.assertIsNone(ctx["strip"][0]["mini"])
        self.assertEqual(ctx["strip"][1]["mini"], "ahora")
        self.assertIsNone(ctx["strip"][2]["mini"])

    def test_deload_week_gets_descarga_even_when_not_current(self):
        ctx = metas._plan_bloque_ctx(T("es"), self._info(5, 2, {4}))
        self.assertEqual(ctx["strip"][3]["mini"], "descarga")

    def test_current_and_deload_week_shows_descarga_not_ahora(self):
        ctx = metas._plan_bloque_ctx(T("es"), self._info(5, 2, {2}))
        self.assertEqual(ctx["strip"][1]["mini"], "descarga")

    def test_english_words(self):
        ctx = metas._plan_bloque_ctx(T("en"), self._info(5, 2, {2}))
        self.assertEqual(ctx["strip"][1]["mini"], "deload")
        ctx2 = metas._plan_bloque_ctx(T("en"), self._info(5, 3, set()))
        self.assertEqual(ctx2["strip"][2]["mini"], "now")

    def test_legend_words(self):
        ctx = metas._plan_bloque_ctx(T("es"), self._info(5, 2, set()))
        self.assertEqual(ctx["leyenda_hecha"], "hecha")
        self.assertEqual(ctx["leyenda_descarga"], "descarga")

    def test_sixteen_week_block_keeps_every_cell(self):
        ctx = metas._plan_bloque_ctx(T("es"), self._info(16, 1, set()))
        self.assertEqual(len(ctx["strip"]), 16)
        self.assertEqual(ctx["strip"][-1]["numero"], "16")


class WeekStripOneRowTest(unittest.TestCase):
    """Ruling 1: a block of up to 16 weeks must fit on ONE row at 375px -- a static CSS check
    (BODY-ENTRENO-BLOQUE-PULIDO-1 ruling 6: "a static CSS/markup check is enough")."""

    def test_strip_css_never_wraps_so_any_week_count_stays_one_row(self):
        css = (ROOT / "body" / "static" / "body.css").read_text(encoding="utf-8")
        strip_rule = css.split(".bloque-semanas{")[1].split("}")[0]
        self.assertIn("display:flex", strip_rule)
        self.assertNotIn("wrap", strip_rule)


class CapitalizarTest(unittest.TestCase):
    """Ruling 9: upper-cases ONLY the first character -- never `.capitalize()`/`.title()`."""

    def test_upper_cases_only_the_first_character(self):
        self.assertEqual(capitalizar("pecho"), "Pecho")
        self.assertEqual(capitalizar("espalda alta"), "Espalda alta")  # never "Espalda Alta"
        self.assertEqual(capitalizar("cuádriceps"), "Cuádriceps")

    def test_empty_string_is_unchanged(self):
        self.assertEqual(capitalizar(""), "")

    def test_region_label_is_capitalized_on_the_plan_card_and_mid_sentence_uses_stay_lowercase(self):
        """`_plan_musculo_ctx` (the plan card's own region label, which STARTS its row) is
        capitalized; `cuerpo.grupo.*`'s own mid-sentence uses elsewhere (e.g. body/rutas/hoy.py)
        are untouched and stay lowercase -- this test only pins the card's own label."""
        orig = config.DB_PATH
        config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "cap.db"
        conn = db.connect()
        self.addCleanup(conn.close)
        self.addCleanup(lambda: setattr(config, "DB_PATH", orig))
        db.init(conn)
        gid = _horizonte(conn)
        db.escribir_meta_musculo(conn, 1, gid, "pecho", 10.0)
        conn.commit()
        with mock.patch.object(comun, "_today_local", return_value=date(2027, 4, 8)):
            r = client.get(f"/goals/{gid}")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Pecho", r.text)

    def test_proposal_cards_region_summary_starts_capitalized(self):
        conn = _mkconn(self)
        defs = comun._defs(conn)
        despues = {"goal_id": 1, "region": "pecho", "series_semana": 10.0, "fase_id": None}
        _, despues_txt, _ = asistente.TARJETAS["proponer_meta_musculo"](T("es"), defs, despues, None, conn, 1)
        self.assertTrue(despues_txt.startswith("Pecho"))


if __name__ == "__main__":
    unittest.main()
