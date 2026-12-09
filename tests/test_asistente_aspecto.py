"""BODY-ASISTENTE-ASPECTO-LOTES-1: the assistant's own look, ported from Main's agent-ui-v2 pack
(duna-lotes-ui b0be7b38, contracts/agent-ui-v2/lotes-b0be7b38/). Spot-checks the resolved CSS
values the README's section 2 table names, the DOM order the pack's panel JSX carries, the
reduced-motion/Save-Data guard, and that no model text is ever written through raw HTML. Invented
demo data only.
"""
import re
import unittest
from pathlib import Path

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

_STATIC = Path(__file__).resolve().parent.parent / "body" / "static"
_TEMPLATES = Path(__file__).resolve().parent.parent / "body" / "templates"


class AsistenteCssTokensTest(unittest.TestCase):
    """README section 2's own values -- ink #141311 (Main's ruling over Lotes' #121212), the
    accent #F59E0B, the 1024px breakpoint, the launcher's 48px/bottom 88/right 16/z-index 4, the
    docked column's 400px, the bubble's 12 12 4 12 radius, send's radius 14, the dots' 1.2s."""

    @classmethod
    def setUpClass(cls):
        cls.css = (_STATIC / "asistente.css").read_text(encoding="utf-8")

    def test_ink_is_141311_light_edebe6_dark_main_ruling_over_lotes_121212(self):
        self.assertIn("--asis-ink:#141311", self.css)
        self.assertIn("--asis-ink:#EDEBE6", self.css)
        # Lotes' own #121212 appears only in this file's own header comment, documenting the
        # deviation -- never as a declared token value.
        self.assertNotIn(":#121212", self.css)

    def test_accent_is_lotes_own_f59e0b(self):
        self.assertIn("--asis-accent:#F59E0B", self.css)
        self.assertIn("--asis-accent-soft:#FBE9C6", self.css)

    def test_shadows_use_201917_not_the_packs_181818(self):
        # The pack's own rgba(18,18,18,...) is named once, in this file's own header comment,
        # documenting the substitution -- never in a declared --asis-shadow-* value.
        corpo = self.css.split("*/", 1)[1]
        self.assertIn("rgba(20,19,17,", corpo)
        self.assertNotIn("rgba(18,18,18,", corpo)

    def test_the_1024_breakpoint_is_the_only_one_the_assistant_uses(self):
        self.assertIn("min-width:1024px", self.css)
        self.assertIn("max-width:1023.98px", self.css)
        self.assertNotIn("768px", self.css)

    def test_launcher_is_48px_bottom_88_right_16_z_index_4(self):
        btn = self.css.split(".asis-btn{", 1)[1].split("}", 1)[0]
        self.assertIn("width:48px", btn)
        self.assertIn("height:48px", btn)
        self.assertIn("bottom:88px", btn)
        self.assertIn("right:16px", btn)
        self.assertIn("z-index:4", btn)

    def test_panel_z_index_is_the_named_property_set_to_31_and_drag_strip_is_10(self):
        # BODY-ASISTENTE-MOVIL-1: the panel's z-index now comes from one named custom
        # property (--asis-z-panel) rather than a literal, so the value lives in one place.
        panel = self.css.split(".asis-panel{", 1)[1].split("}", 1)[0]
        self.assertIn("z-index:var(--asis-z-panel)", panel)
        self.assertIn("--asis-z-panel:31", self.css)
        self.assertIn("z-index:10", self.css.split(".asis-resize{", 1)[1].split("}", 1)[0])

    def test_docked_width_defaults_to_400px(self):
        self.assertIn("--asis-w:400px", self.css)

    def test_user_bubble_radius_is_12_12_4_12(self):
        bubble = self.css.split(".asis-msg-q{", 1)[1].split("}", 1)[0]
        self.assertIn("border-radius:12px 12px 4px 12px", bubble)

    def test_send_button_radius_is_14(self):
        enviar = self.css.split(".asis-enviar{", 1)[1].split("}", 1)[0]
        self.assertIn("var(--asis-radius-button)", enviar)
        self.assertIn("--asis-radius-button:14px", self.css)

    def test_waiting_dots_run_at_1_2s(self):
        self.assertIn("asistente-punto 1.2s", self.css)

    def test_body_css_carries_no_asis_rule(self):
        body_css = (_STATIC / "body.css").read_text(encoding="utf-8")
        self.assertNotRegex(body_css, r"\n\.asis-[a-z]")


