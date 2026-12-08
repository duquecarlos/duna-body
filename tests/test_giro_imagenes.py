"""BODY-GIRO-IMAGENES-1: the render seam BODY-GIRO-SISTEMAS-1 ruling 3b specified (painted state
images first, the code tint as fallback) -- body/giro.py's own IMAGENES_ESTADO manifest, the 128
painted frames it names under body/static/giro/estado/, the checksum that proves they are the
desk's own painted art untouched, and the flat blob comun.giro_ctx_base hands the page.
"""
import hashlib
import pathlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

from fastapi.testclient import TestClient

from body import config, db, giro, identity, web

ROOT = pathlib.Path(__file__).resolve().parent.parent
GIRO_DIR = ROOT / "body" / "static" / "giro"
ESTADO_DIR = GIRO_DIR / "estado"
DIGEST_APROBADO = (
    "0abee8f0616aafa9ffb5a6590e6d5cedefcae65df7608ad8a3aae45563a99f1d"  # BODY-GIRO-ESTADO-HUECOS-2: the five views-01/15 frames came back to e000acc
)

client = TestClient(web.app, follow_redirects=False)


def _reset_db(tc: unittest.TestCase):
    orig = config.DB_PATH
    tc.addCleanup(lambda: setattr(config, "DB_PATH", orig))
    tc.addCleanup(web.app.dependency_overrides.clear)
    config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "giro_imagenes.db"
    conn = db.connect()
    tc.addCleanup(conn.close)
    db.ensure_ready(conn)
    return conn


def _mk_person(conn) -> int:
    cur = conn.execute(
        "INSERT INTO person (display_name, timezone, language) VALUES (?, 'America/Bogota', 'es')", ("P",))
    conn.commit()
    return cur.lastrowid


def _use(person_id: int) -> None:
    web.app.dependency_overrides[identity.current_person_id] = (lambda pid=person_id: pid)


def _algun_dato_hoy(conn, pid: int) -> None:
    from body import fechas
    hoy = fechas.hoy_local(db.person(conn, pid)).isoformat()
    db.set_metric(conn, hoy, "resting_hr", 55.0, "garmin", pid)
    conn.commit()


def _bloque_json(html: str, clase: str):
    import json
    import re
    m = re.search(rf'<script type="application/json" class="{clase}">(.*?)</script>', html, re.S)
    return json.loads(m.group(1)) if m else None


def _webp_canvas_size(ruta: pathlib.Path) -> tuple[int, int]:
    """Stdlib-only WEBP header reader (no Pillow) -- every file here is the extended VP8X format
    (measured: all 128 painted frames carry an ALPH chunk, which only VP8X allows), so this reads
    just that one layout: RIFF/WEBP, then a VP8X chunk whose last 6 bytes are
    (width-1, height-1), each a 24-bit little-endian integer."""
    with open(ruta, "rb") as f:
        data = f.read(30)
    assert data[0:4] == b"RIFF" and data[8:12] == b"WEBP", ruta
    assert data[12:16] == b"VP8X", f"{ruta}: not an extended-format (VP8X) webp"
    w = int.from_bytes(data[24:27], "little") + 1
    h = int.from_bytes(data[27:30], "little") + 1
    return w, h


class ManifestShapeTest(unittest.TestCase):
    """Ruling 2: 128 entries (muscle layer x 4 painted states x 16 views, plus 4 systems x "alto"
    x 16 views), built from named tuples -- never 128 literal lines."""

    def test_128_entries(self):
        self.assertEqual(len(giro.IMAGENES_ESTADO), 128)

    def test_muscle_entries_are_exactly_the_four_painted_states_times_sixteen_views(self):
        claves = {(capa, estado, i) for (capa, estado, i) in giro.IMAGENES_ESTADO if capa == "giro"}
        esperadas = {("giro", estado, i) for estado in giro.ESTADOS_PINTADOS for i in range(giro.N_VISTAS)}
        self.assertEqual(claves, esperadas)
        self.assertEqual(len(claves), 64)

    def test_system_entries_are_exactly_alto_times_sixteen_views_per_system(self):
        claves = {(capa, estado, i) for (capa, estado, i) in giro.IMAGENES_ESTADO if capa != "giro"}
        esperadas = {(capa, "alto", i) for capa in giro.CAPAS_SISTEMA for i in range(giro.N_VISTAS)}
        self.assertEqual(claves, esperadas)
        self.assertEqual(len(claves), 64)

    def test_estados_pintados_is_colores_own_tinted_subset(self):
        tintados = frozenset(e for e, c in giro.COLORES.items() if c is not None)
        self.assertEqual(frozenset(giro.ESTADOS_PINTADOS), tintados)

    def test_every_manifest_path_exists_under_static_giro(self):
        faltan = [ruta for ruta in giro.IMAGENES_ESTADO.values() if not (GIRO_DIR / ruta).is_file()]
        self.assertEqual(faltan, [])

    def test_every_manifest_path_lives_under_the_estado_subfolder(self):
        for ruta in giro.IMAGENES_ESTADO.values():
            self.assertTrue(ruta.startswith("estado/"), ruta)


