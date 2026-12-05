"""BODY-ESTADOS-VACIOS-1: every screen swept for a person who is NOT Carlos-with-871-days.

The existing GET sweeps (tests/test_get_sin_escritura.py, tests/test_persona_fuga.py,
tests/test_rendimiento.py) all run on ONE populated fixture (body/demo.py's seed). This module
seeds six sparse/empty states instead -- a brand-new account, one day of data, a watch that sends
only some metrics, shifts turned on with no shift yet (plus a night block with no data after it),
a goal with no data, and a watch that stopped syncing -- each in Spanish AND English, and sweeps
every GET route tests/_rutas.rutas_planas finds for each one.

Excluded from the sweep, deliberately: "/asistente/conversacion/{conversacion_id}",
"/asistente/adjunto/{mensaje_id}/{n}" and "/api/vida/semana". The first two both need a seeded
conversation/message (body/agente, not in this slice's touches) -- left un-substituted, the second
one's `n: int` path param (unlike `conversacion_id: str`) fails FastAPI's own type coercion before
the route body ever runs, 422, not the clean 404 a missing/foreign id gets everywhere else this
sweep checks, so it is skipped the same way its sibling already is rather than asserting a
different status for one single route. The third (device-key auth) always 404s in local mode
regardless of person state (identity.person_from_device raises HTTPException(404) before any
person is resolved) -- all three are still reached structurally by every other local-mode test that
sweeps the full GET set, so none is a coverage gap this slice leaves silently open.

Non-vacuous: every state/language combination must reach "/" with 200, and the total number of
(route, state, language) calls is asserted well above a token sample.
"""
import re
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

from fastapi.testclient import TestClient

from body import config, db, demo, fechas, goals, identity, practicas, web
from tests._rutas import rutas_planas

client = TestClient(web.app, follow_redirects=False)

TODAY = fechas.hoy_local({})

# Every metric a watch can send in one day (body/demo.py's own catalogue) -- used for states B and
# F, which both need a "full" day. Values are the midpoint of demo.py's own plausible range: never
# a real figure, never a zero used as if it were a measurement.
_FULL_METRIC_KEYS = demo.CORE_DENSE + demo.SECONDARY + demo.CARDIO_SPARSE
_INVENTED = {k: round((lo + hi) / 2, 1) for k, (lo, hi) in demo.RANGES.items()}

# Routes that always 404 in LOCAL mode (no Cuenta sign-in, no device keys configured here),
# whatever the person's own state is -- body/rutas/{garmin,dispositivos,sesion,privacidad,
# dispositivos}.py all gate on cuenta.hosted() or identity.person_from_device before touching the
# person at all.
_ALWAYS_404_LOCAL = {
    "/garmin", "/garmin/estado-vivo", "/ajustes/dispositivos", "/login", "/login/cuenta/start",
    "/login/cuenta/callback", "/privacidad/consentimiento", "/api/vida/semana",
    "/api/asistente/mcp/herramientas", "/api/hogar/manana", "/api/hogar/serie", "/api/hogar/turnos",
    "/api/hogar/herramientas",
}
_TURNOS_GATED = {"/shifts", "/shifts/como", "/shifts/patron"}
# BODY-COMIDA-PRODUCTO-1-B: a no-JS form action encoded as GET (body/rutas/comida.py's own
# docstring) -- called with no query string (every other param-less route in this sweep), it has
# nothing to add and redirects straight back to the picker, never a page of its own.
_ALWAYS_REDIRECT = {"/comida/productos/agregar"}
# Needs a seeded conversation/message (body/agente, outside this slice's touches) -- see module
# docstring.
_SKIPPED_PARAM_ROUTES = {"/asistente/conversacion/{conversacion_id}", "/asistente/adjunto/{mensaje_id}/{n}",
                          "/asistente/conversaciones/{conversacion_id}"}

