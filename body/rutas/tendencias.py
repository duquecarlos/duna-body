"""Tendencias (BODY-WEB-ESTRUCTURA-7): the `/trends` screen -- a painted hero, the figure with its
biggest-mover sentence, the measures grid and their full charts, what pulled readiness down most
often, fasted vs. fed, and "Ver todas las medidas" (BODY-REDISENO-2-TENDENCIAS)."""
from __future__ import annotations

import hashlib
import html
import re
from collections import Counter
from datetime import date, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse

from .. import ayuno_entreno, baselines, db, entreno_racha, fuentes, graficos_eje, \
    identity, profile, readiness, turnos_costo, viajes
from ..catalogo_tendencias import TODAS
from ..desplazamiento_import import FUENTE as _FUENTE_COMMUTE
from ..i18n import T
from ..lector import Lector
from . import comun

# BODY-REDISENO-2-TENDENCIAS ruling B: the painted hero -- rendered only when the art file exists
# (the six scene paintings land in a later slice), checked once at import, the same timing
# BODY-GIRO-IMAGENES-1's own art check uses, never a filesystem stat per request. A test patches
# this module attribute directly to exercise both the hero and the plain-title fallback.
_ESCENA_TENDENCIAS = comun.HERE / "static" / "escenas" / "tendencias.webp"
HERO_DISPONIBLE = _ESCENA_TENDENCIAS.exists()

router = APIRouter()

# BODY-DESPLAZAMIENTO-3 ruling 2: every reason class desplazamiento_import.validar can raise,
# mapped to its own i18n key -- an explicit dict, never a dynamic prefix built from the class name,
# the same choice body/rutas/hoy.py's own _RECOVERY_REASON_KEY already makes for the same reason
# (a new reason code is a one-line addition here, never an unreviewed dynamic key).
_FUENTE_MOTIVO_KEY = {
    "esquema": "fuente.motivo.esquema",
    "dia_malformado": "fuente.motivo.dia_malformado",
    "dia_duplicado": "fuente.motivo.dia_duplicado",
    "dia_futuro": "fuente.motivo.dia_futuro",
    "conteo_invalido": "fuente.motivo.conteo_invalido",
    "computed_at_malformado": "fuente.motivo.computed_at_malformado",
    "computed_at_mixto": "fuente.motivo.computed_at_mixto",
    "demasiado_grande": "fuente.motivo.demasiado_grande",
}


# BODY-GIRO-SOLO-3D-2 ruling 2: Tendencias' own 3D spin, restricted to the two layers its retired
# 2D figure actually showed (corazon, pulmones -- the generic whole-body view maps to piel, the
# spin's own external, unhighlighted layer) and the two neither ever tinted, same reason Turnos'
# own restricted set in body/rutas/turnos.py carries no estados/objetivo/lesion of its own.
_CAPAS_TENDENCIAS = ["corazon", "pulmones", "piel"]


# BODY-TENDENCIAS-ARREGLO-1 ruling 4 / BODY-TENDENCIAS-COHERENCIA-1 ruling 3: trends.r (7/30/90)
# maps onto the figure's own matching window; "all" and "month" (History -- the whole-history view
# and the one-month drill-down, neither one a 7/30/90 range) map to "30" instead of the old "90" --
# the figure's OWN 30-day window, read with `historia=True` (comun.construir_sistemas_texto) so
# its reference becomes the person's whole history before the last 30 days rather than the ranged
# 30-days-before one, and its caption reads "last 30 days" rather than "90".
_PERIODO_GIRO = {"7": "7", "30": "30", "90": "90"}


def _periodo_giro_desde_r(r: str) -> str:
    return _PERIODO_GIRO.get(r, "30")


def _cuerpo_tendencias_ctx(t: T, r: str, conn, person_id: int, today_local) -> dict:
    # BODY-GIRO-SISTEMAS-1 ruling 2: corazon and pulmones, the two systems this screen's retired
    # 2D figure showed -- never esqueleto/nervios, piel's own rule (comun.giro_ctx_base) already
    # restricts those two anyway through _CAPAS_TENDENCIAS.
    sistemas_texto = comun.construir_sistemas_texto(t, conn, person_id, today_local, ["corazon", "pulmones"],
                                                     historia=r in ("all", "month"))
    return {"caption": t("cuerpo.caption.tendencias"), "caption_limitada": None,
            "giro": comun.giro_ctx_base(t, _CAPAS_TENDENCIAS, periodo_control=False,
                                        periodo_inicial=_periodo_giro_desde_r(r),
                                        sistemas_texto=sistemas_texto)}


def _fuente_texto(t: T, conn, person_id: int, hoy: date) -> str:
    """BODY-DESPLAZAMIENTO-3 ruling 2: the commute group's one freshness line -- never imported,
    fresh, stale (appended), or the last upload's own refusal reason, in that priority: an error
    is the newest fact about this source, so it replaces the "datos hasta" line rather than
    standing beside it."""
    estado = fuentes.estado_fuente(conn, person_id, _FUENTE_COMMUTE, hoy)
    if estado is None:
        return t("fuente.nunca")
    if estado["error"]:
        return t("fuente.rechazada", motivo=t(_FUENTE_MOTIVO_KEY[estado["error"]]))
    texto = t("fuente.frescura", fecha=comun._short_date(t, date.fromisoformat(estado["ultimo_dia"])),
              fecha_imp=comun._short_date(t, datetime.fromisoformat(estado["importado_at"]).date()))
    if estado["desactualizada"]:
        texto += " " + t("fuente.desactualizada", dias=fuentes.FUENTES[_FUENTE_COMMUTE]["umbral_dias"])
    return texto


TREND_MIN_DAYS = 14  # body/profile.py's metric_profile() needs this many rows before a metric gets a card
SPARSE_KEYS = {"vo2max", "vo2max_cycling", "fitness_age"}  # Garmin updates these only after qualifying activities
RANGES = ["7", "30", "90", "all"]
GARMIN_MIN_MONTH_POINTS = 7  # body/profile.py's metric_profile() default -- a near-daily watch cadence
SELF_MIN_MONTH_POINTS = 2  # a weekly self-measured key's own floor (BODY-MEDIDA-PESO-1-M2), per origin
# BODY-SUENO-RESPIRACION-VISTA-1: comun.TREND_GROUPS' "night" group -- same honest caveat as
# Día's (BODY-ENTRENO-1-INV Q6), carried as the card's own note like trends.self_note.
NIGHT_CAVEAT_KEYS = {"sleep_spo2_avg", "sleep_respiration_avg"}


def _trend_days_have(conn, person_id: int) -> int:
    """How many days the best-covered trend metric already has, for the honest-gap message below
    TREND_MIN_DAYS -- a count, never a figure (BODY-SIN-FRICCION-1)."""
    placeholders = ",".join("?" * len(comun.TREND_KEYS))
    rows = conn.execute(
        f"SELECT COUNT(*) AS n FROM daily_metric WHERE person_id = ? AND metric_key IN ({placeholders}) "
        "GROUP BY metric_key",
        (person_id, *comun.TREND_KEYS),
    ).fetchall()
    return max((r["n"] for r in rows), default=0)


