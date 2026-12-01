"""BODY-AGENTE-VOZ-1: POST /agente/transcripcion -- voice in, transcribed server-side by Gemini
(agent-capabilities-v1 amendment 8 floor item 6). A fake Gemini adapter stands in for the network
in every test here; none calls out."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

from fastapi.testclient import TestClient

from body import config, db, identity, web
from body.agente import cliente as agente_cliente
from body.agente import uso as agente_uso

_PROVIDER_ENV_VARS = ("BODY_AGENTE_PROVEEDOR", "BODY_AGENTE_MODELO", "BODY_AGENTE_ANTHROPIC_API_KEY",
                      "BODY_AGENTE_OPENAI_API_KEY", "BODY_AGENTE_GEMINI_API_KEY",
                      "BODY_AGENTE_TOPE_DIARIO_MICRO_USD", "BODY_AGENTE_CONTEO_DIARIO")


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
    config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "voz.db"
    conn = db.connect()
    db.init(conn)
    return conn, orig


class _FakeGemini:
    def __init__(self, texto="Hola, ¿cómo estás?", error=None):
        self.texto = texto
        self.error = error
        self.llamadas = []

    def transcribir(self, audio, tipo_contenido, idioma):
        self.llamadas.append((audio, tipo_contenido, idioma))
        if self.error is not None:
            raise self.error
        return self.texto


class _AgenteVozTestCase(unittest.TestCase):
    def setUp(self):
        self.conn, self.orig_db_path = _reset_db()
        self.addCleanup(self.conn.close)
        self.addCleanup(lambda: setattr(config, "DB_PATH", self.orig_db_path))
        self.addCleanup(_borrar_env(*_PROVIDER_ENV_VARS))
        for n in _PROVIDER_ENV_VARS:
            os.environ.pop(n, None)
        os.environ["BODY_AGENTE_GEMINI_API_KEY"] = "key-fake"
        self.addCleanup(web.app.dependency_overrides.clear)
        web.app.dependency_overrides[identity.current_person_id] = lambda: 1
        self.client = TestClient(web.app, follow_redirects=False)

    def _usos(self):
        return self.conn.execute(
            "SELECT proveedor, modelo, superficie, es_pregunta, motivo_fin, codigo_error FROM uso_agente"
        ).fetchall()

    def _post(self, body: bytes = b"\x00\x01\x02", content_type: str = "audio/webm"):
        return self.client.post("/agente/transcripcion", content=body,
                                headers={"Content-Type": content_type})


class HappyPathTest(_AgenteVozTestCase):
    def test_transcribes_and_registers_one_usage_row(self):
        fake = _FakeGemini(texto="Hola mundo")
        with patch("body.rutas.asistente.agente_cliente.gemini_transcripcion_configurado", return_value=fake):
            r = self._post()
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json(), {"texto": "Hola mundo"})
        filas = self._usos()
        self.assertEqual(len(filas), 1)
        self.assertEqual(filas[0]["proveedor"], "gemini")
        self.assertEqual(filas[0]["modelo"], agente_cliente.MODELO_TRANSCRIPCION)
        self.assertEqual(filas[0]["superficie"], "asistente_voz")
        self.assertEqual(filas[0]["es_pregunta"], 0)
        self.assertEqual(filas[0]["motivo_fin"], "texto")
        self.assertIsNone(filas[0]["codigo_error"])

    def test_content_type_parameters_are_accepted(self):
        fake = _FakeGemini()
        with patch("body.rutas.asistente.agente_cliente.gemini_transcripcion_configurado", return_value=fake):
            r = self._post(content_type="audio/webm;codecs=opus")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(fake.llamadas[0][1], "audio/webm")

    def test_person_language_drives_the_idioma_argument(self):
        self.conn.execute("UPDATE person SET language = 'en' WHERE id = 1")
        self.conn.commit()
        fake = _FakeGemini()
        with patch("body.rutas.asistente.agente_cliente.gemini_transcripcion_configurado", return_value=fake):
            self._post()
        self.assertEqual(fake.llamadas[0][2], "en")

    def test_spanish_default_language_drives_the_idioma_argument(self):
        fake = _FakeGemini()
        with patch("body.rutas.asistente.agente_cliente.gemini_transcripcion_configurado", return_value=fake):
            self._post()
        self.assertEqual(fake.llamadas[0][2], "es")


class RefusalsTest(_AgenteVozTestCase):
    def test_wrong_content_type_is_415_with_no_usage_row(self):
        r = self._post(content_type="text/plain")
        self.assertEqual(r.status_code, 415)
        self.assertEqual(r.json(), {"error": "tipo_no_admitido"})
        self.assertEqual(self._usos(), [])

    def test_oversized_audio_read_from_the_stream_is_413_with_no_usage_row(self):
        cuerpo = b"\x00" * (2 * 1024 * 1024 + 1)
        r = self._post(body=cuerpo)
        self.assertEqual(r.status_code, 413)
        self.assertEqual(r.json(), {"error": "audio_demasiado_largo"})
        self.assertEqual(self._usos(), [])

    def test_oversized_content_length_header_is_413_before_the_body_is_read(self):
        r = self.client.post("/agente/transcripcion", content=b"\x00",
                             headers={"Content-Type": "audio/webm",
                                      "Content-Length": str(2 * 1024 * 1024 + 1)})
        self.assertEqual(r.status_code, 413)
        self.assertEqual(r.json(), {"error": "audio_demasiado_largo"})

    def test_no_gemini_configured_is_503_sin_proveedor_with_no_usage_row(self):
        os.environ.pop("BODY_AGENTE_GEMINI_API_KEY", None)
        r = self._post()
        self.assertEqual(r.status_code, 503)
        self.assertEqual(r.json(), {"error": "sin_proveedor"})
        self.assertEqual(self._usos(), [])

    def test_daily_ceiling_is_503_tope_diario_with_no_usage_row(self):
        # Both ceilings set to 0: whichever path verificar_tope takes (spend, when the model's
        # price is already seeded in-process, or the count breaker otherwise) refuses at once --
        # independent of `_asegurar_precios_sembrados`'s own once-per-process seeding flag.
        os.environ["BODY_AGENTE_TOPE_DIARIO_MICRO_USD"] = "0"
        os.environ["BODY_AGENTE_CONTEO_DIARIO"] = "0"
        fake = _FakeGemini()
        with patch("body.rutas.asistente.agente_cliente.gemini_transcripcion_configurado", return_value=fake):
            r = self._post()
        self.assertEqual(r.status_code, 503)
        self.assertEqual(r.json(), {"error": "tope_diario"})
        self.assertEqual(self._usos(), [])
        self.assertEqual(fake.llamadas, [])  # never reached the provider

    def test_provider_failure_is_502_with_a_usage_row(self):
        fake = _FakeGemini(error=agente_cliente.ProveedorError("http_500"))
        with patch("body.rutas.asistente.agente_cliente.gemini_transcripcion_configurado", return_value=fake):
            r = self._post()
        self.assertEqual(r.status_code, 502)
        self.assertEqual(r.json(), {"error": "proveedor_no_disponible"})
        filas = self._usos()
        self.assertEqual(len(filas), 1)
        self.assertEqual(filas[0]["codigo_error"], "proveedor")
        self.assertEqual(filas[0]["superficie"], "asistente_voz")

    def test_empty_transcript_is_422_with_a_usage_row(self):
        fake = _FakeGemini(texto="   ")
        with patch("body.rutas.asistente.agente_cliente.gemini_transcripcion_configurado", return_value=fake):
            r = self._post()
        self.assertEqual(r.status_code, 422)
        self.assertEqual(r.json(), {"error": "sin_texto"})
        filas = self._usos()
        self.assertEqual(len(filas), 1)
        self.assertEqual(filas[0]["motivo_fin"], "sin_texto")
        self.assertEqual(filas[0]["superficie"], "asistente_voz")


class DemoProviderRouteTest(_AgenteVozTestCase):
    def setUp(self):
        super().setUp()
        os.environ.pop("BODY_AGENTE_GEMINI_API_KEY", None)
        os.environ["BODY_AGENTE_PROVEEDOR"] = "demo"

    def test_demo_answers_offline_in_spanish(self):
        r = self._post()
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json(), {"texto": agente_cliente._DEMO_TRANSCRIPCION["es"]})
        filas = self._usos()
        self.assertEqual(len(filas), 1)
        self.assertEqual(filas[0]["proveedor"], "demo")

    def test_demo_answers_offline_in_english(self):
        self.conn.execute("UPDATE person SET language = 'en' WHERE id = 1")
        self.conn.commit()
        r = self._post()
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json(), {"texto": agente_cliente._DEMO_TRANSCRIPCION["en"]})


class NeverLoggedOrStoredTest(_AgenteVozTestCase):
    def test_audio_bytes_never_reach_the_usage_row(self):
        audio = b"\x01\x02\x03\x04"
        fake = _FakeGemini(texto="hola")
        with patch("body.rutas.asistente.agente_cliente.gemini_transcripcion_configurado", return_value=fake):
            self._post(body=audio)
        for fila in self.conn.execute("SELECT * FROM uso_agente").fetchall():
            for valor in tuple(fila):
                self.assertNotIn(audio, str(valor).encode("latin-1", "ignore"))

    def test_no_temp_file_is_created_by_the_route(self):
        before = set(Path(tempfile.gettempdir()).glob("*"))
        fake = _FakeGemini(texto="hola")
        with patch("body.rutas.asistente.agente_cliente.gemini_transcripcion_configurado", return_value=fake):
            self._post()
        after = set(Path(tempfile.gettempdir()).glob("*"))
        self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main()
