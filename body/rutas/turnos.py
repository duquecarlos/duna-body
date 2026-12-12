"""Turnos screens (BODY-WEB-ESTRUCTURA-6): the shift import review, the cost table on /shifts, how
it's calculated, and the typed-pattern form -- the last domain moved out of body/web.py. Pure move.
"""
from __future__ import annotations

import html
import math
import statistics
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse

from .. import baselines, db, graficos_eje, household, identity, noche_rasgos, patron_turnos, profile, \
    readiness, shift_import, turno_fc, turnos_alcance, turnos_costo
from ..i18n import T
from ..lector import Lector
from . import comun

# BODY-REDISENO-2-TURNOS, ruling B: the painted hero is being painted for Carlos and lands in a
# later slice -- checked ONCE, at import, like the giro art's own per-file existence; the template
# falls back to today's plain title row when it is not there yet. Never the mock's own stand-in
# landscape (Hogar's), and never an isolated per-request filesystem check.
_HERO_TURNOS = (Path(__file__).resolve().parent.parent / "static" / "escenas" / "turnos.webp").is_file()

router = APIRouter()


def _batch_date(t: T, received: str) -> str:
    return comun._short_date(t, datetime.fromisoformat(received).date())


def _alcance_confirmado_ctx(t: T, conn, person_id: int, today_local: date) -> dict:
    """ORCH-CARLOS-DELEGATES-TIER-1-1: what the empty-inbox branch of /shifts says is how far the
    confirmed schedule reaches (`turnos_alcance.alcance_confirmados`'s own `ultimo_dia`, which spans
    every kind including days off), never the day a file happened to arrive. A day in the past adds
    the honest second line; a day today or later adds nothing else."""
    alcance = turnos_alcance.alcance_confirmados(conn, person_id)
    if alcance is None:
        return {"confirmed_through": None, "confirmed_stale": False}
    ultimo_dia = date.fromisoformat(alcance["ultimo_dia"])
    return {"confirmed_through": comun._short_date(t, ultimo_dia), "confirmed_stale": ultimo_dia < today_local}


# BODY-GIRO-SOLO-3D-2 ruling 2, closed by BODY-GIRO-SISTEMAS-1 ruling 5: Turnos' own 3D spin,
# restricted to the two layers its retired 2D figure actually showed (nervios, the generic
# whole-body view, and piel). The brain is no longer a separate 2D figure (the deleted
# cerebro_vista macro) -- it is the SAME nervios layer's own mask value 20, lit by the SAME
# sistemas model every other screen uses, through the one bounded read below.
_CAPAS_TURNOS = ["nervios", "piel"]


def _cuerpo_turnos_ctx(t: T, conn, person_id: int, today_local) -> dict:
    sistemas_texto = comun.construir_sistemas_texto(t, conn, person_id, today_local, ["nervios"])
    return {"caption": t("cuerpo.caption.turnos"), "caption_limitada": None,
            "giro": comun.giro_ctx_base(t, _CAPAS_TURNOS, sistemas_texto=sistemas_texto)}


def _owned_batch_or_404(conn, batch_id: int, person_id: int) -> None:
    if not conn.execute("SELECT 1 FROM shift_batch WHERE id = ? AND person_id = ?",
                        (batch_id, person_id)).fetchone():
        raise HTTPException(404)


# ORCH-CARLOS-DELEGATES-TIER-1-1 ruling 1: the person's last _HISTORIAL_LIMITE non-proposed
# batches -- 'dismissed' never joins this tuple (it never touched the schedule, never shown).
# tests/test_i18n_paridad.py's own dynamic-prefix coverage for t("shifts.historial.estado." + ...)
# reads this list, not a hand-typed one.
_HISTORIAL_ESTADOS = ("confirmed", "superseded", "undone")
_HISTORIAL_DESHACER_ESTADOS = ("confirmed", "superseded")
_HISTORIAL_LIMITE = 10


def _historial_rango(t: T, received: str, first_day: str | None, last_day: str | None) -> str:
    """BODY-REVISION-COPY-GAPS-1 finding 16: the day range THIS batch's own CURRENT rows cover
    -- never the file name. No current row at all (an 'undone' batch, by shift_import.undo's own
    invariant, or a 'confirmed' one every later batch has since overwritten) falls back to the
    mail's own received date, the one date this row always carries; a single current day reads as
    that one date, never a dash to itself."""
    if first_day is None:
        return _batch_date(t, received)
    d0, d1 = date.fromisoformat(first_day), date.fromisoformat(last_day)
    if d0 == d1:
        return comun._short_date(t, d0)
    return t("shifts.historial.rango", desde=comun._short_date(t, d0), hasta=comun._short_date(t, d1))


def _historial_filas(t: T, conn, person_id: int) -> list[dict]:
    """ORCH-CARLOS-DELEGATES-TIER-1-1 ruling 1: newest `received` first, each row's {n} the
    batch's CURRENT shift rows (by batch_id, never its original day_count) -- one combined SELECT
    (a LEFT JOIN + GROUP BY, MIN/MAX day read as two correlated subqueries rather than a second
    statement) so the history never costs more than one extra statement over the page's own
    existing cost. The day range it covers (BODY-REVISION-COPY-GAPS-1 finding 16) replaces the
    raw file name this row used to carry; Deshacer moves behind a small "More" control in the
    template, with the same confirmation as before, offered only on a 'confirmed'/'superseded'
    row that still has at least one current row."""
    placeholders = ",".join("?" * len(_HISTORIAL_ESTADOS))
    rows = conn.execute(
        f"SELECT b.id AS id, b.received AS received, b.status AS status, COUNT(s.day) AS n, "
        f"MIN(s.day) AS first_day, MAX(s.day) AS last_day "
        f"FROM shift_batch b LEFT JOIN shift s ON s.batch_id = b.id "
        f"WHERE b.person_id = ? AND b.status IN ({placeholders}) "
        f"GROUP BY b.id ORDER BY b.received DESC, b.extracted_at DESC LIMIT ?",
        (person_id, *_HISTORIAL_ESTADOS, _HISTORIAL_LIMITE),
    ).fetchall()
    filas = []
    for r in rows:
        n = r["n"]
        linea = t("shifts.historial.linea",
                  rango=_historial_rango(t, r["received"], r["first_day"], r["last_day"]),
                  n_frag=_frag(t, "shifts.historial.turnos", n, n=n),
                  estado=t("shifts.historial.estado." + r["status"]))
        filas.append({"linea": linea, "batch_id": r["id"],
                      "deshacer": r["status"] in _HISTORIAL_DESHACER_ESTADOS and n >= 1,
                      "quitar_txt": _frag(t, "shifts.historial.quitar", n, n=n)})
    return filas


_STRIP_WEEKS = 8
_STRIP_DAYS = _STRIP_WEEKS * 7
_STRIP_KIND_ORDER = ["morning", "afternoon", "night", "day", "off", "other", "none"]


def _strip_week_label(t: T, d: date, con_anio: bool) -> str:
    """BODY-REVISION-TURNOS-TARJETAS-1 ruling 4: a week's own starting date, short (day + abbreviated
    month, the same two fields comun._short_date uses) -- WITHOUT the year unless the whole 8-week
    range crosses one, so the common case stays short. Not comun._short_date itself: that one
    always carries the year, and body/rutas/comun.py is not in this slice's touches."""
    mes = t("date.months")[d.month - 1][:3]
    return f"{d.day} {mes} {d.year}" if con_anio else f"{d.day} {mes}"


def _turnos_filas(t: T, defs: dict, resumen: dict) -> list[dict]:
    filas = []
    for key in turnos_costo.MODELO["metricas"]:
        v = resumen["costo_promedio"].get(key)
        d = defs.get(key, {})
        if v is None:
            filas.append({"label": t("metric." + key), "sub": t("shifts.cost_sub." + key),
                         "value": None, "palabra": None, "href": None})
            continue
        diff, palabra = turnos_costo.diferencia_y_palabra(key, v)
        amount = t.minutes(abs(diff)) if comun._is_minutes(key) else t.num(abs(diff), 1)
        unit = comun._unit(t, d)
        href = f"/trends?r=90&desde=turnos{'&todas=1' if comun._es_extra_metric(key) else ''}#{key}"
        filas.append({"label": t("metric." + key), "sub": t("shifts.cost_sub." + key),
                     "value": f"{amount}" + (f" {unit}" if unit else ""),
                     "palabra": t("shifts.word." + palabra), "href": href})
    return filas


def _turnos_ultima_filas(t: T, defs: dict, metricas: list[dict]) -> list[dict]:
    filas = []
    for m in metricas:
        key = m["metric"]
        d = defs.get(key, {})
        amount = t.minutes(m["diff"]) if comun._is_minutes(key) else t.num(m["diff"], 1)
        unit = comun._unit(t, d)
        veredicto = None
        if m["veredicto"] == "mejor":
            veredicto = t("shifts.ultima.word.mejor")
        elif m["veredicto"] == "peor":
            veredicto = t("shifts.ultima.word.peor")
        filas.append({"label": t("metric." + key),
                      "valor": f"{amount}" + (f" {unit}" if unit else ""),
                      "direccion": t("shifts.word." + m["direccion"]),
                      "veredicto": veredicto})
    return filas


def _singular_key(base: str, n: int) -> str:
    return f"{base}_one" if n == 1 else base


def _frag(t: T, base: str, count: int, **kw) -> str:
    """One count's own singular-aware fragment -- `base`/`base_one` through `_singular_key` --
    meant to be plugged into an outer sentence that joins two or more of these (BODY-TURNOS-
    PERFIL-LEGIBLE-1 ruling 3), rather than a sentence carrying a bare `{n}` of its own.
    `count` is a separate positional argument, never a `**kw` name, so a fragment whose own
    placeholder happens to be called `n` (as every one of them here is) can still be passed."""
    return t(_singular_key(base, count), **kw)


