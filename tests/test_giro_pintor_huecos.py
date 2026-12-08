"""BODY-GIRO-ESTADO-HUECOS-1: a painted state frame is used only where it actually painted. The
orchestrator's census (surface, DECISIONS.md) found 29 region/view/state holes -- a painted frame
whose region reads mostly bare skin (R > 190, 8 <= R-G <= 40, |G-B| <= 12, alpha > 0) where it
should have been coloured. Ruling 1: a region counts as a hole, and draws the state's own code
tint instead of the painting, when MORE than half its mask pixels in that frame are skin.

This module has two halves: a pure-Python twin of the skin rule and the "more than half" decision,
run on synthetic RGBA arrays (never real pixels, never a browser); and text assertions on
body/static/giro_pintor.js itself, in the style tests/test_giro_imagenes.py's own
GiroJsAzulConstantsTest already uses (~237-290) for AZUL/azul().

Checked against 16c8722 (the commit the orchestrator measured live): `git show
16c8722:body/static/giro_pintor.js | grep -n "PIEL\\|esPiel\\|usarPintura\\|calcularUsoPintura"`
returns nothing, and that file's own IM selection (line 113) reads
`IM = (!oculto && e && imagenes[e]) ? imagenes[e] : null;` with no `usarPintura` gate at all -- so
every assertion below that names one of those tokens, or that `usarPintura[r]` gates `IM`, fails
on that commit.
"""
import pathlib
import unittest

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

ROOT = pathlib.Path(__file__).resolve().parent.parent
PINTOR_PATH = ROOT / "body" / "static" / "giro_pintor.js"


# ---------------------------------------------------------------------------
# Pure-Python twin of the skin rule (surface:) and ruling 1's "more than half"
# decision, over synthetic RGBA arrays -- never real pixels.
# ---------------------------------------------------------------------------
def es_piel(r: int, g: int, b: int) -> bool:
    dif = r - g
    return r > 190 and 8 <= dif <= 40 and abs(g - b) <= 12


def usa_pintura(mascara: list, frame: list, region: int) -> bool:
    """mascara/frame are flat lists of (r, g, b, a) tuples, one per pixel, parallel to a region
    index list `mascara` -- here, for a single-region synthetic test, `mascara` is just a list of
    0/1 flags (1 == this pixel belongs to the region under test). Mirrors giro_pintor.js's
    calcularUsoPintura: alpha <= 0 never counts as mask OR skin; a region with no mask pixels at
    all keeps the painting (total == 0)."""
    total = 0
    piel = 0
    for in_region, (r, g, b, a) in zip(mascara, frame):
        if not in_region or a <= 0:
            continue
        total += 1
        if es_piel(r, g, b):
            piel += 1
    if total == 0:
        return True
    return not (piel > total * 0.5)


class SkinRuleSyntheticTest(unittest.TestCase):
    def test_all_skin_region_falls_back_to_code_tint(self):
        mascara = [1] * 10
        frame = [(220, 205, 200, 255)] * 10
        self.assertFalse(usa_pintura(mascara, frame, region=1))

    def test_forty_percent_skin_region_keeps_the_painting(self):
        mascara = [1] * 10
        piel_px = (220, 205, 200, 255)
        no_piel_px = (60, 90, 140, 255)
        frame = [piel_px] * 4 + [no_piel_px] * 6
        self.assertTrue(usa_pintura(mascara, frame, region=1))

    def test_alpha_zero_pixel_never_counts(self):
        mascara = [1] * 4
        skin_but_transparent = (220, 205, 200, 0)
        frame = [skin_but_transparent] * 3 + [(60, 90, 140, 255)]
        # Every mask pixel that counts (the one opaque pixel) is non-skin -- had the
        # alpha-0 skin pixels counted, this region would flip to the code tint.
        self.assertTrue(usa_pintura(mascara, frame, region=1))

    def test_boundary_at_exactly_half_keeps_the_painting(self):
        mascara = [1] * 10
        piel_px = (220, 205, 200, 255)
        no_piel_px = (60, 90, 140, 255)
        frame = [piel_px] * 5 + [no_piel_px] * 5
        self.assertTrue(usa_pintura(mascara, frame, region=1))

    def test_one_more_than_half_flips_to_the_code_tint(self):
        mascara = [1] * 10
        piel_px = (220, 205, 200, 255)
        no_piel_px = (60, 90, 140, 255)
        frame = [piel_px] * 6 + [no_piel_px] * 4
        self.assertFalse(usa_pintura(mascara, frame, region=1))


