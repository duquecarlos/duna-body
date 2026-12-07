"""BODY-RIEL-CALIDO-1 (ORCH-CARLOS-DELEGATES-TIER-1-1): the computer rail stays the Duna skeleton
(dark in both themes) but turns WARM dark, the personal palette's own direction Carlos chose for
Finanzas Personal on 7 Dec -- named tokens in body.css's :root, never a literal grey in the rail's
own rules in body.css or duna-menu.css.

Reads the real files with the stdlib only (small regex/brace-counting, the same approach
tests/test_paleta_compartida.py and tests/test_css_cascada.py already use) -- no request, no
database. Pure-Python WCAG contrast, the standard relative-luminance formula.

How each assertion was checked against 16c8722 (the commit measured in the spec): at that commit
body.css's rail rules carried the five literal neutral greys quoted in the spec's `surface` field
(#121212 the --rail token, #B9B6AE the link colour at ~102 and .rail-logout-btn ~468, #262626 the
active item at ~103, #2c2c2c the active press at ~105, #1f1f1f the hover at ~121) and
duna-menu.css repeated #262626 for the rail button's hover at ~26 -- read directly from that
commit's text as quoted in the spec. Every literal-absence assertion below fails against that text
(the literal is present), and the warm/contrast assertions have no tokens to read at all at
16c8722 (--rail-tinta/--rail-activo/--rail-hover/--rail-press did not exist), so they fail with a
KeyError/assertion there too. The phone `.tabs` byte-identity assertion is the only one that holds
at both commits, by design (ruling 3: the phone bar is untouched).
"""
import re
import unittest
from pathlib import Path

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

ROOT = Path(__file__).resolve().parent.parent
BODY_CSS_PATH = ROOT / "body" / "static" / "body.css"
DUNA_MENU_CSS_PATH = ROOT / "body" / "static" / "duna-menu.css"

NEUTRAL_LITERALS = ("#121212", "#262626", "#2c2c2c", "#1f1f1f", "#B9B6AE")
# The four of the five that never have a legitimate, unrelated use elsewhere in either file (only
# --ink's own #121212, Body's own skeleton ink token, is unrelated to the rail and stays).
NEVER_ELSEWHERE = ("#262626", "#2c2c2c", "#1f1f1f", "#B9B6AE")

RAIL_TOKENS = ("--rail", "--rail-tinta", "--rail-activo", "--rail-hover", "--rail-press")


def _strip_comments(css: str) -> str:
    return re.sub(r"/\*.*?\*/", "", css, flags=re.S)


def _parse_decls(body: str) -> dict:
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
    m = re.search(r":root\{([^}]*)\}", css)
    assert m is not None, "no bare :root{...} block found"
    return m.group(1)


def _enclosing_block(css: str, open_literal: str, marker: str) -> str:
    """The full `{...}` block of the nearest `open_literal` (ending in `{`) found before `marker`,
    located by counting braces from its own opening one -- works whether or not the block nests
    further `{...}` pairs inside it."""
    marker_idx = css.index(marker)
    start = css.rfind(open_literal, 0, marker_idx)
    assert start != -1, f"no {open_literal!r} found before {marker!r}"
    i = start + len(open_literal)
    depth = 1
    while depth > 0:
        ch = css[i]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
        i += 1
    return css[start:i]


def _flat_selector_block(css: str, selector: str) -> str:
    """A selector body with no nested braces, e.g. `.rail-logout-btn{...}`."""
    m = re.search(re.escape(selector) + r"\{([^}]*)\}", css)
    assert m is not None, f"no {selector!r} block found"
    return m.group(0)


def _hex_to_rgb(hexcolor: str):
    h = hexcolor.lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def _linear(channel_255: int) -> float:
    c = channel_255 / 255
    return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4


def _relative_luminance(hexcolor: str) -> float:
    r, g, b = _hex_to_rgb(hexcolor)
    return 0.2126 * _linear(r) + 0.7152 * _linear(g) + 0.0722 * _linear(b)


def _contrast(hex_a: str, hex_b: str) -> float:
    la, lb = _relative_luminance(hex_a), _relative_luminance(hex_b)
    lighter, darker = max(la, lb), min(la, lb)
    return (lighter + 0.05) / (darker + 0.05)


class _RailFilesTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.body_css = _strip_comments(BODY_CSS_PATH.read_text(encoding="utf-8"))
        cls.duna_menu_css = _strip_comments(DUNA_MENU_CSS_PATH.read_text(encoding="utf-8"))
        cls.root_tokens = _parse_decls(_bare_root_block(cls.body_css))

        cls.rail_desktop_block = _enclosing_block(
            cls.body_css, "@media (min-width:1024px){", ".tabs{top:0")
        cls.rail_hover_block = _enclosing_block(
            cls.body_css, "@media (hover:hover){", ".tabs a:not(.on):hover")
        cls.rail_logout_block = _flat_selector_block(cls.body_css, ".rail-logout-btn")
        cls.duna_rail_btn_block = _flat_selector_block(cls.duna_menu_css, "#duna-menu-rail-btn")
        cls.duna_rail_btn_hover_block = _flat_selector_block(
            cls.duna_menu_css, "#duna-menu-rail-btn:hover")

        cls.rail_blocks = {
            "body.css @media(min-width:1024px) rail block": cls.rail_desktop_block,
            "body.css @media(hover:hover) rail hover block": cls.rail_hover_block,
            "body.css .rail-logout-btn": cls.rail_logout_block,
            "duna-menu.css #duna-menu-rail-btn": cls.duna_rail_btn_block,
            "duna-menu.css #duna-menu-rail-btn:hover": cls.duna_rail_btn_hover_block,
        }