def _turnos_ultima_recuperacion(t: T, u: dict) -> str:
    """BODY-REVISION-TURNOS-TARJETAS-1 ruling 3: a plain comparison against the person's own
    earlier blocks -- "your blocks before this one: back in about M days" -- never the "before,
    half the time: M days or fewer" phrasing a reader found hard to parse."""
    if u["recuperacion_dias"] is None:
        return t("shifts.ultima.recuperacion_sin_dato")
    d = u["recuperacion_dias"]
    if u["recuperacion_mediana"] is None:
        return t(_singular_key("shifts.ultima.recuperacion_sin_anteriores", d), d=d)
    m = u["recuperacion_mediana"]
    antes = t(_singular_key("shifts.ultima.recuperacion_antes_dias", m), m=m)
    return t(_singular_key("shifts.ultima.recuperacion", d), d=d, antes=antes)


_ULTIMA_SEMANA_MIN_NOCHES = 5  # BODY-REVISION-TURNOS-TARJETAS-1 ruling 2: "week" only at 5+ nights.


def _turnos_ultima_titulo(t: T, dias: int) -> str:
    """BODY-REVISION-TURNOS-TARJETAS-1 ruling 2: names the block by what it is -- "your last block
    of N nights" below _ULTIMA_SEMANA_MIN_NOCHES, "your last night week" at or above it. Never
    changes what counts as a block (turnos_costo.bloques_noche's own 1+ night run), only how the
    card names it."""
    if dias >= _ULTIMA_SEMANA_MIN_NOCHES:
        return t("shifts.ultima.title_semana")
    return t(_singular_key("shifts.ultima.title_bloque", dias), n=dias)


def _turnos_ultima_hace(t: T, hoy: date, fin: date) -> str:
    """BODY-REVISION-TURNOS-TARJETAS-1 ruling 2: how long ago the block ended, in whichever unit
    reads naturally -- days under a week, weeks from a week on (rounded, so "ended 13 days ago"
    reads "2 weeks ago" rather than "1.9 weeks ago")."""
    dias = (hoy - fin).days
    if dias <= 0:
        return t("shifts.ultima.hace_hoy")
    if dias < 7:
        return t(_singular_key("shifts.ultima.hace_dias", dias), n=dias)
    semanas = round(dias / 7)
    return t(_singular_key("shifts.ultima.hace_semanas", semanas), n=semanas)


def _turnos_ultima_ctx(t: T, defs: dict, resumen: dict, hoy: date) -> dict | None:
    """BODY-TURNOS-REFERENCIA-NOCHE-1: the last complete night block against the person's own
    earlier night blocks -- None when there is no completed block at all; a gap card when no metric
    reached MIN_BLOQUES_PREVIOS; otherwise the metric rows and the recovery line.
    BODY-REVISION-TURNOS-TARJETAS-1 ruling 2: `titulo` names the block and `sub` says how long ago
    it ended, in both the gap and the full card."""
    u = resumen.get("ultima_semana")
    if u is None:
        return None
    dias = (date.fromisoformat(u["fin"]) - date.fromisoformat(u["inicio"])).days + 1
    titulo = _turnos_ultima_titulo(t, dias)
    if u["motivo"] is not None:
        return {"gap": True, "titulo": titulo,
                "faltan": t("shifts.ultima.faltan", n=turnos_costo.MIN_BLOQUES_PREVIOS)}
    hace = _turnos_ultima_hace(t, hoy, date.fromisoformat(u["fin"]))
    return {
        "gap": False,
        "titulo": titulo,
        "sub": t("shifts.ultima.sub", inicio=comun._short_date(t, date.fromisoformat(u["inicio"])),
                  fin=comun._short_date(t, date.fromisoformat(u["fin"])), hace=hace, n=u["n"]),
        "filas": _turnos_ultima_filas(t, defs, u["metricas"]),
        "recuperacion": _turnos_ultima_recuperacion(t, u),
    }


# BODY-TURNOS-PERFIL-LEGIBLE-1 ruling 1: FIXED near the real width the card draws this chart at on
# a 375px phone -- 375 (phone) - 2*16 (main's own page gutter, body.css) - 2*14 (.card's own
# padding, body.css) - 2*1 (.card's border, body.css) = 313. One viewBox unit is then about one CSS
# pixel there (the defect this slice fixes: the -M's width grew past the card's drawn width, so
# every unit scaled down and its axis text rendered under the app's own text-size floor). This
# width never grows with a label's length again -- a label that doesn't fit its slot wraps instead
# (ruling 2).
# Two single-name assignments, not one tuple-unpacked line -- tests/test_guardia_parches.py's
# RouteModuleAttrReadGuardTest only recognises a plain `NAME = value` as "defined at this
# module's own top level", so a test reading either constant needs it written this way.
_PERFIL_WIDTH = 313
# BODY-RONDA-A-TURNOS-GRAFICOS-1 ruling 1: "about 180 px tall" at 375px -- taller than the old 128,
# room enough for the zero line's own "tu normal" label and the night band's own "turno de noche"
# label to sit inside the chart rather than crowd a legend square outside it.
_PERFIL_HEIGHT = 180
_PERFIL_TOP = 16
_PERFIL_LABEL_DY = 13      # baseline offset below the plot area for the x-axis labels
_PERFIL_BOTTOM_PAD = 6
_PERFIL_WRAP_LINE_HEIGHT = 13  # px a wrapped label's second line sits below its first, and how much
                               # the chart's own height grows -- only when at least one label wraps
_PERFIL_LABEL_GAP = 4.0    # minimum clear gap kept between two adjacent x-axis label boxes
_PERFIL_GUTTER_PAD = 6.0   # clearance between the widest y-tick text and the plot area
_PERFIL_EDGE_PAD = 2.0     # inside the viewBox's own left/right edge
_PERFIL_TICK_DIVISIONS = 4  # target divisions for the nice-number y-tick step
_PERFIL_POINT_R = 3.0      # the offset points' own radius (also the <circle> r attribute below) --
                           # part of the first/last point's own edge inset (BODY-TURNOS-PERFIL-
                           # LEGIBLE-1-M), since a circle has no neighbour on its outer side
# BODY-RONDA-A-TURNOS-GRAFICOS-1 ruling 1: the smallest vertical gap kept between two y-axis
# labels (the census defect this fixes: "+10 ms" sitting on top of "0") -- a candidate tick closer
# to an already-kept one than this is dropped rather than drawn on top of it.
_PERFIL_Y_LABEL_GAP = 13.0
# Ruling 5: the floor pitch a day-offset slot never shrinks below -- past it, interior offsets
# aggregate into fewer slots instead (the same "no unbounded axis" lesson Trends' own gap chart
# already follows), never the axis growing or the slots shrinking past legibility.
_PERFIL_MIN_SLOT = 24.0
_PERFIL_SLOT_JOIN = "–"  # en dash: a merged slot's own "first–last" label
# Ruling 3: the "back" marker's own ring radius (bigger than a plain point's, so it reads as a
# callout) and the gap kept between a point and its own label above it.
_PERFIL_CALLOUT_R = 5.5
_PERFIL_CALLOUT_GAP = 10.0


def _perfil_offset_palabra(t: T, offset: str) -> str:
    return t("shifts.perfil.offset." + offset)


def _perfil_vuelta_frase(t: T, perfil: dict) -> str:
    if perfil["vuelta"] is None:
        return t("shifts.perfil.vuelta_ausente")
    return t("shifts.perfil.vuelta", offset=_perfil_offset_palabra(t, perfil["vuelta"]))


def _perfil_caption(t: T, perfil: dict) -> str:
    """BODY-TURNOS-PERFIL-DIA-1 ruling 3: built from the data every time, never a fixed sentence --
    `punto` and the extreme offset follow whichever direction turnos_costo.perfil_por_dia found
    worse for this metric (mas_bajo/mas_alto), and the closing clause follows whether (and when) the
    metric came back inside the band. BODY-TURNOS-PERFIL-DIA-1-M fix 1: the ONLY builder -- both the
    <svg>'s aria-label and the visible <p> under the chart call this, never a second copy."""
    if "mas_bajo" in perfil:
        punto, extremo = t("shifts.perfil.punto.bajo"), perfil["mas_bajo"]
    else:
        punto, extremo = t("shifts.perfil.punto.alto"), perfil["mas_alto"]
    key = _singular_key("shifts.perfil.caption", perfil["noches_tipicas"])
    return t(key, n=perfil["noches_tipicas"], punto=punto, offset=_perfil_offset_palabra(t, extremo),
              vuelta=_perfil_vuelta_frase(t, perfil))


def _perfil_eje_label(t: T, offset: str, n: int) -> str:
    if offset.startswith("post_"):
        return "+" + offset.split("_")[1]
    return t("shifts.perfil.eje." + offset, n=n)


def _perfil_tick(t: T, v: float, unit: str = "") -> str:
    v = int(round(v))
    texto = "0" if v == 0 else ("+" if v > 0 else "-") + t.num(abs(v), 0)
    return f"{texto} {unit}" if unit else texto


def _nice_step(raw: float) -> float:
    """The smallest 'nice' step (1, 2, 5 or 10 times a power of ten) at least as large as `raw` --
    the usual axis-tick step, so a y-tick value rounds to a whole number a reader expects, instead
    of carrying a decimal ("+10.8") nobody asked for."""
    if raw <= 0:
        return 1.0
    exp = math.floor(math.log10(raw))
    base = 10 ** exp
    for m in (1, 2, 5, 10):
        step = m * base
        if raw <= step:
            return step
    return 10 * base


def _perfil_ticks(rango_bajo: float, rango_alto: float) -> tuple[float, float]:
    """The bottom and top y-tick VALUES, both rounded to the nearest multiple of one shared nice
    step (BODY-TURNOS-PERFIL-DIA-1-M fix 2). 0 is always the middle tick (rango_bajo <= 0 <=
    rango_alto by construction) and is never rounded away."""
    step = _nice_step((rango_alto - rango_bajo) / _PERFIL_TICK_DIVISIONS) or 1.0
    bajo = round(rango_bajo / step) * step if rango_bajo else 0.0
    alto = round(rango_alto / step) * step if rango_alto else 0.0
    return bajo, alto