class WebpHeaderTest(unittest.TestCase):
    """Ruling 5: every painted frame is RIFF/WEBP with the same 816x1432 canvas every frame and
    mask in this app shares, read from the file's own header -- stdlib only, no Pillow."""

    def test_every_painted_frame_is_816x1432(self):
        for ruta in giro.IMAGENES_ESTADO.values():
            w, h = _webp_canvas_size(GIRO_DIR / ruta)
            self.assertEqual((w, h), (816, 1432), ruta)

    def test_exactly_128_webp_files_in_the_estado_folder(self):
        archivos = sorted(p.name for p in ESTADO_DIR.iterdir() if p.is_file() and p.suffix == ".webp")
        self.assertEqual(len(archivos), 128)


class ChecksumTest(unittest.TestCase):
    """Precondition 3 / ruling 1/5: estado/SHA256SUMS is a 144-line manifest, its own sha256 the
    approved digest, re-hashing clean against the files as they sit split across estado/ (the 128
    webp) and body/static/giro/ (the 16 v4 masks). BODY-GIRO-FLUIDO-1 rulings 8/9 rewrote this
    file byte for byte (01/15 swapped in every family it names, 06/10 replaced by the escala fix)
    -- same 144-line shape, new approved digest, carried forward from here."""

    def setUp(self):
        self.ruta = ESTADO_DIR / "SHA256SUMS"
        self.texto = self.ruta.read_text(encoding="utf-8")

    def test_file_sha256_is_the_approved_digest(self):
        self.assertEqual(hashlib.sha256(self.ruta.read_bytes()).hexdigest(), DIGEST_APROBADO)

    def test_has_144_lines(self):
        lineas = self.texto.splitlines()
        self.assertEqual(len(lineas), 144)

    def test_rehashes_clean_against_the_files_as_they_now_sit(self):
        for linea in self.texto.splitlines():
            digest, nombre = linea.split("  ", 1)
            base = ESTADO_DIR if nombre.endswith(".webp") else GIRO_DIR
            ruta = base / nombre
            self.assertTrue(ruta.is_file(), nombre)
            self.assertEqual(hashlib.sha256(ruta.read_bytes()).hexdigest(), digest, nombre)


