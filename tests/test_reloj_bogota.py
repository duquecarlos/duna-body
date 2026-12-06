"""BODY-RELOJ-BOGOTA-2: the host runs in UTC, Bogota is UTC-5 (hub hit_01m8seqe6gbez7xen8fezeb83x).

Ruling 4: a census guard (AST, never text -- comments and docstrings never count) over every
`date.today()`, `datetime.now()` with no tz argument, and `datetime.today()` under body/**/*.py.
The set of (file, enclosing function) pairs it finds must equal ALLOWLIST below, each entry with
its own one-line reason. A new naive clock read anywhere fails this test with its own file and
function -- this is a guard, not a sweep: it does not fix anything itself.

Ruling 5: every `OnCalendar=` line in deploy/host/*.timer names an explicit zone (read-only).

Ruling 6: body/web.py's own start-up clock line, tested through the pure function that builds it
(main() only logs it once uvicorn.run() would block the test process).
"""
import ast
import re
import unittest
from pathlib import Path

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

from body import web

BODY_DIR = Path(__file__).resolve().parent.parent / "body"
TIMER_DIR = Path(__file__).resolve().parent.parent / "deploy" / "host"

# ---- ruling 4: the allowlist, one entry per (file, enclosing function) pair, each with why ------

ALLOWLIST = {
    ("demo.py", "_seed"): "today default-parameter fallback every real caller overrides; when "
                          "omitted it anchors invented demo data, never a real person's date",
    ("entreno_calendario.py", "mes"): "hoy default-parameter fallback every real route caller "
                                       "overrides with the person's own local today",
    ("entreno_racha.py", "racha_semanal"): "hoy default-parameter fallback every real caller "
                                            "overrides",
    ("experimentos.py", "veredicto"): "hoy default-parameter fallback every real caller overrides",
    ("horizonte.py", "plan_vs_real"): "hoy default-parameter fallback every real caller overrides",
    ("horizonte.py", "checkpoints"): "hoy default-parameter fallback every real caller overrides",
    ("horizonte.py", "fases"): "hoy default-parameter fallback every real caller overrides",
    ("horizonte.py", "fase_actual"): "hoy default-parameter fallback every real caller overrides",
    ("horizonte.py", "resumen"): "hoy default-parameter fallback every real caller overrides",
    ("patron_turnos.py", "guardar"): "writes updated_at, a bookkeeping instant never shown to a "
                                      "person as a date",
    ("patron_turnos.py", "proponer"): "writes extracted_at, a bookkeeping instant never shown to "
                                       "a person as a date",
    ("persona_garmin.py", "diagnostico"): "cross-person admin diagnostic, deliberately anchored "
                                           "on this process's own single clock for every person "
                                           "alike (own docstring) -- never a person-facing date",
    ("pull.py", "pull_all"): "local-mode-only path (--all is reached only once cuenta.hosted() "
                              "has already returned False in _run), the PC's own date",
    ("pull.py", "traer_intradia_rango"): "local-mode-only path (own docstring: \"Local person "
                                          "only\"), the PC's own date, not a server's",
    ("pull.py", "_run"): "every date.today() here runs only inside the branch cuenta.hosted() is "
                          "False -- the local CLI on the person's own PC (BODY-PULL-RELOJ-1's own "
                          "ruling leaves this as is)",
    ("shift_import.py", "propose_data"): "writes extracted_at/received, bookkeeping instants "
                                          "never shown to a person as a date",
    ("shift_import.py", "confirm"): "writes decided_at, a bookkeeping instant",
    ("shift_import.py", "undo"): "writes decided_at, a bookkeeping instant",
    ("shift_import.py", "dismiss"): "writes decided_at, a bookkeeping instant",
    ("turnos_costo.py", "referencia"): "hoy default-parameter fallback every real caller "
                                        "overrides",
    ("turnos_costo.py", "perfil_por_dia"): "hoy default-parameter fallback every real caller "
                                            "overrides",
    ("turnos_costo.py", "perfiles_patron"): "hoy default-parameter fallback every real caller "
                                             "overrides",
    ("turnos_costo.py", "resumen"): "hoy default-parameter fallback every real caller overrides",
    ("vida_export.py", "main"): "local CLI only -- main() prints and returns before this line "
                                 "whenever cuenta.hosted() is true",
    ("web.py", "_reloj_line"): "BODY-RELOJ-BOGOTA-2 ruling 6's own start-up line: the one "
                                "deliberate read of the HOST's own clock, logged for a "
                                "misconfiguration diagnostic, never a person's date",
}


