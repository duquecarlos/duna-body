"""BODY-ASISTENTE-PANEL-1: the assistant panel that every signed-in page mounts (agent-ui-v1),
and the `demo` provider that lets it be measured in a browser with no real key."""
import os
import re
import tempfile
import unittest
from pathlib import Path

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from tests._rutas import rutas_planas

from body import config, db, goals, identity, web
from body.agente import conversacion as agente_conversacion
from body.agente import herramientas
from body.i18n import T
from body.rutas import asistente, comun

# Routes that answer with something other than a signed-in base.html page: a non-HTML API, a
# static asset, a liveness check, or sign-in/consent plumbing the assistant never mounts on.
_NO_BASE_PAGE = {
    "/sw.js", "/healthz", "/login", "/login/cuenta/start", "/login/cuenta/callback",
    "/privacidad/consentimiento", "/privacidad/exportar", "/api/vida/semana",
    "/entreno/calendario/dia/{day}",  # BODY-HISTORIA-ENTRENO-CALENDARIO-1: a fragment swapped into
                                       # a page that already carries the assistant
}

_PROVIDER_ENV_VARS = ("BODY_AGENTE_PROVEEDOR", "BODY_AGENTE_MODELO", "BODY_AGENTE_ANTHROPIC_API_KEY",
                      "BODY_AGENTE_OPENAI_API_KEY", "BODY_AGENTE_GEMINI_API_KEY")


def _borrar_env(*nombres):
    guardado = {n: os.environ.pop(n, None) for n in nombres}

    def _restaurar():
        for n, v in guardado.items():
            if v is not None:
                os.environ[n] = v
            else:
                os.environ.pop(n, None)
    return _restaurar


def _reset_db():
    orig = config.DB_PATH
    config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "g.db"
    conn = db.connect()
    db.init(conn)
    return conn, orig


def _seed(conn) -> int:
    for i in range(20):
        day = f"2026-10-{i + 1:02d}"
        db.set_metric(conn, day, "hrv_last_night", 55 + i % 5, "garmin", 1)
        db.set_metric(conn, day, "sleep_minutes", 400 + i, "garmin", 1)
        db.set_metric(conn, day, "resting_hr", 58 - i % 3, "garmin", 1)
        db.set_metric(conn, day, "body_battery_wake", 70 + i % 10, "garmin", 1)
        db.set_metric(conn, day, "stress_avg", 20 + i % 5, "garmin", 1)
        db.set_metric(conn, day, "steps", 7000 + i * 50, "garmin", 1)
    conn.execute(
        "INSERT INTO shift (person_id, day, kind, start_local, source) VALUES "
        "(1, '2026-10-05', 'night', '2026-10-05T22:00:00', 'manual')"
    )
    gid = goals.propose(conn, 1, "Bajar FC en reposo", "2026-10-01", metric_key="resting_hr",
                        direction="lower", target_value=50.0, baseline_value=60.0, deadline="2026-12-01")
    goals.activate(conn, gid)
    conn.commit()
    return gid


def _get_paths():
    return {r.path for r in rutas_planas(web.app.routes) if isinstance(r, APIRoute) and "GET" in r.methods}


def _fill(path: str, day: str, goal_id: int) -> str:
    return path.replace("{day}", day).replace("{goal_id}", str(goal_id))


class ConfiguredEveryPageTest(unittest.TestCase):
    def setUp(self):
        self.conn, self.orig_db_path = _reset_db()
        self.addCleanup(self.conn.close)
        self.addCleanup(lambda: setattr(config, "DB_PATH", self.orig_db_path))
        self.gid = _seed(self.conn)
        self.addCleanup(_borrar_env(*_PROVIDER_ENV_VARS))
        for n in _PROVIDER_ENV_VARS:
            os.environ.pop(n, None)
        os.environ["BODY_AGENTE_PROVEEDOR"] = "demo"
        self.client = TestClient(web.app, follow_redirects=False)

    def test_every_base_page_renders_the_button_and_loads_the_versioned_script(self):
        script_tag = f'src="{comun.static_url("assistant.js")}"'
        pages_checked = 0
        for path in _get_paths():
            if path in _NO_BASE_PAGE:
                continue
            r = self.client.get(_fill(path, "2026-10-05", self.gid))
            if r.headers.get("content-type", "").split(";")[0] != "text/html":
                continue
            pages_checked += 1
            self.assertEqual(r.status_code, 200, path)
            self.assertIn('id="asis-btn"', r.text, path)
            self.assertIn('id="asis-panel"', r.text, path)
            self.assertIn(script_tag, r.text, path)
        self.assertGreater(pages_checked, 5)

    def test_panel_markup_has_aria_labels_and_the_size_control(self):
        # BODY-ASISTENTE-ASPECTO-LOTES-1 ruling 12: aria-modal is set by assistant.js only while
        # the panel genuinely covers the page (the phone sheet, "completo", or the 400px overlay
        # when docking does not fit) -- never a static attribute on the server-rendered markup.
        r = self.client.get("/")
        self.assertIn('aria-label=', r.text)
        self.assertIn('id="asis-size"', r.text)
        self.assertIn('role="dialog"', r.text)
        self.assertNotIn('aria-modal="true"', r.text)


