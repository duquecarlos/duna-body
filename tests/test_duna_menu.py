"""tests/test_duna_menu.py: BODY-UNA-DUNA-MENU-1 -- the shared "Duna ▾" product switcher, one tap
from any Body page to every other Duna product he has (ORCH-CARLOS-DELEGATES-TIER-1-1).

Cuenta's product directory is faked throughout via `body.duna_menu._get_json` (never
`body.cuenta._get_json`, a separate seam -- ruling 2); a full hosted sign-in round trip reuses
tests/test_cuenta_rp.py's FakeIssuer/CuentaRpTestCase the same way tests/test_hogar_cuenta_1.py
does. Names and products below are invented, never a real Duna product's real data.
"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

from fastapi.testclient import TestClient

from body import config, db, demo, duna_menu, privacidad, web
from tests._rutas import contar_sql
from tests.test_cuenta_rp import SUB, CuentaRpTestCase, ISSUER

ISSUER_T = ISSUER  # "https://fake-cuenta.test" -- the same fake issuer test_cuenta_rp.py uses


def _consentir(sub: str) -> None:
    conn = db.connect()
    try:
        person_id = conn.execute("SELECT id FROM person WHERE cuenta_sub = ?", (sub,)).fetchone()["id"]
        privacidad.record_consent(conn, person_id)
    finally:
        conn.close()


def _entre(texto: str, inicio: str, fin: str) -> str:
    i = texto.index(inicio)
    j = texto.index(fin, i)
    return texto[i:j]


class ListaProductosTest(unittest.TestCase):
    """ruling 2: obtener_lista_productos -- the directory read, its 60s cache and failure rule."""

    def setUp(self):
        duna_menu._reset_cache_for_tests()
        self.addCleanup(duna_menu._reset_cache_for_tests)

    def test_sorted_by_orden(self):
        items = [{"client_id": "finanzas", "nombre": "Finanzas", "orden": 2},
                 {"client_id": "lotes", "nombre": "Lotes", "orden": 1}]
        with mock.patch.object(duna_menu, "_get_json", return_value={"productos": items}):
            lista = duna_menu.obtener_lista_productos(ISSUER_T, ahora=0.0)
        self.assertEqual([i["client_id"] for i in lista], ["lotes", "finanzas"])

    def test_malformed_entries_are_dropped(self):
        items = [
            {"client_id": "lotes", "nombre": "Lotes", "orden": 1},
            {"client_id": "", "nombre": "Bad client_id", "orden": 2},
            {"client_id": "sin_orden", "nombre": "Sin orden"},
            {"nombre": "Sin client_id", "orden": 3},
            {"client_id": "sin_nombre", "nombre": "", "orden": 4},
            {"client_id": "nombre_no_str", "nombre": 5, "orden": 5},
            "not-a-dict",
            {"client_id": "orden_bool", "nombre": "Bool", "orden": True},
        ]
        with mock.patch.object(duna_menu, "_get_json", return_value={"productos": items}):
            lista = duna_menu.obtener_lista_productos(ISSUER_T, ahora=0.0)
        self.assertEqual([i["client_id"] for i in lista], ["lotes"])

    def test_one_read_within_60_seconds(self):
        with mock.patch.object(duna_menu, "_get_json", return_value={"productos": []}) as m:
            duna_menu.obtener_lista_productos(ISSUER_T, ahora=0.0)
            duna_menu.obtener_lista_productos(ISSUER_T, ahora=59.9)
        m.assert_called_once()

    def test_reads_again_once_60_seconds_have_passed(self):
        with mock.patch.object(duna_menu, "_get_json", return_value={"productos": []}) as m:
            duna_menu.obtener_lista_productos(ISSUER_T, ahora=0.0)
            duna_menu.obtener_lista_productos(ISSUER_T, ahora=60.0)
        self.assertEqual(m.call_count, 2)

    def test_a_failure_keeps_the_last_good_list(self):
        good = [{"client_id": "lotes", "nombre": "Lotes", "orden": 1}]
        with mock.patch.object(duna_menu, "_get_json", return_value={"productos": good}):
            duna_menu.obtener_lista_productos(ISSUER_T, ahora=0.0)
        with mock.patch.object(duna_menu, "_get_json", side_effect=RuntimeError("boom")):
            lista = duna_menu.obtener_lista_productos(ISSUER_T, ahora=60.0)
        self.assertEqual([i["client_id"] for i in lista], ["lotes"])

    def test_a_failure_is_not_retried_within_60_seconds(self):
        with mock.patch.object(duna_menu, "_get_json", side_effect=RuntimeError("boom")) as m:
            duna_menu.obtener_lista_productos(ISSUER_T, ahora=0.0)
            duna_menu.obtener_lista_productos(ISSUER_T, ahora=10.0)
        m.assert_called_once()
        self.assertIsNone(duna_menu.obtener_lista_productos(ISSUER_T, ahora=10.0))

    def test_never_had_a_good_list_reads_as_none_not_an_exception(self):
        with mock.patch.object(duna_menu, "_get_json", return_value=["not", "a", "dict"]):
            lista = duna_menu.obtener_lista_productos(ISSUER_T, ahora=0.0)
        self.assertIsNone(lista)

    def test_non_200_or_bad_json_never_raises(self):
        with mock.patch.object(duna_menu, "_get_json", side_effect=ValueError("bad json")):
            lista = duna_menu.obtener_lista_productos(ISSUER_T, ahora=0.0)
        self.assertIsNone(lista)

    def test_one_request_waits_not_all_of_them(self):
        """fix (c): fetched_at is set BEFORE the read, so a request that arrives while this one is
        still fetching answers at once, with the last good list, instead of waiting on it too."""
        good = [{"client_id": "lotes", "nombre": "Lotes", "orden": 1}]
        with mock.patch.object(duna_menu, "_get_json", return_value={"productos": good}):
            duna_menu.obtener_lista_productos(ISSUER_T, ahora=0.0)

        calls = []

        def _reentrante(url):
            calls.append(url)
            inner = duna_menu.obtener_lista_productos(ISSUER_T, ahora=60.0)
            self.assertEqual([i["client_id"] for i in inner], ["lotes"])
            return {"productos": [{"client_id": "finanzas", "nombre": "Finanzas", "orden": 1}]}

        with mock.patch.object(duna_menu, "_get_json", side_effect=_reentrante) as m:
            lista = duna_menu.obtener_lista_productos(ISSUER_T, ahora=60.0)
        m.assert_called_once()
        self.assertEqual([i["client_id"] for i in lista], ["finanzas"])


class ConstruirFilasTest(unittest.TestCase):
    """ruling 3: construir_filas is a pure (claim, list, current, issuer) -> rows function."""

    LISTA = [
        {"client_id": "lotes", "nombre": "Lotes Demo", "orden": 2,
         "url_inicio": f"{ISSUER_T}/ir/lotes"},
        {"client_id": "finanzas", "nombre": "Finanzas Demo", "orden": 1},
        {"client_id": "body", "nombre": "Body (catalog name, ignored)", "orden": 3},
    ]

    def test_claim_products_in_the_list_sorted_by_orden_named_by_nombre(self):
        filas = duna_menu.construir_filas(["lotes", "finanzas"], self.LISTA, "body", ISSUER_T)
        otros = [f for f in filas if f["client_id"] != "body"]
        self.assertEqual([(f["client_id"], f["nombre"]) for f in otros],
                          [("finanzas", "Finanzas Demo"), ("lotes", "Lotes Demo")])

    def test_url_inicio_kept_when_it_already_points_at_the_issuers_ir_prefix(self):
        filas = duna_menu.construir_filas(["lotes"], self.LISTA, "body", ISSUER_T)
        fila = next(f for f in filas if f["client_id"] == "lotes")
        self.assertEqual(fila["href"], f"{ISSUER_T}/ir/lotes")

    def test_url_inicio_on_another_host_is_replaced(self):
        lista = [{"client_id": "lotes", "nombre": "Lotes", "orden": 1, "url_inicio": "https://evil.example/x"}]
        filas = duna_menu.construir_filas(["lotes"], lista, "body", ISSUER_T)
        fila = next(f for f in filas if f["client_id"] == "lotes")
        self.assertEqual(fila["href"], f"{ISSUER_T}/ir/lotes")

    def test_no_url_inicio_is_rebuilt_from_the_client_id_percent_encoded(self):
        lista = [{"client_id": "a b", "nombre": "A B", "orden": 1}]
        filas = duna_menu.construir_filas(["a b"], lista, "body", ISSUER_T)
        fila = next(f for f in filas if f["client_id"] == "a b")
        self.assertEqual(fila["href"], f"{ISSUER_T}/ir/a%20b")

    def test_claim_entries_not_in_the_list_are_dropped(self):
        filas = duna_menu.construir_filas(["lotes", "unknown"], self.LISTA, "body", ISSUER_T)
        self.assertNotIn("unknown", [f["client_id"] for f in filas])

    def test_no_list_at_all_is_the_claim_alone_in_its_own_order_capitalised(self):
        filas = duna_menu.construir_filas(["lotes", "finanzas"], None, "body", ISSUER_T)
        self.assertEqual([f["client_id"] for f in filas], ["body", "lotes", "finanzas"])
        self.assertEqual([f["nombre"] for f in filas], ["Body", "Lotes", "Finanzas"])
        self.assertEqual([f["href"] for f in filas],
                          ["/", f"{ISSUER_T}/ir/lotes", f"{ISSUER_T}/ir/finanzas"])

    def test_body_forced_when_the_claim_is_none(self):
        filas = duna_menu.construir_filas(None, self.LISTA, "body", ISSUER_T)
        self.assertEqual([(f["client_id"], f["nombre"], f["href"]) for f in filas], [("body", "Body", "/")])

    def test_body_forced_when_the_claim_is_empty(self):
        filas = duna_menu.construir_filas([], self.LISTA, "body", ISSUER_T)
        self.assertEqual([f["client_id"] for f in filas], ["body"])

    def test_body_forced_when_the_list_lacks_it_too(self):
        lista = [{"client_id": "lotes", "nombre": "Lotes", "orden": 1}]
        filas = duna_menu.construir_filas(["lotes"], lista, "body", ISSUER_T)
        self.assertEqual([f["client_id"] for f in filas], ["body", "lotes"])
        self.assertEqual((filas[0]["nombre"], filas[0]["href"]), ("Body", "/"))

    def test_body_present_in_claim_and_list_is_still_renamed_and_relinked_in_place(self):
        filas = duna_menu.construir_filas(["body", "finanzas"], self.LISTA, "body", ISSUER_T)
        self.assertEqual([f["client_id"] for f in filas], ["finanzas", "body"])
        body_fila = filas[1]
        self.assertEqual((body_fila["nombre"], body_fila["href"]), ("Body", "/"))

    def test_body_never_duplicated(self):
        filas = duna_menu.construir_filas(["body"], None, "body", ISSUER_T)
        self.assertEqual([f["client_id"] for f in filas], ["body"])

    def test_current_flag_set_only_on_the_matching_row(self):
        filas = duna_menu.construir_filas(["lotes", "finanzas"], self.LISTA, "body", ISSUER_T)
        self.assertEqual({f["client_id"] for f in filas if f["actual"]}, {"body"})

    def test_never_returns_an_empty_list(self):
        self.assertTrue(duna_menu.construir_filas([], [], "body", ISSUER_T))
        self.assertTrue(duna_menu.construir_filas(None, None, "body", ISSUER_T))

    def test_a_malformed_claim_entry_is_ignored(self):
        filas = duna_menu.construir_filas(["lotes", 5, None, ""], self.LISTA, "body", ISSUER_T)
        self.assertEqual({f["client_id"] for f in filas}, {"body", "lotes"})


class _MenuHostedTestCase(CuentaRpTestCase):
    LISTA = {"productos": [
        {"client_id": "lotes", "nombre": "Lotes Demo", "orden": 1, "url_inicio": f"{ISSUER_T}/ir/lotes"},
        {"client_id": "finanzas", "nombre": "Finanzas Demo", "orden": 2},
    ]}

    def setUp(self):
        super().setUp()
        duna_menu._reset_cache_for_tests()
        self.addCleanup(duna_menu._reset_cache_for_tests)
        patcher = mock.patch.object(duna_menu, "_get_json", return_value=self.LISTA)
        patcher.start()
        self.addCleanup(patcher.stop)


class MenuHostedPageTest(_MenuHostedTestCase):
    """ruling 7: 'The page, hosted: both menus, ids unique on the page, one aria-current, closed
    by default, es and en.'"""

    def test_both_menus_present_with_unique_ids_closed_by_default(self):
        r = self._sign_in(duna_productos=("body", "lotes", "finanzas"))
        self.assertEqual(r.status_code, 303)
        _consentir(SUB)
        text = self.client.get("/").text
        for ident in ("duna-menu-rail", "duna-menu-movil",
                      "duna-menu-rail-btn", "duna-menu-movil-btn",
                      "duna-menu-rail-panel", "duna-menu-movil-panel"):
            self.assertEqual(text.count(f'id="{ident}"'), 1, ident)
        self.assertIn('<div id="duna-menu-rail-panel" class="duna-menu-panel" hidden>', text)
        self.assertIn('<div id="duna-menu-movil-panel" class="duna-menu-panel" hidden>', text)
        self.assertIn('aria-expanded="false"', text)

    def test_one_aria_current_inside_each_menus_own_rows(self):
        self._sign_in(duna_productos=("body", "lotes", "finanzas"))
        _consentir(SUB)
        text = self.client.get("/").text
        rail_rows = _entre(text, 'id="duna-menu-rail-panel"', 'class="duna-menu-sep"')
        movil_rows = _entre(text, 'id="duna-menu-movil-panel"', 'class="duna-menu-sep"')
        self.assertEqual(rail_rows.count('aria-current="page"'), 1)
        self.assertEqual(movil_rows.count('aria-current="page"'), 1)
        self.assertIn("Body · estás aquí", rail_rows)
        self.assertIn("Body · estás aquí", movil_rows)

    def test_both_names_and_links_from_the_directory_appear(self):
        self._sign_in(duna_productos=("body", "lotes", "finanzas"))
        _consentir(SUB)
        text = self.client.get("/").text
        self.assertIn("Lotes Demo", text)
        self.assertIn("Finanzas Demo", text)
        self.assertIn(f'href="{ISSUER_T}/ir/lotes"', text)
        self.assertIn(f'href="{ISSUER_T}/ir/finanzas"', text)
        self.assertIn(f'href="{ISSUER_T}/"', text)  # "Tu cuenta Duna"

    def test_es_label_by_default(self):
        self._sign_in(duna_productos=("body",))
        _consentir(SUB)
        text = self.client.get("/").text
        self.assertIn("Cambiar de app Duna", text)
        self.assertIn("Tu cuenta Duna", text)

    def test_en_label_when_the_persons_language_is_english(self):
        self._sign_in(duna_productos=("body",), headers={"accept-language": "en"})
        _consentir(SUB)
        text = self.client.get("/").text
        self.assertIn("Switch Duna app", text)
        self.assertIn("Your Duna account", text)
        self.assertIn("you are here", text)

    def test_a_malicious_name_is_html_escaped_on_the_page(self):
        self.LISTA = {"productos": [{"client_id": "lotes", "nombre": "<script>x</script>", "orden": 1}]}
        with mock.patch.object(duna_menu, "_get_json", return_value=self.LISTA):
            self._sign_in(duna_productos=("body", "lotes"))
            _consentir(SUB)
            text = self.client.get("/").text
        self.assertNotIn("<script>x</script>", text)
        self.assertIn("&lt;script&gt;x&lt;/script&gt;", text)

    def test_second_person_sees_their_own_products_only(self):
        self._sign_in(sub="sub-menu-a", duna_productos=("body", "lotes"))
        _consentir("sub-menu-a")
        text_a = self.client.get("/").text
        self.assertIn("Lotes Demo", text_a)
        self.assertNotIn("Finanzas Demo", text_a)

        self._sign_in(sub="sub-menu-b", duna_productos=("body", "finanzas"))
        _consentir("sub-menu-b")
        text_b = self.client.get("/").text
        self.assertIn("Finanzas Demo", text_b)
        self.assertNotIn("Lotes Demo", text_b)