def _compare(t: T, k: str, d: dict, value, ref, spread: float, vs_key: str) -> tuple[str, str]:
    if value is None or ref is None:
        return "", "flat"
    diff = value - ref
    is_min = comun._is_minutes(k)
    dec = comun._decimales(k)
    # BODY-TENDENCIAS-COHERENCIA-1 ruling 2: the shared "is it different" rule (under 15% of the
    # REFERENCE spread -- ruling 1's own reference, never all-history's -- or an amount that
    # rounds to 0 AT THE METRIC'S OWN PRECISION, whole minutes for a minutes key, `dec` decimals
    # otherwise) that body/giro.py's own figure now reads too (BODY-MEDIDA-PESO-1-M2's original
    # "an arrow is only honest when the amount next to it is not 0" reasoning, unchanged).
    if profile.es_igual(diff, spread, 0 if is_min else dec):
        return t("delta.same"), "flat"
    amount = t.minutes(abs(diff)) if is_min else t.num(abs(diff), dec)
    cls = "flat" if d["better"] == "neutral" else ("good" if (diff > 0) == (d["better"] == "higher") else "bad")
    return f"{'↑' if diff > 0 else '↓'} {amount} {t(vs_key)}", cls


def _nights(conn, start: date, end: date, person_id: int) -> set[str]:
    return {r["day"] for r in conn.execute("SELECT day FROM shift WHERE person_id = ? AND kind = 'night' AND day "
                                           "BETWEEN ? AND ?", (person_id, start.isoformat(), end.isoformat()))}


def _marcas(conn, start: date, end: date, person_id: int) -> set[str]:
    """BODY-PERIODO-PANTALLAS-1: the window's own marked days (illness, travel, injury), read the
    same way `_nights` is -- one read per page, through db.dias_marcados' own per-connection cache,
    so a page with no period at all costs the one SELECT this already needed and nothing more."""
    return db.dias_marcados(conn, person_id, start.isoformat(), end.isoformat())


def _chart_aria(t: T, metric: str, start_label: str, end_label: str, months: bool = False) -> str:
    """Accessible name for a trend chart: the metric and its span in words, no figure in it (BODY-EJES-FECHAS-1).
    The connector words come from trends.aria_days / trends.aria_months in i18n, not literals here. A month span
    reads mid-sentence in Spanish, so its month names go lowercase here -- t.month_year itself still capitalizes,
    for the axis ends where they stand alone (BODY-EJES-FECHAS-1-M)."""
    if months and t.lang == "es":
        start_label, end_label = start_label.lower(), end_label.lower()
    key = "trends.aria_months" if months else "trends.aria_days"
    return t(key, metric=metric, desde=start_label, hasta=end_label)


def _medidas_count_txt(t: T, n: int) -> str:
    return t("trends.medidas_count_one") if n == 1 else t("trends.medidas_count_other", n=n)


def _rango_banda(fig: float | None, low: float, high: float) -> str | None:
    """A reading's status word against its own card's usual band -- the same p.low/p.high
    `_trend_card` already read, never a second read. None when the card carries no figure at all
    (no data in the picked range). Renamed from the retired KPI strip's own `_kpi_banda`
    (BODY-REDISENO-2-TENDENCIAS ruling 5): the band itself still flags a measure outside its own
    range on the measures grid (ruling 3), the strip that named it is gone."""
    if fig is None:
        return None
    if fig < low:
        return "abajo"
    if fig > high:
        return "arriba"
    return "dentro"


_N_POST_OFFSETS = sum(1 for o in turnos_costo.OFFSETS if o.startswith("post_"))


def _frase_patron_texto(t: T, frase: dict | None) -> str | None:
    """BODY-TENDENCIAS-LEYENDA-PATRON-1 ruling 2: renders turnos_costo.frase_patron's data-only
    spec into the one sentence a card shows -- the only place its words are built, so the
    assistant's leer_tendencias (ruling 3) can share the same spec without ever sharing this
    rendered text. The 'cuando'/'vuelta' time phrases are per-offset i18n keys (trends.patron.
    cuando.<offset>, trends.patron.vuelta.<offset>), never built from a figure; the post-offset
    count in the no_vuelve wording is read off OFFSETS, never typed as a literal "4"."""
    if frase is None:
        return None
    if frase["kind"] == "estable":
        return t("trends.patron.estable")
    peor = t("trends.patron.cuando." + frase["peor"])
    if frase["kind"] == "vuelve":
        vuelta = t("trends.patron.vuelta." + frase["vuelta"])
        return t("trends.patron.vuelve." + frase["direccion"], peor=peor, vuelta=vuelta)
    return t("trends.patron.no_vuelve." + frase["direccion"], peor=peor, n=_N_POST_OFFSETS)


# BODY-TENDENCIAS-RACHA-GRAFICO-1 ruling 3: the study card's own SVG bar chart -- one bar per week,
# a fixed viewBox at the real 375px card width (same derivation as body/rutas/turnos.py's own
# _PERFIL_WIDTH), thin enough to fit the whole watch history with no aggregation.
_RACHA_WIDTH = 313
_RACHA_TOP = 4
_RACHA_PLOT_H = 84
_RACHA_TICK_H = 6  # the night-shift tick strip under the bars
# BODY-TENDENCIAS-RACHA-GRAFICO-1-M2 (step 3): the month axis, drawn as <text> inside the svg
# itself instead of an HTML row under it, at the app's own small-text floor (body.css's ".tick"
# class, the same one body/rutas/turnos.py's axis labels use, through the shared
# body/graficos_eje.py -- ORCH-CARLOS-DELEGATES-TIER-1-1, replacing this module's own former
# byte-for-byte copy of the same character-count approximation).
_RACHA_LABEL_GAP_X = 8.0   # minimum clear gap kept between two adjacent month labels' own boxes
_RACHA_EDGE_PAD = 2.0      # inside the viewBox's own left/right edge
_RACHA_LABEL_H = 16        # height reserved below the tick strip for the month-label row
_RACHA_LABEL_BASELINE = 12  # the label text's own baseline, within that reserved row


def _racha_eje(t: T, semanas: list[dict], bw: float) -> list[dict]:
    """Up to 4 month-axis labels (ruling 3), each centred at the x of the first week of that
    month -- evenly chosen among every month-start week when there are more than 4. The first
    label (chronologically earliest) and every January carry the year (BODY-TENDENCIAS-RACHA-
    GRAFICO-1-M2 step 3); every other label is the short month name alone. A label too close to
    the viewBox's own edge anchors start/end instead of middle so it is never clipped, and a
    greedy left-to-right scan drops any label whose own box (the character-count estimate above)
    would come within _RACHA_LABEL_GAP_X of the one already kept, so no two labels ever sit less
    than that gap apart (BODY-TENDENCIAS-RACHA-GRAFICO-1-M3). The first label and the last are
    never the ones dropped -- a conflicting last candidate instead pops middle labels already kept
    until it clears or none are left to pop."""
    n = len(semanas)
    arranques: list[int] = []
    mes_anterior = None
    for i in range(n):
        d = date.fromisoformat(semanas[i]["lunes"])
        clave = (d.year, d.month)
        if clave != mes_anterior:
            arranques.append(i)
            mes_anterior = clave
    if len(arranques) > 4:
        k = 4
        arranques = sorted({arranques[round(j * (len(arranques) - 1) / (k - 1))] for j in range(k)})

    candidatos = []
    for pos, i in enumerate(arranques):
        d = date.fromisoformat(semanas[i]["lunes"])
        mes = t("date.months")[d.month - 1][:3]
        texto = f"{mes} {d.year}" if pos == 0 or d.month == 1 else mes
        candidatos.append((i * bw + bw / 2, texto))

    elegidos: list[tuple[float, str]] = [candidatos[0]]
    for idx in range(1, len(candidatos)):
        x, texto = candidatos[idx]
        mitad = graficos_eje.label_px(texto) / 2
        es_ultimo = idx == len(candidatos) - 1
        if es_ultimo:
            while len(elegidos) > 1:
                x_prev, texto_prev = elegidos[-1]
                if x - mitad >= x_prev + graficos_eje.label_px(texto_prev) / 2 + _RACHA_LABEL_GAP_X:
                    break
                elegidos.pop()
            elegidos.append((x, texto))
        else:
            x_prev, texto_prev = elegidos[-1]
            if x - mitad >= x_prev + graficos_eje.label_px(texto_prev) / 2 + _RACHA_LABEL_GAP_X:
                elegidos.append((x, texto))

    out = []
    for x, texto in elegidos:
        mitad = graficos_eje.label_px(texto) / 2
        if x - mitad < _RACHA_EDGE_PAD:
            anchor, tx = "start", _RACHA_EDGE_PAD
        elif x + mitad > _RACHA_WIDTH - _RACHA_EDGE_PAD:
            anchor, tx = "end", _RACHA_WIDTH - _RACHA_EDGE_PAD
        else:
            anchor, tx = "middle", x
        out.append({"x": tx, "anchor": anchor, "texto": texto})
    return out


