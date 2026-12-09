"""BODY-MCP-LISTA-CAMBIADA-1: a stale client-side tool list (a connected MCP client's own cached
tools/list, after a deploy renamed a tool or an argument) must be told apart from the caller's own
mistake. The three schema-SHAPE errors -- unknown tool, missing required parameter, unrecognized
parameter -- now carry a stable `codigo`/`motivo` ("lista_cambiada") and an appended sentence naming
tools/list, through every door that reaches them (local stdio, the device-key HTTP door, REMOTE
mode's own stdio proxy). Every other validation error (a bad enum, a bad type, a bad date) is the
caller's own mistake and is asserted unchanged. Invented demo data only, no real health figures, no
network -- `pc_cliente.llamar` is always a fake in the REMOTE-mode tests below.
"""
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

from fastapi.testclient import TestClient

from body import config, cuenta, db, dispositivo, mcp, pc_cliente, web
from body.agente import herramientas


def _reset_db(tc: unittest.TestCase):
    orig = config.DB_PATH
    tc.addCleanup(lambda: setattr(config, "DB_PATH", orig))
    config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "mcp_lista_cambiada.db"
    conn = db.connect()
    tc.addCleanup(conn.close)
    db.init(conn)
    conn.commit()
    return conn


def _linea(obj: dict) -> str:
    return json.dumps(obj) + "\n"


def _respuestas(salida: io.StringIO) -> list[dict]:
    return [json.loads(l) for l in salida.getvalue().splitlines() if l.strip()]


# ---- the stdio door (LOCAL mode) ----------------------------------------------------------------

class _StdioTestCase(unittest.TestCase):
    def setUp(self):
        self.conn = _reset_db(self)
        self.person_id = db.local_person_id(self.conn)

    def _llamar(self, nombre: str, argumentos: dict) -> dict:
        entrada = io.StringIO(_linea({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                       "params": {"name": nombre, "arguments": argumentos}}))
        salida = io.StringIO()
        mcp.ejecutar(entrada, salida, self.conn, self.person_id)
        return _respuestas(salida)[0]["result"]


class StdioSchemaShapeTest(_StdioTestCase):
    """LOCAL mode's own `_con_copia_pc` prepends a "this PC's own copy" line ahead of EVERY
    tools/call result (BODY-MCP-COPIA-PC-1), so the error text itself is the content list's LAST
    item, never its first."""

    def test_unknown_tool_carries_the_code(self):
        r = self._llamar("esto_no_existe", {})
        self.assertTrue(r["isError"])
        self.assertIn("tools/list", r["content"][-1]["text"])
        self.assertEqual(r["_meta"]["motivo"], "lista_cambiada")

    def test_renamed_argument_is_a_missing_required_parameter(self):
        # "day" renamed to "dia": the required check fires first (the required key is simply
        # absent), the same first failing assertion a stale client's own renamed field produces.
        r = self._llamar("leer_dia", {"dia": "2026-01-01"})
        self.assertTrue(r["isError"])
        self.assertIn("falta el parámetro requerido", r["content"][-1]["text"])
        self.assertIn("tools/list", r["content"][-1]["text"])
        self.assertEqual(r["_meta"]["motivo"], "lista_cambiada")

    def test_extra_argument_is_unrecognized(self):
        r = self._llamar("leer_dia", {"day": "2026-01-01", "extra": 1})
        self.assertTrue(r["isError"])
        self.assertIn("no reconocido(s)", r["content"][-1]["text"])
        self.assertIn("tools/list", r["content"][-1]["text"])
        self.assertEqual(r["_meta"]["motivo"], "lista_cambiada")

    def test_bad_value_is_the_callers_own_mistake_unchanged(self):
        r = self._llamar("leer_dia", {"day": "no-es-una-fecha"})
        self.assertTrue(r["isError"])
        self.assertIn("fecha ISO", r["content"][-1]["text"])
        self.assertNotIn("tools/list", r["content"][-1]["text"])
        self.assertNotIn("_meta", r)

    def test_initialize_is_unchanged(self):
        entrada = io.StringIO(_linea({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}))
        salida = io.StringIO()
        mcp.ejecutar(entrada, salida, self.conn, self.person_id)
        r = _respuestas(salida)[0]["result"]
        self.assertEqual(r["capabilities"], {"tools": {}})


# ---- the device-key HTTP door (POST /api/asistente/mcp/llamar) ---------------------------------

