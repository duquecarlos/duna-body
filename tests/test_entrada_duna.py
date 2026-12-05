"""BODY-ENTRADA-DUNA-1: Body's own Duna door -- sin_acceso.html, acceso_rechazado.html and the
Cuenta-is-down page (body/rutas/sesion.py's `_cuenta_down_page`) all render the shared pre-sign-in
shell (body/templates/entrada_duna.html), translated byte-for-byte from Tienda's PreAuthShell.tsx
and DuneLines.tsx (dev-protocol pack login-duna-v1, tienda-de352073). Invented demo data only, no
real health figures, no network -- the fake OIDC issuer tests/test_cuenta_rp.py already builds.
"""
from __future__ import annotations

import hashlib
import re
import unittest
from pathlib import Path

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

from body import cuenta
from body.i18n import T
from body.rutas import comun, sesion
from tests.test_cuenta_rp import CuentaRpTestCase

TEMPLATES_DIR = Path("body/templates")
STATIC_DIR = Path("body/static")


def _esc(s: str) -> str:
    """Jinja autoescapes i18n text into HTML entities; match what the page actually renders."""
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&#34;").replace("'", "&#39;")

# The three pages this slice touches, and the shell every one of them now extends.
_PAGES = ("entrada_duna.html", "sin_acceso.html", "acceso_rechazado.html")

_LOGOS = {
    "brand/duna-logo-horizontal-v1.svg":
        "a1c4413fa1aceb4dac32b2c262d29da80d31576432f943122e8dfc5a9d3088cd",
    "brand/duna-logo-horizontal-negative-v1.svg":
        "d329199439ef7c740fd67d716925d8b537d530810c26949b2fb75d153555a2e0",
}


# ---- 1/2. The shell renders with its title and subtitle, in es and en, same links URL for URL ----

class ShellRendersTitleAndSubtitleTest(unittest.TestCase):
    """Ruling 1: the shell has two slots, a title and a subtitle. sin_acceso.html and
    acceso_rechazado.html's subtitle is t('app.name') on both; the Cuenta-down page's title is
    t('app.name') and its subtitle is empty -- never invented."""

    def _render(self, name: str, lang: str, **kw) -> str:
        t = T(lang)
        return comun.env.get_template(name).render(t=t, **kw)

    def test_sin_acceso_title_and_subtitle_es(self):
        t = T("es")
        html = self._render("sin_acceso.html", "es", titulo=t("sin_acceso.title"), nombre=t("app.name"),
                            switcher_url="https://example.test/switch", logout_url="https://example.test/out")
        self.assertIn(f"<h1 class=\"entrada-titulo\">{t('sin_acceso.title')}</h1>", html)
        self.assertIn(f"<p class=\"entrada-subtitulo\">{t('app.name')}</p>", html)
        self.assertIn(f"<title>{t('sin_acceso.title')} · {t('app.name')}</title>", html)

    def test_sin_acceso_title_and_subtitle_en(self):
        t = T("en")
        html = self._render("sin_acceso.html", "en", titulo=t("sin_acceso.title"), nombre=t("app.name"),
                            switcher_url="https://example.test/switch", logout_url="https://example.test/out")
        self.assertIn(f"<h1 class=\"entrada-titulo\">{t('sin_acceso.title')}</h1>", html)
        self.assertIn(f"<p class=\"entrada-subtitulo\">{t('app.name')}</p>", html)
        self.assertEqual(html.count('class="entrada-subtitulo"'), 1)

    def test_acceso_rechazado_title_and_subtitle_both_languages(self):
        for lang in ("es", "en"):
            t = T(lang)
            html = self._render("acceso_rechazado.html", lang, titulo=t("acceso_rechazado.title"),
                                nombre=t("app.name"))
            self.assertIn(f"<h1 class=\"entrada-titulo\">{_esc(t('acceso_rechazado.title'))}</h1>", html)
            self.assertIn(f"<p class=\"entrada-subtitulo\">{_esc(t('app.name'))}</p>", html)

    def test_cuenta_down_page_has_no_invented_subtitle(self):
        """Ruling 1: the Cuenta-down page carries no title string of its own today, so its title
        is t('app.name') and its subtitle is empty -- the shell must not invent one."""
        html = sesion._cuenta_down_page().body.decode()
        t = T("es")
        self.assertIn(f"<h1 class=\"entrada-titulo\">{t('app.name')}</h1>", html)
        self.assertNotIn('class="entrada-subtitulo"', html)
        self.assertIn(f"<title>{t('app.name')}</title>", html)
        self.assertNotIn(f"{t('app.name')} · {t('app.name')}", html)