def _racha_svg(t: T, semanas: list[dict], piso: int | None, turnos_on: bool, aria: str) -> str:
    n = len(semanas)
    max_sesiones = max(s["sesiones"] for s in semanas)
    # Ruling 4 (BODY-TENDENCIAS-RACHA-GRAFICO-1-M2 step 4): with a floor, the scale's own top sits
    # one session ABOVE the taller of the tallest week and the floor, so the dashed floor line
    # never sits flush with the viewBox's own top edge, and a week that reaches the floor visibly
    # touches or passes the line instead of looking capped by it.
    tope = max(max_sesiones, piso) + 1 if piso is not None else max(max_sesiones, 1)
    top, h = _RACHA_TOP, _RACHA_PLOT_H
    base_y = top + h
    bw = _RACHA_WIDTH / n
    bar_w = max(bw - 0.4, 0.4)
    out = []
    for i, s in enumerate(semanas):
        x0 = i * bw
        alto = (s["sesiones"] / tope) * h
        if alto > 0:
            cls = "c-body" if s["alcanza"] else "c-other"
            out.append(f'<rect x="{x0:.1f}" y="{base_y - alto:.1f}" width="{bar_w:.1f}" height="{alto:.1f}" '
                       f'class="{cls}"/>')
        if turnos_on and s["noche"]:
            out.append(f'<rect x="{x0:.1f}" y="{base_y + 2:.1f}" width="{bar_w:.1f}" height="3" class="c-night"/>')
    if piso is not None:
        y_piso = base_y - (piso / tope) * h
        out.append(f'<line x1="0" y1="{y_piso:.1f}" x2="{_RACHA_WIDTH}" y2="{y_piso:.1f}" class="stroke-muted" '
                   f'stroke-width="1.2" stroke-dasharray="4 4" vector-effect="non-scaling-stroke"/>')
    label_top = base_y + _RACHA_TICK_H
    label_y = label_top + _RACHA_LABEL_BASELINE
    for e in _racha_eje(t, semanas, bw):
        out.append(f'<text x="{e["x"]:.1f}" y="{label_y:.1f}" text-anchor="{e["anchor"]}" '
                   f'class="tick">{html.escape(e["texto"])}</text>')
    full_h = label_top + _RACHA_LABEL_H
    # BODY-TENDENCIAS-RACHA-GRAFICO-1-M2 step 3: the viewBox width already equals the card's own
    # drawn content width (_RACHA_WIDTH, same derivation as turnos.py's _PERFIL_WIDTH); the height
    # attribute is computed to equal the viewBox height too, so both axes scale 1:1 and the axis
    # text renders at its own declared size -- preserveAspectRatio="none" (which let x and y scale
    # independently and stretch the glyphs) is dropped rather than kept now that nothing needs it.
    return (f'<svg viewBox="0 0 {_RACHA_WIDTH} {full_h:.1f}" width="100%" height="{full_h:.1f}" role="img" '
            f'aria-label="{html.escape(aria)}" class="chart-svg">{"".join(out)}</svg>')


def _racha_semanas_txt(t: T, n: int) -> str:
    return t("trends.racha.semanas_one") if n == 1 else t("trends.racha.semanas_other", n=t.num(n))


def _racha_rango_meses(t: T, desde: date, hasta: date) -> str:
    """BODY-TENDENCIAS-RACHA-GRAFICO-1-M2 step 5: a figure's own month range, in short month names
    -- one month named once ("oct 2026"), two months sharing a year with the year once at the end
    ("oct–nov 2026"), two months across years with the year on both ("dic 2025–feb 2026")."""
    md, mh = t("date.months")[desde.month - 1][:3], t("date.months")[hasta.month - 1][:3]
    if (desde.year, desde.month) == (hasta.year, hasta.month):
        return f"{md} {desde.year}"
    if desde.year == hasta.year:
        return f"{md}–{mh} {hasta.year}"
    return f"{md} {desde.year}–{mh} {hasta.year}"


def _piso_y_opciones(conn, t: T, person_id: int) -> tuple[int | None, str | None, int | None, list[dict]]:
    """Rulings 1-2, resolved and read together in ONE SELECT (BODY-TENDENCIAS-RACHA-GRAFICO-1-M,
    statement ceiling): every active habit this person may read under the same scope
    `goals.goal_access`/`goal_scope_sql` apply (their own goals, or a household milestone goal's),
    joined with its own goal here instead of a separate `household.household_of` round trip -- the
    household check becomes one correlated subquery on `hogar_miembro` in this same statement. The
    person's own stored pick (body/db.py's racha_piso table) rides along as a scalar subquery on
    every row, rather than `db.racha_piso_habit_id`'s own separate read. Filtered in Python to the
    weekly, correctly-assigned habits (ruling 2's picker, and the only ids a POST to
    /trends/racha-piso may name). The floor (ruling 1) is whichever of those, if any, matches the
    pick. Zero rows (no weekly habit this person may read at all) means no pick can resolve to a
    floor either way, so the raw stored id is not worth a second statement to recover then."""
    rows = conn.execute(
        "SELECT h.id, h.title, h.cadence, h.assignee_person_id, "
        "(SELECT habit_id FROM racha_piso WHERE person_id = ?) AS elegido FROM habit h "
        "JOIN goal g ON g.id = h.goal_id WHERE h.active = 1 AND (g.person_id = ? OR "
        "(g.visibility = 'household' AND g.kind = 'milestone' AND "
        "g.hogar_id = (SELECT hogar_id FROM hogar_miembro WHERE person_id = ?)))",
        (person_id, person_id, person_id),
    ).fetchall()
    habit_id_elegido = rows[0]["elegido"] if rows else None
    opciones = []
    piso = piso_titulo = None
    for h in rows:
        if h["assignee_person_id"] is not None and h["assignee_person_id"] != person_id:
            continue
        cadence = comun._habit_cadence(h)
        if cadence.get("per") != "week":
            continue
        texto = f"{h['title']} · {t('trends.racha.piso_opcion', n=t.num(cadence.get('times')))}"
        opciones.append({"id": h["id"], "texto": texto})
        if h["id"] == habit_id_elegido:
            piso, piso_titulo = cadence.get("times"), h["title"]
    return piso, piso_titulo, habit_id_elegido, opciones


