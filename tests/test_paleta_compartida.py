"""BODY-PALETA-COMPARTIDA-1: the shared personal palette -- body/static/paleta-personal.css holds
only the seven warm surface/muted tokens Body shares with Hogar (never an accent, never ink,
which stays skeleton in body.css); body.css keeps every other colour token at today's value.

Reads the real files with the stdlib only (small regex/brace parsing, never a real CSS engine,
the same approach tests/test_avatar_tema.py and tests/test_css_cascada.py already use) -- no
request, no database. Both token tables below are hard-coded against today's main rather than
read from git at test time, per the spec.
"""
import hashlib
import re
import unittest
from pathlib import Path

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

ROOT = Path(__file__).resolve().parent.parent
BODY_CSS_PATH = ROOT / "body" / "static" / "body.css"
PALETA_CSS_PATH = ROOT / "body" / "static" / "paleta-personal.css"
TEMA_JS_PATH = ROOT / "body" / "static" / "tema.js"
CONTRATO_PATH = ROOT / "docs" / "contracts" / "paleta-personal-v1.md"
TEMPLATES_DIR = ROOT / "body" / "templates"

# ---- the two tables, hard-coded against today's main (never read from git at test time) --------

# The seven tokens BODY-PALETA-COMPARTIDA-1 moves into paleta-personal.css, ruling 0's new values.
LIGHT_SHARED = {
    "--paper": "#F2EADD", "--card": "#FBF6EE", "--wash": "#F7F1E7", "--inset": "#E9E0D1",
    "--soft": "#E0D5C3", "--line": "#C7BAA5", "--muted": "#6B6358",
}
DARK_SHARED = {
    "--paper": "#1B1815", "--card": "#24201C", "--wash": "#2A2520", "--inset": "#302A24",
    "--soft": "#3A332C", "--line": "#4E463C", "--muted": "#A99F92",
}

# Every other colour/layout token body.css's own :root declares today -- unchanged by this slice.
LIGHT_BODY_ONLY = {
    "--ink": "#121212", "--ink2": "#4A4844",
    "--amber": "#F59E0B", "--amber-deep": "#7A4E00", "--amber-tint": "#FBE9C6",
    "--danger": "#B3472A", "--info": "#3E5A73", "--ok": "#406F45",
    "--body": "#406F45", "--night": "#3E5A73", "--night-tint": "#DCE3EA", "--day-tint": "#FBE9C6",
    "--est": "#8A6A2E", "--viaje": "#6B4FA0", "--focus": "#3E5A73",
    # BODY-RIEL-CALIDO-1: the rail is warm dark now -- five named tokens, never a literal grey.
    "--rail": "#15120F", "--rail-tinta": "#BDB3A5", "--rail-activo": "#2A2520",
    "--rail-hover": "#24201C", "--rail-press": "#302A24",
    # BODY-HOY-AVATAR-CENTRO-1: renamed from --hoy-figura-min/max/parte once these sized the rail
    # columns instead of the figure's own column.
    "--hoy-panel-min": "280px", "--hoy-panel-max": "400px", "--hoy-panel-parte": "36%",
    # BODY-HOY-AVATAR-CENTRO-2 ruling 1: the desktop three-column rule's own narrower side tracks.
    "--hoy-lado-min": "240px", "--hoy-lado-max": "320px", "--hoy-lado-parte": "24%",
    "--hoy-figura-compacta-max": "min(46svh,420px)",
    "--figura-lienzo": "#FBF3EA",
    "--sistema-corazon": "226,72,64", "--sistema-pulmones": "236,110,110",
    "--sistema-esqueleto": "240,214,150", "--sistema-nervios": "240,190,80",
}
DARK_BODY_ONLY = {
    "--ink": "#F2F1EC", "--ink2": "#C9C6BF", "--amber-deep": "#E0A33A", "--amber-tint": "#3A2E17",
    "--night-tint": "#26313C", "--day-tint": "#3A2E17", "--ok": "#7DB282", "--body": "#7DB282",
    "--danger": "#E07A5F", "--est": "#D9B26A", "--viaje": "#B79CE8", "--figura-lienzo": "#ECE4D9",
    # BODY-PALETA-RESTOS-1 ruling 4: --info gained a dark value (.chip.new read dark-on-dark).
    "--info": "#9DB7CF", "--focus": "#9DB7CF",
}

_SURFACE_TOKENS = ("--paper", "--card", "--wash", "--inset", "--soft", "--line")


def _strip_comments(css: str) -> str:
    return re.sub(r"/\*.*?\*/", "", css, flags=re.S)


def _parse_decls(body: str) -> dict:
    """{prop: value} for a `prop:value;prop:value` declaration body, trimmed."""
    out = {}
    for part in body.split(";"):
        if ":" not in part:
            continue
        prop, _, value = part.partition(":")
        prop = prop.strip()
        value = value.strip()
        if prop:
            out[prop] = value
    return out