class SameLinksAsBeforeTest(CuentaRpTestCase):
    """Ruling 3: the same text and the same links to the same URLs -- switcher_url, logout_url,
    /login -- URL for URL, unchanged by this slice."""

    def test_sin_acceso_carries_switcher_and_logout_urls(self):
        r = self._sign_in(duna_productos=("lotes",))
        self.assertEqual(r.status_code, 200)
        self.assertIn(f'href="{cuenta.SWITCHER_URL}"', r.text)
        self.assertIn('class="entrada-boton"', r.text)
        self.assertIn('class="entrada-boton-outline"', r.text)

    def test_acceso_rechazado_retries_to_login(self):
        import unittest.mock as mock
        with mock.patch.object(cuenta, "handle_callback", side_effect=cuenta.FlowRefused("code")):
            r = self.client.get("/login/cuenta/callback", params={"code": "c", "state": "s"})
        self.assertEqual(r.status_code, 400)
        self.assertIn('href="/login"', r.text)
        self.assertIn('class="entrada-boton"', r.text)

    def test_cuenta_down_sentence_still_reaches_the_page(self):
        auth = self._start_login()
        self.issuer.token_error = True
        r = self.client.get("/login/cuenta/callback", params={"code": "c", "state": auth["state"]})
        self.assertEqual(r.status_code, 200)
        self.assertIn("Cuenta Duna", r.text)


# ---- 3. Reduced motion: entrada.js has the guard, and never requests a frame under it -----------

class ReducedMotionGuardTest(unittest.TestCase):
    def setUp(self):
        self.js = Path("body/static/entrada.js").read_text(encoding="utf-8")

    def test_guard_present(self):
        self.assertIn("matchMedia", self.js)
        self.assertIn("prefers-reduced-motion: reduce", self.js)

    def test_reduced_branch_never_requests_an_animation_frame(self):
        marker = "if (reduce) {"
        start = self.js.index(marker) + len(marker)
        end = self.js.index("return;", start)
        reduced_branch = self.js[start:end]
        self.assertNotIn("requestAnimationFrame", reduced_branch)
        self.assertIn("draw(", reduced_branch)


# ---- 4. No inline script or style in any of the three pages -------------------------------------

class NoInlineScriptOrStyleTest(unittest.TestCase):
    def test_no_template_has_inline_script_or_style(self):
        for name in _PAGES:
            text = (TEMPLATES_DIR / name).read_text(encoding="utf-8")
            for m in re.finditer(r"<script\b([^>]*)>", text, re.IGNORECASE):
                self.assertIn("src=", m.group(1), f"{name} has an inline <script>")
            self.assertNotRegex(text, r'style\s*=', f"{name} has a style= attribute")
            self.assertNotIn("<style", text, f"{name} has a <style> element")


# ---- 5. The logos and fonts are served, and the fonts' sha256 matches ---------------------------

class LogosServedTest(CuentaRpTestCase):
    def test_each_logo_served_byte_exact(self):
        self.assertGreater(len(_LOGOS), 0)
        checked = 0
        for path, expected_sha256 in _LOGOS.items():
            r = self.client.get(f"/static/{path}")
            self.assertEqual(r.status_code, 200, path)
            self.assertEqual(hashlib.sha256(r.content).hexdigest(), expected_sha256, path)
            checked += 1
        self.assertEqual(checked, len(_LOGOS))