def _racha_ctx(t: T, conn, person_id: int, turnos_on: bool, hoy: date) -> dict | None:
    """The study card's whole context (ruling 3), or None when racha_semanal has nothing to show
    (no strength session ever) -- the card, including its picker, is absent then."""
    piso, _piso_titulo, piso_habit_id, opciones = _piso_y_opciones(conn, t, person_id)
    result = entreno_racha.racha_semanal(conn, person_id, piso=piso, hoy=hoy)
    if result is None:
        return None
    semanas = result["semanas"]
    titulo = t("trends.racha.titulo", mes=t.month_year(date.fromisoformat(result["desde"])))
    # BODY-REVISION-GRAFICOS-FIGURA-1 finding 11b: result["dias_historia"] is a calendar SPAN
    # (today minus this person's first ever activity row, watch or manual, entreno_racha.py's
    # own `primera`) -- a different measure from the page's top "days" (db.days_with_data's own
    # COUNT of distinct garmin-sourced daily_metric days, which can have gaps a span does not
    # see). The two numbers can legitimately differ, so the label names its own subject instead
    # of echoing the top count's "days with data" claim.
    sub = t("trends.racha.sub", dias=t.num(result["dias_historia"]))
    piso_nota = t("trends.racha.piso_nota", piso=t.num(piso)) if piso is not None else None
    noche_nota = t("trends.racha.noche_nota") if turnos_on else None
    primera = date.fromisoformat(semanas[0]["lunes"])
    ultima = date.fromisoformat(semanas[-1]["lunes"]) + timedelta(6)
    aria = t("trends.racha.aria", desde=comun._short_date(t, primera), hasta=comun._short_date(t, ultima))
    svg = _racha_svg(t, semanas, piso, turnos_on, aria)
    # BODY-REDISENO-2-TENDENCIAS ruling 5: the racha chart now goes through `profile.chart_figure`
    # too (the census Q4 gap) -- one readout point per week, no link (no single day/month to open
    # from a week's own bar, unlike every other chart on this page).
    n_semanas = len(semanas)
    puntos = [{"x": i / (n_semanas - 1) if n_semanas > 1 else 0.0,
               "label": f"{comun._short_date(t, date.fromisoformat(s['lunes']))}: {t.num(s['sesiones'])}"}
              for i, s in enumerate(semanas)]
    svg = profile.chart_figure(svg, puntos)
    figuras = []
    if piso is not None:
        mas_larga = result.get("mas_larga")
        if mas_larga:
            rango = _racha_rango_meses(t, date.fromisoformat(mas_larga["inicio"]),
                                       date.fromisoformat(mas_larga["fin"]) + timedelta(6))
            figuras.append({"valor": _racha_semanas_txt(t, mas_larga["semanas"]),
                           "texto": t("trends.racha.mas_larga_txt", piso=t.num(piso), rango=rango)})
        term = result.get("terminadas_en_noche")
        if turnos_on and term and term["de"]:
            figuras.append({"valor": t("trends.racha.terminadas_valor", n=t.num(term["n"]), de=t.num(term["de"])),
                           "texto": t("trends.racha.terminadas_txt")})
        actual = result.get("actual")
        if actual:
            figuras.append({"valor": _racha_semanas_txt(t, actual["semanas"]), "texto": t("trends.racha.actual_txt")})
    return {
        "titulo": titulo, "sub": sub, "piso_nota": piso_nota, "noche_nota": noche_nota, "svg": svg,
        "figuras": figuras, "opciones": opciones, "piso_habit_id": piso_habit_id,
    }


# BODY-TENDENCIAS-ARREGLO-1 ruling 3: body/profile.py's window_svg/month_svg (out of this slice's
# own touches) draw one <rect> per invisible hit target and per shaded day, every one of them the
# SAME width/height within a card (that card's own day-step and plot height; only x and class
# differ) -- measured at up to 130 such rects on one r=90 card, ~40% of its own 27.8 KB. Collapsing
# that single repeated geometry into one <defs><rect> referenced by <use> -- the "shared SVG defs/
# symbol" ruling 3 names -- is done HERE on profile.py's own returned string, never inside
# profile.py itself (out of touches): the drawn rect is byte-for-byte the same size and position,
# only how it is spelled shrinks. A card whose matching rects do not all share one (width, height)
# -- none do today, but a future profile.py version might stop guaranteeing it -- is returned
# untouched rather than risk collapsing two different sizes into one.
_RECT_UNIFORME = re.compile(r'<rect x="([^"]+)" y="0" width="([^"]+)" height="([^"]+)" class="([^"]+)"/>')


def _compactar_svg(svg: str) -> str:
    rects = _RECT_UNIFORME.findall(svg)
    if len(rects) < 2:
        return svg
    geometrias = {(w, h) for _, w, h, _c in rects}
    if len(geometrias) != 1:
        return svg
    (ancho, alto), = geometrias
    rid = "u" + hashlib.sha1(svg.encode()).hexdigest()[:10]

    def _usar(m: re.Match) -> str:
        return f'<use href="#{rid}" x="{m.group(1)}" class="{m.group(4)}"/>'

    compacto = _RECT_UNIFORME.sub(_usar, svg)
    apertura = re.search(r"<svg[^>]*>", compacto)
    if not apertura:
        return svg
    defs = f'<defs><rect id="{rid}" width="{ancho}" height="{alto}"/></defs>'
    return compacto[:apertura.end()] + defs + compacto[apertura.end():]


def _trend_card(t: T, defs: dict, k: str, start, end, nights, marcas, viaje_dias, profiles: dict,
                 windows_by_key: dict, patrones: dict, referencias_por_clave: dict):
    """One card -- own baseline, honest gaps, night shading, the month tap -- built the same way for the
    default 9 and every extra metric behind "Ver todas las medidas" (DESIGN rules 3, 6, 7). A
    self-measured key (BODY-ENTRENO-MEDIDA-1) gets a card from its first value instead of waiting
    for TREND_MIN_DAYS worth of watch-sized history -- there is no cadence to wait on. Below
    baselines.MIN_DAYS of self-measured values, p.low/p.high are not yet an honest normal range (as
    few as one point collapses them to a single repeated value) -- the card carries no delta, no
    normal-range legend and no band, and a count line instead (BODY-ENTRENO-TOOLS-1-M fix 3).

    profiles and windows_by_key are read once for every key the whole route needs (BODY-AGUJETAS-1-B)
    -- this card never queries the database itself, so its own cost does not grow with the catalogue.

    BODY-TENDENCIAS-COHERENCIA-1 ruling 4: the delta's own REFERENCE now comes from
    `referencias_por_clave` (`profile.referencias`, ruling 1's shared rule, read once for the whole
    page) instead of `w.prev_mean` (the same-length window right before, never widened to 30 days
    for a short range, never excluding marked days) or `p.all_mean` (all-history, which INCLUDES
    the judged period itself) -- `p.low`/`p.high` stay the band's own all-history normal range,
    drawn for context exactly as before; only the delta's comparison changes."""
    d = defs[k]
    p = profiles.get(k)
    if not p:
        return None, None
    pocas = d["origen"] == "self" and p.days < baselines.MIN_DAYS
    spread = p.high - p.low
    metric_label = t("metric." + k)
    valor_fmt = lambda v: comun._fig_unit(t, k, v, defs)
    ref = referencias_por_clave.get(k)
    if pocas or ref is None:
        delta, cls = "", "flat"
    else:
        vs_key = "trends.vs_hist" if (start is None) else "trends.vs_usual"
        delta, cls = _compare(t, k, d, ref.judged_mean, ref.ref_mean, ref.ref_high - ref.ref_low, vs_key)
    if start:
        w = windows_by_key[k]
        etiqueta_dia = lambda day: comun._short_date(t, day)
        aria = _chart_aria(t, metric_label, etiqueta_dia(w.start), etiqueta_dia(w.end))
        fig, svg = w.mean, profile.window_svg(w, p.low, p.high, nights, etiqueta_dia=etiqueta_dia, aria_label=aria,
                                              valor_fmt=valor_fmt, link_label=t("trends.chart_open_day"),
                                              banda=not pocas, marcas=marcas, viajes=viaje_dias)
        svg = _compactar_svg(svg)
    else:
        etiqueta_mes = lambda m: t.month_year(date.fromisoformat(m + "-01"))
        aria = (_chart_aria(t, metric_label, etiqueta_mes(p.months[0][0]), etiqueta_mes(p.months[-1][0]), months=True)
                if len(p.months) >= 2 else None)
        fig, svg = p.last30, profile.month_svg(p, etiqueta_mes=etiqueta_mes, aria_label=aria,
                                               valor_fmt=valor_fmt, link_label=t("trends.chart_open_month"))
        svg = _compactar_svg(svg)
    card = {"key": k, "question": t("trends.q." + k), "est": d["kind"] == "estimated",
            "last30": comun._value(t, k, fig), "unit": comun._unit(t, d) if fig is not None else "", "delta": delta,
            "cls": cls, "svg": svg, "low": comun._value(t, k, p.low), "high": comun._value(t, k, p.high),
            "sparse": k in SPARSE_KEYS, "self": d["origen"] == "self", "subtitle": None,
            "pocas": pocas, "conteo": _medidas_count_txt(t, p.days) if pocas else None,
            "caveat": k in NIGHT_CAVEAT_KEYS, "patron": patrones.get(k),
            "banda": None if pocas else _rango_banda(fig, p.low, p.high)}
    return card, p


