"""BODY-CUERPO-SPIN-HOY-1: the image spin, Carlos's own approved design (surface, quoted verbatim
in the ledger) -- originally behind a 2D/3D switch BODY-AVATAR-3D-VISOR-1 first built, retired by
BODY-GIRO-SOLO-3D-2 once every screen moved to 3D, except Turnos' own brain view, which stayed a
separate 2D card until BODY-GIRO-SISTEMAS-1 ruling 5 moved it onto the same nervios 3D layer.
`body.rutas.hoy.CUERPO_GIRO_VISIBLE` (True by default) still hides the whole spin on Hoy if a
later problem needs that, one flag away.
"""
import json
import re
import subprocess
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

from fastapi.testclient import TestClient

from body import anatomia, config, db, garmin_adapter, giro, identity, seguridad, web
from body.rutas import comun, hoy as hoy_rutas

client = TestClient(web.app, follow_redirects=False)

ROOT = Path(__file__).resolve().parent.parent
GIRO_DIR = ROOT / "body" / "static" / "giro"
AVATAR_DIR = ROOT / "body" / "static" / "avatar"


def _reset_db(tc: unittest.TestCase):
    orig = config.DB_PATH
    tc.addCleanup(lambda: setattr(config, "DB_PATH", orig))
    tc.addCleanup(web.app.dependency_overrides.clear)
    config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "avatar3d.db"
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
    m = re.search(rf'<script type="application/json" class="{clase}">(.*?)</script>', html, re.S)
    return json.loads(m.group(1)) if m else None


def _actividad_con_set(conn, person_id: int, source_id: str, day: str, categoria: str) -> None:
    conn.execute(
        "INSERT INTO activity (person_id, source_id, day, start_local, type, name, source) "
        "VALUES (?, ?, ?, ?, 'strength_training', NULL, 'garmin')",
        (person_id, source_id, day, f"{day}T07:00:00"))
    conn.commit()
    db.save_exercise_sets(conn, person_id, "garmin", source_id, [garmin_adapter.ExerciseSet(
        set_type="active", category=categoria, exercise="press", reps=8.0, weight_value=50.0,
        weight_unit="kg", duration_s=30.0, start_local=f"{day}T07:00:00")])
    conn.commit()


def _plan_hoy(conn, person_id: int, day: str, categoria: str) -> None:
    conn.execute(
        "INSERT INTO plan (person_id, day, title, status, ejercicios_json) VALUES (?, ?, 'Plan', "
        "'accepted', ?)",
        (person_id, day, json.dumps([{"ejercicio": "x", "series": 3, "categoria": categoria}])))
    conn.commit()


