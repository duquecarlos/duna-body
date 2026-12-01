"""BODY-CUERPO-VISTA-1: mock round 2's one body view per main screen -- the copied-in anatomy art
and its manifest (ruling 1), the categoria -> glow-group map and the per-screen view/glow data
(ruling 2), and the component each of Hoy, Tendencias and Turnos renders from it (rulings 3-4).
"""
import hashlib
import json
import re
import tempfile
import unittest
from pathlib import Path

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

from fastapi.testclient import TestClient

from body import anatomia, config, db, fechas, identity, web

client = TestClient(web.app, follow_redirects=False)

ART_DIR = Path(__file__).resolve().parent.parent / "body" / "static" / "anatomia"


def _reset_db(tc: unittest.TestCase):
    orig = config.DB_PATH
    tc.addCleanup(lambda: setattr(config, "DB_PATH", orig))
    tc.addCleanup(web.app.dependency_overrides.clear)
    config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "cuerpo.db"
    conn = db.connect()
    tc.addCleanup(conn.close)
    db.ensure_ready(conn)
    return conn


def _mk_person(conn, lang: str = "es") -> int:
    cur = conn.execute(
        "INSERT INTO person (display_name, timezone, language) VALUES (?, 'America/Bogota', ?)", ("P", lang))
    conn.commit()
    return cur.lastrowid


def _use(person_id: int) -> None:
    web.app.dependency_overrides[identity.current_person_id] = (lambda pid=person_id: pid)


