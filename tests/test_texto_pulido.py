"""BODY-TEXTO-PULIDO-1: three text rules, measured by the desk and by Hogar's hub report
(BODY-HUB-HOGAR-UI-27NOV-1-INV) -- (1) a plan-week row that starts a line is capitalised, the
same `capitalizar` rule BODY-ENTRENO-BLOQUE-TIPO-1 already applies to muscle names, while the
very same vocabulary used mid-sentence (asistente.py's own proposal text) stays lowercase;
(2) the body-content ' · ' separator sticks to the word before it (a non-breaking space, never
a plain one, so a line can only break after the dot); (3) a percent sign sticks to its number
wherever the string already carried a space, and stays glued where it never had one. Invented
demo data only, one person, never a real figure.
"""
import json
import re
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

from fastapi.testclient import TestClient

from body import config, db, fechas, goals, web
from body.i18n import T, capitalizar
from body.rutas import asistente, comun, metas

ROOT = Path(__file__).resolve().parent.parent
I18N_DIR = ROOT / "body" / "i18n"
TEMPLATES_DIR = ROOT / "body" / "templates"
client = TestClient(web.app, follow_redirects=False)

_SEPARATOR_TEMPLATES = (
    "day.html", "entreno_sesion.html", "goal.html", "goals.html", "history.html",
    "how.html", "practica.html", "shifts.html", "today.html", "trends.html",
)

_TITLE_BLOCK_RE = re.compile(r"\{%\s*block\s+title\s*%\}.*?\{%\s*endblock\s*%\}", re.DOTALL)
_PLAIN_SPACE_DOT_RE = re.compile(r"(?<! ) · ")
_BREAKABLE_SPACE_PCT_RE = re.compile(r"(?<! ) %")


def _mkconn(case: unittest.TestCase) -> "db.sqlite3.Connection":
    conn = db.connect(Path(tempfile.mkdtemp(dir=TMP)) / "t.db")
    case.addCleanup(conn.close)
    db.init(conn)
    return conn


def _mkconn_http(case: unittest.TestCase) -> "db.sqlite3.Connection":
    """Points config.DB_PATH at a fresh file first, so `client.get(...)` -- which opens its own
    connection from config.DB_PATH inside the request -- sees exactly what this test commits."""
    orig = config.DB_PATH
    config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "http.db"
    case.addCleanup(lambda: setattr(config, "DB_PATH", orig))
    conn = db.connect()
    case.addCleanup(conn.close)
    db.init(conn)
    return conn


def _horizonte(conn, person_id: int = 1, *, start_day: str = "2027-01-01",
               deadline: str = "2027-12-31") -> int:
    gid = goals.propose(conn, person_id, "Horizonte de prueba", start_day, kind="milestone", deadline=deadline)
    goals.activate(conn, gid)
    conn.commit()
    return gid