class RutasImagenesEstadoBlobTest(unittest.TestCase):
    """Ruling 0/5: the flat "capa|estado|NN" -> url blob, restricted to the screen's own layers,
    never an untracked state (sin_datos/historial_corto/no_medido never have a painted frame)."""

    def setUp(self):
        self.conn = _reset_db(self)

    def test_hoy_lists_only_painted_states_for_its_own_layers(self):
        pid = _mk_person(self.conn)
        _algun_dato_hoy(self.conn, pid)
        _use(pid)
        r = client.get("/")
        self.assertEqual(r.status_code, 200)
        blob = _bloque_json(r.text, "cuerpo3d-rutas-imagenes-estado")
        self.assertTrue(blob)
        for clave, url in blob.items():
            capa, estado, vista = clave.split("|")
            if capa == "giro":
                self.assertIn(estado, giro.ESTADOS_PINTADOS, clave)
            else:
                self.assertIn(capa, giro.CAPAS_SISTEMA, clave)
                self.assertEqual(estado, "alto", clave)
            self.assertTrue(url.startswith("/static/giro/estado/"), url)
        # Hoy offers every layer (giro.CAPAS: the muscle layer + all four systems + piel) --
        # the full manifest, 128 entries, every one carrying comun.STATIC_HASH's own "?v=".
        self.assertEqual(len(blob), 128)

    def test_trends_restricted_to_its_own_two_systems_no_muscle_layer(self):
        pid = _mk_person(self.conn)
        from body import fechas
        today = fechas.hoy_local(db.person(self.conn, pid))
        for i in range(20):
            d = (today - __import__("datetime").timedelta(i)).isoformat()
            db.set_metric(self.conn, d, "resting_hr", 55.0, "garmin", pid)
        self.conn.commit()
        _use(pid)
        r = client.get("/trends")
        self.assertEqual(r.status_code, 200)
        blob = _bloque_json(r.text, "cuerpo3d-rutas-imagenes-estado")
        self.assertTrue(blob)
        for clave in blob:
            capa = clave.split("|")[0]
            self.assertIn(capa, ("corazon", "pulmones"), clave)
        self.assertEqual(len(blob), 32)

    def test_blob_is_flat_never_a_bare_literal(self):
        pid = _mk_person(self.conn)
        _algun_dato_hoy(self.conn, pid)
        _use(pid)
        r = client.get("/")
        self.assertEqual(r.status_code, 200)
        blob = _bloque_json(r.text, "cuerpo3d-rutas-imagenes-estado")
        for clave, valor in blob.items():
            self.assertIsInstance(clave, str)
            self.assertIsInstance(valor, str)
        self.assertNotIn("{{", r.text)
        self.assertNotIn("}}", r.text)


class ManifestEmptiedFallbackTest(unittest.TestCase):
    """Ruling 0/5: with the manifest emptied, the page still renders -- the seam's fallback (the
    plain code tint) is what every screen used before this slice, so nothing may depend on the
    manifest being non-empty."""

    def setUp(self):
        self.conn = _reset_db(self)

    def test_render_succeeds_with_the_manifest_emptied(self):
        pid = _mk_person(self.conn)
        _algun_dato_hoy(self.conn, pid)
        _use(pid)
        with patch.dict(giro.IMAGENES_ESTADO, {}, clear=True):
            r = client.get("/")
        self.assertEqual(r.status_code, 200)
        blob = _bloque_json(r.text, "cuerpo3d-rutas-imagenes-estado")
        self.assertEqual(blob, {})
        self.assertIn("giro-capas", r.text)
        self.assertIn("cuerpo3d-track", r.text)


class GiroJsAzulConstantsTest(unittest.TestCase):
    """Ruling 0: the system blend's "stay blue" weight lives in one named object, with a comment
    naming the measurement it came from (dev-protocol research/avatar-giro/banana/
    corazon-venas-azules.jpg) -- checked statically, the way test_giro.py's own JS tests are.
    BODY-GIRO-FLUIDO-1 ruling 2 moved AZUL/azul() and every painter function into
    body/static/giro_pintor.js, rule for rule."""

    def setUp(self):
        self.pintor = (ROOT / "body" / "static" / "giro_pintor.js").read_text(encoding="utf-8")

    def test_source_comment_names_the_measurement(self):
        self.assertIn("research/avatar-giro/banana/corazon-venas-azules.jpg", self.pintor)

    def test_constants_live_in_one_object(self):
        self.assertIn("var AZUL = {", self.pintor)

    def test_azul_function_reads_todays_frame_not_the_painting(self):
        inicio = self.pintor.index("function azul(r, g, b)")
        fin = self.pintor.index("}", self.pintor.index("}", inicio) + 1)
        cuerpo = self.pintor[inicio:fin]
        self.assertIn("clamp01", cuerpo)
        self.assertIn("AZUL.margenAlto", cuerpo)
        self.assertIn("AZUL.techoVerde", cuerpo)

    def test_blend_weight_is_nivel_times_one_minus_azul(self):
        self.assertIn("peso = nivel * (1 - azul(r, g, b));", self.pintor)

    def test_vivid_blend_is_never_clipped_to_the_organ_mask(self):
        inicio = self.pintor.index("function pintarVivido")
        fin = self.pintor.index("function pintarSistema")
        cuerpo = self.pintor[inicio:fin]
        self.assertNotIn("cargarMascaraSistema", cuerpo)

    def test_vivid_blend_drops_the_code_tint_and_the_halo(self):
        inicio = self.pintor.index("function pintarVivido")
        fin = self.pintor.index("function pintarSistema")
        cuerpo = self.pintor[inicio:fin]
        self.assertNotIn("dibujarResplandor", cuerpo)
        self.assertNotIn("leerColorSistema", cuerpo)


