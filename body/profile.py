"""Your long-term profile from the whole Garmin history: monthly line, normal range, typical week.

Pure reads over daily_metric. Every number is against your own history, never population tables.
"""
from __future__ import annotations

import html
import json
import math
import statistics
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta

from . import baselines, db, graficos_eje


@dataclass
class MetricProfile:
    key: str
    months: list[tuple[str, float, int]]   # (YYYY-MM, mean, days)
    all_mean: float
    low: float                             # p25 over all history
    high: float                            # p75 over all history
    last30: float | None
    prev30: float | None
    weekday: list[float | None]            # Monday..Sunday means
    days: int
    first_day: str


def metric_profile(conn, key: str, today: str | None = None, *, person_id: int,
                    min_days: int = 14, min_month_points: int = 7) -> MetricProfile | None:
    """min_days defaults to the watch's own honest-gap threshold (14 days). A self-measured key
    (BODY-ENTRENO-MEDIDA-1) has no such cadence to wait on -- the caller passes a lower min_days so
    a card appears from the first value, sparse and honest, rather than hiding behind a Garmin-sized
    gap it will never fill the same way.

    min_month_points gates which months are complete enough to join the monthly line (`months`
    below): 7 by default, a near-daily Garmin cadence's own honest-gap size. A weekly self-measured
    key (BODY-MEDIDA-PESO-1-M2) never reaches 7 points in a month, so every month would be dropped
    and the monthly chart would never draw at all -- the caller passes a lower min_month_points for
    a self-measured key, same as min_days above."""
    rows = conn.execute("SELECT day, value FROM daily_metric_efectiva WHERE person_id=? AND metric_key=? ORDER BY day",
                        (person_id, key)).fetchall()
    return _build_profile(key, rows, today, min_days, min_month_points)


def cuartiles(vals: list[float]) -> tuple[float, float]:
    """(p25, p75) over `vals`. On Python 3.12 (the server's own version, ORCH-CARLOS-DELEGATES-
    TIER-1-1) `statistics.quantiles` raises StatisticsError with fewer than two data points; on
    3.13 (this PC's) it does not, answering the single value three times over. A self-measured
    key (BODY-ENTRENO-MEDIDA-1) can have exactly one reading, so this guards that case directly
    instead of depending on which Python answers the call -- one value gives (v, v), two or more
    give `statistics.quantiles`'s own p25/p75."""
    if len(vals) < 2:
        return vals[0], vals[0]
    q = statistics.quantiles(vals, n=4)
    return q[0], q[2]


def _build_profile(key: str, rows, today: str | None, min_days: int, min_month_points: int) -> MetricProfile | None:
    """The math metric_profile() and metric_profiles() both build on, over rows a caller already
    read (one SELECT, per key or batched) -- same per-key result either way."""
    if len(rows) < min_days:
        return None
    vals = [r["value"] for r in rows]
    by_month: dict[str, list[float]] = {}
    by_wd: list[list[float]] = [[] for _ in range(7)]
    for r in rows:
        by_month.setdefault(r["day"][:7], []).append(r["value"])
        by_wd[date.fromisoformat(r["day"]).weekday()].append(r["value"])
    end = date.fromisoformat(today or rows[-1]["day"])
    last = [r["value"] for r in rows if end - timedelta(30) < date.fromisoformat(r["day"]) <= end]
    prev = [r["value"] for r in rows if end - timedelta(60) < date.fromisoformat(r["day"]) <= end - timedelta(30)]
    low, high = cuartiles(vals)
    return MetricProfile(
        key=key,
        months=[(m, statistics.fmean(v), len(v)) for m, v in sorted(by_month.items())
                if len(v) >= min_month_points],
        all_mean=statistics.fmean(vals), low=low, high=high,
        last30=statistics.fmean(last) if last else None,
        prev30=statistics.fmean(prev) if prev else None,
        weekday=[statistics.fmean(w) if w else None for w in by_wd],
        days=len(vals), first_day=rows[0]["day"],
    )