def _perfil_tick_textos(t: T, unit: str, tick_bajo: float, tick_alto: float) -> list[str]:
    """The candidate y-axis texts -- lowest, zero (as words, `shifts.perfil.normal`), highest if
    above zero -- read for the left gutter's own width by both `_perfil_svg` and `_perfil_points`,
    BEFORE `_perfil_y_labels`'s own collision check: the gutter, and therefore every x position,
    must never depend on which of the three a particular chart ends up actually drawing."""
    textos = [t("shifts.perfil.normal")]
    if tick_bajo != 0:
        textos.append(_perfil_tick(t, tick_bajo, unit))
    if tick_alto != 0:
        textos.append(_perfil_tick(t, tick_alto, unit))
    return textos


def _perfil_y_labels(t: T, unit: str, tick_bajo: float, tick_alto: float, y) -> list[dict]:
    """BODY-RONDA-A-TURNOS-GRAFICOS-1 ruling 1: at most three y-axis labels -- the lowest value,
    the zero line (read as `shifts.perfil.normal`, "tu normal"/"your normal", never a bare "0"),
    and the highest if it sits above zero -- never two closer together than _PERFIL_Y_LABEL_GAP.
    The zero line is always kept; a lowest/highest candidate close enough to collide with an
    already-kept label is dropped instead of drawn on top of it (the census defect this fixes:
    "+10 ms" sitting on "0")."""
    kept = [{"y": y(0.0), "text": t("shifts.perfil.normal")}]
    for v in (tick_alto, tick_bajo):
        if v == 0:
            continue
        yy = y(v)
        if all(abs(yy - k["y"]) >= _PERFIL_Y_LABEL_GAP for k in kept):
            kept.append({"y": yy, "text": _perfil_tick(t, v, unit)})
    return kept


def _perfil_slots(t: T, offsets: list[dict], n: int, max_slots: int) -> list[dict]:
    """BODY-RONDA-A-TURNOS-GRAFICOS-1 ruling 5: one slot per offset, unless there are more offsets
    than `max_slots` fit at the floor pitch (_PERFIL_MIN_SLOT) -- then the interior offsets (never
    the first or the last, which anchor the chart's own edges) merge evenly into however few
    interior slots remain, each carrying an n-weighted mean and a "first–last" label built
    from its own members' own short axis labels. At or under the cap, every offset keeps its own
    slot, and this is the only place that decides it -- `_perfil_svg` and `_perfil_points` both
    call it, so they can never disagree on which offsets share a slot."""
    labels = [_perfil_eje_label(t, o["offset"], n) for o in offsets]
    if len(offsets) <= max_slots or max_slots < 3:
        return [{"media": o["media"], "n": o["n"], "label": lab, "offsets": [o]}
                for o, lab in zip(offsets, labels)]
    primero, ultimo = offsets[0], offsets[-1]
    interior, interior_labels = offsets[1:-1], labels[1:-1]
    n_grupos = max(1, max_slots - 2)
    slots = [{"media": primero["media"], "n": primero["n"], "label": labels[0], "offsets": [primero]}]
    for i in range(n_grupos):
        lo = i * len(interior) // n_grupos
        hi = (i + 1) * len(interior) // n_grupos
        bloque, bloque_labels = interior[lo:hi], interior_labels[lo:hi]
        if not bloque:
            continue
        total_n = sum(o["n"] for o in bloque)
        media = sum(o["media"] * o["n"] for o in bloque) / total_n
        etiqueta = (bloque_labels[0] if len(bloque_labels) == 1
                    else f"{bloque_labels[0]}{_PERFIL_SLOT_JOIN}{bloque_labels[-1]}")
        slots.append({"media": media, "n": total_n, "label": etiqueta, "offsets": bloque})
    slots.append({"media": ultimo["media"], "n": ultimo["n"], "label": labels[-1], "offsets": [ultimo]})
    return slots


def _perfil_svg(t: T, perfil: dict, caption: str, unit: str, *, color_cls: str = "body") -> str:
    """Server-rendered SVG (Body's CSP forbids inline style/script), redrawn end to end by
    BODY-RONDA-A-TURNOS-GRAFICOS-1 against the census's own measured defects: a zero line labelled
    in place ("tu normal"/"your normal", never a bare "0"), at most three y labels that never
    overlap (`_perfil_y_labels`), one usual-range band with a visible edge and its own name written
    on it (never a legend square), the night offsets shaded as ONE band with "turno de noche"
    written inside it, a short single-line label under each slot (`_perfil_eje_label`, ruling 2 --
    interior slots merge rather than shrink past _PERFIL_MIN_SLOT, `_perfil_slots`, ruling 5), and
    the day the line re-enters the band marked with a ring and a short "de vuelta"/"back" callout
    (ruling 3) -- the same day the caption sentence already names.

    The viewBox width is FIXED at _PERFIL_WIDTH (BODY-TURNOS-PERFIL-LEGIBLE-1 ruling 1) -- it never
    grows with a label's length. The point pitch is therefore fixed too; a label wider than its own
    slot (the pitch minus _PERFIL_LABEL_GAP) wraps into two lines instead (`graficos_eje.wrap_label`,
    ruling 2), so two labels' approximate boxes -- `graficos_eje.label_px`, a character-count
    estimate -- still never overlap. The chart's own height grows by _PERFIL_WRAP_LINE_HEIGHT only
    when at least one label actually wrapped.

    The first and last point sit INSET from the viewBox's own left/right edge (BODY-TURNOS-PERFIL-
    LEGIBLE-1-M): unlike an interior point, neither has a neighbour on its outer side for the
    slot/gap rule to keep its label (or its own circle) off the edge, so each gets its own margin --
    half its widest wrapped line, its own point radius, or (when the "back" callout ring sits there)
    that ring's larger radius, whichever is largest, plus the edge's small pad -- and the point
    pitch shrinks to fit."""
    offsets = perfil["offsets"]
    if len(offsets) < 2:
        return ""
    width = _PERFIL_WIDTH
    banda = perfil["banda"]
    vals = [o["media"] for o in offsets]
    rango_bajo = min(min(vals), banda["bajo"], 0.0)
    rango_alto = max(max(vals), banda["alto"], 0.0)
    pad = (rango_alto - rango_bajo) * 0.15 or 1.0
    lo, hi = rango_bajo - pad, rango_alto + pad
    top = _PERFIL_TOP
    h = _PERFIL_HEIGHT - top - _PERFIL_LABEL_DY - _PERFIL_BOTTOM_PAD
    label_y = top + h + _PERFIL_LABEL_DY

    def y(v: float) -> float:
        return top + h - (v - lo) / (hi - lo) * h

    n = perfil["noches_tipicas"]
    tick_bajo, tick_alto = _perfil_ticks(rango_bajo, rango_alto)
    gutter = (_PERFIL_EDGE_PAD + max(graficos_eje.label_px(s) for s in _perfil_tick_textos(t, unit, tick_bajo, tick_alto))
              + _PERFIL_GUTTER_PAD)

    plot_left = gutter + _PERFIL_EDGE_PAD
    plot_right = width - _PERFIL_EDGE_PAD
    max_slots = max(2, int((plot_right - plot_left) / _PERFIL_MIN_SLOT) + 1)
    slots = _perfil_slots(t, offsets, n, max_slots)
    vuelta = perfil.get("vuelta")
    vuelta_i = next((i for i, s in enumerate(slots) if any(o["offset"] == vuelta for o in s["offsets"])), None)
    labels = [s["label"] for s in slots]
    step = (plot_right - plot_left) / (len(slots) - 1)
    slot = step - _PERFIL_LABEL_GAP
    lineas = [graficos_eje.wrap_label(label, slot) for label in labels]

    # First pass's slot is the widest the pitch will ever be, so the wrap it produced is a safe
    # upper bound on the first/last label's final width -- wrapping only ever narrows a label, so
    # sizing the edge inset from this pass is never an underestimate once the pitch shrinks below.
    def _borde(lineas_label: list[str], callout: bool) -> float:
        ancho = max(graficos_eje.label_px(linea) for linea in lineas_label)
        r = _PERFIL_CALLOUT_R if callout else _PERFIL_POINT_R
        return max(ancho / 2, r) + _PERFIL_EDGE_PAD

    plot_right = width - _borde(lineas[-1], vuelta_i == len(slots) - 1)
    plot_left = max(plot_left, _borde(lineas[0], vuelta_i == 0))
    step = (plot_right - plot_left) / (len(slots) - 1)
    slot = step - _PERFIL_LABEL_GAP

    def cx(i: int) -> float:
        return plot_left + i * step

    lineas = [graficos_eje.wrap_label(label, slot) for label in labels]
    height = _PERFIL_HEIGHT + (_PERFIL_WRAP_LINE_HEIGHT if any(len(ls) > 1 for ls in lineas) else 0.0)
    y_labels = _perfil_y_labels(t, unit, tick_bajo, tick_alto, y)

    out = [f'<rect x="0" y="{y(banda["alto"]):.1f}" width="{width:.1f}" '
           f'height="{max(1.0, y(banda["bajo"]) - y(banda["alto"])):.1f}" class="c-inset stroke-line" '
           f'stroke-width="1"/>']
    banda_y = (y(banda["alto"]) + y(banda["bajo"])) / 2
    out.append(f'<text x="{(plot_left + plot_right) / 2:.1f}" y="{banda_y:.1f}" text-anchor="middle" '
               f'dominant-baseline="middle" class="chart-callout">{html.escape(t("shifts.perfil.banda"))}</text>')

    noche_idx = [i for i, s in enumerate(slots) if any(o["offset"] in ("noche_1", "noche_ultima")
                                                        for o in s["offsets"])]
    if noche_idx:
        x0 = max(0.0, cx(noche_idx[0]) - step / 2)
        x1 = min(width, cx(noche_idx[-1]) + step / 2)
        out.append(f'<rect x="{x0:.1f}" y="0" width="{x1 - x0:.1f}" height="{height:.1f}" '
                   f'class="c-night op-18"/>')
        out.append(f'<text x="{(x0 + x1) / 2:.1f}" y="{top + 9:.1f}" text-anchor="middle" '
                   f'class="chart-callout">{html.escape(t("shifts.perfil.noche"))}</text>')

    out.append(f'<line x1="0" y1="{y(0):.1f}" x2="{width:.1f}" y2="{y(0):.1f}" class="stroke-line" '
               f'stroke-width="1" stroke-dasharray="2 3"/>')
    line_pts = " ".join(f"{cx(i):.1f},{y(s['media']):.1f}" for i, s in enumerate(slots))
    out.append(f'<polyline fill="none" class="stroke-{color_cls}" stroke-width="2.2" '
               f'vector-effect="non-scaling-stroke" stroke-linejoin="round" points="{line_pts}"/>')
    for i, s in enumerate(slots):
        out.append(f'<circle cx="{cx(i):.1f}" cy="{y(s["media"]):.1f}" r="{_PERFIL_POINT_R:.1f}" '
                   f'class="c-{color_cls}"/>')
    for i, lineas_label in enumerate(lineas):
        x = cx(i)
        if len(lineas_label) == 1:
            out.append(f'<text x="{x:.1f}" y="{label_y:.1f}" text-anchor="middle" '
                       f'class="tick">{html.escape(lineas_label[0])}</text>')
        else:
            spans = "".join(
                f'<tspan x="{x:.1f}" dy="{0 if j == 0 else _PERFIL_WRAP_LINE_HEIGHT:.1f}">'
                f'{html.escape(line)}</tspan>' for j, line in enumerate(lineas_label))
            out.append(f'<text x="{x:.1f}" y="{label_y:.1f}" text-anchor="middle" class="tick">{spans}</text>')
    for lbl in y_labels:
        out.append(f'<text x="{_PERFIL_EDGE_PAD:.1f}" y="{lbl["y"]:.1f}" dominant-baseline="middle" '
                   f'class="tick">{html.escape(lbl["text"])}</text>')
    if vuelta_i is not None:
        vx, vy = cx(vuelta_i), y(slots[vuelta_i]["media"])
        out.append(f'<circle cx="{vx:.1f}" cy="{vy:.1f}" r="{_PERFIL_CALLOUT_R:.1f}" fill="none" '
                   f'class="stroke-{color_cls}" stroke-width="1.5"/>')
        callout_y = max(top + 8.0, vy - _PERFIL_CALLOUT_GAP)
        out.append(f'<text x="{vx:.1f}" y="{callout_y:.1f}" text-anchor="middle" '
                   f'class="chart-callout">{html.escape(t("shifts.perfil.de_vuelta"))}</text>')
    aria = html.escape(caption)
    return (f'<svg viewBox="0 0 {width:.1f} {height:.1f}" width="100%" height="180" role="img" aria-label="{aria}" '
            f'preserveAspectRatio="none" class="chart-svg">{"".join(out)}</svg>')


