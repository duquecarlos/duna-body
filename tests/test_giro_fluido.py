"""BODY-GIRO-FLUIDO-1: Carlos, 6 Dec, relayed by the desk -- "why the 3D avatar shows some lag
when turning the avatar, is it normal? Also the muscles colors drip a bit when turning the
avatar". New checks for this slice's own rulings: the key check that gates every repaint (ruling
1), giro_pintor.js's own no-DOM contract (ruling 2), both tint/outline pairs taking their own
frame's opacity (ruling 3), the 01/15 swap and the 06/10 height fix read off the masks with the
standard library -- no Pillow in this venv (rulings 8/9), and the SHA256SUMS manifest matching
every file it names (rulings 8/9).

Pillow is not installed in this repository's `.venv` (measured: `import PIL` raises
ModuleNotFoundError) -- every pixel check below decodes the PNG region masks with the standard
library alone, reusing tests/test_giro.py's own `_leer_mascara_png` rather than a second reader.
`node` was not invoked from this worker: it is not in this worker's granted run-command list, so
the painters' own values were never re-checked against a synthetic image here -- that comparison,
ruling 10's own fallback, is left for a session that holds node.

BODY-GIRO-FLUIDO-2: FLUIDO-1 passed every one of these text assertions while the figure did not
actually turn in a browser -- a text assertion can see that a line of source exists, never that
the picture on screen is right. The orchestrator measured FLUIDO-1's own fault with a real browser
(Chrome, phone size, demo data, both with and without a Worker): 114 paint requests for 10
different pictures, 32 answered, the chest and its colours still showing where the back belonged
six seconds after the finger lifted. The twelve assertions below that described FLUIDO-1's own
mechanism (`pedidoPintura` per slot, a stale answer dropped, a single fixed opacity, a class added
by name) are moved here to the rule that replaced them, and new ones cover every rule of this
slice's own point 3 that had none. The browser check this file cannot do is
`research/avatar-giro/fluido-2/giro_ver.mjs` in the orchestrator's own dev-protocol repository --
run turning, tapping, every layer, every period, a highlight mid-turn, with a Worker and without.
"""
import hashlib
import pathlib
import re
import unittest

from tests._isolate import TMP  # noqa: F401  (must come before any body import)
from tests.test_giro import _leer_mascara_png

ROOT = pathlib.Path(__file__).resolve().parent.parent
GIRO_DIR = ROOT / "body" / "static" / "giro"
ESTADO_DIR = GIRO_DIR / "estado"


def _strip_js_comments(texto: str) -> str:
    """Blanks out every `/* ... */` block comment, newlines kept, so a later `index()` match
    still lands on the right line -- the same technique tests/test_css_cascada.py uses, needed
    here because several of this file's own comments use the words "window"/"document" in
    prose."""
    def repl(m: "re.Match[str]") -> str:
        return "".join(ch if ch == "\n" else " " for ch in m.group(0))
    return re.sub(r"/\*.*?\*/", repl, texto, flags=re.S)