# BODY-REDISENO-2-TENDENCIAS ruling 2: the figure's own "biggest mover" sentence -- pure, over
# data `trends()` already read (profiles/referencias_por_clave, BODY-AGUJETAS-1-B), zero new SQL
# of its own (the ONE new batched read is `profile.referencias`, read once for the whole page,
# shared with the trend tile's own delta -- ruling 4 below).
#
# BODY-REDISENO-2-TENDENCIAS-PULIDO-1-M: v1 compared the period to `p.all_mean`, which already
# includes the period being judged -- for a flat shift of size `delta` held over `p` of a key's
# `N` history days, v1's own numerator works out to `delta*(1-p/N)`, UNDER `delta` for a shift of
# any size (measured by PULIDO-1). v2's mean reference never includes the period, but still read
# at MONTH granularity (`windows_by_key[k].prev_mean`/`p.prev30`, never excluding marked days, and
# a 7-day window's own reference never widened to 30 days).
#
# BODY-TENDENCIAS-COHERENCIA-1 ruling 4: v3 reads `profile.referencias` (ruling 1's own shared,
# day-level reference, marked days excluded, never overlapping the judged period) for BOTH the
# mean and the spread -- `|judged_mean - ref_mean| / (ref_high - ref_low)`, the SAME quantities
# the trend tile's own delta now reads (`_trend_card` above), never a month-level approximation of
# them. `MOVER_MIN_SPREAD` re-measured on this slice's own demo fixture and on
# tests/test_rediseno_2_tendencias.py's synthetic cases -- see this slice's own ledger entry for
# every distance measured and why 0.5 still separates a real shift from pure noise under v3.
MOVER_VERSION = "v3"
MOVER_MIN_SPREAD = 0.5  # half the person's own normal-range width


def _biggest_mover(defs: dict, profiles: dict, referencias_por_clave: dict, keys: list[str]) -> dict | None:
    """The default measure (`keys`, TREND_KEYS) whose judged mean moved furthest from its own
    ruling-1 REFERENCE mean, in units of that reference's own spread -- never a 'neutral'-
    direction metric (no honest better/worse to report), a self-measured key too sparse for its
    band to mean anything yet (the same `pocas` gate `_trend_card` uses), or a key whose reference
    itself reads None (too few judged or reference days, ruling 1's own floor -- this replaces
    v2's own separate `_antes_dias`/`baselines.MIN_DAYS` check, now redundant with it)."""
    mejor = None
    for k in keys:
        p = profiles.get(k)
        if p is None:
            continue
        d = defs[k]
        if d["better"] == "neutral":
            continue
        if d["origen"] == "self" and p.days < baselines.MIN_DAYS:
            continue
        ref = referencias_por_clave.get(k)
        if ref is None:
            continue
        spread = ref.ref_high - ref.ref_low
        if not spread:
            continue
        distancia = abs(ref.judged_mean - ref.ref_mean) / spread
        if distancia < MOVER_MIN_SPREAD:
            continue
        if mejor is None or distancia > mejor["distancia"]:
            mejor = {"key": k, "distancia": distancia,
                     "mejor": (ref.judged_mean > ref.ref_mean) == (d["better"] == "higher")}
    return mejor


def _mover_noche_frase(t: T, perfiles_turno: dict, k: str, hay_noche: bool) -> str | None:
    """BODY-TENDENCIAS-COHERENCIA-1 ruling 5: the mover sentence never gets `trends.patron.
    vuelve.*` glued on with no check that it agrees -- a SEPARATE sentence, new keys `trends.
    mover.noches.sube`/`baja`, follows only when the judged period itself holds at least one
    night block AND the shift-cost model's own pattern for this exact metric is of the "vuelve"
    kind (returns to the person's own range after a night block); otherwise None, nothing
    appended, same as a metric with no scored pattern at all."""
    if not hay_noche:
        return None
    p = perfiles_turno.get(k)
    if p is None:
        return None
    frase = turnos_costo.frase_patron(p, k)
    if frase is None or frase["kind"] != "vuelve":
        return None
    peor = t("trends.patron.cuando." + frase["peor"])
    vuelta = t("trends.patron.vuelta." + frase["vuelta"])
    return t("trends.mover.noches." + frase["direccion"], peor=peor, vuelta=vuelta)


def _mover_ctx(t: T, defs: dict, profiles: dict, referencias_por_clave: dict, keys: list[str],
               perfiles_turno: dict, hay_noche: bool) -> dict | None:
    mover = _biggest_mover(defs, profiles, referencias_por_clave, keys)
    if mover is None:
        return None
    k = mover["key"]
    metric_label = t("metric." + k)
    if mover["mejor"]:
        frase = t("trends.mover.mejor", metric=metric_label)
    else:
        frase = t("trends.mover.peor", metric=metric_label)
    return {"key": k, "frase": frase, "noche": _mover_noche_frase(t, perfiles_turno, k, hay_noche)}


# BODY-REDISENO-2-TENDENCIAS ruling 3: the measures grid's own small chart -- a plain band+line
# sparkline, no axis, no month/day labels (the full chart below still carries those). NOT wrapped
# in `profile.chart_figure` (ruling D's own default): tests/test_pulido_2.py, outside this
# slice's own `touches`, sweeps every `<figure class="chart">` on /trends and asserts each one's
# own points carry a real "day" -- true of every chart before this slice, since every one of them
# opened a day or a month. This sparkline is decorative only (it carries no page of its own to
# open; "a link to its full chart" is the plain taplink beside it), so it stays a bare `<svg>`
# rather than widen that test's own assumption from outside the files this slice may touch.
# `profile._y_scale` is that module's own private helper (an underscore name, never reached from
# outside it); the scale math is simple enough to keep as its own small closure here instead.
_MINI_WIDTH = 160
_MINI_HEIGHT = 36


def _mini_valores(w: "profile.Window", start: date, end: date) -> list[float]:
    """The window's own values, in day order, gaps skipped -- unlike `window_svg`'s honest-gap
    line, this sparkline is decorative only (the full chart below it still shows the real gaps)."""
    dias = [start + timedelta(i) for i in range((end - start).days + 1)]
    return [w.values[d.isoformat()] for d in dias if d.isoformat() in w.values]