def _perfil_points(t: T, perfil: dict, unit: str) -> list[dict]:
    """BODY-REDISENO-2-TURNOS ruling 3, slotting added by BODY-RONDA-A-TURNOS-GRAFICOS-1 ruling 4:
    one chart_figure point per slot _perfil_svg actually draws (`_perfil_slots`, the SAME grouping
    both functions call so they can never disagree), at the SAME x fraction -- the rest of the
    geometry is mirrored from `_perfil_svg` rather than shared with it (that function's own byte
    output must never change, PerfilSvgByteIdenticalAfterGraficosEjeMoveTest), so a future change to
    one must be checked against the other by hand. Each point's label names the offset in words
    (`_perfil_offset_palabra`, the fuller phrase a tap/hover readout has room for, never the short
    axis label) and its value in `unit` against usual (ruling 4)."""
    offsets = perfil["offsets"]
    if len(offsets) < 2:
        return []
    width = _PERFIL_WIDTH
    banda = perfil["banda"]
    vals = [o["media"] for o in offsets]
    rango_bajo = min(min(vals), banda["bajo"], 0.0)
    rango_alto = max(max(vals), banda["alto"], 0.0)
    n = perfil["noches_tipicas"]
    tick_bajo, tick_alto = _perfil_ticks(rango_bajo, rango_alto)
    gutter = (_PERFIL_EDGE_PAD + max(graficos_eje.label_px(s) for s in _perfil_tick_textos(t, unit, tick_bajo, tick_alto))
              + _PERFIL_GUTTER_PAD)
    plot_left = gutter + _PERFIL_EDGE_PAD
    plot_right = width - _PERFIL_EDGE_PAD
    max_slots = max(2, int((plot_right - plot_left) / _PERFIL_MIN_SLOT) + 1)
    slots = _perfil_slots(t, offsets, n, max_slots)
    vuelta = perfil.get("vuelta")
    vuelta_i = next((i for i, s in enumerate(slots) if any(o["offset"] == vuelta for o in s["offsets"])), None)
    labels = [s["label"] for s in slots]
    step = (plot_right - plot_left) / (len(slots) - 1)
    slot = step - _PERFIL_LABEL_GAP
    lineas = [graficos_eje.wrap_label(label, slot) for label in labels]

    def _borde(lineas_label: list[str], callout: bool) -> float:
        ancho = max(graficos_eje.label_px(linea) for linea in lineas_label)
        r = _PERFIL_CALLOUT_R if callout else _PERFIL_POINT_R
        return max(ancho / 2, r) + _PERFIL_EDGE_PAD

    plot_right = width - _borde(lineas[-1], vuelta_i == len(slots) - 1)
    plot_left = max(plot_left, _borde(lineas[0], vuelta_i == 0))
    step = (plot_right - plot_left) / (len(slots) - 1)

    def cx(i: int) -> float:
        return plot_left + i * step

    def _etiqueta(s: dict) -> str:
        if len(s["offsets"]) == 1:
            palabra = _perfil_offset_palabra(t, s["offsets"][0]["offset"])
        else:
            palabra = s["label"]
        return f"{palabra}: {_perfil_tick(t, s['media'], unit)}"

    return [{"x": round(cx(i) / width, 4), "label": _etiqueta(s)} for i, s in enumerate(slots)]


def _perfil_hrv_ctx(t: T, perfil: dict | None, defs: dict) -> dict | None:
    """BODY-TURNOS-PERFIL-DIA-1 ruling 3: no chart, no empty frame, when there is no profile yet.
    BODY-REDISENO-2-TURNOS ruling 3: the svg is now wrapped through `profile.chart_figure` with a
    tap/drag point per offset (charts.js) -- the dict key stays "svg", the same convention
    body/rutas/tendencias.py's own chart dicts already use for a chart_figure-wrapped value."""
    if perfil is None or perfil.get("motivo") is not None:
        return None
    caption = _perfil_caption(t, perfil)
    unit = comun._unit(t, defs[perfil["metric"]])
    svg = _perfil_svg(t, perfil, caption, unit)
    if not svg:
        return None
    return {
        "svg": profile.chart_figure(svg, _perfil_points(t, perfil, unit)),
        "caption": caption,
        "n_bloques": t("shifts.perfil.n_bloques", k=perfil["n_bloques"]),
    }


# BODY-TURNO-FC-1: the two words `t("shifts.pulso." + direccion)` resolves to -- read by
# tests/test_i18n_paridad.py's own dynamic-prefix coverage, not hand-typed there.
_PULSO_DIRECCION_WORDS = ("bajo", "alto")
_PULSO_KIND_ORDER = ["morning", "afternoon", "night", "day", "other"]
# BODY-REVISION-TURNOS-TARJETAS-1 ruling 1: the three words `t("shifts.pulso.rango." + rango)`
# resolves to -- turno_fc.MODELO's own rank order, read by tests/test_i18n_paridad.py's dynamic-
# prefix coverage, not hand-typed there. "empate" never reaches this prefix (it has its own key).
_PULSO_RANGO_PALABRAS = tuple(turno_fc.MODELO["rango_orden"])


def _turno_fc_direccion(diff: float) -> str | None:
    """None (read as "about the same") below MODELO's own noise floor; otherwise which side of the
    days-off reference this kind's own median falls on."""
    if abs(diff) < turno_fc.MODELO["ruido_min_diferencia_bpm"]:
        return None
    return "bajo" if diff > 0 else "alto"


def _turno_fc_kind_linea(t: T, kind: str, data: dict) -> str:
    etiqueta = t("shift.kind." + kind)
    if data.get("motivo") == "pocos_datos":
        return t("shifts.pulso.pocos_datos", kind=etiqueta, n=data["n"])
    fc, n = t.num(data["fc_mediana"]), data["n"]
    if data["referencia"] is None:
        return t("shifts.pulso.sin_referencia", kind=etiqueta, fc=fc, n=n)
    direccion = _turno_fc_direccion(data["diff"])
    if direccion is None:
        return t("shifts.pulso.linea_igual", kind=etiqueta, fc=fc, n=n)
    return t("shifts.pulso.linea", kind=etiqueta, fc=fc, diff=t.num(abs(data["diff"])),
             direccion=t("shifts.pulso." + direccion), n=n)


def _turno_fc_sueno_lineas(t: T, data: dict) -> list[str]:
    """Only when BOTH the short-night and normal-night groups reach MODELO's own min_n_grupo --
    a split with one side is not a comparison -- as one line naming both."""
    sleep = data.get("sleep", {})
    corta, normal = sleep.get("corta"), sleep.get("normal")
    if corta is None or normal is None:
        return []
    if corta.get("motivo") == "pocos_datos" or normal.get("motivo") == "pocos_datos":
        return []
    return [t("shifts.pulso.sueno_split", fc_corta=t.num(corta["fc_mediana"]), n_corta=corta["n"],
              fc_normal=t.num(normal["fc_mediana"]), n_normal=normal["n"])]