def _bare_root_block(css: str) -> str:
    """The exact `:root{...}` block -- never `:root[...]` or `:root:not(...)`, both of which put
    something other than `{` right after `:root`."""
    m = re.search(r":root\{([^}]*)\}", css)
    assert m is not None, "no bare :root{...} block found"
    return m.group(1)


def _dark_attr_block(css: str) -> str:
    m = re.search(r':root\[data-theme="dark"\]\{([^}]*)\}', css)
    assert m is not None, 'no :root[data-theme="dark"]{...} block found'
    return m.group(1)


def _dark_media_block(css: str) -> str:
    m = re.search(r':root:not\(\[data-theme="light"\]\)\{([^}]*)\}', css)
    assert m is not None, 'no :root:not([data-theme="light"]){...} block found'
    return m.group(1)


def _hex_to_rgb(hexcolor: str):
    h = hexcolor.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


class TokenSplitTest(unittest.TestCase):
    """(i): the union of the palette file's :root and body.css's :root declares exactly what
    body.css's own :root declares on today's main -- the seven shared tokens from the palette
    file alone, every other token from body.css alone. Same for the dark set."""

    @classmethod
    def setUpClass(cls):
        cls.body_css = _strip_comments(BODY_CSS_PATH.read_text(encoding="utf-8"))
        cls.paleta_css = _strip_comments(PALETA_CSS_PATH.read_text(encoding="utf-8"))

    def test_light_union_matches_and_shared_tokens_live_only_in_the_palette_file(self):
        body_light = _parse_decls(_bare_root_block(self.body_css))
        paleta_light = _parse_decls(_bare_root_block(self.paleta_css))
        body_light.pop("color-scheme", None)
        paleta_light.pop("color-scheme", None)

        self.assertEqual(paleta_light, LIGHT_SHARED)
        self.assertEqual(body_light, LIGHT_BODY_ONLY)
        self.assertEqual(set(body_light) & set(paleta_light), set())

    def test_dark_union_matches_and_shared_tokens_live_only_in_the_palette_file(self):
        body_dark = _parse_decls(_dark_attr_block(self.body_css))
        paleta_dark_attr = _parse_decls(_dark_attr_block(self.paleta_css))
        paleta_dark_media = _parse_decls(_dark_media_block(self.paleta_css))
        body_dark.pop("color-scheme", None)
        paleta_dark_attr.pop("color-scheme", None)
        paleta_dark_media.pop("color-scheme", None)

        self.assertEqual(paleta_dark_attr, DARK_SHARED)
        self.assertEqual(paleta_dark_media, DARK_SHARED)
        self.assertEqual(body_dark, DARK_BODY_ONLY)
        self.assertEqual(set(body_dark) & set(paleta_dark_attr), set())


class NoNeutralDarkSurfaceTest(unittest.TestCase):
    """(ii): no surface token in either dark block (the media fallback or the explicit
    data-theme=dark block) is an R=G=B neutral -- the cold-grey regression this slice fixes."""

    @classmethod
    def setUpClass(cls):
        css = _strip_comments(PALETA_CSS_PATH.read_text(encoding="utf-8"))
        cls.attr = _parse_decls(_dark_attr_block(css))
        cls.media = _parse_decls(_dark_media_block(css))

    def test_no_dark_surface_token_is_r_equals_g_equals_b(self):
        for block_name, block in (("attr", self.attr), ("media", self.media)):
            for token in _SURFACE_TOKENS:
                r, g, b = _hex_to_rgb(block[token])
                self.assertFalse(r == g == b,
                                  f"{token} in the {block_name} dark block is a neutral grey ({block[token]})")


class PaletaFileShapeTest(unittest.TestCase):
    """(iii): the palette file holds no selector other than the three ruling 1 names, and no
    property that is not a `--*` custom property or `color-scheme`."""

    @classmethod
    def setUpClass(cls):
        cls.css = _strip_comments(PALETA_CSS_PATH.read_text(encoding="utf-8"))

    def test_only_the_three_named_selectors_appear(self):
        # Every `selector{body}` pair, at any nesting depth -- `@media(...)` itself carries no
        # `{...}` immediately after its condition in the regex's sense (it is followed by a
        # nested selector), so it is never mistaken for a fourth selector here.
        selectors = {sel.strip() for sel, _body in re.findall(r"([^{}@][^{}]*)\{([^{}]*)\}", self.css)}
        self.assertEqual(selectors, {
            ":root", ':root:not([data-theme="light"])', ':root[data-theme="dark"]',
        })

    def test_only_custom_properties_and_color_scheme_are_declared(self):
        for _sel, body in re.findall(r"([^{}@][^{}]*)\{([^{}]*)\}", self.css):
            for prop in _parse_decls(body):
                self.assertTrue(prop == "color-scheme" or re.fullmatch(r"--[\w-]+", prop),
                                 f"unexpected property {prop!r} in the palette file")