class NoNeutralGreyLiteralTest(_RailFilesTestCase):
    """(ruling 1/3): no rail rule in either file carries a neutral grey literal any more."""

    def test_no_rail_block_carries_any_of_the_five_literals(self):
        for name, block in self.rail_blocks.items():
            for literal in NEUTRAL_LITERALS:
                self.assertNotIn(literal, block, f"{name} still carries the literal {literal}")

    def test_four_of_the_five_literals_appear_nowhere_else_in_either_file(self):
        """#262626/#2c2c2c/#1f1f1f/#B9B6AE have no legitimate non-rail use in either file, so a
        whole-file check is safe for them (unlike #121212, which --ink keeps legitimately)."""
        for literal in NEVER_ELSEWHERE:
            self.assertNotIn(literal, self.body_css, f"body.css still contains {literal}")
            self.assertNotIn(literal, self.duna_menu_css, f"duna-menu.css still contains {literal}")

    def test_rail_token_itself_is_not_the_old_neutral_value(self):
        self.assertNotEqual(self.root_tokens["--rail"], "#121212")


class RailTokensAreWarmTest(_RailFilesTestCase):
    """(ruling 1): every rail token is warm -- R >= G >= B, and R > B (never a neutral grey, which
    would have R == G == B)."""

    def test_every_rail_token_is_warm(self):
        for token in RAIL_TOKENS:
            self.assertIn(token, self.root_tokens, f"{token} missing from body.css's :root")
            r, g, b = _hex_to_rgb(self.root_tokens[token])
            self.assertTrue(r >= g >= b, f"{token} ({self.root_tokens[token]}) is not R>=G>=B")
            self.assertGreater(r, b, f"{token} ({self.root_tokens[token]}) has R == B (neutral)")


class RailContrastTest(_RailFilesTestCase):
    """(ruling 2): the three contrast pairs the ruling names, measured with the standard WCAG
    relative-luminance formula, pure Python."""

    def test_rail_tinta_on_rail_at_least_7(self):
        c = _contrast(self.root_tokens["--rail-tinta"], self.root_tokens["--rail"])
        self.assertGreaterEqual(c, 7.0, f"--rail-tinta on --rail is only {c:.2f}:1")

    def test_white_on_rail_activo_at_least_7(self):
        c = _contrast("#FFFFFF", self.root_tokens["--rail-activo"])
        self.assertGreaterEqual(c, 7.0, f"#fff on --rail-activo is only {c:.2f}:1")

    def test_rail_tinta_on_rail_hover_at_least_4_5(self):
        c = _contrast(self.root_tokens["--rail-tinta"], self.root_tokens["--rail-hover"])
        self.assertGreaterEqual(c, 4.5, f"--rail-tinta on --rail-hover is only {c:.2f}:1")


class PhoneTabsUntouchedTest(_RailFilesTestCase):
    """(ruling 3): the phone's bottom bar -- the `.tabs` rules outside the desktop rail media
    query -- is byte-identical to today's main. It already uses the shared palette (var(--card),
    var(--muted), ...) and this slice never touches it."""

    EXPECTED = (
        '.tabs{position:fixed;left:0;right:0;bottom:0;z-index:10;display:grid;'
        'grid-auto-flow:column;grid-auto-columns:1fr;background:var(--card);'
        'border-top:1px solid var(--soft);height:64px;padding-bottom:env(safe-area-inset-bottom)}\n'
        '.tabs a{position:relative;display:flex;flex-direction:column;align-items:center;'
        'justify-content:center;gap:3px;font-size:12px;color:var(--muted);min-height:44px}\n'
        '.tabs a.on{color:var(--ink);font-weight:600}\n'
        '.tabs a.on::before{content:"";position:absolute;top:0;width:28px;height:3px;'
        'background:var(--body);border-radius:0 0 3px 3px}\n'
        '.tabs svg{width:22px;height:22px;stroke:currentColor;fill:none;stroke-width:1.8}\n'
        '.tabs a:active{background:var(--wash)}\n'
        '.tabs .rail-brand,.tabs .rail-foot{display:none}'
    )

    def test_phone_tabs_rules_are_byte_identical(self):
        normalized = self.body_css.replace("\r\n", "\n")
        self.assertIn(self.EXPECTED, normalized,
                      "the phone's own .tabs rules (outside the desktop rail media query) changed")


if __name__ == "__main__":
    unittest.main()