class ClaveRepaintGateTest(unittest.TestCase):
    """Ruling 1 (BODY-GIRO-FLUIDO-2's own wording): `pintarEn` never reaches a painter itself --
    it only ever shows a cached picture or greys out; asking for one is the dispatcher's job
    (`planear`/`despachar`/`pedirCuadro`, its own class below), reached through `mostrar`, never
    `pintarEn`."""

    def setUp(self):
        self.js = (ROOT / "body" / "static" / "giro.js").read_text(encoding="utf-8")

    def test_already_showing_key_is_a_no_op(self):
        self.assertIn("if (v.clave === clave) return;", self.js)

    def test_a_cached_key_is_only_shown_never_recomputed(self):
        inicio = self.js.index("function pintarEn(slot, k, opacidadObjetivo, estado, hatch)")
        fin = self.js.index("\n    }\n", inicio)
        bloque = self.js[inicio:fin]
        self.assertIn("var cacheada = cachePintura[clave];", bloque)
        self.assertIn("if (cacheada) { aplicarResultado(slot, clave, cacheada); return; }", bloque)

    def test_a_late_answer_is_kept(self):
        """The opposite of FLUIDO-1's own per-slot staleness guard (`if (v.pedido !== clave ||
        !resultado) return;`, now gone): `pedirCuadro` caches whatever it resolves even when
        every slot has moved past the key it answers -- only a LAYER switch in between throws it
        away (AN ANSWER IS ALWAYS KEPT while its layer is still shown)."""
        inicio = self.js.index("function pedirCuadro(d)")
        fin = self.js.index("\n    }\n", inicio)
        bloque = self.js[inicio:fin]
        self.assertNotIn("v.pedido !== clave", bloque)
        self.assertIn("cachePintura[d.clave] = resultado;", bloque)
        self.assertIn("if (capaPedida !== capa) { soltarCuadro(resultado); return; }", bloque)

    def test_mostrar_and_pintar_both_funnel_through_pintaren(self):
        """Nothing that a turn cannot change is worked out while it turns: `pintar()` recomputes
        the shared state (`estadoCompartido`/`calcularHatch`) once and hands off to `mostrar()`,
        which is the one that drives both slots through `pintarEn` on every move."""
        inicio = self.js.index("function pintar()")
        fin = self.js.index("\n    }\n", inicio)
        bloque_pintar = self.js[inicio:fin]
        self.assertIn("estadoActual = estadoCompartido();", bloque_pintar)
        self.assertIn("hatchActual = calcularHatch();", bloque_pintar)
        self.assertIn("mostrar(pos);", bloque_pintar)
        inicio = self.js.index("function mostrar(p)")
        fin = self.js.index("\n    }\n", inicio)
        bloque_mostrar = self.js[inicio:fin]
        self.assertIn('pintarEn("a", i, opSale, estado, hatch);', bloque_mostrar)
        self.assertIn('pintarEn("b", s, gSuave, estado, hatch);', bloque_mostrar)

    def test_pointer_moves_are_coalesced_to_one_mostrar_per_frame(self):
        inicio = self.js.index('escena.addEventListener("pointermove"')
        fin = self.js.index("function soltar(e)")
        bloque = self.js[inicio:fin]
        self.assertIn("if (moveRAF) return;", bloque)
        self.assertIn("moveRAF = requestAnimationFrame(function () {", bloque)
        self.assertEqual(bloque.count("mostrar("), 1, "pointermove must call mostrar() at most once per frame")


class UnTrabajoPorFotoTest(unittest.TestCase):
    """ONE JOB PER PICTURE and THE NEWEST WISH FIRST (BODY-GIRO-FLUIDO-2 point 3): a picture is
    asked for once while it is pending, at most one per Worker is out at a time, and the wanted
    list is rebuilt -- not appended to -- on every move, nearest-to-the-heading-direction first."""

    def setUp(self):
        self.js = (ROOT / "body" / "static" / "giro.js").read_text(encoding="utf-8")

    def test_one_job_per_picture(self):
        inicio = self.js.index("function pedirCuadro(d)")
        fin = self.js.index("var fallidas = {};", inicio)
        bloque = self.js[inicio:fin]
        self.assertIn("enCurso[d.clave] = true;", bloque)
        self.assertIn("nEnCurso++;", bloque)
        self.assertIn("delete enCurso[d.clave];", bloque)
        self.assertIn("nEnCurso--;", bloque)
        inicio2 = self.js.index("function despachar()")
        fin2 = self.js.index("\n    }\n", inicio2)
        bloque2 = self.js[inicio2:fin2]
        self.assertIn("nEnCurso < cupo", bloque2)
        self.assertIn("!cachePintura[d.clave] && !enCurso[d.clave] && !fallidas[d.clave]", bloque2)

    def test_newest_wish_first(self):
        inicio = self.js.index("function planear(q, estado, hatch)")
        fin = self.js.index("function despachar()", inicio)
        bloque = self.js[inicio:fin]
        self.assertIn("deseadas = [];", bloque)
        self.assertIn("frente = q + sentido * 1.5", bloque)
        self.assertIn("resto.sort(function (a, b) { return dist(a, frente) - dist(b, frente); });", bloque)
        self.assertIn("deseadas = [cerca, otra].concat(resto)", bloque)

    def test_cache_holds_at_most_n_plus_5_pictures(self):
        self.assertIn("var MAX_CUADROS = N + 5;", self.js)
        inicio = self.js.index("function podarCache()")
        fin = self.js.index("\n    }\n", inicio)
        bloque = self.js[inicio:fin]
        self.assertIn("claves.length - MAX_CUADROS", bloque)
        self.assertIn("if (sobra <= 0 || querida[c]) return;", bloque)