class AlphaFromFrameTest(unittest.TestCase):
    """BODY-GIRO-IMAGENES-1 ruling 0b: every painter reads its alpha from the layer frame's own
    alpha channel -- no painter hard-codes 255 for the base fill any more (the hatch overlay
    still does, on purpose: it is meant to be fully opaque wherever it draws). BODY-GIRO-FLUIDO-1
    ruling 2: the painters themselves now live in body/static/giro_pintor.js; `cargarSombraCapa`
    (the decode that carries the raw pixel buffer alongside the luminance) stays in giro.js."""

    def setUp(self):
        self.js = (ROOT / "body" / "static" / "giro.js").read_text(encoding="utf-8")
        self.pintor = (ROOT / "body" / "static" / "giro_pintor.js").read_text(encoding="utf-8")

    def test_muscle_base_fill_alpha_comes_from_the_frame(self):
        self.assertIn("d[p * 4 + 3] = S.d[p * 4 + 3];", self.pintor)

    def test_system_fallback_alpha_comes_from_the_frame(self):
        self.assertIn("d[p * 4 + 3] = sd[p * 4 + 3];", self.pintor)

    def test_vivid_blend_alpha_comes_from_the_frame(self):
        self.assertIn("d[p + 3] = sd[p + 3];", self.pintor)

    def test_system_fallback_unlit_pixels_read_the_frames_own_colours(self):
        inicio = self.pintor.index("function pintarSistema")
        fin = self.pintor.index("var GiroPintor = {")
        cuerpo = self.pintor[inicio:fin]
        self.assertIn(
            "d[p * 4] = sd[p * 4]; d[p * 4 + 1] = sd[p * 4 + 1]; d[p * 4 + 2] = sd[p * 4 + 2]; "
            "d[p * 4 + 3] = sd[p * 4 + 3];", cuerpo)

    def test_sombra_capa_now_carries_the_raw_pixel_buffer(self):
        self.assertIn("ok({ l: a, d: d, w: c.width, h: c.height });", self.js)


class MuscleImageCompositingTest(unittest.TestCase):
    """Ruling 0: a region showing a painted state draws that state's own pixels, clipped to its
    mask value; the code tint is the fallback for every other region -- checked statically.
    BODY-GIRO-FLUIDO-1 ruling 2: the compositing loop itself moved into body/static/giro_pintor.js;
    the request-building/decode-cache code around it (unaffected) stays in giro.js."""

    def setUp(self):
        self.js = (ROOT / "body" / "static" / "giro.js").read_text(encoding="utf-8")
        self.pintor = (ROOT / "body" / "static" / "giro_pintor.js").read_text(encoding="utf-8")

    def test_only_states_some_region_shows_and_this_view_has_art_for_are_requested(self):
        self.assertIn("if (e && datos.rutasImagenesEstado[CAPA_TINTADA", self.js)

    def test_painted_pixel_wins_over_the_code_tint(self):
        inicio = self.pintor.index("e = r ? estadosPorRegion[r] : null;")
        fin = self.pintor.index("ruling 0b fix 1", inicio)
        cuerpo = self.pintor[inicio:fin]
        self.assertIn("if (IM) {", cuerpo)
        self.assertIn("d[p * 4] = IM[p * 4];", cuerpo)
        self.assertIn("c = colores[r];", cuerpo)

    def test_cargar_imagen_estado_is_lazy_and_cached_per_key(self):
        self.assertIn("function cargarImagenEstado(capa, estado, k)", self.js)
        self.assertIn("imagenesEstado[clave]", self.js)


if __name__ == "__main__":
    unittest.main()