# ---- raw-value-leak detection -------------------------------------------------------------------
# Word-boundary match for the five leak words, so a real word that merely CONTAINS one of them
# (e.g. "información" contains "inf") never matches -- \b requires a non-word character on both
# sides, and none of these five ever sits at a word boundary inside a real Spanish or English
# sentence this app renders. No allow-list was needed in practice (see the slice's ledger entry).
_LEAK_WORDS_RE = re.compile(r"\b(None|nan|NaN|inf|Traceback|undefined)\b")
_LEAK_LITERALS = ("{{", "}}", "{%", "[]", "{}")
_POLYLINE_RE = re.compile(r'<polyline\b[^>]*\bpoints="([^"]*)"')


def _leaks_in(text: str, is_html: bool) -> list[str]:
    """Word-boundary leak words apply to every response (a "NaN" could leak into the JSON export
    too, if a computed float ever went bad). The four punctuation literals and the polyline check
    are Jinja/SVG-leak signals and apply only to rendered HTML -- an empty list or dict is a
    perfectly ordinary JSON value on /privacidad/exportar, and "}}" is plain JavaScript syntax in
    /sw.js's own body, neither a leak."""
    found = [m.group(1) for m in _LEAK_WORDS_RE.finditer(text)]
    if not is_html:
        return found
    found += [lit for lit in _LEAK_LITERALS if lit in text]
    bad_polylines = [m.group(1) for m in _POLYLINE_RE.finditer(text)
                      if len([p for p in m.group(1).strip().split() if p]) < 2]
    if bad_polylines:
        found.append(f"polyline<2pts:{bad_polylines}")
    return found


def _reset_db(tc: unittest.TestCase):
    orig = config.DB_PATH
    tc.addCleanup(lambda: setattr(config, "DB_PATH", orig))
    tc.addCleanup(web.app.dependency_overrides.clear)
    config.DB_PATH = Path(tempfile.mkdtemp(dir=TMP)) / "vacios.db"
    conn = db.connect()
    tc.addCleanup(conn.close)
    db.ensure_ready(conn)
    return conn


def _mk_person(conn, lang: str, name: str) -> int:
    cur = conn.execute(
        "INSERT INTO person (display_name, timezone, language) VALUES (?, 'America/Bogota', ?)", (name, lang))
    return cur.lastrowid


def _use_or_make(conn, lang: str, name: str, pid: int | None) -> int:
    """BODY-ESTADOS-VACIOS-3: a hosted sweep signs a person in first (Cuenta Duna's own flow
    creates the row) and passes that `pid` here instead of letting this seed create a new one --
    the row exists already, so only its language needs setting."""
    if pid is not None:
        conn.execute("UPDATE person SET language = ? WHERE id = ?", (lang, pid))
        return pid
    return _mk_person(conn, lang, name)


def _seed_practica(conn, person_id: int) -> int:
    """BODY-HISTORIA-VIDA-2-R: one practice per state, however sparse -- practicas.estado itself
    returns an honest "no data yet" dict rather than None for a practice with zero matching days
    (its own ruling), so /history/practica/{practica_id} is seeded with a real id in every state
    instead of being skipped, the same way _full_day/goals.propose already give every other
    parametrised route a real id to exercise."""
    return practicas.crear(conn, person_id, "ZZ-PRACTICA", "actividad", {"tipos": ["running"]})


def _full_day(conn, person_id: int, day: str) -> None:
    for key in _FULL_METRIC_KEYS:
        db.set_metric(conn, day, key, _INVENTED[key], "garmin", person_id)
    conn.execute(
        "INSERT INTO sleep_session (person_id, day, start_local, end_local) VALUES (?, ?, ?, ?)",
        (person_id, day, f"{day}T23:05:00", f"{day}T06:50:00"))
    conn.execute(
        "INSERT INTO activity (person_id, source_id, day, start_local, type, name, duration_s, "
        "distance_m, avg_hr, max_hr, calories, source) VALUES (?, ?, ?, ?, 'walking', NULL, 1200, "
        "2000, 100, 115, 150, 'garmin')",
        (person_id, f"{day}-1", day, f"{day}T18:00:00"))


