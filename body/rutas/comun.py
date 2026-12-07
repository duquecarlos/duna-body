"""Shared request plumbing every route module needs (BODY-WEB-ESTRUCTURA-1): the Jinja
environment, the one-connection-per-request pattern, and the handful of module-level helpers two
or more route domains call. Never imports body.web -- web.py imports this module, and every
other route module reaches these names as comun.X, never through a from-import (a from-import
copies the binding, and a test's patch on this module would then miss it).

BODY-WEB-ESTRUCTURA-1-M: comun configures its own Jinja globals and the one contextvar they need,
once, when this module is imported -- never from body/web.py, which would re-run on every
throwaway re-import of body.web (tests/test_env_local_1.py's ImportarWebTest) and risk closing
over a second, separate copy of a name this module already owns. web.py's middleware sets and
resets `comun._RUTA_ACTUAL`; nothing else outside this module touches it.

BODY-WEB-ESTRUCTURA-7 gave this module its own `router` for the one route that belonged with its
own data rather than with any screen (`/sw.js`, next to the STATIC_HASH it serves) -- moved out
again in BODY-WEB-ESTRUCTURA-8 to body/rutas/pwa.py: plumbing should not itself hold a route.
_latest_day / _sync_status_text stay here, each read by two or more of Hoy, Día, Tendencias and
Turnos. TREND_KEYS / TREND_GROUPS move on from here too, re-exported under the same names from
body/catalogo_tendencias.py (BODY-AGENTE-TENDENCIAS-CATALOGO-1) -- that module holds no route, so
the assistant (body/agente/herramientas.py) can read the same catalogue without importing a route
module.
"""
from __future__ import annotations

import contextvars
import hashlib
import html
import json
import os
from datetime import date, datetime
from functools import wraps
from pathlib import Path
from urllib.parse import parse_qs
from zoneinfo import ZoneInfo

from fastapi import Request
from fastapi.responses import HTMLResponse
from jinja2 import Environment, FileSystemLoader, select_autoescape
from markupsafe import Markup

from .. import config, cuenta, db, demo, duna_menu, fechas, garmin_cuenta, giro, history, sistemas, tutoriales
from ..agente import cliente as agente_cliente
from ..catalogo_tendencias import TREND_GROUPS, TREND_KEYS
from ..i18n import T

HERE = Path(__file__).parent.parent

env = Environment(loader=FileSystemLoader(HERE / "templates"), autoescape=select_autoescape())

# ---- Current request path, for base.html's one in-context "¿Cómo se hace?" helper (tutoriales-v1
# section 5.2, decision 3) -- set from the raw ASGI path before routing, so no screen template
# needs to pass its own copy down to the shared base template.
_RUTA_ACTUAL: contextvars.ContextVar[str] = contextvars.ContextVar("_ruta_actual", default="")


def _static_hash(directory: Path) -> str:
    """sha256 over every file under `directory` (sorted relative path + bytes), first 10 hex chars --
    changes whenever any static file's content changes, so a cache keyed on it never goes stale."""
    h = hashlib.sha256()
    for p in sorted(directory.rglob("*")):
        if p.is_file():
            h.update(str(p.relative_to(directory)).replace("\\", "/").encode())
            h.update(p.read_bytes())
    return h.hexdigest()[:10]


STATIC_HASH = _static_hash(HERE / "static")


def static_url(path: str) -> str:
    return f"/static/{path}?v={STATIC_HASH}"


ANCLA_MAX_ATRASO_DIAS = 2