def metric_profiles(conn, keys: list[str], today: str | None = None, *, person_id: int,
                     min_days_por_clave: dict[str, int] | None = None,
                     min_month_points_por_clave: dict[str, int] | None = None) -> dict[str, "MetricProfile | None"]:
    """Batched metric_profile: one SELECT over daily_metric for every key in keys, instead of one
    per key (BODY-AGUJETAS-1-B) -- a page whose card count tracks the metric catalogue (BODY-MEDIDA-
    PESO-1 already hit this once) must not cost a query per catalogue row. min_days_por_clave /
    min_month_points_por_clave give each key its own threshold (a self-measured key's is lower,
    same reasoning as metric_profile()'s own min_days/min_month_points); a key missing from either
    dict falls back to metric_profile()'s own defaults (14, 7). Same per-key result as calling
    metric_profile() for each key alone."""
    min_days_por_clave = min_days_por_clave or {}
    min_month_points_por_clave = min_month_points_por_clave or {}
    if not keys:
        return {}
    placeholders = ",".join("?" * len(keys))
    rows = conn.execute(
        f"SELECT metric_key, day, value FROM daily_metric_efectiva WHERE person_id=? AND metric_key IN ({placeholders}) "
        "ORDER BY metric_key, day",
        (person_id, *keys)).fetchall()
    by_key: dict[str, list] = {k: [] for k in keys}
    for r in rows:
        by_key[r["metric_key"]].append(r)
    return {k: _build_profile(k, by_key[k], today, min_days_por_clave.get(k, 14), min_month_points_por_clave.get(k, 7))
            for k in keys}


def _y_scale(lo: float, hi: float, top: float, h: float) -> Callable[[float], float]:
    """A value-to-SVG-y closure over a chart's own vertical scale (lo..hi mapped to the band
    top..top+h, y growing downward as SVG expects)."""
    def y(v: float) -> float:
        return top + h - (v - lo) / (hi - lo) * h
    return y


def _points_attr(points: list[dict]) -> str:
    """One JSON array, html-escaped for a data-points="..." attribute (BODY-PULIDO-2): never a raw figure
    anywhere this does not already appear (titles already carry it), nothing in it but what the reader sees."""
    return html.escape(json.dumps(points, ensure_ascii=False, separators=(",", ":")), quote=True)


def chart_figure(body: str, points: list[dict] | None, *, link_label: str | None = None,
                  data_key: str | None = None) -> str:
    """Wraps a chart's svg+range markup in <figure class="chart">, optionally enhanced with data-points
    for charts.js's tap/drag readout (DESIGN rule 9). Without points, the figure carries no data-points and
    charts.js leaves it alone -- the existing hit regions are the no-JS path and stay exactly as they are."""
    if not points:
        return f'<figure class="chart">{body}</figure>'
    attrs = f' data-points="{_points_attr(points)}"'
    if link_label:
        attrs += f' data-link-label="{html.escape(link_label, quote=True)}"'
    if data_key:
        attrs += f' data-key="{html.escape(data_key, quote=True)}"'
    return f'<figure class="chart"{attrs}>{body}</figure>'