class NotConfiguredNoButtonTest(unittest.TestCase):
    def setUp(self):
        self.conn, self.orig_db_path = _reset_db()
        self.addCleanup(self.conn.close)
        self.addCleanup(lambda: setattr(config, "DB_PATH", self.orig_db_path))
        self.addCleanup(_borrar_env(*_PROVIDER_ENV_VARS))
        for n in _PROVIDER_ENV_VARS:
            os.environ.pop(n, None)
        self.client = TestClient(web.app, follow_redirects=False)

    def test_no_provider_configured_renders_no_button_and_no_script(self):
        r = self.client.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertNotIn('id="asis-btn"', r.text)
        self.assertNotIn("assistant.js", r.text)


class VozBotonTest(unittest.TestCase):
    """BODY-AGENTE-VOZ-1 ruling 2: the mic shows only when a Gemini provider is configured on this
    install, and the "transcribed with Gemini" note shows only while the person's own chosen chat
    provider is NOT Gemini."""

    def setUp(self):
        self.conn, self.orig_db_path = _reset_db()
        self.addCleanup(self.conn.close)
        self.addCleanup(lambda: setattr(config, "DB_PATH", self.orig_db_path))
        self.addCleanup(_borrar_env(*_PROVIDER_ENV_VARS))
        for n in _PROVIDER_ENV_VARS:
            os.environ.pop(n, None)
        self.client = TestClient(web.app, follow_redirects=False)

    def test_demo_mode_shows_the_mic_with_no_gemini_note(self):
        os.environ["BODY_AGENTE_PROVEEDOR"] = "demo"
        r = self.client.get("/")
        self.assertIn('id="asis-voz"', r.text)
        self.assertNotIn(T("es")("asistente.voz.nota_gemini"), r.text)

    def test_only_anthropic_configured_shows_no_mic(self):
        os.environ["BODY_AGENTE_ANTHROPIC_API_KEY"] = "sk-fake"
        r = self.client.get("/")
        self.assertIn('id="asis-btn"', r.text)  # the chat panel itself is configured
        self.assertNotIn('id="asis-voz"', r.text)

    def test_gemini_key_with_anthropic_as_chat_default_shows_mic_and_note(self):
        os.environ["BODY_AGENTE_ANTHROPIC_API_KEY"] = "sk-fake"
        os.environ["BODY_AGENTE_GEMINI_API_KEY"] = "key-fake"
        r = self.client.get("/")
        self.assertIn('id="asis-voz"', r.text)
        self.assertIn(T("es")("asistente.voz.nota_gemini"), r.text)

    def test_gemini_as_the_chosen_chat_provider_shows_mic_with_no_note(self):
        os.environ["BODY_AGENTE_PROVEEDOR"] = "gemini"
        os.environ["BODY_AGENTE_GEMINI_API_KEY"] = "key-fake"
        r = self.client.get("/")
        self.assertIn('id="asis-voz"', r.text)
        self.assertNotIn(T("es")("asistente.voz.nota_gemini"), r.text)

    def test_no_provider_at_all_shows_no_mic_and_no_panel(self):
        r = self.client.get("/")
        self.assertNotIn('id="asis-btn"', r.text)
        self.assertNotIn('id="asis-voz"', r.text)