class AsistenteDomOrderTest(unittest.TestCase):
    """base.html carries the pack's DOM order: header (eyebrow, size, nueva, historial, cerrar),
    the quota meter, the thread with its live region, then the composer (attach, input, mic,
    send); the rail; and no model picker (ruling 6: out of scope for this slice)."""

    @classmethod
    def setUpClass(cls):
        cls.html = (_TEMPLATES / "base.html").read_text(encoding="utf-8")

    def test_header_order_eyebrow_size_nueva_historial_cerrar(self):
        h = self.html
        self.assertLess(h.index("asis-eyebrow"), h.index('id="asis-size"'))
        self.assertLess(h.index('id="asis-size"'), h.index('id="asis-nueva"'))
        self.assertLess(h.index('id="asis-nueva"'), h.index('id="asis-historial"'))
        self.assertLess(h.index('id="asis-historial"'), h.index('id="asis-cerrar"'))

    def test_quota_meter_sits_under_the_header_row(self):
        self.assertLess(self.html.index('id="asis-cuota"'), self.html.index('id="asis-mensajes"'))

    def test_composer_order_attach_input_mic_send(self):
        h = self.html
        self.assertLess(h.index('id="asis-adjuntar"'), h.index('id="asis-input"'))
        self.assertLess(h.index('id="asis-input"'), h.index('id="asis-voz"'))
        self.assertLess(h.index('id="asis-voz"'), h.index('class="asis-enviar'))

    def test_the_rail_is_present(self):
        self.assertIn('id="asis-riel"', self.html)
        self.assertIn('id="asis-riel-btn"', self.html)

    def test_no_model_picker(self):
        self.assertNotIn("asis-modelo", self.html)

    def test_historial_button_and_counter_are_present_ruling_12(self):
        self.assertIn('id="asis-historial"', self.html)
        self.assertIn('id="asis-cuota"', self.html)
        self.assertNotIn(">+<", self.html.split('id="asis-nueva"', 1)[1].split("</button>", 1)[0])

    def test_size_button_has_no_square_placeholder_glyph(self):
        size_block = self.html.split('id="asis-size"', 1)[1].split("</button>", 1)[0]
        self.assertNotIn("□", size_block)  # the old "□"
        self.assertNotIn(">title<", size_block)

    def test_aria_modal_is_never_static_in_the_markup(self):
        self.assertNotIn('aria-modal="true"', self.html)


class AssistantJsMotionGuardTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = (_STATIC / "assistant.js").read_text(encoding="utf-8")

    def test_reduced_motion_or_save_data_guard_exists(self):
        self.assertIn("function movimientoReducido()", self.text)
        self.assertIn("prefers-reduced-motion: reduce", self.text)
        self.assertIn("navigator.connection", self.text)
        self.assertIn("saveData", self.text)

    def test_the_mic_pulse_is_gated_by_the_guard(self):
        idx_guard = self.text.index("function movimientoReducido()")
        idx_use = self.text.index("if (!movimientoReducido()) vozBtn.classList.add(\"asistente-grabando\")")
        self.assertGreater(idx_use, idx_guard)

    def test_no_raw_html_assignment_with_model_text_and_no_eval(self):
        self.assertNotIn("innerHTML", self.text)
        self.assertNotIn("eval(", self.text)

    def test_mic_icon_swap_toggles_hidden_never_writes_raw_html(self):
        self.assertIn("vozIconoReposo.hidden = true", self.text)
        self.assertIn("vozIconoGrabando.hidden = false", self.text)

    def test_size_icon_swap_toggles_hidden_too(self):
        self.assertIn("function iconoTamano()", self.text)
        self.assertIn("sizeIconoRight.hidden = completo", self.text)
        self.assertIn("sizeIconoLeft.hidden = !completo", self.text)