def construir_sistemas_texto(t: T, conn, person_id: int, today_local, capas_ids: list[str], *,
                              historia: bool = False) -> dict:
    """BODY-GIRO-SISTEMAS-1 ruling 2/4: one bounded read (sistemas.leer -- a handful of statements
    regardless of how many of the three windows or four systems a caller needs) plus pure
    per-window math, shared by every screen that lights a system layer -- Hoy (all four),
    Tendencias (corazon, pulmones) and Turnos (nervios). Returns {"nivel": {"7": {...}, "30":
    {...}, "90": {...}}, "lectura": {...same shape...}, "fuente": {capa: str}} -- `fuente` has no
    window split, a system's own source line being the same at every window. Each of `nivel`'s and
    `lectura`'s three window dicts is capa -> scalar, never capa -> {nested dict}: giro_ctx_base
    unpacks these into the template's own flat, per-field script tags (test_avatar3d.py's flat-
    blob rule -- a capa -> {dict} blob's own closing braces produce a legitimate but
    indistinguishable-from-a-bug "}}" the page's bare-literal sweep then trips on). Restricted to
    whichever of `capas_ids` is one of giro.CAPAS_SISTEMA -- a screen that shows none (none does
    today, but a future screen might) costs no read at all.

    BODY-GIRO-SISTEMAS-VENTANA-WIRING-1 ruling 1: a window's own `lectura` entry for a system
    carries `giro.sin_datos_texto(t, resultado)` -- the marked-days reason -- instead of staying
    `None` when that system's result has no level (`sistemas.calcular`'s own `motivo ==
    "marcados"`); any other gap (no watch data at all, or too little data to even check marked
    days) keeps `None` there, same as before this ruling.

    BODY-TENDENCIAS-COHERENCIA-1-M: the anchor this reads `sistemas.leer` for is `_latest_day`'s
    own ONE anchor (the person's latest day with any watch data, never later than `today_local`)
    only while it is at most `ANCLA_MAX_ATRASO_DIAS` days stale; a watch that stopped longer ago
    than that anchors on `today_local` itself instead, so every window's own floor answers with
    the honest "no data" gap rather than naming genuinely old data "the last 7 days" under a
    figure that still reads as current. `historia` (Tendencias' own r=all/month figure reading),
    when True, computes the 30-day window against the person's whole history before it instead of
    the ranged `max(30,30)`-days-before reference (`sistemas.calcular_todas_ventanas`'s own
    `historia_en=30`) -- never set by Hoy's or Turnos' own call, whose periodo control stays the
    ranged reference at every window."""
    capas_sistema = [c for c in capas_ids if c in giro.CAPAS_SISTEMA]
    if not capas_sistema:
        return {"nivel": {"7": {}, "30": {}, "90": {}}, "lectura": {"7": {}, "30": {}, "90": {}}, "fuente": {}}
    latest = _latest_day(conn, person_id, today_local)
    if latest is not None and (today_local - date.fromisoformat(latest)).days <= ANCLA_MAX_ATRASO_DIAS:
        ancla = latest
    else:
        ancla = today_local.isoformat()
    datos = sistemas.leer(conn, person_id, ancla)
    por_ventana = sistemas.calcular_todas_ventanas(datos, capas_sistema, historia_en=30 if historia else None)
    nivel = {str(dias): {capa: resultado["nivel"] for capa, resultado in por_capa.items()}
              for dias, por_capa in por_ventana.items()}
    lectura = {str(dias): {capa: (giro.sin_datos_texto(t, resultado) if resultado.get("motivo") == "marcados"
                                   else giro.lectura_sistema(t, resultado))
                            for capa, resultado in por_capa.items()}
               for dias, por_capa in por_ventana.items()}
    fuente = {capa: giro.fuente_sistema(t, capa) for capa in capas_sistema}
    return {"nivel": nivel, "lectura": lectura, "fuente": fuente}