def _mini_svg(valores: list[float], low: float, high: float) -> str:
    if len(valores) < 2:
        return ""
    lo, hi = min(min(valores), low), max(max(valores), high)
    pad = (hi - lo) * 0.12 or 1
    lo, hi = lo - pad, hi + pad
    top, h = 2.0, _MINI_HEIGHT - 4.0

    def y(v: float) -> float:
        return top + h - (v - lo) / (hi - lo) * h

    step = _MINI_WIDTH / (len(valores) - 1)
    linea = " ".join(f"{i * step:.1f},{y(v):.1f}" for i, v in enumerate(valores))
    banda = (f'<rect x="0" y="{y(high):.1f}" width="{_MINI_WIDTH}" height="{max(1.0, y(low) - y(high)):.1f}" '
             f'class="c-inset"/>')
    return (f'<svg viewBox="0 0 {_MINI_WIDTH} {_MINI_HEIGHT}" width="100%" height="{_MINI_HEIGHT}" '
            f'aria-hidden="true" class="chart-svg medida-mini-svg">{banda}'
            f'<polyline fill="none" class="stroke-body" stroke-width="2" vector-effect="non-scaling-stroke" '
            f'stroke-linejoin="round" points="{linea}"/></svg>')


def _grid_card(t: T, k: str, card: dict, p: "profile.MetricProfile", w: "profile.Window | None",
               start: date | None, end: date | None) -> dict:
    """The measures grid's own small card (ruling 3): a name, a reading against the person's own
    range, and a sparkline -- a link to the SAME card's full chart, kept further down the page
    (ruling 3: "at its anchor", measured against a second disclosure in the ledger). `fuera` flags
    a reading outside the person's own band, for the outline ruling 3 asks for."""
    if card["pocas"]:
        svg = ""
    elif w is not None and start and end:
        svg = _mini_svg(_mini_valores(w, start, end), p.low, p.high)
    else:
        svg = _mini_svg([m[1] for m in p.months], p.low, p.high)
    return {"key": k, "nombre": t("metric." + k), "est": card["est"], "valor": card["last30"],
            "unidad": card["unit"], "delta": card["delta"], "cls": card["cls"], "svg": svg,
            "fuera": card["banda"] in ("abajo", "arriba")}


# BODY-REDISENO-2-TENDENCIAS ruling 4: "what pulled your readiness down" -- for each day in the
# page's own range, `readiness.compute`'s own weakest part, counted; bars for the top parts (at
# most 5, the whole WEIGHTS vocabulary), a sentence for the top one, with how many of its days
# came right after a night shift or a late (afternoon) one, only when shift data exists at all.
# One `Lector` for the whole range (BODY-RENDIMIENTO-2) -- `readiness.compute` then costs no SQL
# of its own; the shift-kind read below is the only other new statement, and only when turnos_on.
_PULLDOWN_TURNOS_KINDS = ("night", "afternoon")


# BODY-REDISENO-2-TENDENCIAS-M: the `part.*` keys stay lowercase (Hoy uses them mid-sentence), so
# this block upper-cases only the one rendered character, on its own output, never a second copy
# of those strings.
def _frase_mayus(texto: str) -> str:
    return texto[:1].upper() + texto[1:]


def _pulldown_ctx(t: T, conn, person_id: int, start: date | None, end: date | None,
                  all_days: list[str], turnos_on: bool) -> dict | None:
    if start and end:
        desde, hasta = start, end
    elif all_days:
        desde, hasta = date.fromisoformat(all_days[-1]), date.fromisoformat(all_days[0])
    else:
        return None
    lector = Lector(conn, person_id, (desde - timedelta(baselines.WINDOW_DAYS + 1)).isoformat(),
                    hasta.isoformat(), readiness.METRICS)
    dias_con_parte: list[tuple[date, str]] = []
    d = desde
    while d <= hasta:
        r = readiness.compute(conn, d.isoformat(), person_id, lector=lector)
        parte = readiness.weakest_part(r)
        if parte is not None:
            dias_con_parte.append((d, parte.key))
        d += timedelta(1)
    if not dias_con_parte:
        return None
    conteo = Counter(k for _, k in dias_con_parte)
    total = len(dias_con_parte)
    barras = [{"key": k, "label": _frase_mayus(t("part." + k)), "n": t.num(n),
              "pct": round(n / total * 100 / 5) * 5}
             for k, n in conteo.most_common(5)]
    top_key = conteo.most_common(1)[0][0]
    frase = t("trends.pulldown.frase", part=t("part." + top_key), n=t.num(conteo[top_key]), total=t.num(total))
    if turnos_on:
        filas = conn.execute(
            "SELECT day, kind FROM shift WHERE person_id = ? AND day BETWEEN ? AND ?",
            (person_id, (desde - timedelta(1)).isoformat(), hasta.isoformat())).fetchall()
        kind_por_dia = {f["day"]: f["kind"] for f in filas}
        turnos_n = sum(1 for d, k in dias_con_parte
                      if k == top_key and kind_por_dia.get((d - timedelta(1)).isoformat()) in _PULLDOWN_TURNOS_KINDS)
        frase += " " + t("trends.pulldown.turnos", n=t.num(turnos_n))
    return {"titulo": t("trends.pulldown.titulo"), "frase": _frase_mayus(frase), "barras": barras}


# BODY-REDISENO-2-TENDENCIAS-PULIDO-1 ruling 2: the aggregate card redrawn as the board shows it --
# two dots on a shared scale (strength sessions' own average HR, fasted vs fed) and one sentence,
# never the old per-type table (BODY-AYUNO-ENTRENO-1 ruling 3's own design, retired here: max HR and
# calories carried no sentence of their own and the mock drops both rows). Reads
# `ayuno_entreno.comparar_tendencias`'s existing output, never a second query -- only the
# strength_training group (the board's own caption names "strength sessions"), since that is the
# session this screen's own study card (racha) already tracks.
_AYUNO_SVG_W = 356
_AYUNO_SVG_H = 70
_AYUNO_SVG_PAD = 42
_AYUNO_SVG_LINE_Y = 28.0
_AYUNO_SVG_R = 9
_AYUNO_SVG_LABEL_Y = _AYUNO_SVG_LINE_Y + _AYUNO_SVG_R + 16
_AYUNO_SVG_LABEL_LINE_H = 13.0  # BODY-REDISENO-2-TENDENCIAS-PULIDO-1-M ruling: a close pair's
# second label drops exactly one tick-line lower rather than sideways (both stay centred on their
# own dot), height within _AYUNO_SVG_H's own floor below.