class ManifestTest(unittest.TestCase):
    """Ruling 1: every manifest file is in the repo, byte for byte."""

    def test_every_manifest_file_matches_its_sha256(self):
        # BODY-CUERPO-NITIDEZ-1: 12 basenames x 2 widths (24), plus vias-aereas's own single-file
        # row (1) -- BODY-CUERPO-VISTA-TEMA-OSCURO-1 ruling 2 dropped the oscuro half (was 50).
        manifest = json.loads((ART_DIR / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(len(manifest), 25)
        for row in manifest:
            path = ART_DIR / row["archivo"]
            self.assertTrue(path.exists(), f"missing {row['archivo']}")
            got = hashlib.sha256(path.read_bytes()).hexdigest()
            self.assertEqual(got, row["sha256"], f"sha256 mismatch for {row['archivo']}")

    def test_anclajes_json_is_in_the_repo(self):
        self.assertTrue((ART_DIR / "anclajes.json").exists())


class AnatomiaDataTest(unittest.TestCase):
    """Ruling 2: anatomia.py's own data, never hand-placed per template.
    BODY-GIRO-SOLO-3D-2 deleted this class's own glow-ellipse tests for Hoy's 2D figure (pierna/
    gluteo lighting musculos/espalda's own glow lists) -- Hoy's 2D figure is gone, so
    `anatomia.contexto(t, "hoy", ...)` is never called by the live app any more and
    `anatomia.VISTA_GRUPOS` no longer carries a "hoy" entry for it to light against. The SAME
    training-category highlight, done better, lives in the spin's own muscle tinting
    (tests/test_avatar3d.py's ObjetivoLayerTest and Cuerpo3dJsonRoundtripsTest)."""

    def test_every_view_image_exists(self):
        # BODY-CUERPO-NITIDEZ-1: a view whose image carries the 800/1440 pair (every one here --
        # none of Hoy/Tendencias/Turnos' own views renders vias-aereas) needs both widths; a view
        # marked not-nitida would need only the single file. BODY-CUERPO-VISTA-TEMA-OSCURO-1
        # ruling 2: one art set now (claro only), so this no longer loops over themes.
        for pantalla, vistas in anatomia.VISTAS_POR_PANTALLA.items():
            for v in vistas:
                nitida = v["imagen"] not in anatomia._SIN_SRCSET
                if nitida:
                    for ancho in ("800", "1440"):
                        path = ART_DIR / f"{v['imagen']}-claro-{ancho}.webp"
                        self.assertTrue(path.exists(), f"{pantalla}/{v['id']}: missing {path.name}")
                else:
                    path = ART_DIR / f"{v['imagen']}-claro.webp"
                    self.assertTrue(path.exists(), f"{pantalla}/{v['id']}: missing {path.name}")

    def test_categoria_enum_is_the_one_vocabulary(self):
        # BODY-CUERPO-VISTA-1-M ruling 1: both tools' schemas read this same tuple.
        self.assertEqual(anatomia.CATEGORIA_ENUM,
                          ("pierna", "gluteo", "espalda", "pecho", "hombro", "brazo", "core",
                           "cardio", "movilidad", "otro"))

    def test_categoria_grupos_is_data(self):
        # BODY-MUSCULO-19-1 ruling 1: CATEGORIA_GRUPOS is now DERIVED from anatomia.EJERCICIO_
        # REGIONES (the regions with weight > 0) -- "espalda" and "brazo" widen to their own
        # secondary movers, "core" now includes its own secondary mover too.
        self.assertEqual(anatomia.CATEGORIA_GRUPOS["pierna"], frozenset({"cuadriceps", "isquios"}))
        self.assertEqual(anatomia.CATEGORIA_GRUPOS["gluteo"], frozenset({"gluteos"}))
        self.assertEqual(anatomia.CATEGORIA_GRUPOS["espalda"],
                          frozenset({"dorsales", "espalda_alta", "deltoides_post", "lumbares"}))
        self.assertEqual(anatomia.CATEGORIA_GRUPOS["pecho"], frozenset({"pecho"}))
        self.assertEqual(anatomia.CATEGORIA_GRUPOS["hombro"], frozenset({"hombros"}))
        self.assertEqual(anatomia.CATEGORIA_GRUPOS["brazo"], frozenset({"biceps", "triceps", "antebrazos"}))
        self.assertEqual(anatomia.CATEGORIA_GRUPOS["core"], frozenset({"abdomen", "oblicuos"}))
        for sin_grupo in ("cardio", "movilidad", "otro"):
            self.assertNotIn(sin_grupo, anatomia.CATEGORIA_GRUPOS, f"{sin_grupo!r} lights nothing by design")

    def test_grupos_de_categorias_unions_and_normalises_case(self):
        got = anatomia.grupos_de_categorias(["PECHO", "hombro"])
        self.assertEqual(got, frozenset({"pecho", "hombros"}))

    def test_unknown_category_lights_nothing(self):
        self.assertEqual(anatomia.grupos_de_categorias(["day off", None, ""]), frozenset())

    def test_legacy_free_text_category_reads_and_lights_nothing(self):
        # BODY-CUERPO-VISTA-1-M ruling 2: "piernas" (plural) was a real pre-this-slice stored
        # value under the old free-text vocabulary -- it is never rewritten, and it now reads as
        # unrecognised rather than crashing or being guessed back into a group.
        self.assertEqual(anatomia.grupos_de_categorias(["piernas", "hombros", "brazos"]), frozenset())

    def test_grupos_ordenados_is_stable(self):
        got = anatomia.grupos_ordenados(frozenset({"isquios", "pecho", "gluteos"}))
        self.assertEqual(got, ["pecho", "gluteos", "isquios"])

    def test_texto_liviano_a_proposito_is_none_for_no_zonas(self):
        self.assertIsNone(anatomia.texto_liviano_a_proposito(_T(), set()))

    def test_texto_liviano_a_proposito_names_the_zona(self):
        txt = anatomia.texto_liviano_a_proposito(_T(), {"hombro"})
        self.assertEqual(txt, "Más liviano a propósito: hombro en recuperación")

    def test_texto_liviano_a_proposito_orders_several_zonas_by_the_enum(self):
        # Given out of order, always read back in CATEGORIA_ENUM's own order.
        txt = anatomia.texto_liviano_a_proposito(_T(), {"hombro", "pierna"})
        self.assertIn("pierna, hombro", txt)


def _T():
    from body.i18n import T
    return T("es")


class CuerpoVistaHoyTest(unittest.TestCase):
    """Rulings 3-4: Hoy's own component -- views, aria-pressed, glow follows a planned session."""

    def setUp(self):
        self.conn = _reset_db(self)

    def _hoy_iso(self, pid: int) -> str:
        return fechas.hoy_local(db.person(self.conn, pid)).isoformat()

    def _algun_dato_hoy(self, pid: int) -> None:
        """So /'s own `_latest_day` gate finds a day at all -- otherwise it renders soon.html, a
        different template this slice does not touch."""
        db.set_metric(self.conn, self._hoy_iso(pid), "resting_hr", 55.0, "garmin", pid)
        self.conn.commit()

    def _plan_hoy(self, pid: int, ejercicios: list) -> None:
        self.conn.execute(
            "INSERT INTO plan (person_id, day, title, status, ejercicios_json) VALUES (?, ?, 'Upper B', "
            "'accepted', ?)", (pid, self._hoy_iso(pid), json.dumps(ejercicios, ensure_ascii=False)))
        self.conn.commit()

    def test_no_plan_shows_no_session_caption_and_no_glow(self):
        pid = _mk_person(self.conn)
        self._algun_dato_hoy(pid)
        _use(pid)
        r = client.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Hoy no hay sesión planeada.", r.text)

    def test_planned_session_lights_its_categories(self):
        pid = _mk_person(self.conn)
        self._algun_dato_hoy(pid)
        self._plan_hoy(pid, [{"ejercicio": "remo con barra", "series": 4, "categoria": "espalda"},
                              {"ejercicio": "press militar", "series": 3, "categoria": "hombro"}])
        _use(pid)
        r = client.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Iluminado: lo que entrena tu sesión de hoy", r.text)
        self.assertIn("hombros", r.text)
        self.assertIn("dorsales", r.text)
        self.assertNotIn("Hoy no hay sesión planeada.", r.text)

    def test_planned_session_with_pierna_and_gluteo_lights_front_and_back_ellipses(self):
        # BODY-CUERPO-VISTA-1-M ruling 3: a categorised plan for today lights the right ellipses on
        # both Músculos (front) and Espalda (back) from the same session.
        pid = _mk_person(self.conn)
        self._algun_dato_hoy(pid)
        self._plan_hoy(pid, [{"ejercicio": "sentadilla", "series": 4, "categoria": "pierna"},
                              {"ejercicio": "hip thrust", "series": 3, "categoria": "gluteo"}])
        _use(pid)
        r = client.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Iluminado: lo que entrena tu sesión de hoy", r.text)
        self.assertIn("cuádriceps", r.text)
        self.assertIn("glúteos", r.text)
        self.assertIn("isquiotibiales", r.text)

    def test_planned_session_with_no_recognised_category_reads_as_no_session(self):
        pid = _mk_person(self.conn)
        self._algun_dato_hoy(pid)
        self._plan_hoy(pid, [{"ejercicio": "algo raro", "series": 4, "categoria": "misterio"}])
        _use(pid)
        r = client.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Hoy no hay sesión planeada.", r.text)

    def test_english_shows_english_strings(self):
        pid = _mk_person(self.conn, lang="en")
        self._algun_dato_hoy(pid)
        _use(pid)
        r = client.get("/")
        self.assertIn("Muscles", r.text)
        self.assertIn("No session planned today.", r.text)

    def test_open_lesion_with_zonas_shows_the_recovering_caption_and_hatch(self):
        # BODY-LESION-ZONA-1 ruling 4. BODY-GIRO-SOLO-3D-2: the 2D hatch is gone -- the lesion
        # reaches only the spin's own `cuerpo3d-lesion` blob now.
        pid = _mk_person(self.conn)
        self._algun_dato_hoy(pid)
        hoy = self._hoy_iso(pid)
        db.crear_periodo(self.conn, pid, "lesion", hoy, zonas=["hombro"])
        self.conn.commit()
        _use(pid)
        r = client.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertIn("En recuperación: hombro", r.text)
        m = re.search(r'<script type="application/json" class="cuerpo3d-lesion">(.*?)</script>', r.text)
        self.assertIsNotNone(m)
        self.assertIn("hombros", m.group(1))

    def test_no_open_lesion_shows_no_recovering_caption(self):
        pid = _mk_person(self.conn)
        self._algun_dato_hoy(pid)
        _use(pid)
        r = client.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertNotIn("En recuperación", r.text)
        m = re.search(r'<script type="application/json" class="cuerpo3d-lesion">(.*?)</script>', r.text)
        self.assertIsNotNone(m)
        self.assertEqual(m.group(1).strip(), "null")

    def test_closed_lesion_shows_no_recovering_caption(self):
        pid = _mk_person(self.conn)
        self._algun_dato_hoy(pid)
        hoy = self._hoy_iso(pid)
        db.crear_periodo(self.conn, pid, "lesion", "2026-01-01", "2026-01-05", zonas=["hombro"])
        self.conn.commit()
        _use(pid)
        r = client.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertNotIn("En recuperación", r.text)


class CuerpoVistaTendenciasTest(unittest.TestCase):
    """BODY-GIRO-SOLO-3D-2: Tendencias' own 3D spin, restricted to the two layers its retired 2D
    figure showed (corazon, pulmones -- the generic whole-body view maps to piel, the spin's own
    external layer), shown regardless of data (the spin always renders; nothing here gates it on
    a day with enough history, unlike the old static glow it replaces)."""

    def setUp(self):
        self.conn = _reset_db(self)

    def test_heart_and_lungs_layers_render_regardless_of_data(self):
        pid = _mk_person(self.conn)
        today = fechas.hoy_local(db.person(self.conn, pid))
        for i in range(20):
            d = (today - __import__("datetime").timedelta(i)).isoformat()
            db.set_metric(self.conn, d, "resting_hr", 55.0, "garmin", pid)
        self.conn.commit()
        _use(pid)
        r = client.get("/trends")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Tendencias gira el cuerpo hacia el corazón y los pulmones", r.text)
        self.assertIn("Corazón", r.text)
        self.assertIn("Pulmones", r.text)
        self.assertIn("Piel", r.text)
        self.assertNotIn("cuerpo3d-seg", r.text)


class CuerpoVistaTurnosTest(unittest.TestCase):
    """BODY-GIRO-SOLO-3D-2: Turnos' own 3D spin, restricted to nervios/piel, PLUS its own separate
    2D brain card -- the one 2D figure left anywhere in the app, no switch, until
    BODY-GIRO-SISTEMAS-1 gives the brain a 3D layer."""

    def setUp(self):
        self.conn = _reset_db(self)

    def test_brain_card_and_spin_both_render(self):
        pid = _mk_person(self.conn)
        db.set_trabaja_turnos(self.conn, True, pid)
        self.conn.commit()
        _use(pid)
        r = client.get("/shifts")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Turnos gira el cuerpo hacia el cerebro y los nervios", r.text)
        self.assertIn("Cerebro y sueño", r.text)
        self.assertIn("Nervios", r.text)
        self.assertNotIn("cuerpo3d-seg", r.text)
        self.assertIn('data-recorte="cabeza"', r.text)


class TemplateHoldsNoStyleElementTest(unittest.TestCase):
    """BODY-LESION-ZONA-1-M: nothing in the page goes through an inline <style> block the page's
    style-src 'self' CSP would drop. BODY-GIRO-SOLO-3D-2: the hatch itself (`.cuerpo-vista-glow.
    limitada`) was the 2D figure's own look for a recovering zone -- gone with that figure, the
    recovering caption now reaching only the spin's own `cuerpo3d-lesion` blob (see
    test_open_lesion_with_zonas_shows_the_recovering_caption_and_hatch above)."""

    def test_template_holds_no_style_element(self):
        template = (Path(__file__).resolve().parent.parent / "body" / "templates"
                    / "_cuerpo_vista.html").read_text(encoding="utf-8")
        self.assertNotIn("<style", template.lower())


if __name__ == "__main__":
    unittest.main()