# ---- A: brand new -- a person row only ----------------------------------------------------------
def _seed_A(conn, lang: str, pid: int | None = None) -> dict:
    pid = _use_or_make(conn, lang, "A", pid)
    practica_id = _seed_practica(conn, pid)
    conn.commit()
    return {"person_id": pid, "days": [TODAY.isoformat()], "goal_ids": [], "experiment_ids": [], "turnos_on": False,
            "entreno": [(TODAY.isoformat(), None)], "practica_ids": [practica_id]}


# ---- B: one day of data, today, every metric a watch can send -------------------------------
def _seed_B(conn, lang: str, pid: int | None = None) -> dict:
    pid = _use_or_make(conn, lang, "B", pid)
    day = TODAY.isoformat()
    _full_day(conn, pid, day)
    practica_id = _seed_practica(conn, pid)
    conn.commit()
    return {"person_id": pid, "days": [day], "goal_ids": [], "experiment_ids": [], "turnos_on": False,
            "entreno": [(day, f"{day}-1")],  # the one activity _full_day inserts
            "practica_ids": [practica_id]}


# ---- C: 20 days with ONLY sleep -- a watch/setting that sends some metrics but not others -------
def _seed_C(conn, lang: str, pid: int | None = None) -> dict:
    pid = _use_or_make(conn, lang, "C", pid)
    days = [(TODAY - timedelta(19 - i)).isoformat() for i in range(20)]
    for i, day in enumerate(days):
        db.set_metric(conn, day, "sleep_minutes", 400 + i, "garmin", pid)
    practica_id = _seed_practica(conn, pid)
    conn.commit()
    return {"person_id": pid, "days": [days[0], days[-1]], "goal_ids": [], "experiment_ids": [], "turnos_on": False,
            "entreno": [(days[0], None), (days[-1], None)], "practica_ids": [practica_id]}


# ---- D: trabaja_turnos = yes, zero shift rows, zero metrics (the honest "sin_datos_reloj" path) -
def _seed_D(conn, lang: str, pid: int | None = None) -> dict:
    pid = _use_or_make(conn, lang, "D", pid)
    db.set_trabaja_turnos(conn, True, pid)
    practica_id = _seed_practica(conn, pid)
    conn.commit()
    return {"person_id": pid, "days": [TODAY.isoformat()], "goal_ids": [], "experiment_ids": [], "turnos_on": True,
            "entreno": [(TODAY.isoformat(), None)], "practica_ids": [practica_id]}


# ---- D2: one night block, trabaja_turnos = yes, no watch data at all (before or after) -----------
def _seed_D2(conn, lang: str, pid: int | None = None) -> dict:
    pid = _use_or_make(conn, lang, "D2", pid)
    db.set_trabaja_turnos(conn, True, pid)
    start = TODAY - timedelta(6)
    for i in range(3):
        d = (start + timedelta(i)).isoformat()
        nd = (start + timedelta(i + 1)).isoformat()
        conn.execute(
            "INSERT INTO shift (person_id, day, kind, code, start_local, end_local, source) "
            "VALUES (?, ?, 'night', 'N', ?, ?, 'manual')",
            (pid, d, f"{d}T22:00:00", f"{nd}T06:00:00"))
    after_day = (start + timedelta(3)).isoformat()
    practica_id = _seed_practica(conn, pid)
    conn.commit()
    return {"person_id": pid, "days": [start.isoformat(), after_day], "goal_ids": [], "experiment_ids": [],
            "turnos_on": True, "entreno": [(start.isoformat(), None), (after_day, None)],
            "practica_ids": [practica_id]}