def month_svg(p: MetricProfile, width: int = 320, height: int = 120, color_cls: str = "body", *,
              etiqueta_mes: Callable[[str], str] = lambda m: m,
              aria_label: str | None = None,
              valor_fmt: Callable[[float], str] | None = None,
              link_label: str | None = None) -> str:
    """Server-side SVG: monthly means as a line, your all-history normal range as a band.

    etiqueta_mes turns a "YYYY-MM" key into a reader's-language label (axis ends, tap titles); the default keeps
    the ISO key so older callers are unaffected. aria_label, when given, names the metric and the span in words.
    valor_fmt, when given, formats a mean for the per-point readout (BODY-PULIDO-2); link_label is the taplink
    text charts.js shows next to a point's month link (the month key is carried in data-points for that link,
    never a raw value)."""
    pts = [m[1] for m in p.months]
    if len(pts) < 2:
        return ""
    lo = min(min(pts), p.low)
    hi = max(max(pts), p.high)
    pad = (hi - lo) * 0.12 or 1
    lo, hi = lo - pad, hi + pad
    top, h = 6, height - 26
    y = _y_scale(lo, hi, top, h)

    step = width / (len(pts) - 1)
    line = " ".join(f"{i * step:.1f},{y(v):.1f}" for i, v in enumerate(pts))
    band = (f'<rect x="0" y="{y(p.high):.1f}" width="{width}" height="{max(1, y(p.low) - y(p.high)):.1f}" '
            f'class="c-inset"/>')
    last_x, last_y = (len(pts) - 1) * step, y(pts[-1])
    # BODY-REVISION-GRAFICOS-FIGURA-1 finding 10: half the row's width minus its own CSS gap
    # (`.row`'s 10px) is each label's own slot -- a label wider than that wraps instead of
    # crossing into the other one's half.
    half = width / 2 - 6
    first = "<br>".join(html.escape(x) for x in graficos_eje.wrap_label(etiqueta_mes(p.months[0][0]), half))
    lastm = "<br>".join(html.escape(x) for x in graficos_eje.wrap_label(etiqueta_mes(p.months[-1][0]), half))
    aria = f' aria-label="{html.escape(aria_label)}"' if aria_label else ""
    # Fixed height, stretched width: lines keep their thickness (non-scaling-stroke); labels are HTML, not SVG text.
    body = (f'<svg viewBox="0 0 {width} {top + h + 6}" width="100%" height="110" role="img"{aria} '
            f'preserveAspectRatio="none" class="chart-svg">{band}'
            f'<polyline fill="none" class="stroke-{color_cls}" stroke-width="2.2" vector-effect="non-scaling-stroke" '
            f'stroke-linejoin="round" points="{line}"/>{_hits([(i * step, f"/trends?m={m[0]}#{p.key}") for i, m in enumerate(p.months)], step, top + h + 6, [etiqueta_mes(m[0]) for m in p.months])}</svg>'
            f'<div class="row k fs-12"><span>{first}</span><span>{lastm}</span></div>')
    points = None
    if valor_fmt:
        points = [{"x": i / (len(pts) - 1), "label": f"{etiqueta_mes(m[0])}: {valor_fmt(m[1])}", "m": m[0]}
                  for i, m in enumerate(p.months)]
    return chart_figure(body, points, link_label=link_label, data_key=p.key)


def _hits(points: list[tuple[float, str]], step: float, height: float, titles: list[str]) -> str:
    """Invisible full-height tap targets, one per point, each a link (URLs carry dates only, never values).
    titles are reader's-language labels; escaped here since they land in HTML."""
    return "".join(f'<a href="{href}"><title>{html.escape(title)}</title><rect x="{max(0, x - step / 2):.1f}" y="0" '
                   f'width="{step:.1f}" height="{height:.1f}" class="fill-transparent"/></a>'
                   for (x, href), title in zip(points, titles))


@dataclass
class Window:
    start: date
    end: date
    values: dict[str, float]               # day -> value, only days that have one
    mean: float | None
    prev_mean: float | None                # the window of the same length just before


def window(conn, key: str, start: date, end: date, person_id: int) -> Window:
    return windows(conn, [key], start, end, person_id=person_id)[key]