class AssistantJsGeometryTest(unittest.TestCase):
    """ruling 12: lado 400px; amplio half the window; completo fills the content area but leaves
    the nav rail visible; the page always keeps 480px and the panel is at most half the window."""

    @classmethod
    def setUpClass(cls):
        cls.text = (_STATIC / "assistant.js").read_text(encoding="utf-8")

    def test_constants_match_the_pack(self):
        self.assertIn("var ANCHO_PANEL_MINIMO = 400;", self.text)
        self.assertIn("var ANCHO_PAGINA_MINIMO = 480;", self.text)

    def test_the_dock_rule_reads_min_half_window_minus_nav_minus_480(self):
        self.assertIn("Math.min(vw * 0.5, vw - anchoNav() - ANCHO_PAGINA_MINIMO)", self.text)

    def test_next_size_cycle_is_lado_amplio_completo_lado(self):
        self.assertIn('var TAMANOS = ["lado", "amplio", "completo"];', self.text)
        self.assertIn("function siguienteTamano(t)", self.text)

    def test_size_button_aria_label_names_the_next_size(self):
        self.assertIn("function etiquetaSiguienteTamano(t)", self.text)
        self.assertIn("i18n.tamano.panel_lateral", self.text)
        self.assertIn("i18n.tamano.panel_ancho", self.text)
        self.assertIn("i18n.tamano.pantalla_completa", self.text)

    def test_localstorage_keys_are_bodys_own_prefix(self):
        self.assertIn('"body:asistente-tamano"', self.text)
        self.assertIn('"body:asistente-abierto"', self.text)
        self.assertNotIn("duna-lotes:", self.text)

    def test_aria_modal_set_only_while_covering(self):
        self.assertIn("function cubre()", self.text)
        self.assertIn('panelEl.setAttribute("aria-modal", "true")', self.text)
        self.assertIn('panelEl.removeAttribute("aria-modal")', self.text)


class AssistantMarginWriterTest(unittest.TestCase):
    """ORCH-CARLOS-DELEGATES-TIER-1-1 ruling 10: --asis-mr (main's own right margin) has exactly
    one writer, `actualizarMargen`, and that writer gives the closed, desktop state the rail's own
    MEASURED width -- never a bare "0px" -- the 56px strip a hardcoded zero left overlapping the
    page's right edge from 1024px with the panel closed."""

    @classmethod
    def setUpClass(cls):
        cls.text = (_STATIC / "assistant.js").read_text(encoding="utf-8")

    def test_asis_mr_is_written_only_inside_actualizarMargen(self):
        self.assertIn("function actualizarMargen(px)", self.text)
        cuerpo = self.text.split("function actualizarMargen(px)", 1)[1].split("\n  function aplicarTamano", 1)[0]
        total = self.text.count('setProperty("--asis-mr"')
        dentro = cuerpo.count('setProperty("--asis-mr"')
        self.assertGreaterEqual(dentro, 1)
        self.assertEqual(total, dentro, "a write to --asis-mr happens outside actualizarMargen too")

    def test_the_one_writer_measures_the_rail_for_the_closed_desktop_state(self):
        cuerpo = self.text.split("function actualizarMargen(px)", 1)[1].split("\n  function aplicarTamano", 1)[0]
        self.assertIn("!panelAbierto", cuerpo)
        self.assertIn("rielEl", cuerpo)
        self.assertIn("getBoundingClientRect", cuerpo)

    def test_runs_on_close_resize_and_initial_closed_load(self):
        cerrar_cuerpo = self.text.split("function cerrar(explicito)", 1)[1].split("\n  }\n", 1)[0]
        self.assertIn("actualizarMargen();", cerrar_cuerpo)
        resize_cuerpo = self.text.split('addEventListener("resize"', 1)[1].split("});", 1)[0]
        self.assertIn("actualizarMargen();", resize_cuerpo)
        init_cuerpo = self.text.split('abiertoGuardado === "0"', 1)[1].split("} else {", 1)[0]
        self.assertIn("actualizarMargen();", init_cuerpo)