class CssContentTest(unittest.TestCase):
    """BODY-ASISTENTE-ASPECTO-LOTES-1 ruling 2: the assistant's own CSS now lives entirely in
    body/static/asistente.css; body.css keeps nothing that styles asis-*."""

    def setUp(self):
        self.text = (Path(__file__).resolve().parent.parent / "body" / "static" / "asistente.css").read_text(
            encoding="utf-8")

    def test_message_list_contains_the_scroll_containment_rule(self):
        self.assertIn("overscroll-behavior:contain", self.text)

    def test_the_sub_1024px_full_screen_rule_exists(self):
        self.assertIn("max-width:1023.98px", self.text)
        self.assertIn(".asis-panel", self.text)

    def test_body_css_styles_no_asis_class(self):
        body_css = (Path(__file__).resolve().parent.parent / "body" / "static" / "body.css").read_text(
            encoding="utf-8")
        self.assertNotRegex(body_css, r"\.asis-[a-z]")


class AssistantJsSafetyTest(unittest.TestCase):
    def test_no_innerhtml_assignment_with_model_text_and_no_eval(self):
        js = Path(__file__).resolve().parent.parent / "body" / "static" / "assistant.js"
        text = js.read_text(encoding="utf-8")
        self.assertNotIn("innerHTML", text)
        self.assertNotIn("eval(", text)


class PropuestaCardJsTest(unittest.TestCase):
    """BODY-ASISTENTE-PROPUESTAS-1: the card's Aplicar/Descartar/Deshacer buttons, built the same
    textContent-only way as every other answer node (still covered by AssistantJsSafetyTest above)."""

    @classmethod
    def setUpClass(cls):
        js = Path(__file__).resolve().parent.parent / "body" / "static" / "assistant.js"
        cls.text = js.read_text(encoding="utf-8")

    def test_crea_tarjeta_propuesta_builds_aplicar_and_descartar_buttons(self):
        self.assertIn("function crearTarjetaPropuesta(datos)", self.text)
        self.assertIn("etiquetas.aplicar", self.text)
        self.assertIn("etiquetas.descartar", self.text)
        self.assertIn("etiquetas.deshacer", self.text)

    def test_buttons_post_to_the_propuesta_routes(self):
        self.assertIn('"/asistente/propuestas/" + id + "/" + ruta', self.text)
        self.assertIn('"aplicar"', self.text)
        self.assertIn('"descartar"', self.text)
        self.assertIn('"deshacer"', self.text)

    def test_the_sse_loop_renders_the_propuesta_event_as_a_card(self):
        self.assertIn('nombre === "propuesta"', self.text)
        self.assertIn("crearTarjetaPropuesta(datos)", self.text)

    def test_loaded_conversation_also_redraws_its_proposal_cards(self):
        self.assertIn("(datos.propuestas || []).forEach", self.text)

    def test_the_card_is_queued_and_appended_after_the_steps_and_answer_not_on_arrival(self):
        # BODY-ASISTENTE-PROPUESTAS-1-M fix (b): the propuesta SSE event can arrive before the
        # turn's answer text does, so the card must not be appended to the turn on that event --
        # only queued, then appended once agregarPasos has placed the steps under the question.
        self.assertIn("propuestasPendientes.push(datos)", self.text)
        pasos_idx = self.text.index("agregarPasos(resp, pasos, answerEl)")
        cards_idx = self.text.index("propuestasPendientes.forEach")
        self.assertLess(pasos_idx, cards_idx)