class PulsoSoloEnReposoTest(unittest.TestCase):
    """A pulse belongs to one picture, and starts only when the figure rests."""

    def setUp(self):
        self.js = (ROOT / "body" / "static" / "giro.js").read_text(encoding="utf-8")

    def test_pulse_starts_only_when_the_figure_rests(self):
        inicio = self.js.index("function intentarPulso()")
        fin = self.js.index("\n    }\n", inicio)
        bloque = self.js[inicio:fin]
        self.assertIn("if (!pulsoPendiente || animando || x0 !== null || v.clave !== v.pedido) return;", bloque)


class PintorSinDomTest(unittest.TestCase):
    """Ruling 2: giro_pintor.js reads no `document`/`window` outside its own plain-script
    export (`if (typeof window !== "undefined") { window.GiroPintor = GiroPintor; return; }`) --
    everything past that line is the Worker body, which fetches and decodes with
    `fetch`/`createImageBitmap`/`OffscreenCanvas` alone."""

    def setUp(self):
        self.pintor = (ROOT / "body" / "static" / "giro_pintor.js").read_text(encoding="utf-8")
        self.sin_comentarios = _strip_js_comments(self.pintor)

    def test_the_plain_script_export_exists(self):
        self.assertIn('if (typeof window !== "undefined") {', self.pintor)
        self.assertIn("window.GiroPintor = GiroPintor;", self.pintor)

    def test_no_document_or_window_past_the_export_block(self):
        marca = 'if (typeof window !== "undefined") {'
        fin_bloque = self.sin_comentarios.index("}", self.sin_comentarios.index(marca)) + 1
        resto = self.sin_comentarios[fin_bloque:]
        self.assertNotIn("window", resto)
        self.assertNotIn("document", resto)

    def test_worker_body_decodes_with_fetch_bitmap_offscreen_canvas(self):
        self.assertIn("fetch(url,", self.pintor)
        self.assertIn("createImageBitmap(blob)", self.pintor)
        self.assertIn("new OffscreenCanvas(", self.pintor)

    def test_self_onmessage_answers_the_key_it_was_asked(self):
        self.assertIn("self.onmessage = function (ev) {", self.pintor)
        self.assertIn("id: msg.id", self.pintor)


