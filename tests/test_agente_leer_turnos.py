"""BODY-LEER-TURNOS-ALCANCE-1: leer_turnos answers the reach of confirmed shifts (how far they go,
counted from the `shift` table across every source) instead of only the newest imported file's own
day_count -- the 7 Dec case, where an old small confirmed batch arrived LATER than a big one reaching
into next year, so the newest-file answer understated how much was actually confirmed. Invented demo
data only, no real schedule.
"""
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

from body import db, shift_import
from body.agente import herramientas


def _mkconn(case: unittest.TestCase):
    conn = db.connect(Path(tempfile.mkdtemp(dir=TMP)) / "t.db")
    case.addCleanup(conn.close)
    db.init(conn)
    return conn


def _dia(d) -> str:
    return d.isoformat()


def _batch_data(received: str, extracted_at: str, days: list[tuple[str, str]]) -> dict:
    """`days` is a list of (day, kind); a working kind gets an invented start/end, 'off' gets none."""
    shifts = []
    for day, kind in days:
        if kind == "off":
            shifts.append({"day": day, "kind": kind})
        else:
            shifts.append({"day": day, "kind": kind, "start_local": f"{day}T07:00", "end_local": f"{day}T15:00"})
    return {
        "source": {"received": received, "extracted_at": extracted_at},
        "person": "demo", "timezone": "America/Bogota",
        "shifts": shifts,
    }


def _propose_and_confirm(conn, person_id: int, file_name: str, received: str, extracted_at: str,
                          days: list[tuple[str, str]]) -> int:
    batch_id = shift_import.propose_data(conn, _batch_data(received, extracted_at, days), file_name, person_id)
    shift_import.confirm(conn, batch_id)
    return batch_id