class ArchivosCopiadosTest(unittest.TestCase):
    """Ruling 1/2: the removed stand-in's files are gone; the spin's own engine scripts and the
    112 art files (96 frames + 16 masks) are in body/static/giro/, served as their real type."""

    def test_the_old_stand_in_directory_is_gone(self):
        self.assertFalse(AVATAR_DIR.exists())

    def test_engine_scripts_exist_and_are_served_as_javascript(self):
        # BODY-GIRO-SOLO-3D-2: giro-interruptor.js (the 2D/3D switch) is gone for good.
        # BODY-GIRO-SISTEMAS-1 ruling 5: cuerpo-vista.js (the last 2D figure's own script) is gone
        # too -- giro.js is the only figure engine left anywhere in the app.
        for rel in ("giro.js",):
            path = ROOT / "body" / "static" / rel
            self.assertTrue(path.is_file(), rel)
            r = client.get(f"/static/{rel}")
            self.assertEqual(r.status_code, 200, rel)
            self.assertEqual(r.headers.get("content-type", "").split(";")[0], "text/javascript", rel)

    def test_the_last_2d_figure_script_is_gone(self):
        self.assertFalse((ROOT / "body" / "static" / "cuerpo-vista.js").exists())

    def test_the_switch_script_is_gone(self):
        self.assertFalse((ROOT / "body" / "static" / "giro-interruptor.js").exists())

    def test_every_frame_and_mask_is_served_with_its_type(self):
        checked = 0
        for capa in giro.CAPAS:
            for i in range(giro.N_VISTAS):
                r = client.get(f"/static/giro/{giro.nombre_cuadro(capa, i)}")
                self.assertEqual(r.status_code, 200, capa)
                self.assertEqual(r.headers.get("content-type", "").split(";")[0], "image/webp")
                checked += 1
        for i in range(giro.N_VISTAS):
            r = client.get(f"/static/giro/{giro.nombre_mascara(i)}")
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r.headers.get("content-type", "").split(";")[0], "image/png")
            checked += 1
        self.assertEqual(checked, 112)

    def test_webp_is_served_even_when_the_machines_table_lacks_the_entry(self):
        """BODY-GIRO-WEBP-MIMETYPE-1: body/web.py's own `mimetypes.add_type("image/webp", ".webp")`
        must not depend on the host's own mimetypes table already knowing .webp (Windows' Python
        3.12 has no such entry; 3.13 added it). A fresh subprocess -- so body.web is imported for
        the first time in a process whose table had .webp removed right before that import --
        proves the registration itself puts it back, not the ambient table. Checked by hand:
        with that `add_type` line taken out of body/web.py, this same probe prints `200` then
        `application/octet-stream` instead of `image/webp`."""
        script = (
            "import mimetypes, os, sys\n"
            "mimetypes.init()\n"
            "mimetypes.types_map.pop('.webp', None)\n"
            "mimetypes.common_types.pop('.webp', None)\n"
            "assert mimetypes.guess_type('x.webp') == (None, None)\n"
            "sys.path.insert(0, os.getcwd())\n"
            "import tests._isolate\n"
            "from fastapi.testclient import TestClient\n"
            "from body import web, giro\n"
            "c = TestClient(web.app, follow_redirects=False)\n"
            "r = c.get('/static/giro/' + giro.nombre_cuadro(giro.CAPAS[0], 0))\n"
            "print(r.status_code)\n"
            "print(r.headers.get('content-type', ''))\n"
        )
        # A fresh interpreter importing fastapi/body.web from scratch takes ~47s alone (measured)
        # and runs slower still alongside the gate's other concurrent processes, so the timeout
        # here is generous rather than tight.
        proc = subprocess.run(
            [sys.executable, "-c", script], cwd=str(ROOT),
            capture_output=True, text=True, timeout=240)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
        self.assertEqual(lines[-2:], ["200", "image/webp"], proc.stdout)


class SpinRendersOnEveryScreenTest(unittest.TestCase):
    """BODY-GIRO-SOLO-3D-2: the 2D/3D switch is gone -- the spin is now the only figure anywhere,
    on Hoy, Tendencias and Turnos alike. BODY-GIRO-SISTEMAS-1 ruling 5 closed the one remaining
    gap: Turnos' own brain view, which used to be a separate 2D `cuerpo-vista-track`, is now the
    same nervios 3D layer, lit by the sistemas model."""

    def setUp(self):
        self.conn = _reset_db(self)

    def test_hoy_carries_the_spin_block_and_no_switch(self):
        pid = _mk_person(self.conn)
        _algun_dato_hoy(self.conn, pid)
        _use(pid)
        r = client.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertNotIn('cuerpo3d-seg', r.text)
        self.assertIn('cuerpo3d-track', r.text)
        self.assertIn('cuerpo3d-regiones', r.text)
        self.assertIn('giro-capas', r.text)
        self.assertIn('giro-escena', r.text)
        self.assertNotIn("cuerpo-vista-track", r.text)

    def test_trends_carries_the_spin_block_restricted_to_its_own_layers(self):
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
        self.assertNotIn("cuerpo3d-seg", r.text)
        self.assertIn("cuerpo3d-track", r.text)
        self.assertNotIn("cuerpo-vista-track", r.text)
        capas = _bloque_json(r.text, "cuerpo3d-rutas-capas")
        self.assertEqual(set(capas), {"corazon", "pulmones", "piel"})

    def test_shifts_carries_the_spin_block_with_no_separate_brain_card(self):
        # BODY-GIRO-SISTEMAS-1 ruling 5: the brain's own separate 2D card (cerebro_vista) is gone
        # for good -- the brain is the SAME nervios 3D layer, lit by the sistemas model.
        pid = _mk_person(self.conn)
        db.set_trabaja_turnos(self.conn, True, pid)
        self.conn.commit()
        _use(pid)
        r = client.get("/shifts")
        self.assertEqual(r.status_code, 200)
        self.assertNotIn("cuerpo3d-seg", r.text)
        self.assertIn("cuerpo3d-track", r.text)
        capas = _bloque_json(r.text, "cuerpo3d-rutas-capas")
        self.assertEqual(set(capas), {"nervios", "piel"})
        self.assertNotIn("cuerpo-vista-track", r.text)
        self.assertNotIn('data-recorte="cabeza"', r.text)
        self.assertNotIn("cerebro_vista", r.text)
        nivel = _bloque_json(r.text, "cuerpo3d-sistemas-nivel")
        self.assertIn("nervios", nivel)