def _extends_target(text: str):
    m = re.search(r'\{%-?\s*extends\s+"([^"]+)"\s*-?%\}', text)
    return m.group(1) if m else None


class TemplatesLinkPaletaFirstTest(unittest.TestCase):
    """(iv): every page that renders body.css links paleta-personal.css first -- either because
    the template itself links both, in order, or because it `{% extends %}` (through one or
    more levels) a template that does."""

    @classmethod
    def setUpClass(cls):
        cls.texts = {p.name: p.read_text(encoding="utf-8") for p in TEMPLATES_DIR.glob("*.html")}

    def _ancestor_chain(self, name):
        """[name, parent, grandparent, ...] following `{% extends %}` up to the root."""
        chain = [name]
        seen = {name}
        current = name
        while True:
            parent = _extends_target(self.texts[current])
            if parent is None or parent not in self.texts or parent in seen:
                break
            chain.append(parent)
            seen.add(parent)
            current = parent
        return chain

    def test_every_body_css_link_is_preceded_by_the_palette_link(self):
        paleta_link = "static_url('paleta-personal.css')"
        body_link = "static_url('body.css')"
        direct = set()
        for name, text in self.texts.items():
            if body_link not in text:
                continue
            direct.add(name)
            body_tag_start = text.rindex("<link", 0, text.index(body_link))
            paleta_pos = text.rfind(paleta_link, 0, body_tag_start)
            self.assertNotEqual(paleta_pos, -1, f"{name} links body.css with no palette link before it")
            paleta_tag_end = text.index(">", paleta_pos) + 1
            between = text[paleta_tag_end:body_tag_start]
            self.assertEqual(between.strip(), "",
                              f"{name} has something other than whitespace between the palette "
                              f"link and body.css's: {between!r}")

        checked = 0
        for name in self.texts:
            if any(ancestor in direct for ancestor in self._ancestor_chain(name)):
                checked += 1
        self.assertGreaterEqual(checked, 5, "fewer pages link body.css than expected")

    def test_sin_acceso_and_acceso_rechazado_are_covered_through_entrada_duna(self):
        """A future consolidation that drops a page from the chain must not pass silently."""
        for name in ("sin_acceso.html", "acceso_rechazado.html"):
            chain = self._ancestor_chain(name)
            self.assertIn("entrada_duna.html", chain,
                          f"{name} no longer extends entrada_duna.html, directly or transitively")
        self.assertIn("static_url('body.css')", self.texts["entrada_duna.html"],
                       "entrada_duna.html no longer renders body.css directly")


class TemaJsStatesBothThemesTest(unittest.TestCase):
    """(v): tema.js sets data-theme to 'light' as well as 'dark' -- never merely clearing the
    attribute for light, which would let the palette file's own @media dark fallback (ruling 1)
    override an explicit light choice on a system-dark device."""

    def test_both_theme_values_are_assigned(self):
        src = re.sub(r"\s+", "", TEMA_JS_PATH.read_text(encoding="utf-8"))
        self.assertIn("dataset.theme=", src)
        self.assertIn("'dark'", src)
        self.assertIn("'light'", src)
        # Not just present anywhere -- actually assigned to dataset.theme, in some form of
        # `dataset.theme=<expr using both 'dark' and 'light'>`.
        m = re.search(r"dataset\.theme=([^;}]*)", src)
        self.assertIsNotNone(m, "no dataset.theme assignment found")
        self.assertIn("'dark'", m.group(1))
        self.assertIn("'light'", m.group(1))


class ContractHashMatchesTest(unittest.TestCase):
    """(vi): the contract's sha256 line equals the real file's sha256 -- the same check Hogar's
    own copy of this test runs against its vendored file."""

    def test_contract_sha256_matches_the_file(self):
        text = CONTRATO_PATH.read_text(encoding="utf-8")
        m = re.search(r"^sha256:\s*([0-9a-f]{64})\s*$", text, flags=re.M)
        self.assertIsNotNone(m, "docs/contracts/paleta-personal-v1.md has no sha256: line")
        real = hashlib.sha256(PALETA_CSS_PATH.read_bytes()).hexdigest()
        self.assertEqual(m.group(1), real)


class FiguraLienzoUnchangedTest(unittest.TestCase):
    """(vii): --figura-lienzo is unchanged in both themes -- the figure's own stage stays paper in
    both themes regardless of this slice's palette move (BODY-CUERPO-VISTA-TEMA-OSCURO-1)."""

    def test_figura_lienzo_unchanged_light_and_dark(self):
        css = _strip_comments(BODY_CSS_PATH.read_text(encoding="utf-8"))
        light = _parse_decls(_bare_root_block(css))
        dark = _parse_decls(_dark_attr_block(css))
        self.assertEqual(light["--figura-lienzo"], "#FBF3EA")
        self.assertEqual(dark["--figura-lienzo"], "#ECE4D9")


if __name__ == "__main__":
    unittest.main()