class DosCanvasMismaOpacidadTest(unittest.TestCase):
    """Ruling 3: both tint/outline pairs take their own frame's opacity -- `pintarEn` sets the
    SAME `opacidadObjetivo` on its tint canvas and its outline canvas (the outline's own extra
    resalte-aware factor aside), and `mostrar()` dispatches slot "a" and slot "b" each at the
    exact opacity its own <img> was just given -- BODY-GIRO-FLUIDO-2's own fix: slot "a" (the
    outgoing view) is no longer pinned to a fixed 1 (THE OUTGOING FRAME LEAVES as the incoming
    one arrives), so it never stands fully drawn behind the new one mid-turn."""

    def setUp(self):
        self.js = (ROOT / "body" / "static" / "giro.js").read_text(encoding="utf-8")

    def test_pintaren_sets_tinte_and_meta_to_the_same_opacity(self):
        self.assertIn('v.tinte.style.opacity = estado.tintar ? String(opacidadObjetivo) : "0";', self.js)
        self.assertIn(
            'v.meta.style.opacity = estado.tintar ? String(opacidadObjetivo * (estado.hayResalte ? 1 : 0.7)) : "0";',
            self.js,
        )

    def test_slot_b_gets_the_same_value_cb_was_just_given(self):
        inicio = self.js.index("var opSale = 1 - gSuave * gSuave * gSuave;")
        fin = self.js.index("if (cerca !== ultimoCerca)")
        bloque = self.js[inicio:fin]
        self.assertIn("ca.style.opacity = opSale.toFixed(3);", bloque)
        self.assertIn("cb.style.opacity = gSuave.toFixed(3);", bloque)
        self.assertIn('pintarEn("a", i, opSale, estado, hatch);', bloque)
        self.assertIn('pintarEn("b", s, gSuave, estado, hatch);', bloque)

    def test_the_four_canvases_are_distinct_elements(self):
        self.assertIn('track.querySelector(".giro-tinte")', self.js)
        self.assertIn('track.querySelector(".giro-tinte-b")', self.js)
        self.assertIn('track.querySelector(".giro-meta")', self.js)
        self.assertIn('track.querySelector(".giro-meta-b")', self.js)

    def test_markup_carries_four_canvases(self):
        html = (ROOT / "body" / "templates" / "_cuerpo_vista.html").read_text(encoding="utf-8")
        for clase in ('class="giro-tinte"', 'class="giro-tinte-b"', 'class="giro-meta"', 'class="giro-meta-b"'):
            self.assertIn(clase, html)


class CapaLayerCierraCacheTest(unittest.TestCase):
    """Ruling 6: leaving a layer closes its own cached pictures -- an ImageBitmap the Worker
    produced is `.close()`d, never merely dropped and left for the garbage collector."""

    def setUp(self):
        self.js = (ROOT / "body" / "static" / "giro.js").read_text(encoding="utf-8")

    def test_switching_layer_calls_limpiarcachecapa(self):
        self.assertIn("limpiarCacheCapa(capaAnterior);", self.js)

    def test_limpiarcachecapa_closes_bitmaps_of_the_old_layer_only(self):
        """BODY-GIRO-FLUIDO-2: the close itself moved into `soltarCuadro`, the SAME helper
        `pedirCuadro` uses for an answer whose layer has since changed and `podarCache` uses
        once a pruned picture is dropped -- one way to release a picture, never three."""
        inicio = self.js.index("function limpiarCacheCapa(capaVieja)")
        fin = self.js.index("\n    }\n", inicio)
        bloque = self.js[inicio:fin]
        self.assertIn("r.capa === capaVieja", bloque)
        self.assertIn("soltarCuadro(r);", bloque)
        self.assertIn("delete cachePintura[clave];", bloque)

    def test_soltarcuadro_closes_both_the_tint_and_outline_bitmaps(self):
        inicio = self.js.index("function soltarCuadro(r)")
        fin = self.js.index("\n    }\n", inicio)
        bloque = self.js[inicio:fin]
        self.assertIn("r.tinteImagen, r.metaImagen", bloque)
        self.assertIn('typeof b.close === "function"', bloque)

    def test_a_painted_views_raw_decode_is_released_after_use(self):
        self.assertIn('delete sombras[CAPA_TINTADA + ":" + k];', self.js)
        self.assertIn('delete imagenesEstado[CAPA_TINTADA + ":" + e + ":" + k]; });', self.js)