class DataAttributesTest(unittest.TestCase):
    """Ruling 3: URLs come from `static_url`, so the STATIC_HASH `?v=` applies -- never a
    hand-written path."""

    def setUp(self):
        self.conn = _reset_db(self)

    def test_engine_script_carries_a_static_url_url(self):
        pid = _mk_person(self.conn)
        _algun_dato_hoy(self.conn, pid)
        _use(pid)
        r = client.get("/")
        self.assertEqual(r.status_code, 200)
        hash_ = comun.STATIC_HASH
        self.assertIn(f'src="/static/giro.js?v={hash_}"', r.text)
        self.assertNotIn("giro-interruptor.js", r.text)

    def test_every_frame_and_mask_path_in_the_blobs_carries_static_url_urls(self):
        pid = _mk_person(self.conn)
        _algun_dato_hoy(self.conn, pid)
        _use(pid)
        r = client.get("/")
        self.assertEqual(r.status_code, 200)
        hash_ = comun.STATIC_HASH
        capas = _bloque_json(r.text, "cuerpo3d-rutas-capas")
        mascaras = _bloque_json(r.text, "cuerpo3d-rutas-mascaras")
        self.assertEqual(set(capas), set(giro.CAPAS))
        for c in giro.CAPAS:
            self.assertEqual(len(capas[c]), giro.N_VISTAS)
            for url in capas[c]:
                self.assertTrue(url.startswith("/static/giro/"), url)
                self.assertTrue(url.endswith(f"?v={hash_}"), url)
        self.assertEqual(len(mascaras), giro.N_VISTAS)
        for url in mascaras:
            self.assertTrue(url.startswith("/static/giro/"), url)
            self.assertTrue(url.endswith(f"?v={hash_}"), url)