class SkinRulePredicateTest(unittest.TestCase):
    """The es_piel() twin itself, against the four named thresholds."""

    def test_bare_skin_tone_is_skin(self):
        self.assertTrue(es_piel(222, 199, 200))

    def test_the_census_amber_tone_is_not_skin(self):
        self.assertFalse(es_piel(213, 168, 114))

    def test_r_at_the_floor_is_not_skin(self):
        self.assertFalse(es_piel(190, 180, 180))

    def test_r_minus_g_below_the_floor_is_not_skin(self):
        self.assertFalse(es_piel(200, 195, 196))

    def test_r_minus_g_above_the_ceiling_is_not_skin(self):
        self.assertFalse(es_piel(230, 180, 182))

    def test_gb_gap_above_the_ceiling_is_not_skin(self):
        self.assertFalse(es_piel(222, 199, 170))


# ---------------------------------------------------------------------------
# Text assertions on giro_pintor.js, in the style GiroJsAzulConstantsTest already uses.
# ---------------------------------------------------------------------------
class GiroJsPielConstantsTest(unittest.TestCase):
    def setUp(self):
        self.pintor = PINTOR_PATH.read_text(encoding="utf-8")

    def test_constants_live_in_one_object(self):
        self.assertIn("var PIEL = {", self.pintor)

    def test_the_five_fields_carry_the_census_values(self):
        inicio = self.pintor.index("var PIEL = {")
        fin = self.pintor.index("}", inicio)
        cuerpo = self.pintor[inicio:fin]
        self.assertIn("rMin: 190", cuerpo)
        self.assertIn("difMin: 8", cuerpo)
        self.assertIn("difMax: 40", cuerpo)
        self.assertIn("gbMax: 12", cuerpo)
        self.assertIn("umbral: 0.5", cuerpo)

    def test_source_comment_cites_this_slice_and_the_census(self):
        inicio = self.pintor.index("var PIEL = {")
        bloque = self.pintor[max(0, inicio - 900):inicio]
        self.assertIn("BODY-GIRO-ESTADO-HUECOS-1", bloque)
        self.assertIn("census", bloque)

    def test_skin_function_exists_beside_azul(self):
        self.assertIn("function esPiel(r, g, b)", self.pintor)
        idx_azul = self.pintor.index("function azul(")
        idx_piel = self.pintor.index("function esPiel(")
        self.assertLess(idx_azul, idx_piel)

    def test_skin_function_reads_the_five_named_fields(self):
        inicio = self.pintor.index("function esPiel(r, g, b)")
        fin = self.pintor.index("}", self.pintor.index("}", inicio) + 1)
        cuerpo = self.pintor[inicio:fin]
        self.assertIn("PIEL.rMin", cuerpo)
        self.assertIn("PIEL.difMin", cuerpo)
        self.assertIn("PIEL.difMax", cuerpo)
        self.assertIn("PIEL.gbMax", cuerpo)


class DecisionOutsideThePixelLoopTest(unittest.TestCase):
    """Ruling 1/3: the per-region more-than-half decision runs once, before the main per-pixel
    loop -- never inside it, and never per animation frame (giro.js's own cachePintura is what
    keeps it from re-running on every repaint; this module only checks it is not nested in the
    per-pixel scan)."""

    def setUp(self):
        self.pintor = PINTOR_PATH.read_text(encoding="utf-8")

    def test_usar_pintura_is_computed_before_the_main_loop(self):
        idx_calculo = self.pintor.index("usarPintura")
        idx_bucle = self.pintor.index("for (p = 0; p < n; p++)")
        self.assertLess(idx_calculo, idx_bucle)

    def test_the_calculation_closes_before_the_main_loop_opens(self):
        idx_fn = self.pintor.index("function calcularUsoPintura")
        idx_cierre = self.pintor.index("})();", idx_fn)
        idx_bucle = self.pintor.index("for (p = 0; p < n; p++)")
        self.assertLess(idx_cierre, idx_bucle)

    def test_calculation_counts_total_and_skin_pixels_once_per_region(self):
        idx_fn = self.pintor.index("function calcularUsoPintura")
        idx_cierre = self.pintor.index("})();", idx_fn)
        cuerpo = self.pintor[idx_fn:idx_cierre]
        self.assertIn("esPiel(", cuerpo)
        self.assertIn("PIEL.umbral", cuerpo)

    def test_the_decision_gates_im_in_the_main_loop(self):
        idx_bucle = self.pintor.index("for (p = 0; p < n; p++)")
        idx_im = self.pintor.index("IM = (", idx_bucle)
        fin = self.pintor.index(";", idx_im)
        linea = self.pintor[idx_im:fin]
        self.assertIn("usarPintura[r]", linea)


if __name__ == "__main__":
    unittest.main()
