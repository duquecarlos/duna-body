"""Metas: goals, their weekly check, and habits (BODY-WEB-ESTRUCTURA-5, pure move out of
body/web.py): `/goals`, `/goals/new` GET+POST, `/goals/{goal_id}` and its actions, and
`/habits/{habit_id}/check`.
"""
from __future__ import annotations

import html
import statistics
from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse

from .. import anatomia, cuenta, db, enlaces, entreno_calendario, entreno_racha, fechas, giro, goals, \
    history, hogar_recetas_metas, horizonte, household, identity, practicas, profile, registro_cobertura
from ..baselines import baselines
from ..i18n import T, capitalizar
from . import comun, experimentos

router = APIRouter()

# BODY-REDISENO-2-METAS shared ruling B: the painted hero -- rendered only when the art file
# exists (the six scene paintings land in a later slice), checked once at import, the same timing
# body/rutas/tendencias.py's own `HERO_DISPONIBLE` already uses. A test patches this module
# attribute directly to exercise both the hero and the plain-title fallback.
_ESCENA_METAS = comun.HERE / "static" / "escenas" / "metas.webp"
HERO_DISPONIBLE = _ESCENA_METAS.exists()

AREAS = ["body", "money", "adventure", "growth", "work", "home"]
DIRECTIONS = ["raise", "lower", "keep"]
CONTEXTS = ("before_night", "after_night", "off_days")
BETTER_TO_DIRECTION = {"higher": "raise", "lower": "lower", "neutral": "keep"}

# BODY-PLAN-PANTALLA-1 ruling 2: every estado a weekly target line or a checkpoint criterion can
# carry, mapped to the design's own "good / neutral / bad / muted" chip colours -- reused here
# from the readiness-band family (ok=good, warn=amber/caution, low=red/bad, off=muted gray),
# never a new chip colour. 'pendiente' is a checkpoint-only extra (a criterion not due yet).
PLAN_ESTADOS = ("cumple", "en_curso", "no_cumple", "sin_dato", "pendiente")
_PLAN_ESTADO_CLS = {"cumple": "ok", "en_curso": "warn", "no_cumple": "low", "sin_dato": "off", "pendiente": "off"}


def _cadence_text(t: T, cadence: dict) -> str:
    per = t("goals.cadence.per." + cadence.get("per", "week"))
    return t("goals.cadence", n=cadence.get("times", 1), per=per)


def _parse_practica_id(conn, person_id: int, raw) -> int | None:
    """BODY-HISTORIA-VIDA-2 ruling 4: a habit's own practica_id, from a form field -- the
    person's own, active practice, or None (never raised: a tampered or stale id just means no
    link, the same quiet fallback every other optional field on this form already takes)."""
    if not raw:
        return None
    try:
        pid = int(raw)
    except ValueError:
        return None
    return pid if practicas.propia_activa(conn, person_id, pid) else None


def _parse_new_habit(f: dict, prefix: str = "") -> tuple[str | None, dict | None]:
    """Reads title/times/per/context fields the same way for the goal detail's 'add a habit' form
    and goal creation's optional first-habit block (BODY-SIN-FRICCION-1, prefix='habit_' there so
    its fields never collide with the goal's own 'title'). Empty title = no habit, (None, None)."""
    title = (f.get(prefix + "title") or "").strip()
    if not title:
        return None, None
    per = f.get(prefix + "per") if f.get(prefix + "per") in ("day", "week", "month") else "week"
    try:
        times = max(1, int(f.get(prefix + "times", "1")))
    except ValueError:
        times = 1
    context = f.get(prefix + "context") or None
    cadence = {"per": per, "times": times}
    if context in CONTEXTS:
        cadence["context"] = context
    return title, cadence


def _habits_for_goal(conn, goal_id: int):
    """Every active habit of G, whoever it is assigned to -- goal_detail renders a habit assigned
    to another household member as theirs (name only), never this viewer's own checkbox."""
    return conn.execute("SELECT * FROM habit WHERE goal_id = ? AND active = 1 ORDER BY id", (goal_id,)).fetchall()


def _week_checks(conn, habit_ids: list[int], person_id: int, monday: date, sunday: date) -> dict[int, set[str]]:
    """One SELECT for every weekly habit of this goal that is this person's own (BODY-METAS-HABITO-
    SEMANA-TIRA-1 ruling 2), instead of one comun._habit_checked call per habit -- {habit_id: {day
    iso, ...}} of this week's done=1 checks, reused below for both the week strip and
    `checked_today`. No habit ids -> no statement at all, so a goal with zero weekly own habits
    costs nothing extra."""
    if not habit_ids:
        return {}
    placeholders = ",".join("?" * len(habit_ids))
    rows = conn.execute(
        f"SELECT habit_id, day FROM habit_check WHERE habit_id IN ({placeholders}) AND person_id = ? "
        f"AND day BETWEEN ? AND ? AND done = 1",
        (*habit_ids, person_id, monday.isoformat(), sunday.isoformat())).fetchall()
    out: dict[int, set[str]] = {hid: set() for hid in habit_ids}
    for r in rows:
        out[r["habit_id"]].add(r["day"])
    return out


def _week_strip(t: T, monday: date, today: date, done_days: set[str]) -> list[dict]:
    """Ruling 1: Monday..Sunday day cells for a weekly habit's own progress line. The visible
    letter comes from comun._week_letters (BODY-HISTORIA-VIDA-4 ruling 2: shared with the practice
    day grid header), itself reading t('date.days') -- en 'M T W T F S S', es whatever that same
    list's own initials give -- never a second, hand-typed letter list. A done=1 check always wins
    the cell's state, even on today or (inside the one-day tolerance) a near-future day; otherwise
    today/future/past decide it. The accessible text names the day and the state in words, never
    just the letter."""
    names = t("date.days")
    letters = comun._week_letters(t)
    state_words = {
        "hecho": t("goals.week_strip.done"),
        "hoy": t("goals.week_strip.today"),
        "futuro": t("goals.week_strip.upcoming"),
        "pasado": t("goals.week_strip.unchecked"),
    }
    cells = []
    for i in range(7):
        d = monday + timedelta(i)
        name = names[i]
        if d.isoformat() in done_days:
            state = "hecho"
        elif d == today:
            state = "hoy"
        elif d > today:
            state = "futuro"
        else:
            state = "pasado"
        cells.append({"letter": letters[i], "state": state,
                      "aria": t("goals.week_strip.cell_aria", day=name, state=state_words[state])})
    return cells


def _evidencia_practica(t: T, conn, person_id: int, practica_id: int) -> str | None:
    """BODY-HISTORIA-VIDA-2 ruling 4: the linked practice's own most recent week -- what the
    watch shows, cited as evidence for this habit, never a reason to mark it (marcar_habito stays
    the person's own tap either way). None when the practice has no data yet."""
    e = practicas.estado(conn, person_id, practica_id)
    if not e or not e["semanas"]:
        return None
    s = e["semanas"][-1]
    return t("goals.habit_evidencia", hecho=t.num(s["hecho"]), meta=t.num(e["definicion"]["meta_dias_semana"]))


def _shared_line(conn, t: T, g, person_id: int) -> str | None:
    """The quiet line a household goal carries wherever it's shown -- Metas' list card (rule 1 asked
    for it there too, BODY-HOGAR-MIEMBRO-1-M) and the goal page: creator's own line, or who created it
    for a member."""
    if g["visibility"] != "household":
        return None
    if g["person_id"] == person_id:
        return t("goals.shared_by_you")
    creator = conn.execute("SELECT display_name FROM person WHERE id = ?", (g["person_id"],)).fetchone()
    return t("goals.shared_by", name=creator["display_name"] if creator else "?")


def _household_members_ctx(conn, t: T, goal_id: int, person_id: int) -> list[dict] | None:
    """The OTHER household members' own latest verdict for goal G -- goal.html's own card
    (BODY-HOGAR-MIEMBRO-1-M), extracted here (BODY-REDISENO-2-METAS ruling 6) so the Goals list's
    own household card can reuse it ("as today's members card but in the mock's place") instead of
    a second copy of the same query. None when this viewer's own household has no other member
    (the caller already knows G is visibility='household')."""
    hh = household.household_of(conn, person_id)
    other_ids = [m for m in (hh.member_ids if hh else ()) if m != person_id]
    if not other_ids:
        return None
    members = []
    for mid in other_ids:
        mrow = conn.execute("SELECT display_name FROM person WHERE id = ?", (mid,)).fetchone()
        crow = conn.execute(
            "SELECT * FROM goal_check WHERE goal_id = ? AND person_id = ? ORDER BY week_start DESC LIMIT 1",
            (goal_id, mid)).fetchone()
        member_cls, verdict = _verdict(t, crow["on_track"] if crow else None)
        members.append({"name": mrow["display_name"] if mrow else f"#{mid}", "verdict": verdict,
                        "cls": member_cls})
    return members


def _verdict(t: T, on_track) -> tuple[str, str]:
    if on_track is None:
        return "", t("goals.verdict.no_data")
    return ("ok", t("goals.verdict.on")) if on_track else ("warn", t("goals.verdict.off"))


def _metric_pct(g, current) -> float | None:
    if g["target_value"] is None or g["baseline_value"] is None:
        return None
    span = g["target_value"] - g["baseline_value"]
    if span == 0:
        return 100.0
    if current is None:
        return 0.0
    return max(0.0, min(100.0, (current - g["baseline_value"]) / span * 100))


def _time_pct(g, today: date) -> float | None:
    if not g["deadline"] or not g["start_day"]:
        return None
    s, e = date.fromisoformat(g["start_day"]), date.fromisoformat(g["deadline"])
    if e <= s:
        return 100.0
    return max(0.0, min(100.0, (today - s).days / (e - s).days * 100))