def _lista_breve(t: T, items: list[str]) -> str:
    """Joins 2+ short phrases the way each language reads a tied list -- "A y B" (es), "A and B"
    (en) -- the same join rule body/rutas/hoy.py's own `_lista_natural` uses for unusual-night
    signals, kept local here since body/rutas/comun.py is not in this slice's touches."""
    if len(items) == 1:
        return items[0]
    if t.lang == "en":
        if len(items) == 2:
            return f"{items[0]} and {items[1]}"
        return ", ".join(items[:-1]) + f", and {items[-1]}"
    if len(items) == 2:
        return f"{items[0]} y {items[1]}"
    return ", ".join(items[:-1]) + f" y {items[-1]}"


def _turno_fc_hallazgo_linea(t: T, g: dict) -> str:
    """BODY-REVISION-TURNOS-TARJETAS-1 ruling 1: a lone finding (`g['miembros']` has one member)
    gets its rank word off `shifts.pulso.rango.<rango>`; a tied group (`g['rango'] == 'empate'`)
    reads as one sentence naming every tied kind, instead of each silently claiming the same
    rank."""
    if g["rango"] == "empate":
        piezas = [t("shifts.pulso.hallazgo_empate_item", kind=t("shift.kind." + m["kind"]),
                     diff=t.num(abs(m["diff"])), direccion=t("shifts.pulso." + _turno_fc_direccion(m["diff"])))
                  for m in g["miembros"]]
        return t("shifts.pulso.hallazgo_empate", n=len(piezas), lista=_lista_breve(t, piezas))
    m = g["miembros"][0]
    direccion = _turno_fc_direccion(m["diff"])
    return t("shifts.pulso.hallazgo", kind=t("shift.kind." + m["kind"]), diff=t.num(abs(m["diff"])),
             direccion=t("shifts.pulso." + direccion), rango=t("shifts.pulso.rango." + g["rango"]))


def _turno_fc_ctx(t: T, est: dict) -> dict | None:
    """ORCH-CARLOS-DELEGATES-TIER-1-1 rulings 3-6: one line per shift kind with data, the
    previous-night's-sleep split inside it, the top findings, and the published-schedule note --
    None (section hidden, same convention as turnos_costo's own costo_vacio) when this person has
    no turno_fc rows at all yet."""
    kinds = est["kinds"]
    if not kinds:
        return None
    filas = []
    for kind in _PULSO_KIND_ORDER:
        if kind not in kinds:
            continue
        data = kinds[kind]
        filas.append({"linea": _turno_fc_kind_linea(t, kind, data),
                      "sueno": _turno_fc_sueno_lineas(t, data) if "motivo" not in data else []})
    hallazgos = [_turno_fc_hallazgo_linea(t, h) for h in est["hallazgos"]]
    return {"filas": filas, "hallazgos": hallazgos, "nota": t("shifts.pulso.horario_publicado")}


# BODY-RONDA-A-TURNOS-GRAFICOS-1 ruling 6: the heat-map's own sequential colour scale, five steps
# low to high over the readiness score's own 0-100 range -- fixed CSS classes (DESIGN's own
# BODY-ESTILOS-1 rule: a chart's colours come from a class, never a literal var() in markup), never
# a number inside the cell.
_CALOR_CORTES = (20, 40, 60, 80)  # the upper bound (exclusive) of calor-1..calor-4; calor-5 is the rest
_SEMANA_NOCHE_KINDS = frozenset({"night"})
_SEMANA_DIA_KINDS = frozenset({"morning", "afternoon", "day"})
# Ruling 8: the smallest gap (score points) between night weeks' own mean and day weeks' own mean
# before the summary line calls night weeks "lower" -- never a guess, a floor against noise.
_RESUMEN_NOCHE_DIFERENCIA_MIN = 3


def _calor(score: int | None) -> str:
    if score is None:
        return "vacio"
    for i, corte in enumerate(_CALOR_CORTES, start=1):
        if score < corte:
            return str(i)
    return "5"


def _turnos_strip(conn, person_id: int, today_local: date, t: T) -> tuple[list[dict], list[dict]]:
    """BODY-REVISION-TURNOS-TARJETAS-1 ruling 4: the 56 days grouped into _STRIP_WEEKS weeks of 7,
    each carrying its own starting-date label (`_strip_week_label`). BODY-RONDA-A-TURNOS-GRAFICOS-1
    ruling 6: each cell also carries its own `calor` bucket (`_calor`, five steps over the 0-100
    readiness score) -- the heat-map's colour -- while `band` (the shift kind) stays the small
    marker a template draws separately, never mixed into the same colour."""
    start = today_local - timedelta(_STRIP_DAYS - 1)
    rows = conn.execute(
        "SELECT day, kind FROM shift WHERE person_id = ? AND day BETWEEN ? AND ?",
        (person_id, start.isoformat(), today_local.isoformat()),
    ).fetchall()
    kind_by_day = {r["day"]: r["kind"] for r in rows}
    # One reader for the whole strip, covering every day's own 30-day baseline look-back
    # (BODY-RENDIMIENTO-2) -- `readiness.compute` would otherwise query it fresh per day. +1 on
    # top of the baseline window: the stress part's baseline is computed on YESTERDAY, so the
    # earliest strip day's own window reaches one day further back than WINDOW_DAYS alone.
    lector = Lector(conn, person_id, (start - timedelta(baselines.WINDOW_DAYS + 1)).isoformat(),
                     today_local.isoformat(), readiness.METRICS)
    con_anio = start.year != today_local.year
    celdas = []
    present: set[str] = set()
    for i in range(_STRIP_DAYS):
        d = (start + timedelta(i)).isoformat()
        kind = kind_by_day.get(d) or "none"
        present.add(kind)
        score = readiness.compute(conn, d, person_id, lector=lector).score
        # long_date (weekday, day, month -- no year) rather than _short_date: a cell's own day is
        # always within the last 8 weeks, so the year adds nothing and only risks reading the same
        # as an unrelated batch's received date elsewhere on the page.
        fecha = t.long_date(date.fromisoformat(d))
        turno = t("shift.kind." + kind)
        label = (t("shifts.strip_cell", fecha=fecha, turno=turno, n=score) if score is not None
                 else t("shifts.strip_cell_sin_dato", fecha=fecha, turno=turno))
        celdas.append({"day": d, "band": kind, "score": score, "calor": _calor(score), "label": label})
    semanas = [{"label": _strip_week_label(t, start + timedelta(w * 7), con_anio),
                "celdas": celdas[w * 7:(w + 1) * 7]}
               for w in range(_STRIP_WEEKS)]
    legend = [{"kind": k, "label": t("shift.kind." + k)} for k in _STRIP_KIND_ORDER if k in present]
    return semanas, legend


def _turnos_tira_resumen(t: T, semanas: list[dict]) -> str | None:
    """BODY-RONDA-A-TURNOS-GRAFICOS-1 ruling 8: one summary line, built only from the scores and
    shift kinds `_turnos_strip` already read -- the lowest week always, and whether night weeks
    read lower than day weeks only when the person's own figures actually show it by at least
    _RESUMEN_NOCHE_DIFERENCIA_MIN points. None when not one week has a single score yet."""
    medias = []
    for s in semanas:
        vals = [c["score"] for c in s["celdas"] if c["score"] is not None]
        if not vals:
            continue
        kinds = {c["band"] for c in s["celdas"]}
        es_noche = bool(kinds & _SEMANA_NOCHE_KINDS)
        medias.append({"label": s["label"], "media": statistics.fmean(vals), "noche": es_noche,
                       "dia": bool(kinds & _SEMANA_DIA_KINDS) and not es_noche})
    if not medias:
        return None
    peor = min(medias, key=lambda m: m["media"])
    texto = t("shifts.tira.resumen", fecha=peor["label"], score=round(peor["media"]))
    medias_noche = [m["media"] for m in medias if m["noche"]]
    medias_dia = [m["media"] for m in medias if m["dia"]]
    if medias_noche and medias_dia:
        if statistics.fmean(medias_dia) - statistics.fmean(medias_noche) >= _RESUMEN_NOCHE_DIFERENCIA_MIN:
            texto += " " + t("shifts.tira.resumen_noches")
    return texto


# ---------------------------------------------------------------------------------------------
# BODY-REDISENO-2-TURNOS (ORCH-CARLOS-DELEGATES-TIER-1-1): the figure card's own state sentence,
# the night-week cost card's one-sentence headline (the ≈N tile goes, ruling 2), the next-14-days
# strip, "nights like last night" and the Hogar line -- the new blocks the REDISENO-2 mock adds to
# /shifts. The hero/cost card's existing hero_q/cost_title/no_vuelve strings and the 5-metric cost
# table stay exactly as they render today (tests/test_turnos_enlaces.py's CostRowLinksTest/
# CostRowNoDataTest, tests/test_turnos_costo.py's HeroQuestionsTest/HeroNoVuelveTest -- guards to
# keep): only the isolated big-digit tile is replaced, by one sentence that still carries "≈"
# exactly once.
# ---------------------------------------------------------------------------------------------

_FIGURA_ESTADOS = ("en_turno", "recuperando", "estable", "no_vuelve", "sin_datos")


def _figura_hrv_pct(t: T, conn, person_id: int, today_local: date, resumen: dict) -> str | None:
    """BODY-REDISENO-2-TURNOS ruling 2: today's own stored hrv_last_night against the person's own
    day-week reference mean (the SAME `referencia()` the hero's cost rows already read) -- one
    bounded read (db.day_values, already a single-day lookup elsewhere in this module), None when
    either side is missing (today not synced yet, or no reference at all)."""
    ref = resumen["referencia"].get("hrv_last_night")
    if ref is None or not ref["media"]:
        return None
    valor = db.day_values(conn, today_local.isoformat(), person_id).get("hrv_last_night")
    if valor is None:
        return None
    return t("shifts.figura.hrv_pct", pct=t.num(round(100 * valor / ref["media"]), 0))