class AssistantJsFixesTest(unittest.TestCase):
    """Text-level checks of the five BODY-ASISTENTE-PANEL-1-M fixes (the orchestrator re-measures
    the real behaviour in a browser after the merge)."""

    @classmethod
    def setUpClass(cls):
        js = Path(__file__).resolve().parent.parent / "body" / "static" / "assistant.js"
        cls.text = js.read_text(encoding="utf-8")

    def test_enter_submits_on_a_computer_and_shift_enter_or_mobile_insert_a_line(self):
        self.assertIn('e.key !== "Enter" || e.shiftKey || esMovil()', self.text)
        self.assertIn("formEl.requestSubmit", self.text)

    def test_a_list_line_starts_or_continues_a_list_without_a_preceding_blank_line(self):
        self.assertIn("function tipoLinea(l)", self.text)
        self.assertIn("function renderLineas(lineas, contenedor)", self.text)
        # The old bug: a whole block rendered as one paragraph unless EVERY line matched the
        # list marker. The fix groups line by line instead.
        self.assertNotIn("lineas.every(function (l) { return /^[-*]", self.text)
        self.assertNotIn("lineas.every(function (l) { return /^\\d+[.)]", self.text)

    def test_the_folded_steps_are_inserted_above_the_answer_not_appended_after_it(self):
        self.assertIn("resp.insertBefore(det, answerEl)", self.text)

    def test_como_plural_is_read_from_the_pipe_separated_i18n_string(self):
        self.assertIn("function formatComo(n)", self.text)
        self.assertIn('String(i18n.como || "{n}").split("|")', self.text)
        self.assertIn("crearPasos(pasos.length, pasos)", self.text)

    def test_completo_leaves_the_nav_rail_visible_and_docked_sizes_reflow_the_page(self):
        # BODY-ASISTENTE-ASPECTO-LOTES-1 ruling 3/12: "completo" fills the content area but leaves
        # the nav rail visible (CSS: --asis-nav-ancho), never the whole window; only a DOCKED size
        # (lado/amplio) reflows the page's own margin. BODY-ANCHO-MEDIO-1 ruling 1 changed the
        # mechanism (an attribute gate in body.css, not a bare "0px"/auto fallback) -- this
        # assertion was rewritten to match, named here per that slice's own instruction to name a
        # changed test and its reason.
        self.assertIn('var esCompleto = tamano === "completo";\n    var acoplado = !esCompleto && cabeAcoplado();', self.text)
        self.assertIn("function anchoNav()", self.text)

    def test_the_panel_fetches_and_renders_the_stored_conversation_on_page_load(self):
        self.assertIn('fetch("/asistente/conversacion/" + id', self.text)
        self.assertIn("resp.status === 404", self.text)
        self.assertIn("limpiarConversacionId();", self.text)
        self.assertIn("var idAlCargar = leerConversacionId();", self.text)


class ComoPluralI18nTest(unittest.TestCase):
    def test_es_and_en_como_carry_a_distinct_singular_and_plural_form(self):
        import json as _json
        base = Path(__file__).resolve().parent.parent / "body" / "i18n"
        es = _json.loads((base / "es.json").read_text(encoding="utf-8"))["asistente.como"]
        en = _json.loads((base / "en.json").read_text(encoding="utf-8"))["asistente.como"]
        for valor in (es, en):
            partes = valor.split("|")
            self.assertEqual(len(partes), 2)
            self.assertNotEqual(partes[0], partes[1])
            self.assertIn("{n}", partes[0])
            self.assertIn("{n}", partes[1])


class DemoProviderTest(unittest.TestCase):
    def setUp(self):
        self.conn, self.orig_db_path = _reset_db()
        self.addCleanup(self.conn.close)
        self.addCleanup(lambda: setattr(config, "DB_PATH", self.orig_db_path))
        self.gid = _seed(self.conn)
        self.addCleanup(_borrar_env(*_PROVIDER_ENV_VARS))
        for n in _PROVIDER_ENV_VARS:
            os.environ.pop(n, None)
        os.environ["BODY_AGENTE_PROVEEDOR"] = "demo"
        self.addCleanup(web.app.dependency_overrides.clear)
        web.app.dependency_overrides[identity.current_person_id] = lambda: 1
        self.client = TestClient(web.app, follow_redirects=False)

    def test_a_full_demo_exchange_streams_herramienta_then_texto_then_fin_in_order(self):
        r = self.client.post("/asistente/preguntar",
                             json={"pregunta": "¿cómo voy?", "conversacion_id": None})
        self.assertEqual(r.status_code, 200)
        herramienta_idx = r.text.index("event: herramienta")
        texto_idx = r.text.index("event: texto")
        fin_idx = r.text.index("event: fin")
        self.assertLess(herramienta_idx, texto_idx)
        self.assertLess(texto_idx, fin_idx)
        self.assertIn("leer_ajustes", r.text)


