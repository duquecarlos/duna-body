"""BODY-CUERPO-SPIN-HOY-1: body/giro.py's own data and pure functions -- the mask encoding
(GIRO_REGIONES), the muscle-state blob built from body.musculo's own result, the region/state/
layer labels (one literal t() call each) and the per-frame aria-valuetext array. No request, no
database -- body/rutas/hoy.py is the one caller with a real training model (tested separately in
tests/test_avatar3d.py); turnos.py and tendencias.py (BODY-GIRO-SOLO-3D-2) call the same pure
functions through comun.giro_ctx_base, with no model of their own.
"""
import pathlib
import re
import struct
import tempfile
import unittest
import zlib

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

from fastapi.testclient import TestClient

from body import anatomia, config, db, fechas, giro, identity, web
from body.i18n import T

ROOT = pathlib.Path(__file__).resolve().parent.parent

ROOT_STATIC_GIRO = None

client = TestClient(web.app, follow_redirects=False)


def _T(lang="es"):
    return T(lang)


def _giro_escena_muted_rgb():
    """BODY-PALETA-RESTOS-1: the stage's own `--muted` override, read from body.css's
    `.giro-escena{...}` block -- the canvas literals in giro.js are checked against this, never
    against a second hard-coded hex here."""
    css = (ROOT / "body" / "static" / "body.css").read_text(encoding="utf-8")
    m = re.search(r"\.giro-escena\{[^}]*--muted:#([0-9A-Fa-f]{6})", css)
    assert m is not None, "no --muted override found in body.css's .giro-escena{...} block"
    hexval = m.group(1)
    return tuple(int(hexval[i:i + 2], 16) for i in (0, 2, 4))


