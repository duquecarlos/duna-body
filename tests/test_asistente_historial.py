"""BODY-ASISTENTE-ASPECTO-LOTES-1 ruling 12 (HOGAR-ASISTENTE-HISTORIAL-1): «Historial», Lotes'
own GET/GET/DELETE /agente/conversaciones shape. A person never sees or deletes another person's
conversation. Invented demo data only.
"""
import tempfile
import unittest
from pathlib import Path

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

from fastapi.testclient import TestClient

from body import config, db, identity, web
from body.agente import conversacion as agente_conversacion


def _reset_db():
    orig = config.DB_PATH
    config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "hist.db"
    conn = db.connect()
    db.init(conn)
    return conn, orig


class HistorialListarTest(unittest.TestCase):
    def setUp(self):
        self.conn, self.orig_db_path = _reset_db()
        self.addCleanup(self.conn.close)
        self.addCleanup(lambda: setattr(config, "DB_PATH", self.orig_db_path))
        self.addCleanup(web.app.dependency_overrides.clear)
        web.app.dependency_overrides[identity.current_person_id] = lambda: 1
        self.client = TestClient(web.app, follow_redirects=False)

    def _conversacion_con_mensaje(self, texto="¿cómo voy?"):
        cid = agente_conversacion.crear(self.conn, 1)
        agente_conversacion.agregar_mensaje(self.conn, cid, 1, "usuario", [{"tipo": "texto", "texto": texto}])
        agente_conversacion.agregar_mensaje(self.conn, cid, 1, "asistente", [{"tipo": "texto", "texto": "Vas bien."}])
        self.conn.commit()
        return cid

    def test_lists_newest_activity_first(self):
        primero = self._conversacion_con_mensaje("primera pregunta")
        segundo = self._conversacion_con_mensaje("segunda pregunta")
        r = self.client.get("/asistente/conversaciones")
        self.assertEqual(r.status_code, 200)
        ids = [c["id"] for c in r.json()["conversaciones"]]
        self.assertEqual(ids[:2], [segundo, primero])

    def test_a_conversation_with_no_stored_message_is_not_listed(self):
        agente_conversacion.crear(self.conn, 1)
        self.conn.commit()
        r = self.client.get("/asistente/conversaciones")
        self.assertEqual(r.json()["conversaciones"], [])

    def test_title_falls_back_to_the_first_question_cut_short(self):
        self._conversacion_con_mensaje("¿cuánto dormí anoche y cómo se compara con mi semana?")
        r = self.client.get("/asistente/conversaciones")
        self.assertIn("dormí anoche", r.json()["conversaciones"][0]["titulo"])

    def test_another_persons_conversations_never_appear(self):
        self._conversacion_con_mensaje("mía")
        self.conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'B')")
        self.conn.commit()
        web.app.dependency_overrides[identity.current_person_id] = lambda: 2
        r = self.client.get("/asistente/conversaciones")
        self.assertEqual(r.json()["conversaciones"], [])