class ConversacionEndpointTest(unittest.TestCase):
    """GET /asistente/conversacion/{id} (fix d): the panel's own turns, never a raw tool result."""

    def setUp(self):
        self.conn, self.orig_db_path = _reset_db()
        self.addCleanup(self.conn.close)
        self.addCleanup(lambda: setattr(config, "DB_PATH", self.orig_db_path))
        self.gid = _seed(self.conn)
        self.addCleanup(_borrar_env(*_PROVIDER_ENV_VARS))
        for n in _PROVIDER_ENV_VARS:
            os.environ.pop(n, None)
        os.environ["BODY_AGENTE_PROVEEDOR"] = "demo"
        self.addCleanup(web.app.dependency_overrides.clear)
        web.app.dependency_overrides[identity.current_person_id] = lambda: 1
        self.client = TestClient(web.app, follow_redirects=False)

    def _preguntar_y_obtener_id(self, pregunta: str) -> int:
        r = self.client.post("/asistente/preguntar", json={"pregunta": pregunta, "conversacion_id": None})
        self.assertEqual(r.status_code, 200)
        m = re.search(r'"conversacion_id":\s*(\d+)', r.text)
        self.assertIsNotNone(m)
        return int(m.group(1))

    def test_returns_only_the_visible_turns_question_then_answer_with_a_step_count(self):
        cid = self._preguntar_y_obtener_id("¿cómo voy?")
        r = self.client.get(f"/asistente/conversacion/{cid}")
        self.assertEqual(r.status_code, 200)
        datos = r.json()
        self.assertIn("propuestas", datos)
        turnos = datos["turnos"]
        self.assertEqual(len(turnos), 2)
        self.assertEqual(turnos[0], {"rol": "persona", "texto": "¿cómo voy?", "pasos": 0})
        self.assertEqual(turnos[1]["rol"], "asistente")
        self.assertEqual(turnos[1]["pasos"], 1)
        self.assertIn("Primer punto de ejemplo", turnos[1]["texto"])
        for turno in turnos:
            self.assertNotIn("resultado", turno)
            self.assertNotIn("leer_ajustes", turno.get("texto", ""))

    def test_unknown_conversacion_id_is_404(self):
        r = self.client.get("/asistente/conversacion/999999")
        self.assertEqual(r.status_code, 404)

    def test_another_persons_conversacion_id_is_404(self):
        cid = self._preguntar_y_obtener_id("¿cómo voy?")
        self.conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'B')")
        self.conn.commit()
        web.app.dependency_overrides[identity.current_person_id] = lambda: 2
        r = self.client.get(f"/asistente/conversacion/{cid}")
        self.assertEqual(r.status_code, 404)


class CrearProductoTarjetaTest(unittest.TestCase):
    """BODY-ETIQUETA-FOTO-1 ruling 6: `_tarjeta_crear_producto` now shows every nutrient the
    proposal carries, in the catalogue's own fixed order -- a misread or an invented figure must
    be visible on the chat panel's own card too, not only on the picker's editable confirm card."""

    def setUp(self):
        self.conn, self.orig_db_path = _reset_db()
        self.addCleanup(self.conn.close)
        self.addCleanup(lambda: setattr(config, "DB_PATH", self.orig_db_path))
        self.cid = agente_conversacion.crear(self.conn, 1)
        self.defs = comun._defs(self.conn)

    def _registro(self, **params):
        out = herramientas.ejecutar(self.conn, 1, "crear_producto", params, "ninguno", self.cid)
        return out["_registro"]

    def test_no_nutrients_shows_only_name_and_brand_as_before(self):
        tarjeta = asistente._tarjeta_propuesta(T("es"), self.defs, self._registro(nombre="Galleta", marca="Demo"))
        self.assertIn("Galleta · Demo", tarjeta["despues"])
        self.assertNotIn("Calorías", tarjeta["despues"])

    def test_nutrients_now_show_in_catalogue_order_never_hidden(self):
        tarjeta = asistente._tarjeta_propuesta(T("es"), self.defs, self._registro(
            nombre="Galleta", tamano_unidad="g", nutrientes={"protein_g": 2, "kcal": 140}))
        despues = tarjeta["despues"]
        self.assertIn("Calorías", despues)
        self.assertIn("140", despues)
        self.assertIn("Proteína", despues)
        self.assertIn("2", despues)
        self.assertLess(despues.index("Calorías"), despues.index("Proteína"))

    def test_an_unread_field_the_model_left_out_never_appears_invented(self):
        tarjeta = asistente._tarjeta_propuesta(T("es"), self.defs, self._registro(
            nombre="Galleta", tamano_unidad="g", nutrientes={"kcal": 140}))
        self.assertNotIn("Proteína", tarjeta["despues"])


if __name__ == "__main__":
    unittest.main()