def windows(conn, keys: list[str], start: date, end: date, *, person_id: int) -> dict[str, Window]:
    """Batched window: one SELECT spanning every key's current AND previous period, instead of two
    per key (BODY-AGUJETAS-1-B) -- a page whose card count tracks the metric catalogue must not cost
    a query per catalogue row. Same per-key result as calling window() for each key alone."""
    if not keys:
        return {}
    n = (end - start).days + 1
    prev_start = start - timedelta(n)
    start_iso = start.isoformat()
    placeholders = ",".join("?" * len(keys))
    rows = conn.execute(
        f"SELECT metric_key, day, value FROM daily_metric_efectiva WHERE person_id=? AND metric_key IN ({placeholders}) "
        "AND day BETWEEN ? AND ?",
        (person_id, *keys, prev_start.isoformat(), end.isoformat())).fetchall()
    by_key: dict[str, dict[str, float]] = {k: {} for k in keys}
    for r in rows:
        by_key[r["metric_key"]][r["day"]] = r["value"]
    out: dict[str, Window] = {}
    for k in keys:
        vals = by_key[k]
        cur = {d: v for d, v in vals.items() if d >= start_iso}
        prev = [v for d, v in vals.items() if d < start_iso]
        out[k] = Window(start, end, cur, statistics.fmean(cur.values()) if cur else None,
                        statistics.fmean(prev) if prev else None)
    return out


@dataclass
class Referencia:
    """BODY-TENDENCIAS-COHERENCIA-1 ruling 1: the ONE shared "what is usual" reference for a
    judged period ending on an anchor day -- the figure (sistemas.py), the trend tile and the
    biggest-mover sentence (both body/rutas/tendencias.py) all read this SAME rule instead of
    three different ones (a fixed 30-days-before-today baseline for the figure, a same-length
    window-before or an all-history mean including the judged period for the tile, an all-history
    spread with a month-level mean for the mover)."""
    judged_mean: float
    ref_mean: float
    ref_low: float    # reference's own p25
    ref_high: float   # reference's own p75
    ref_days: int


def ventana_referencia(valores: dict[str, float], ancla: date, dias: int | None,
                        marcados: frozenset[str] | set[str] = frozenset()) -> "Referencia | None":
    """Pure (no SQL of its own): `valores` is a metric's own day -> value map, over whatever span
    the caller already read -- wide enough to cover the judged period AND its reference, or this
    simply returns fewer days than it needs and reads None, honestly.

    `dias` is None for History: the judged period is the 30 days ending on `ancla`, and the
    reference is EVERY day strictly before them (the person's own history, unbounded). Otherwise
    the judged period is the last `dias` days ending on `ancla`, and the reference is the
    `max(dias, 30)` days strictly before it -- a 7-day window reads against the previous 30 days,
    not against one possibly night-shift week, never overlapping the judged period itself.

    Marked days (injury, illness, travel) are left out of BOTH periods. None when the reference
    holds fewer than `baselines.MIN_DAYS` days, or the judged period holds fewer than its own
    floor (`min(baselines.MIN_DAYS, ceil(0.7*dias))`, sistemas.py's own `_floor_ventana` rule,
    duplicated here rather than imported -- sistemas.py stays the pure model with no dependency on
    this module's own read-shaped helpers, the same "no cross dependency" choice its own docstring
    already keeps for giro.py)."""
    dias_juzgados = dias if dias is not None else 30
    piso = min(baselines.MIN_DAYS, math.ceil(0.7 * dias_juzgados))
    fin_juzgado = ancla
    inicio_juzgado = ancla - timedelta(dias_juzgados - 1)
    inicio_juzgado_iso, fin_juzgado_iso = inicio_juzgado.isoformat(), fin_juzgado.isoformat()
    juzgados = [v for d, v in valores.items()
                if inicio_juzgado_iso <= d <= fin_juzgado_iso and d not in marcados]
    if len(juzgados) < piso:
        return None

    fin_ref = inicio_juzgado - timedelta(1)
    fin_ref_iso = fin_ref.isoformat()
    if dias is None:
        referencia = [v for d, v in valores.items() if d <= fin_ref_iso and d not in marcados]
    else:
        inicio_ref_iso = (fin_ref - timedelta(max(dias, 30) - 1)).isoformat()
        referencia = [v for d, v in valores.items() if inicio_ref_iso <= d <= fin_ref_iso and d not in marcados]
    if len(referencia) < baselines.MIN_DAYS:
        return None

    ref_low, ref_high = cuartiles(referencia)
    return Referencia(judged_mean=statistics.fmean(juzgados), ref_mean=statistics.fmean(referencia),
                       ref_low=ref_low, ref_high=ref_high, ref_days=len(referencia))