class HistorialAbrirTest(unittest.TestCase):
    def setUp(self):
        self.conn, self.orig_db_path = _reset_db()
        self.addCleanup(self.conn.close)
        self.addCleanup(lambda: setattr(config, "DB_PATH", self.orig_db_path))
        self.addCleanup(web.app.dependency_overrides.clear)
        web.app.dependency_overrides[identity.current_person_id] = lambda: 1
        self.client = TestClient(web.app, follow_redirects=False)
        self.cid = agente_conversacion.crear(self.conn, 1)
        agente_conversacion.agregar_mensaje(self.conn, self.cid, 1, "usuario", [{"tipo": "texto", "texto": "hola"}])
        agente_conversacion.agregar_mensaje(self.conn, self.cid, 1, "asistente",
                                             [{"tipo": "texto", "texto": "hola de vuelta"}])
        self.conn.commit()

    def test_opens_the_same_thread_conversacion_gives(self):
        r = self.client.get(f"/asistente/conversaciones/{self.cid}")
        self.assertEqual(r.status_code, 200)
        datos = r.json()
        self.assertEqual(datos["conversacion_id"], self.cid)
        self.assertEqual(datos["turnos"][0], {"rol": "persona", "texto": "hola", "pasos": 0})
        self.assertIn("id", datos)
        self.assertIn("titulo", datos)
        self.assertIn("creada_en", datos)
        self.assertIn("actualizada_en", datos)

    def test_unknown_id_is_404(self):
        r = self.client.get("/asistente/conversaciones/999999")
        self.assertEqual(r.status_code, 404)

    def test_malformed_id_is_404(self):
        r = self.client.get("/asistente/conversaciones/not-a-number")
        self.assertEqual(r.status_code, 404)

    def test_another_persons_id_is_404(self):
        self.conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'B')")
        self.conn.commit()
        web.app.dependency_overrides[identity.current_person_id] = lambda: 2
        r = self.client.get(f"/asistente/conversaciones/{self.cid}")
        self.assertEqual(r.status_code, 404)


class HistorialEliminarTest(unittest.TestCase):
    def setUp(self):
        self.conn, self.orig_db_path = _reset_db()
        self.addCleanup(self.conn.close)
        self.addCleanup(lambda: setattr(config, "DB_PATH", self.orig_db_path))
        self.addCleanup(web.app.dependency_overrides.clear)
        web.app.dependency_overrides[identity.current_person_id] = lambda: 1
        self.client = TestClient(web.app, follow_redirects=False)
        self.cid = agente_conversacion.crear(self.conn, 1)
        agente_conversacion.agregar_mensaje(self.conn, self.cid, 1, "usuario", [{"tipo": "texto", "texto": "hola"}])
        self.conn.commit()

    def test_deletes_the_conversation_its_messages_and_disappears_from_the_list(self):
        r = self.client.delete(f"/asistente/conversaciones/{self.cid}")
        self.assertEqual(r.status_code, 204)
        row = self.conn.execute("SELECT 1 FROM conversacion_agente WHERE id = ?", (self.cid,)).fetchone()
        self.assertIsNone(row)
        msg = self.conn.execute("SELECT 1 FROM mensaje_agente WHERE conversacion_id = ?", (self.cid,)).fetchone()
        self.assertIsNone(msg)
        r2 = self.client.get("/asistente/conversaciones")
        self.assertEqual(r2.json()["conversaciones"], [])

    def test_unknown_id_is_404(self):
        r = self.client.delete("/asistente/conversaciones/999999")
        self.assertEqual(r.status_code, 404)

    def test_another_persons_id_is_404_and_does_not_delete_it(self):
        self.conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'B')")
        self.conn.commit()
        web.app.dependency_overrides[identity.current_person_id] = lambda: 2
        r = self.client.delete(f"/asistente/conversaciones/{self.cid}")
        self.assertEqual(r.status_code, 404)
        row = self.conn.execute("SELECT 1 FROM conversacion_agente WHERE id = ?", (self.cid,)).fetchone()
        self.assertIsNotNone(row)

    def test_delete_requires_same_origin(self):
        r = self.client.delete(f"/asistente/conversaciones/{self.cid}", headers={"Origin": "https://evil.example"})
        self.assertEqual(r.status_code, 403)


class RecortarTituloTest(unittest.TestCase):
    def test_short_text_is_unchanged(self):
        self.assertEqual(agente_conversacion.recortar_titulo("hola"), "hola")

    def test_long_text_cuts_on_the_last_space_at_or_before_80(self):
        texto = "palabra " * 20  # well over 80 chars
        recortado = agente_conversacion.recortar_titulo(texto)
        self.assertLessEqual(len(recortado), 80)
        self.assertFalse(recortado.endswith(" "))

    def test_collapses_internal_whitespace(self):
        self.assertEqual(agente_conversacion.recortar_titulo("hola   mundo\n\tcómo vas"), "hola mundo cómo vas")


if __name__ == "__main__":
    unittest.main()