class Cuerpo3dJsonRoundtripsTest(unittest.TestCase):
    """Ruling 5/9, widened by BODY-MUSCULO-19-1 ruling 2: the inlined `estados` blob carries every
    GIRO_REGIONES name with a state -- all 19 are model-tracked now, so a bare `musculo.compute`
    carries musculo's own state for every one of them; nothing returns `no_medido` for a muscle any
    more. Six flat blobs, never one nested object (test_estados_vacios.py's own leak sweep flags a
    bare "{{"/"}}"/"{}"/"[]" anywhere in rendered HTML)."""

    def setUp(self):
        self.conn = _reset_db(self)

    def test_embedded_estados_matches_giro_construir_estados(self):
        pid = _mk_person(self.conn)
        _algun_dato_hoy(self.conn, pid)
        from body import fechas, musculo
        today_local = fechas.hoy_local(db.person(self.conn, pid))
        self.conn.execute(
            "INSERT INTO plan (person_id, day, title, status, ejercicios_json) VALUES (?, ?, 'Upper B', "
            "'accepted', ?)",
            (pid, today_local.isoformat(),
             json.dumps([{"ejercicio": "press militar", "series": 3, "categoria": "hombro"}])))
        self.conn.commit()
        _use(pid)
        r = client.get("/")
        self.assertEqual(r.status_code, 200)
        estados = _bloque_json(r.text, "cuerpo3d-regiones")
        colores = _bloque_json(r.text, "cuerpo3d-colores")
        nombres = _bloque_json(r.text, "cuerpo3d-nombres")
        estados_texto = _bloque_json(r.text, "cuerpo3d-estados-texto")
        objetivo = _bloque_json(r.text, "cuerpo3d-objetivo")
        vistas_texto = _bloque_json(r.text, "cuerpo3d-vistas")
        estados_modelo = {clave: estado.estado for clave, estado in
                           musculo.compute(self.conn, today_local.isoformat(), pid).items()}
        self.assertEqual(estados, giro.construir_estados(estados_modelo))
        self.assertEqual(colores, {k: (list(v) if v else None) for k, v in giro.COLORES.items()})
        self.assertEqual(set(nombres), {r for r in giro.GIRO_REGIONES if r is not None})
        self.assertEqual(set(estados_texto), {"en_rango", "recuperando", "subentrenado",
                                               "sobrecargado", "sin_datos", "historial_corto", "no_medido"})
        self.assertIn("hombros", objetivo)
        self.assertEqual(len(vistas_texto), giro.N_VISTAS)

    def test_every_region_reads_sin_datos_with_no_sets_never_no_medido(self):
        # BODY-MUSCULO-19-1 ruling 2: all 19 are tracked now, so a region with no sets at all
        # reads "sin_datos" (musculo.compute's own word), never "no_medido" (that word is for a
        # region outside the model entirely, which no longer exists).
        pid = _mk_person(self.conn)
        _algun_dato_hoy(self.conn, pid)
        _use(pid)
        r = client.get("/")
        self.assertEqual(r.status_code, 200)
        estados = _bloque_json(r.text, "cuerpo3d-regiones")
        for clave in ("triceps", "antebrazos", "oblicuos", "trapecio", "cuello", "lumbares",
                      "aductores", "gemelos", "tibiales"):
            self.assertEqual(estados[clave], "sin_datos")

    def test_no_training_no_plan_no_lesion_still_renders_every_region_never_a_bare_literal(self):
        pid = _mk_person(self.conn)
        _algun_dato_hoy(self.conn, pid)
        _use(pid)
        r = client.get("/")
        self.assertEqual(r.status_code, 200)
        estados = _bloque_json(r.text, "cuerpo3d-regiones")
        self.assertEqual(set(estados), {rg for rg in giro.GIRO_REGIONES if rg is not None})
        for clave in ("pecho", "hombros", "biceps", "cuadriceps", "abdomen", "dorsales",
                      "espalda_alta", "deltoides_post", "gluteos", "isquios", "triceps",
                      "antebrazos", "oblicuos", "trapecio", "cuello", "lumbares", "aductores",
                      "gemelos", "tibiales"):
            self.assertEqual(estados[clave], "sin_datos")
        self.assertIsNone(_bloque_json(r.text, "cuerpo3d-objetivo"))
        self.assertNotIn("{{", r.text)
        self.assertNotIn("}}", r.text)
        self.assertNotIn("{}", r.text)
        self.assertNotIn("[]", r.text)