def referencias(conn, keys: list[str], ancla: date, dias: int | None, *,
                 person_id: int) -> dict[str, "Referencia | None"]:
    """Batched `ventana_referencia`: ONE SELECT across every key's own reference span (the
    `max(dias, 30)` days before a ranged judged period, or everything before a History one),
    instead of one per key -- a page whose card count tracks the metric catalogue must not cost a
    query per catalogue row (BODY-AGUJETAS-1-B, the same reason `metric_profiles`/`windows` above
    are batched). The marked-days read costs nothing extra either way: `db.dias_marcados` caches
    this person's own period rows per connection regardless of the date range asked of it."""
    if not keys:
        return {}
    dias_juzgados = dias if dias is not None else 30
    inicio_juzgado = ancla - timedelta(dias_juzgados - 1)
    placeholders = ",".join("?" * len(keys))
    if dias is None:
        rows = conn.execute(
            f"SELECT metric_key, day, value FROM daily_metric_efectiva WHERE person_id=? AND "
            f"metric_key IN ({placeholders}) AND day <= ?",
            (person_id, *keys, ancla.isoformat())).fetchall()
    else:
        inicio_sql = inicio_juzgado - timedelta(max(dias, 30))
        rows = conn.execute(
            f"SELECT metric_key, day, value FROM daily_metric_efectiva WHERE person_id=? AND "
            f"metric_key IN ({placeholders}) AND day BETWEEN ? AND ?",
            (person_id, *keys, inicio_sql.isoformat(), ancla.isoformat())).fetchall()
    by_key: dict[str, dict[str, float]] = {k: {} for k in keys}
    for r in rows:
        by_key[r["metric_key"]][r["day"]] = r["value"]
    marcados = frozenset(db.dias_marcados(conn, person_id, "0001-01-01", ancla.isoformat()))
    return {k: ventana_referencia(by_key[k], ancla, dias, marcados) for k in keys}


def es_igual(diff: float, spread: float, decimales: int = 0) -> bool:
    """Ruling 2's shared "is it different" rule: |diff| under 15% of the REFERENCE spread (ruling
    1's own ref_high - ref_low), or an amount that rounds to 0 at the metric's own precision --
    the SAME threshold the trend tile (body/rutas/tendencias.py's `_compare`) and the figure
    (body/giro.py's four `_comparacion_*` functions) both read now, instead of each rounding to
    its own, different precision."""
    if abs(diff) < (spread or 1) * 0.15:
        return True
    return round(abs(diff), decimales) == 0