class LeerTurnosAlcanceTest(unittest.TestCase):
    def test_no_shifts_at_all_confirmados_and_ultimo_lote_are_null(self):
        conn = _mkconn(self)
        person_id = db.local_person_id(conn)
        out = herramientas.ejecutar(conn, person_id, "leer_turnos", {}, "ninguno")
        self.assertIsNone(out["confirmados"])
        self.assertIsNone(out["ultimo_lote_confirmado"])

    def test_old_small_batch_received_later_than_a_big_one_reaching_into_next_year(self):
        """The 7 Dec case: a small batch (5 days near today) confirmed with a LATER `received` than
        a big batch (reaching well into next year) confirmed earlier. The newest FILE is the small
        one, so ultimo_lote_confirmado must stay that file, but confirmados.ultimo_dia must reach the
        big batch's own last day -- the question the desk actually asked."""
        conn = _mkconn(self)
        person_id = db.local_person_id(conn)
        hoy = herramientas._hoy_local(conn, person_id)
        hoy_d = herramientas.date.fromisoformat(hoy)

        big_days = [(_dia(hoy_d + timedelta(days=i)), "morning") for i in range(1, 60)]
        _propose_and_confirm(conn, person_id, "turnos-big.json", "2026-11-06T08:00:00", "2026-11-06T08:00:01",
                              big_days)

        small_days = [(_dia(hoy_d - timedelta(days=i)), "morning") for i in range(6, 11)]
        _propose_and_confirm(conn, person_id, "turnos-small.json", "2026-12-06T08:00:00", "2026-12-06T08:00:01",
                              small_days)

        out = herramientas.ejecutar(conn, person_id, "leer_turnos", {}, "ninguno")
        self.assertEqual(out["ultimo_lote_confirmado"], {"recibido": "2026-12-06T08:00:00", "dias": 5})
        self.assertEqual(out["confirmados"]["ultimo_dia"], big_days[-1][0])
        self.assertEqual(out["confirmados"]["dias"], len(big_days) + len(small_days))

    def test_manual_shift_counts(self):
        conn = _mkconn(self)
        person_id = db.local_person_id(conn)
        hoy = herramientas._hoy_local(conn, person_id)
        hoy_d = herramientas.date.fromisoformat(hoy)
        dia = _dia(hoy_d + timedelta(days=3))
        conn.execute(
            "INSERT INTO shift (person_id, day, kind, start_local, end_local, source) "
            "VALUES (?, ?, 'morning', ?, ?, 'manual')",
            (person_id, dia, f"{dia}T07:00", f"{dia}T15:00"),
        )
        out = herramientas.ejecutar(conn, person_id, "leer_turnos", {}, "ninguno")
        self.assertEqual(out["confirmados"], {
            "primer_dia": dia, "ultimo_dia": dia, "dias": 1, "noches": 0, "libres": 0,
            "desde_hoy": {"primer_dia": dia, "ultimo_dia": dia, "dias": 1, "noches": 0, "libres": 0},
        })

    def test_nights_counted_by_distinct_day(self):
        conn = _mkconn(self)
        person_id = db.local_person_id(conn)
        hoy = herramientas._hoy_local(conn, person_id)
        hoy_d = herramientas.date.fromisoformat(hoy)
        night_day = _dia(hoy_d + timedelta(days=2))
        day_day = _dia(hoy_d + timedelta(days=3))
        _propose_and_confirm(conn, person_id, "turnos-noches.json", "2026-12-01T08:00:00",
                              "2026-12-01T08:00:01", [(night_day, "night"), (day_day, "morning")])
        out = herramientas.ejecutar(conn, person_id, "leer_turnos", {}, "ninguno")
        self.assertEqual(out["confirmados"]["dias"], 2)
        self.assertEqual(out["confirmados"]["noches"], 1)

    def test_desde_hoy_excludes_past_days(self):
        conn = _mkconn(self)
        person_id = db.local_person_id(conn)
        hoy = herramientas._hoy_local(conn, person_id)
        hoy_d = herramientas.date.fromisoformat(hoy)
        pasado = _dia(hoy_d - timedelta(days=5))
        futuro = _dia(hoy_d + timedelta(days=5))
        _propose_and_confirm(conn, person_id, "turnos-pasado-futuro.json", "2026-12-01T08:00:00",
                              "2026-12-01T08:00:01", [(pasado, "morning"), (hoy, "morning"), (futuro, "morning")])
        out = herramientas.ejecutar(conn, person_id, "leer_turnos", {}, "ninguno")
        self.assertEqual(out["confirmados"]["dias"], 3)
        self.assertEqual(out["confirmados"]["desde_hoy"]["dias"], 2)
        self.assertEqual(out["confirmados"]["desde_hoy"]["primer_dia"], hoy)
        self.assertEqual(out["confirmados"]["desde_hoy"]["ultimo_dia"], futuro)

    def test_desde_hoy_null_when_nothing_from_today_on(self):
        conn = _mkconn(self)
        person_id = db.local_person_id(conn)
        hoy = herramientas._hoy_local(conn, person_id)
        hoy_d = herramientas.date.fromisoformat(hoy)
        pasado = _dia(hoy_d - timedelta(days=5))
        _propose_and_confirm(conn, person_id, "turnos-solo-pasado.json", "2026-12-01T08:00:00",
                              "2026-12-01T08:00:01", [(pasado, "morning")])
        out = herramientas.ejecutar(conn, person_id, "leer_turnos", {}, "ninguno")
        self.assertIsNotNone(out["confirmados"])
        self.assertIsNone(out["confirmados"]["desde_hoy"])

    def test_a_week_of_five_work_days_and_two_days_off(self):
        """A day off is not a shift: `dias` counts only the work days, `libres` counts the days
        off separately, and `ultimo_dia` still reaches the last day off when it is the last day
        the schedule is known through."""
        conn = _mkconn(self)
        person_id = db.local_person_id(conn)
        hoy = herramientas._hoy_local(conn, person_id)
        hoy_d = herramientas.date.fromisoformat(hoy)
        week = [_dia(hoy_d + timedelta(days=i)) for i in range(1, 8)]
        kinds = ["morning", "morning", "morning", "morning", "morning", "off", "off"]
        _propose_and_confirm(conn, person_id, "turnos-semana.json", "2026-12-01T08:00:00",
                              "2026-12-01T08:00:01", list(zip(week, kinds)))
        out = herramientas.ejecutar(conn, person_id, "leer_turnos", {}, "ninguno")
        self.assertEqual(out["confirmados"]["dias"], 5)
        self.assertEqual(out["confirmados"]["libres"], 2)
        self.assertEqual(out["confirmados"]["ultimo_dia"], week[-1])

    def test_a_day_with_both_an_off_row_and_a_work_row_counts_as_a_work_day(self):
        conn = _mkconn(self)
        person_id = db.local_person_id(conn)
        hoy = herramientas._hoy_local(conn, person_id)
        hoy_d = herramientas.date.fromisoformat(hoy)
        dia = _dia(hoy_d + timedelta(days=4))
        conn.execute(
            "INSERT INTO shift (person_id, day, kind, start_local, end_local, source) "
            "VALUES (?, ?, 'off', NULL, NULL, 'manual')",
            (person_id, dia),
        )
        conn.execute(
            "INSERT INTO shift (person_id, day, kind, start_local, end_local, source) "
            "VALUES (?, ?, 'morning', ?, ?, 'manual')",
            (person_id, dia, f"{dia}T07:00", f"{dia}T15:00"),
        )
        out = herramientas.ejecutar(conn, person_id, "leer_turnos", {}, "ninguno")
        self.assertEqual(out["confirmados"]["dias"], 1)
        self.assertEqual(out["confirmados"]["libres"], 0)

    def test_another_persons_shifts_never_appear(self):
        conn = _mkconn(self)
        person_id = db.local_person_id(conn)
        conn.execute("INSERT INTO person (id, display_name) VALUES (2, 'ZZ-OTRO')")
        hoy = herramientas._hoy_local(conn, person_id)
        hoy_d = herramientas.date.fromisoformat(hoy)
        dia_otro = _dia(hoy_d + timedelta(days=1))
        conn.execute(
            "INSERT INTO shift (person_id, day, kind, start_local, end_local, source) "
            "VALUES (?, ?, 'morning', ?, ?, 'manual')",
            (2, dia_otro, f"{dia_otro}T07:00", f"{dia_otro}T15:00"),
        )
        out = herramientas.ejecutar(conn, person_id, "leer_turnos", {}, "ninguno")
        self.assertIsNone(out["confirmados"])


if __name__ == "__main__":
    unittest.main()
