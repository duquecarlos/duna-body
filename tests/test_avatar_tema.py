"""BODY-CUERPO-VISTA-TEMA-OSCURO-1: the guard that keeps the dark-theme avatar bug from coming
back, on the three things that caused it -- a `screen` blend on a layer painted for a light
ground, a stage that follows the theme into a dark background, and a second, muddier art variant
for dark theme. Reads body.css, the figure's template and its script; no request, no database.

This venv has no headless browser, so it cannot pixel-diff the rendered page. The visual check
the orchestrator runs instead: open Hoy, Turnos and Tendencias at 375px width in both the light
and the dark system theme, both the 2D figure and the 3D spin -- the trained-muscle glow should
read as a soft green shadow sitting inside the painted figure in every one of those four
combinations, never a flat block spilling onto the background, and the figure's own paper stage
should look the same warm light colour in both themes.
"""
import re
import unittest
from pathlib import Path

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

from body import anatomia
from body.i18n import T

ROOT = Path(__file__).resolve().parent.parent
CSS_PATH = ROOT / "body" / "static" / "body.css"
JS_PATH = ROOT / "body" / "static" / "cuerpo-vista.js"
TEMPLATE_PATH = ROOT / "body" / "templates" / "_cuerpo_vista.html"
ART_DIR = ROOT / "body" / "static" / "anatomia"

_AVATAR_KEYWORD = re.compile(r"cuerpo-vista|cuerpo3d|giro")
_HEX6 = re.compile(r"#[0-9A-Fa-f]{6}")


def _T():
    return T("es")


def _reglas(css: str):
    """Every top-level `selector{body}` pair, in source order -- comments stripped first so a
    `*/` right before a selector never leaks into its own capture."""
    sin_comentarios = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    return re.findall(r"([^{}]+)\{([^}]*)\}", sin_comentarios)


def _luma(hexcolor: str) -> float:
    h = hexcolor.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    return 0.299 * r + 0.587 * g + 0.114 * b


class NingunaCapaUsaScreenTest(unittest.TestCase):
    """Check (a): no rule naming cuerpo-vista, cuerpo3d or giro sets `mix-blend-mode:screen`, and
    no dark-theme-scoped rule for one of those layers sets a blend at all (the old shape of the
    bug: a `:root[data-theme="dark"] .capa{mix-blend-mode:...}` override)."""

    def setUp(self):
        self.css = CSS_PATH.read_text(encoding="utf-8")

    def test_no_avatar_layer_sets_screen(self):
        for selector, body in _reglas(self.css):
            if _AVATAR_KEYWORD.search(selector) and "mix-blend-mode" in body:
                self.assertNotIn("screen", body, f"{selector.strip()!r} sets mix-blend-mode:screen")

    def test_no_dark_scoped_rule_overrides_an_avatar_layers_blend(self):
        self.assertNotRegex(
            self.css,
            r'data-theme="dark"\]\s*[^{]*(cuerpo-vista|cuerpo3d|giro)[^{]*\{[^}]*mix-blend-mode')


class UnaSolaTarimaClaraTest(unittest.TestCase):
    """Check (b): `.cuerpo-vista-track` and `.giro-escena` share one background variable (the 3D
    stage's background moved from the unclipped `.cuerpo3d-track` container to `.giro-escena`
    itself, BODY-CUERPO-GIRO-ESCENARIO-1 ruling 1), and that variable's dark-theme value is a light
    colour (lighter than the light theme's own --ink), so neither stage ever goes dark in dark
    theme."""

    def setUp(self):
        self.css = CSS_PATH.read_text(encoding="utf-8")

    def _background_var(self, selector_target: str) -> str:
        for selector, body in _reglas(self.css):
            partes = [p.strip() for p in selector.split(",")]
            if selector_target in partes and "background" in body:
                m = re.search(r"background:\s*var\((--[\w-]+)\)", body)
                self.assertIsNotNone(m, f"{selector_target} has no var() background: {body!r}")
                return m.group(1)
        self.fail(f"no rule assigns a background to {selector_target}")

    def test_both_tracks_share_the_same_background_variable(self):
        claro_var = self._background_var(".cuerpo-vista-track")
        giro_var = self._background_var(".giro-escena")
        self.assertEqual(claro_var, giro_var,
                          ".cuerpo-vista-track and .giro-escena must resolve to the same stage")

    def test_the_shared_variables_dark_value_is_a_light_colour(self):
        varname = self._background_var(".cuerpo-vista-track")
        m_dark = re.search(r':root\[data-theme="dark"\]\{[^}]*' + re.escape(varname) + r':\s*(#[0-9A-Fa-f]{6})',
                            self.css)
        m_ink = re.search(r':root\{[^}]*--ink:\s*(#[0-9A-Fa-f]{6})', self.css)
        self.assertIsNotNone(m_dark, f"{varname} not declared in the dark :root[data-theme=dark] block")
        self.assertIsNotNone(m_ink, "--ink not declared in the light :root block")
        self.assertGreater(_luma(m_dark.group(1)), _luma(m_ink.group(1)),
                            f"{varname}'s dark value {m_dark.group(1)} is not a light colour")


class UnSoloSetDeArteTest(unittest.TestCase):
    """Check (c): nothing names a `-oscuro` art file any more, and none exists on disk."""

    def test_template_names_no_oscuro_art(self):
        text = TEMPLATE_PATH.read_text(encoding="utf-8")
        self.assertNotIn("-oscuro", text)

    def test_script_names_no_oscuro_art(self):
        text = JS_PATH.read_text(encoding="utf-8")
        self.assertNotIn("oscuro", text)

    def test_no_python_module_names_oscuro_art(self):
        for path in (ROOT / "body").rglob("*.py"):
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("-oscuro", text, f"{path.relative_to(ROOT)} still names -oscuro art")

    def test_no_oscuro_file_exists_on_disk(self):
        self.assertEqual(list(ART_DIR.glob("*oscuro*")), [])


class TodoArchivoSolicitableExisteTest(unittest.TestCase):
    """Check (d): every art file the template can ever request (every view, every screen) exists
    on disk, in the one claro-only shape."""

    def test_every_view_every_screen_has_its_claro_file(self):
        for pantalla in anatomia.VISTAS_POR_PANTALLA:
            for v in anatomia.contexto(_T(), pantalla):
                if v["nitida"]:
                    for ancho in ("800", "1440"):
                        path = ART_DIR / f"{v['imagen']}-claro-{ancho}.webp"
                        self.assertTrue(path.exists(), f"{pantalla}/{v['id']}: missing {path.name}")
                else:
                    path = ART_DIR / f"{v['imagen']}-claro.webp"
                    self.assertTrue(path.exists(), f"{pantalla}/{v['id']}: missing {path.name}")


if __name__ == "__main__":
    unittest.main()