def giro_ctx_base(t: T, capas_ids: list[str], *, periodo_control: bool = True,
                   periodo_inicial: str | None = None, sistemas_texto: dict[str, dict] | None = None) -> dict:
    """BODY-GIRO-SOLO-3D-2: the shape every screen's own 3D spin context carries, restricted to
    `capas_ids` (Hoy's own full `list(giro.CAPAS)`, Tendencias' and Turnos' own narrower subset --
    only the layers that screen's retired 2D figure actually showed). `estados`/`ventana_30/90`
    read as "no_medido"/"sin_datos" everywhere (`giro.construir_estados({})`) and `objetivo`/
    `lesion` as None -- true for every screen but Hoy, whose own `_giro_ctx` (body/rutas/hoy.py)
    overlays its real training model on top of this base dict, never a second copy of its shape.

    BODY-TENDENCIAS-ARREGLO-1 ruling 4: `periodo_control` (default True, Hoy's and Turnos' own
    unchanged behaviour) tells `_cuerpo_vista.html` whether to render the figure's own giro-periodo-
    seg row at all -- Tendencias passes False, since its own page-level range row is already THE
    control (two filter rows for the same three days was the duplicate Carlos saw). `periodo_inicial`,
    when given, is the window Tendencias' own `r` picked, read by giro.js off a data attribute
    instead of the person's stored localStorage pick -- that pick is Hoy/Turnos' own and must never
    leak into a page with no control of its own to set it.

    BODY-GIRO-SISTEMAS-1 ruling 2/3/4: `sistemas_texto` (`construir_sistemas_texto`'s own return,
    or None for the three screens -- today none -- that show no system layer) is unpacked here
    into flat, per-field keys -- `sistemas_nivel[_30/_90]` (capa -> float|None) and
    `sistemas_lectura[_30/_90]` (capa -> str|None) per window, `sistemas_fuente` (capa -> str,
    window-independent) and the single fixed `sistemas_sin_datos_texto` once for the whole figure
    -- never one capa -> {nested dict} blob (test_avatar3d.py's flat-blob rule: a nested blob's
    own closing braces produce a legitimate but indistinguishable-from-a-bug "}}" the page's
    bare-literal sweep then trips on). `rutas_mascaras_sistema` is empty for a capa not in
    giro.CAPAS_SISTEMA (muscle, piel): masks load lazily, on that layer's first choice, same as a
    layer's frames (ruling 1).

    BODY-GIRO-IMAGENES-1 ruling 0/2: `rutas_imagenes_estado` is the render seam's own manifest
    (giro.IMAGENES_ESTADO), restricted to `capas_ids` the same way `rutas_mascaras_sistema` is --
    one more flat blob, keyed "capa|estado|NN" (a tuple cannot be a JSON object key).

    BODY-GIRO-FLUIDO-1 ruling 2: `ruta_pintor` is `body/static/giro_pintor.js`'s own static_url --
    the ONE place that builds this URL, so it carries STATIC_HASH's `?v=` like every other script.
    _cuerpo_vista.html loads that same file twice: once as a plain `<script>` (its own window.
    GiroPintor export, the main-thread fallback giro.js calls directly) and once passed down here
    as data, for giro.js to build that same file's own Worker from -- never a URL giro.js builds
    by hand."""
    rutas_capas = {c: [static_url(f"giro/{giro.nombre_cuadro(c, i)}") for i in range(giro.N_VISTAS)]
                   for c in capas_ids}
    rutas_mascaras = [static_url(f"giro/{giro.nombre_mascara(i)}") for i in range(giro.N_VISTAS)]
    rutas_mascaras_sistema = {c: [static_url(f"giro/{giro.nombre_mascara_sistema(c, i)}") for i in range(giro.N_VISTAS)]
                              for c in capas_ids if c in giro.CAPAS_SISTEMA}
    # BODY-GIRO-IMAGENES-1 ruling 0/2: the painted state images' own manifest, restricted to the
    # layers this screen actually offers (the muscle layer "giro", and whichever systems are in
    # `capas_ids`) -- one more flat blob, "capa|estado|NN" -> url, never a nested capa -> {dict}
    # (test_avatar3d.py's flat-blob rule). giro.js loads each one lazily, on the view it is about
    # to paint, never eagerly for every view (ruling 3 -- the art is 12.8 MB in all).
    capas_con_imagenes = [c for c in capas_ids if c == "giro" or c in giro.CAPAS_SISTEMA]
    rutas_imagenes_estado = {f"{capa}|{estado}|{i:02d}": static_url(f"giro/{ruta}")
                              for (capa, estado, i), ruta in giro.IMAGENES_ESTADO.items()
                              if capa in capas_con_imagenes}
    sistemas_texto = sistemas_texto or {"nivel": {"7": {}, "30": {}, "90": {}},
                                         "lectura": {"7": {}, "30": {}, "90": {}}, "fuente": {}}
    return {"capas_ids": capas_ids, "capas_label": giro.etiquetas_capas(t),
            "estados": giro.construir_estados({}), "colores": giro.COLORES,
            "nombres": giro.etiquetas_regiones(t), "estados_texto": giro.etiquetas_estado(t),
            "objetivo": None, "lesion": None,
            "lesion_leyenda_texto": giro.etiqueta_leyenda_lesion(t),
            "lesion_detalle_texto": giro.etiqueta_detalle_lesion(t),
            "vistas_texto": giro.vistas_texto(t),
            "rutas_capas": rutas_capas, "rutas_mascaras": rutas_mascaras,
            "rutas_mascaras_sistema": rutas_mascaras_sistema,
            "rutas_imagenes_estado": rutas_imagenes_estado,
            "ventana_30": giro.construir_estados({}), "ventana_90": giro.construir_estados({}),
            "periodo_aria": giro.etiqueta_periodo_aria(t), "periodo_caption": giro.etiqueta_periodo_caption(t),
            "periodo_control": periodo_control, "periodo_inicial": periodo_inicial,
            "sistemas_nivel": sistemas_texto["nivel"]["7"], "sistemas_nivel_30": sistemas_texto["nivel"]["30"],
            "sistemas_nivel_90": sistemas_texto["nivel"]["90"],
            "sistemas_lectura": sistemas_texto["lectura"]["7"], "sistemas_lectura_30": sistemas_texto["lectura"]["30"],
            "sistemas_lectura_90": sistemas_texto["lectura"]["90"],
            "sistemas_fuente": sistemas_texto["fuente"],
            "sistemas_sin_datos_texto": giro.sin_datos_texto(t) if any(c in giro.CAPAS_SISTEMA for c in capas_ids) else None,
            "piel_linea": giro.linea_piel(t) if "piel" in capas_ids else None,
            "ruta_pintor": static_url("giro_pintor.js")}