def _ayuno_svg(t: T, v_ayunas: float, v_comido: float) -> str:
    lo, hi = min(v_ayunas, v_comido), max(v_ayunas, v_comido)
    margen = max((hi - lo) * 0.4, 6.0)
    lo, hi = lo - margen, hi + margen
    plot_w = _AYUNO_SVG_W - 2 * _AYUNO_SVG_PAD

    def x(v: float) -> float:
        return _AYUNO_SVG_PAD + (v - lo) / (hi - lo) * plot_w

    x_ayunas, x_comido = x(v_ayunas), x(v_comido)
    aria = t("trends.ayuno.aria", ayunas=t.num(round(v_ayunas)), alimentado=t.num(round(v_comido)))
    label_ayunas = t("trends.ayuno.punto_ayunas", valor=t.num(round(v_ayunas)))
    label_comido = t("trends.ayuno.punto_alimentado", valor=t.num(round(v_comido)))
    # Ruling: the same character-count width estimate graficos_eje.label_px already gives every
    # other server-rendered chart's own axis text -- when the two centred labels' own boxes would
    # touch, the second (comido's) drops one line; the first (ayunas's) never moves, so a reader's
    # eye keeps the same dot-to-label habit either way.
    solapan = abs(x_comido - x_ayunas) < (graficos_eje.label_px(label_ayunas) + graficos_eje.label_px(label_comido)) / 2
    y_comido = _AYUNO_SVG_LABEL_Y + _AYUNO_SVG_LABEL_LINE_H if solapan else _AYUNO_SVG_LABEL_Y
    return (
        f'<svg viewBox="0 0 {_AYUNO_SVG_W} {_AYUNO_SVG_H}" width="100%" height="{_AYUNO_SVG_H}" role="img" '
        f'aria-label="{html.escape(aria)}" class="chart-svg ayuno-svg">'
        f'<line x1="{_AYUNO_SVG_PAD}" y1="{_AYUNO_SVG_LINE_Y:.0f}" x2="{_AYUNO_SVG_W - _AYUNO_SVG_PAD}" '
        f'y2="{_AYUNO_SVG_LINE_Y:.0f}" class="stroke-muted" stroke-width="2"/>'
        f'<circle cx="{x_ayunas:.1f}" cy="{_AYUNO_SVG_LINE_Y:.0f}" r="{_AYUNO_SVG_R}" class="c-amber"/>'
        f'<circle cx="{x_comido:.1f}" cy="{_AYUNO_SVG_LINE_Y:.0f}" r="{_AYUNO_SVG_R}" class="c-body"/>'
        f'<text x="{x_ayunas:.1f}" y="{_AYUNO_SVG_LABEL_Y:.0f}" text-anchor="middle" class="tick">'
        f'{html.escape(label_ayunas)}</text>'
        f'<text x="{x_comido:.1f}" y="{y_comido:.0f}" text-anchor="middle" class="tick">'
        f'{html.escape(label_comido)}</text>'
        f'</svg>'
    )


def _ayuno_frase(t: T, v_ayunas: float, v_comido: float, n_ayuno: int, n_comido: int) -> str:
    d = round(v_ayunas - v_comido)
    n_kwargs = {"n_ayuno": t.num(n_ayuno), "n_comido": t.num(n_comido)}
    if abs(d) < 2:
        return t("trends.ayuno.igual", **n_kwargs)
    if d >= 2:
        return t("trends.ayuno.mas_alto", d=t.num(d), **n_kwargs)
    return t("trends.ayuno.mas_bajo", d=t.num(abs(d)), **n_kwargs)


def _ayuno_ctx(t: T, conn, person_id: int, desde: date | None, hasta: date | None) -> dict | None:
    comp = ayuno_entreno.comparar_tendencias(conn, person_id, desde.isoformat() if desde else None,
                                             hasta.isoformat() if hasta else None)
    if comp is None:
        return None
    grupo = next((g for g in comp["tipos"] if g["tipo"] == "strength_training"), None)
    v_ayunas = grupo["en_ayunas"]["avg_hr"] if grupo else None
    v_comido = grupo["alimentado"]["avg_hr"] if grupo else None
    svg = frase = None
    if v_ayunas is not None and v_comido is not None:
        svg = _ayuno_svg(t, v_ayunas, v_comido)
        frase = _ayuno_frase(t, v_ayunas, v_comido, grupo["n"]["en_ayunas"], grupo["n"]["alimentado"])
    ventana = (t("trends.ayuno.ventana", horas=t.minutes(round(comp["ventana_horas"] * 60)))
              if comp["ventana_horas"] is not None else None)
    faltan = t("trends.ayuno.faltan") if svg is None else None
    return {"titulo": t("trends.ayuno.titulo"), "caption": t("trends.ayuno.caption") if svg else None,
            "svg": svg, "frase": frase, "ventana": ventana, "faltan": faltan}