def _figura_estado_ctx(t: T, conn, person_id: int, today_local: date, resumen: dict, hoy_info: dict) -> dict:
    """BODY-REDISENO-2-TURNOS ruling 2: the figure card's own state sentence -- a rewrite of the
    hero's existing ≈N días/no_vuelve computation (turnos_costo.resumen), never a second model.
    `turno_de_hoy`'s own `recuperacion` (BODY-HOY-TURNO-1) says whether TODAY itself sits inside a
    block's own recovery window; the mock's "Still recovering -- about N more day(s)" phrasing is
    that live state, read here rather than restated as a fixed sentence against the historical
    median alone. A night shift today, no recovery window open, back inside the usual range by now
    (or no block within the window at all), and the never-returned HRV pattern are the other four
    honest states -- never a fifth guess. `hoy_info` is computed once by the caller
    (BODY-REDISENO-2-TURNOS-M fix 3) and shared with `_noches_like_ctx`, never queried twice.
    BODY-REDISENO-2-TURNOS-M fix 1: today's own HRV-vs-usual percent only makes sense while a
    recovery window is open -- every other state carries no `hrv_pct` and the `estable` sentence
    claims nothing about today, only about the person's own usual recovery length."""
    if hoy_info["hoy"] is not None and hoy_info["hoy"]["kind"] == "night":
        estado, frase = "en_turno", t("shifts.figura.en_turno")
    elif hoy_info["recuperacion"] is not None:
        estado = "recuperando"
        restantes = max(0, hoy_info["recuperacion"]["estimado"] - hoy_info["recuperacion"]["dia"])
        frase = (t("shifts.figura.recuperando_hoy") if restantes == 0
                 else t(_singular_key("shifts.figura.recuperando", restantes), n=restantes))
    else:
        patron_hrv = turnos_costo.frase_patron(resumen["perfil_hrv"], "hrv_last_night")
        if patron_hrv is not None and patron_hrv["kind"] == "no_vuelve":
            estado, frase = "no_vuelve", t("shifts.figura.no_vuelve")
        elif resumen["dias_recuperacion"] is not None:
            estado = "estable"
            frase = t(_singular_key("shifts.figura.estable", resumen["dias_recuperacion"]),
                      dias=resumen["dias_recuperacion"])
        else:
            estado = "sin_datos"
            frase = t("shifts.reason." + resumen["motivo"]) if resumen["motivo"] else t("shifts.figura.sin_datos")
    hrv_pct = _figura_hrv_pct(t, conn, person_id, today_local, resumen) if estado == "recuperando" else None
    return {"estado": estado, "frase": frase, "chip": t("shifts.figura.chip." + estado), "hrv_pct": hrv_pct}


def _hero_cost_sentence(t: T, hero_dias: int) -> str:
    """BODY-REDISENO-2-TURNOS ruling 2: the mock's "A night week costs you ≈N days" headline,
    replacing the isolated ≈/big-digit tile the hero card used to carry -- one sentence, "≈"
    exactly once (tests/test_turnos_costo.py's HeroQuestionsTest)."""
    return t(_singular_key("shifts.cost.heading", hero_dias), dias=hero_dias)


_PROXIMOS_DIAS = 14


def _proximos_ctx(t: T, conn, person_id: int, today_local: date) -> dict | None:
    """BODY-REDISENO-2-TURNOS ruling 4: the next 14 days, each with its own shift-kind letter and a
    cost band read off `turnos_costo.costo_proximos` -- None (section absent) when that person has
    neither a saved pattern nor any confirmed future shift to show a kind for at all."""
    datos = turnos_costo.costo_proximos(conn, person_id, today_local, dias=_PROXIMOS_DIAS)
    if datos.get("motivo") is not None:
        return None
    filas = []
    for d in datos["dias"]:
        dia = date.fromisoformat(d["dia"])
        filas.append({
            "dia": d["dia"], "fecha_corta": _dia_mes_semana(t, dia), "kind": d["kind"],
            "letra": t("shift.kind.letra." + d["kind"]), "banda": d["banda"],
            "aria": t("shifts.proximos.celda_aria", fecha=t.long_date(dia), turno=t("shift.kind." + d["kind"])),
        })
    heaviest = None
    if datos["heaviest"] is not None:
        d = date.fromisoformat(datos["heaviest"])
        kind = next(f["kind"] for f in datos["dias"] if f["dia"] == datos["heaviest"])
        heaviest = t("shifts.proximos.heaviest", fecha=_dia_mes_semana(t, d), turno=t("shift.kind.noun." + kind))
    return {"filas": filas, "heaviest": heaviest}


def _dia_mes_semana(t: T, d: date) -> str:
    """"mié 10" style: abbreviated weekday, day, no month (BODY-REDISENO-2-TURNOS next-14-days
    strip) -- the same abbreviation source `_strip_week_label` already reads, duplicated here
    rather than imported since body/rutas/hoy.py's own `_short_weekday_date` is a different
    module's private helper."""
    return f"{t('date.days')[d.weekday()][:3]} {d.day}"


_NOCHES_RASGOS = ("hrv_last_night", "sleep_hr_avg", "sleep_score")
_NOCHES_ALTO = 65.0
_NOCHES_BAJO = 35.0


def _noches_texto_posicion(t: T, percentil: float) -> str:
    if percentil >= _NOCHES_ALTO:
        return t("shifts.noches.texto.alto")
    if percentil <= _NOCHES_BAJO:
        return t("shifts.noches.texto.bajo")
    return t("shifts.noches.texto.medio")


def _rango_svg(t: T, percentil: float, width: int = 280, height: int = 20) -> str:
    """BODY-REDISENO-2-TURNOS ruling 5: a plain range bar -- the person's own usual band is ALWAYS
    the track's middle half (25%-75%), by definition of a percentile rank, so no value-to-pixel
    scaling is needed; the marker sits at `percentil` percent along the track. Server-rendered SVG,
    never an inline style attribute for the marker's own left offset (Body's CSP forbids inline
    style -- the same reason `_perfil_svg`'s own docstring gives)."""
    banda_x = width * 0.25
    banda_w = width * 0.5
    punto_x = max(2.0, min(width - 2.0, width * percentil / 100))
    return (f'<svg viewBox="0 0 {width} {height}" width="100%" height="{height}" aria-hidden="true" '
            f'class="rango-svg"><rect x="0" y="{height / 2 - 2:.1f}" width="{width}" height="4" class="c-soft"/>'
            f'<rect x="{banda_x:.1f}" y="{height / 2 - 2:.1f}" width="{banda_w:.1f}" height="4" class="c-inset"/>'
            f'<circle cx="{punto_x:.1f}" cy="{height / 2}" r="5" class="c-body"/></svg>')


def _noches_like_ctx(t: T, conn, person_id: int, today_local: date, defs: dict, hoy_info: dict) -> dict | None:
    """BODY-REDISENO-2-TURNOS-M fix 2: the wake-day night (`today_local`, `noche_rasgos.comparar`'s
    own `fecha` -- see that module's own docstring), ranked against the SAME recovery state the
    figure card reads (`hoy_info`, computed once by the caller and shared rather than queried
    twice): inside a night block's own recovery window -- a night shift today, or `recuperacion`
    still open -- against the person's own nights after a night block (`grupo={"tras_turno_noche":
    True}`, as before); otherwise against the person's own recent nights at large, `comparar`'s own
    non-group ranking for each trait (`_entrada_rasgo`'s `n`/`percentil`, read directly, never a
    second ranking). hrv_last_night is the gate either way: fewer comparable nights than the chosen
    ranking's own floor (`MIN_NOCHES_GRUPO` grouped, `MIN_NOCHES_PERCENTIL` otherwise) -> the whole
    block is absent, never a partial card. The other two traits render only when THEY individually
    clear the same floor on this same night."""
    en_recuperacion = ((hoy_info["hoy"] is not None and hoy_info["hoy"]["kind"] == "night")
                       or hoy_info["recuperacion"] is not None)
    grupo = {"tras_turno_noche": True} if en_recuperacion else None
    try:
        cmp = noche_rasgos.comparar(conn, person_id, today_local.isoformat(), grupo=grupo)
    except noche_rasgos.SinDatos:
        return None
    rasgos = cmp["rasgos"]
    ancla = rasgos.get("hrv_last_night")
    ancla = ancla.get("grupo") if ancla and en_recuperacion else ancla
    if not ancla or ancla.get("motivo") is not None or "percentil" not in ancla:
        return None
    filas = []
    for nombre in _NOCHES_RASGOS:
        rasgo = rasgos.get(nombre)
        entrada = rasgo.get("grupo") if rasgo and en_recuperacion else rasgo
        if not entrada or entrada.get("motivo") is not None or "percentil" not in entrada:
            continue
        d = defs.get(nombre, {})
        unidad = comun._unit(t, d)
        valor = (t.minutes(rasgo["valor"]) if comun._is_minutes(nombre)
                 else t.num(rasgo["valor"], comun._decimales(nombre)))
        filas.append({
            "label": t("metric." + nombre),
            "valor": f"{valor} {unidad}" if unidad else valor,
            "svg": _rango_svg(t, entrada["percentil"]),
            "texto": _noches_texto_posicion(t, entrada["percentil"]),
        })
    if not filas:
        return None
    if en_recuperacion:
        n = ancla["n_grupo"]
        count = t(_singular_key("shifts.noches.count", n), n=n)
    else:
        n = ancla["n"]
        count = t(_singular_key("shifts.noches.count_todas", n), n=n)
    return {"filas": filas, "count": count}


def _hogar_linea_ctx(t: T, conn, person_id: int, today_local: date) -> dict | None:
    """BODY-REDISENO-2-TURNOS ruling 7: only the LEVEL Body already offers Hogar through
    body/hogar_feed.py (a shift's own day and kind, the SAME shape /api/hogar/turnos answers with)
    -- never a figure, and only when this person has a household at all. The SAME forward-looking
    "next night block within 7 days" Hoy's own semana_nocturna card reads
    (turnos_costo.siguiente_bloque_noche), never a second definition of "ahead"."""
    if household.household_of(conn, person_id) is None:
        return None
    bloque = turnos_costo.siguiente_bloque_noche(conn, person_id, today_local)
    if bloque is None:
        return None
    inicio, fin = date.fromisoformat(bloque["inicio"]), date.fromisoformat(bloque["fin"])
    fechas = (_dia_mes_semana(t, inicio) if inicio == fin
              else t("shifts.hogar.rango", desde=_dia_mes_semana(t, inicio), hasta=_dia_mes_semana(t, fin)))
    return {"linea": t("shifts.hogar.linea", fechas=fechas)}


