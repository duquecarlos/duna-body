"""BODY-RONDA-A-SUENO-GRAFICO-1 (ORCH-CARLOS-DELEGATES-TIER-1-1, BODY-RONDA-2026-12-11 item 7b):
Carlos's own tap on Día's sleep card, relayed by the desk, opened a chart that "looked very bad" --
the night's own stage TOTALS laid end to end as one thin bar, not the night in time order, no time
axis, hover-only labels a phone cannot read. This module draws the night as a HYPNOGRAM instead:
one band per stage, in the night's own real time order, with a clock axis below and the end-of-
sleep correction (when one exists) marked IN the chart -- Garmin's own raw end and the person's own
corrected end, each its own dashed line and HH:MM label -- rather than only in the plain-text line
above it.

Built from `db.sueno_minuto_a_minuto`'s own 'stages' array (already time-ordered, each point's own
span running to the next point's start -- the same point-to-next-point convention
body/noche_rasgos.py's own `_segmentos` and body/agente/herramientas.py's own `_verificar_etapas`
already use), read once by the caller (body/rutas/hoy.py's `day_view`) and passed in here as
`puntos` -- this module issues no query of its own.

Row order top to bottom (ruling 1): despierto, rem, ligero, profundo -- the SAME four classes and
metric keys body/rutas/hoy.py's own STAGES tuple already uses for the legend beneath this chart, so
a stage's colour never disagrees between the two. Garmin's own stage code -> (row, css class, i18n
metric key) is mirrored here rather than imported from body/agente/herramientas.py's own
ETAPAS_SUENO_GARMIN, to avoid pulling that module's whole tool-registration graph into a chart
builder (the same reasoning body/noche_rasgos.py's own module docstring already gives for its own
two-code subset).

`hipnograma_svg`'s own axis span (`inicio_eje`/`fin_eje`) is "the end Body uses" (ruling 1): the
person's own correction when there is one, else Garmin's own raw window -- which may run earlier OR
later than the stage array's own real coverage (`fin_datos`). Every segment is clamped to BOTH
bounds before it is drawn, never compressed onto an edge it does not really reach: the gap this
leaves (ruling 4) is an honest "no stage data here", not an invented one."""
from __future__ import annotations

import html
from datetime import datetime, timedelta

from . import graficos_eje

VERSION = "sueno-grafico-v1"

# Garmin's own sleepLevels.activityLevel code -> (row from the top, css class, the i18n metric key
# body/rutas/hoy.py's own STAGES tuple already uses for this stage's legend label).
_FILAS = {
    3: (0, "c-amber", "metric.sleep_awake_min"),
    2: (1, "c-body", "metric.sleep_rem_min"),
    1: (2, "c-night-light", "metric.sleep_light_min"),
    0: (3, "c-night", "metric.sleep_deep_min"),
}
N_FILAS = 4
ALTO_FILA = 18.0
GAP_FILA = 3.0
# BODY-RONDA-A-SUENO-GRAFICO-1-M fix (a): whole-hour ticks strictly inside the window (the window's
# own start/end are already printed above the chart, so a tick there would only repeat them) --
# every hour up to this span, every 2h past it, so a normal night still gets 3-5 labels.
PASO_1H_TECHO_H = 4

# The two end markers' own label box, for the same row-collision rule body/rutas/hoy.py's own
# `_despertar_curva_svg` already applies (BODY-DIA-MARCAS-SOLAPE-1) -- a bare HH:MM, so one shared
# width estimate (graficos_eje.label_px) covers every mark this chart ever draws.
_MARCA_LABEL_W = graficos_eje.label_px("00:00")
_MARCA_LABEL_GAP = 4.0


def _parse(ts: str) -> datetime:
    dt = datetime.fromisoformat(ts)
    return dt.replace(tzinfo=None) if dt.tzinfo is not None else dt


def _filas_colision(xs: list[float], label_w: float, gap: float) -> tuple[list[int], int]:
    """Each x's own row (0 = closest), the first row whose own right-most label placed so far
    clears this one's left edge by at least `gap` -- a new row otherwise. The same greedy,
    sorted-by-x placement body/rutas/hoy.py's own `_despertar_curva_svg` already uses for its own
    marks, generalized here so this module carries no private copy of hoy.py's own helper and
    hoy.py's own curve keeps its exact byte output (tests/test_despertar_pantalla.py, outside this
    slice's touches)."""
    filas = [0] * len(xs)
    bordes: list[float] = []
    for i in sorted(range(len(xs)), key=lambda i: (xs[i], i)):
        izq, der = xs[i] - label_w / 2, xs[i] + label_w / 2
        for fila, borde in enumerate(bordes):
            if izq >= borde + gap:
                bordes[fila] = der
                filas[i] = fila
                break
        else:
            bordes.append(der)
            filas[i] = len(bordes) - 1
    return filas, len(bordes)


def _ticks_horas(inicio_eje: datetime, fin_eje: datetime) -> list[datetime]:
    """Fix (a): every whole hour strictly between `inicio_eje` and `fin_eje` -- never AT either
    edge, since the window's own start/end are already printed above the chart in plain text.
    Step is 1h up to PASO_1H_TECHO_H hours of span, else 2h (a normal 6-8h night still gets 3-5
    labels). A window under an hour may yield no ticks at all -- that is fine."""
    paso_h = 1 if (fin_eje - inicio_eje) <= timedelta(hours=PASO_1H_TECHO_H) else 2
    primera = inicio_eje.replace(minute=0, second=0, microsecond=0)
    while primera <= inicio_eje:
        primera += timedelta(hours=1)
    out = []
    t = primera
    while t < fin_eje:
        out.append(t)
        t += timedelta(hours=paso_h)
    return out