class PlanWeekRowCapitalizedTest(unittest.TestCase):
    """Ruling 1: the plan-week row's own label STARTS the line on the goal-detail screen, so it is
    capitalised at render (body/rutas/metas.py's `_build_plan_ctx`), while the same vocabulary
    used mid-sentence by asistente.py's own proposal text stays lowercase, untouched."""

    def test_reloj_row_capitalized_in_es_and_en_plan_card(self):
        conn = _mkconn_http(self)
        gid = _horizonte(conn)
        today = date(2027, 4, 5)
        monday = fechas.lunes_de(today)
        # 660 -> "23:00" (ruling: `_plan_hora_desde_minutos`'s own after-noon convention)
        db.crear_meta_semanal(conn, 1, gid, monday.isoformat(), "hora_acostarse", "antes_de", 660)
        conn.commit()
        with mock.patch.object(comun, "_today_local", return_value=today):
            r_es = client.get(f"/goals/{gid}")
        self.assertEqual(r_es.status_code, 200)
        self.assertIn("Acostarse antes de las 23:00", r_es.text)
        self.assertNotIn(">acostarse antes de las 23:00", r_es.text)

        conn.execute("UPDATE person SET language = 'en' WHERE id = 1")
        conn.commit()
        with mock.patch.object(comun, "_today_local", return_value=today):
            r_en = client.get(f"/goals/{gid}")
        self.assertEqual(r_en.status_code, 200)
        self.assertIn("In bed before 23:00", r_en.text)
        self.assertNotIn(">in bed before 23:00", r_en.text)

    def test_cardio_sessions_row_capitalized_en(self):
        conn = _mkconn_http(self)
        gid = _horizonte(conn)
        today = date(2027, 4, 5)
        monday = fechas.lunes_de(today)
        db.crear_meta_semanal(conn, 1, gid, monday.isoformat(), "sesiones_cardio", "al_menos", 2)
        conn.commit()
        conn.execute("UPDATE person SET language = 'en' WHERE id = 1")
        conn.commit()
        with mock.patch.object(comun, "_today_local", return_value=today):
            r = client.get(f"/goals/{gid}")
        self.assertEqual(r.status_code, 200)
        self.assertIn("At least 2 cardio sessions", r.text)

    def test_sleep_row_capitalized_es_and_en(self):
        conn = _mkconn_http(self)
        gid = _horizonte(conn)
        today = date(2027, 4, 5)
        monday = fechas.lunes_de(today)
        db.crear_meta_semanal(conn, 1, gid, monday.isoformat(), "sueno_minutos", "al_menos", 420)
        conn.commit()
        with mock.patch.object(comun, "_today_local", return_value=today):
            r_es = client.get(f"/goals/{gid}")
        self.assertIn("Sueño: al menos 7 h", r_es.text)

        conn.execute("UPDATE person SET language = 'en' WHERE id = 1")
        conn.commit()
        with mock.patch.object(comun, "_today_local", return_value=today):
            r_en = client.get(f"/goals/{gid}")
        self.assertIn("Sleep: at least 7 h", r_en.text)

    def test_checkpoint_criterion_row_is_capitalized_too(self):
        """The checkpoint card's own `cr.target` (goal.html) is the SAME `_plan_target_txt` output
        and also starts a line -- `_plan_checkpoint_ctx` wraps it with `capitalizar` the same way."""
        t = T("en")
        c = {"id": 1, "day": "2027-04-12", "titulo": "Check", "nota": None, "estado": "pendiente",
             "criterios": [{"medida": "hora_acostarse", "sentido": "antes_de", "valor": 660,
                            "estado": None, "real": None}]}
        ctx = metas._plan_checkpoint_ctx(t, {}, c)
        self.assertEqual(ctx["criterios"][0]["target"], "In bed before 23:00")

    def test_referencia_inicio_criterion_shows_target_and_base_es_en(self):
        """BODY-PLAN-CHECKPOINT-REFERENCIA-1 ruling 5: a reference criterion's own target sentence
        (built from `objetivo`) with "respecto al inicio"/"compared with the start" appended, then
        its own base line -- the orchestrator's three approved strings."""
        defs = {"resting_hr": {"key": "resting_hr", "unit": "bpm"}}
        crit = {"medida": "resting_hr", "sentido": "como_maximo", "valor": None, "referencia": "inicio",
                "cambio": 2, "referencia_dias": 14, "base": 60.0, "objetivo": 58.0, "estado": "cumple",
                "real": 55.0}
        c = {"id": 1, "day": "2027-04-12", "titulo": "Check", "nota": None, "estado": "cumple",
             "criterios": [crit]}

        ctx_es = metas._plan_checkpoint_ctx(T("es"), defs, c)
        self.assertEqual(ctx_es["criterios"][0]["target"],
                         "Pulso en reposo: como máximo 58 lpm respecto al inicio")
        self.assertEqual(ctx_es["criterios"][0]["base"], "Inicio: 60 lpm")

        ctx_en = metas._plan_checkpoint_ctx(T("en"), defs, c)
        self.assertEqual(ctx_en["criterios"][0]["target"],
                         "Resting heart rate: at most 58 bpm compared with the start")
        self.assertEqual(ctx_en["criterios"][0]["base"], "Start: 60 bpm")

    def test_sin_referencia_reuses_the_sin_dato_chip_and_shows_its_own_line_es_en(self):
        """Ruling 5's last line: the `sin_referencia` chip reuses `sin_dato`'s own text and class,
        never a new chip colour -- and its own line replaces the target sentence, since there is
        no objetivo to build one from."""
        defs = {"resting_hr": {"key": "resting_hr", "unit": "bpm"}}
        crit = {"medida": "resting_hr", "sentido": "como_maximo", "valor": None, "referencia": "inicio",
                "cambio": 2, "referencia_dias": 14, "base": None, "objetivo": None,
                "estado": "sin_referencia", "real": 55.0}
        c = {"id": 1, "day": "2027-04-12", "titulo": "Check", "nota": None, "estado": "sin_dato",
             "criterios": [crit]}

        ctx_es = metas._plan_checkpoint_ctx(T("es"), defs, c)
        cr_es = ctx_es["criterios"][0]
        self.assertEqual(cr_es["target"], "Sin referencia: no hay datos en los 14 días antes del inicio.")
        self.assertIsNone(cr_es["base"])
        self.assertEqual((cr_es["cls"], cr_es["chip"]), metas._plan_estado_chip(T("es"), "sin_dato"))

        ctx_en = metas._plan_checkpoint_ctx(T("en"), defs, c)
        cr_en = ctx_en["criterios"][0]
        self.assertEqual(cr_en["target"], "No reference: no data in the 14 days before the start.")
        self.assertEqual((cr_en["cls"], cr_en["chip"]), metas._plan_estado_chip(T("en"), "sin_dato"))

    def test_mid_sentence_proposal_text_stays_lowercase(self):
        """asistente.py's own `_reloj_txt`/`_sesion_txt`/`_medida_target_txt` -- the SAME catalogue
        keys used mid-sentence in a proposal card -- are never capitalised."""
        t = T("en")
        self.assertEqual(asistente._reloj_txt(t, "hora_acostarse", "antes_de", "23:00"), "in bed before 23:00")
        self.assertEqual(metas._plan_target_txt(t, {}, "hora_acostarse", "antes_de", 660), "in bed before 23:00")


