"""BODY-AGENTE-ADJUNTOS-1: images attached in the assistant chat (agent-capabilities-v1 amendment 8
floor item 7) -- up to 3 per question, stored as ordinary "imagen" blocks beside the question's own
text inside the SAME `mensaje_agente` row the conversation already uses, resent by `historial()` on
a later turn, and reopened only through the ownership-checked `/asistente/adjunto/{mensaje_id}/{n}`.
Every image here is invented, tiny, fake bytes -- never a real photo."""
import base64
import json
import os
import tempfile
import unittest
from pathlib import Path

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

from fastapi import HTTPException
from fastapi.testclient import TestClient

from body import config, db, identity, web
from body.agente import conversacion as agente_conversacion
from body.i18n import T
from body.rutas import asistente

# A tiny invented 1x1 PNG -- real PNG bytes (so a future stricter server-side check would still
# accept it), never a real photo.
_TINY_PNG_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUAIacCr8kAAAAASUVORK5CYII="
)
_TINY_PNG_BYTES = base64.b64decode(_TINY_PNG_B64)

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


def _imagen(media_type: str = "image/png", datos_b64: str = _TINY_PNG_B64) -> dict:
    return {"media_type": media_type, "datos_b64": datos_b64}


class ValidarImagenesUnitTest(unittest.TestCase):
    """`_validar_imagenes` itself, with no HTTP round trip -- the exact status each malformed or
    over-cap shape raises (ruling 1)."""

    def test_none_is_no_images_at_all(self):
        self.assertEqual(asistente._validar_imagenes(None), [])

    def test_a_valid_image_becomes_one_imagen_block(self):
        bloques = asistente._validar_imagenes([_imagen()])
        self.assertEqual(bloques, [{"tipo": "imagen", "media_type": "image/png", "datos_b64": _TINY_PNG_B64}])

    def test_three_images_is_the_cap_not_a_refusal(self):
        bloques = asistente._validar_imagenes([_imagen(), _imagen(), _imagen()])
        self.assertEqual(len(bloques), 3)

    def test_four_images_is_422(self):
        with self.assertRaises(HTTPException) as cm:
            asistente._validar_imagenes([_imagen(), _imagen(), _imagen(), _imagen()])
        self.assertEqual(cm.exception.status_code, 422)

    def test_not_a_list_is_400(self):
        with self.assertRaises(HTTPException) as cm:
            asistente._validar_imagenes({"media_type": "image/png", "datos_b64": _TINY_PNG_B64})
        self.assertEqual(cm.exception.status_code, 400)

    def test_a_malformed_item_is_400(self):
        with self.assertRaises(HTTPException) as cm:
            asistente._validar_imagenes([{"media_type": "image/png"}])
        self.assertEqual(cm.exception.status_code, 400)

    def test_bad_base64_is_400(self):
        with self.assertRaises(HTTPException) as cm:
            asistente._validar_imagenes([_imagen(datos_b64="no-es-base64!!")])
        self.assertEqual(cm.exception.status_code, 400)

    def test_an_unsupported_media_type_is_415(self):
        with self.assertRaises(HTTPException) as cm:
            asistente._validar_imagenes([_imagen(media_type="application/pdf")])
        self.assertEqual(cm.exception.status_code, 415)

    def test_oversize_after_decoding_is_413(self):
        enorme = base64.b64encode(b"x" * (asistente.MAX_IMAGEN_BYTES + 1)).decode()
        with self.assertRaises(HTTPException) as cm:
            asistente._validar_imagenes([_imagen(datos_b64=enorme)])
        self.assertEqual(cm.exception.status_code, 413)


class _ClientTestCase(unittest.TestCase):
    """Shared demo-provider fixture: the same shape test_asistente_panel.py's own DemoProviderTest
    uses, person 1 signed in, no real provider key anywhere."""

    def setUp(self):
        orig_db_path = config.DB_PATH
        self.addCleanup(lambda: setattr(config, "DB_PATH", orig_db_path))
        config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "adjuntos.db"
        self.conn = db.connect()
        self.addCleanup(self.conn.close)
        db.init(self.conn)
        self.addCleanup(_borrar_env(*_PROVIDER_ENV_VARS))
        for n in _PROVIDER_ENV_VARS:
            os.environ.pop(n, None)
        os.environ["BODY_AGENTE_PROVEEDOR"] = "demo"
        self.addCleanup(web.app.dependency_overrides.clear)
        web.app.dependency_overrides[identity.current_person_id] = lambda: 1
        self.client = TestClient(web.app, follow_redirects=False)

    def _preguntar(self, pregunta: str, imagenes=None, conversacion_id=None):
        cuerpo = {"pregunta": pregunta, "conversacion_id": conversacion_id}
        if imagenes is not None:
            cuerpo["imagenes"] = imagenes
        return self.client.post("/asistente/preguntar", json=cuerpo)