def es_demo() -> bool:
    """BODY-DEMO-MODO-MARCA-1: whether the database this process serves lives in a demo home --
    one body/demo.py seeded, marked by the same MARKER_NAME file demo.py itself checks for and
    refuses to overwrite a real home with (body/demo.py's `_forbidden_home`). A filesystem stat,
    never a database read, so it costs no route a single statement (tests/test_rendimiento.py's
    ceilings), and is re-checked on every call rather than cached, so a home seeded while the
    server is already running is marked on its very next request."""
    return (config.DB_PATH.parent / demo.MARKER_NAME).exists()


def _duna_menu_filas() -> list[dict] | None:
    """Jinja global (ORCH-CARLOS-DELEGATES-TIER-1-1 ruling 4): the "Duna ▾" menu's rows for the
    CURRENT request's own person -- None when there is nothing to show (not hosted, or no person
    yet). Reads no statement of its own: `person` is the dict `_ctx()` already fetched."""
    if not cuenta.hosted():
        return None
    person = _PERSON_ACTUAL.get()
    if person is None:
        return None
    claim_raw = person.get("duna_productos")
    claim = json.loads(claim_raw) if claim_raw else None
    lista = duna_menu.obtener_lista_productos(cuenta.issuer())
    return duna_menu.construir_filas(claim, lista, duna_menu.CLIENT_ID_BODY, cuenta.issuer())


env.globals["static_url"] = static_url
env.globals["hosted"] = cuenta.hosted
env.globals["es_demo"] = es_demo
env.globals["duna_menu_filas"] = _duna_menu_filas
env.globals["duna_cuenta_url"] = lambda: f"{cuenta.issuer()}/"
env.globals["asistente_configurado"] = lambda: agente_cliente.proveedor_configurado() is not None
env.globals["voz_configurada"] = agente_cliente.voz_configurada
env.globals["voz_nota_gemini"] = lambda: _voz_nota_gemini()
env.globals["tarea_en_contexto"] = lambda: tutoriales.tarea_en_ruta(_RUTA_ACTUAL.get())
# BODY-HISTORIA-VIDA-3 ruling 5: base.html's language switch posts back to the page the person is
# actually on -- the raw ASGI path _RUTA_ACTUAL already carries (web.py's middleware sets it from
# `scope["path"]`, the concrete path, never a route template), not a per-tab root. Path only, no
# query string; ajustes.py's own same-site check on `volver` is unchanged by this.
env.globals["ruta_actual"] = lambda: _RUTA_ACTUAL.get()