class PeriodoControlTest(unittest.TestCase):
    """BODY-GIRO-PERIODO-1 ruling 2/3/6: the two window alternates render and match
    musculo.compute_ventana's own states, and the control/caption render in both languages."""

    def setUp(self):
        self.conn = _reset_db(self)

    def test_ventana_blobs_carry_the_30_and_90_day_alternates(self):
        from body import fechas, musculo
        pid = _mk_person(self.conn)
        _algun_dato_hoy(self.conn, pid)
        today_local = fechas.hoy_local(db.person(self.conn, pid))
        _use(pid)
        r = client.get("/")
        self.assertEqual(r.status_code, 200)
        for dias in (30, 90):
            ventana = _bloque_json(r.text, f"cuerpo3d-ventana-{dias}")
            estados_modelo = {c: e.estado for c, e in
                               musculo.compute_ventana(self.conn, today_local.isoformat(), pid, dias).items()}
            self.assertEqual(ventana, giro.construir_estados(estados_modelo))

    def test_control_and_caption_render_in_spanish(self):
        pid = _mk_person(self.conn)
        _algun_dato_hoy(self.conn, pid)
        _use(pid)
        r = client.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertIn('giro-periodo-seg', r.text)
        for dias in ("7", "30", "90"):
            self.assertIn(f'data-periodo="{dias}"', r.text)
        self.assertIn('giro-periodo-caption', r.text)
        self.assertIn("7 días", r.text)
        self.assertIn("30 días", r.text)
        self.assertIn("90 días", r.text)
        caption = _bloque_json(r.text, "cuerpo3d-periodo-caption")
        self.assertIn("{n}", caption)

    def test_control_and_caption_render_in_english(self):
        pid = _mk_person(self.conn)
        _algun_dato_hoy(self.conn, pid)
        db.set_language(self.conn, "en", pid)
        self.conn.commit()
        _use(pid)
        r = client.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertIn("7 days", r.text)
        self.assertIn("30 days", r.text)
        self.assertIn("90 days", r.text)
        caption = _bloque_json(r.text, "cuerpo3d-periodo-caption")
        self.assertIn("{n}", caption)

    def test_first_button_is_checked_aria_checked_true(self):
        pid = _mk_person(self.conn)
        _algun_dato_hoy(self.conn, pid)
        _use(pid)
        r = client.get("/")
        self.assertEqual(r.status_code, 200)
        m = re.search(r'<div class="seg giro-periodo-seg"[^>]*>(.*?)</div>', r.text, re.S)
        self.assertIsNotNone(m)
        bloque = re.sub(r"\s+", " ", m.group(1))
        self.assertIn('data-periodo="7" role="radio" aria-checked="true"', bloque)
        self.assertIn('data-periodo="30" role="radio" aria-checked="false"', bloque)
        self.assertIn('data-periodo="90" role="radio" aria-checked="false"', bloque)


class ObjetivoLayerTest(unittest.TestCase):
    """BODY-CUERPO-ESTADO-MUSCULO-1 ruling 5, restored: `objetivo` (the plan's own target layer)
    and `estados` (the model's own state layer) never collapse into one word."""

    def setUp(self):
        self.conn = _reset_db(self)

    def test_a_planned_muscle_that_is_also_recovering_shows_both_layers(self):
        from body import fechas
        pid = _mk_person(self.conn)
        _algun_dato_hoy(self.conn, pid)
        today = fechas.hoy_local(db.person(self.conn, pid))
        _actividad_con_set(self.conn, pid, "a1", (today - timedelta(1)).isoformat(), "hombro")
        _plan_hoy(self.conn, pid, today.isoformat(), "hombro")
        _use(pid)
        r = client.get("/")
        self.assertEqual(r.status_code, 200)
        estados = _bloque_json(r.text, "cuerpo3d-regiones")
        objetivo = _bloque_json(r.text, "cuerpo3d-objetivo")
        self.assertEqual(estados.get("hombros"), "recuperando")
        self.assertIn("hombros", objetivo)

    def test_a_plan_target_in_a_region_with_no_sets_still_reads_sin_datos(self):
        """BODY-MUSCULO-19-1 ruling 2: every region is model-tracked now, so `objetivo` (the
        plan's own target layer) and `estados` (the model's own state layer) still never collapse
        -- a region that is a target but has no sets of its own stays "sin_datos", not promoted by
        carrying a target (the premise this test used to prove the other way round, through an
        untracked region, no longer applies: there is not one left)."""
        from body import fechas
        pid = _mk_person(self.conn)
        _algun_dato_hoy(self.conn, pid)
        today = fechas.hoy_local(db.person(self.conn, pid))
        _plan_hoy(self.conn, pid, today.isoformat(), "hombro")
        _use(pid)
        r = client.get("/")
        self.assertEqual(r.status_code, 200)
        estados = _bloque_json(r.text, "cuerpo3d-regiones")
        objetivo = _bloque_json(r.text, "cuerpo3d-objetivo")
        self.assertIn("hombros", objetivo)
        for clave in ("triceps", "antebrazos", "oblicuos"):
            self.assertEqual(estados[clave], "sin_datos")


