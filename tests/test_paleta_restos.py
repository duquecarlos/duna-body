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
    """Ruling 4b: on phone width, main's bottom padding reserves the floating assistant button's
    own height and gap, plus the tab bar's height, plus the safe-area inset, so the last card can
    scroll fully clear of the button rather than stopping short under it -- every number here is
    read from the real .asis-btn/.tabs/main declarations in body.css, never a second literal."""

    def setUp(self):
        self.css = BODY_CSS_PATH.read_text(encoding="utf-8")

    def _rule_block(self, selector_prefix):
        i = self.css.index(selector_prefix)
        return self.css[i:self.css.index("}", i) + 1]

    def test_padding_expression_is_built_from_the_real_button_and_bar_sizes(self):
        btn_block = self._rule_block(".asis-btn{")
        m_height = re.search(r"width:(\d+)px;height:(\d+)px", btn_block)
        self.assertIsNotNone(m_height, "no square width/height on .asis-btn")
        btn_height = m_height.group(2)

        m_phone_offset = re.search(
            r"@media \(max-width:1023\.98px\)\{\.asis-btn\{bottom:calc\((\d+)px \+ (\d+)px \+ "
            r"env\(safe-area-inset-bottom\)\)\}\}",
            self.css)
        self.assertIsNotNone(m_phone_offset, "no phone-width bottom offset override on .asis-btn")
        tabs_height_from_btn, gap = m_phone_offset.group(1), m_phone_offset.group(2)

        tabs_block = self._rule_block(".tabs{")
        m_tabs_height = re.search(r"height:(\d+)px", tabs_block)
        self.assertIsNotNone(m_tabs_height, "no height on .tabs")
        tabs_height = m_tabs_height.group(1)
        self.assertEqual(tabs_height_from_btn, tabs_height,
                          "the button's own phone-width offset no longer matches .tabs's real height")

        main_block = self._rule_block("main{max-width:760px")
        expected = f"calc({btn_height}px + {gap}px + {tabs_height}px + env(safe-area-inset-bottom)"
        self.assertIn(expected, main_block,
                       "main's phone-width bottom padding is not built from the button/bar sizes")
        self.assertIn("var(--asis-pad,0px)", main_block,
                       "main's phone-width bottom padding dropped the docked-assistant reserve")


if __name__ == "__main__":
    unittest.main()