# BODY-CONEXIONES-CERRADAS-1: _ctx() opens one connection per route call and stores it here so a
# route that calls _ctx() more than once (an early-return branch, then a fallback) still leaves
# exactly one connection to close. The close itself happens in _cierra_conexion[_async] below, which
# wraps the route function directly rather than a middleware or a separate FastAPI dependency --
# sqlite3 connections are thread-affine, and either of those could run its cleanup on a different
# worker thread than the one that opened the connection.
_REQUEST_CONN: contextvars.ContextVar = contextvars.ContextVar("_request_conn", default=None)

# BODY-AGENTE-VOZ-1: the current request's own person dict, set by _ctx() below -- so base.html's
# `voz_nota_gemini()` global (ruling 2's "chosen provider" line) can read the person's OWN stored
# provider choice without every route that extends base.html passing it down separately. None on a
# page whose route never called _ctx() (nothing to read database state for): the note stays hidden,
# same "never crashes" choice `asistente_configurado()` already makes for the env-only case.
_PERSON_ACTUAL: contextvars.ContextVar = contextvars.ContextVar("_person_actual", default=None)


def _ctx(person_id: int) -> tuple:
    conn = _REQUEST_CONN.get()
    if conn is None:
        conn = db.connect()
        db.ensure_ready(conn)
        _REQUEST_CONN.set(conn)
    person = db.person(conn, person_id)
    _PERSON_ACTUAL.set(person)
    return conn, person, T(person.get("language", "es"))


def _voz_nota_gemini() -> bool:
    """BODY-AGENTE-VOZ-1 ruling 2: true only while the person's OWN chosen chat provider is
    configured and is not Gemini -- demo mode never shows it (its voice answer is the demo's own
    fixed sentence, not really Gemini) and a page with no open connection shows nothing rather than
    guess."""
    conn = _REQUEST_CONN.get()
    person = _PERSON_ACTUAL.get()
    if conn is None or person is None:
        return False
    if os.environ.get("BODY_AGENTE_PROVEEDOR", agente_cliente.PROVEEDOR_DEFAULT) == "demo":
        return False
    disponibles = agente_cliente.proveedores_configurados()
    elegido = agente_cliente.nombre_elegido(disponibles, conn, person["id"])
    return elegido is not None and elegido != "gemini"


def _cierra_conexion(fn):
    """Decorates a sync route that calls _ctx(): closes whichever connection it opened, once the
    route function returns, in the same thread that opened it."""
    @wraps(fn)
    def wrapper(*args, **kwargs):
        token = _REQUEST_CONN.set(None)
        try:
            return fn(*args, **kwargs)
        finally:
            conn = _REQUEST_CONN.get()
            if conn is not None:
                conn.close()
            _REQUEST_CONN.reset(token)
    return wrapper


def _cierra_conexion_async(fn):
    """Same as _cierra_conexion, for an `async def` route."""
    @wraps(fn)
    async def wrapper(*args, **kwargs):
        token = _REQUEST_CONN.set(None)
        try:
            return await fn(*args, **kwargs)
        finally:
            conn = _REQUEST_CONN.get()
            if conn is not None:
                conn.close()
            _REQUEST_CONN.reset(token)
    return wrapper


def _render(name: str, **kw) -> HTMLResponse:
    return HTMLResponse(env.get_template(name).render(**kw))


def _ancla(id_destino: str) -> str:
    """ORCH-CARLOS-DELEGATES-TIER-1-1 ruling 3: a result redirect's own fragment suffix, so the
    person lands back on the card or result block that just changed rather than at the top of the
    page or wherever they tapped from -- used by Día's own pain-card POST and Turnos' own
    confirm-all/undo POSTs (BODY-WEB-ESTRUCTURA-1: called by two or more route domains, so it
    lives here). Each caller appends this to its OWN redirect target, inside the SAME f-string
    (tests/test_seguridad.py's guard (f) reads a RedirectResponse target's leading literal prefix
    to prove it is never request-controlled; `id_destino` is always a hardcoded id, never from the
    request, but the guard cannot see that through a function call -- folding it into the same
    literal f-string it already trusts keeps every result redirect provably safe without a new
    allow-list entry)."""
    return f"#{id_destino}"