class I18nKeysExistTest(unittest.TestCase):
    """The new keys this slice adds exist in both languages, plus the reused switch keys."""

    _CLAVES = [
        "cuerpo.detalle3d.inicial",
        "cuerpo.giro.capa.musculos", "cuerpo.giro.capa.esqueleto", "cuerpo.giro.capa.corazon",
        "cuerpo.giro.capa.pulmones", "cuerpo.giro.capa.nervios", "cuerpo.giro.capa.piel",
        "cuerpo.giro.vista.frente", "cuerpo.giro.vista.lado", "cuerpo.giro.vista.espalda",
        "cuerpo.giro.pista", "cuerpo.giro.cargando", "cuerpo.giro.aria", "cuerpo.giro.objetivo",
        "cuerpo.giro.estado.en_rango", "cuerpo.giro.estado.recuperando", "cuerpo.giro.estado.subentrenado",
        "cuerpo.giro.estado.sobrecargado", "cuerpo.giro.estado.sin_datos",
        "cuerpo.giro.estado.historial_corto", "cuerpo.giro.estado.no_medido",
        "cuerpo.giro.region.triceps", "cuerpo.giro.region.antebrazos", "cuerpo.giro.region.oblicuos",
        "cuerpo.giro.region.trapecio", "cuerpo.giro.region.cuello", "cuerpo.giro.region.lumbares",
        "cuerpo.giro.region.aductores", "cuerpo.giro.region.gemelos", "cuerpo.giro.region.tibiales",
        "cuerpo.giro.periodo.aria", "cuerpo.giro.periodo.caption",
    ]

    def test_every_key_exists_in_both_languages(self):
        i18n_dir = ROOT / "body" / "i18n"
        es = json.loads((i18n_dir / "es.json").read_text(encoding="utf-8"))
        en = json.loads((i18n_dir / "en.json").read_text(encoding="utf-8"))
        for clave in self._CLAVES:
            self.assertIn(clave, es, clave)
            self.assertIn(clave, en, clave)


class CuerpoGiroVisibleDefaultOnTest(unittest.TestCase):
    """BODY-CUERPO-SPIN-HOY-1 ruling 1: the flag is renamed and now defaults True -- the switch
    this slice ships is visible by default, one byte away from hidden again if ever needed."""

    def setUp(self):
        self.conn = _reset_db(self)

    def test_default_is_true(self):
        self.assertTrue(hoy_rutas.CUERPO_GIRO_VISIBLE)

    def test_the_old_flag_name_is_gone(self):
        self.assertFalse(hasattr(hoy_rutas, "CUERPO3D_VISIBLE"))

    def test_flipping_the_flag_off_hides_every_spin_marker(self):
        pid = _mk_person(self.conn)
        _algun_dato_hoy(self.conn, pid)
        _use(pid)
        with patch.object(hoy_rutas, "CUERPO_GIRO_VISIBLE", False):
            r = client.get("/")
        self.assertEqual(r.status_code, 200)
        for marker in ("cuerpo3d-track", "giro-escena", "cuerpo3d-regiones"):
            self.assertNotIn(marker, r.text, marker)


class StandInGoneTest(unittest.TestCase):
    """Ruling 1: the three.js stand-in, its figure JSON and its honesty line are gone for good --
    never reachable, flag on or off."""

    def setUp(self):
        self.conn = _reset_db(self)

    def test_hoy_never_names_the_removed_figure_or_viewer_files(self):
        pid = _mk_person(self.conn)
        _algun_dato_hoy(self.conn, pid)
        _use(pid)
        r = client.get("/")
        self.assertEqual(r.status_code, 200)
        for marker in ("figura-v0.json", "avatar3d.js", "avatar/visor.js",
                       "Figura provisional: la anatomía real llega pronto.",
                       "Stand-in figure: the real anatomy is coming."):
            self.assertNotIn(marker, r.text, marker)

    def test_etiquetas_regiones_and_estado3d_are_gone_from_anatomia(self):
        self.assertFalse(hasattr(anatomia, "etiquetas_regiones"))
        self.assertFalse(hasattr(anatomia, "etiquetas_estado3d"))


class CspUnchangedTest(unittest.TestCase):
    """Ruling 3: no CSP widening -- the exact header test_seguridad.py already pins."""

    def test_csp_string_is_unchanged(self):
        self.assertEqual(
            seguridad.content_security_policy(),
            "default-src 'self'; script-src 'self'; style-src 'self'; font-src 'self'; "
            "img-src 'self' data:; connect-src 'self'; manifest-src 'self'; worker-src 'self'; "
            "object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'",
        )


if __name__ == "__main__":
    unittest.main()