@router.get("/shifts")
@comun._cierra_conexion
def shifts(request: Request, person_id: int = Depends(identity.current_person_id)):
    conn, person, t = comun._ctx(person_id)
    turnos_on = db.trabaja_turnos_si(conn, person_id)
    if not turnos_on:
        raise HTTPException(404)
    rows = conn.execute(
        "SELECT * FROM shift_batch WHERE person_id = ? AND status = 'proposed' ORDER BY received, extracted_at",
        (person_id,),
    ).fetchall()
    result_msg = None
    qp = request.query_params
    if qp.get("done") == "1":
        kept = int(qp.get("kept_manual", 0)) + int(qp.get("kept_newer", 0))
        batches_n, applied_n = int(qp.get("batches", 0)), int(qp.get("applied", 0))
        result_msg = t("shifts.confirm_all_result",
                       batches_frag=_frag(t, "shifts.confirm_all_batches", batches_n, batches=batches_n),
                       applied_frag=_frag(t, "shifts.confirm_all_applied", applied_n, applied=applied_n))
        if kept:
            result_msg += " " + t(_singular_key("shifts.confirm_all_kept", kept), n=kept)
    elif qp.get("undo_done") == "1":
        quitados, restaurados = int(qp.get("quitados", 0)), int(qp.get("restaurados", 0))
        result_msg = t("shifts.undo_result",
                       quitados_frag=_frag(t, "shifts.undo_quitados", quitados, quitados=quitados),
                       restaurados_frag=_frag(t, "shifts.undo_restaurados", restaurados, restaurados=restaurados))
    elif qp.get("undo_refused") == "1":
        result_msg = t("shifts.undo_refused")
    today_local = comun._today_local(person)
    resumen = turnos_costo.resumen(conn, person_id, hoy=today_local)
    semanas, strip_legend = _turnos_strip(conn, person_id, today_local, t)
    tira_resumen = _turnos_tira_resumen(t, semanas)
    # ORCH-CARLOS-DELEGATES-TIER-1-1 (the merge's own colour-key fix): the "no data" swatch in the
    # heat-map's colour key only when the strip actually has a calor-vacio cell to explain.
    tira_vacio = any(c["calor"] == "vacio" for s in semanas for c in s["celdas"])
    defs = comun._defs(conn)
    filas = _turnos_filas(t, defs, resumen)
    # BODY-SHIFTS-REDUNDANT-EMPTY-TABLE-1: the hero card above already names the one reason there is
    # no estimate (shifts.reason.*) -- five more rows each saying "sin datos del reloj" would only
    # repeat it. Drop the whole card when every row is empty; a partial row (at least one figure) is
    # informative on its own and keeps rendering exactly as before.
    costo_vacio = all(f["href"] is None for f in filas)
    ultima = _turnos_ultima_ctx(t, defs, resumen, today_local)
    # BODY-TURNO-FC-1: pure reads over the already-derived `turno_fc` table (two cheap SELECTs,
    # body/turno_fc.py's own estudio()) -- never a live recompute on this page render.
    pulso = _turno_fc_ctx(t, turno_fc.estudio(conn, person_id))
    perfil_hrv_raw = resumen.get("perfil_hrv")
    perfil_hrv = _perfil_hrv_ctx(t, perfil_hrv_raw, defs)
    # BODY-REVISION-TURNOS-TARJETAS-1 ruling 3: the headline and the caption under it must come
    # from the SAME computation -- when the HRV day-profile never returns to band, the headline
    # says so instead of showing a day count (resumen's own, 5-metric, historical median) that the
    # caption underneath would otherwise contradict.
    patron_hrv = turnos_costo.frase_patron(perfil_hrv_raw, "hrv_last_night")
    hero_no_vuelve = patron_hrv is not None and patron_hrv["kind"] == "no_vuelve"
    hero_no_vuelve_offset = _perfil_offset_palabra(t, patron_hrv["peor"]) if hero_no_vuelve else None
    cuerpo_ctx = _cuerpo_turnos_ctx(t, conn, person_id, today_local)
    hero_dias = resumen["dias_recuperacion"]
    # BODY-REDISENO-2-TURNOS-M fix 3: ONE turno_de_hoy call, shared by the figure card and the
    # nights-like-last-night block so both read the same recovery state.
    hoy_info = turnos_costo.turno_de_hoy(conn, person_id, today_local)
    figura = _figura_estado_ctx(t, conn, person_id, today_local, resumen, hoy_info)
    proximos = _proximos_ctx(t, conn, person_id, today_local)
    noches_like = _noches_like_ctx(t, conn, person_id, today_local, defs, hoy_info)
    hogar_linea = _hogar_linea_ctx(t, conn, person_id, today_local)
    costo_ctx = {"hero_dias": hero_dias, "motivo": resumen["motivo"],
                 "hero_no_vuelve": hero_no_vuelve, "hero_no_vuelve_offset": hero_no_vuelve_offset,
                 "hero_cost_sentence": _hero_cost_sentence(t, hero_dias) if hero_dias is not None else None,
                 "filas": filas, "costo_vacio": costo_vacio, "semanas": semanas, "strip_legend": strip_legend,
                 "tira_resumen": tira_resumen, "tira_vacio": tira_vacio, "dias_letra": t("date.days_letter"),
                 "ultima": ultima, "pulso": pulso, "perfil_hrv": perfil_hrv, "cuerpo": cuerpo_ctx,
                 "figura": figura, "proximos": proximos, "noches_like": noches_like,
                 "hogar_linea": hogar_linea, "hero_img": _HERO_TURNOS}
    tiene_patron = patron_turnos.leer(conn, person_id) is not None
    # ORCH-CARLOS-DELEGATES-TIER-1-1 ruling 1: the same _historial_filas call, made ONCE per
    # request regardless of which branch below renders -- the history must stay visible (with its
    # own Deshacer) while a proposal is pending, not only once the inbox is empty.
    historial = _historial_filas(t, conn, person_id)
    if len(rows) > 1:
        summary = shift_import.summary_proposed(conn, person_id)
        batches = [
            {"batch": dict(b), "received_date": _batch_date(t, b["received"]),
             "preview": _patron_preview_ctx(t, shift_import.preview(conn, b["id"]))}
            for b in rows
        ]
        many_mixed = any(b["kind"] == "pattern" for b in rows)
        return comun._render("shifts.html", t=t, tab="shifts", batch=None, many=True, batches=batches,
                       many_mixed=many_mixed,
                       summary_from=t.month_year(date.fromisoformat(summary["first_day"])),
                       summary_to=t.month_year(date.fromisoformat(summary["last_day"])),
                       files_frag=_frag(t, "shifts.confirm_files", len(rows), n=len(rows)),
                       proposals_frag=_frag(t, "shifts.confirm_proposals", len(rows), n=len(rows)),
                       summary_days_frag=_frag(t, "shifts.confirm_days", summary["day_count"],
                                               days=summary["day_count"]),
                       summary_nights_frag=_frag(t, "shifts.confirm_nights", summary["night_count"],
                                                 nights=summary["night_count"]),
                       historial=historial, result_msg=result_msg, turnos=turnos_on,
                       tiene_patron=tiene_patron, **costo_ctx)
    if rows:
        proposed = rows[0]
        prev = _patron_preview_ctx(t, shift_import.preview(conn, proposed["id"]))
        return comun._render("shifts.html", t=t, tab="shifts", batch=dict(proposed), many=False,
                       received_date=_batch_date(t, proposed["received"]), preview=prev,
                       historial=historial, result_msg=result_msg,
                       turnos=turnos_on, tiene_patron=tiene_patron, **costo_ctx)
    return comun._render("shifts.html", t=t, tab="shifts", batch=None, many=False,
                   historial=historial, result_msg=result_msg, turnos=turnos_on, tiene_patron=tiene_patron,
                   **_alcance_confirmado_ctx(t, conn, person_id, today_local), **costo_ctx)


def _patron_preview_ctx(t: T, prev: dict) -> dict:
    """Adds the short from/to dates a pattern batch's card reads ("del X al Y") to shift_import.preview()'s
    own dict, without changing its existing keys. `kept_note` (BODY-TURNOS-PERFIL-DIA-1-M fix 4) is
    the singular/plural sentence for `prev['kept_days']`'s own count, through the same `_singular_key`
    mechanism `shifts.perfil.caption` already uses -- None when there is nothing kept to report.
    `days_frag`/`nights_frag` (BODY-TURNOS-PERFIL-LEGIBLE-1 ruling 3) are the two counts'
    singular-aware fragments shifts.confirm_summary/_patron plug in, each taking its own day/night
    count rather than carrying a bare {days}/{nights} of its own."""
    kept_n = len(prev["kept_days"])
    return {**prev,
            "from_date": comun._short_date(t, date.fromisoformat(prev["first_day"])) if prev["first_day"] else None,
            "to_date": comun._short_date(t, date.fromisoformat(prev["last_day"])) if prev["last_day"] else None,
            "kept_note": t(_singular_key("shifts.kept_note", kept_n), n=kept_n) if kept_n else None,
            "days_frag": _frag(t, "shifts.confirm_days", prev["day_count"], days=prev["day_count"]),
            "nights_frag": _frag(t, "shifts.confirm_nights", prev["night_count"], nights=prev["night_count"])}