def _short_date(t: T, d: date) -> str:
    """19 jun 2024 style: day, abbreviated month, year -- no weekday, unlike t.long_date. Shared by
    two or more route domains (BODY-WEB-ESTRUCTURA-2), so it lives here rather than with any one."""
    return f"{d.day} {t('date.months')[d.month - 1][:3]} {d.year}"


def _week_letters(t: T) -> list[str]:
    """Monday-first weekday initials, read off t('date.days_letter') -- its own catalog entry per
    language, not a slice of t('date.days') (BODY-DIA-LETRA-1: slicing names left Spanish martes
    and miércoles both reading "M"; a language decides its own initials, e.g. miércoles as "X").
    Shared by the habit week strip (metas.py _week_strip) and the practice day grid header
    (historial.py)."""
    return t("date.days_letter")


UNITS = {"bpm": "unit.bpm", "ms": "unit.ms", "pts": "unit.pts", "steps": "unit.steps", "kcal": "unit.kcal",
         "brpm": "unit.brpm", "ml/kg/min": "unit.ml_kg_min", "years": "unit.years", "%": "unit.percent",
         "of5": "unit.of5"}
OF_100 = {"readiness", "stress_avg", "body_battery_high", "body_battery_low", "body_battery_wake", "sleep_score"}


def _is_minutes(key: str) -> bool:
    """BODY-DESPLAZAMIENTO-3-M fix 3: reads the SAME dict history.es_minutos is built from
    (history._UNIT_BY_KEY, itself read off db.METRIC_DEFS' declared unit once at import time) --
    never a second, independent key-spelling heuristic. Not written as `return
    history.es_minutos(key)`: tests/test_guardia_parches.py's NoShimFunctionGuardTest refuses a
    top-level route-module function that only forwards to another module's function by name, the
    same failure mode as a patch on the real owner missing a route written through a wrapper."""
    return history._UNIT_BY_KEY.get(key) == "min"


def _decimales(key: str) -> int:
    """BODY-MEDIDA-PESO-1-M2: how many decimals `key`'s own figure shows, read from
    db.DECIMALES_MEDIDA -- 0 (today's behaviour) for every key not listed there."""
    return db.DECIMALES_MEDIDA.get(key, 0)


def _value(t: T, key: str, v) -> str:
    if v is None:
        return "—"
    return t.minutes(v) if _is_minutes(key) else t.num(v, _decimales(key))


def _unit(t: T, d: dict) -> str:
    if d["key"] in OF_100:
        return t("unit.of100")
    if _is_minutes(d["key"]):
        return ""
    return t(UNITS[d["unit"]]) if d["unit"] in UNITS else d["unit"]


def _fig_unit(t: T, key: str, v, defs: dict) -> str:
    """BODY-WEB-ESTRUCTURA-4: moved here with _value/_unit/_is_minutes/UNITS/OF_100 -- called by
    two or more domains still in web.py (goals, history/trends) as well as by the asistente domain
    moved out in this slice, so two-or-more-domains puts the whole cluster in comun.py."""
    val = _value(t, key, v)
    if val == "—":
        return val
    u = _unit(t, defs[key])
    return f"{val} {u}" if u else val


def _defs(conn) -> dict[str, dict]:
    """BODY-WEB-ESTRUCTURA-4: the canonical definition, reached everywhere as comun._defs(conn)."""
    return {r["key"]: dict(r) for r in conn.execute("SELECT * FROM metric_def ORDER BY rowid")}


def _es_extra_metric(key: str) -> bool:
    """Whether `key` lives behind "Ver todas las medidas" on Tendencias -- called from Día
    (body/rutas/hoy.py's _tendencias_href) and from Turnos (body/rutas/turnos.py's
    _turnos_filas), so it lives here rather than with either (BODY-WEB-ESTRUCTURA-6)."""
    return any(key in keys for _, keys in TREND_GROUPS)