class MenuNotApplicableTest(unittest.TestCase):
    """ruling 4/7: not hosted, demo, and a hosted page with no person yet -- no trace of the menu,
    the two static files (duna-menu.css, duna-menu.js) included."""

    def _assert_no_trace(self, text: str):
        self.assertNotIn("duna-menu", text)
        self.assertNotIn("Duna</span>", text)

    def test_local_mode_has_no_trace(self):
        orig = config.DB_PATH
        self.addCleanup(lambda: setattr(config, "DB_PATH", orig))
        config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "local.db"
        conn = db.connect()
        self.addCleanup(conn.close)
        db.init(conn)
        client = TestClient(web.app, follow_redirects=False)
        self._assert_no_trace(client.get("/").text)

    def test_demo_mode_has_no_trace(self):
        orig = config.DB_PATH
        self.addCleanup(lambda: setattr(config, "DB_PATH", orig))
        home = Path(tempfile.mkdtemp(dir=TMP))
        config.DB_PATH = home / "demo.db"
        (home / demo.MARKER_NAME).touch()
        conn = db.connect()
        self.addCleanup(conn.close)
        db.init(conn)
        client = TestClient(web.app, follow_redirects=False)
        self._assert_no_trace(client.get("/").text)

    def test_hosted_page_with_no_person_yet_has_no_trace(self):
        """BODY-CUENTA-RP-1's own sin_acceso page: hosted() is True, status 200, but no person was
        ever resolved -- rendered through entrada_duna.html, never base.html. Run via
        unittest.TestCase.run() (not a direct setUp/tearDown call) so CuentaRpTestCase's own
        addCleanup patches (cuenta._get_json, the env override) are unwound properly, instead of
        leaking into whichever test runs next in this process."""
        outer = self

        class _NoAccess(CuentaRpTestCase):
            def runTest(self):
                r = self._sign_in(duna_productos=("lotes",))  # "body" missing -> sin_acceso
                outer.assertEqual(r.status_code, 200)
                outer._assert_no_trace(r.text)

        result = unittest.TestResult()
        _NoAccess().run(result)
        self.assertTrue(result.wasSuccessful(), (result.errors, result.failures))