class _HostedTestCase(unittest.TestCase):
    def setUp(self):
        self.conn = _reset_db(self)
        patcher_env = mock.patch.dict(os.environ, {cuenta.ISSUER_ENV: "https://fake-cuenta.test"})
        patcher_env.start()
        self.addCleanup(patcher_env.stop)
        self.client = TestClient(web.app, follow_redirects=False)
        self.key = dispositivo.crear(self.conn, 1, "PC de Carlos", {"asistente:mcp"})

    def _llamar(self, nombre: str, argumentos: dict) -> dict:
        r = self.client.post("/api/asistente/mcp/llamar", headers={"Authorization": f"Bearer {self.key}"},
                              json={"nombre": nombre, "argumentos": argumentos})
        self.assertEqual(r.status_code, 200)
        return r.json()


class HttpSchemaShapeTest(_HostedTestCase):
    def test_unknown_tool_carries_motivo(self):
        out = self._llamar("esto_no_existe", {})
        self.assertEqual(out["error"], "herramienta_rechazada")
        self.assertIn("tools/list", out["mensaje"])
        self.assertEqual(out["motivo"], "lista_cambiada")

    def test_renamed_argument_carries_motivo(self):
        out = self._llamar("leer_dia", {"dia": "2026-01-01"})
        self.assertEqual(out["error"], "herramienta_rechazada")
        self.assertIn("tools/list", out["mensaje"])
        self.assertEqual(out["motivo"], "lista_cambiada")

    def test_extra_argument_carries_motivo(self):
        out = self._llamar("leer_dia", {"day": "2026-01-01", "extra": 1})
        self.assertEqual(out["error"], "herramienta_rechazada")
        self.assertIn("tools/list", out["mensaje"])
        self.assertEqual(out["motivo"], "lista_cambiada")

    def test_bad_value_has_no_motivo(self):
        out = self._llamar("leer_dia", {"day": "no-es-una-fecha"})
        self.assertEqual(out["error"], "herramienta_rechazada")
        self.assertNotIn("tools/list", out["mensaje"])
        self.assertNotIn("motivo", out)


# ---- REMOTE mode's own stdio proxy (the Personal desk's MCP client) -----------------------------

class _RemoteModeTestCase(unittest.TestCase):
    def setUp(self):
        orig_home = config.BODY_HOME
        self.addCleanup(lambda: setattr(config, "BODY_HOME", orig_home))
        config.BODY_HOME = Path(tempfile.mkdtemp(dir=TMP))
        pc_cliente.escribir_enlace("https://fake.test", "bdy_test-key-0123456789")

    def _llamar(self, nombre: str, respuesta_llamar: dict) -> dict:
        def respuestas(method, ruta, *, body=None, headers=None):
            if method == "GET" and ruta == mcp.RUTA_HERRAMIENTAS:
                return 200, {"herramientas": [], "nivel": "completo", "idioma": "es"}
            return 200, respuesta_llamar

        entrada = io.StringIO(_linea({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                       "params": {"name": nombre, "arguments": {}}}))
        salida = io.StringIO()
        with mock.patch.object(pc_cliente, "llamar", side_effect=respuestas):
            mcp.ejecutar_remoto(entrada, salida)
        return _respuestas(salida)[0]["result"]

    def test_motivo_passes_through_the_proxy(self):
        mensaje = "herramienta desconocida: 'esto_no_existe'" + herramientas.AVISO_LISTA_CAMBIADA
        r = self._llamar("esto_no_existe", {"error": "herramienta_rechazada", "mensaje": mensaje,
                                             "motivo": "lista_cambiada"})
        self.assertTrue(r["isError"])
        self.assertIn("tools/list", r["content"][0]["text"])
        self.assertEqual(r["_meta"]["motivo"], "lista_cambiada")

    def test_no_motivo_means_no_meta(self):
        r = self._llamar("leer_ajustes", {"error": "herramienta_rechazada",
                                           "mensaje": "'nivel' debe ser uno de ('completo',)"})
        self.assertTrue(r["isError"])
        self.assertNotIn("_meta", r)


class ErrorRemotoARehusoTest(unittest.TestCase):
    def test_motivo_rides_along_as_codigo(self):
        sesion = mcp._SesionCliente()
        e = mcp._error_remoto_a_rehuso(sesion, "esto_no_existe",
                                        {"error": "herramienta_rechazada", "mensaje": "x",
                                         "motivo": "lista_cambiada"})
        self.assertEqual(e.codigo, "lista_cambiada")

    def test_no_motivo_means_codigo_none(self):
        sesion = mcp._SesionCliente()
        e = mcp._error_remoto_a_rehuso(sesion, "esto_no_existe",
                                        {"error": "herramienta_rechazada", "mensaje": "x"})
        self.assertIsNone(e.codigo)


if __name__ == "__main__":
    unittest.main()