def _goal_target_text(t: T, defs: dict, g) -> str:
    date_txt = comun._short_date(t, date.fromisoformat(g["deadline"])) if g["deadline"] else "—"
    if g["kind"] == "metric":
        return t("goals.card.target", target=comun._fig_unit(t, g["metric_key"], g["target_value"], defs), date=date_txt)
    return t("goals.card.milestone_date", date=date_txt)


def _current_week_check(conn, goal_id: int, person_id: int, week_start: str) -> dict:
    """The current week's verdict, computed live on every view (BODY-SEGURIDAD-3): never a stored
    row, which would freeze the week's verdict at whoever opened it first and never update again
    that week. `goals.evaluar_semana` writes nothing; the one writer is body/pull.py's
    `cerrar_semanas`, run by the daily pull."""
    result = goals.evaluar_semana(conn, goal_id, person_id, week_start)
    return result or {"on_track": None, "metric_avg": None, "habits_done": 0, "habits_due": 0}


def _goal_line_svg(t: T, defs: dict, g, checks, today: date, width: int = 320, height: int = 120,
                    color_cls: str = "body") -> str:
    """The straight target line from baseline at start_day to target at deadline, with the
    actual weekly averages plotted over it and today marked. Small and local to this screen,
    since body/profile.py's chart helpers are built for daily_metric history, not a goal's plan.

    Accessible name, legend and a per-week tap/drag readout (DESIGN rule 9, BODY-PULIDO-2): the aria-label and
    legend name the plan and its dates, never a raw baseline or target figure; weekly points in data-points
    carry a label only, no day -- a week is not a day, so charts.js shows no link for them."""
    start, end = date.fromisoformat(g["start_day"]), date.fromisoformat(g["deadline"])
    if end <= start:
        return ""
    baseline_v, target_v = g["baseline_value"], g["target_value"]
    lo, hi = min(baseline_v, target_v), max(baseline_v, target_v)
    pad = (hi - lo) * 0.15 or 1
    lo, hi = lo - pad, hi + pad
    top, h = 6, height - 26
    span_days = (end - start).days

    def x(d: date) -> float:
        return max(0.0, min(1.0, (d - start).days / span_days)) * width

    def y(v: float) -> float:
        return top + h - (v - lo) / (hi - lo) * h

    out = [f'<line x1="{x(start):.1f}" y1="{y(baseline_v):.1f}" x2="{x(end):.1f}" y2="{y(target_v):.1f}" '
           f'class="stroke-muted" stroke-width="1.6" stroke-dasharray="4 4" vector-effect="non-scaling-stroke"/>']
    pts = sorted((date.fromisoformat(c["week_start"]), date.fromisoformat(c["week_start"]) + timedelta(6),
                  c["metric_avg"]) for c in checks)
    pts = [(ws, d, v) for ws, d, v in pts if start <= d <= end]
    if len(pts) >= 2:
        line_pts = " ".join(f"{x(d):.1f},{y(v):.1f}" for _, d, v in pts)
        out.append(f'<polyline fill="none" class="stroke-{color_cls}" stroke-width="2.2" '
                   f'vector-effect="non-scaling-stroke" stroke-linejoin="round" points="{line_pts}"/>')
    elif len(pts) == 1:
        out.append(f'<circle cx="{x(pts[0][1]):.1f}" cy="{y(pts[0][2]):.1f}" r="4" class="c-{color_cls}"/>')
    today_x = x(min(max(today, start), end))
    out.append(f'<line x1="{today_x:.1f}" y1="{top}" x2="{today_x:.1f}" y2="{top + h}" '
               f'class="stroke-line" stroke-width="1"/>')
    aria = html.escape(f"{g['title']}: {t('goals.chart_aria', start=comun._short_date(t, start), end=comun._short_date(t, end))}")
    svg = (f'<svg viewBox="0 0 {width} {top + h + 6}" width="100%" height="110" role="img" aria-label="{aria}" '
           f'preserveAspectRatio="none" class="chart-svg">{"".join(out)}</svg>')
    # BODY-ESTADOS-VACIOS-2-M2: the legend names only what is actually drawn -- `pts` (not
    # `checks` before the start/end filter above) is the same condition the polyline/circle branch
    # just used, so zero weekly points in the plotted range means no "Tu promedio semanal" entry.
    avg_entry = (f'<span><i class="c-{color_cls} legend-line"></i>{t("goals.legend_avg")}</span>' if pts else "")
    legend = (
        '<div class="legend mt-4">'
        f'<span><i class="legend-dash"></i>{t("goals.legend_plan")}</span>'
        f'{avg_entry}'
        f'<span><i class="legend-today"></i>{t("goals.legend_today")}</span>'
        '</div>')
    data_pts = [{"x": max(0.0, min(1.0, (d - start).days / span_days)),
                 "label": t("goals.chart_week_label", date=comun._short_date(t, ws), value=comun._fig_unit(t, g["metric_key"], v, defs))}
                for ws, d, v in pts]
    return profile.chart_figure(svg + legend, data_pts)


def _verdict_sentence(t: T, defs: dict, g, check: dict) -> str:
    _, verdict = _verdict(t, check["on_track"])
    if g["kind"] == "metric" and check["metric_avg"] is not None:
        return t("goals.history.metric", verdict=verdict, value=comun._fig_unit(t, g["metric_key"], check["metric_avg"], defs))
    if g["kind"] == "milestone" and check["habits_due"]:
        return t("goals.history.milestone", verdict=verdict, done=check["habits_done"], due=check["habits_due"])
    return verdict


def _plan_estado_chip(t: T, estado: str) -> tuple[str, str]:
    return _PLAN_ESTADO_CLS.get(estado, ""), t("goals.plan.estado." + estado)