class FloorRelaxationTest(_ClientTestCase):
    """Ruling 1: the 1-char floor relaxes only while at least one image is attached."""

    def test_empty_question_with_an_image_is_accepted(self):
        r = self._preguntar("", imagenes=[_imagen()])
        self.assertEqual(r.status_code, 200)

    def test_empty_question_with_no_image_is_still_400(self):
        r = self._preguntar("", imagenes=None)
        self.assertEqual(r.status_code, 400)

    def test_four_images_is_422_over_http_too(self):
        r = self._preguntar("hola", imagenes=[_imagen(), _imagen(), _imagen(), _imagen()])
        self.assertEqual(r.status_code, 422)

    def test_an_unsupported_media_type_is_415_over_http_too(self):
        r = self._preguntar("hola", imagenes=[_imagen(media_type="image/gif")])
        self.assertEqual(r.status_code, 415)

    def test_an_oversize_image_is_413_over_http_too(self):
        enorme = base64.b64encode(b"x" * (asistente.MAX_IMAGEN_BYTES + 1)).decode()
        r = self._preguntar("hola", imagenes=[_imagen(datos_b64=enorme)])
        self.assertEqual(r.status_code, 413)


class AlmacenadoYReenviadoTest(_ClientTestCase):
    """Ruling 2: stored as an "imagen" block beside the text, inside the message row -- and
    `historial()` resends it on a later turn in the SAME conversation."""

    def test_the_stored_row_carries_an_imagen_block_beside_the_text(self):
        r = self._preguntar("¿qué es esto?", imagenes=[_imagen()])
        self.assertEqual(r.status_code, 200)
        # The person's own question is always the FIRST "usuario" row -- a tool-call result the
        # bucle stores afterward (role "usuario" too, conversacion.py's own convention) has a
        # higher id, never a lower one.
        fila = self.conn.execute(
            "SELECT contenido_json FROM mensaje_agente WHERE rol = 'usuario' ORDER BY id ASC LIMIT 1"
        ).fetchone()
        bloques = json.loads(fila["contenido_json"])
        tipos = [b["tipo"] for b in bloques]
        self.assertEqual(tipos, ["texto", "imagen"])
        self.assertEqual(bloques[1]["datos_b64"], _TINY_PNG_B64)

    def test_a_later_turn_in_the_same_conversation_still_carries_the_earlier_image(self):
        r1 = self._preguntar("¿qué es esto?", imagenes=[_imagen()])
        import re
        cid = int(re.search(r'"conversacion_id":\s*(\d+)', r1.text).group(1))
        r2 = self._preguntar("¿y ahora?", conversacion_id=cid)
        self.assertEqual(r2.status_code, 200)
        historial = agente_conversacion.historial(self.conn, cid, 1)
        primeras_bloques = historial[0]["bloques"]
        self.assertTrue(any(b.get("tipo") == "imagen" for b in primeras_bloques))


class UnaFilaDeUsoTest(_ClientTestCase):
    """Ruling 5: one `uso_agente` row per question, regardless of how many images it carries."""

    def test_one_question_with_images_still_registers_exactly_one_uso_row(self):
        r = self._preguntar("¿qué es esto?", imagenes=[_imagen(), _imagen()])
        self.assertEqual(r.status_code, 200)
        n = self.conn.execute("SELECT COUNT(*) FROM uso_agente WHERE person_id = 1").fetchone()[0]
        self.assertEqual(n, 1)