def _latest_day(conn, person_id: int, today_local: date | None = None) -> str | None:
    """BODY-WEB-ESTRUCTURA-7: called from Hoy's today() and from Tendencias' trends(), so it lives
    here rather than with either.

    BODY-TENDENCIAS-COHERENCIA-1 ruling 1: the ONE anchor every reader of this person's data now
    shares -- the latest day with any watch data, never later than `today_local` when given (a
    future-dated row could otherwise push every window's own end past the day the person is
    actually looking from). None stays None (no data at all is still "no data", never silently
    read as today) -- `today_local` only ever caps a REAL latest day, it never invents one.
    `today_local` is optional and defaults to None (this function's own behaviour before this
    ruling) for the two callers (garmin.py) that only ever use the result as a day to resync from,
    never as a window's own anchor."""
    days = db.days_with_data(conn, person_id)
    latest = days[0] if days else None
    if latest is None or today_local is None:
        return latest
    hoy = today_local.isoformat()
    return hoy if latest > hoy else latest


def _sync_status_text(conn, person: dict, t: T) -> str:
    """An empty state never dead-ends (BODY-SIN-FRICCION-1): say the sync runs on its own and name the
    last successful sync's date, if one is recorded. Never invents a schedule time -- the actual time
    is a per-install Task Scheduler setting (scripts/install-daily-sync.ps1 -At) this app cannot read.
    In hosted mode, with no sync yet, WHEN data will arrive is knowable: a connected watch's first
    figures come from the --backfill timer within minutes, not the next day's pull (BODY-PRIMER-
    PULL-1), so a connected watch says so instead of just "it hasn't synced yet"; a watch not yet
    connected keeps that sentence and adds a link to connect one.

    BODY-WEB-ESTRUCTURA-7: called from Hoy's today(), Día's day_view() and Historial's
    history_view(), so it lives here rather than with any one of them."""
    ts = db.last_sync(conn, person["id"])
    if ts:
        tz = ZoneInfo(person.get("timezone") or "America/Bogota")
        last_date = datetime.fromisoformat(ts).astimezone(tz).date()
        return t("sync.runs") + " " + t("sync.last", date=_short_date(t, last_date))
    if cuenta.hosted():
        if garmin_cuenta.conectado(conn, person["id"]):
            return t("sync.hosted_connected")
        return Markup(
            html.escape(t("sync.runs") + " " + t("sync.none_yet")) +
            ' <a class="taplink" href="/garmin">' + html.escape(t("sync.connect_watch")) + "</a>"
        )
    return t("sync.runs") + " " + t("sync.none_yet")


async def _form(request: Request) -> dict:
    return {k: v[0] for k, v in parse_qs((await request.body()).decode()).items()}


def _today_local(person: dict) -> date:
    """BODY-WEB-ESTRUCTURA-1: kept as a one-line wrapper over fechas.hoy_local rather than deleted --
    tests/test_turnos_opcional_3.py patches this clock for a whole TestCase whose other test methods
    call body/agente/herramientas.py's tools directly, which read fechas.hoy_local on their own
    (body/fechas.py's own docstring: web.py and herramientas.py each grew the same clock and both
    now delegate here). Patching fechas.hoy_local itself would mock that unrelated path too."""
    return fechas.hoy_local(person)


def _habit_cadence(h) -> dict:
    """BODY-WEB-ESTRUCTURA-5: called by two domains still apart -- Hoy's due-today card in web.py
    and Metas' goal detail in body/rutas/metas.py -- so it lives here rather than with either."""
    return json.loads(h["cadence"])


def _context_label(t: T, context: str | None) -> str | None:
    return t("habit.context." + context) if context else None


def _context_chip_cls(context: str | None) -> str:
    """DESIGN rule 7: a habit's context chip borrows a shift band's own family -- before/after a
    night shift keep the night tint (still about a night), but off_days is not a night and gets
    the off-day family the shift band and strip already use (`.shift.off`, `.strip-cell.off`)."""
    return "off" if context == "off_days" else "night"


def _habit_checked(conn, habit_id: int, person_id: int, day: str) -> bool:
    row = conn.execute("SELECT done FROM habit_check WHERE habit_id = ? AND person_id = ? AND day = ?",
                       (habit_id, person_id, day)).fetchone()
    return bool(row and row["done"])