def _plan_hora_desde_minutos(total: float) -> str:
    """Duplicated from body/rutas/asistente.py's `_hora_desde_minutos` (that module is outside
    this slice's touches, same reasoning its own docstrings already give for duplicating out of
    this one): the inverse of horizonte._minutos_despues_mediodia's convention (minutes after
    12:00 noon, wrapping across midnight) -- 690 -> 23:30, 765 -> 00:45."""
    total = int(round(total))
    hh = ((total // 60) + 12) % 24
    mm = total % 60
    return f"{hh:02d}:{mm:02d}"


def _plan_medida_label(t: T, medida: str) -> str:
    if medida in horizonte.MEDIDAS:
        return t("asistente.propuesta.plan_medida." + medida)
    return t("metric." + medida)


def _plan_minutos_txt(t: T, valor) -> str:
    """Ruling 2 (BODY-PLAN-PANTALLA-1-R): one measure, one unit on a row -- the weekly target for
    a `min`-unit measure is written with the SAME formatter its real figure already uses on this
    row (t.minutes), so "sueño: al menos 420 min" beside "6 h 51 de media" becomes "al menos 7 h"
    beside it instead -- never two units on one row. A whole hour drops t.minutes' own trailing
    ":00" (420 -> "7 h", not "7 h 00")."""
    txt = t.minutes(valor)
    return txt[:-3] if txt.endswith(" 00") else txt


def _plan_target_txt(t: T, defs: dict, medida: str, sentido: str, valor) -> str:
    """The weekly target in plain words, reusing the same asistente.propuesta.plan_* vocabulary
    BODY-PLAN-PROPUESTAS-1-R already built for this exact phrasing (session/clock/minute shapes
    for horizonte.MEDIDAS, comun._fig_unit for any other metric_def key)."""
    info = horizonte.MEDIDAS.get(medida)
    sentido_txt = t("asistente.propuesta.plan_sentido." + sentido)
    if info is not None and info["unit"] == "hora":
        hora = _plan_hora_desde_minutos(valor)
        if medida == "hora_acostarse":
            clave = ("asistente.propuesta.plan_reloj_acostarse_antes" if sentido == "antes_de"
                     else "asistente.propuesta.plan_reloj_acostarse_despues")
        else:
            clave = ("asistente.propuesta.plan_reloj_levantarse_antes" if sentido == "antes_de"
                     else "asistente.propuesta.plan_reloj_levantarse_despues")
        return t(clave, hora=hora)
    if info is not None and info["unit"] == "sesiones":
        uno = valor == 1
        if medida == "sesiones_fuerza":
            nombre = (t("asistente.propuesta.plan_sesion_fuerza_one") if uno
                      else t("asistente.propuesta.plan_sesion_fuerza"))
        else:
            nombre = (t("asistente.propuesta.plan_sesion_cardio_one") if uno
                      else t("asistente.propuesta.plan_sesion_cardio"))
        return t("asistente.propuesta.plan_sesion_valor", sentido=sentido_txt, n=t.num(valor), medida=nombre)
    if info is not None:  # unit 'min'
        valor_txt = _plan_minutos_txt(t, valor)
    else:
        valor_txt = comun._fig_unit(t, medida, valor, defs)
    return t("asistente.propuesta.plan_medida_valor", medida=_plan_medida_label(t, medida), sentido=sentido_txt,
              valor=valor_txt)


def _plan_real_txt(t: T, defs: dict, medida: str, real) -> str:
    """The real figure in plain words, or the honest gap (DESIGN rule 6) when nothing was measured
    -- "2 so far" for a session count, "23:10 typical" for a clock-time median, a plain minutes
    figure for a sum/average, never 0 standing in for "no data"."""
    if real is None:
        return t("goals.plan.sin_dato_reloj")
    info = horizonte.MEDIDAS.get(medida)
    if info is not None and info["unit"] == "hora":
        return t("goals.plan.real_hora", hora=_plan_hora_desde_minutos(real))
    if info is not None and info["unit"] == "sesiones":
        return t("goals.plan.real_sesiones", n=t.num(real))
    if info is not None:  # unit 'min'
        return t("goals.plan.real_minutos", valor=t.minutes(real))
    return comun._fig_unit(t, medida, real, defs)


def _plan_zona_nota(t: T, linea: dict) -> str | None:
    """DESIGN rule 6 / ruling 2: a cardio line is counted by session, never by heart-rate zone
    (horizonte._real_medida's own `zona_medida: False`) -- said once, plainly, not left implicit."""
    return t("goals.plan.zona_no_medida") if linea.get("zona_medida") is False else None


def _plan_regla_txt(t: T, r: dict) -> str | None:
    """Ruling 2: a measurable rule gets its own "N of M days" this week; a text-only one (no
    chequeo) is never judged -- the person's own words stand alone."""
    if r["solo_texto"]:
        return None
    return t("goals.plan.rule_progress", cumple=t.num(r["dias_cumple"]), aplica=t.num(r["dias_aplica"]))


def _plan_sesiones_dias(t: T, sesiones: list[dict]) -> list[dict]:
    """Groups this week's planned `plan` rows by day, in day order (already guaranteed by
    horizonte.semana's own Monday..Sunday iteration) -- each group a short weekday+day label and
    its sessions, done/not done (ruling 2)."""
    out: list[dict] = []
    grupos: dict[str, dict] = {}
    for s in sesiones:
        grupo = grupos.get(s["day"])
        if grupo is None:
            d = date.fromisoformat(s["day"])
            # BODY-PLAN-PANTALLA-1: 'sesiones', never 'items' -- a dict's own `.items` method
            # shadows a same-named key under Jinja's attribute-then-item lookup, so
            # `{% for it in d.items %}` would iterate the builtin method, not this list.
            grupo = {"label": f"{t('date.days')[d.weekday()]} {d.day}", "sesiones": []}
            grupos[s["day"]] = grupo
            out.append(grupo)
        grupo["sesiones"].append({"title": s["title"], "time": s["time"], "done": s["status"] == "done"})
    return out


def _plan_checkpoint_ctx(t: T, defs: dict, c: dict) -> dict:
    """BODY-PLAN-CHECKPOINT-REFERENCIA-1 ruling 5: a reference criterion (`crit["referencia"]`)
    reads as the existing target sentence built from `objetivo` (base +/- cambio, ruling 2) with
    "respecto al inicio"/"compared with the start" appended, then its own `base` line -- or, with
    no base at all, the honest "sin_referencia" line in its place. The `sin_referencia` chip
    reuses `sin_dato`'s own text and class (ruling 5's last line), never a new chip colour."""
    cls, chip = _plan_estado_chip(t, c["estado"])
    criterios = []
    for crit in c["criterios"]:
        estado_c = crit["estado"] or "pendiente"
        ccls, cchip = _plan_estado_chip(t, "sin_dato" if estado_c == "sin_referencia" else estado_c)
        if crit.get("referencia"):
            if crit["objetivo"] is not None:
                objetivo_txt = _plan_target_txt(t, defs, crit["medida"], crit["sentido"], crit["objetivo"])
                target = capitalizar(t("goals.plan.target_referencia", objetivo=objetivo_txt))
            else:
                target = t("goals.plan.sin_referencia", dias=t.num(crit["referencia_dias"] or 14))
            base = (t("goals.plan.inicio", base=_plan_real_txt(t, defs, crit["medida"], crit["base"]))
                    if crit["base"] is not None else None)
        else:
            target = capitalizar(_plan_target_txt(t, defs, crit["medida"], crit["sentido"], crit["valor"]))
            base = None
        criterios.append({
            "target": target,
            "real": _plan_real_txt(t, defs, crit["medida"], crit["real"]) if crit["estado"] else None,
            "base": base, "cls": ccls, "chip": cchip,
        })
    return {"id": c["id"], "date": comun._short_date(t, date.fromisoformat(c["day"])), "titulo": c["titulo"],
            "nota": c.get("nota"), "cls": cls, "chip": chip, "criterios": criterios}


def _build_plan_ctx(conn, t: T, defs: dict, g, person_id: int, today: date, semana_q: str | None) -> dict:
    """Ruling 1-3: the plan section's whole context, built ONLY from horizonte.semana and
    horizonte.checkpoints -- never a second horizonte_* read. `semana_q` is the `?semana=` query
    param (a date, clamped to the horizon's own start_day..deadline, ruling 2's week navigation)."""
    goal_id = g["id"]
    start_monday = fechas.lunes_de(date.fromisoformat(g["start_day"]))
    end_monday = fechas.lunes_de(date.fromisoformat(g["deadline"]))
    this_monday = fechas.lunes_de(today)
    try:
        chosen = fechas.lunes_de(date.fromisoformat(semana_q)) if semana_q else this_monday
    except ValueError:
        chosen = this_monday
    chosen = max(start_monday, min(chosen, end_monday))

    semana_data = horizonte.semana(conn, goal_id, person_id, chosen.isoformat(), hoy=today)
    checkpoints_data = horizonte.checkpoints(conn, goal_id, person_id, hoy=today)

    lineas = []
    for linea in semana_data["lineas"]:
        cls, chip = _plan_estado_chip(t, linea["estado"])
        lineas.append({
            "target": capitalizar(_plan_target_txt(t, defs, linea["medida"], linea["sentido"], linea["valor"])),
            "real": _plan_real_txt(t, defs, linea["medida"], linea["real"]),
            "cls": cls, "chip": chip, "zona_nota": _plan_zona_nota(t, linea), "nota": linea.get("nota"),
        })

    reglas = [{"texto": r["texto"], "progreso": _plan_regla_txt(t, r)}
              for r in semana_data["reglas"] if r["dias_aplica"] > 0]

    n = (date.fromisoformat(g["deadline"]) - today).days
    if n < 0:
        days_left_text = t("goals.plan.ended")
    elif n == 1:
        days_left_text = t("goals.plan.days_left_one")
    else:
        days_left_text = t("goals.plan.days_left", n=t.num(n))

    targets = []
    for h in conn.execute("SELECT id, title FROM goal WHERE horizonte_goal_id = ? ORDER BY id", (goal_id,)):
        check = _current_week_check(conn, h["id"], person_id, this_monday.isoformat())
        cls, verdict = _verdict(t, check["on_track"])
        targets.append({"id": h["id"], "title": h["title"], "cls": cls, "verdict": verdict})

    experiments = [dict(r) for r in conn.execute(
        "SELECT id, titulo FROM experimento WHERE goal_id = ? AND person_id = ? ORDER BY id",
        (goal_id, person_id))]

    siguiente = next((c for c in checkpoints_data if c["estado"] == "pendiente"), None)
    pasados = [c for c in checkpoints_data if c["estado"] != "pendiente"]

    prev_monday, next_monday = chosen - timedelta(7), chosen + timedelta(7)

    return {
        "days_left_text": days_left_text,
        "week": {
            "label": t("goals.week_of", date=comun._short_date(t, chosen)),
            "titulo": semana_data["titulo"], "nota": semana_data["nota"], "lineas": lineas,
            "dias": _plan_sesiones_dias(t, semana_data["sesiones_planeadas"]), "reglas": reglas,
            "prev": prev_monday.isoformat() if prev_monday >= start_monday else None,
            "next": next_monday.isoformat() if next_monday <= end_monday else None,
        },
        "targets": targets,
        "checkpoint_next": _plan_checkpoint_ctx(t, defs, siguiente) if siguiente else None,
        "checkpoints_past": [_plan_checkpoint_ctx(t, defs, c) for c in pasados],
        "experiments": experiments,
        "fases": _plan_fases_ctx(conn, t, goal_id, today),
        "musculo": _plan_musculo_ctx(conn, t, goal_id, person_id, this_monday, today),
        "bloque": _plan_bloque_ctx(t, info_bloque) if (info_bloque := horizonte.info_bloque(
            conn, goal_id, today.isoformat())) else None,
    }


def _plan_fases_ctx(conn, t: T, goal_id: int, today: date) -> list[dict]:
    """BODY-PLAN-FASES-2 ruling 4: every phase of this plan, in the person's own order, the
    current one marked, each phase's own rules listed under it -- a rule with no phase stays out
    of this block entirely (it already shows in `week.reglas` when it applies this week). One
    statement when the plan has no phase at all (`horizonte.fases`'s own early return below); two
    total once it has at least one, bounded regardless of how many phases or rules the plan has:
    `horizonte.fases` (one), then every active rule's own texto/fase_id in one query, grouped in
    Python."""
    fases_data = horizonte.fases(conn, goal_id, hoy=today)
    if not fases_data:
        return []
    reglas_por_fase: dict[int, list[str]] = {}
    for r in conn.execute(
        "SELECT texto, fase_id FROM horizonte_regla WHERE horizonte_goal_id = ? AND activa = 1 "
        "AND fase_id IS NOT NULL ORDER BY orden, id", (goal_id,)
    ):
        reglas_por_fase.setdefault(r["fase_id"], []).append(r["texto"])
    return [{
        "id": f["id"], "titulo": f["titulo"],
        "fechas": t("goals.plan.fase_fechas", desde=comun._short_date(t, date.fromisoformat(f["start_day"])),
                    hasta=comun._short_date(t, date.fromisoformat(f["end_day"]))),
        "nota": f.get("nota"), "actual": f["actual"], "reglas": reglas_por_fase.get(f["id"], []),
    } for f in fases_data]


def _num_series(t: T, v: float) -> str:
    """BODY-MUSCULO-19-1 ruling 3: a series count is a float now (secondary-mover weights add
    0.5) -- shown at most one decimal, and never a trailing ".0" for a whole number. t.num's own
    `decimals` stays fixed per call, so the choice of 0 vs 1 is made here instead."""
    redondeado = round(v, 1)
    decimales = 0 if redondeado == int(redondeado) else 1
    return t.num(redondeado, decimals=decimales)


def _musculo_bar_rows(t: T, filas: list[dict]) -> list[dict]:
    """BODY-ENTRENO-BLOQUE-MUSCULO-1 ruling 5: `horizonte.series_por_musculo_semana`'s own rows,
    rendered as bars -- each row's bar fills to min(100%, hechas/meta); the fill colour and the
    accompanying word follow the estado that function already decided, never recomputed here.
    Extracted from `_plan_musculo_ctx` (BODY-REDISENO-2-METAS) so the Goals list's own active-
    block card (`_bloque_activo_ctx`) can render the SAME bars from the SAME `filas` its figure
    card already fetched, never a second `series_por_musculo_semana` call for one request."""
    out = []
    for f in filas:
        pct = min(100, round(f["hechas"] / f["meta"] * 100)) if f["meta"] else 0
        if f["estado"] == "corto":
            bar_cls, chip, chip_cls = "c-amber", t("goals.plan.musculo_corto"), "warn"
        elif f["estado"] == "pasado":
            bar_cls, chip, chip_cls = "c-danger", t("goals.plan.musculo_pasado"), "low"
        else:
            bar_cls, chip, chip_cls = "c-body", None, None
        out.append({
            # BODY-ENTRENO-BLOQUE-TIPO-1 ruling 9: this row's label STARTS the line ("Chest",
            # "Pecho"), unlike cuerpo.grupo.*'s own mid-sentence uses (hoy.py's lists), which stay
            # lowercase and untouched.
            "label": capitalizar(t("cuerpo.grupo." + f["region"])),
            "texto": t("goals.plan.musculo_series", hechas=_num_series(t, f["hechas"]),
                       meta=_num_series(t, f["meta"])),
            "pct": pct, "bar_cls": bar_cls, "chip": chip, "chip_cls": chip_cls,
        })
    return out


def _plan_musculo_ctx(conn, t: T, goal_id: int, person_id: int, this_monday: date, today: date) -> list[dict]:
    """BODY-ENTRENO-BLOQUE-MUSCULO-1 ruling 5: the plan screen's own «Esta semana, series por
    músculo» card -- ALWAYS the current week (this_monday/today), independent of the weekly-
    targets card's own `?semana=` navigation above: the title says "this week"."""
    filas = horizonte.series_por_musculo_semana(conn, goal_id, person_id, this_monday.isoformat(),
                                                 today.isoformat())
    return _musculo_bar_rows(t, filas)


def _plan_bloque_ctx(t: T, info: dict) -> dict:
    """BODY-ENTRENO-BLOQUE-TIPO-1 ruling 6: the plan screen's subtitle, the deload chip/line on
    the per-muscle card, and the block's own week strip (done weeks, this week outlined, deload
    weeks in the night tint) -- all built from horizonte.info_bloque's own data, never
    recomputed here. The strip's own aria text picks ONE word per week (descarga > actual >
    hecha > futura) -- a week can visually carry both a fill (hecha) and the night tint
    (descarga) at once, but the accessible label says only the more notable one.

    BODY-ENTRENO-BLOQUE-PULIDO-1 ruling 1: each cell's own VISIBLE `numero` (the aria text stays
    the sentence above); `mini`, the small word under it, follows the SAME descarga > actual
    precedence as the aria word -- a deload week says "descarga"/"deload" whether or not it is
    also the current week, any other current week says "ahora"/"now", and hecha/futura carry no
    mini word at all (ruling 1's own "under the current week ... and under a deload week")."""
    pct = round(info["factor"] * 100)
    palabras = {
        "hecha": t("goals.plan.bloque_semana_hecha"), "actual": t("goals.plan.bloque_semana_actual"),
        "futura": t("goals.plan.bloque_semana_futura"), "descarga": t("goals.plan.bloque_semana_descarga"),
    }
    strip = []
    for s in info["semanas"]:
        clases = [s["estado"]]
        palabra = palabras[s["estado"]]
        if s["es_descarga"]:
            clases.append("descarga")
            palabra = palabras["descarga"]
            mini = t("goals.plan.bloque_semana_descarga")
        elif s["estado"] == "actual":
            mini = t("goals.plan.bloque_semana_ahora")
        else:
            mini = None
        strip.append({"clase": " ".join(clases), "numero": t.num(s["n"]), "mini": mini,
                      "aria": t("goals.plan.bloque_semana_aria", n=t.num(s["n"]), estado=palabra)})
    return {
        "subtitulo": t("goals.plan.bloque_subtitulo", tipo=t(info["nombre_i18n"]), n=t.num(info["semana_n"]),
                       total=t.num(info["semana_total"])),
        "es_descarga": info["es_descarga"],
        "chip": t("goals.plan.bloque_descarga_chip") if info["es_descarga"] else None,
        "descarga_texto": t("goals.plan.bloque_descarga_pct", pct=t.num(pct)) if info["es_descarga"] else None,
        "strip": strip,
        "leyenda_hecha": t("goals.plan.bloque_semana_hecha"), "leyenda_descarga": t("goals.plan.bloque_semana_descarga"),
    }


# BODY-REGISTRO-COBERTURA-2 (ORCH-CARLOS-DELEGATES-TIER-1-1): the SCREEN side of
# BODY-REGISTRO-COBERTURA-1's own count (body/registro_cobertura.py, called here, never edited).
# Stream label and count-sentence i18n keys, in MODELO order (registro_cobertura.STREAMS).
_REGISTRO_LABEL_KEY = {
    "sueno": "goals.registro.stream.sueno", "comidas": "goals.registro.stream.comidas",
    "proteina": "goals.registro.stream.proteina", "peso": "goals.registro.stream.peso",
    "cintura": "goals.registro.stream.cintura", "entreno": "goals.registro.stream.entreno",
}
_REGISTRO_CADENCIA_KEY = {
    "nightly": "goals.registro.cadencia.nightly", "daily": "goals.registro.cadencia.daily",
    "weekly": "goals.registro.cadencia.weekly",
}
# Ruling 2: "the newest missing ones in words ... at most 3 named then «y N más»".
_REGISTRO_FALTAN_MOSTRADOS = 3


def _registro_dia_label(t: T, d: date) -> str:
    """"lun 17" -- weekday abbreviated the same way `_short_date` abbreviates a month (`[:3]` on
    the full catalogue word), never a new weekday catalogue."""
    return f"{t('date.days')[d.weekday()][:3]} {d.day}"


def _registro_semana_label(t: T, lunes: date) -> str:
    return t("goals.registro.semana_de", date=f"{lunes.day} {t('date.months')[lunes.month - 1][:3]}")


def _registro_faltan_txt(t: T, faltan: list[str], cadencia: str) -> str | None:
    if not faltan:
        return None
    etiqueta = _registro_semana_label if cadencia == "weekly" else _registro_dia_label
    nombrados = [etiqueta(t, date.fromisoformat(d)) for d in faltan[:_REGISTRO_FALTAN_MOSTRADOS]]
    resto = len(faltan) - len(nombrados)
    items = ", ".join(nombrados)
    if resto > 0:
        items = f"{items} {t('goals.registro.y_mas', n=t.num(resto))}"
    return t("goals.registro.faltan", items=items)


def _registro_ctx(conn, t: T, person_id: int, goal_id: int, today: date) -> dict | None:
    """Ruling 1: one call to `registro_cobertura.cobertura` -- never per stream -- absent entirely
    (None) when this goal is not a dated plan or has no stream to report, so a non-plan goal's page
    stays byte-identical (the caller never reaches this function for one, ruling 1's own gate).
    Ruling 3: a stream never used at all is named in ONE shared muted line, never its own row."""
    out = registro_cobertura.cobertura(conn, person_id, goal_id, hasta=today)
    streams = out["streams"]
    if not streams:
        return None
    filas = []
    sin_uso_nombres = []
    for stream in registro_cobertura.STREAMS:
        s = streams.get(stream)
        if s is None:
            continue
        nombre = t(_REGISTRO_LABEL_KEY[stream])
        if s["sin_uso"]:
            sin_uso_nombres.append(nombre)
            continue
        completo = s["cubiertos"] == s["esperados"]
        filas.append({
            "nombre": nombre,
            "cuenta": t(_REGISTRO_CADENCIA_KEY[s["cadencia"]], n=t.num(s["cubiertos"]), m=t.num(s["esperados"])),
            "completo": completo,
            "faltan_txt": None if completo else _registro_faltan_txt(t, s["faltan"], s["cadencia"]),
            # Ruling 4: sleep has no manual log -- its row links to the Día of the newest missing
            # night when one is missing, else nothing; the other five streams have no existing
            # logging route at all (census in this slice's own report), so they never link.
            "link": f"/day/{s['faltan'][0]}" if stream == "sueno" and s["faltan"] else None,
        })
    # Ruling 5: the plan's own range, muted -- "hasta hoy" unless the plan already ended before
    # today (out["hasta"] is min(hasta, plan end), so a mismatch with today means it ended).
    terminado = out["hasta"] != today.isoformat()
    desde_txt = comun._short_date(t, date.fromisoformat(out["desde"]))
    if terminado:
        rango = t("goals.registro.rango_terminado", desde=desde_txt,
                   hasta=comun._short_date(t, date.fromisoformat(out["hasta"])))
    else:
        rango = t("goals.registro.rango", desde=desde_txt)
    return {"filas": filas, "rango": rango,
            "sin_uso": t("goals.registro.sin_uso", items=", ".join(sin_uso_nombres)) if sin_uso_nombres else None}


def _razon_valores(conn, person_id: int, rows: list[dict]) -> dict[str, dict[str, float | None]]:
    """BODY-REDISENO-2-METAS ruling 5: each of goals.RAZON_FACTORES' own weekly figure, over
    `rows`' own evaluated weeks (goal_check rows, already filtered to on_track IS NOT NULL by the
    caller) -- one bounded query per factor across [min week, max week + 6 days], grouped into
    weeks in Python (ruling F: a new derivation runs once per request, never once per week).
    `horizonte._sesiones_cardio` (cardio/zone-2 sessions): goals.py sits below horizonte.py in
    this app's own import graph (horizonte.py already imports goals.py), so this read -- and
    goals.razon_meta's own pure comparison over its result -- live here, in the route layer,
    rather than in goals.py itself."""
    semanas = [date.fromisoformat(r["week_start"]) for r in rows]
    desde, hasta = min(semanas), max(semanas) + timedelta(6)
    cardio_dias = {s["day"] for s in horizonte._sesiones_cardio(conn, person_id, desde, hasta)}
    fuerza_dias = {s["day"] for s in entreno_racha.sesiones_fuerza(conn, person_id, desde, hasta)}
    noche_dias = {date.fromisoformat(r["day"]) for r in conn.execute(
        "SELECT day FROM shift WHERE person_id = ? AND day BETWEEN ? AND ? AND kind = 'night'",
        (person_id, desde.isoformat(), hasta.isoformat()))}
    sueno_por_dia = db.series(conn, "sleep_minutes", desde.isoformat(), hasta.isoformat(), person_id)

    valores: dict[str, dict[str, float | None]] = {f: {} for f in goals.RAZON_FACTORES}
    for r in rows:
        ws = r["week_start"]
        monday = date.fromisoformat(ws)
        sunday = monday + timedelta(6)
        dias_iso = [(monday + timedelta(i)).isoformat() for i in range(7)]
        valores["zona2"][ws] = float(sum(1 for d in cardio_dias if monday <= d <= sunday))
        valores["fuerza"][ws] = float(sum(1 for d in fuerza_dias if monday <= d <= sunday))
        valores["turno_noche"][ws] = float(sum(1 for d in noche_dias if monday <= d <= sunday))
        sueno_semana = [sueno_por_dia[d] for d in dias_iso if d in sueno_por_dia]
        valores["sueno_prom"][ws] = statistics.fmean(sueno_semana) if sueno_semana else None
    return valores


def _goal_why_text(t: T, comparacion: dict | None) -> str | None:
    """Ruling 5: goals.razon_meta's own comparison, in words -- the mock's own sentence shape
    ("your N best weeks all had ..."). None when there is no comparison (the caller keeps the
    plain verdict chip)."""
    if comparacion is None:
        return None
    factor = comparacion["factor"]
    valor_txt = (t.minutes(round(comparacion["on_avg"])) if factor == "sueno_prom"
                 else _num_series(t, comparacion["on_avg"]))
    sufijo = factor + "_" + ("mas" if comparacion["mas"] else "menos")
    clause = t("goals.why.clause." + sufijo, valor=valor_txt)
    return t("goals.why.sentence", n=t.num(comparacion["n"]), clause=clause)


def _goal_why(conn, t: T, g, person_id: int) -> str | None:
    """Ruling 5: a metric goal's own "why" sentence -- its evaluated weeks (goal_check rows with
    on_track already decided, never the live current week: BODY-SEGURIDAD-3 never stores that
    one), goals.razon_meta's own comparison over goals.RAZON_MODELO's fixed factors. A habit goal,
    or a metric goal with too few evaluated weeks, costs this screen nothing beyond the one
    goal_check query it already runs below for every other active metric goal's own history."""
    if g["kind"] != "metric":
        return None
    rows = [dict(r) for r in conn.execute(
        "SELECT week_start, on_track FROM goal_check WHERE goal_id = ? AND person_id = ? "
        "AND on_track IS NOT NULL ORDER BY week_start", (g["id"], person_id))]
    if len(rows) < goals.RAZON_MODELO["min_semanas"]:
        return None
    comparacion = goals.razon_meta(rows, _razon_valores(conn, person_id, rows))
    return _goal_why_text(t, comparacion)


_ORDEN_REGION_METAS: dict[str, int] = {r["clave"]: i for i, r in enumerate(anatomia.REGIONES)}
# Ruling 4: at most this many muscle dots per day cell -- the mock's own two-slot row, kept as a
# plain rendering cap (not a MODELO value: a day touching more regions than this just shows its
# two highest-priority ones, anatomia order, never an overflowing row).
_DOTS_POR_DIA = 2


def _semana_regiones(mes_datos: dict, dias_semana: list[str]) -> tuple[dict[str, set], dict[str, set]]:
    """Every region this week's own done+planned sessions touch (`todas`, ruling 4's dots) and,
    separately, only the still-open ones (`planeadas`, ruling 3's "next planned session") -- both
    from the SAME entreno_calendario.mes() read the caller already made, never a second pass over
    activity/plan."""
    por_dia = {d["day"]: d for d in mes_datos["dias"]}
    todas: dict[str, set] = {}
    planeadas: dict[str, set] = {}
    for iso in dias_semana:
        cell = por_dia.get(iso)
        if cell is None:
            todas[iso], planeadas[iso] = set(), set()
            continue
        t_regs = {r["region"] for s in cell["sesiones"] for r in s["regiones"]}
        p_regs = {r["region"] for p in cell["planeadas"] for r in p["regiones"]}
        todas[iso] = t_regs | p_regs
        planeadas[iso] = p_regs
    return todas, planeadas


def _bloque_sentence(t: T, filas: list[dict], planeadas_regiones: dict[str, set],
                      monday: date, today: date) -> str | None:
    """Ruling 3: the region furthest short of this week's target, and the next (today or later)
    day this week whose still-open plan touches it -- one sentence, or None when no region is
    short, or no such day exists this week."""
    cortos = [f for f in filas if f["estado"] == "corto" and f["meta"] > f["hechas"]]
    if not cortos:
        return None
    peor = max(cortos, key=lambda f: f["meta"] - f["hechas"])
    gap = peor["meta"] - peor["hechas"]
    for i in range(max(0, (today - monday).days), 7):
        d = monday + timedelta(i)
        if peor["region"] in planeadas_regiones.get(d.isoformat(), ()):
            return t("goals.bloque.corto_sentence", musculo=capitalizar(t("cuerpo.grupo." + peor["region"])),
                      n=_num_series(t, gap), dia=t("date.days")[d.weekday()])
    return None


def _etiqueta_sesion(t: T, titulo: str | None, tipo: str | None) -> str:
    """Duplicated from body/rutas/entreno_sesion.py's own `_nombre`/hoy.py's `_activity_name`
    (DESIGN rule 10, BODY-METAS-SEMANA-1): a nameless done session shows its translated kind when
    Garmin's own type code is one this app knows; an unknown code never prints the raw code, only
    the plain generic label. `titulo`/`tipo` come from entreno_calendario.mes()'s own "sesiones"
    entries, which stay pure and never do this labelling themselves."""
    if titulo:
        return titulo
    if tipo in history.KNOWN_ACTIVITY_TYPES:
        return t("activity.type." + tipo)
    return t("activity.generic")


def _bloque_activo_ctx(conn, t: T, person_id: int, today: date) -> dict | None:
    """BODY-REDISENO-2-METAS rulings 1-4: the Goals list's own active-block card (the figure lit
    by the block's per-muscle targets, this week's sets as bars, the block's own weeks strip, one
    'furthest short' sentence) and this week's sessions strip (muscle dots in the figure's own
    colours, night shifts named) -- ONE dict, since both are absent together (ruling 2's own
    words, 'No active horizon goal -> the figure card is absent'; the sessions strip sits in the
    same cluster, ruling 1). None without an active horizon goal."""
    ids = horizonte.horizontes(conn, person_id, today, solo_activos=True)
    if not ids:
        return None
    goal_id = ids[0]
    g = conn.execute("SELECT title FROM goal WHERE id = ?", (goal_id,)).fetchone()
    this_monday = fechas.lunes_de(today)
    sunday = this_monday + timedelta(6)

    filas = horizonte.series_por_musculo_semana(conn, goal_id, person_id, this_monday.isoformat(),
                                                 today.isoformat())
    info = horizonte.info_bloque(conn, goal_id, today.isoformat())
    bloque = _plan_bloque_ctx(t, info) if info else None
    titulo = t("goals.bloque.titulo", title=g["title"], sub=bloque["subtitulo"]) if bloque else g["title"]

    mes_datos = entreno_calendario.mes(conn, person_id, today.year, today.month, 7, hoy=today)
    dias_semana = [(this_monday + timedelta(i)).isoformat() for i in range(7)]
    todas_regiones, planeadas_regiones = _semana_regiones(mes_datos, dias_semana)
    estados_modelo = giro.estados_desde_series_musculo(filas)

    caption = (_bloque_sentence(t, filas, planeadas_regiones, this_monday, today)
               or t("goals.bloque.caption_default"))
    giro_ctx = comun.giro_ctx_base(t, ["giro"], periodo_control=False)
    giro_ctx["estados"] = giro.construir_estados(estados_modelo)
    cuerpo = {"giro": giro_ctx, "caption": caption, "caption_limitada": None}

    noches = {r["day"] for r in conn.execute(
        "SELECT day FROM shift WHERE person_id = ? AND day BETWEEN ? AND ? AND kind = 'night'",
        (person_id, this_monday.isoformat(), sunday.isoformat()))}
    por_dia = {d["day"]: d for d in mes_datos["dias"]}
    sesiones = []
    for iso in dias_semana:
        d = date.fromisoformat(iso)
        cell = por_dia.get(iso)
        titulos = []
        if cell:
            titulos = [_etiqueta_sesion(t, s["titulo"], s["tipo"]) for s in cell["sesiones"]] + \
                [p["titulo"] for p in cell["planeadas"]]
        noche = iso in noches
        if noche and not titulos:
            que = t("goals.week.night")
        elif titulos:
            que = titulos[0]
        else:
            que = t("goals.week.rest")
        regiones = sorted(todas_regiones.get(iso, ()),
                          key=lambda r: _ORDEN_REGION_METAS.get(r, len(_ORDEN_REGION_METAS)))[:_DOTS_POR_DIA]
        sesiones.append({
            # BODY-METAS-SEMANA-1: the visible cell uses the SHORT day name (375px cells have no
            # room for "miércoles"/"sábado"); the aria-label keeps the full day name.
            "dow": t("date.days_short")[d.weekday()], "que": que, "noche": noche, "href": f"/day/{iso}",
            "aria": t("goals.week.day_aria", dow=t("date.days")[d.weekday()], que=que),
            "regiones": [{"region": r, "estado": estados_modelo.get(r, "sin_datos")} for r in regiones],
        })

    return {"titulo": titulo, "bloque": bloque, "musculo": _musculo_bar_rows(t, filas), "cuerpo": cuerpo,
            "calendario_href": "/entreno/calendario", "sesiones": sesiones, "colores": giro.COLORES}


def _goals_household_ctx(conn, t: T, person_id: int, active_rows) -> dict | None:
    """Ruling 6: the Goals list's own household card -- the SAME member-verdict shape goal.html's
    own card already builds (_household_members_ctx, 'as today's members card'), for the first
    active shared goal. None when no active goal is shared, or the viewer's own household has no
    other member."""
    shared = next((g for g in active_rows if g["visibility"] == "household"), None)
    if shared is None:
        return None
    members = _household_members_ctx(conn, t, shared["id"], person_id)
    if not members:
        return None
    return {"shared_goal": t("goals.household.shared_goal", title=shared["title"]), "members": members}


def _dia_mes_corto(t: T, d: date) -> str:
    """"6 dic" -- day and abbreviated month, no year: the short form a date inside a near-today
    window already uses elsewhere (hoy._dia_mes, experimentos._dia_mes), never comun._short_date's
    year-bearing form, which would be noise inside Hogar's own 7-day window."""
    return f"{d.day} {t('date.months')[d.month - 1][:3]}"


def _goals_hogar_recetas_ctx(conn, t: T, person_id: int, today) -> dict | None:
    """BODY-METAS-HOGAR-RECETAS-1: the mock's «De Hogar: comidas que alimentaron el bloque» card,
    right after the household card above -- None (so the template draws nothing) when this person
    has had no Hogar meal in the last `hogar_recetas_metas.MODELO['relacion_dias']` days.

    ORCH-CARLOS-DELEGATES-TIER-1-1 ruling 1: `mostrar_cta_meta` is true whenever this card shows
    AND `r['metas']` is empty -- no active raise/lower intake goal -- so the template can offer
    "make a goal from these meals"; with a qualifying goal the card stays exactly as it was."""
    r = hogar_recetas_metas.resumen(conn, person_id, today)
    if r is None:
        return None
    ventana = hogar_recetas_metas.MODELO["dias"]
    if r["comidas"] == 0:
        lineas = [t("goals.hogar_recetas.sin_comidas_semana", ventana=ventana)]
    else:
        lineas = [t("goals.hogar_recetas.resumen", n=r["comidas"], d=r["dias_con_hogar"], ventana=ventana)]
        for m in r["metas"]:
            etiqueta = t("metric." + m["metric_key"])
            etiqueta_frase = etiqueta[:1].lower() + etiqueta[1:]
            lineas.append(t("goals.hogar_recetas.meta_linea", metrica=etiqueta_frase,
                             m=m["cumplida_en"], d=r["dias_con_hogar"]))
    dias = [{"href": f"/day/{d}", "texto": _dia_mes_corto(t, date.fromisoformat(d))} for d in r["dias"]]
    return {"lineas": lineas, "dias": dias, "mostrar_cta_meta": not r["metas"]}


def _nest_horizontes(rows, built_cards: list[dict]) -> list[dict]:
    """Ruling 4: within this SAME /goals section, a horizon's own child goals nest under its card
    (`c['children']`) instead of standing as separate top-level rows -- no extra query, `rows` is
    already this section's own fetched goal rows. A child whose horizon is not in this same list
    (not accessible to this viewer, or sitting in a different status section) is simply never
    matched here, so it stays top-level."""
    by_id = {r["id"]: r for r in rows}
    cards_by_id = {c["id"]: c for c in built_cards}
    for c in built_cards:
        c["children"] = [cards_by_id[rid] for rid, r in by_id.items() if r["horizonte_goal_id"] == c["id"]]
    return [c for c in built_cards if by_id[c["id"]]["horizonte_goal_id"] not in by_id]


@router.get("/goals")
@comun._cierra_conexion
def goals_list(person_id: int = Depends(identity.current_person_id)):
    conn, person, t = comun._ctx(person_id)
    today = comun._today_local(person)
    week_start = fechas.lunes_de(today).isoformat()
    defs = comun._defs(conn)

    hh = household.household_of(conn, person_id)
    scope_sql, scope_params = goals.goal_scope_sql(person_id, hh)
    active = conn.execute(f"SELECT * FROM goal WHERE status = 'active' AND {scope_sql} ORDER BY id",
                          scope_params).fetchall()
    proposed = conn.execute(f"SELECT * FROM goal WHERE status = 'proposed' AND {scope_sql} ORDER BY id",
                            scope_params).fetchall()
    archived = conn.execute(
        f"SELECT * FROM goal WHERE status IN ('paused', 'done', 'dropped') AND {scope_sql} ORDER BY id",
        scope_params).fetchall()

    cards = []
    for g in active:
        check = _current_week_check(conn, g["id"], person_id, week_start)
        cls, verdict = _verdict(t, check["on_track"])
        if g["kind"] == "metric":
            fig = comun._fig_unit(t, g["metric_key"], check["metric_avg"], defs)
            started = (t("goals.card.started", value=comun._fig_unit(t, g["metric_key"], g["baseline_value"], defs))
                      if g["baseline_value"] is not None else None)
            pct = _metric_pct(g, check["metric_avg"])
        else:
            fig = t("goals.card.milestone_fig", done=check["habits_done"] or 0, due=check["habits_due"] or 0)
            started = None
            pct = _time_pct(g, today)
        cards.append({"id": g["id"], "title": g["title"], "cls": cls, "verdict": verdict, "fig": fig,
                      "period": t("goals.card.this_week"), "target_text": _goal_target_text(t, defs, g),
                      "started": started, "pct": round(pct) if pct is not None else None,
                      "shared_line": _shared_line(conn, t, g, person_id),
                      "why": _goal_why(conn, t, g, person_id)})

    proposed_cards = [{"id": g["id"], "title": g["title"], "sub": _goal_target_text(t, defs, g),
                       "shared_line": _shared_line(conn, t, g, person_id)} for g in proposed]
    archived_cards = [{"id": g["id"], "title": g["title"], "status_text": t("goals.status." + g["status"]),
                       "shared_line": _shared_line(conn, t, g, person_id)} for g in archived]
    experiments_active, experiments_closed = experimentos.resumen_metas(conn, t, person_id, today)

    cards = _nest_horizontes(active, cards)
    proposed_cards = _nest_horizontes(proposed, proposed_cards)
    archived_cards = _nest_horizontes(archived, archived_cards)

    # BODY-REDISENO-2-METAS ruling 1-2: the active-block card and this week's sessions, absent
    # together without an active horizon goal.
    bloque = _bloque_activo_ctx(conn, t, person_id, today)
    # Ruling 6: the household card, right after the goals list and before experiments/proposed/
    # archived (ruling 1's own order) -- BODY-METAS-HOGAR-RECETAS-1 fills the Hogar-recipes place
    # right after this one, left empty here on purpose (shared ruling's own instruction).
    hogar = _goals_household_ctx(conn, t, person_id, active)
    hogar_recetas = _goals_hogar_recetas_ctx(conn, t, person_id, today)

    return comun._render("goals.html", t=t, tab="goals", hero=HERO_DISPONIBLE, cards=cards,
                   proposed=proposed_cards, archived=archived_cards, bloque=bloque, hogar=hogar,
                   hogar_recetas=hogar_recetas,
                   empty=not (active or proposed or archived), turnos=db.trabaja_turnos_si(conn, person_id),
                   experiments_active=experiments_active, experiments_closed=experiments_closed,
                   experiments_empty=not (experiments_active or experiments_closed))


def _practica_prefill(conn, person_id: int, raw) -> dict | None:
    """BODY-HISTORIA-VIDA-2 ruling 4: the "Retomar" flow's own entry point -- /goals/new?practica_id=X
    prefills a new goal and habit from that practice, the person's own and active only (a stale or
    tampered id just shows the plain empty form, never an error)."""
    if not raw:
        return None
    try:
        pid = int(raw)
    except ValueError:
        return None
    if not practicas.propia_activa(conn, person_id, pid):
        return None
    row = conn.execute("SELECT titulo FROM practica WHERE id = ?", (pid,)).fetchone()
    return {"id": pid, "titulo": row["titulo"]}


def _goal_new_metrics(conn, t: T, defs: dict, person_id: int, today: str) -> list[dict]:
    bases = baselines(conn, list(defs), today, person_id=person_id)
    metrics = []
    for k, d in defs.items():
        b = bases[k]
        metrics.append({"key": k, "label": t("metric." + k), "unit": comun._unit(t, d),
                        "direction": BETTER_TO_DIRECTION[d["better"]], "baseline": b.mean if b else None})
    return metrics


def _goal_new_values(f: dict | None) -> dict:
    """ORCH-CARLOS-DELEGATES-TIER-1-1: every goal_new.html field, read off a submitted form (or
    None, a fresh GET) -- the single source goal_new_form and goal_new_create's failure branch both
    render from, so a failed POST shows back exactly what the person typed instead of the form's
    plain defaults."""
    f = f or {}
    return {
        "kind": f.get("kind") if f.get("kind") in ("metric", "milestone") else "metric",
        "title": f.get("title") or "",
        "why": f.get("why") or "",
        "area": f.get("area") if f.get("area") in AREAS else "body",
        "metric_key": f.get("metric_key") or "",
        "direction": f.get("direction") or "",
        "target_value": f.get("target_value") or "",
        "baseline_value": f.get("baseline_value") or "",
        "deadline": f.get("deadline") or "",
        "visibility": f.get("visibility") if f.get("visibility") in ("private", "household") else "private",
        "habit_title": f.get("habit_title") or "",
        "habit_times": f.get("habit_times") or "1",
        "habit_per": f.get("habit_per") if f.get("habit_per") in ("day", "week", "month") else "week",
        "habit_context": f.get("habit_context") or "",
        "habit_practica_id": f.get("habit_practica_id") or "",
    }


@router.get("/goals/new")
@comun._cierra_conexion
def goal_new_form(request: Request, person_id: int = Depends(identity.current_person_id)):
    conn, person, t = comun._ctx(person_id)
    defs = comun._defs(conn)
    today_date = comun._today_local(person)
    today = today_date.isoformat()
    hh = household.household_of(conn, person_id)
    practica_prefill = _practica_prefill(conn, person_id, request.query_params.get("practica_id"))
    # ORCH-CARLOS-DELEGATES-TIER-1-1 ruling 2: only this exact value does anything -- any other
    # `desde` (or none) renders the plain form, never an error, same as a stale `practica_id`.
    desde_hogar_recetas = request.query_params.get("desde") == "hogar_recetas"
    seed = {}
    if practica_prefill:
        seed = {"title": t("goals.retomar_titulo", titulo=practica_prefill["titulo"]),
                "habit_title": practica_prefill["titulo"], "habit_practica_id": str(practica_prefill["id"])}
    elif desde_hogar_recetas:
        metric_key = hogar_recetas_metas.metrica_para_meta_nueva(conn, person_id, today_date)
        seed = {"kind": "metric", "area": "body", "metric_key": metric_key or ""}
    return comun._render("goal_new.html", t=t, tab="goals", metrics=_goal_new_metrics(conn, t, defs, person_id, today),
                   areas=AREAS, directions=DIRECTIONS, has_household=bool(hh and len(hh.member_ids) > 1),
                   turnos=db.trabaja_turnos_si(conn, person_id), practica_prefill=practica_prefill,
                   desde_hogar_recetas=desde_hogar_recetas,
                   values=_goal_new_values(seed), errors={}, bloque_semanas_preset=horizonte.BLOQUE_SEMANAS_PRESET)


@router.post("/goals/new")
@comun._cierra_conexion_async
async def goal_new_create(request: Request, person_id: int = Depends(identity.current_person_id)):
    conn, person, t = comun._ctx(person_id)
    f = await comun._form(request)
    today = comun._today_local(person).isoformat()
    defs = comun._defs(conn)
    kind = f.get("kind") if f.get("kind") in ("metric", "milestone") else None
    title = (f.get("title") or "").strip()

    # ORCH-CARLOS-DELEGATES-TIER-1-1 ruling 1: every branch collected, not short-circuited, so a
    # person who got two things wrong sees both at once -- each on its own field, never a single
    # combined redirect that drops whatever they already typed.
    errors: dict[str, str] = {}
    if not title:
        errors["title"] = t("goals.error.title")
    if kind is None:
        errors["kind"] = t("goals.error.kind")
    metric_key = direction = None
    target_value = baseline_value = None
    if kind == "metric":
        metric_key = f.get("metric_key")
        if metric_key not in defs:
            errors["metric_key"] = t("goals.error.metric_key")
        direction = f.get("direction")
        if direction not in DIRECTIONS:
            errors["direction"] = t("goals.error.direction")
        try:
            target_value = float(f.get("target_value", ""))
        except ValueError:
            errors["target_value"] = t("goals.error.target_value")
        try:
            baseline_value = float(f.get("baseline_value", ""))
        except ValueError:
            errors["baseline_value"] = t("goals.error.baseline_value")
    if kind is not None and not f.get("deadline"):
        errors["deadline"] = t("goals.error.deadline")

    if errors:
        hh = household.household_of(conn, person_id)
        resp = comun._render(
            "goal_new.html", t=t, tab="goals", metrics=_goal_new_metrics(conn, t, defs, person_id, today),
            areas=AREAS, directions=DIRECTIONS, has_household=bool(hh and len(hh.member_ids) > 1),
            turnos=db.trabaja_turnos_si(conn, person_id), practica_prefill=None,
            values=_goal_new_values(f), errors=errors, bloque_semanas_preset=horizonte.BLOQUE_SEMANAS_PRESET)
        resp.status_code = 400
        return resp

    why = (f.get("why") or "").strip() or None
    area = f.get("area") if f.get("area") in AREAS else "body"
    hh = household.household_of(conn, person_id)
    # A household goal is a milestone in v1 (BODY-HOGAR-MIEMBRO-1-M): the server decides this, not
    # the form -- goals.propose refuses kind='metric' with visibility='household' too, but a metric
    # goal is always private whatever the (possibly tampered or JS-less) form sent.
    visibility = "household" if kind == "milestone" and f.get("visibility") == "household" and hh else "private"
    hogar_id = hh.id if visibility == "household" else None
    if kind == "metric":
        gid = goals.propose(conn, person_id, title, today, area=area, why=why, kind="metric",
                            metric_key=metric_key, direction=direction, target_value=target_value,
                            baseline_value=baseline_value, deadline=f["deadline"], hogar_id=hogar_id,
                            visibility=visibility)
    else:
        gid = goals.propose(conn, person_id, title, today, area=area, why=why, kind="milestone",
                            deadline=f["deadline"], hogar_id=hogar_id, visibility=visibility)
    habit_title, habit_cadence = _parse_new_habit(f, "habit_")
    if habit_title:
        practica_id = _parse_practica_id(conn, person_id, f.get("habit_practica_id"))
        goals.add_habit(conn, gid, habit_title, habit_cadence, practica_id=practica_id)
    return RedirectResponse(f"/goals/{gid}", status_code=303)


@router.get("/goals/{goal_id}")
@comun._cierra_conexion
def goal_detail(goal_id: int, request: Request, person_id: int = Depends(identity.current_person_id)):
    conn, person, t = comun._ctx(person_id)
    access = goals.goal_access(conn, goal_id, person_id)
    if access is None:
        raise HTTPException(404)
    g = conn.execute("SELECT * FROM goal WHERE id = ?", (goal_id,)).fetchone()
    defs = comun._defs(conn)
    today = comun._today_local(person)
    monday = fechas.lunes_de(today)
    week_start = monday.isoformat()
    # The current week is computed live, never stored by a GET (BODY-SEGURIDAD-3): a row for it,
    # if one exists from the daily pull, is excluded from the queries below and replaced with this
    # fresher value everywhere it would otherwise show, so it is never shown twice.
    current_check = goals.evaluar_semana(conn, goal_id, person_id, week_start)

    chart = None
    chart_sin_puntos = False
    if g["kind"] == "metric" and g["deadline"] and g["baseline_value"] is not None and g["target_value"] is not None:
        checks_for_chart = [dict(r) for r in conn.execute(
            "SELECT week_start, metric_avg FROM goal_check WHERE goal_id = ? AND person_id = ? "
            "AND metric_avg IS NOT NULL AND week_start != ? ORDER BY week_start",
            (goal_id, person_id, week_start)).fetchall()]
        if current_check is not None and current_check["metric_avg"] is not None:
            checks_for_chart.append({"week_start": week_start, "metric_avg": current_check["metric_avg"]})
        chart = _goal_line_svg(t, defs, g, checks_for_chart, today)
        # BODY-GOAL-CHART-NO-CAPTION-1: the dashed plan line draws with zero actual weekly points
        # (useful on its own -- it shows the path to the target before any data arrives), but
        # goals.chart_hint invites tapping/dragging weeks that are not there. Caption on the real
        # gap, goals.chart_soon, instead -- the same honest-gap sentence the no-chart-at-all branch
        # already uses. charts.js never attaches a tap affordance here either way: _goal_line_svg
        # builds data_pts from these same checks, so zero checks means an empty list, and
        # profile.chart_figure omits data-points entirely for an empty list (`if not points`) --
        # confirmed by reading chart_figure, not assumed.
        chart_sin_puntos = not checks_for_chart

    history_rows = [dict(r) for r in conn.execute(
        "SELECT * FROM goal_check WHERE goal_id = ? AND person_id = ? AND week_start != ? "
        "ORDER BY week_start DESC LIMIT 7", (goal_id, person_id, week_start)).fetchall()]
    if current_check is not None:
        history_rows.insert(0, current_check)
    history_list = [{"week": t("goals.week_of", date=comun._short_date(t, date.fromisoformat(r["week_start"]))),
                     "text": _verdict_sentence(t, defs, g, r)} for r in history_rows]

    habits = _habits_for_goal(conn, goal_id)
    sunday = monday + timedelta(6)
    weekly_mine_ids = [h["id"] for h in habits
                       if (h["assignee_person_id"] is None or h["assignee_person_id"] == person_id)
                       and comun._habit_cadence(h).get("per", "week") == "week"]
    week_checks = _week_checks(conn, weekly_mine_ids, person_id, monday, sunday)

    habit_rows = []
    for h in habits:
        cadence = comun._habit_cadence(h)
        is_mine = h["assignee_person_id"] is None or h["assignee_person_id"] == person_id
        row = {"id": h["id"], "title": h["title"], "cadence": _cadence_text(t, cadence),
               "context": comun._context_label(t, cadence.get("context")),
               "context_cls": comun._context_chip_cls(cadence.get("context")), "mine": is_mine}
        if is_mine:
            done, due, period = goals.habit_progress(conn, h, person_id, monday, today)
            if period == "month":
                progress = t("goals.habit.progress_month", done=done, due=due)
            elif due:
                progress = t("goals.habit.progress", done=done, due=due)
            else:
                progress = t("goals.habit.not_due")
            if cadence.get("per", "week") == "week":
                done_days = week_checks.get(h["id"], set())
                checked_today = today.isoformat() in done_days
                week_strip = _week_strip(t, monday, today, done_days)
            else:
                checked_today = comun._habit_checked(conn, h["id"], person_id, today.isoformat())
                week_strip = None
            evidencia = None
            if h["practica_id"] is not None and practicas.propia_activa(conn, person_id, h["practica_id"]):
                evidencia = _evidencia_practica(t, conn, person_id, h["practica_id"])
            row.update({
                "progress": progress,
                "due_today": goals.habit_due_today(conn, h, person_id, today),
                "checked_today": checked_today,
                "week_strip": week_strip,
                "evidencia": evidencia,
            })
        else:
            other = conn.execute("SELECT display_name FROM person WHERE id = ?",
                                 (h["assignee_person_id"],)).fetchone()
            row["assignee_name"] = t("goals.habit_assignee", name=other["display_name"] if other else "?")
        habit_rows.append(row)

    members = None
    shared_line = None
    if g["visibility"] == "household":
        members = _household_members_ctx(conn, t, goal_id, person_id)
        shared_line = _shared_line(conn, t, g, person_id)

    latest_on_track = history_rows[0]["on_track"] if history_rows else None
    cls, verdict = _verdict(t, latest_on_track)

    enlace_error_app = request.query_params.get("app")
    if request.query_params.get("enlace") != "invalido" or enlace_error_app not in enlaces.APPS:
        enlace_error_app = None

    # Ruling 1 (BODY-PLAN-HOY-1): the plan lives IN goal detail -- only for a milestone goal that
    # is itself a horizon (horizonte.es_horizonte, the ONE definition of a plan); a metric goal
    # never is, so it costs this view nothing extra.
    plan = None
    if g["kind"] == "milestone" and horizonte.es_horizonte(conn, goal_id):
        plan = _build_plan_ctx(conn, t, defs, g, person_id, today, request.query_params.get("semana"))

    # BODY-REGISTRO-COBERTURA-2 ruling 1: a dated plan is `registro_cobertura`'s own definition --
    # a milestone with a deadline -- never narrowed to `horizonte.es_horizonte` (a bare dated
    # milestone with no plan rows at all is still a dated plan this slice's own count covers).
    # Gated the same way `plan` above is: a goal that fails this check pays no extra statement at
    # all, so it renders byte-identical to before this slice.
    registro = None
    if g["kind"] == "milestone" and g["deadline"]:
        registro = _registro_ctx(conn, t, person_id, goal_id, today)

    # Ruling 4: a child goal's own "part of the plan" line, linking back to its horizon -- only
    # when this viewer can also see that horizon (goals.goal_access, the same check every other
    # cross-goal link in this app already goes through).
    part_of = None
    if g["horizonte_goal_id"] is not None:
        hrow = conn.execute("SELECT id, title FROM goal WHERE id = ?", (g["horizonte_goal_id"],)).fetchone()
        if hrow is not None and goals.goal_access(conn, hrow["id"], person_id) is not None:
            part_of = {"id": hrow["id"], "title": hrow["title"]}

    return comun._render("goal.html", t=t, tab="goals", goal=g, cls=cls, verdict=verdict, chart=chart,
                   chart_sin_puntos=chart_sin_puntos,
                   history=history_list, habits=habit_rows, members=members, shared_line=shared_line,
                   is_creator=(access == "creator"), enlaces=enlaces.enlaces_de(conn, goal_id),
                   apps_por_enlazar=enlaces.apps_por_enlazar(conn, goal_id), enlace_error_app=enlace_error_app,
                   target_text=_goal_target_text(t, defs, g), area_label=t("goals.area." + g["area"]),
                   today=today.isoformat(), turnos=db.trabaja_turnos_si(conn, person_id),
                   plan=plan, part_of=part_of, registro=registro)


def _require_creator(conn, goal_id: int, person_id: int) -> None:
    """Editing G and activate/pause/finish/drop stay with the creator in v1 (BODY-HOGAR-MIEMBRO-1
    rule 5) -- a member, or a stranger, gets 404 exactly like an unknown goal."""
    if goals.goal_access(conn, goal_id, person_id) != "creator":
        raise HTTPException(404)


@router.post("/goals/{goal_id}/activate")
@comun._cierra_conexion
def goal_activate(goal_id: int, person_id: int = Depends(identity.current_person_id)):
    conn, _, _ = comun._ctx(person_id)
    _require_creator(conn, goal_id, person_id)
    goals.activate(conn, goal_id)
    return RedirectResponse(f"/goals/{goal_id}", status_code=303)


@router.post("/goals/{goal_id}/pause")
@comun._cierra_conexion
def goal_pause(goal_id: int, person_id: int = Depends(identity.current_person_id)):
    conn, _, _ = comun._ctx(person_id)
    _require_creator(conn, goal_id, person_id)
    goals.pause(conn, goal_id)
    return RedirectResponse(f"/goals/{goal_id}", status_code=303)


@router.post("/goals/{goal_id}/finish")
@comun._cierra_conexion
def goal_finish(goal_id: int, person_id: int = Depends(identity.current_person_id)):
    conn, _, _ = comun._ctx(person_id)
    _require_creator(conn, goal_id, person_id)
    goals.finish(conn, goal_id)
    return RedirectResponse("/goals", status_code=303)


@router.post("/goals/{goal_id}/drop")
@comun._cierra_conexion
def goal_drop(goal_id: int, person_id: int = Depends(identity.current_person_id)):
    conn, _, _ = comun._ctx(person_id)
    _require_creator(conn, goal_id, person_id)
    goals.drop(conn, goal_id)
    return RedirectResponse("/goals", status_code=303)


@router.post("/goals/{goal_id}/habits")
@comun._cierra_conexion_async
async def goal_add_habit(goal_id: int, request: Request, person_id: int = Depends(identity.current_person_id)):
    conn, _, _ = comun._ctx(person_id)
    if goals.goal_access(conn, goal_id, person_id) is None:
        raise HTTPException(404)
    g = conn.execute("SELECT visibility FROM goal WHERE id = ?", (goal_id,)).fetchone()
    f = await comun._form(request)
    title, cadence = _parse_new_habit(f)
    if title:
        # BODY-HOGAR-MIEMBRO-1 rule 4: on a household goal, the adder (creator or member) picks
        # "for me" (assignee = themselves) or "for both" (assignee = NULL, the default).
        assignee = person_id if g["visibility"] == "household" and f.get("for") == "me" else None
        goals.add_habit(conn, goal_id, title, cadence, assignee_person_id=assignee)
    return RedirectResponse(f"/goals/{goal_id}", status_code=303)


@router.post("/goals/{goal_id}/enlaces")
@comun._cierra_conexion_async
async def goal_add_enlace(goal_id: int, request: Request, person_id: int = Depends(identity.current_person_id)):
    conn, _, _ = comun._ctx(person_id)
    _require_creator(conn, goal_id, person_id)
    f = await comun._form(request)
    app_key = f.get("app")
    ref = enlaces.ref_desde_entrada(app_key, f.get("entrada"))
    if ref is None:
        suffix = f"&app={app_key}" if app_key in enlaces.APPS else ""
        return RedirectResponse(f"/goals/{goal_id}?enlace=invalido{suffix}#enlaces", status_code=303)
    enlaces.enlazar(conn, goal_id, app_key, ref)
    return RedirectResponse(f"/goals/{goal_id}#enlaces", status_code=303)


@router.post("/goals/{goal_id}/enlaces/{app_key}/quitar")
@comun._cierra_conexion
def goal_quitar_enlace(goal_id: int, app_key: str, person_id: int = Depends(identity.current_person_id)):
    conn, _, _ = comun._ctx(person_id)
    _require_creator(conn, goal_id, person_id)
    enlaces.quitar(conn, goal_id, app_key)
    return RedirectResponse(f"/goals/{goal_id}#enlaces", status_code=303)


@router.post("/habits/{habit_id}/check")
@comun._cierra_conexion_async
async def habit_check(habit_id: int, request: Request, person_id: int = Depends(identity.current_person_id)):
    conn, person, _ = comun._ctx(person_id)
    f = await comun._form(request)
    day = f.get("day")
    try:
        date.fromisoformat(day)
    except (TypeError, ValueError):
        raise HTTPException(404)
    row = conn.execute(
        "SELECT h.assignee_person_id, h.goal_id FROM habit h WHERE h.id = ?", (habit_id,)).fetchone()
    if row is None or goals.goal_access(conn, row["goal_id"], person_id) is None:
        raise HTTPException(404)
    # BODY-HOGAR-MIEMBRO-1 rule 2: a member checks off a habit only when it is for both (NULL) or
    # for themselves; a habit assigned to someone else cannot be checked by this viewer.
    if row["assignee_person_id"] is not None and row["assignee_person_id"] != person_id:
        raise HTTPException(404)
    today = comun._today_local(person)
    try:
        goals.check_habit(conn, habit_id, person_id, day, f.get("done") == "1", hoy=today)
    except ValueError:
        raise HTTPException(404)
    # BODY-SEMANAS-TARDIAS-1: cerrar_semanas (the daily pull) only ever re-closes the current and
    # previous week, so a check for a day in an OLDER week would otherwise sit unreflected in
    # goal_check until a future backfill happens to revisit it. Re-close that one week, now, in
    # this same request -- a POST, so it may write. A day in this week or last is left to the
    # daily pull, which already owns both (goals.weekly_check no-ops for a non-active goal).
    week_start = fechas.lunes_de(date.fromisoformat(day))
    last_monday = fechas.lunes_de(today) - timedelta(7)
    if week_start < last_monday:
        goals.weekly_check(conn, row["goal_id"], person_id, week_start.isoformat())
    back = cuenta.safe_return_to(f.get("back"))
    return RedirectResponse(back, status_code=303)
