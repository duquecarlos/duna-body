"""BODY-METAS-SEMANA-1: three display defects the orchestrator measured on Goals at 375px on
main c29bfe9 -- a raw Garmin type key shown as a session name on the "Esta semana" strip, the
full weekday name overflowing a 41px cell, and the chev arrow sitting over a right-aligned date
on a sub-goal card with no bar. Invented demo data only, no real health figures.
"""
import pathlib
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

from fastapi.testclient import TestClient

from body import config, db, fechas, goals, identity, web
from body.rutas import comun

PERSON_A = 1
ROOT = pathlib.Path(__file__).resolve().parent.parent

HOY = date(2027, 6, 10)  # a Thursday
MONDAY = fechas.lunes_de(HOY)  # 2027-06-07; MONDAY+2 (2027-06-09) is a Wednesday


def _conn(case: unittest.TestCase):
    orig_db_path = config.DB_PATH
    case.addCleanup(lambda: setattr(config, "DB_PATH", orig_db_path))
    config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "a.db"
    conn = db.connect()
    case.addCleanup(conn.close)
    db.init(conn)
    return conn


def _as(person_id: int) -> None:
    web.app.dependency_overrides[identity.current_person_id] = lambda: person_id


def _horizonte_con_bloque(conn, person_id=PERSON_A, *, start_day="2027-01-01", deadline="2027-12-31"):
    """A milestone goal becomes a horizon `horizonte.horizontes()` returns only once it carries
    at least one plan row (`_PLAN_ROW_HORIZONTES`) -- a muscle target is the simplest one, the
    same fixture tests/test_rediseno_2_metas.py's own SesionesSemanaTest already builds."""
    gid = goals.propose(conn, person_id, "Bloque de prueba", start_day, kind="milestone", deadline=deadline)
    goals.activate(conn, gid)
    db.escribir_meta_musculo(conn, person_id, gid, "pecho", 8.0)
    conn.commit()
    return gid


def _insert_nameless(conn, day: str, type_: str, source_id: str = "a1") -> None:
    conn.execute(
        "INSERT INTO activity (person_id, source_id, day, start_local, type, name, source) "
        "VALUES (?, ?, ?, ?, ?, NULL, 'garmin')", (PERSON_A, source_id, day, f"{day}T07:00:00", type_))
    conn.commit()


# ------------------------------------------------------------------ defect 1: raw type key


class SemanaTituloFallbackTest(unittest.TestCase):
    """A nameless done session on the week strip never shows the raw Garmin type key -- a known
    type gets its translated label, an unknown one the plain generic label (the same rule Día's
    own activity list already follows)."""

    def setUp(self):
        self.conn = _conn(self)
        _as(PERSON_A)
        self.client = TestClient(web.app, follow_redirects=False)
        patcher = mock.patch.object(comun, "_today_local", return_value=HOY)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_nameless_known_type_shows_its_translated_label(self):
        _horizonte_con_bloque(self.conn, start_day=(MONDAY - timedelta(21)).isoformat())
        _insert_nameless(self.conn, MONDAY.isoformat(), "strength_training")

        page = self.client.get("/goals").text
        self.assertIn('<span class="metas-dia-que">Entrenamiento de fuerza</span>', page)
        self.assertNotIn("strength_training", page)

    def test_nameless_unknown_type_shows_the_generic_label(self):
        _horizonte_con_bloque(self.conn, start_day=(MONDAY - timedelta(21)).isoformat())
        _insert_nameless(self.conn, MONDAY.isoformat(), "made_up_type")

        page = self.client.get("/goals").text
        self.assertIn('<span class="metas-dia-que">Actividad</span>', page)
        self.assertNotIn("made_up_type", page)


# ------------------------------------------------------------------ defect 2: short day names


class SemanaDiaCortoTest(unittest.TestCase):
    """The strip's visible weekday is the short form (lun/mar/mié/...); the cell's aria-label
    keeps the full weekday name, so a screen reader still hears "miércoles"."""

    def setUp(self):
        self.conn = _conn(self)
        _as(PERSON_A)
        self.client = TestClient(web.app, follow_redirects=False)
        patcher = mock.patch.object(comun, "_today_local", return_value=HOY)
        patcher.start()
        self.addCleanup(patcher.stop)
        _horizonte_con_bloque(self.conn, start_day=(MONDAY - timedelta(21)).isoformat())

    def test_strip_shows_the_short_day_name_not_the_full_word(self):
        page = self.client.get("/goals").text
        self.assertIn('<span class="k metas-dia-dow">mié</span>', page)
        self.assertNotIn('<span class="k metas-dia-dow">miércoles</span>', page)

    def test_cell_aria_label_keeps_the_full_day_name(self):
        page = self.client.get("/goals").text
        self.assertIn("miércoles", page)  # only possible source left: the cell's own aria-label

    def test_days_short_key_has_seven_entries_in_both_languages(self):
        import json
        for lang, first in (("es", "lun"), ("en", "Mon")):
            data = json.loads((ROOT / "body" / "i18n" / f"{lang}.json").read_text(encoding="utf-8"))
            self.assertEqual(len(data["date.days_short"]), 7)
            self.assertEqual(data["date.days_short"][0], first)

    def test_label_never_spills_into_the_neighbouring_cell(self):
        """The visible-day span clips instead of overflowing, the same guard
        `.metas-dia-que` already has."""
        css = (ROOT / "body" / "static" / "body.css").read_text(encoding="utf-8")
        self.assertIn(".metas-dia-dow{", css)
        inicio = css.index(".metas-dia-dow{")
        fin = css.index("}", inicio)
        bloque = css[inicio:fin]
        self.assertIn("overflow:hidden", bloque)
        self.assertIn("white-space:nowrap", bloque)


# ------------------------------------------------------------------ defect 3: chev over the date


class ChevArrowOverlapTest(unittest.TestCase):
    """The row holding the right-aligned date reserves room for the `.chev-low` arrow, on a card
    with or without a progress bar -- pinned as CSS source, the same way
    tests/test_css_cascada.py and tests/test_riel_calido.py already pin a layout fix this suite
    has no browser to measure in pixels."""

    def test_the_row_with_the_right_aligned_date_reserves_room_for_the_chev(self):
        css = (ROOT / "body" / "static" / "body.css").read_text(encoding="utf-8")
        self.assertIn(".card:has(>.chev-low)>.row.items-end{padding-right:20px}", css)


if __name__ == "__main__":
    unittest.main()
