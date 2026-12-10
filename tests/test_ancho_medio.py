"""BODY-ANCHO-MEDIO-1: two layout faults the desk saw live and the orchestrator reproduced with
demo data -- (A) between 769 and 1023px every page's content hugged the right edge (a closed
assistant's --asis-mr still pinned main's margin-right), and (B) the phone header spent three rows
above the hero. Both tests this slice adds, under tests/_isolate.py's own import guard."""
from tests import _isolate  # noqa: F401,E402

import json
import pathlib
import re
import tempfile
import unittest

from fastapi.testclient import TestClient

from body import config, db, demo, identity, web
from tests.test_cuenta_rp import SUB
from tests.test_duna_menu import _MenuHostedTestCase, _consentir

ROOT = pathlib.Path(__file__).resolve().parent.parent
STATIC = ROOT / "body" / "static"
TEMPLATES = ROOT / "body" / "templates"
I18N_DIR = ROOT / "body" / "i18n"

BASE_HTML = (TEMPLATES / "base.html").read_text(encoding="utf-8")
BODY_CSS = (STATIC / "body.css").read_text(encoding="utf-8")
ASSISTANT_JS = (STATIC / "assistant.js").read_text(encoding="utf-8")


def _block(css: str, selector: str) -> str:
    """The exact `{...}` body of a top-level, single, literal-text `selector{...}` rule."""
    m = re.search(re.escape(selector) + r"\{([^}]*)\}", css)
    assert m, f"no rule found for {selector!r}"
    return m.group(1)


# ---------------------------------------------------------------------------------------------
# Fault (A): main's own right margin, below 1024px.
# ---------------------------------------------------------------------------------------------

class MainMarginFallsBackToAutoTest(unittest.TestCase):
    """body.css ruling 1: the plain `main` rule carries no margin-right of its own any more (so
    its `margin:0 auto` centres it); margin-right only exists on a NEW, attribute-gated rule."""

    def test_main_rule_declares_no_margin_right(self):
        main_body = _block(BODY_CSS, "main")
        self.assertIn("margin:0 auto", main_body)
        self.assertNotIn("margin-right", main_body)

    def test_margin_right_lives_only_on_the_docked_attribute_selector(self):
        self.assertIn('html[data-asis-acoplado] main{margin-right:var(--asis-mr', BODY_CSS)
        # exactly one declarer of margin-right for `main`, anywhere in the file
        self.assertEqual(BODY_CSS.count("margin-right:var(--asis-mr"), 1)


class AssistantNeverForcesZeroTest(unittest.TestCase):
    """assistant.js ruling 1: no bare "0px" write to --asis-mr survives anywhere, and the ONLY
    branch that applies below 1024px (esMovil()) removes both the property and the attribute
    rather than writing anything -- the exact fix for the measured 769-1023px bug, since body.css's
    plain `main{margin:0 auto}` then governs unconditionally in that range."""

    def test_no_bare_zero_px_write(self):
        self.assertNotIn('setProperty("--asis-mr", "0px")', ASSISTANT_JS)

    def test_mobile_branch_removes_rather_than_writes(self):
        fn = ASSISTANT_JS.split("function actualizarMargen(px)", 1)[1].split(
            "\n  function aplicarTamano", 1)[0]
        movil = fn.split("if (esMovil())", 1)[1].split("if (!panelAbierto)", 1)[0]
        self.assertIn('removeAttribute("data-asis-acoplado")', movil)
        self.assertIn('removeProperty("--asis-mr")', movil)
        self.assertNotIn("setProperty", movil)

    def test_full_or_overlaid_open_state_also_removes(self):
        # ruling 1's "writes the panel width only while docked open" -- an open panel that is
        # either "completo" or does not fit docked (cabeAcoplado() false) must remove, not 0px.
        fn = ASSISTANT_JS.split("function actualizarMargen(px)", 1)[1].split(
            "\n  function aplicarTamano", 1)[0]
        tail = fn.rsplit("if (!acoplado)", 1)[1]
        self.assertIn('removeAttribute("data-asis-acoplado")', tail.split("return;", 1)[0])
        self.assertIn('removeProperty("--asis-mr")', tail.split("return;", 1)[0])

    def test_docked_open_still_writes_the_panels_own_width(self):
        # unchanged mechanism, now gated behind the SAME attribute body.css reads.
        fn = ASSISTANT_JS.split("function actualizarMargen(px)", 1)[1].split(
            "\n  function aplicarTamano", 1)[0]
        self.assertIn('setProperty("--asis-mr", px + "px")', fn)
        self.assertIn('setAttribute("data-asis-acoplado", "")', fn)


class NarrowRangeIsCenteredRenderedTest(unittest.TestCase):
    """The only way a unit test can see the ACTUAL cascade result (no headless browser here): the
    custom property's one remaining stylesheet default (asistente.css :root, --asis-mr:0px) can
    never again decide main's margin-right, because the override rule that reads --asis-mr is now
    scoped to html[data-asis-acoplado] -- absent by default in every page this app renders, so the
    plain centring rule is what a browser would apply at any width below 1024px on first paint,
    with no JS having run yet."""

    def test_html_tag_carries_no_docked_attribute_by_default(self):
        self.assertNotIn("data-asis-acoplado", BASE_HTML.split("<body>", 1)[0])


# ---------------------------------------------------------------------------------------------
# Fault (B): one top row (menu / help link / demo chip / language switch).
# ---------------------------------------------------------------------------------------------