def _is_naive_clock_call(node: ast.Call) -> bool:
    func = node.func
    if not isinstance(func, ast.Attribute):
        return False
    if not isinstance(func.value, ast.Name):
        return False
    if func.attr == "today":
        return func.value.id in ("date", "datetime")
    if func.attr == "now":
        if func.value.id != "datetime":
            return False
        has_tz = any(kw.arg == "tz" for kw in node.keywords) or len(node.args) > 0
        return not has_tz
    return False


class _ClockReadVisitor(ast.NodeVisitor):
    def __init__(self):
        self._stack: list[str] = []
        self.hits: list[str] = []

    def _visit_func(self, node):
        self._stack.append(node.name)
        self.generic_visit(node)
        self._stack.pop()

    visit_FunctionDef = _visit_func
    visit_AsyncFunctionDef = _visit_func

    def visit_Call(self, node):
        if _is_naive_clock_call(node):
            self.hits.append(self._stack[-1] if self._stack else "<module>")
        self.generic_visit(node)


def _census() -> set[tuple[str, str]]:
    found: set[tuple[str, str]] = set()
    for path in sorted(BODY_DIR.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        visitor = _ClockReadVisitor()
        visitor.visit(tree)
        rel = path.relative_to(BODY_DIR).as_posix()
        for func in visitor.hits:
            found.add((rel, func))
    return found


class NaiveClockCensusTest(unittest.TestCase):
    def test_every_naive_clock_read_is_allowlisted(self):
        found = _census()
        allowed = set(ALLOWLIST)
        missing = found - allowed
        self.assertEqual(
            missing, set(),
            f"naive clock read(s) not in ALLOWLIST (file, function): {sorted(missing)}",
        )
        stale = allowed - found
        self.assertEqual(
            stale, set(),
            f"ALLOWLIST entry no longer matches any naive clock read: {sorted(stale)}",
        )

    def test_the_two_fixed_sites_are_not_in_the_allowlist(self):
        """BODY-RELOJ-BOGOTA-2 rulings 1/2: dispositivo.py's resolver and privacidad.py's
        exportar were the two LIVE bugs this slice fixes -- they must not reappear here."""
        self.assertNotIn(("dispositivo.py", "resolver"), ALLOWLIST)
        self.assertNotIn(("rutas/privacidad.py", "privacidad_exportar"), ALLOWLIST)


# ---- ruling 5: every OnCalendar= line names an explicit zone -------------------------------------

class TimerZonesExplicitTest(unittest.TestCase):
    def test_every_oncalendar_line_names_an_explicit_zone(self):
        timers = sorted(TIMER_DIR.glob("*.timer"))
        checked = []
        oncalendar_lines = 0
        for path in timers:
            checked.append(path.name)
            for line in path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line.startswith("OnCalendar="):
                    continue
                oncalendar_lines += 1
                value = line[len("OnCalendar="):].strip()
                zone = value.split()[-1]
                self.assertTrue(
                    zone == "UTC" or "/" in zone,
                    f"{path.name}: OnCalendar={value!r} has no explicit IANA zone",
                )
        self.assertEqual(
            set(checked),
            {"body-backfill.timer", "body-backup.timer", "body-pull-hoy.timer", "body-pull.timer"},
        )
        # body-backfill.timer has no OnCalendar (OnBootSec/OnUnitActiveSec, a relative cadence that
        # needs no zone); the other three each carry exactly one.
        self.assertEqual(oncalendar_lines, 3)


# ---- ruling 6: the start-up clock line ------------------------------------------------------------

class ReljStartupLineTest(unittest.TestCase):
    def test_shape_names_a_zone_and_a_signed_offset_no_other_figures(self):
        line = web._reloj_line()
        self.assertRegex(line, r"^reloj: zona=.+ offset=[+-]\d{2}:\d{2}$")