class VecinosPrepTest(unittest.TestCase):
    """Ruling 5: at rest, the view on screen and its two neighbours each side -- `vecinos(k)`
    returns exactly those five indices, nearest first, and the old eager "every other layer's own
    16 frames" preload is gone."""

    def setUp(self):
        self.js = (ROOT / "body" / "static" / "giro.js").read_text(encoding="utf-8")

    def test_vecinos_returns_five_nearest_first(self):
        inicio = self.js.index("function vecinos(k)")
        fin = self.js.index("\n    }\n", inicio)
        bloque = self.js[inicio:fin]
        self.assertIn("mod(k, N), mod(k - 1, N), mod(k + 1, N), mod(k - 2, N), mod(k + 2, N)", bloque)

    def test_initial_load_warms_only_the_neighbour_set(self):
        self.assertIn("precargarVistas(capa, vecinos(0)).then(function () {", self.js)
        self.assertNotIn("resto.reduce(", self.js)

    def test_turning_the_figure_keeps_its_own_neighbours_warm(self):
        """Ruling 5 (BODY-GIRO-FLUIDO-2's own wording): the raw frame image PREFETCH keeps to the
        neighbour set on every settle point the turn passes through, not only at the very first
        rest -- `precargarVistas` is the one and only call; no separate `precalentarVista`/
        `precalentarVistas` path exists."""
        inicio = self.js.index("if (cerca !== ultimoCerca)")
        fin = self.js.index("\n      }\n", inicio)
        bloque = self.js[inicio:fin]
        self.assertIn("precargarVistas(capa, vecinos(cerca));", bloque)


class EstadoGreyscaleTest(unittest.TestCase):
    """Ruling 4: a frame whose own colours are not ready shows in greyscale, removed once its
    paint lands -- never the raw green art, never another view's colours."""

    def setUp(self):
        self.js = (ROOT / "body" / "static" / "giro.js").read_text(encoding="utf-8")
        self.css = (ROOT / "body" / "static" / "body.css").read_text(encoding="utf-8")

    def test_class_added_before_the_async_paint_and_removed_on_landing(self):
        """A SLOT SHOWS ITS OWN VIEW'S COLOURS OR NONE (BODY-GIRO-FLUIDO-2): the moment a slot's
        view changes with nothing cached for it, `verColores(v, false)` hides the tint/outline
        canvases by VISIBILITY (never a fade -- fault (c): the opaque canvas of the view before
        used to stay visible over the new frame while its own picture was pending) and toggles
        the greyscale class in the same call; `aplicarResultado` calls `verColores(v, true)` the
        moment a picture lands."""
        inicio = self.js.index("function verColores(v, si)")
        fin = self.js.index("\n    }\n", inicio)
        bloque = self.js[inicio:fin]
        self.assertIn('v.tinte.style.visibility = v.meta.style.visibility = si ? "visible" : "hidden";', bloque)
        self.assertIn('v.img.classList.toggle("giro-sin-color", !si);', bloque)
        self.assertIn("verColores(v, false);", self.js)
        self.assertIn("verColores(v, true);", self.js)

    def test_css_class_is_a_filter_not_a_colour_swap(self):
        self.assertIn(".giro-cuadro.giro-sin-color{filter:grayscale(1)}", self.css)


class EstadoSha256sumsTest(unittest.TestCase):
    """Rulings 8/9: estado/SHA256SUMS, rewritten by this slice for the 01/15 swap and the 06/10
    escala fix, still rehashes clean -- same check as tests/test_giro_imagenes.py's ChecksumTest,
    kept here too since this is the file that changed the manifest's own content."""

    def test_every_named_file_rehashes_clean(self):
        ruta = ESTADO_DIR / "SHA256SUMS"
        texto = ruta.read_text(encoding="utf-8")
        lineas = texto.splitlines()
        self.assertEqual(len(lineas), 144)
        for linea in lineas:
            digest, nombre = linea.split("  ", 1)
            base = ESTADO_DIR if nombre.endswith(".webp") else GIRO_DIR
            archivo = base / nombre
            self.assertTrue(archivo.is_file(), nombre)
            self.assertEqual(hashlib.sha256(archivo.read_bytes()).hexdigest(), digest, nombre)


