"""BODY-DESPENSA-MIGRACION-GUARDA-1: reproduces the production outage -- a database built before
BODY-DESPENSA-EN-CASA-1's own pantry rebuild (comida_despensa_envio at d696454's shape, estado_hogar's
CHECK already containing the literal 'aplicada') must still gain the twelve new columns on its next
init(), the same way a fresh database always had them. A migration test that only ever builds a
FRESH database proves nothing about a migration -- this one builds the PREVIOUS schema verbatim
from git and migrates it. Invented demo data only, no real health figure.
"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

from fastapi.testclient import TestClient

from body import config, db, despensa_envio, web

client = TestClient(web.app, follow_redirects=False)

# Verbatim from `git show d696454:body/db.py` -- the comida_despensa_envio CREATE block as it
# stood before BODY-DESPENSA-EN-CASA-1's own rebuild: estado's CHECK carries four values,
# estado_hogar's CHECK already carries 'aplicada' (the text the broken guard tested for), and
# none of the twelve columns BODY-DESPENSA-EN-CASA-1 later added exist yet.
_OLD_COMIDA_DESPENSA_ENVIO_DDL_D696454 = """
CREATE TABLE IF NOT EXISTS comida_despensa_envio (
    id            INTEGER PRIMARY KEY,
    comida_id     INTEGER NOT NULL REFERENCES comida(id),
    revision      INTEGER NOT NULL,
    origen_id     TEXT NOT NULL UNIQUE,
    origen        TEXT NOT NULL CHECK (origen IN ('comida', 'pasada')),
    estado        TEXT NOT NULL CHECK (estado IN ('pendiente', 'enviada', 'rechazada', 'retenida')),
    lineas_json   TEXT NOT NULL,
    comida_txt    TEXT NOT NULL,
    momento       TEXT NOT NULL,
    propuesta_id  TEXT,
    estado_hogar  TEXT CHECK (estado_hogar IN ('pendiente', 'aplicada', 'descartada', 'vencida')),
    intentos      INTEGER NOT NULL DEFAULT 0,
    ultimo_error  TEXT,
    creada_en     TEXT NOT NULL,
    enviada_en    TEXT,
    consultada_en TEXT,
    UNIQUE (comida_id, revision)
)
"""

_DAY = "2026-12-01"
_NEW_COLUMNS = (
    "accion", "aplicar", "estimado", "compartida", "no_en_despensa_json", "aplicadas",
    "por_revisar_json", "posible_doble", "enlace", "cambio_items_json", "cerrada_estado",
    "actualizada_en",
)


def _old_database(case: unittest.TestCase) -> Path:
    """A fresh database (today's own schema, so `comida` and every table BUT
    comida_despensa_envio are at today's shape), with comida_despensa_envio swapped for d696454's
    own old table and two old-shape envio rows for one meal -- revision 1 ('enviada'/'aplicada',
    history), revision 2 ('pendiente', the newest)."""
    db_path = Path(tempfile.mkdtemp(dir=TMP)) / "vieja.db"
    conn = db.connect(db_path)
    db.init(conn)
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.execute("DROP TABLE comida_despensa_envio")
    conn.execute(_OLD_COMIDA_DESPENSA_ENVIO_DDL_D696454)
    conn.execute(
        "INSERT INTO comida (id, person_id, day, created_at, updated_at) VALUES "
        "(1, 1, ?, '2026-12-01T08:00:00+00:00', '2026-12-01T08:00:00+00:00')", (_DAY,)
    )
    conn.execute(
        "INSERT INTO comida_despensa_envio (id, comida_id, revision, origen_id, origen, estado, "
        "lineas_json, comida_txt, momento, estado_hogar, creada_en, enviada_en) VALUES "
        "(1, 1, 1, 'vieja-1', 'comida', 'enviada', '[]', 'huevos', '2026-12-01T08:00:00+00:00', "
        "'aplicada', '2026-12-01T08:00:00+00:00', '2026-12-01T08:05:00+00:00')"
    )
    conn.execute(
        "INSERT INTO comida_despensa_envio (id, comida_id, revision, origen_id, origen, estado, "
        "lineas_json, comida_txt, momento, estado_hogar, creada_en) VALUES "
        "(2, 1, 2, 'vieja-2', 'comida', 'pendiente', '[]', 'huevos', '2026-12-01T08:00:00+00:00', "
        "NULL, '2026-12-01T08:10:00+00:00')"
    )
    conn.execute("PRAGMA foreign_keys = ON")
    conn.commit()
    conn.close()
    return db_path


class RebuildFiresOnAnExistingDatabaseTest(unittest.TestCase):
    def setUp(self):
        self.db_path = _old_database(self)
        self.conn = db.connect(self.db_path)
        self.addCleanup(self.conn.close)

    def test_old_database_does_not_yet_carry_the_new_columns(self):
        """The reproduction's own starting point, asserted before the fix is exercised: d696454's
        table really does lack every new column."""
        cols = {r[1] for r in self.conn.execute("PRAGMA table_info(comida_despensa_envio)")}
        for c in _NEW_COLUMNS:
            self.assertNotIn(c, cols)

    def test_init_adds_every_new_column(self):
        db.init(self.conn)
        cols = {r[1] for r in self.conn.execute("PRAGMA table_info(comida_despensa_envio)")}
        for c in _NEW_COLUMNS:
            self.assertIn(c, cols)

    def test_init_keeps_both_old_rows(self):
        db.init(self.conn)
        rows = {r["revision"]: dict(r) for r in self.conn.execute(
            "SELECT * FROM comida_despensa_envio ORDER BY revision")}
        self.assertEqual(set(rows), {1, 2})
        self.assertEqual(
            (rows[1]["id"], rows[1]["comida_id"], rows[1]["estado"], rows[1]["estado_hogar"], rows[1]["origen_id"]),
            (1, 1, "enviada", "aplicada", "vieja-1"))
        self.assertEqual(
            (rows[2]["id"], rows[2]["comida_id"], rows[2]["estado"], rows[2]["estado_hogar"], rows[2]["origen_id"]),
            (2, 1, "pendiente", None, "vieja-2"))

    def test_rebuilt_table_accepts_decide_en_hogar(self):
        db.init(self.conn)
        sql = self.conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'comida_despensa_envio'"
        ).fetchone()[0]
        self.assertIn("'decide_en_hogar'", sql)
        self.conn.execute("BEGIN")
        self.conn.execute(
            "INSERT INTO comida_despensa_envio (comida_id, revision, origen_id, origen, estado, "
            "lineas_json, comida_txt, momento, creada_en) VALUES "
            "(1, 3, 'vieja-3', 'comida', 'decide_en_hogar', '[]', 'huevos', "
            "'2026-12-01T08:00:00+00:00', '2026-12-01T08:15:00+00:00')"
        )
        self.conn.rollback()

    def test_estado_dia_reads_the_newest_revision_without_error(self):
        db.init(self.conn)
        out = despensa_envio.estado_dia(self.conn, 1, _DAY)
        self.assertEqual(out[1]["clave"], "despensa_envio.dia.pendiente")

    def test_day_route_answers_200_on_the_migrated_database(self):
        orig = config.DB_PATH
        self.addCleanup(lambda: setattr(config, "DB_PATH", orig))
        config.DB_PATH = self.db_path
        r = client.get(f"/day/{_DAY}")
        self.assertEqual(r.status_code, 200)

    def test_a_third_init_does_not_rebuild_again(self):
        db.init(self.conn)
        sql_after_second = self.conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'comida_despensa_envio'"
        ).fetchone()[0]
        db.init(self.conn)
        sql_after_third = self.conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'comida_despensa_envio'"
        ).fetchone()[0]
        self.assertEqual(sql_after_second, sql_after_third)
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) FROM comida_despensa_envio").fetchone()[0], 2)


if __name__ == "__main__":
    unittest.main()