# ---- E: an active metric goal on a metric with no data at all, a habit goal with zero checks ----
def _seed_E(conn, lang: str, pid: int | None = None) -> dict:
    pid = _use_or_make(conn, lang, "E", pid)
    today_iso = TODAY.isoformat()
    deadline = (TODAY + timedelta(60)).isoformat()
    gid_metric = goals.propose(conn, pid, "ZZE-METRIC", today_iso, kind="metric", metric_key="vo2max",
                               direction="raise", target_value=50.0, baseline_value=40.0, deadline=deadline)
    goals.activate(conn, gid_metric)
    gid_habit = goals.propose(conn, pid, "ZZE-HABIT-GOAL", today_iso, kind="milestone", deadline=deadline)
    goals.activate(conn, gid_habit)
    goals.add_habit(conn, gid_habit, "ZZE-HABIT", {"per": "week", "times": 1})
    practica_id = _seed_practica(conn, pid)
    conn.commit()
    return {"person_id": pid, "days": [today_iso], "goal_ids": [gid_metric, gid_habit], "experiment_ids": [],
            "turnos_on": False, "entreno": [(today_iso, None)], "practica_ids": [practica_id]}


# ---- F: data only in the past -- the last day is 40 days ago, the watch stopped syncing ---------
def _seed_F(conn, lang: str, pid: int | None = None) -> dict:
    pid = _use_or_make(conn, lang, "F", pid)
    last_day = TODAY - timedelta(40)
    for i in range(10):
        _full_day(conn, pid, (last_day - timedelta(9 - i)).isoformat())
    practica_id = _seed_practica(conn, pid)
    conn.commit()
    return {"person_id": pid, "days": [last_day.isoformat(), TODAY.isoformat()], "goal_ids": [],
            "experiment_ids": [], "turnos_on": False,
            # last_day got a _full_day activity (the loop's own i=9 case); TODAY -- the watch's gap
            # -- never got one, so the detail route must 404 honestly there, not be exempted.
            "entreno": [(last_day.isoformat(), f"{last_day.isoformat()}-1"), (TODAY.isoformat(), None)],
            "practica_ids": [practica_id]}


STATES = {"A": _seed_A, "B": _seed_B, "C": _seed_C, "D": _seed_D, "D2": _seed_D2, "E": _seed_E, "F": _seed_F}
LANGS = ("es", "en")


def _expected_statuses(path: str, turnos_on: bool) -> set:
    if path == "/admin/usage/daily":
        # BODY_ADMIN_TOKEN is never set in this sweep's env (ORCH-CARLOS-DELEGATES-TIER-1-1:
        # with no token configured, the route is closed and never open) -- 503, whoever is
        # signed in, before the route even looks at the person.
        return {503}
    if path in _ALWAYS_404_LOCAL:
        return {404}
    if path in _ALWAYS_REDIRECT:
        return {303}
    if path in _TURNOS_GATED:
        return {200} if turnos_on else {404}
    return {200}


def _paths_for(route_path: str, ids: dict):
    """Returns plain path strings, exactly as before (tests/test_accesibilidad.py imports this
    same function and still expects that shape). The one new branch only fires when the caller's
    `ids` actually carries "entreno" (every tests/test_estados_vacios.py state does, after this
    slice); a caller with no such key -- test_accesibilidad.py's own `_seed_populated` -- falls
    through to the plain "{day}" branch exactly as it always has, leaving "{source_id}" un-
    substituted (still a 404, never a crash)."""
    if route_path in _SKIPPED_PARAM_ROUTES:
        return []
    if "{region}" in route_path:
        # BODY-MUSCULO-DETALLE-1: "pecho" is always one of anatomia.REGIONES' 19 muscle keys,
        # whatever the person's own state -- the route's own 200 path, every state.
        return [route_path.replace("{region}", "pecho")]
    if "{day}" in route_path and "{source_id}" in route_path and "entreno" in ids:
        out = []
        for day, source_id in ids["entreno"]:
            sid = source_id if source_id is not None else "sin-actividad"
            out.append(route_path.replace("{day}", day).replace("{source_id}", sid))
        return out
    if "{day}" in route_path:
        return [route_path.replace("{day}", d) for d in ids["days"]]
    if "{goal_id}" in route_path:
        return [route_path.replace("{goal_id}", str(g)) for g in ids["goal_ids"]]
    if "{experiment_id}" in route_path:
        return [route_path.replace("{experiment_id}", str(e)) for e in ids.get("experiment_ids", [])]
    if "{practica_id}" in route_path:
        return [route_path.replace("{practica_id}", str(p)) for p in ids.get("practica_ids", [])]
    return [route_path]