class SeparatorNonBreakingTest(unittest.TestCase):
    """Ruling 2: in the body-content occurrences Hogar's hub report measured, the space BEFORE
    ' · ' is a non-breaking space, so a line can break after the dot, never before it. '<title>'
    text is exempt."""

    def test_no_plain_space_before_dot_outside_title(self):
        offenders = []
        for name in _SEPARATOR_TEMPLATES:
            text = (TEMPLATES_DIR / name).read_text(encoding="utf-8")
            stripped = _TITLE_BLOCK_RE.sub("", text)
            for m in _PLAIN_SPACE_DOT_RE.finditer(stripped):
                lineno = stripped.count("\n", 0, m.start()) + 1
                offenders.append(f"{name}:{lineno}")
        self.assertEqual(offenders, [], f"plain space before ' · ' outside <title>: {offenders}")

    def test_title_block_is_exempt(self):
        text = (TEMPLATES_DIR / "goal.html").read_text(encoding="utf-8")
        self.assertIn("{{ goal.title }} · {{ t('app.name') }}", text)

    def test_goal_detail_plan_week_label_renders_with_a_non_breaking_separator(self):
        conn = _mkconn_http(self)
        gid = _horizonte(conn)
        today = date(2027, 4, 5)
        monday = fechas.lunes_de(today)
        conn.execute(
            "INSERT INTO horizonte_semana (horizonte_goal_id, person_id, week_start, titulo, nota, creado_en) "
            "VALUES (?, 1, ?, 'Semana de prueba', NULL, datetime('now'))", (gid, monday.isoformat()))
        conn.commit()
        with mock.patch.object(comun, "_today_local", return_value=today):
            r = client.get(f"/goals/{gid}")
        self.assertEqual(r.status_code, 200)
        self.assertIn("&nbsp;· Semana de prueba", r.text)
        self.assertNotIn(" · Semana de prueba", r.text)


class PercentGluedTest(unittest.TestCase):
    """Ruling 3: a percent sign sticks to its number wherever the string already had a space
    there (now U+00A0), and stays glued where it never had one -- never a new space."""

    def test_i18n_catalogues_have_no_breakable_space_before_percent(self):
        offenders = []
        for name in ("es.json", "en.json"):
            table = json.loads((I18N_DIR / name).read_text(encoding="utf-8"))
            for key, value in table.items():
                if isinstance(value, str) and _BREAKABLE_SPACE_PCT_RE.search(value):
                    offenders.append(f"{name}:{key}")
        self.assertEqual(offenders, [], f"breakable space before '%': {offenders}")

    def test_python_sites_have_no_breakable_space_before_percent(self):
        offenders = []
        for rel in ("body/rutas/hoy.py", "body/rutas/entreno_sesion.py"):
            text = (ROOT / rel).read_text(encoding="utf-8")
            for m in _BREAKABLE_SPACE_PCT_RE.finditer(text):
                lineno = text.count("\n", 0, m.start()) + 1
                offenders.append(f"{rel}:{lineno}")
        self.assertEqual(offenders, [], f"breakable space before '%': {offenders}")

    def test_es_percent_strings_now_carry_a_non_breaking_space(self):
        es = json.loads((I18N_DIR / "es.json").read_text(encoding="utf-8"))
        self.assertIn(" %", es["today.dia.reentrada"])
        self.assertIn(" %", es["asistente.propuesta.reentrada"])

    def test_en_percent_strings_that_never_had_a_space_stay_glued(self):
        en = json.loads((I18N_DIR / "en.json").read_text(encoding="utf-8"))
        self.assertNotIn(" %", en["today.dia.reentrada"])
        self.assertNotIn(" %", en["today.dia.reentrada"])
        self.assertIn("{pct}%", en["today.dia.reentrada"])

    def test_already_glued_percent_entries_are_unchanged(self):
        es = json.loads((I18N_DIR / "es.json").read_text(encoding="utf-8"))
        en = json.loads((I18N_DIR / "en.json").read_text(encoding="utf-8"))
        self.assertEqual(es["goals.plan.bloque_descarga_pct"], "Metas al {pct}% esta semana.")
        self.assertEqual(en["goals.plan.bloque_descarga_pct"], "Targets at {pct}% this week.")
        self.assertEqual(es["entreno_sesion.esfuerzo.zona_alta"], "{pct}% del tiempo en zonas 4 y 5")
        self.assertEqual(en["entreno_sesion.esfuerzo.zona_alta"], "{pct}% of the time in zones 4 and 5")

    def test_dia_screens_part_weight_percent_is_non_breaking(self):
        source = (ROOT / "body/rutas/hoy.py").read_text(encoding="utf-8")
        self.assertIn('f"{round(p.weight * 100)} %"', source)

    def test_ayuno_zona_alta_percent_had_no_space_and_still_has_none(self):
        source = (ROOT / "body/rutas/entreno_sesion.py").read_text(encoding="utf-8")
        self.assertIn('f"{t.num(round(valor * 100))}%"', source)


if __name__ == "__main__":
    unittest.main()