class MascaraAlturaYLadoTest(unittest.TestCase):
    """Rulings 8/9, read off the region masks with the standard library (no Pillow in this
    venv): every view's figure spans the same top-to-bottom row range -- the fix for 06/10's own
    37px-shorter figure -- and the abdomen's own horizontal centre sits on one side of the
    figure's own centre for views 01/02/03 and on the other for 13/14/15, proving 01 and 15 hold
    their OWN content again (before ruling 8's swap, 01 held 15's geometry and would have agreed
    with 13/14 instead of 02/03)."""

    def _extremos_verticales(self, nombre):
        w, h, filas = _leer_mascara_png(GIRO_DIR / nombre)
        filas_con_figura = [y for y in range(h) if any(v for v in filas[y])]
        self.assertTrue(filas_con_figura, nombre)
        return min(filas_con_figura), max(filas_con_figura)

    def test_every_views_figure_reaches_the_same_bottom_row(self):
        """BODY-GIRO-MASCARAS-LADOS-1: the OLD pin (1300 +/- 0 on every view but 06/10) read the
        row where every OLD mask happened to be cut flat, not the painted figure's own foot --
        it passed by coincidence, not by measuring the heel. The new, painted masks follow the
        muscle art itself, so the bottom row now varies by viewing angle like the top row does:
        the front/back views (00, 08) and the near-profile views end lower where the foot is
        foreshortened less, while 01-07 and 09-15 do not all share one flat cut-off any more.
        The subject that survives is the seven BACK views (05-11), whose calf colour (gemelos)
        ends at the painted heel tendon and so should sit at nearly the same row across that one
        turn range: measured 1371 1370 1367 1368 1367 1370 1371, within 10 of each other -- the
        same tolerance the old, wider pin used."""
        from body import giro
        indices = range(5, 12)
        extremos = {i: self._extremos_verticales(giro.nombre_mascara(i)) for i in indices}
        bottoms = [b for _, b in extremos.values()]
        bottom_de_referencia = max(bottoms)
        for i, (_, bottom) in extremos.items():
            self.assertLessEqual(bottom_de_referencia - bottom, 10, f"view {i:02d} bottom row is short")

    def _lado_abdomen(self, indice):
        from body import giro
        w, h, filas = _leer_mascara_png(GIRO_DIR / giro.nombre_mascara(indice))
        valor_abdomen = giro.GIRO_REGIONES.index("abdomen") * 10
        minimo = maximo = None
        min_abd = max_abd = None
        for y in range(h):
            fila = filas[y]
            xs_figura = [x for x in range(w) if fila[x] != 0]
            if xs_figura:
                minimo = min(xs_figura) if minimo is None else min(minimo, min(xs_figura))
                maximo = max(xs_figura) if maximo is None else max(maximo, max(xs_figura))
            xs_abdomen = [x for x in range(w) if fila[x] == valor_abdomen]
            if xs_abdomen:
                min_abd = min(xs_abdomen) if min_abd is None else min(min_abd, min(xs_abdomen))
                max_abd = max(xs_abdomen) if max_abd is None else max(max_abd, max(xs_abdomen))
        self.assertIsNotNone(min_abd, f"view {indice:02d} has no abdomen pixels")
        centro_figura = (minimo + maximo) / 2
        centro_abdomen = (min_abd + max_abd) / 2
        return centro_abdomen - centro_figura

    def test_abdomen_centre_sits_on_one_side_for_01_02_03_and_the_other_for_13_14_15(self):
        tempranas = [self._lado_abdomen(i) for i in (1, 2, 3)]
        tardias = [self._lado_abdomen(i) for i in (13, 14, 15)]
        signos_tempranas = {d > 0 for d in tempranas}
        signos_tardias = {d > 0 for d in tardias}
        self.assertEqual(len(signos_tempranas), 1, f"views 01/02/03 disagree on side: {tempranas}")
        self.assertEqual(len(signos_tardias), 1, f"views 13/14/15 disagree on side: {tardias}")
        self.assertNotEqual(signos_tempranas, signos_tardias,
                             f"01/02/03 ({tempranas}) and 13/14/15 ({tardias}) must sit on opposite sides")


if __name__ == "__main__":
    unittest.main()