class AsistentePanelStackingGuardTest(unittest.TestCase):
    """BODY-ASISTENTE-MOVIL-1: a static CSS check (these tests have no browser, so no real
    layout) that the panel's effective z-index outranks every fixed/sticky element body.css
    declares its own z-index for -- on a phone the panel must sit above Body's own chrome
    (the bottom tab bar first measured hiding the composer), never under it."""

    _COMMENT_RE = re.compile(r"/\*.*?\*/", re.S)
    _RULE_RE = re.compile(r"([^{}]+)\{([^{}]*)\}")
    _ZINDEX_RE = re.compile(r"z-index\s*:\s*([\w()-]+)")

    @classmethod
    def setUpClass(cls):
        cls.asis_css = cls._COMMENT_RE.sub("", (_STATIC / "asistente.css").read_text(encoding="utf-8"))
        cls.body_css = cls._COMMENT_RE.sub("", (_STATIC / "body.css").read_text(encoding="utf-8"))

    def _custom_prop_value(self, name):
        m = re.search(re.escape(name) + r"\s*:\s*(-?\d+)", self.asis_css)
        self.assertIsNotNone(m, f"{name} is not declared in asistente.css")
        return int(m.group(1))

    def _panel_z_index(self):
        panel = self.asis_css.split(".asis-panel{", 1)[1].split("}", 1)[0]
        m = self._ZINDEX_RE.search(panel)
        self.assertIsNotNone(m, ".asis-panel declares no z-index")
        raw = m.group(1)
        var_match = re.fullmatch(r"var\((--[\w-]+)(?:,[^)]*)?\)", raw)
        if var_match:
            return self._custom_prop_value(var_match.group(1))
        return int(raw)

    def _body_fixed_or_sticky_zindexes(self):
        """(selector, z-index) for every top-level body.css rule that sets
        position:fixed or position:sticky AND its own z-index. A fixed/sticky element with no
        z-index of its own (`.musculo-dialog`, a native <dialog> that opens with showModal()
        into the browser's top layer, outside the normal stacking order entirely) is not a
        stacking competitor and is correctly left out."""
        found = []
        for sel, body in self._RULE_RE.findall(self.body_css):
            if not re.search(r"position\s*:\s*(fixed|sticky)", body):
                continue
            zm = self._ZINDEX_RE.search(body)
            if zm:
                found.append((sel.strip(), int(zm.group(1))))
        return found

    def test_dialog_has_no_zindex_and_is_confirmed_unaffected_top_layer(self):
        dialog = self.body_css.split(".musculo-dialog{", 1)[1].split("}", 1)[0]
        self.assertIn("position:fixed", dialog)
        self.assertNotIn("z-index", dialog)

    def test_panel_outranks_every_fixed_or_sticky_zindex_body_css_declares(self):
        panel_z = self._panel_z_index()
        competitors = self._body_fixed_or_sticky_zindexes()
        self.assertTrue(competitors, "no fixed/sticky z-index found in body.css to compare .asis-panel against")
        for selector, z in competitors:
            self.assertGreater(
                panel_z, z,
                f".asis-panel's effective z-index ({panel_z}) must be greater than "
                f"{selector}'s z-index ({z}) so the assistant panel sits above Body's own fixed/sticky chrome")

    def test_the_panel_zindex_property_itself_is_31(self):
        self.assertEqual(self._custom_prop_value("--asis-z-panel"), 31)


if __name__ == "__main__":
    unittest.main()