def window_svg(w: Window, low: float, high: float, nights: set[str] = frozenset(), width: int = 320,
               height: int = 120, color_cls: str = "body", *,
               etiqueta_dia: Callable[[date], str] = lambda d: d.isoformat(),
               aria_label: str | None = None,
               valor_fmt: Callable[[float], str] | None = None,
               link_label: str | None = None,
               banda: bool = True,
               marcas: set[str] = frozenset(),
               viajes: set[str] = frozenset()) -> str:
    """Daily line over the window with your normal range as a band; night shifts shaded; a missing day breaks the
    line (honest gaps, never a zero). Every day is a tap target that opens that day.

    etiqueta_dia turns a day into a reader's-language label (axis ends, tap titles); the default keeps the ISO
    date so older callers are unaffected. aria_label, when given, names the metric and the span in words.
    valor_fmt, when given, formats a day's value for the per-point readout (BODY-PULIDO-2); link_label is the
    taplink text charts.js shows next to a point's day link (the URL still carries only the day, never a value).
    banda, when False (BODY-ENTRENO-TOOLS-1-M, a self-measured key below baselines.MIN_DAYS), skips the normal-
    range band and scales the chart to the plotted points alone -- low/high are not yet a trustworthy range.
    marcas (BODY-PERIODO-PANTALLAS-1): days the person marked (illness, travel, injury), shaded in a tone
    distinct from `nights` -- both rects can draw on the same day, same as the figure itself never excludes
    a marked day from this chart (only baselines/patterns do that).
    viajes (BODY-HISTORIA-VIDA-LUGARES-2-R ruling 2): this person's own trip days (viajes.dias_de_viaje,
    2+ day trips only), shaded in their own tone -- defaults to empty, so every caller that does not pass
    it renders byte-identical to before this parameter existed."""
    days = [w.start + timedelta(i) for i in range((w.end - w.start).days + 1)]
    pts = list(w.values.values())
    if len(pts) < 2:
        return ""
    lo, hi = (min(min(pts), low), max(max(pts), high)) if banda else (min(pts), max(pts))
    pad = (hi - lo) * 0.12 or 1
    lo, hi = lo - pad, hi + pad
    top, h = 6, height - 26
    full = top + h + 6
    y = _y_scale(lo, hi, top, h)

    step = width / max(1, len(days) - 1)
    out = []
    if banda:
        out.append(f'<rect x="0" y="{y(high):.1f}" width="{width}" height="{max(1, y(low) - y(high)):.1f}" '
                   f'class="c-inset"/>')
    for i, d in enumerate(days):
        if d.isoformat() in nights:
            out.append(f'<rect x="{max(0, i * step - step / 2):.1f}" y="0" width="{step:.1f}" height="{full:.1f}" '
                       f'class="c-night op-18"/>')
        if d.isoformat() in marcas:
            out.append(f'<rect x="{max(0, i * step - step / 2):.1f}" y="0" width="{step:.1f}" height="{full:.1f}" '
                       f'class="c-amber op-35"/>')
        if d.isoformat() in viajes:
            out.append(f'<rect x="{max(0, i * step - step / 2):.1f}" y="0" width="{step:.1f}" height="{full:.1f}" '
                       f'class="c-viaje op-35"/>')
    runs, cur = [], []
    for i, d in enumerate(days):
        v = w.values.get(d.isoformat())
        if v is None:
            if cur:
                runs.append(cur)
            cur = []
        else:
            cur.append(f"{i * step:.1f},{y(v):.1f}")
    if cur:
        runs.append(cur)
    for r in runs:
        if len(r) == 1:
            x, yy = r[0].split(",")
            out.append(f'<line x1="{x}" y1="{yy}" x2="{x}" y2="{yy}" class="stroke-{color_cls}" stroke-width="5" '
                       f'stroke-linecap="round" vector-effect="non-scaling-stroke"/>')
        else:
            out.append(f'<polyline fill="none" class="stroke-{color_cls}" stroke-width="2.2" '
                       f'vector-effect="non-scaling-stroke" stroke-linejoin="round" points="{" ".join(r)}"/>')
    out.append(_hits([(i * step, f"/day/{d.isoformat()}") for i, d in enumerate(days)], step, full,
                     [etiqueta_dia(d) for d in days]))
    aria = f' aria-label="{html.escape(aria_label)}"' if aria_label else ""
    half = width / 2 - 6
    first = "<br>".join(html.escape(x) for x in graficos_eje.wrap_label(etiqueta_dia(days[0]), half))
    lastd = "<br>".join(html.escape(x) for x in graficos_eje.wrap_label(etiqueta_dia(days[-1]), half))
    body = (f'<svg viewBox="0 0 {width} {full}" width="100%" height="110" role="img"{aria} '
            f'preserveAspectRatio="none" class="chart-svg">{"".join(out)}</svg>'
            f'<div class="row k fs-12"><span>{first}</span>'
            f'<span>{lastd}</span></div>')
    points = None
    if valor_fmt:
        points = [{"x": i / (len(days) - 1), "label": f"{etiqueta_dia(d)}: {valor_fmt(w.values[d.isoformat()])}",
                   "day": d.isoformat()}
                  for i, d in enumerate(days) if d.isoformat() in w.values]
    return chart_figure(body, points, link_label=link_label)