def _turnos_bloque_linea(t: T, b: dict, hoy: date) -> str:
    inicio = comun._short_date(t, date.fromisoformat(b["inicio"]))
    fin_dt = date.fromisoformat(b["fin"])
    fin = comun._short_date(t, fin_dt)
    if b["recuperacion_dias"] is not None:
        recuperacion = t("shifts.como_bloque_dias", n=b["recuperacion_dias"])
    else:
        ventana_post = turnos_costo.MODELO["ventana_post"]
        ultimo_dia = fin_dt + timedelta(ventana_post + turnos_costo.MODELO["dias_estables"] - 1)
        recuperacion = (t("shifts.sin_dato_corto") if ultimo_dia > hoy
                        else t("shifts.como_bloque_mas_de", n=ventana_post))
    return t("shifts.como_bloque", inicio=inicio, fin=fin, dias=b["dias"], recuperacion=recuperacion)


@router.get("/shifts/como")
@comun._cierra_conexion
def shifts_como(person_id: int = Depends(identity.current_person_id)):
    conn, person, t = comun._ctx(person_id)
    if not db.trabaja_turnos_si(conn, person_id):
        raise HTTPException(404)
    today_local = comun._today_local(person)
    resumen = turnos_costo.resumen(conn, person_id, hoy=today_local)
    bloques = [_turnos_bloque_linea(t, b, today_local) for b in resumen["bloques"]]
    n_bloques, n_con_recuperacion = len(resumen["bloques"]), resumen["bloques_con_recuperacion"]
    # BODY-TURNOS-PERFIL-LEGIBLE-1 ruling 3: each count's own singular-aware fragment, joined by
    # shifts.como_bloques -- never a sentence carrying both {n} and {con} bare.
    como_bloques_txt = t("shifts.como_bloques",
                         n_frag=_frag(t, "shifts.como_bloques_n", n_bloques, n=n_bloques),
                         con_frag=_frag(t, "shifts.como_bloques_con", n_con_recuperacion, con=n_con_recuperacion))
    return comun._render("how.html", t=t, tab="shifts", modo="turnos", version=resumen["version"],
                   como_bloques_txt=como_bloques_txt,
                   n_estables=turnos_costo.MODELO["dias_estables"], n_referencia=turnos_costo.REFERENCIA_DIAS,
                   bloques=bloques, turnos=True)


@router.post("/shifts/confirm")
@comun._cierra_conexion_async
async def shifts_confirm(request: Request, person_id: int = Depends(identity.current_person_id)):
    conn, _, _ = comun._ctx(person_id)
    if not db.trabaja_turnos_si(conn, person_id):
        raise HTTPException(404)
    batch_id = parse_qs((await request.body()).decode()).get("batch_id", [""])[0]
    if batch_id.isdigit():
        _owned_batch_or_404(conn, int(batch_id), person_id)
        try:
            shift_import.confirm(conn, int(batch_id))
        except (shift_import.ImportRefused, shift_import.SlotIndexMissing):
            pass
    return RedirectResponse("/shifts", status_code=303)


@router.post("/shifts/confirm-all")
@comun._cierra_conexion_async
async def shifts_confirm_all(person_id: int = Depends(identity.current_person_id)):
    conn, _, _ = comun._ctx(person_id)
    if not db.trabaja_turnos_si(conn, person_id):
        raise HTTPException(404)
    try:
        result = shift_import.confirm_all(conn, person_id)
    except (shift_import.ImportRefused, shift_import.SlotIndexMissing):
        return RedirectResponse("/shifts", status_code=303)
    return RedirectResponse(
        f"/shifts?done=1&batches={result['batches']}&applied={result['days_applied']}"
        f"&kept_manual={result['days_kept_manual']}&kept_newer={result['days_kept_newer']}"
        f"{comun._ancla('resultado')}",
        status_code=303,
    )


@router.post("/shifts/dismiss")
@comun._cierra_conexion_async
async def shifts_dismiss(request: Request, person_id: int = Depends(identity.current_person_id)):
    conn, _, _ = comun._ctx(person_id)
    if not db.trabaja_turnos_si(conn, person_id):
        raise HTTPException(404)
    batch_id = parse_qs((await request.body()).decode()).get("batch_id", [""])[0]
    if batch_id.isdigit():
        _owned_batch_or_404(conn, int(batch_id), person_id)
        shift_import.dismiss(conn, int(batch_id))
    return RedirectResponse("/shifts", status_code=303)


@router.post("/shifts/undo")
@comun._cierra_conexion_async
async def shifts_undo(request: Request, person_id: int = Depends(identity.current_person_id)):
    conn, _, _ = comun._ctx(person_id)
    if not db.trabaja_turnos_si(conn, person_id):
        raise HTTPException(404)
    batch_id = parse_qs((await request.body()).decode()).get("batch_id", [""])[0]
    if not batch_id.isdigit():
        return RedirectResponse("/shifts", status_code=303)
    _owned_batch_or_404(conn, int(batch_id), person_id)
    try:
        resultado = shift_import.undo(conn, person_id, int(batch_id))
    except shift_import.UndoRefused:
        return RedirectResponse(f"/shifts?undo_refused=1{comun._ancla('resultado')}", status_code=303)
    quitados = resultado["days_restored"] + resultado["days_emptied"] + resultado["days_kept_manual"]
    return RedirectResponse(
        f"/shifts?undo_done=1&quitados={quitados}&restaurados={resultado['days_restored']}"
        f"{comun._ancla('resultado')}",
        status_code=303,
    )


_PATRON_DEFAULT_DIAS = 7
_PATRON_DEFAULT_HORIZONTE = 8


def _patron_dias(raw: str | None, guardado: dict | None) -> int:
    try:
        n = int(raw)
    except (TypeError, ValueError):
        n = len(guardado["cycle"]) if guardado else _PATRON_DEFAULT_DIAS
    return max(1, min(56, n))


def _patron_filas(t: T, cycle: list[dict], start_day: date, errores: dict[int, str] | None = None) -> list[dict]:
    errores = errores or {}
    filas = []
    for i, entry in enumerate(cycle):
        codigo = errores.get(i)
        filas.append({
            "idx": i,
            "n": i + 1,
            "label": t("patron.dia_label", n=i + 1, fecha=t.long_date(start_day + timedelta(i))),
            "kind": entry.get("kind") or "off",
            "start": entry.get("start") or "",
            "end": entry.get("end") or "",
            "error": t("patron.error." + codigo) if codigo else None,
        })
    return filas


@router.get("/shifts/patron")
@comun._cierra_conexion
def shifts_patron(request: Request, person_id: int = Depends(identity.current_person_id)):
    conn, person, t = comun._ctx(person_id)
    if not db.trabaja_turnos_si(conn, person_id):
        raise HTTPException(404)
    guardado = patron_turnos.leer(conn, person_id)
    dias = _patron_dias(request.query_params.get("dias"), guardado)
    start_day = date.fromisoformat(guardado["start_day"]) if guardado else comun._today_local(person)
    horizon_weeks = guardado["horizon_weeks"] if guardado else _PATRON_DEFAULT_HORIZONTE
    cycle = guardado["cycle"] if guardado and len(guardado["cycle"]) == dias else (
        [{"kind": "off", "start": None, "end": None}] * dias)
    return comun._render("shift_pattern.html", t=t, tab="shifts", turnos=True, dias=dias,
                   start_day=start_day.isoformat(), horizon_weeks=horizon_weeks,
                   filas=_patron_filas(t, cycle, start_day), tiene_patron=guardado is not None)


@router.post("/shifts/patron")
@comun._cierra_conexion_async
async def shifts_patron_save(request: Request, person_id: int = Depends(identity.current_person_id)):
    conn, person, t = comun._ctx(person_id)
    if not db.trabaja_turnos_si(conn, person_id):
        raise HTTPException(404)
    f = await comun._form(request)
    dias = _patron_dias(f.get("dias"), None)
    try:
        start_day = date.fromisoformat(f.get("start_day") or "")
    except ValueError:
        start_day = comun._today_local(person)
    try:
        horizon_weeks = max(1, min(26, int(f.get("horizon_weeks", ""))))
    except ValueError:
        horizon_weeks = _PATRON_DEFAULT_HORIZONTE

    cycle = []
    for i in range(dias):
        kind = f.get(f"kind_{i}") or "off"
        if kind == "off":
            cycle.append({"kind": "off", "start": None, "end": None})
        else:
            cycle.append({"kind": kind, "start": f.get(f"start_{i}") or None, "end": f.get(f"end_{i}") or None})

    try:
        patron_turnos.validar(cycle)
    except patron_turnos.PatronInvalido as e:
        errores = {err["index"]: err["code"] for err in e.errors if err["index"] is not None}
        errores_ciclo = [t("patron.error." + err["code"]) for err in e.errors if err["index"] is None]
        # ORCH-CARLOS-DELEGATES-TIER-1-1 ruling 2: the body this route already rendered on a
        # validation failure was always right (every value kept, each row's own error) -- only its
        # status code was wrong (200 instead of 400).
        resp = comun._render("shift_pattern.html", t=t, tab="shifts", turnos=True, dias=dias,
                       start_day=start_day.isoformat(), horizon_weeks=horizon_weeks,
                       filas=_patron_filas(t, cycle, start_day, errores),
                       errores_ciclo=errores_ciclo,
                       tiene_patron=patron_turnos.leer(conn, person_id) is not None)
        resp.status_code = 400
        return resp

    patron_turnos.guardar(conn, person_id, start_day.isoformat(), cycle, horizon_weeks)
    patron_turnos.proponer(conn, person_id, comun._today_local(person))
    return RedirectResponse("/shifts", status_code=303)


@router.post("/shifts/patron/quitar")
@comun._cierra_conexion_async
async def shifts_patron_quitar(person_id: int = Depends(identity.current_person_id)):
    conn, _, _ = comun._ctx(person_id)
    if not db.trabaja_turnos_si(conn, person_id):
        raise HTTPException(404)
    patron_turnos.quitar(conn, person_id)
    for r in conn.execute(
        "SELECT id FROM shift_batch WHERE person_id = ? AND status = 'proposed' AND kind = 'pattern'",
        (person_id,),
    ).fetchall():
        shift_import.dismiss(conn, r["id"])
    return RedirectResponse("/shifts", status_code=303)