class StatementCountUnchangedTest(_MenuHostedTestCase):
    """ruling 7: 'The page's statement count is unchanged' -- whether or not this person's own
    duna_productos column carries a value, rendering "/" runs the same number of SQL statements."""

    def test_statement_count_same_with_and_without_duna_productos(self):
        self._sign_in(duna_productos=("body",))
        _consentir(SUB)
        with contar_sql() as stats_with:
            self.client.get("/")

        conn = db.connect()
        conn.execute("UPDATE person SET duna_productos = NULL")
        conn.commit()
        conn.close()
        duna_menu._reset_cache_for_tests()
        with contar_sql() as stats_without:
            self.client.get("/")

        self.assertEqual(stats_with["statements"], stats_without["statements"])


class DunaMenuJsOutsideTapFocusTest(unittest.TestCase):
    """fix (b): a tap outside closes the menu and returns focus to the button ONLY when the tap
    did not give focus to something else (the active element is the body, null, or still inside
    the menu). Escape always returns it (unchanged, asserted below too)."""

    @classmethod
    def setUpClass(cls):
        js = Path(__file__).resolve().parent.parent / "body" / "static" / "duna-menu.js"
        cls.text = js.read_text(encoding="utf-8")

    def test_outside_click_checks_the_active_element_before_returning_focus(self):
        self.assertIn("var activo = document.activeElement;", self.text)
        self.assertIn(
            "var foco = !activo || activo === document.body || menu.contains(activo);", self.text
        )
        self.assertIn("cerrar(foco);", self.text)

    def test_escape_always_returns_focus(self):
        self.assertIn('e.key === "Escape" && abierto()) cerrar(true);', self.text)


if __name__ == "__main__":
    unittest.main()