def _leer_mascara_png(ruta):
    """Stdlib PNG reader for the spin's region masks -- 8-bit greyscale, no interlace, no new
    dependency (BODY-CUERPO-GIRO-MASCARAS-1 ruling 1/3). Returns (width, height, filas), filas
    one bytes object per row, already un-filtered."""
    with open(ruta, "rb") as f:
        data = f.read()
    assert data[:8] == b"\x89PNG\r\n\x1a\n", ruta
    pos = 8
    idat = b""
    bit_depth = color_type = interlace = width = height = None
    while pos < len(data):
        length = struct.unpack(">I", data[pos:pos + 4])[0]
        tipo = data[pos + 4:pos + 8]
        cuerpo = data[pos + 8:pos + 8 + length]
        pos += 8 + length + 4
        if tipo == b"IHDR":
            width, height, bit_depth, color_type, _, _, interlace = struct.unpack(">IIBBBBB", cuerpo)
        elif tipo == b"IDAT":
            idat += cuerpo
        elif tipo == b"IEND":
            break
    assert (bit_depth, color_type, interlace) == (8, 0, 0), ruta
    crudo = zlib.decompress(idat)
    filas = []
    anterior = bytearray(width)
    i = 0
    for _ in range(height):
        tipo_filtro = crudo[i]
        i += 1
        fila = bytearray(crudo[i:i + width])
        i += width
        if tipo_filtro == 1:
            for x in range(1, width):
                fila[x] = (fila[x] + fila[x - 1]) & 0xFF
        elif tipo_filtro == 2:
            for x in range(width):
                fila[x] = (fila[x] + anterior[x]) & 0xFF
        elif tipo_filtro == 3:
            for x in range(width):
                a = fila[x - 1] if x else 0
                fila[x] = (fila[x] + (a + anterior[x]) // 2) & 0xFF
        elif tipo_filtro == 4:
            for x in range(width):
                a = fila[x - 1] if x else 0
                b = anterior[x]
                c = anterior[x - 1] if x else 0
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                pred = a if pa <= pb and pa <= pc else (b if pb <= pc else c)
                fila[x] = (fila[x] + pred) & 0xFF
        filas.append(bytes(fila))
        anterior = fila
    return width, height, filas


def _bloques_4_conectados(filas, width, height, valor):
    """Connected-component sizes (4-neighbour flood fill) of the pixels equal to valor."""
    visitado = [bytearray(width) for _ in range(height)]
    tamanos = []
    for y in range(height):
        fila = filas[y]
        for x in range(width):
            if fila[x] == valor and not visitado[y][x]:
                pila = [(x, y)]
                visitado[y][x] = 1
                tam = 0
                while pila:
                    cx, cy = pila.pop()
                    tam += 1
                    for nx, ny in ((cx + 1, cy), (cx - 1, cy), (cx, cy + 1), (cx, cy - 1)):
                        if 0 <= nx < width and 0 <= ny < height and not visitado[ny][nx] and filas[ny][nx] == valor:
                            visitado[ny][nx] = 1
                            pila.append((nx, ny))
                tamanos.append(tam)
    return tamanos


def _caja_valor(filas, width, height, valor):
    """Bounding box (minx, maxx, miny, maxy) of every pixel equal to valor."""
    minx = miny = None
    maxx = maxy = None
    for y in range(height):
        fila = filas[y]
        for x in range(width):
            if fila[x] == valor:
                if minx is None or x < minx:
                    minx = x
                if maxx is None or x > maxx:
                    maxx = x
                if miny is None or y < miny:
                    miny = y
                if maxy is None or y > maxy:
                    maxy = y
    return minx, maxx, miny, maxy


def _fila_mas_ancha(filas, width, height, valor):
    """The widest row's pixel span (max x - min x + 1) among rows holding valor."""
    mejor = 0
    for y in range(height):
        fila = filas[y]
        xs = [x for x in range(width) if fila[x] == valor]
        if xs:
            ancho = xs[-1] - xs[0] + 1
            if ancho > mejor:
                mejor = ancho
    return mejor


def _huecos_sin_alcanzar(filas, width, height, valor):
    """Flood every pixel != valor from the image border (4-connected, iterative, no recursion).
    Returns the count of != valor pixels the flood never reaches -- pixels of another value fully
    enclosed by valor (BODY-CUERPO-GIRO-HUECOS-1 ruling 3b)."""
    visitado = bytearray(width * height)
    pila = []
    for x in range(width):
        for y in (0, height - 1):
            idx = y * width + x
            if filas[y][x] != valor and not visitado[idx]:
                visitado[idx] = 1
                pila.append((x, y))
    for y in range(height):
        for x in (0, width - 1):
            idx = y * width + x
            if filas[y][x] != valor and not visitado[idx]:
                visitado[idx] = 1
                pila.append((x, y))
    while pila:
        cx, cy = pila.pop()
        for nx, ny in ((cx + 1, cy), (cx - 1, cy), (cx, cy + 1), (cx, cy - 1)):
            if 0 <= nx < width and 0 <= ny < height:
                idx = ny * width + nx
                if not visitado[idx] and filas[ny][nx] != valor:
                    visitado[idx] = 1
                    pila.append((nx, ny))
    no_alcanzados = 0
    for y in range(height):
        base = y * width
        fila = filas[y]
        for x in range(width):
            if fila[x] != valor and not visitado[base + x]:
                no_alcanzados += 1
    return no_alcanzados


def _islas_sin_tinte(filas, width, height, techo):
    """Every 0-valued (no region) pixel group under `techo` pixels that never reaches the image
    border -- an island the mask encloses, where bare paint shows through untinted
    (BODY-CUERPO-GIRO-HUECOS-1 ruling 3d). 8-connected rather than 4: a single-pixel-wide diagonal
    contour seam in the painted artwork is only diagonally adjacent between consecutive steps, so
    under strict 4-connectivity it fragments into dozens of sub-900px pieces that are not real
    defects -- measured, those fragments disappear once 8-connectivity reunites the seam with its
    own path out to the true background, matching the measured 0-islands result on these same
    files. One iterative flood per frame, no recursion."""
    visitado = bytearray(width * height)
    violaciones = 0
    vecinos = ((1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (-1, -1), (1, -1), (-1, 1))
    for y0 in range(height):
        base0 = y0 * width
        fila0 = filas[y0]
        for x0 in range(width):
            if fila0[x0] == 0 and not visitado[base0 + x0]:
                pila = [(x0, y0)]
                visitado[base0 + x0] = 1
                tam = 0
                toca_borde = False
                while pila:
                    cx, cy = pila.pop()
                    tam += 1
                    if cx == 0 or cy == 0 or cx == width - 1 or cy == height - 1:
                        toca_borde = True
                    for dx, dy in vecinos:
                        nx, ny = cx + dx, cy + dy
                        if 0 <= nx < width and 0 <= ny < height:
                            idx = ny * width + nx
                            if not visitado[idx] and filas[ny][nx] == 0:
                                visitado[idx] = 1
                                pila.append((nx, ny))
                if not toca_borde and tam < techo:
                    violaciones += 1
    return violaciones


class GiroRegionesTest(unittest.TestCase):
    """Ruling 5: GIRO_REGIONES is the mock's own REGION order, index 0 kept as None."""

    def test_has_twenty_entries_index_zero_is_none(self):
        self.assertEqual(len(giro.GIRO_REGIONES), 20)
        self.assertIsNone(giro.GIRO_REGIONES[0])

    def test_nineteen_named_regions_no_duplicates(self):
        nombres = [r for r in giro.GIRO_REGIONES if r is not None]
        self.assertEqual(len(nombres), 19)
        self.assertEqual(len(set(nombres)), 19)

    def test_matches_the_mocks_own_order(self):
        self.assertEqual(giro.GIRO_REGIONES, (
            None, "pecho", "hombros", "deltoides_post", "biceps", "triceps", "antebrazos", "abdomen",
            "oblicuos", "trapecio", "cuello", "espalda_alta", "dorsales", "lumbares", "gluteos",
            "cuadriceps", "aductores", "isquios", "gemelos", "tibiales",
        ))

    def test_all_nineteen_are_modelled_by_musculo(self):
        # BODY-MUSCULO-19-1 ruling 2: no more untracked muscle -- modeladas and en_giro are now
        # the SAME 19-member set.
        modeladas = frozenset(r["clave"] for r in anatomia.REGIONES if r["tipo"] == "musculo")
        self.assertEqual(len(modeladas), 19)
        en_giro = frozenset(r for r in giro.GIRO_REGIONES if r is not None)
        self.assertEqual(modeladas, en_giro)


class ConstruirEstadosTest(unittest.TestCase):
    """Ruling 5, widened by BODY-MUSCULO-19-1 ruling 2: every tracked region reads musculo's own
    word -- all 19 now, since none is untracked any more. "no_medido" stays in the vocabulary
    (ColoresTest/EtiquetasTest) but nothing returns it for a muscle any more."""

    def test_every_tracked_region_reads_the_models_word(self):
        modelo = {"pecho": "en_rango", "hombros": "subentrenado", "biceps": "sobrecargado",
                  "cuadriceps": "recuperando", "abdomen": "sin_datos", "dorsales": "en_rango",
                  "espalda_alta": "en_rango", "deltoides_post": "en_rango", "gluteos": "en_rango",
                  "isquios": "en_rango", "triceps": "en_rango", "antebrazos": "en_rango",
                  "oblicuos": "en_rango", "trapecio": "en_rango", "cuello": "en_rango",
                  "lumbares": "en_rango", "aductores": "en_rango", "gemelos": "en_rango",
                  "tibiales": "en_rango"}
        estados = giro.construir_estados(modelo)
        for clave, esperado in modelo.items():
            self.assertEqual(estados[clave], esperado)

    def test_a_region_the_model_leaves_out_reads_sin_datos_never_no_medido(self):
        # Every muscle is now modelled (_MODELADAS == every GIRO_REGIONES name), so an empty
        # model reads "sin_datos" (estados_modelo.get(clave, "sin_datos")) for all of them --
        # "no_medido" is for a region outside the model entirely, which no longer exists.
        estados = giro.construir_estados({})
        for clave in ("triceps", "antebrazos", "oblicuos", "trapecio", "cuello", "lumbares",
                      "aductores", "gemelos", "tibiales"):
            self.assertEqual(estados[clave], "sin_datos")

    def test_result_carries_every_named_region_once(self):
        estados = giro.construir_estados({})
        esperadas = frozenset(r for r in giro.GIRO_REGIONES if r is not None)
        self.assertEqual(frozenset(estados), esperadas)

    def test_never_empty(self):
        self.assertTrue(giro.construir_estados({}))


class ColoresTest(unittest.TestCase):
    """Ruling 5: the mock's own rgb values; sin_datos and no_medido both untinted.
    BODY-DESPENSA-PULIDO-1 ruling 4: historial_corto untinted too -- no comparison, no judgement."""

    def test_four_tinted_states_three_untinted(self):
        self.assertIsNone(giro.COLORES["sin_datos"])
        self.assertIsNone(giro.COLORES["historial_corto"])
        self.assertIsNone(giro.COLORES["no_medido"])
        for estado in ("en_rango", "recuperando", "subentrenado", "sobrecargado"):
            self.assertIsInstance(giro.COLORES[estado], tuple)
            self.assertEqual(len(giro.COLORES[estado]), 3)


class EtiquetasTest(unittest.TestCase):
    """Ruling 7: region labels reuse `cuerpo.grupo.*` for the 10 modelled muscles, and this
    slice's own `cuerpo.giro.region.*` for the other 9 -- in both languages."""

    def test_every_region_has_a_label_in_both_languages(self):
        for lang in ("es", "en"):
            etiquetas = giro.etiquetas_regiones(_T(lang))
            esperadas = frozenset(r for r in giro.GIRO_REGIONES if r is not None)
            self.assertEqual(frozenset(etiquetas), esperadas)
            for clave, texto in etiquetas.items():
                self.assertTrue(texto.strip(), clave)

    def test_every_state_has_a_label_in_both_languages(self):
        for lang in ("es", "en"):
            textos = giro.etiquetas_estado(_T(lang))
            self.assertEqual(set(textos), {"en_rango", "recuperando", "subentrenado", "sobrecargado",
                                            "sin_datos", "historial_corto", "no_medido"})
            for estado, texto in textos.items():
                self.assertTrue(texto.strip(), estado)

    def test_every_layer_has_a_label_in_both_languages(self):
        for lang in ("es", "en"):
            textos = giro.etiquetas_capas(_T(lang))
            self.assertEqual(set(textos), set(giro.CAPAS))
            for capa, texto in textos.items():
                self.assertTrue(texto.strip(), capa)


class SistemaTextoTest(unittest.TestCase):
    """BODY-GIRO-SISTEMAS-1 ruling 4: `lectura_sistema`/`fuente_sistema`/`sin_datos_texto`/
    `linea_piel` -- the only t()-calling layer over body/sistemas.py's own pure result, in both
    languages. Built over real `sistemas.calcular` results, not hand-written dicts, so a shape
    drift in sistemas.py breaks this test rather than silently mismatching it."""

    def _resultado(self, capa: str, *, con_datos: bool) -> dict:
        from body import sistemas
        datos = sistemas.Datos(day="2027-01-01", actividades=[], zonas_por_actividad={},
                                vo2max_series={}, marcados=frozenset(), valores_ventana={})
        if not con_datos:
            return sistemas.calcular(datos, capa, 7)
        if capa == "corazon":
            datos.actividades = [{"source": "garmin", "source_id": "a1", "day": "2027-01-01", "type": "running"}]
            datos.zonas_por_actividad = {("garmin", "a1"): {"minutos": {1: 0.0, 2: 50.0, 3: 0.0, 4: 0.0, 5: 0.0}}}
        elif capa == "pulmones":
            datos.vo2max_series = {"2026-12-31": 40.0, "2027-01-01": 43.0}
        elif capa == "esqueleto":
            datos.actividades = [{"source": "garmin", "source_id": "a1", "day": "2027-01-01",
                                   "type": "strength_training"}]
        elif capa == "nervios":
            # BODY-TENDENCIAS-COHERENCIA-1 ruling 1: the window's own reference is now read from
            # `valores_ventana` itself (`profile.ventana_referencia`), never a hand-built
            # `Baseline` -- a real, non-overlapping 30-day reference (alternating so its own
            # spread is not zero) strictly before the 7-day judged window.
            valores = {d: 60.0 for d in _ultimos_dias("2027-01-01", 7)}
            valores.update({d: (45.0 if i % 2 == 0 else 55.0)
                            for i, d in enumerate(_ultimos_dias("2026-12-25", 30))})
            datos.valores_ventana = {"hrv_last_night": valores}
        return sistemas.calcular(datos, capa, 7)

    def test_lectura_is_none_exactly_when_sin_datos(self):
        from body import sistemas
        for lang in ("es", "en"):
            for capa in sistemas.CAPAS:
                sin = self._resultado(capa, con_datos=False)
                self.assertIsNone(giro.lectura_sistema(_T(lang), sin))
                con = self._resultado(capa, con_datos=True)
                self.assertEqual(con["estado"], "con_datos", capa)
                texto = giro.lectura_sistema(_T(lang), con)
                self.assertIsInstance(texto, str, capa)
                self.assertTrue(texto.strip(), capa)

    def test_fuente_has_text_in_both_languages_for_every_capa(self):
        from body import sistemas
        for lang in ("es", "en"):
            for capa in sistemas.CAPAS:
                texto = giro.fuente_sistema(_T(lang), capa)
                self.assertTrue(texto.strip(), capa)

    def test_sin_datos_texto_and_linea_piel_have_text_in_both_languages(self):
        for lang in ("es", "en"):
            self.assertTrue(giro.sin_datos_texto(_T(lang)).strip())
            self.assertTrue(giro.linea_piel(_T(lang)).strip())

    def test_sin_datos_texto_names_marked_days_only_when_the_result_says_so(self):
        """BODY-GIRO-SISTEMAS-VENTANA-1 ruling 2: the new key fires only off `resultado["motivo"]
        == "marcados"` -- no `resultado`, a None motivo, or any other motivo keeps the original
        watch-blaming line, in both languages."""
        for lang in ("es", "en"):
            t = _T(lang)
            generico = t("sistemas.estado.sin_datos")
            marcados = t("sistemas.estado.sin_datos_marcados")
            self.assertNotEqual(generico, marcados)
            self.assertEqual(giro.sin_datos_texto(t), generico)
            self.assertEqual(giro.sin_datos_texto(t, None), generico)
            self.assertEqual(giro.sin_datos_texto(t, {"motivo": None}), generico)
            self.assertEqual(giro.sin_datos_texto(t, {"motivo": "marcados"}), marcados)


class SistemaInfoFigureStaticTest(unittest.TestCase):
    """BODY-GIRO-SISTEMAS-VENTANA-WIRING-1 ruling 2/3: the figure's own `actualizarSistemaInfo`
    prefers that window's own `lectura` (the marked-days reason, when `sistemas_lectura` carries
    one) over the fixed fallback line -- a static check on the source, since `nivelSistemaActual`/
    `lecturaSistemaActual` read from a 3D scene no unittest renders."""

    def test_sistema_info_tries_lectura_before_the_fixed_fallback_when_sin_datos(self):
        js = (ROOT / "body" / "static" / "giro.js").read_text(encoding="utf-8")
        self.assertIn('sinDatos ? (lectura || datos.sistemaSinDatosTexto || "")', js)


def _ultimos_dias(day: str, n: int) -> list[str]:
    from datetime import date, timedelta
    d = date.fromisoformat(day)
    return [(d - timedelta(i)).isoformat() for i in range(n)]


class VistasTextoTest(unittest.TestCase):
    """Ruling 4/7: one aria-valuetext per of the 16 frames, each one of the three view words --
    never one of the mock's own 16 invented English sentences (not approved)."""

    def test_sixteen_entries(self):
        self.assertEqual(len(giro.vistas_texto(_T())), giro.N_VISTAS)

    def test_every_entry_is_one_of_the_three_view_words(self):
        t = _T()
        palabras = {t("cuerpo.giro.vista.frente"), t("cuerpo.giro.vista.lado"), t("cuerpo.giro.vista.espalda")}
        for texto in giro.vistas_texto(t):
            self.assertIn(texto, palabras)

    def test_the_three_jump_indices_name_their_own_word(self):
        t = _T()
        textos = giro.vistas_texto(t)
        self.assertEqual(textos[0], t("cuerpo.giro.vista.frente"))
        self.assertEqual(textos[4], t("cuerpo.giro.vista.lado"))
        self.assertEqual(textos[8], t("cuerpo.giro.vista.espalda"))

    def test_both_languages_differ(self):
        self.assertNotEqual(giro.vistas_texto(_T("es")), giro.vistas_texto(_T("en")))


class NombresArchivoTest(unittest.TestCase):
    def test_nombre_cuadro_shape(self):
        self.assertEqual(giro.nombre_cuadro("giro", 0), "giro-00.webp")
        self.assertEqual(giro.nombre_cuadro("piel", 15), "piel-15.webp")

    def test_nombre_mascara_shape(self):
        self.assertEqual(giro.nombre_mascara(0), "giro-regiones-00.png")
        self.assertEqual(giro.nombre_mascara(15), "giro-regiones-15.png")


class ArteEnElRepoTest(unittest.TestCase):
    """Ruling 2: every frame and mask body/giro.py's own data can name exists under
    body/static/giro/ -- 96 frames (6 layers x 16) + 16 muscle masks = 112 files.
    BODY-GIRO-SISTEMAS-1 ruling 1: + 64 per-system masks (4 capas x 16) = 176 files."""

    def test_every_frame_and_mask_file_exists(self):
        import pathlib
        base = pathlib.Path(__file__).resolve().parent.parent / "body" / "static" / "giro"
        faltan = []
        for capa in giro.CAPAS:
            for i in range(giro.N_VISTAS):
                if not (base / giro.nombre_cuadro(capa, i)).is_file():
                    faltan.append(giro.nombre_cuadro(capa, i))
        for i in range(giro.N_VISTAS):
            if not (base / giro.nombre_mascara(i)).is_file():
                faltan.append(giro.nombre_mascara(i))
        for capa in giro.CAPAS_SISTEMA:
            for i in range(giro.N_VISTAS):
                if not (base / giro.nombre_mascara_sistema(capa, i)).is_file():
                    faltan.append(giro.nombre_mascara_sistema(capa, i))
        self.assertEqual(faltan, [])

    def test_exactly_176_files_no_extras(self):
        import pathlib
        base = pathlib.Path(__file__).resolve().parent.parent / "body" / "static" / "giro"
        archivos = sorted(p.name for p in base.iterdir() if p.is_file())
        self.assertEqual(len(archivos), 176)


class MascarasAbdomenTest(unittest.TestCase):
    """BODY-CUERPO-GIRO-MASCARAS-1 ruling 3: the anatomy model has no rectus abdominis, so the
    old masks painted the abdomen as a single straight-edged box -- on the front frame it sat
    across the painted six-pack, and on the turned frames it landed on the painted flank instead.
    BODY-CUERPO-GIRO-HUECOS-1 ruling 3 then closed and hole-filled the abdomen, so the six-pack's
    own gaps are abdomen too now -- the regression pins below are updated for that shape."""

    RUTA_GIRO = pathlib.Path(__file__).resolve().parent.parent / "body" / "static" / "giro"
    VALOR_ABDOMEN = giro.GIRO_REGIONES.index("abdomen") * 10

    def test_frame_00_abdomen_is_one_closed_region_of_the_measured_shape(self):
        """BODY-CUERPO-GIRO-HUECOS-1 ruling 3(a): replaces the old "at least 4 separate blocks"
        pin, which contradicted this slice's own closing of the six-pack's gaps into abdomen --
        its subject (the tint follows the painted six-pack, never a box) becomes a tighter pin of
        the measured, closed shape: one 4-connected block, ~25082 px, in a ~119x282 box.
        BODY-GIRO-IMAGENES-1 ruling 4: v4 (the masks fitted to the painted muscle art) gives the
        top abdominal squares back to the abdomen on purpose (the painted six-pack's top row,
        approved by the desk 1 Dec) -- the area pin moves to the measured 27803 px, same 10 %
        delta, same box. BODY-GIRO-FRENTE-1 moves the pin again: frame 00 is now cut from the
        desk's own painted colour map too (like views 01-15), same subject (one closed block, no
        box), new measured shape (29723 px, 127x290)."""
        w, h, filas = _leer_mascara_png(self.RUTA_GIRO / "giro-regiones-00.png")
        tamanos = [t for t in _bloques_4_conectados(filas, w, h, self.VALOR_ABDOMEN) if t >= 10]
        self.assertEqual(len(tamanos), 1, "frame 00's abdomen is not one closed region")
        self.assertAlmostEqual(tamanos[0], 29723, delta=0.10 * 29723)
        minx, maxx, miny, maxy = _caja_valor(filas, w, h, self.VALOR_ABDOMEN)
        self.assertAlmostEqual(maxx - minx + 1, 127, delta=0.10 * 127)
        self.assertAlmostEqual(maxy - miny + 1, 290, delta=0.10 * 290)

    def test_abdomen_has_no_hole_and_no_lattice_on_the_five_solid_frames(self):
        """ruling 3(b): no pixel of another value is enclosed by the abdomen on frames
        00/01/02/14/15 -- flooding everything that is not abdomen from the image border must
        reach every such pixel, or the obliques' fascia lattice (or a hole) survives inside it."""
        for nombre in ("00", "01", "02", "14", "15"):
            w, h, filas = _leer_mascara_png(self.RUTA_GIRO / f"giro-regiones-{nombre}.png")
            no_alcanzados = _huecos_sin_alcanzar(filas, w, h, self.VALOR_ABDOMEN)
            self.assertEqual(no_alcanzados, 0, f"frame {nombre}'s abdomen encloses another value")

    def test_turned_frames_abdomen_does_not_spread_onto_the_flank(self):
        """ruling 3(c): the turned frames' widest abdomen row stays close to the front frame's --
        before this slice's rebuild the orchestrator measured 249/184 px (01/15) against the
        front's 118."""
        w0, h0, filas0 = _leer_mascara_png(self.RUTA_GIRO / "giro-regiones-00.png")
        ancho_00 = _fila_mas_ancha(filas0, w0, h0, self.VALOR_ABDOMEN)
        for nombre in ("01", "15"):
            w, h, filas = _leer_mascara_png(self.RUTA_GIRO / f"giro-regiones-{nombre}.png")
            ancho = _fila_mas_ancha(filas, w, h, self.VALOR_ABDOMEN)
            self.assertLessEqual(ancho, 1.15 * ancho_00,
                                  f"frame {nombre}'s abdomen widest row spread onto the flank")

    def test_no_untinted_islands_on_any_frame(self):
        """ruling 3(d): no 0-valued pixel group under 900 px is enclosed by the mask on any
        frame -- the bare paint behind it would otherwise show through untinted."""
        for i in range(giro.N_VISTAS):
            w, h, filas = _leer_mascara_png(self.RUTA_GIRO / giro.nombre_mascara(i))
            violaciones = _islas_sin_tinte(filas, w, h, 900)
            self.assertEqual(violaciones, 0, f"frame {i:02d} has an untinted island under 900 px")

    def test_frames_01_and_15_abdomen_centre_tracks_the_figures_own_centre_not_the_flank(self):
        for nombre in ("01", "15"):
            w, h, filas = _leer_mascara_png(self.RUTA_GIRO / f"giro-regiones-{nombre}.png")
            filas_con_abdomen = [(y, min(xs), max(xs)) for y in range(h)
                                  for xs in ([x for x in range(w) if filas[y][x] == self.VALOR_ABDOMEN],) if xs]
            self.assertTrue(filas_con_abdomen, f"frame {nombre} has no abdomen pixels")
            centro_abdomen = (min(a for _, a, _ in filas_con_abdomen) +
                              max(b for _, _, b in filas_con_abdomen)) / 2
            minimo = maximo = None
            for y, _, _ in filas_con_abdomen:
                xs = [x for x in range(w) if filas[y][x] != 0]
                if xs:
                    minimo = min(xs) if minimo is None else min(minimo, min(xs))
                    maximo = max(xs) if maximo is None else max(maximo, max(xs))
            centro_figura = (minimo + maximo) / 2
            ancho_figura = maximo - minimo
            self.assertLessEqual(abs(centro_abdomen - centro_figura), 0.12 * ancho_figura,
                                  f"frame {nombre}'s abdomen centre has drifted onto the flank")

    def test_every_mask_still_has_the_right_size_and_only_valid_values(self):
        valor_maximo = (len(giro.GIRO_REGIONES) - 1) * 10
        for i in range(giro.N_VISTAS):
            ruta = self.RUTA_GIRO / giro.nombre_mascara(i)
            w, h, filas = _leer_mascara_png(ruta)
            self.assertEqual((w, h), (816, 1432), ruta.name)
            for fila in filas:
                for valor in set(fila):
                    self.assertEqual(valor % 10, 0, f"{ruta.name}: value {valor} not a multiple of 10")
                    self.assertLessEqual(valor, valor_maximo, f"{ruta.name}: value {valor} out of range")


class MascarasPintadasLadosTest(unittest.TestCase):
    """BODY-GIRO-MASCARAS-LADOS-1: the masks of views 01-15 are now cut from the desk's own flat
    colour maps (body/giro.py's own comment over GIRO_REGIONES says where from) rather than
    drifting geometry, so three things a hand-fitted mask could never guarantee now hold measurably:
    the two halves of the turn mirror each other (figure is bilaterally symmetric, the art for
    each side was painted once and reused), neither thigh carries the hand that rests against it
    into its own colour, and every view still shows every muscle its own angle must reveal."""

    RUTA_GIRO = pathlib.Path(__file__).resolve().parent.parent / "body" / "static" / "giro"

    def test_views_09_to_15_are_the_mirror_of_07_to_01(self):
        """Measured on the painted maps: flipping either side onto the other agrees on 99.0-100%
        of pixels (worst pair 03/13 at 99.22%, best pair 04/12 at 99.999%) -- comfortably over the
        98% floor, which still catches a view accidentally holding its NEIGHBOUR's geometry (the
        BODY-GIRO-FLUIDO-1 01/15 swap this slice's own BODY-GIRO-FLUIDO-2 fixed would have failed
        this at far under 98%)."""
        for a, b in ((1, 15), (2, 14), (3, 13), (4, 12), (5, 11), (6, 10), (7, 9)):
            wa, ha, fa = _leer_mascara_png(self.RUTA_GIRO / giro.nombre_mascara(a))
            wb, hb, fb = _leer_mascara_png(self.RUTA_GIRO / giro.nombre_mascara(b))
            self.assertEqual((wa, ha), (wb, hb), f"views {a:02d}/{b:02d} differ in size")
            same = 0
            for y in range(ha):
                fila_a, fila_b = fa[y], fb[y]
                for x in range(wa):
                    if fila_a[x] == fila_b[wa - 1 - x]:
                        same += 1
            pct = 100 * same / (wa * ha)
            self.assertGreaterEqual(pct, 98.0, f"views {a:02d}/{b:02d} mirror only {pct:.2f}% of pixels")

    def test_no_mask_colours_a_hand_on_views_04_and_12(self):
        """The old masks' own bug Carlos saw as a "red hand": views 04 and 12 show the near hand
        resting against the thigh (a background notch cut into the painted cuadriceps, confirmed
        by reading the new, painted mask itself -- the notch opens and closes with the fingers'
        own gaps between y=700 and y=850). The box below is that notch's own bounding rectangle;
        in the file this slice REPLACES (read via `git show HEAD:...` and decoded with the same
        reader, never written to disk or re-committed), 84.7% (view 04) and 85.3% (view 12) of
        that box was wrongly painted cuadriceps -- the hand itself. The painted replacement keeps
        it under 30%, the remainder being the thigh's own silhouette legitimately crossing the
        box's edge where it enters and leaves the hand's own height range."""
        cuadriceps = giro.GIRO_REGIONES.index("cuadriceps") * 10
        cajas = {4: (345, 429, 700, 850), 12: (386, 471, 700, 850)}
        for vista, (minx, maxx, miny, maxy) in cajas.items():
            w, h, filas = _leer_mascara_png(self.RUTA_GIRO / giro.nombre_mascara(vista))
            total = (maxx - minx + 1) * (maxy - miny + 1)
            cua = sum(1 for y in range(miny, maxy + 1) for x in range(minx, maxx + 1)
                      if filas[y][x] == cuadriceps)
            pct = 100 * cua / total
            self.assertLess(pct, 30.0, f"view {vista:02d} still colours the hand's own box ({pct:.1f}%)")

    def test_every_view_shows_its_required_muscles_over_500px(self):
        """Each of these three views must still show the muscles its own angle reveals -- measured
        16026-40984 px per muscle, so 500 px is a floor far under any of them, never a tight pin."""
        requeridos = {
            2: ("pecho", "abdomen", "cuadriceps"),
            4: ("triceps", "oblicuos", "cuadriceps", "isquios"),
            8: ("dorsales", "gluteos", "isquios", "gemelos"),
        }
        for vista, musculos in requeridos.items():
            w, h, filas = _leer_mascara_png(self.RUTA_GIRO / giro.nombre_mascara(vista))
            for musculo in musculos:
                valor = giro.GIRO_REGIONES.index(musculo) * 10
                conteo = sum(1 for y in range(h) for x in range(w) if filas[y][x] == valor)
                self.assertGreater(conteo, 500,
                                    f"view {vista:02d} shows only {conteo}px of {musculo}")


class MascaraFrenteDesdeMapaTest(unittest.TestCase):
    """BODY-GIRO-FRENTE-1: frame 00's own mask now comes from the desk's own painted colour map
    too (research/avatar-giro/mapa/salida/mapa-000.png, PROMPTS-mapa.md section 000, fitted and
    closed by the orchestrator the same way views 01-15 already were, BODY-GIRO-MASCARAS-LADOS-1).
    The old mask (committed at 3bbc01c, read here with `git show 3bbc01c:body/static/giro/
    giro-regiones-00.png` into the worker's own scratchpad and decoded with this file's own
    `_leer_mascara_png`, never written back to the repository) coloured an inner-thigh strip and
    two patches beside each knee as `isquios` (the back of the thigh, 4357 px), so as the figure
    turned past 00 that strip and those patches jumped to `aductores` -- the colour the front and
    every other view already give that skin. The new mask fixes that: measured 0 `isquios` px on
    00 (same as 01 and 15), and `cuello`/`aductores` areas within 25 % of both neighbours (00/01/15:
    cuello 6262/7694/7693, aductores 12026/13326/13326 -- the old mask's own aductores, 8301,
    missed that 25 % band by 38 %)."""

    RUTA_GIRO = pathlib.Path(__file__).resolve().parent.parent / "body" / "static" / "giro"

    def _conteo(self, nombre, musculo):
        valor = giro.GIRO_REGIONES.index(musculo) * 10
        w, h, filas = _leer_mascara_png(self.RUTA_GIRO / nombre)
        return sum(1 for fila in filas for b in fila if b == valor)

    def test_frame_00_has_no_isquios_pixel(self):
        self.assertEqual(self._conteo(giro.nombre_mascara(0), "isquios"), 0,
                          "frame 00 colours a pixel isquios (the back of the thigh, not visible from the front)")

    def test_frames_00_01_15_agree_on_cuello_and_aductores(self):
        for musculo in ("cuello", "aductores"):
            area_00 = self._conteo(giro.nombre_mascara(0), musculo)
            area_01 = self._conteo(giro.nombre_mascara(1), musculo)
            area_15 = self._conteo(giro.nombre_mascara(15), musculo)
            self.assertAlmostEqual(area_00, area_01, delta=0.25 * area_01,
                                    msg=f"{musculo}: frame 00 ({area_00}) vs frame 01 ({area_01})")
            self.assertAlmostEqual(area_00, area_15, delta=0.25 * area_15,
                                    msg=f"{musculo}: frame 00 ({area_00}) vs frame 15 ({area_15})")

    def test_frame_00_shows_every_front_muscle_over_500px(self):
        for musculo in ("pecho", "hombros", "biceps", "antebrazos", "abdomen", "oblicuos",
                         "trapecio", "cuello", "cuadriceps", "aductores", "gemelos", "tibiales"):
            area = self._conteo(giro.nombre_mascara(0), musculo)
            self.assertGreater(area, 500, f"frame 00 shows only {area}px of {musculo}")


class HiddenGlobalRuleTest(unittest.TestCase):
    """Ruling 1: body.css carries one global rule so the browser's own `[hidden]{display:none}`
    -- a low-specificity UA rule any author `display` beats regardless of source order -- always
    wins. Without it the spin's own loading overlay (`.giro-cargando{display:grid}`) and the
    muscle legend (`.giro-leyenda{display:flex}`) never clear once `hidden` is set."""

    def test_body_css_carries_the_global_hidden_rule(self):
        css = (ROOT / "body" / "static" / "body.css").read_text(encoding="utf-8")
        self.assertIn("[hidden]{display:none !important}", css)


class SpinMarkupHiddenTest(unittest.TestCase):
    """Ruling 1/4: the loading overlay and the muscle-only legend/caption hide through the native
    `hidden` attribute alone -- never an inline `style="display:..."` that the global rule would
    then have to fight (or that would silently win over it without `!important`)."""

    def test_no_inline_display_style_on_spin_elements(self):
        html = (ROOT / "body" / "templates" / "_cuerpo_vista.html").read_text(encoding="utf-8")
        for clase in ("giro-cargando", "giro-leyenda", "giro-objetivo-caption", "cuerpo3d-detalle",
                      "cuerpo3d-track"):
            for m in re.finditer(r'<[a-z]+\b[^>]*\bclass="[^"]*\b' + re.escape(clase) + r'\b[^"]*"[^>]*>', html):
                self.assertNotIn("style=", m.group(0), f".{clase}'s own tag carries an inline style")

    def test_giro_js_toggles_the_hidden_attribute_not_an_inline_style(self):
        js = (ROOT / "body" / "static" / "giro.js").read_text(encoding="utf-8")
        for nombre in ("cargando", "leyenda", "objetivoCaption", "detalle"):
            self.assertIn(nombre + ".hidden", js, f"giro.js never toggles {nombre}.hidden")
            self.assertNotIn(nombre + ".style.display", js,
                              f"giro.js sets an inline display style on {nombre} instead of .hidden")

    def test_legend_and_objetivo_caption_classes_exist_in_the_markup(self):
        html = (ROOT / "body" / "templates" / "_cuerpo_vista.html").read_text(encoding="utf-8")
        self.assertIn('class="giro-leyenda"', html)
        self.assertIn("giro-objetivo-caption", html)


class ValueTextAnguloTest(unittest.TestCase):
    """Ruling 3: a new literal key, `{vista}, girado {grados}°` / `{vista}, turned {grados}°`,
    both placeholders in both languages -- the raw, unformatted string giro.js fills in at every
    angle between the four named views (`t(...)` with no kwargs returns it unformatted, body/i18n/
    __init__.py's own T.__call__)."""

    def test_key_exists_with_both_placeholders_in_both_languages(self):
        for lang in ("es", "en"):
            t = _T(lang)
            valor = t("cuerpo.giro.vista.angulo")
            self.assertNotEqual(valor, "cuerpo.giro.vista.angulo", f"{lang}: key missing")
            self.assertIn("{vista}", valor)
            self.assertIn("{grados}", valor)

    def test_template_passes_the_key_literally(self):
        html = (ROOT / "body" / "templates" / "_cuerpo_vista.html").read_text(encoding="utf-8")
        self.assertIn("t('cuerpo.giro.vista.angulo')", html)

    def test_giro_js_reads_and_formats_the_template(self):
        js = (ROOT / "body" / "static" / "giro.js").read_text(encoding="utf-8")
        self.assertIn("cuerpo3d-angulo-texto", js)
        self.assertIn('replace("{vista}"', js)
        self.assertIn('replace("{grados}"', js)


class TinteYLienzoOscuroTest(unittest.TestCase):
    """BODY-CUERPO-SPIN-TINTE-OSCURO-1 ruling 2: the spin's own stage colour, declared with the
    mock's two paper values, is used by `.giro-escena` (BODY-CUERPO-GIRO-ESCENARIO-1 ruling 1: the
    stage carries the background now, not the unclipped `.cuerpo3d-track` container).
    BODY-CUERPO-VISTA-TEMA-OSCURO-1 ruling 1 renamed that variable to `--figura-lienzo` once
    `.cuerpo-vista-track` (the 2D figure) started sharing it too; BODY-GIRO-SISTEMAS-1 ruling 5
    later retired that figure (and its own `.cuerpo-vista-track` rule) entirely, so `.giro-escena`
    is the one stage left to check. BODY-GIRO-COLOR-1 ruling 3 then dropped the tint canvas's own
    `mix-blend-mode:multiply` -- it now paints its own computed colour, not a dye laid over the
    green artwork -- so this class's own blend test now checks for its ABSENCE instead."""

    def setUp(self):
        self.css = (ROOT / "body" / "static" / "body.css").read_text(encoding="utf-8")

    def test_giro_tinte_has_no_blend_mode(self):
        reglas = re.findall(r'([^{}]*\.giro-tinte[^{}]*)\{([^}]*)\}', self.css)
        self.assertTrue(reglas, "no rule targets .giro-tinte")
        for _, cuerpo in reglas:
            self.assertNotIn("mix-blend-mode", cuerpo)

    def test_no_theme_scoped_rule_overrides_giro_tinte(self):
        self.assertNotRegex(self.css, r'data-theme="dark"\]\s*\.giro-tinte')

    def test_stage_variable_declared_with_both_paper_values(self):
        m_light = re.search(r':root\{[^}]*--figura-lienzo:\s*(#[0-9A-Fa-f]{6})', self.css)
        m_dark = re.search(r':root\[data-theme="dark"\]\{[^}]*--figura-lienzo:\s*(#[0-9A-Fa-f]{6})', self.css)
        self.assertIsNotNone(m_light, "--figura-lienzo not declared in the light :root block")
        self.assertIsNotNone(m_dark, "--figura-lienzo not declared in the dark :root[data-theme=dark] block")
        self.assertEqual(m_light.group(1).upper(), "#FBF3EA")
        self.assertEqual(m_dark.group(1).upper(), "#ECE4D9")
        self.assertNotEqual(m_light.group(1).upper(), m_dark.group(1).upper())

    def test_giro_escena_uses_the_stage_variable(self):
        m = re.search(r'(?<![,\w-])\.giro-escena\{([^}]*)\}', self.css)
        self.assertIsNotNone(m, "no standalone .giro-escena rule found")
        self.assertIn("var(--figura-lienzo)", m.group(1))


class EscenaEsLaTarimaTest(unittest.TestCase):
    """BODY-CUERPO-GIRO-ESCENARIO-1: the orchestrator's 375px pass found the 3D spin cutting the
    figure at the shins and hiding its own controls, because `.cuerpo3d-track` (the container) was
    the clipped box while the layer picker, dial, vista buttons, legend and captions all sat inside
    it. The clip now moves to `.giro-escena` (the button holding the frames and canvases), sized to
    the frames' own 816/1432 ratio -- the container keeps `hidden`/its name for giro.js and
    giro-interruptor.js, but carries no clip of its own, so nothing around the scene is cut."""

    def setUp(self):
        self.css = (ROOT / "body" / "static" / "body.css").read_text(encoding="utf-8")
        self.html = (ROOT / "body" / "templates" / "_cuerpo_vista.html").read_text(encoding="utf-8")
        self.css_sin_comentarios = re.sub(r"/\*.*?\*/", "", self.css, flags=re.S)

    def _reglas_de(self, selector_exacto):
        patron = r"(?<![,\w-])" + re.escape(selector_exacto) + r"\{([^}]*)\}"
        return re.findall(patron, self.css_sin_comentarios)

    def test_cuerpo3d_track_carries_no_clip_of_its_own(self):
        reglas = self._reglas_de(".cuerpo3d-track")
        self.assertTrue(reglas, "no standalone .cuerpo3d-track rule found")
        for cuerpo in reglas:
            self.assertNotIn("overflow:hidden", cuerpo)
            self.assertNotIn("aspect-ratio", cuerpo)
            self.assertNotIn("max-height", cuerpo)
            self.assertNotIn("border-radius", cuerpo)

    def test_giro_escena_carries_the_clip(self):
        reglas = self._reglas_de(".giro-escena")
        self.assertTrue(reglas, "no standalone .giro-escena rule found")
        unido = " ".join(reglas)
        self.assertIn("overflow:hidden", unido)
        self.assertIn("aspect-ratio:816/1432", unido)

    def test_no_max_height_rule_names_the_track_any_more(self):
        for m in re.finditer(r"([^{}]+)\{([^}]*)\}", self.css_sin_comentarios):
            selector, cuerpo = m.group(1), m.group(2)
            if "max-height" in cuerpo:
                self.assertNotIn("cuerpo3d-track", selector,
                                  f"{selector.strip()!r} still caps .cuerpo3d-track, not .giro-escena")

    def test_every_track_max_height_cap_now_names_the_stage(self):
        """Desktop (78vh/720px), the Shifts/Trends compacta variant, and the phone 60svh cap --
        all three moved from `.cuerpo3d-track` to `.giro-escena` (ruling 2). Checked as compacted
        CSS text, the same way tests/test_hoy_escritorio.py's own CSS tests do."""
        compacto = self.css.replace(" ", "").replace("\n", "")
        self.assertIn(".hoy-figura.giro-escena{max-height:min(78vh,720px)}", compacto)
        self.assertIn(".hoy-figura-compacta.giro-escena{max-height:var(--hoy-figura-compacta-max)}",
                       compacto)
        self.assertIn(
            "@media(max-width:767.98px){.hoy-figura.giro-escena{max-height:60vh;max-height:60svh}}",
            compacto)

    def _bloque_cuerpo3d_track(self):
        """The whole `<div class="cuerpo3d-track" ...>...</div>`, found by counting div open/close
        tags rather than `{% endif %}` -- the layer buttons' own inline `{% if loop.first %}` and
        the objetivo caption's inline `{% if %}`/`{% endif %}` inside this block would otherwise
        make the first literal `{% endif %}` found land well before the block's real end."""
        inicio = self.html.index('<div class="cuerpo3d-track"')
        i = self.html.index(">", inicio) + 1
        profundidad = 1
        while profundidad > 0:
            siguiente_apertura = self.html.find("<div", i)
            siguiente_cierre = self.html.index("</div>", i)
            if siguiente_apertura != -1 and siguiente_apertura < siguiente_cierre:
                profundidad += 1
                i = siguiente_apertura + 4
            else:
                profundidad -= 1
                i = siguiente_cierre + len("</div>")
        return self.html[inicio:i]

    def test_layer_picker_and_controls_are_not_descendants_of_the_stage(self):
        bloque = self._bloque_cuerpo3d_track()
        inicio_escena = bloque.index('class="giro-escena"')
        fin_escena = bloque.index("</button>", inicio_escena)
        dentro_escena = bloque[inicio_escena:fin_escena]
        fuera_escena = bloque[:inicio_escena] + bloque[fin_escena:]
        for clase in ("giro-capas", "cuerpo-vista-btns", "giro-leyenda", "cuerpo3d-detalle"):
            self.assertNotIn(clase, dentro_escena, f".{clase} is inside .giro-escena")
            self.assertIn(clase, fuera_escena, f".{clase} is missing outside .giro-escena")


class PistaFueraDeLaEscenaTest(unittest.TestCase):
    """BODY-CUERPO-GIRO-PISTA-1: the orchestrator's 375px pass found the hint painted over the
    figure's feet once the stage grew to fill `.giro-escena` edge to edge. The hint now sits in
    the track's own flow, after the stage closes, never inside it, and carries no absolute
    position of its own in body.css."""

    def setUp(self):
        self.html = (ROOT / "body" / "templates" / "_cuerpo_vista.html").read_text(encoding="utf-8")
        self.css = (ROOT / "body" / "static" / "body.css").read_text(encoding="utf-8")

    def test_giro_pista_is_not_inside_giro_escena(self):
        inicio_escena = self.html.index('class="giro-escena"')
        fin_escena = self.html.index("</button>", inicio_escena)
        dentro_escena = self.html[inicio_escena:fin_escena]
        self.assertNotIn("giro-pista", dentro_escena, ".giro-pista is still inside .giro-escena")

    def test_giro_pista_comes_after_the_stage_closes(self):
        fin_escena = self.html.index("</button>", self.html.index('class="giro-escena"'))
        pos_pista = self.html.index("giro-pista")
        self.assertGreater(pos_pista, fin_escena, ".giro-pista does not come after .giro-escena")

    def test_body_css_declares_no_absolute_position_for_giro_pista(self):
        m = re.search(r'(?<![,\w-])\.giro-pista\{([^}]*)\}', self.css)
        self.assertIsNotNone(m, "no standalone .giro-pista rule found")
        self.assertNotIn("position:absolute", m.group(1))


class PeriodoControlStaticTest(unittest.TestCase):
    """BODY-GIRO-PERIODO-1 ruling 2/3/6: the localStorage key and its fallback, the control's own
    placement above the layer tabs, and the muscles-only hide gate -- checked statically, the same
    way this file already checks the 2D/3D switch's own preference key."""

    def setUp(self):
        self.js = (ROOT / "body" / "static" / "giro.js").read_text(encoding="utf-8")
        self.html = (ROOT / "body" / "templates" / "_cuerpo_vista.html").read_text(encoding="utf-8")

    def test_localstorage_key_and_fallback(self):
        self.assertIn('localStorage.getItem("body.giro.periodo")', self.js)
        self.assertIn('localStorage.setItem("body.giro.periodo"', self.js)
        inicio = self.js.index("function leerPeriodo")
        fin = self.js.index("function guardarPeriodo")
        bloque = self.js[inicio:fin]
        self.assertIn('return "7"', bloque, "an unreadable/unknown value must fall back to 7")

    def test_reads_in_a_try_catch_like_the_existing_figure_preference(self):
        inicio = self.js.index("function leerPeriodo")
        fin = self.js.index("function guardarPeriodo")
        bloque = self.js[inicio:fin]
        self.assertIn("try {", bloque)
        self.assertIn("catch (e)", bloque)

    def test_the_active_states_lookup_is_used_everywhere_estados_was(self):
        self.assertIn("function estadosActuales()", self.js)
        self.assertIn("estadosActuales()", self.js)
        self.assertNotIn("datos.estados[r]", self.js)
        self.assertNotIn("datos.estados[clave]", self.js)

    def test_control_sits_above_the_layer_tabs(self):
        pos_control = self.html.index("giro-periodo-seg")
        pos_capas = self.html.index('class="giro-capas"')
        self.assertLess(pos_control, pos_capas)

    def test_control_and_caption_are_hidden_with_the_legend_not_an_inline_style(self):
        self.assertIn("periodoSeg.hidden", self.js)
        self.assertIn("periodoCaption.hidden", self.js)
        self.assertNotIn("periodoSeg.style.display", self.js)
        self.assertNotIn("periodoCaption.style.display", self.js)

    def test_switching_period_never_reloads_a_frame_mask_or_shadow(self):
        inicio = self.js.index("botonesPeriodo.forEach")
        fin = self.js.index("/* Ruling 1: the hatch/outline scale")
        bloque = self.js[inicio:fin]
        for prohibido in ("precargar(", "cargarMascara(", "cargarSombra("):
            self.assertNotIn(prohibido, bloque, f"{prohibido} should not run on a period switch")


class PeriodoEtiquetasTest(unittest.TestCase):
    """BODY-GIRO-PERIODO-1 ruling 3: the periodo control's own group label and the muted caption
    under the legend (its `{n}` placeholder filled in by giro.js)."""

    def test_aria_label_is_non_empty_and_differs_by_language(self):
        for lang in ("es", "en"):
            self.assertTrue(giro.etiqueta_periodo_aria(_T(lang)).strip())
        self.assertNotEqual(giro.etiqueta_periodo_aria(_T("es")), giro.etiqueta_periodo_aria(_T("en")))

    def test_caption_has_the_n_placeholder_in_both_languages(self):
        for lang in ("es", "en"):
            self.assertIn("{n}", giro.etiqueta_periodo_caption(_T(lang)))
        self.assertNotEqual(giro.etiqueta_periodo_caption(_T("es")), giro.etiqueta_periodo_caption(_T("en")))


class LesionTextosTest(unittest.TestCase):
    """BODY-CUERPO-GIRO-LESION-1 ruling 3: the legend's own lesion entry (its `{n}` placeholder
    filled in by giro.js) and the tap card's own second line -- one literal t() call each, in
    both languages."""

    def test_leyenda_has_the_n_placeholder_in_both_languages(self):
        for lang in ("es", "en"):
            self.assertIn("{n}", giro.etiqueta_leyenda_lesion(_T(lang)))

    def test_detalle_is_non_empty_in_both_languages(self):
        for lang in ("es", "en"):
            self.assertTrue(giro.etiqueta_detalle_lesion(_T(lang)).strip())

    def test_both_languages_differ(self):
        self.assertNotEqual(giro.etiqueta_leyenda_lesion(_T("es")), giro.etiqueta_leyenda_lesion(_T("en")))
        self.assertNotEqual(giro.etiqueta_detalle_lesion(_T("es")), giro.etiqueta_detalle_lesion(_T("en")))


class LesionHatchStaticTest(unittest.TestCase):
    """Ruling 2/3/5: the hatch for `lesion` regions only, inside the same gate the tint is already
    drawn under (never on a non-muscle layer), the legend gains a hatched entry, and the tap card
    adds a second line -- checked statically, the way this file already checks the objetivo
    outline's own markers. BODY-GIRO-FLUIDO-1 ruling 2 moved the per-pixel tint/hatch loop itself
    into body/static/giro_pintor.js (`pintarMusculo`, rule for rule) -- the two tests that pin its
    own source text now read that file instead."""

    def setUp(self):
        self.js = (ROOT / "body" / "static" / "giro.js").read_text(encoding="utf-8")
        self.pintor = (ROOT / "body" / "static" / "giro_pintor.js").read_text(encoding="utf-8")
        self.html = (ROOT / "body" / "templates" / "_cuerpo_vista.html").read_text(encoding="utf-8")

    def test_lesion_blob_is_read_and_a_set_built_from_it(self):
        self.assertIn('leerJson(card, "cuerpo3d-lesion")', self.js)
        self.assertIn("lesionSet", self.js)
        self.assertIn("datos.lesion.forEach", self.js)

    def test_hatch_pixels_use_the_pinned_muted_light_value(self):
        # BODY-PALETA-RESTOS-1: read the stage's own --muted override from body.css's
        # `.giro-escena{...}` block rather than a second hard-coded literal here, so the test and
        # giro_pintor.js's literal (a canvas pixel can't read a CSS variable) cannot drift apart
        # again.
        r, g, b = _giro_escena_muted_rgb()
        self.assertIn(f"d[p * 4] = {r}; d[p * 4 + 1] = {g}; d[p * 4 + 2] = {b};", self.pintor)

    def test_hatch_check_is_inside_the_tint_fill_loop_not_the_objetivo_outline_loop(self):
        inicio = self.pintor.index("var colores = REGION.map")
        fin = self.pintor.index("var H = h, R = 4, j2;")
        self.assertIn("lesion[r]", self.pintor[inicio:fin])

    def test_legend_gains_a_hatched_entry_using_the_lesion_css_class(self):
        self.assertIn('iL.className = "lesion"', self.js)
        self.assertIn("datos.lesionLeyenda.replace(\"{n}\"", self.js)

    def test_tap_card_appends_a_second_line_for_a_marked_region(self):
        self.assertIn("lesionSet[clave]", self.js)
        self.assertIn("datos.lesionDetalle", self.js)

    def test_template_carries_the_three_new_blobs(self):
        for clase in ("cuerpo3d-lesion", "cuerpo3d-lesion-leyenda", "cuerpo3d-lesion-detalle"):
            self.assertIn(f'class="{clase}"', self.html)

    def test_lesion_blob_reads_none_not_an_empty_list_when_absent(self):
        """Same contract as `cuerpo3d-objetivo` -- test_estados_vacios.py's leak sweep flags a
        bare "[]" anywhere in rendered HTML."""
        self.assertIn("(cuerpo.giro.lesion or none) | tojson", self.html)


class LesionLeyendaCssTest(unittest.TestCase):
    """Ruling 3: the legend's hatched swatch is a body.css class, tokens only -- no inline style."""

    def test_legend_swatch_class_uses_the_muted_token(self):
        css = (ROOT / "body" / "static" / "body.css").read_text(encoding="utf-8")
        self.assertIn(".giro-leyenda i.lesion", css)
        i = css.index(".giro-leyenda i.lesion")
        bloque = css[i:css.index("}", i) + 1]
        self.assertIn("var(--muted)", bloque)


class LesionEscalaDinamicaTest(unittest.TestCase):
    """BODY-CUERPO-GIRO-LESION-2 ruling 1: the stripe width/period come from the mask's own scale
    against its displayed CSS width, never the old fixed 6/2 mask-pixel constants that shrank to
    under one real pixel on a 375px phone and vanished (orchestrator measurement:
    research/avatar-giro/lesion-check/3d-light-front-hatch-invisible.jpg)."""

    def setUp(self):
        self.js = (ROOT / "body" / "static" / "giro.js").read_text(encoding="utf-8")

    def test_old_fixed_stripe_constants_are_gone(self):
        self.assertNotIn("(x + y) % 6 < 2", self.js)

    def test_scale_is_computed_from_the_canvas_displayed_css_width(self):
        self.assertIn("tinte.clientWidth", self.js)
        self.assertIn("var escala = L.w / anchoMostrado;", self.js)

    def test_zero_width_falls_back_to_the_stage_width(self):
        self.assertIn("tinte.clientWidth || escena.clientWidth || L.w", self.js)

    def test_stripe_width_has_a_minimum_of_two_mask_pixels(self):
        self.assertIn("var anchoRaya = Math.max(2, Math.round(3 * escala));", self.js)

    def test_stripe_period_derived_from_the_same_scale(self):
        self.assertIn("var periodoRaya = Math.max(anchoRaya + 1, Math.round(7 * escala));", self.js)

    def test_recomputes_on_stage_resize(self):
        """BODY-GIRO-FLUIDO-2: `pintar()` takes no argument any more -- it is the one that
        recomputes what a turn cannot change (the hatch scale among it) and calls `mostrar(pos)`
        itself, so a resize just calls `pintar()`, never a hand-built view index."""
        self.assertIn("ResizeObserver", self.js)
        inicio = self.js.index("ResizeObserver")
        bloque = self.js[inicio:self.js.index("function construirLeyenda")]
        self.assertIn("if (capa === CAPA_TINTADA || capasSistemaSet[capa]) pintar();", bloque)
        self.assertIn('addEventListener("resize"', bloque)


class LesionHatchFullAlphaTest(unittest.TestCase):
    """Ruling 2: the stripe pixels draw fully opaque now (alpha 255), not the old 140 that read as
    a faint darkening once multiplied through the tint canvas's own 0.72 opacity. BODY-GIRO-
    FLUIDO-1 ruling 2: the loop this pins moved into body/static/giro_pintor.js."""

    def setUp(self):
        self.pintor = (ROOT / "body" / "static" / "giro_pintor.js").read_text(encoding="utf-8")

    def test_stripe_alpha_is_255_not_140(self):
        inicio = self.pintor.index("var colores = REGION.map")
        fin = self.pintor.index("var H = h, R = 4, j2")
        bloque = self.pintor[inicio:fin]
        r, g, b = _giro_escena_muted_rgb()
        self.assertIn(f"d[p * 4] = {r}; d[p * 4 + 1] = {g}; d[p * 4 + 2] = {b}; d[p * 4 + 3] = 255;", bloque)
        self.assertNotIn("140", bloque)


class LesionOutlineTest(unittest.TestCase):
    """Ruling 3: the injured region's edge is also traced on the outline canvas (.giro-meta),
    dashed, in the same stage --muted value as the hatch -- and that canvas is shown whenever
    either the plan's objetivo or an injury has pixels, not only on an objetivo. Where a region is
    both, the injury outline wins (checked first, so the objetivo branch never draws there).
    BODY-GIRO-FLUIDO-1 ruling 2: the border loop this pins moved into body/static/giro_pintor.js;
    the scale/toggle checks below stay in giro.js (a DOM read and a DOM class toggle)."""

    def setUp(self):
        self.js = (ROOT / "body" / "static" / "giro.js").read_text(encoding="utf-8")
        self.pintor = (ROOT / "body" / "static" / "giro_pintor.js").read_text(encoding="utf-8")

    def _bloque_borde(self):
        inicio = self.pintor.index("var H = h, R = 4, j2")
        fin = self.pintor.index("return { tinte: d, meta: dm, indicesResalte: indicesResalte };")
        return self.pintor[inicio:fin]

    def test_outline_loop_also_tests_lesion(self):
        bloque = self._bloque_borde()
        self.assertIn("lesion[r2]", bloque)
        r, g, b = _giro_escena_muted_rgb()
        self.assertIn(f"dm[j2 * 4] = {r}; dm[j2 * 4 + 1] = {g}; dm[j2 * 4 + 2] = {b}; dm[j2 * 4 + 3] = 255;", bloque)

    def test_injury_outline_is_checked_before_objetivo_on_the_same_region(self):
        bloque = self._bloque_borde()
        pos_lesion = bloque.index("lesion[r2]")
        pos_objetivo = bloque.index("objetivo[r2]")
        self.assertLess(pos_lesion, pos_objetivo,
                         "the lesion branch must be checked before objetivo so it wins when both apply")

    def test_dash_lengths_derived_from_the_same_scale(self):
        self.assertIn("var onBorde = Math.max(1, Math.round(4 * escala));", self.js)
        self.assertIn("var offBorde = Math.max(1, Math.round(3 * escala));", self.js)

    def test_outline_canvas_shown_when_only_lesion_is_present(self):
        # BODY-GIRO-SISTEMAS-1 ruling 3b: the toggle now also covers a halo system layer
        # (corazon/pulmones), so the muscle-only half of the condition is checked on its own.
        self.assertIn(
            '(esMuscle && (datos.objetivo.length > 0 || datos.lesion.length > 0))', self.js)


class SombraDeLaMalCarnePropiaTest(unittest.TestCase):
    """BODY-GIRO-COLOR-1: Carlos's own words (29 Nov, relayed by the Personal desk) -- the 3D
    muscles «still don't look like fully well ... right now it looks a bit weird». The measured
    cause was the muscle frame's own sage-green paint read through `mix-blend-mode:multiply` at
    0.72 opacity (red -> brown, yellow -> olive, untracked muscles stayed plain green). Ruling 1/2/3
    replace that dye with a per-pixel colour computed from the frame's own shading, painted at
    full opacity with no blend -- checked statically here, the way this file already checks the
    lesion hatch and the objetivo outline. BODY-GIRO-FLUIDO-1 ruling 2 moved the colour loop and
    the luminance formula into body/static/giro_pintor.js, rule for rule -- the tests that pin
    their own source text now read that file; the decode/cache plumbing around them (unaffected)
    still reads giro.js."""

    def setUp(self):
        self.js = (ROOT / "body" / "static" / "giro.js").read_text(encoding="utf-8")
        self.pintor = (ROOT / "body" / "static" / "giro_pintor.js").read_text(encoding="utf-8")

    def test_full_opacity_when_tinting_zero_otherwise(self):
        # BODY-GIRO-FLUIDO-1 ruling 3: a second tint/outline pair now exists (the crossfading "b"
        # frame) -- both carry the SAME opacity value their own frame does, through one shared
        # `pintarEn(slot, k, opacidadObjetivo, estado)`, never a single hard-coded "1"/"0" pair.
        # BODY-GIRO-FLUIDO-2: the outline's own opacity carries one more factor now (full strength
        # during a highlight, 0.7 otherwise), never a second opacity independent of opacidadObjetivo.
        self.assertIn('v.tinte.style.opacity = estado.tintar ? String(opacidadObjetivo) : "0";', self.js)
        self.assertIn(
            'v.meta.style.opacity = estado.tintar ? String(opacidadObjetivo * (estado.hayResalte ? 1 : 0.7)) : "0";',
            self.js,
        )
        self.assertNotIn('"0.72"', self.js)

    def test_frame_shading_is_read_and_cached_per_frame_index(self):
        # BODY-GIRO-SISTEMAS-1 ruling 3b: generalised to any layer's own frame, cached per
        # (capa, k) now, not only the muscle layer -- cargarSombra(k) is its own one-line alias.
        self.assertIn("function cargarSombraCapa(capaSombra, k)", self.js)
        self.assertIn("sombras[clave]", self.js)
        self.assertIn("listaDe(capaSombra)[k]", self.js)
        self.assertIn("function cargarSombra(k) { return cargarSombraCapa(CAPA_TINTADA, k); }", self.js)

    def test_luminance_formula_matches_the_measured_mock(self):
        # BODY-GIRO-FLUIDO-1 ruling 2: one copy of the formula, `GiroPintor.luminancia`, called
        # from giro.js's own decode (test above) and from the Worker's own decode alike.
        self.assertIn("function luminancia(rgba) {", self.pintor)
        self.assertIn(
            "a[i] = (0.299 * rgba[i * 4] + 0.587 * rgba[i * 4 + 1] + 0.114 * rgba[i * 4 + 2]) / 255;",
            self.pintor)

    def test_painting_waits_on_both_mask_and_shading(self):
        # BODY-GIRO-IMAGENES-1 ruling 0: the Promise.all now also concats any painted state
        # images this view needs (listaEstados) -- the mask and shading are still its first two
        # entries, read as L/S the same way, guarded the same way.
        # BODY-GIRO-FLUIDO-2: no `pedidoPintura` staleness re-check here any more -- this decode
        # always finishes what it starts; `pedirCuadro` (giro.js), not this function, is what
        # decides whether the finished picture is still wanted.
        self.assertIn("Promise.all([cargarMascara(k), cargarSombra(k)].concat(", self.js)
        inicio = self.js.index("Promise.all([cargarMascara(k), cargarSombra(k)].concat(")
        fin = self.js.index("var imagenes = {};", inicio)
        bloque = self.js[inicio:fin]
        self.assertIn("if (!L || !S) return;", bloque)

    def test_tracked_colour_is_scaled_by_the_pixels_own_shading(self):
        inicio = self.pintor.index("var colores = REGION.map")
        fin = self.pintor.index("var H = h, R = 4, j2;")
        bloque = self.pintor[inicio:fin]
        self.assertIn("s = Math.min(1.1, 0.32 + 0.86 * lum);", bloque)
        self.assertIn("d[p * 4] = Math.min(255, Math.round(c[0] * s));", bloque)
        self.assertIn("d[p * 4 + 1] = Math.min(255, Math.round(c[1] * s));", bloque)
        self.assertIn("d[p * 4 + 2] = Math.min(255, Math.round(c[2] * s));", bloque)
        # BODY-GIRO-IMAGENES-1 ruling 0b fix 1: alpha comes from the layer frame's own alpha
        # channel now, never a hard-coded 255 -- outside the figure the frame is transparent.
        self.assertIn("d[p * 4 + 3] = S.d[p * 4 + 3];", bloque)

    def test_no_reading_reads_as_the_quiet_grey_not_the_green_artwork(self):
        inicio = self.pintor.index("var colores = REGION.map")
        fin = self.pintor.index("var H = h, R = 4, j2;")
        bloque = self.pintor[inicio:fin]
        self.assertIn("g = 0.3 + 0.7 * lum;", bloque)
        self.assertIn("d[p * 4] = Math.min(255, Math.round(232 * g));", bloque)
        self.assertIn("d[p * 4 + 1] = Math.min(255, Math.round(226 * g));", bloque)
        self.assertIn("d[p * 4 + 2] = Math.min(255, Math.round(218 * g));", bloque)

    def test_hatch_is_still_drawn_after_the_colour_same_precedence(self):
        pos_color = self.pintor.index("s = Math.min(1.1, 0.32 + 0.86 * lum);")
        pos_hatch = self.pintor.index("if (lesion[r]) {")
        self.assertLess(pos_color, pos_hatch, "the hatch must still overwrite the colour, not the other way round")


if __name__ == "__main__":
    unittest.main()