def _segmentos(puntos: list[tuple[str, float]], fin_datos: datetime) -> list[tuple[datetime, datetime, int]]:
    """Every stage segment in the night, time-ordered -- each point's own span running to the next
    point's start, the LAST point's own span running to `fin_datos` (the array's own real end,
    Garmin's raw session end -- never `fin_eje`, which may run later on a corrected night)."""
    ordenados = sorted((_parse(ts), int(round(codigo))) for ts, codigo in puntos)
    out = []
    for i, (ts, codigo) in enumerate(ordenados):
        fin = ordenados[i + 1][0] if i + 1 < len(ordenados) else fin_datos
        if fin > ts:
            out.append((ts, fin, codigo))
    return out


def hipnograma_svg(t, puntos: list[tuple[str, float]], inicio_eje: datetime, fin_eje: datetime,
                    fin_datos: datetime, marcas: list[tuple[datetime, str]], width: int = 320
                    ) -> tuple[str | None, list[dict]]:
    """Ruling 1/2: the night's own stages, in time order, one band per stage on its own row (awake
    at the top, then REM, light, deep), a clock axis below, and -- when `marcas` is non-empty --
    Garmin's own raw end and the person's own corrected end as dashed lines with their own HH:MM
    label, IN the chart. `marcas` is `[(datetime, css_class)]`, at most two per corrected kind
    (ruling 1) -- `cls` is "stroke-muted" for Garmin's own mark, "stroke-body" for the person's own
    correction, the same convention body/rutas/hoy.py's own despertar curve already uses.

    Returns `(None, [])` when there is nothing to draw (ruling 4 -- the caller shows "sin datos de
    etapas" instead of an empty frame), else the svg and the per-segment points
    `profile.chart_figure` needs for its own tap/drag readout (ruling 2)."""
    if not puntos or inicio_eje is None or fin_eje is None or fin_eje <= inicio_eje:
        return None, []
    segs = _segmentos(puntos, fin_datos)
    if not segs:
        return None, []

    span_s = (fin_eje - inicio_eje).total_seconds()

    def x(dt: datetime) -> float:
        return max(0.0, min(1.0, (dt - inicio_eje).total_seconds() / span_s)) * width

    top = 4.0
    alto_filas = N_FILAS * ALTO_FILA + (N_FILAS - 1) * GAP_FILA
    fin_filas = top + alto_filas
    eje_y = fin_filas + 16

    shapes = []
    puntos_lectura: list[dict] = []
    for inicio, fin, codigo in segs:
        fila_info = _FILAS.get(codigo)
        if fila_info is None:
            continue
        inicio_c, fin_c = max(inicio, inicio_eje), min(fin, fin_eje)
        if fin_c <= inicio_c:
            continue
        fila, cls, clave_label = fila_info
        x1, x2 = x(inicio_c), x(fin_c)
        if x2 <= x1:
            continue
        y = top + fila * (ALTO_FILA + GAP_FILA)
        shapes.append(f'<rect x="{x1:.1f}" y="{y:.1f}" width="{(x2 - x1):.1f}" height="{ALTO_FILA:.0f}" '
                      f'class="{cls}"/>')
        puntos_lectura.append({"x": round(((x1 + x2) / 2) / width, 4),
                                "label": f'{t(clave_label)} · {inicio_c.strftime("%H:%M")}'
                                         f'–{fin_c.strftime("%H:%M")}'})

    # Fix (a)/(b): marks win any collision with a tick's own label box -- its xs are needed before
    # the ticks are drawn -- and every tick label, like the marks' own, is clamped inside 0..width
    # (fix b) rather than left to clip past the svg's own edge.
    marcas_xs = [x(dt) for dt, _ in marcas]
    for dt in _ticks_horas(inicio_eje, fin_eje):
        tx_cruda = x(dt)
        if any(abs(tx_cruda - mx) < _MARCA_LABEL_W + _MARCA_LABEL_GAP for mx in marcas_xs):
            continue
        tx = max(_MARCA_LABEL_W / 2, min(width - _MARCA_LABEL_W / 2, tx_cruda))
        shapes.append(f'<text x="{tx:.1f}" y="{eje_y:.1f}" text-anchor="middle" class="tick">'
                      f'{html.escape(dt.strftime("%H:%M"))}</text>')

    filas_extra = 0
    if marcas:
        filas_marca, filas_extra = _filas_colision(marcas_xs, _MARCA_LABEL_W, _MARCA_LABEL_GAP)
        fila_base_y = eje_y + 16
        for i, (dt, cls) in enumerate(marcas):
            xx = marcas_xs[i]
            tx = max(_MARCA_LABEL_W / 2, min(width - _MARCA_LABEL_W / 2, xx))
            ty = fila_base_y + filas_marca[i] * 12
            shapes.append(f'<line x1="{xx:.1f}" y1="{top:.1f}" x2="{xx:.1f}" y2="{fin_filas:.1f}" '
                          f'class="{cls}" stroke-width="1" stroke-dasharray="2 3"/>')
            shapes.append(f'<text x="{tx:.1f}" y="{ty:.1f}" text-anchor="middle" class="tick">'
                          f'{html.escape(dt.strftime("%H:%M"))}</text>')

    vb_h = eje_y + 8 + filas_extra * 12
    aria = html.escape(t("day.sueno.hipnograma_aria", desde=inicio_eje.strftime("%H:%M"),
                          hasta=fin_eje.strftime("%H:%M")))
    svg = (f'<svg viewBox="0 0 {width} {vb_h:.0f}" width="100%" height="{vb_h:.0f}" role="img" '
           f'aria-label="{aria}" preserveAspectRatio="none" class="chart-svg">{"".join(shapes)}</svg>')
    return svg, puntos_lectura