class EntradaReferencesExistingFilesTest(unittest.TestCase):
    """The shell's own static_url() references (brand marks, entrada.css, entrada.js) all name a
    file that exists under body/static."""

    def test_referenced_brand_and_script_files_exist(self):
        shell = (TEMPLATES_DIR / "entrada_duna.html").read_text(encoding="utf-8")
        for name in ("brand/duna-logo-horizontal-v1.svg", "brand/duna-logo-horizontal-negative-v1.svg",
                    "entrada.css", "entrada.js"):
            self.assertIn(f"static_url('{name}')", shell)
            self.assertTrue((STATIC_DIR / name).is_file(), name)

    def test_space_grotesk_preload_link_present(self):
        shell = (TEMPLATES_DIR / "entrada_duna.html").read_text(encoding="utf-8")
        self.assertIn(
            '<link rel="preload" '
            'href="/static/fonts/space-grotesk/space-grotesk-latin-wght-normal.woff2" '
            'as="font" type="font/woff2" crossorigin>',
            shell,
        )


# ---- 6. Width and accessibility (ruling 8) -------------------------------------------------------

class WidthAndAccessibilityTest(unittest.TestCase):
    def setUp(self):
        self.css = Path("body/static/entrada.css").read_text(encoding="utf-8")

    def test_card_width_matches_the_source(self):
        block = self.css.split(".entrada-card{", 1)[1].split("}", 1)[0]
        self.assertIn("max-width:384px", block)
        self.assertIn("width:100%", block)

    def test_shell_has_phone_gutters_and_no_fixed_overflow(self):
        block = self.css.split(".entrada-shell{", 1)[1].split("}", 1)[0]
        self.assertIn("padding:40px 16px", block)
        self.assertIn("overflow:hidden", block)

    def test_dune_band_is_aria_hidden(self):
        shell = (TEMPLATES_DIR / "entrada_duna.html").read_text(encoding="utf-8")
        self.assertIn('<svg class="entrada-lineas" aria-hidden="true"', shell)

    def test_buttons_declare_44px_minimum(self):
        block = self.css.split(".entrada-boton,.entrada-boton-outline{", 1)[1].split("}", 1)[0]
        self.assertIn("min-height:44px", block)


# ---- 7. Body's own footer line (BODY-ENTRADA-LEMA-1 -- login-duna-v1 Amendment 1) ---------------

class BodyTaglineTest(unittest.TestCase):
    """The business default («El sistema operativo de tu negocio.» / «The operating system of
    your business.») never reaches a Body page: the footer slot carries Body's own line, in both
    languages, with no exclamation mark and no emoji."""

    _BUSINESS_DEFAULT = {
        "es": "El sistema operativo de tu negocio.",
        "en": "The operating system of your business.",
    }

    @staticmethod
    def _pie_text(html: str) -> str:
        m = re.search(r'<p class="entrada-pie">(.*?)</p>', html, re.DOTALL)
        assert m is not None, "no <p class=\"entrada-pie\"> in the rendered page"
        return m.group(1)

    def _assert_body_tagline(self, html: str, lang: str):
        pie = self._pie_text(html)
        self.assertNotIn(self._BUSINESS_DEFAULT[lang], pie)
        self.assertNotIn("!", pie)
        self.assertNotIn("¡", pie)
        self.assertTrue(all(ord(ch) < 0x1F000 for ch in pie), f"emoji in tagline: {pie!r}")

    def test_sin_acceso_carries_body_tagline_both_languages(self):
        for lang in ("es", "en"):
            t = T(lang)
            html = comun.env.get_template("sin_acceso.html").render(
                t=t, titulo=t("sin_acceso.title"), nombre=t("app.name"),
                switcher_url="https://example.test/switch", logout_url="https://example.test/out")
            self._assert_body_tagline(html, lang)

    def test_acceso_rechazado_carries_body_tagline_both_languages(self):
        for lang in ("es", "en"):
            t = T(lang)
            html = comun.env.get_template("acceso_rechazado.html").render(
                t=t, titulo=t("acceso_rechazado.title"), nombre=t("app.name"))
            self._assert_body_tagline(html, lang)

    def test_cuenta_down_page_carries_body_tagline_both_languages(self):
        for lang in ("es", "en"):
            t = T(lang)
            html = sesion._CUENTA_DOWN_TEMPLATE.render(t=t, titulo=t("app.name"), nombre="")
            self._assert_body_tagline(html, lang)

    def test_cuenta_down_page_default_lang_also_carries_body_tagline(self):
        html = sesion._cuenta_down_page().body.decode()
        self._assert_body_tagline(html, "es")


if __name__ == "__main__":
    unittest.main()