def _entreno_expected(route_path: str, path: str, ids: dict) -> int | None:
    """None for every route but the per-session detail one (its status stays
    `_expected_statuses`'s call, unchanged); for that one, 200 when `path`'s own source_id is a
    real activity, the route's own honest 404 when it is the "no such activity" placeholder --
    looked up from the exact same `ids["entreno"]` pairs `_paths_for` built `path` from above."""
    if "{day}" not in route_path or "{source_id}" not in route_path or "entreno" not in ids:
        return None
    for day, source_id in ids["entreno"]:
        sid = source_id if source_id is not None else "sin-actividad"
        if route_path.replace("{day}", day).replace("{source_id}", sid) == path:
            return 200 if source_id is not None else 404
    return None


class EstadosVaciosTest(unittest.TestCase):
    def setUp(self):
        self.conn = _reset_db(self)

    def test_every_sparse_state_sweeps_clean(self):
        get_routes = [r for r in rutas_planas(web.app.routes) if "GET" in getattr(r, "methods", ())]
        self.assertGreater(len(get_routes), 20)

        defects = []
        swept = 0
        home_results = []

        for state_key, seed_fn in STATES.items():
            for lang in LANGS:
                ids = seed_fn(self.conn, lang)
                person_id = ids["person_id"]
                web.app.dependency_overrides[identity.current_person_id] = (lambda pid=person_id: pid)
                for route in get_routes:
                    for path in _paths_for(route.path, ids):
                        swept += 1
                        label = f"{state_key}/{lang} GET {path}"
                        try:
                            r = client.get(path)
                        except Exception as e:
                            defects.append((label, "exception", f"{type(e).__name__}: {e}"))
                            continue
                        if path == "/":
                            home_results.append((state_key, lang, r.status_code))
                        override = _entreno_expected(route.path, path, ids)
                        if override is not None:
                            expected = {override}
                        else:
                            expected = _expected_statuses(route.path, ids["turnos_on"])
                        if r.status_code == 500:
                            defects.append((label, "500", r.text[:300]))
                            continue
                        if r.status_code not in expected:
                            defects.append((label, "unexpected-status",
                                           f"got {r.status_code}, expected one of {expected}"))
                            continue
                        if r.status_code == 200:
                            is_html = "text/html" in r.headers.get("content-type", "")
                            leaks = _leaks_in(r.text, is_html)
                            if leaks:
                                defects.append((label, "leak", repr(leaks)))
                web.app.dependency_overrides.pop(identity.current_person_id, None)

        self.assertEqual(defects, [], "defect(s) found by the sparse-state sweep:\n" +
                         "\n".join(f"  {label}: {kind} -- {detail}" for label, kind, detail in defects))

        # Non-vacuous: every one of the 7 states x 2 languages reached "/" with 200.
        self.assertEqual(len(home_results), len(STATES) * len(LANGS))
        for state_key, lang, code in home_results:
            self.assertEqual(code, 200, f"{state_key}/{lang} GET / -> {code}")
        self.assertGreater(swept, 150, "sweep covered too few (route, state, language) calls to be a real guard")


if __name__ == "__main__":
    unittest.main()