@router.get("/trends")
@comun._cierra_conexion
def trends(r: str = "all", m: str | None = None, todas: str | None = None, desde: str | None = None,
           dia: str | None = None, person_id: int = Depends(identity.current_person_id)):
    """r = 7 | 30 | 90 | all (the whole history, monthly). m = YYYY-MM opens one month day by day (from a tap on
    the monthly line). todas=1 keeps "Ver todas las medidas" open across a range switch. desde=turnos|dia|como
    arrives from a Turnos cost row, a Dia card or a Como lo calculo row (BODY-TURNOS-ENLACES-1, BODY-PULIDO-1)
    and shows the way back, kept on every range link; dia=<YYYY-MM-DD> names the day to go back to for
    desde=dia/como, and an unparseable dia drops both. The URL carries a range, a month or those flags, never
    a value."""
    conn, person, t = comun._ctx(person_id)
    turnos_on = db.trabaja_turnos_si(conn, person_id)
    today_local = comun._today_local(person)
    # BODY-TENDENCIAS-LEYENDA-PATRON-1 rulings 2, 4: one caption per metric the shift-cost model
    # has a reference for, read over that model's own RESUMEN_DIAS window regardless of the range
    # `r` picks -- shared once (turnos_costo.perfiles_patron) rather than per card, so this costs
    # /trends' own statement ceiling (tests/test_rendimiento.py) a fixed few statements, never one
    # per metric. Skipped outright when the person does not track night shifts at all: every
    # profile would read "pocos_bloques_previos" anyway, and no card would show a caption.
    patrones = {}
    perfiles_turno = {}
    if turnos_on:
        perfiles_turno = turnos_costo.perfiles_patron(conn, person_id, today_local)
        patrones = {m: texto for m, p in perfiles_turno.items()
                    if (texto := _frase_patron_texto(t, turnos_costo.frase_patron(p, m))) is not None}
    defs = comun._defs(conn)
    todas_keys = list(TODAS)
    # BODY-MEDIDA-PESO-1-M2 / BODY-ENTRENO-MEDIDA-1: a self-measured key's own lower thresholds,
    # same reasoning _trend_card used per key before BODY-AGUJETAS-1-B batched this read.
    min_days_por_clave = {k: (1 if defs[k]["origen"] == "self" else TREND_MIN_DAYS) for k in todas_keys}
    min_month_points_por_clave = {k: (SELF_MIN_MONTH_POINTS if defs[k]["origen"] == "self"
                                       else GARMIN_MIN_MONTH_POINTS) for k in todas_keys}
    profiles = profile.metric_profiles(conn, todas_keys, person_id=person_id,
                                       min_days_por_clave=min_days_por_clave,
                                       min_month_points_por_clave=min_month_points_por_clave)
    last = comun._latest_day(conn, person_id, today_local)
    desde_dia = None
    if desde in ("dia", "como") and dia:
        try:
            desde_dia = date.fromisoformat(dia).isoformat()
        except ValueError:
            desde_dia = None
    if desde not in ("turnos", "dia", "como") or (desde in ("dia", "como") and not desde_dia):
        desde = None
    back_href = back_label = None
    if desde == "turnos":
        back_href, back_label = "/shifts", t("trends.back_turnos")
    elif desde == "dia":
        back_href, back_label = f"/day/{desde_dia}", t("trends.back_dia")
    elif desde == "como":
        back_href, back_label = f"/how/{desde_dia}", t("trends.back_como")
    month = None
    if m:
        try:
            month = date.fromisoformat(m + "-01")
        except ValueError:
            raise HTTPException(404)
        r = "month"
    elif r not in RANGES:
        r = "all"
    start = end = None
    if month:
        start = month
        end = (month.replace(day=28) + timedelta(4)).replace(day=1) - timedelta(1)
    elif r != "all" and last:
        end = date.fromisoformat(last)
        start = end - timedelta(int(r) - 1)
    nights = _nights(conn, start, end, person_id) if start and turnos_on else set()
    marcas = _marcas(conn, start, end, person_id) if start else set()
    # BODY-HISTORIA-VIDA-LUGARES-2-R ruling 2, 7: one trip read for the whole route (start/end is
    # the one window every card below shares), never a read per card.
    viaje_dias = viajes.dias_de_viaje(conn, person_id, start.isoformat(), end.isoformat()) if start else set()
    windows_by_key = profile.windows(conn, todas_keys, start, end, person_id=person_id) if start else {}
    # BODY-TENDENCIAS-COHERENCIA-1 ruling 1/4: ONE batched read for every card's own delta and
    # for the biggest-mover sentence, sharing the SAME reference every other reader of this
    # person's data now does -- the picked range's own bounds (ranged, a calendar month's own
    # bounds work the same way) ending on `end`, or the last-30-days History reading ending on
    # `last` when no range is picked at all.
    ancla_ref = end if start else (date.fromisoformat(last) if last else None)
    dias_ref = (end - start).days + 1 if start else None
    referencias_por_clave = profile.referencias(conn, todas_keys, ancla_ref, dias_ref,
                                                person_id=person_id) if ancla_ref else {}
    # ruling 5: whether the mover's OWN judged period (the same bounds `referencias_por_clave`
    # just used) holds at least one night block -- `nights` already answers that for a picked
    # range (same start/end); History's own judged period (the last 30 days ending on `last`)
    # needs its own one-statement check, only when shifts are tracked at all.
    if start:
        hay_noche_judged = bool(nights)
    elif turnos_on and ancla_ref:
        hay_noche_judged = bool(_nights(conn, ancla_ref - timedelta(29), ancla_ref, person_id))
    else:
        hay_noche_judged = False
    # Hoisted from its old spot near the bottom of this route (same single call, no new statement):
    # BODY-REDISENO-2-TENDENCIAS ruling 4 needs it for the "what pulled readiness down" range when
    # r=all picks no start/end of its own.
    all_days = db.days_with_data(conn, person_id)
    cards, since, days = [], None, 0
    # Every card this route builds, by key -- the measures grid (ruling 3) and the biggest-mover
    # sentence (ruling 2) read a card's own already-computed figure/unit/band off here, rather than
    # a second call to _trend_card.
    card_by_key: dict[str, dict] = {}
    for k in comun.TREND_KEYS:
        card, p = _trend_card(t, defs, k, start, end, nights, marcas, viaje_dias, profiles, windows_by_key,
                              patrones, referencias_por_clave)
        if not card:
            continue
        since = since or p.first_day
        days = max(days, p.days)
        cards.append(card)
        card_by_key[k] = card
    if not cards:
        have = _trend_days_have(conn, person_id)
        if have:
            return comun._render("soon.html", t=t, tab="trends", title=t("nav.trends"),
                           text=t("trends.too_little", days=TREND_MIN_DAYS - have),
                           back_href=back_href, back_label=back_label, turnos=turnos_on)
        return comun._render("soon.html", t=t, tab="trends", title=t("nav.trends"),
                       text=comun._sync_status_text(conn, person, t),
                       back_href=back_href, back_label=back_label, turnos=turnos_on)
    extra_groups, extra_count = [], 0
    for group_key, keys in comun.TREND_GROUPS:
        group_cards = []
        for k in keys:
            card, p = _trend_card(t, defs, k, start, end, nights, marcas, viaje_dias, profiles,
                                  windows_by_key, patrones, referencias_por_clave)
            if not card:
                continue
            since = since or p.first_day
            days = max(days, p.days)
            card["subtitle"] = t("trends.plain." + k)
            group_cards.append(card)
            card_by_key[k] = card
            extra_count += 1
        # BODY-DESPLAZAMIENTO-3 ruling 2: the commute group shows even with zero cards -- its own
        # freshness line is the point when there is nothing yet to chart.
        freshness = _fuente_texto(t, conn, person_id, today_local) if group_key == "commute" else None
        if group_cards or freshness:
            extra_groups.append({"title": t("trends.group." + group_key), "cards": group_cards,
                                 "freshness": freshness})
    since, days = (all_days[-1], len(all_days)) if all_days else (since, days)
    if month:
        fig_label = t("trends.month_avg", month=t.month_year(month))
    elif start:
        fig_label = t("trends.avg_n", n=r)
    else:
        fig_label = t("trends.last30")
    cuerpo_ctx = _cuerpo_tendencias_ctx(t, r, conn, person_id, today_local)
    racha = _racha_ctx(t, conn, person_id, turnos_on, today_local)
    ayuno = _ayuno_ctx(t, conn, person_id, start, end)
    # BODY-REDISENO-2-TENDENCIAS ruling 2: the figure's own biggest-mover sentence.
    mover = _mover_ctx(t, defs, profiles, referencias_por_clave, comun.TREND_KEYS, perfiles_turno,
                       hay_noche_judged)
    # Ruling 3: the measures grid -- one small card per default key that already has a card.
    grid_cards = [_grid_card(t, k, card_by_key[k], profiles[k], windows_by_key.get(k), start, end)
                 for k in comun.TREND_KEYS if k in card_by_key]
    # Ruling 4: what pulled readiness down most often, over the SAME range the page is showing.
    pulldown = _pulldown_ctx(t, conn, person_id, start, end, all_days, turnos_on)
    return comun._render("trends.html", t=t, tab="trends", cards=cards,
                   # BODY-REVISION-GRAFICOS-FIGURA-1 finding 11a: t.long_date has no year
                   # (weekday, day, month only) -- comun._short_date does, which matters here
                   # since "since" can span into a past year.
                   since=comun._short_date(t, date.fromisoformat(since)) if since else "", days=t.num(days),
                   r=r, ranges=RANGES, fig_label=fig_label, nights=bool(nights), marcas=bool(marcas),
                   viajes=bool(viaje_dias), hero=HERO_DISPONIBLE, mover=mover, grid_cards=grid_cards,
                   pulldown=pulldown,
                   month_title=t.month_year(month) if month else None, racha=racha, ayuno=ayuno,
                   extra_groups=extra_groups, extra_count=extra_count, todas=todas == "1",
                   desde=desde, dia=desde_dia, back_href=back_href, back_label=back_label, turnos=turnos_on,
                   cuerpo=cuerpo_ctx)


@router.post("/trends/racha-piso")
@comun._cierra_conexion_async
async def trends_racha_piso(request: Request, person_id: int = Depends(identity.current_person_id)):
    """Ruling 2: sets or clears (habit_id empty = "Sin piso"/"No floor") this person's own chosen
    floor habit -- never a figure in the redirect, and the only habit ids accepted are exactly the
    ones _piso_y_opciones would have offered this person (active, weekly, readable)."""
    conn, person, t = comun._ctx(person_id)
    f = await comun._form(request)
    raw = (f.get("habit_id") or "").strip()
    habit_id = None
    if raw:
        try:
            habit_id = int(raw)
        except ValueError:
            raise HTTPException(404)
        _, _, _, opciones = _piso_y_opciones(conn, t, person_id)
        validos = {o["id"] for o in opciones}
        if habit_id not in validos:
            raise HTTPException(404)
    db.set_racha_piso(conn, person_id, habit_id)
    r = f.get("r")
    qs = f"?r={r}" if r in RANGES and r != "all" else ""
    return RedirectResponse(f"/trends{qs}", status_code=303)