class AdjuntoRouteTest(_ClientTestCase):
    """Ruling 3: GET /asistente/adjunto/{mensaje_id}/{n}, ownership-checked."""

    def _mensaje_con_imagen(self) -> int:
        r = self._preguntar("¿qué es esto?", imagenes=[_imagen()])
        self.assertEqual(r.status_code, 200)
        # The person's own question (the one carrying the image) is always the FIRST "usuario" row
        # -- see AlmacenadoYReenviadoTest's own comment for why DESC would grab a tool result instead.
        fila = self.conn.execute(
            "SELECT id FROM mensaje_agente WHERE rol = 'usuario' ORDER BY id ASC LIMIT 1"
        ).fetchone()
        return fila["id"]

    def test_own_image_serves_with_the_right_bytes_and_headers(self):
        mensaje_id = self._mensaje_con_imagen()
        r = self.client.get(f"/asistente/adjunto/{mensaje_id}/0")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.content, _TINY_PNG_BYTES)
        self.assertEqual(r.headers["content-type"], "image/png")
        self.assertEqual(r.headers["cache-control"], "private")
        self.assertEqual(r.headers["x-content-type-options"], "nosniff")

    def test_an_index_past_the_images_this_message_carries_is_404(self):
        mensaje_id = self._mensaje_con_imagen()
        r = self.client.get(f"/asistente/adjunto/{mensaje_id}/1")
        self.assertEqual(r.status_code, 404)

    def test_an_unknown_message_id_is_404(self):
        r = self.client.get("/asistente/adjunto/999999/0")
        self.assertEqual(r.status_code, 404)

    def test_another_persons_message_is_404(self):
        mensaje_id = self._mensaje_con_imagen()
        self.conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'B')")
        self.conn.commit()
        web.app.dependency_overrides[identity.current_person_id] = lambda: 2
        r = self.client.get(f"/asistente/adjunto/{mensaje_id}/0")
        self.assertEqual(r.status_code, 404)

    def test_a_text_only_message_has_no_index_0_either(self):
        r = self._preguntar("sin imagen", imagenes=None)
        self.assertEqual(r.status_code, 200)
        fila = self.conn.execute(
            "SELECT id FROM mensaje_agente WHERE rol = 'usuario' ORDER BY id DESC LIMIT 1"
        ).fetchone()
        r = self.client.get(f"/asistente/adjunto/{fila['id']}/0")
        self.assertEqual(r.status_code, 404)


class DownscaleCompartidoTest(unittest.TestCase):
    """Ruling A (the continuation): ONE downscale implementation, in body/static/imagen_reducir.js
    -- neither assistant.js nor etiqueta_foto.js keeps a private copy, and the assistant panel's
    base page loads the shared file before assistant.js (defer keeps execution order)."""

    def setUp(self):
        orig_db_path = config.DB_PATH
        self.addCleanup(lambda: setattr(config, "DB_PATH", orig_db_path))
        config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "downscale.db"
        self.conn = db.connect()
        self.addCleanup(self.conn.close)
        db.init(self.conn)
        self.addCleanup(_borrar_env(*_PROVIDER_ENV_VARS))
        for n in _PROVIDER_ENV_VARS:
            os.environ.pop(n, None)
        os.environ["BODY_AGENTE_PROVEEDOR"] = "demo"
        self.addCleanup(web.app.dependency_overrides.clear)
        web.app.dependency_overrides[identity.current_person_id] = lambda: 1
        self.client = TestClient(web.app, follow_redirects=False)

    def test_assistant_js_has_no_private_reencode_copy(self):
        src = (Path(__file__).resolve().parent.parent / "body" / "static" / "assistant.js").read_text(
            encoding="utf-8")
        self.assertNotIn("MAX_LADO_PX", src)
        self.assertIn("window.bodyReencodeImagen(", src)

    def test_etiqueta_foto_js_has_no_private_reencode_copy(self):
        src = (Path(__file__).resolve().parent.parent / "body" / "static" / "etiqueta_foto.js").read_text(
            encoding="utf-8")
        self.assertNotIn("MAX_LADO_PX", src)
        self.assertIn("window.bodyReencodeImagen(", src)

    def test_base_page_loads_the_shared_script_before_assistant_js(self):
        r = self.client.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertLess(r.text.index("imagen_reducir.js"), r.text.index("assistant.js"))


class CuatroCadenasI18nTest(unittest.TestCase):
    """Ruling 6: exactly these four strings, pinned in both languages."""

    def test_es_strings(self):
        t = T("es")
        self.assertEqual(t("asistente.adjuntar_imagen"), "Adjuntar imagen")
        self.assertEqual(t("asistente.quitar_imagen"), "Quitar imagen")
        self.assertEqual(t("asistente.imagen.muy_grande"), "La imagen es demasiado grande, incluso reducida.")
        self.assertEqual(t("asistente.imagen.max"), "Hasta 3 imágenes por pregunta.")

    def test_en_strings(self):
        t = T("en")
        self.assertEqual(t("asistente.adjuntar_imagen"), "Attach image")
        self.assertEqual(t("asistente.quitar_imagen"), "Remove image")
        self.assertEqual(t("asistente.imagen.muy_grande"), "The image is too large, even reduced.")
        self.assertEqual(t("asistente.imagen.max"), "Up to 3 images per question.")


if __name__ == "__main__":
    unittest.main()