class OneTopRowSourceShapeTest(unittest.TestCase):
    """base.html ruling 2: a single `.fila-superior` holds everything -- the menu, the help link
    and the demo chip inside the only-wrapping `.fila-superior-izq`, the language switch outside
    it so it can never drop to a second line with the chip."""

    def test_one_row_container_with_the_right_nesting_and_order(self):
        expected = (
            '<div class="fila-superior">\n'
            '  <div class="fila-superior-izq">\n'
            "    {% if filas_duna %}{{ duna_menu.menu(t, filas_duna, 'duna-menu-movil', duna_cuenta_url()) }}{% endif %}\n"
            '    {% if tarea_ctx %}<a class="ayuda-ctx" href="/ayuda#{{ tarea_ctx.id }}">{{ t(\'ayuda.como_se_hace\') }}</a>{% endif %}\n'
            '    {% if demo_activo %}<span class="chip" role="status">{{ t(\'base.modo_demo\') }}</span>{% endif %}\n'
            "  </div>\n"
            "  {% if tab %}{{ idioma_switch_form(t) }}{% endif %}\n"
            "</div>"
        )
        self.assertIn(expected, BASE_HTML)

    def test_old_duna_fila_superior_wrapper_is_gone(self):
        self.assertNotIn("duna-fila-superior", BASE_HTML)

    def test_tarea_ctx_and_demo_are_computed_once_before_the_row(self):
        self.assertIn("{% set tarea_ctx = tarea_en_contexto() %}", BASE_HTML)
        self.assertIn("{% set demo_activo = es_demo() %}", BASE_HTML)


class OneTopRowCssShapeTest(unittest.TestCase):
    """Only `.fila-superior-izq` may wrap -- `.fila-superior` itself (holding the switch) must
    stay nowrap (the browser default), so the switch can never follow the chip to a second line."""

    def test_izq_group_wraps(self):
        self.assertIn("flex-wrap:wrap", _block(BODY_CSS, ".fila-superior-izq"))

    def test_outer_row_does_not_wrap(self):
        self.assertNotIn("flex-wrap", _block(BODY_CSS, ".fila-superior"))

    def test_switch_is_pinned_to_the_end(self):
        self.assertIn(".fila-superior .idioma-switch{margin-left:auto", BODY_CSS)

    def test_every_row_target_stays_44px_tall(self):
        # the help link and the switch button keep their own pre-existing 44px rules untouched.
        self.assertIn("min-height:44px", _block(BODY_CSS, ".ayuda-ctx"))
        self.assertIn("min-height:44px", _block(BODY_CSS, ".idioma-switch-btn"))


def _fresh_client(tc: unittest.TestCase) -> TestClient:
    orig = config.DB_PATH
    tc.addCleanup(lambda: setattr(config, "DB_PATH", orig))
    config.DB_PATH = pathlib.Path(tempfile.mkdtemp(dir=_isolate.TMP)) / "ancho_medio.db"
    conn = db.connect()
    db.init(conn)
    conn.close()
    tc.addCleanup(web.app.dependency_overrides.clear)
    web.app.dependency_overrides[identity.current_person_id] = lambda: 1
    return TestClient(web.app, follow_redirects=False)


def _mark_demo() -> None:
    (config.DB_PATH.parent / demo.MARKER_NAME).write_text("{}", encoding="utf-8")


class RenderedOrderNotHostedTest(unittest.TestCase):
    """Not hosted, a page with a task (Trends carries one -- test_pulido_3.py's own fixture),
    demo on, both languages: help link, then the chip, then the switch, all on one row."""

    def setUp(self):
        self.client = _fresh_client(self)
        _mark_demo()
        self.es = json.loads((I18N_DIR / "es.json").read_text(encoding="utf-8"))
        self.en = json.loads((I18N_DIR / "en.json").read_text(encoding="utf-8"))

    def test_spanish_order_help_then_chip_then_switch(self):
        r = self.client.get("/trends")
        self.assertEqual(r.status_code, 200)
        text = r.text
        self.assertIn('<div class="fila-superior">', text)
        idx_help = text.index("ayuda-ctx")
        idx_chip = text.index(f'role="status">{self.es["base.modo_demo"]}')
        idx_switch = text.index('class="idioma-switch"')
        self.assertLess(idx_help, idx_chip)
        self.assertLess(idx_chip, idx_switch)

    def test_english_order_help_then_chip_then_switch(self):
        self.client.post("/settings/language", data={"lang": "en"})
        r = self.client.get("/trends")
        self.assertEqual(r.status_code, 200)
        text = r.text
        idx_help = text.index("ayuda-ctx")
        idx_chip = text.index(f'role="status">{self.en["base.modo_demo"]}')
        idx_switch = text.index('class="idioma-switch"')
        self.assertLess(idx_help, idx_chip)
        self.assertLess(idx_chip, idx_switch)

    def test_no_duna_menu_rendered_when_not_hosted(self):
        r = self.client.get("/trends")
        self.assertNotIn("duna-menu", r.text)


class RenderedOrderHostedTest(_MenuHostedTestCase):
    """Hosted: the Duna menu joins the same row, before the switch, inside the one container."""

    def test_menu_then_switch_on_one_row(self):
        r = self._sign_in(duna_productos=("body", "lotes"))
        self.assertEqual(r.status_code, 303)
        _consentir(SUB)
        r = self.client.get("/")
        self.assertEqual(r.status_code, 200)
        text = r.text
        self.assertIn('<div class="fila-superior">', text)
        idx_menu = text.index('id="duna-menu-movil"')
        idx_switch = text.index('class="idioma-switch"')
        self.assertLess(idx_menu, idx_switch)

    def test_old_duna_fila_superior_class_absent_from_the_rendered_page(self):
        r = self._sign_in(duna_productos=("body",))
        self.assertEqual(r.status_code, 303)
        _consentir(SUB)
        r = self.client.get("/")
        self.assertNotIn("duna-fila-superior", r.text)


if __name__ == "__main__":
    unittest.main()
