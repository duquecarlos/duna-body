"""BODY-PALETA-RESTOS-1: the stale spots BODY-PALETA-COMPARTIDA-1 (67e01cb) left behind when it
moved Body to the warm personal palette -- Ajustes' theme toggle never explicitly set 'light'
(ruling 2), the PWA manifest still carried the old grey/black colours (ruling 3), and the floating
assistant button could cover a scrolled card's last lines (ruling 4b). The giro hatch colour
(ruling 1) is fixed in tests/test_giro.py itself, next to the literals it pins.

Reads the real static files with the stdlib only, the same approach tests/test_paleta_compartida.py
already uses -- no request, no database.
"""
import json
import re
import unittest
from pathlib import Path

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "body" / "static"
TEMPLATES = ROOT / "body" / "templates"
AJUSTES_TEMA_JS = STATIC / "ajustes_tema.js"
MANIFEST_PATH = STATIC / "manifest.webmanifest"
PALETA_CSS_PATH = STATIC / "paleta-personal.css"
BODY_CSS_PATH = STATIC / "body.css"
ASISTENTE_CSS_PATH = STATIC / "asistente.css"
BASE_HTML_PATH = TEMPLATES / "base.html"


class AjustesTemaExplicitLightTest(unittest.TestCase):
    """Ruling 2: the Ajustes theme toggle sets data-theme to 'light' or 'dark' explicitly for
    those two choices, exactly as tema.js does (BODY-PALETA-COMPARTIDA-1) -- never merely clearing
    the attribute for light, which would let a system-dark device's own @media fallback (ruling 1
    of that slice) override an explicit light choice until the page reloads. The third ('auto' /
    system) choice keeps clearing the attribute, so the page tracks a live system-preference
    change through the CSS media query rather than freezing to whatever 'auto' resolved to at the
    moment it was chosen."""

    def setUp(self):
        self.js = AJUSTES_TEMA_JS.read_text(encoding="utf-8")

    def _theme_apply_block(self):
        inicio = self.js.index("seg('body.theme'")
        fin = self.js.index("seg('body.ancho'")
        return self.js[inicio:fin]

    def test_light_choice_sets_the_attribute_explicitly_never_deletes_it(self):
        bloque = self._theme_apply_block()
        i = bloque.index("cur==='light'")
        fin = bloque.index("else", i)
        rama = bloque[i:fin]
        self.assertIn("dataset.theme='light'", rama)
        self.assertNotIn("delete", rama)

    def test_dark_choice_also_sets_the_attribute_explicitly(self):
        bloque = self._theme_apply_block()
        i = bloque.index("cur==='dark'")
        fin = bloque.index("else", i)
        rama = bloque[i:fin]
        self.assertIn("dataset.theme='dark'", rama)
        self.assertNotIn("delete", rama)

    def test_the_remaining_system_choice_still_clears_the_attribute(self):
        bloque = self._theme_apply_block()
        self.assertIn("else delete document.documentElement.dataset.theme", bloque)


class ManifestColoursTest(unittest.TestCase):
    """Ruling 3: background_color is the light --paper of paleta-personal.css; theme_color is the
    light theme-color meta in base.html -- both read from their real source here, never a second
    hard-coded hex."""

    def _light_paper(self):
        css = PALETA_CSS_PATH.read_text(encoding="utf-8")
        m = re.search(r":root\{[^}]*--paper:(#[0-9A-Fa-f]{6})", css)
        self.assertIsNotNone(m, "no --paper in paleta-personal.css's bare :root{...} block")
        return m.group(1)

    def _light_theme_color_meta(self):
        html = BASE_HTML_PATH.read_text(encoding="utf-8")
        # Deliberately matches only a theme-color meta with no other attribute before `>` -- the
        # dark one carries a `media="(prefers-color-scheme: dark)"` attribute and so never matches.
        m = re.search(r'<meta name="theme-color" content="(#[0-9A-Fa-f]{6})">', html)
        self.assertIsNotNone(m, "no light theme-color meta (with no media attribute) in base.html")
        return m.group(1)

    def test_background_color_matches_the_light_paper_token(self):
        manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
        self.assertEqual(manifest["background_color"], self._light_paper())

    def test_theme_color_matches_the_light_meta(self):
        manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
        self.assertEqual(manifest["theme_color"], self._light_theme_color_meta())


class AsisBtnClearanceTest(unittest.TestCase):
    """Ruling 4b, re-derived for BODY-ASISTENTE-ASPECTO-LOTES-1: the assistant launcher's own
    look (and its fixed `bottom` offset) now lives in asistente.css, Lotes' flat 88px rather than
    a value built from the tab bar's own height. body.css's main{} padding reserve stays a static
    fallback literal (assistant.js's medirBoton() overrides it with the real measured height via
    --asis-pad at runtime, unchanged by this slice) -- so the guard here is a clearance inequality,
    not an equality: the launcher's bottom offset must clear the tab bar's own height plus a
    minimum 8px gap, both read from the real .asis-btn/.tabs declarations, never a second literal."""

    def setUp(self):
        self.body_css = BODY_CSS_PATH.read_text(encoding="utf-8")
        self.asis_css = ASISTENTE_CSS_PATH.read_text(encoding="utf-8")

    def _rule_block(self, css, selector_prefix):
        i = css.index(selector_prefix)
        return css[i:css.index("}", i) + 1]

    def test_launcher_bottom_offset_clears_the_tab_bar(self):
        btn_block = self._rule_block(self.asis_css, ".asis-btn{")
        m_bottom = re.search(r"bottom:(\d+)px", btn_block)
        self.assertIsNotNone(m_bottom, "no fixed bottom offset on .asis-btn")
        btn_bottom = int(m_bottom.group(1))

        tabs_block = self._rule_block(self.body_css, ".tabs{")
        m_tabs_height = re.search(r"height:(\d+)px", tabs_block)
        self.assertIsNotNone(m_tabs_height, "no height on .tabs")
        tabs_height = int(m_tabs_height.group(1))

        min_gap = 8
        self.assertGreaterEqual(btn_bottom, tabs_height + min_gap,
                                 "the launcher's bottom offset no longer clears the tab bar by the "
                                 "minimum gap")

        main_block = self._rule_block(self.body_css, "main{max-width:760px")
        self.assertIn("var(--asis-pad,0px)", main_block,
                       "main's phone-width bottom padding dropped the docked-assistant reserve")


if __name__ == "__main__":
    unittest.main()
