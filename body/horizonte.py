"""Plan vs real for a horizon (BODY-PLAN-MODULO-1, taking BODY-PLAN-ESQUEMA-1's schema and
BODY-PLAN-PERSONAL-1's idea: Carlos's own plan in Body as plan vs real, "just as we are doing with
the money plan in Finanzas").

Ruling 1: pure reads over a connection -- never stores, never renders. Every later screen (goal
detail, Hoy, the assistant's tools) reads this module and recomputes nothing. `semana` and
`plan_vs_real` fetch every data source they need ONCE per call (daily_metric, sleep_session, the
strength and cardio classifiers, the horizon's own rule/target/plan rows, shifts, periods and
night blocks) and group it in Python per week, so their own statement count stays BOUNDED --
independent of how many weeks, target lines, rules or checkpoints a horizon carries.
"""
from __future__ import annotations

import json
import re
import statistics
from datetime import date, timedelta

from . import anatomia, db, deportes, entreno_racha, fechas, goals, musculo
from .turnos_costo import bloques_noche

# Garmin typeKeys this app already classifies (grepped from body/history.py's own
# KNOWN_ACTIVITY_TYPES, Garmin's vocabulary, never a person's data) that are cardio for this
# measure -- strength_training is its own measure (ruling 5, entreno_racha.TIPOS_FUERZA, never
# widened here), and 'yoga'/'other' are neither. The orchestrator's spec named a few typeKeys this
# app has never actually seen (stair_climbing, rowing, soccer); they are left out until a pull
# actually produces one, rather than invented here (see open_followups).
TIPOS_CARDIO = frozenset({
    "running", "trail_running", "treadmill_running", "track_running",
    "cycling", "indoor_cycling", "mountain_biking", "road_biking",
    "swimming", "lap_swimming", "open_water_swimming",
    "walking", "hiking", "elliptical", "cardio",
})
# BODY-CARDIO-TIPOS-1 (ORCH-CARLOS-DELEGATES-TIER-1-1): a sustained team-sport session is cardio by
# any reasonable reading (zone 2-4 heart rate) even though Garmin's own typeKey vocabulary never
# names it one -- deportes.familia's own clave, never a second copy of its tipos/nombres_other here.
FAMILIAS_CARDIO = frozenset({"basketball", "soccer"})
MIN_CARDIO_S = 20 * 60  # a session shorter than this does not count toward sesiones_cardio

# BODY-HISTORIA-ENTRENO-CALENDARIO-1 ruling 4: the three block-length presets goal_new.html offers
# next to the deadline field -- each FILLS that field (start Monday + N weeks - 1 day, fechas.
# lunes_de's own week rule), the field staying editable; no schema change, this names no table.
BLOQUE_SEMANAS_PRESET: tuple[int, ...] = (4, 8, 12)

SENTIDOS_CUENTA = ("al_menos", "como_maximo")
SENTIDOS_HORA = ("antes_de", "despues_de")

# BODY-PLAN-CHECKPOINT-REFERENCIA-1 ruling 3: a session count says nothing about a plan BEFORE it
# started (nobody was training toward it yet), so `referencia: "inicio"` is refused for these --
# they keep an absolute `valor`, same as before this slice.
_MEDIDAS_SIN_REFERENCIA = frozenset({"sesiones_fuerza", "sesiones_cardio", "minutos_intensidad"})
_REFERENCIA_DIAS_MIN, _REFERENCIA_DIAS_MAX = 7, 60

# Ruling 2: the weekly-target vocabulary. 'metodo' documents how each one's real figure is
# computed (used by this module's own docstrings and the ledger entry; _real_medida below branches
# on the medida key itself, not on this field). Any metric_def key not listed here is also valid
# (validar_medida's else branch) -- its real figure is the week's mean, sentidos SENTIDOS_CUENTA.
MEDIDAS = {
    "sueno_minutos": {"unit": "min", "metodo": "media", "sentidos": SENTIDOS_CUENTA},
    "hora_acostarse": {"unit": "hora", "metodo": "mediana", "sentidos": SENTIDOS_HORA},
    "hora_levantarse": {"unit": "hora", "metodo": "mediana", "sentidos": SENTIDOS_HORA},
    "sesiones_fuerza": {"unit": "sesiones", "metodo": "cuenta", "sentidos": SENTIDOS_CUENTA},
    "sesiones_cardio": {"unit": "sesiones", "metodo": "cuenta", "sentidos": SENTIDOS_CUENTA},
    "minutos_intensidad": {"unit": "min", "metodo": "suma", "sentidos": SENTIDOS_CUENTA},
}

_CHEQUEO_TIPOS = ("acostarse_antes", "levantarse_antes", "sueno_minimo", "sin_sesion", "sesion_antes_de")
_CHEQUEO_CLASES = ("fuerza", "cardio", "cualquiera")
_HHMM_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
_VENTANAS = ("semana", "desde_inicio")
_CONTEXTOS_REGLA = ("siempre", "turno", "tras_noche", "periodo", "descanso")


def _parse(d: str) -> date:
    return date.fromisoformat(d)


def _parse_hhmm(hora) -> tuple[int, int]:
    m = _HHMM_RE.match(hora or "")
    if not m:
        raise ValueError(f"hora: not HH:MM: {hora!r}")
    return int(m.group(1)), int(m.group(2))


def _parse_hora_local(iso_dt: str) -> tuple[int, int]:
    """The (hour, minute) of an ISO local datetime string, ignoring its date part."""
    parte = iso_dt.split("T")[-1] if "T" in iso_dt else iso_dt.split(" ")[-1]
    hh, mm = parte.split(":")[:2]
    return int(hh), int(mm)


def _minutos_despues_mediodia(hh: int, mm: int) -> int:
    """The schema's own clock-time convention (body/db.py's horizonte_meta_semanal.valor comment):
    minutes after 12:00 noon, wrapping across midnight -- 23:30 = 690, 00:45 = 765."""
    return ((hh - 12) % 24) * 60 + mm


def _cumple_valor(real: float, sentido: str, valor: float) -> bool:
    if sentido == "al_menos":
        return real >= valor
    if sentido == "como_maximo":
        return real <= valor
    if sentido == "antes_de":
        return real <= valor
    if sentido == "despues_de":
        return real >= valor
    raise ValueError(f"sentido: unknown {sentido!r}")


def validar_medida(conn, medida: str, sentido: str) -> None:
    """The one validator for a weekly target's (medida, sentido) pair (ruling 2). Raises
    ValueError naming the invalid field first; the proposal slice calls this before writing a
    horizonte_meta_semanal row -- db.crear_meta_semanal/corregir_meta_semanal check only
    non-empty."""
    if medida in MEDIDAS:
        permitidos = MEDIDAS[medida]["sentidos"]
    else:
        if conn.execute("SELECT 1 FROM metric_def WHERE key = ?", (medida,)).fetchone() is None:
            raise ValueError(f"medida: unknown {medida!r}")
        permitidos = SENTIDOS_CUENTA
    if sentido not in permitidos:
        raise ValueError(f"sentido: {sentido!r} not allowed for medida {medida!r} (allowed: {permitidos!r})")


def validar_region_musculo(region: str) -> None:
    """BODY-ENTRENO-BLOQUE-MUSCULO-1 ruling 1: the ONE validator for a horizonte_meta_musculo
    `region` -- a MUSCLE key of anatomia.REGIONES, read directly here, never a copied list, so a
    new region added to anatomia.py is valid here for free. Raises ValueError naming the field
    first, the same convention validar_medida above follows; the proposal tool
    (body/agente/herramientas.py's `_proponer_meta_musculo`) calls this before writing a
    proposal, refusing an organ (corazon, cerebro) the same way it refuses an unknown key."""
    claves = {r["clave"] for r in anatomia.REGIONES if r["tipo"] == "musculo"}
    if region not in claves:
        raise ValueError(f"region: unknown {region!r}")


def validar_bloque_tipo_clave(conn, tipo: str) -> None:
    """BODY-ENTRENO-BLOQUE-TIPO-1 ruling 5: `tipo` must be an ACTIVE row of bloque_tipo, read
    directly from the table so a type added later (or deactivated) is valid (or refused) for
    free, never a copied enum. Raises ValueError naming the field first, the same convention
    validar_region_musculo already follows."""
    row = conn.execute("SELECT activo FROM bloque_tipo WHERE clave = ?", (tipo,)).fetchone()
    if row is None:
        raise ValueError(f"tipo: unknown {tipo!r}")
    if not row["activo"]:
        raise ValueError(f"tipo: inactive {tipo!r}")


def validar_bloque_tipo(conn, goal, tipo: str) -> None:
    """BODY-ENTRENO-BLOQUE-TIPO-1 ruling 3/5: `goal` (a `goal` row carrying `kind` and
    `horizonte_goal_id`) must be horizon-SHAPED -- a milestone that is not itself a child goal of
    another horizon -- before it may carry a bloque_tipo at all; then `tipo` through
    validar_bloque_tipo_clave above. Raises ValueError naming the field first."""
    if goal["kind"] != "milestone" or goal["horizonte_goal_id"] is not None:
        raise ValueError("goal_id: not a horizon goal")
    validar_bloque_tipo_clave(conn, tipo)


def validar_chequeo(chequeo) -> None:
    """None is valid -- solo_texto (ruling 6). Raises ValueError naming the invalid field first;
    the proposal slice calls this before writing a horizonte_regla row -- db.crear_regla_horizonte
    checks only well-formed JSON."""
    if chequeo is None:
        return
    if not isinstance(chequeo, dict) or "tipo" not in chequeo:
        raise ValueError("chequeo: must be null or a dict with a 'tipo'")
    tipo = chequeo["tipo"]
    if tipo not in _CHEQUEO_TIPOS:
        raise ValueError(f"chequeo.tipo: unknown {tipo!r}")
    if tipo in ("acostarse_antes", "levantarse_antes", "sesion_antes_de"):
        _parse_hhmm(chequeo.get("hora"))
    if tipo == "sueno_minimo":
        minutos = chequeo.get("minutos")
        if not isinstance(minutos, (int, float)) or isinstance(minutos, bool) or minutos <= 0:
            raise ValueError("chequeo.minutos: must be a positive number")
    if tipo in ("sin_sesion", "sesion_antes_de"):
        if chequeo.get("clase") not in _CHEQUEO_CLASES:
            raise ValueError(f"chequeo.clase: unknown {chequeo.get('clase')!r}")


def validar_criterios(conn, criterios) -> None:
    """The validator for a checkpoint's `criterios` list (ruling 7; BODY-PLAN-CHECKPOINT-
    REFERENCIA-1 ruling 1 widens it). Raises ValueError naming the invalid field first; the
    proposal slice calls this before writing a horizonte_checkpoint row -- db.crear_checkpoint_
    horizonte checks only "a non-empty list". A criterion carries EITHER an absolute `valor` (as
    before this slice) OR `referencia: "inicio"` -- never both, never neither -- so a plan re-check
    can compare with the person's OWN starting figure instead of a guessed absolute number."""
    if not isinstance(criterios, list) or not criterios:
        raise ValueError("criterios: must be a non-empty list")
    for c in criterios:
        if not isinstance(c, dict):
            raise ValueError("criterios: each item must be a dict")
        medida = c.get("medida")
        validar_medida(conn, medida, c.get("sentido"))
        if c.get("ventana") not in _VENTANAS:
            raise ValueError(f"criterios: ventana must be one of {_VENTANAS!r}")
        valor, referencia = c.get("valor"), c.get("referencia")
        if valor is not None and referencia is not None:
            raise ValueError("criterios: valor and referencia are mutually exclusive")
        if valor is None and referencia is None:
            raise ValueError("criterios: must carry either valor or referencia")
        if referencia is not None:
            if referencia != "inicio":
                raise ValueError(f"criterios: referencia must be 'inicio', got {referencia!r}")
            if medida in _MEDIDAS_SIN_REFERENCIA:
                raise ValueError(f"criterios: referencia not allowed for medida {medida!r}")
            cambio = c.get("cambio", 0)
            if not isinstance(cambio, (int, float)) or isinstance(cambio, bool) or cambio < 0:
                raise ValueError("criterios: cambio must be a number >= 0")
            referencia_dias = c.get("referencia_dias", 14)
            if (not isinstance(referencia_dias, int) or isinstance(referencia_dias, bool)
                    or not (_REFERENCIA_DIAS_MIN <= referencia_dias <= _REFERENCIA_DIAS_MAX)):
                raise ValueError(f"criterios: referencia_dias must be an integer between "
                                 f"{_REFERENCIA_DIAS_MIN} and {_REFERENCIA_DIAS_MAX}")
        elif not isinstance(valor, (int, float)) or isinstance(valor, bool):
            raise ValueError("criterios: valor must be a number")


def historial_meta(conn, meta_id: int) -> list[dict]:
    """Walks `reemplaza_id` back from `meta_id` to the first version -- the audit trail for one
    weekly target line (ruling 3), oldest first. One statement per version in the chain (bounded
    by how many times THIS line was corrected, not by the horizon's week or line count)."""
    cadena = []
    current_id = meta_id
    while current_id is not None:
        row = conn.execute(
            "SELECT id, horizonte_goal_id, person_id, week_start, medida, sentido, valor, nota, "
            "vigente, reemplaza_id, origen, creado_en FROM horizonte_meta_semanal WHERE id = ?",
            (current_id,),
        ).fetchone()
        if row is None:
            break
        cadena.append(dict(row))
        current_id = row["reemplaza_id"]
    cadena.reverse()
    return cadena


def _dias_semana(monday: date) -> list[str]:
    return [(monday + timedelta(i)).isoformat() for i in range(7)]


def _sesiones_sueno(conn, person_id: int, desde: date, hasta: date) -> dict[str, dict]:
    """sleep_session rows touching [desde, hasta], re-keyed from Garmin's own storage convention
    (the wake day) to the calendar day each night STARTED on -- ruling 6's own choice ("the night
    that ends on the next morning belongs to the day it started"), applied once here so ruling 2's
    weekly figure and ruling 6's day-by-day chequeo never disagree about which day a night
    belongs to. Reads one day wider than needed (hasta + 1) since a night starting on `hasta`
    files under the next wake day."""
    filas = conn.execute(
        "SELECT day, start_local, end_local FROM sleep_session WHERE person_id = ? AND day BETWEEN ? AND ?",
        (person_id, desde.isoformat(), (hasta + timedelta(1)).isoformat()),
    ).fetchall()
    out: dict[str, dict] = {}
    for r in filas:
        dia = r["start_local"].split("T")[0] if r["start_local"] else r["day"]
        if desde.isoformat() <= dia <= hasta.isoformat():
            out[dia] = {"start_local": r["start_local"], "end_local": r["end_local"]}
    return out


def _es_cardio(row, pareja) -> bool:
    def cumple(r):
        if r is None or (r["duration_s"] or 0) < MIN_CARDIO_S:
            return False
        if r["type"] in TIPOS_CARDIO:
            return True
        # BODY-CARDIO-TIPOS-1 ruling 2: a team-sport session (deportes.familia, by typeKey or its
        # folded 'other' name) counts the same as any TIPOS_CARDIO session, past the same floor.
        return deportes.familia(r["type"], r["name"]) in FAMILIAS_CARDIO
    return cumple(row) or cumple(pareja)


def _sesiones_cardio(conn, person_id: int, desde: date | None = None, hasta: date | None = None) -> list[dict]:
    """Ruling 2's own cardio measure: an `activity` row (or its linked manual pair -- counted
    once, the same dedup entreno_racha.sesiones_fuerza applies to strength) whose type is in
    TIPOS_CARDIO, OR whose deportes.familia is in FAMILIAS_CARDIO (BODY-CARDIO-TIPOS-1), and whose
    duration_s >= MIN_CARDIO_S. `name` rides along in this SAME SELECT -- `deportes.familia` needs
    it for the 'other' case, and a per-row query would break ruling 1's bounded statement count.
    One SQL statement over this person's whole activity history, regardless of the range -- same
    reasoning as entreno_racha.sesiones_fuerza (ruling 1): callers slice by date in Python."""
    filas = conn.execute(
        "SELECT source, source_id, day, type, name, duration_s, start_local, vinculo_manual FROM activity "
        "WHERE person_id = ? AND estado_sesion = 'completa'", (person_id,),
    ).fetchall()
    por_clave = {(r["source"], r["source_id"]): r for r in filas}
    vinculadas = {r["vinculo_manual"] for r in filas if r["vinculo_manual"]}
    sesiones = []
    for r in filas:
        if r["source"] == "manual" and r["source_id"] in vinculadas:
            continue
        pareja = por_clave.get(("manual", r["vinculo_manual"])) if r["vinculo_manual"] else None
        if not _es_cardio(r, pareja):
            continue
        start = r["start_local"] or (pareja["start_local"] if pareja else None)
        sesiones.append({"day": _parse(r["day"]), "start_local": start})
    if desde is not None:
        sesiones = [s for s in sesiones if s["day"] >= desde]
    if hasta is not None:
        sesiones = [s for s in sesiones if s["day"] <= hasta]
    return sesiones


def _planes_hechos_fuerza(conn, person_id: int, desde: date, hasta: date) -> list[date]:
    """BODY-PLAN-SESION-HECHA-1 rulings 1/2: every day in [desde, hasta] carrying a `plan` row of
    this person with status 'done' AND exercises (`ejercicios_json`) -- the plan's own word about a
    strength session, counted only when there is something to say what was done. One statement,
    bounded like every other `_recopilar_datos` read; never scoped to one horizon's `goal_id`, the
    same way a measured session isn't -- a done session is a fact about the person's day,
    regardless of which plan (or none) it was written under."""
    return [_parse(r["day"]) for r in conn.execute(
        "SELECT day FROM plan WHERE person_id = ? AND status = 'done' AND ejercicios_json IS NOT NULL "
        "AND day BETWEEN ? AND ?", (person_id, desde.isoformat(), hasta.isoformat())
    )]


def _recopilar_datos(conn, person_id: int, desde: date, hasta: date) -> dict:
    """Every raw data source a medida's real figure can come from, fetched ONCE for [desde,
    hasta] -- ruling 1's bounded statement count: one combined daily_metric read (every key, not
    one query per medida) plus one sleep_session read, one strength-classifier call, one
    cardio-classifier call and one done-plan-day read (BODY-PLAN-SESION-HECHA-1), independent of
    how many weekly lines or checkpoints use them. `fuerza_con_plan` is `fuerza` unioned with those
    done-plan days (entreno_racha.con_plan_hecho) -- the only one of these `_real_medida` reads for
    `sesiones_fuerza`; `fuerza` itself stays the watch-only list every other reader (the week's
    rules) already uses."""
    metricas: dict[str, dict] = {}
    for r in conn.execute(
        "SELECT day, metric_key, value FROM daily_metric_efectiva WHERE person_id = ? AND day BETWEEN ? AND ?",
        (person_id, desde.isoformat(), hasta.isoformat())
    ):
        metricas.setdefault(r["day"], {})[r["metric_key"]] = r["value"]
    fuerza = entreno_racha.sesiones_fuerza(conn, person_id, desde, hasta)
    return {
        "metricas": metricas,
        "sueno": _sesiones_sueno(conn, person_id, desde, hasta),
        "fuerza": fuerza,
        "fuerza_con_plan": entreno_racha.con_plan_hecho(
            fuerza, _planes_hechos_fuerza(conn, person_id, desde, hasta)),
        "cardio": _sesiones_cardio(conn, person_id, desde, hasta),
    }


def _real_medida(datos: dict, medida: str, dias: list[str]) -> dict:
    """The real figure for `medida` over exactly `dias` -- ruling 2's own method per medida, pure
    Python over `datos` (ruling 9: a day with no reading is left out, never zeroed; 'real' is None
    -- an honest gap -- only when NOT ONE day in `dias` has a reading)."""
    if medida == "sueno_minutos":
        vals = [v for v in (datos["metricas"].get(d, {}).get("sleep_minutes") for d in dias) if v is not None]
        return {"real": statistics.fmean(vals) if vals else None, "dias_con_dato": len(vals), "tipo": "media"}
    if medida in ("hora_acostarse", "hora_levantarse"):
        campo = "start_local" if medida == "hora_acostarse" else "end_local"
        valores = []
        for d in dias:
            s = datos["sueno"].get(d)
            if s and s[campo]:
                valores.append(_minutos_despues_mediodia(*_parse_hora_local(s[campo])))
        if not valores:
            return {"real": None, "dias_con_dato": 0, "valores": [], "tipo": "mediana"}
        return {"real": statistics.median(valores), "dias_con_dato": len(valores), "valores": valores,
                "tipo": "mediana"}
    if medida == "sesiones_fuerza":
        # BODY-PLAN-SESION-HECHA-1 ruling 1/2: `fuerza_con_plan`, never the measured-only `fuerza`
        # -- a done plan row with exercises counts once on a day with no measured session; a
        # cardio measure has no such fallback, it stays measured only (no plan row ever says
        # cardio was done, so none reaches `fuerza_con_plan` or this branch).
        n = sum(1 for s in datos["fuerza_con_plan"] if s["day"].isoformat() in dias)
        return {"real": n, "dias_con_dato": len(dias), "tipo": "cuenta"}
    if medida == "sesiones_cardio":
        n = sum(1 for s in datos["cardio"] if s["day"].isoformat() in dias)
        return {"real": n, "dias_con_dato": len(dias), "tipo": "cuenta", "zona_medida": False}
    if medida == "minutos_intensidad":
        vals = [v for v in (datos["metricas"].get(d, {}).get("intensity_minutes") for d in dias) if v is not None]
        return {"real": sum(vals) if vals else None, "dias_con_dato": len(vals), "tipo": "suma"}
    # Any other metric_def key (validar_medida's else branch): the window's mean.
    vals = [v for v in (datos["metricas"].get(d, {}).get(medida) for d in dias) if v is not None]
    return {"real": statistics.fmean(vals) if vals else None, "dias_con_dato": len(vals), "tipo": "media"}


def _estado_cuenta(real: float, sentido: str, valor: float, dias_restantes: int, semana_terminada: bool) -> str:
    """Ruling 4: a count/sum line's estado. al_menos reuses goals.estado_cuota, THE reachability
    rule; como_maximo has no reachability question -- it is already broken once `real` passes
    `valor`, regardless of days left."""
    if sentido == "al_menos":
        if semana_terminada:
            return "cumple" if real >= valor else "no_cumple"
        mapa = {"cumplida": "cumple", "en_curso": "en_curso", "no_alcanzable": "no_cumple"}
        return mapa[goals.estado_cuota(real, valor, dias_restantes)]
    if real > valor:
        return "no_cumple"
    return "cumple" if semana_terminada else "en_curso"


def _linea(datos: dict, medida: str, sentido: str, valor: float, dias: list[str], *,
           dias_restantes: int, semana_terminada: bool) -> dict:
    """One weekly-target line's plan-vs-real (ruling 3/4/9): sin_dato when nothing was measured;
    for a mean/median medida, en_curso while the week is open (no reachability guess on an
    average, ruling 4); for a count/sum medida, en_curso/no_cumple/cumple via `_estado_cuenta`."""
    r = _real_medida(datos, medida, dias)
    out = {"medida": medida, "sentido": sentido, "valor": valor, "real": r["real"],
           "dias_con_dato": r["dias_con_dato"]}
    if "zona_medida" in r:
        out["zona_medida"] = r["zona_medida"]
    if r["tipo"] in ("media", "mediana"):
        if r["real"] is None:
            out["estado"] = "sin_dato"
        elif not semana_terminada:
            out["estado"] = "en_curso"
        else:
            out["estado"] = "cumple" if _cumple_valor(r["real"], sentido, valor) else "no_cumple"
        if r["tipo"] == "mediana":
            valores = r.get("valores", [])
            out["noches_con_dato"] = len(valores)
            out["noches_cumplen"] = sum(1 for v in valores if _cumple_valor(v, sentido, valor))
    else:
        out["estado"] = "sin_dato" if r["real"] is None else _estado_cuenta(
            r["real"], sentido, valor, dias_restantes, semana_terminada)
    return out


def _recopilar_reglas(conn, horizonte_goal_id: int, person_id: int, desde: date, hasta: date) -> dict:
    """Every rule-context input for [desde, hasta], fetched ONCE (ruling 1/6): the horizon's own
    active rules, the range's confirmed shifts, its marked periods, every phase of this horizon
    (BODY-PLAN-FASES-2 ruling 2: ONE read, never scoped to [desde, hasta] -- a plan carries only a
    handful of phases, so reading every one of them costs less than a second query bounding them),
    and -- for every distinct 'tras_noche' day count a rule names -- ONE `bloques_noche` call over
    the range padded by the largest N, never a `contexto_dia` call per day."""
    reglas = conn.execute(
        "SELECT id, contexto, contexto_valor, texto, chequeo, orden, fase_id FROM horizonte_regla "
        "WHERE horizonte_goal_id = ? AND activa = 1 ORDER BY orden, id",
        (horizonte_goal_id,),
    ).fetchall()
    shifts = {r["day"]: r["kind"] for r in conn.execute(
        "SELECT day, kind FROM shift WHERE person_id = ? AND day BETWEEN ? AND ?",
        (person_id, desde.isoformat(), hasta.isoformat()))}
    periodos = conn.execute(
        "SELECT kind, start_day, end_day FROM period WHERE person_id = ? AND start_day <= ? "
        "AND (end_day IS NULL OR end_day >= ?)",
        (person_id, hasta.isoformat(), desde.isoformat())
    ).fetchall()
    fases_por_id = {r["id"]: (r["start_day"], r["end_day"]) for r in conn.execute(
        "SELECT id, start_day, end_day FROM horizonte_fase WHERE horizonte_goal_id = ?", (horizonte_goal_id,))}

    max_n = max((int(r["contexto_valor"]) for r in reglas if r["contexto"] == "tras_noche"), default=0)
    bloques = bloques_noche(conn, person_id, (desde - timedelta(max_n)).isoformat(), hasta.isoformat()) \
        if max_n else []
    tras_noche_dias: dict[int, set[str]] = {}
    for r in reglas:
        if r["contexto"] == "tras_noche":
            n = int(r["contexto_valor"])
            dias: set[str] = set()
            for b in bloques:
                fin = _parse(b.fin)
                for i in range(1, n + 1):
                    dias.add((fin + timedelta(i)).isoformat())
            tras_noche_dias[r["id"]] = dias

    return {"reglas": reglas, "shifts": shifts, "periodos": periodos, "tras_noche_dias": tras_noche_dias,
            "fases_por_id": fases_por_id}


def _dia_en_fase(fase_id: int | None, dia_iso: str, fases_por_id: dict) -> bool:
    """BODY-PLAN-FASES-2 ruling 2: a rule with no fase_id applies in every phase (and when the plan
    has none) -- 'no phase' is never a fourth CHECK value here either, just the absence of one."""
    if fase_id is None:
        return True
    rango = fases_por_id.get(fase_id)
    return rango is not None and rango[0] <= dia_iso <= rango[1]


def _regla_aplica(regla, dia_iso: str, info: dict) -> bool | None:
    """Ruling 6: whether `dia_iso` is one of this rule's days. None only for 'descanso' with no
    confirmed shift row at all that day -- UNKNOWN, never assumed rest. BODY-PLAN-FASES-2 ruling 2:
    a phase-scoped rule (`regla["fase_id"]` set) applies only on days inside that phase AND when
    its own contexto matches -- outside the phase it never applies (False), regardless of contexto,
    so "after a night shift, during re-entry" is the AND of both, one rule."""
    if not _dia_en_fase(regla["fase_id"], dia_iso, info["fases_por_id"]):
        return False
    contexto = regla["contexto"]
    if contexto == "siempre":
        return True
    if contexto == "turno":
        return info["shifts"].get(dia_iso) == regla["contexto_valor"]
    if contexto == "descanso":
        kind = info["shifts"].get(dia_iso)
        return None if kind is None else kind == "off"
    if contexto == "tras_noche":
        return dia_iso in info["tras_noche_dias"].get(regla["id"], set())
    if contexto == "periodo":
        return any(p["kind"] == regla["contexto_valor"] and p["start_day"] <= dia_iso
                   and (p["end_day"] is None or p["end_day"] >= dia_iso) for p in info["periodos"])
    raise ValueError(f"contexto: unknown {contexto!r}")


def _chequeo_cumple(chequeo: dict, dia_iso: str, datos: dict) -> bool | None:
    """Ruling 6: whether this rule's chequeo is met on `dia_iso`. None = sin_dato -- a day this
    rule applies to, but with no reading to judge it by."""
    tipo = chequeo["tipo"]
    if tipo in ("acostarse_antes", "levantarse_antes"):
        campo = "start_local" if tipo == "acostarse_antes" else "end_local"
        s = datos["sueno"].get(dia_iso)
        if not s or not s[campo]:
            return None
        real = _minutos_despues_mediodia(*_parse_hora_local(s[campo]))
        objetivo = _minutos_despues_mediodia(*_parse_hhmm(chequeo["hora"]))
        return real <= objetivo
    if tipo == "sueno_minimo":
        v = datos["metricas"].get(dia_iso, {}).get("sleep_minutes")
        return None if v is None else v >= chequeo["minutos"]
    if tipo == "sin_sesion":
        clase = chequeo["clase"]
        tiene_fuerza = any(s["day"].isoformat() == dia_iso for s in datos["fuerza"])
        tiene_cardio = any(s["day"].isoformat() == dia_iso for s in datos["cardio"])
        if clase == "fuerza":
            return not tiene_fuerza
        if clase == "cardio":
            return not tiene_cardio
        return not (tiene_fuerza or tiene_cardio)
    if tipo == "sesion_antes_de":
        clase = chequeo["clase"]
        candidatos = []
        if clase in ("fuerza", "cualquiera"):
            candidatos += [s for s in datos["fuerza"] if s["day"].isoformat() == dia_iso]
        if clase in ("cardio", "cualquiera"):
            candidatos += [s for s in datos["cardio"] if s["day"].isoformat() == dia_iso]
        if not candidatos:
            return False  # no such session at all that day: the rule is not met, not unknown
        inicios = [s["start_local"] for s in candidatos if s["start_local"]]
        if not inicios:
            return None  # a session happened but its start time was never recorded
        objetivo = _minutos_despues_mediodia(*_parse_hhmm(chequeo["hora"]))
        return min(_minutos_despues_mediodia(*_parse_hora_local(s)) for s in inicios) <= objetivo
    raise ValueError(f"chequeo.tipo: unknown {tipo!r}")


def _evaluar_regla(regla, dias: list[str], info: dict, datos: dict) -> dict:
    chequeo = json.loads(regla["chequeo"]) if regla["chequeo"] else None
    aplica = cumple = no_cumple = sin_dato = 0
    detalle: list[dict] = []
    for d in dias:
        ap = _regla_aplica(regla, d, info)
        if ap is False:
            continue
        aplica += 1
        if ap is None:
            sin_dato += 1
            detalle.append({"day": d, "cumple": None})
            continue
        if chequeo is None:
            detalle.append({"day": d, "cumple": None})
            continue
        c = _chequeo_cumple(chequeo, d, datos)
        if c is None:
            sin_dato += 1
        elif c:
            cumple += 1
        else:
            no_cumple += 1
        detalle.append({"day": d, "cumple": c})
    return {"regla_id": regla["id"], "contexto": regla["contexto"], "contexto_valor": regla["contexto_valor"],
            "texto": regla["texto"], "solo_texto": chequeo is None, "dias_aplica": aplica,
            "dias_cumple": cumple, "dias_no_cumple": no_cumple, "dias_sin_dato": sin_dato, "dias": detalle,
            "fase_id": regla["fase_id"]}


def _semana_desde_datos(horizonte_goal_id: int, monday: date, datos: dict, reglas_info: dict,
                         metas_por_semana: dict, semanas_titulo: dict, planes_por_dia: dict,
                         hoy: date) -> dict:
    sunday = monday + timedelta(6)
    dias = _dias_semana(monday)
    semana_terminada = hoy > sunday
    dias_restantes = 0 if semana_terminada else max(0, (sunday - hoy).days + 1)

    titulo_row = semanas_titulo.get(monday.isoformat())
    lineas = []
    for m in metas_por_semana.get(monday.isoformat(), []):
        linea = _linea(datos, m["medida"], m["sentido"], m["valor"], dias,
                        dias_restantes=dias_restantes, semana_terminada=semana_terminada)
        linea["meta_id"] = m["id"]
        linea["nota"] = m["nota"]
        lineas.append(linea)

    sesiones_planeadas = []
    hechas = 0
    for d in dias:
        for p in planes_por_dia.get(d, []):
            sesiones_planeadas.append(p)
            if p["status"] == "done":
                hechas += 1

    reglas = [_evaluar_regla(r, dias, reglas_info, datos) for r in reglas_info["reglas"]]

    return {
        "horizonte_goal_id": horizonte_goal_id, "week_start": monday.isoformat(),
        "titulo": titulo_row["titulo"] if titulo_row else None,
        "nota": titulo_row["nota"] if titulo_row else None,
        "lineas": lineas,
        "sesiones_planeadas": sesiones_planeadas, "sesiones_hechas": hechas,
        "sesiones_total": len(sesiones_planeadas),
        "reglas": reglas,
    }


def plan_vs_real(conn, horizonte_goal_id: int, person_id: int, desde: str, hasta: str,
                  hoy: date | None = None) -> list[dict]:
    """Ruling 3: `semana`'s own body, for every Monday-starting week whose range touches [desde,
    hasta], in ONE bounded set of statements regardless of how many weeks that is (ruling 1) --
    every data source is read once over the whole padded range and grouped per week in Python."""
    hoy = hoy or date.today()
    desde_m = fechas.lunes_de(_parse(desde))
    hasta_m = fechas.lunes_de(_parse(hasta))
    rango_desde, rango_hasta = desde_m, hasta_m + timedelta(6)

    datos = _recopilar_datos(conn, person_id, rango_desde, rango_hasta)
    reglas_info = _recopilar_reglas(conn, horizonte_goal_id, person_id, rango_desde, rango_hasta)

    semanas_titulo = {r["week_start"]: r for r in conn.execute(
        "SELECT week_start, titulo, nota FROM horizonte_semana WHERE horizonte_goal_id = ? "
        "AND week_start BETWEEN ? AND ?",
        (horizonte_goal_id, rango_desde.isoformat(), rango_hasta.isoformat()))}

    metas_por_semana: dict[str, list] = {}
    for r in conn.execute(
        "SELECT id, week_start, medida, sentido, valor, nota FROM horizonte_meta_semanal "
        "WHERE horizonte_goal_id = ? AND week_start BETWEEN ? AND ? AND vigente = 1",
        (horizonte_goal_id, rango_desde.isoformat(), rango_hasta.isoformat())
    ):
        metas_por_semana.setdefault(r["week_start"], []).append(dict(r))

    planes_por_dia: dict[str, list] = {}
    for r in conn.execute(
        "SELECT id, day, time, title, status FROM plan WHERE goal_id = ? AND person_id = ? "
        "AND day BETWEEN ? AND ?",
        (horizonte_goal_id, person_id, rango_desde.isoformat(), rango_hasta.isoformat())
    ):
        planes_por_dia.setdefault(r["day"], []).append(dict(r))

    out = []
    m = desde_m
    while m <= hasta_m:
        out.append(_semana_desde_datos(horizonte_goal_id, m, datos, reglas_info, metas_por_semana,
                                        semanas_titulo, planes_por_dia, hoy))
        m += timedelta(7)
    return out


def semana(conn, horizonte_goal_id: int, person_id: int, week_start: str, hoy: date | None = None) -> dict:
    """Ruling 3: one week's plan vs real. `week_start` must be a Monday (db.crear_semana_horizonte's
    own rule)."""
    monday = _parse(week_start)
    if monday != fechas.lunes_de(monday):
        raise ValueError(f"week_start: {week_start!r} is not a Monday")
    return plan_vs_real(conn, horizonte_goal_id, person_id, week_start, week_start, hoy=hoy)[0]


def series_por_musculo_semana(conn, horizonte_goal_id: int, person_id: int, week_start: str,
                               day: str) -> list[dict]:
    """BODY-ENTRENO-BLOQUE-MUSCULO-1 ruling 3: for every region this horizon has an applicable
    weekly target for in `week_start`'s own week (db.metas_musculo_vigentes_de_goal), the
    effective sets counted Monday..`day` -- musculo's own counting, through
    musculo.series_por_dia, never re-implemented here -- against that target, and the resulting
    estado, using musculo's own two ratios (MODELO's ratio_meta_corto/ratio_meta_pasado, the SAME
    thresholds musculo.compute itself judges a region's plan-vs-real by). Pure and parametrised by
    week and day -- never "today" specially, so a past week or a future day-slider calls this
    exactly the same way. `week_start` must be a Monday (fechas.lunes_de's own rule, like `semana`
    above)."""
    monday = _parse(week_start)
    if monday != fechas.lunes_de(monday):
        raise ValueError(f"week_start: {week_start!r} is not a Monday")
    metas = db.metas_musculo_vigentes_de_goal(conn, horizonte_goal_id, day)
    if not metas:
        return []
    dia = _parse(day)
    dias_counts = musculo.series_por_dia(conn, person_id, monday, dia)
    dias_contar = [d for d in _dias_semana(monday) if d <= day]
    orden = {r["clave"]: i for i, r in enumerate(anatomia.REGIONES)}
    out = []
    for region in sorted(metas, key=lambda r: orden.get(r, len(orden))):
        # BODY-ENTRENO-BLOQUE-TIPO-1 ruling 4: metas[region]["series_semana"] is already the
        # type's own week/phase factor applied (db.metas_musculo_vigentes_de_goal) -- a block
        # with no type carries factor=1.0, so this is exactly MUSCULO-1's own number either way.
        meta = metas[region]["series_semana"]
        hechas = sum(dias_counts.get(d, {}).get(region, 0) for d in dias_contar)
        if hechas < musculo.MODELO["ratio_meta_corto"] * meta:
            estado = "corto"
        elif hechas > musculo.MODELO["ratio_meta_pasado"] * meta:
            estado = "pasado"
        else:
            estado = "en_meta"
        out.append({"region": region, "hechas": hechas, "meta": meta, "estado": estado})
    return out


def info_bloque(conn, horizonte_goal_id: int, day: str) -> dict | None:
    """BODY-ENTRENO-BLOQUE-TIPO-1 ruling 6: the plan screen's own subtitle/strip/deload-chip
    data for a typed horizon -- None when the goal carries no bloque_tipo at all (the screen then
    renders exactly as before this slice). `nombre_i18n` is the i18n KEY (never a translated
    string: this module never touches `t`, the screen layer does). `semanas` is one entry per
    week of the whole block (1..semana_total), each carrying the SAME `factor_bloque_tipo` call
    the muscle reader uses, so the strip's own deload weeks always agree with the card's. Pure
    and parametrised by `day` -- never "today" specially."""
    goal = conn.execute("SELECT start_day, deadline, bloque_tipo FROM goal WHERE id = ?",
                         (horizonte_goal_id,)).fetchone()
    if goal is None or goal["bloque_tipo"] is None:
        return None
    tipo = conn.execute("SELECT nombre_i18n, progresion_json FROM bloque_tipo WHERE clave = ?",
                         (goal["bloque_tipo"],)).fetchone()
    progresion = json.loads(tipo["progresion_json"])
    inicio_monday = fechas.lunes_de(_parse(goal["start_day"]))
    deadline_monday = fechas.lunes_de(_parse(goal["deadline"]))
    semana_total = (deadline_monday - inicio_monday).days // 7 + 1
    semana_n = db.semana_n_bloque(goal["start_day"], day)

    fase = conn.execute(
        "SELECT orden FROM horizonte_fase WHERE horizonte_goal_id = ? AND start_day <= ? AND end_day >= ?",
        (horizonte_goal_id, day, day)).fetchone()
    factor, es_descarga = db.factor_bloque_tipo(progresion, semana_n, fase["orden"] if fase else None)

    semanas = []
    for n in range(1, semana_total + 1):
        # BODY-ENTRENO-BLOQUE-TIPO-1 ruling 6: the strip never deloads by phase (a 'fases' type
        # has no descarga_cada), so fase_orden is irrelevant to es_descarga here -- passed as
        # None, same as this function's own call above would with no phase covering the week.
        _, semana_es_descarga = db.factor_bloque_tipo(progresion, n, None)
        semanas.append({
            "n": n,
            "estado": "hecha" if n < semana_n else ("actual" if n == semana_n else "futura"),
            "es_descarga": semana_es_descarga,
        })

    return {"nombre_i18n": tipo["nombre_i18n"], "semana_n": semana_n, "semana_total": semana_total,
            "factor": factor, "es_descarga": es_descarga, "semanas": semanas}


def _dias_base(inicio: date, referencia_dias: int) -> list[str]:
    """BODY-PLAN-CHECKPOINT-REFERENCIA-1 ruling 2: the `referencia_dias` days BEFORE the plan's
    own start_day, start_day itself excluded -- the window a reference criterion's `base` is read
    over."""
    return [(inicio - timedelta(d)).isoformat() for d in range(referencia_dias, 0, -1)]


def _base_objetivo(datos: dict, c: dict, inicio: date) -> tuple[float | None, float | None]:
    """Ruling 2: `base` is the medida's own real figure over the days before the plan started
    (None -- an honest gap, ruling 2's "No base" -- when not one of them has a reading); `objetivo`
    is base +/- cambio (ruling 2's own arithmetic, the same `sentido` the criterion already
    carries), None whenever base is."""
    base = _real_medida(datos, c["medida"], _dias_base(inicio, c.get("referencia_dias", 14)))["real"]
    if base is None:
        return None, None
    cambio = c.get("cambio", 0)
    if c["sentido"] in ("al_menos", "despues_de"):
        return base, base + cambio
    return base, base - cambio


def checkpoints(conn, horizonte_goal_id: int, person_id: int, hoy: date | None = None) -> list[dict]:
    """Ruling 7: every checkpoint for this horizon, each criterion evaluated against its own
    ventana ('semana' = the week containing the checkpoint day; 'desde_inicio' = the horizon's own
    start_day up to the checkpoint day). Nothing is stored -- a snapshot, if ever, is a later
    slice. One combined data fetch over the whole span every checkpoint/criterion needs, so the
    statement count stays bounded regardless of how many checkpoints or criteria there are.

    BODY-PLAN-CHECKPOINT-REFERENCIA-1 ruling 2: a `referencia: "inicio"` criterion's `base` is read
    over the days right before `inicio` -- widening the SAME combined fetch (never a per-criterion
    query) by the largest `referencia_dias` any criterion here names. Every criterion's returned
    dict now always carries `referencia`/`cambio`/`base`/`objetivo` (None when absent), and `valor`
    stays None for a reference criterion -- every caller handles that."""
    hoy = hoy or date.today()
    goal = conn.execute("SELECT start_day FROM goal WHERE id = ?", (horizonte_goal_id,)).fetchone()
    inicio = _parse(goal["start_day"]) if goal else hoy

    filas = conn.execute(
        "SELECT id, day, titulo, criterios, nota FROM horizonte_checkpoint "
        "WHERE horizonte_goal_id = ? ORDER BY day, id", (horizonte_goal_id,)
    ).fetchall()
    if not filas:
        return []

    criterios_por_fila = [json.loads(f["criterios"]) for f in filas]
    max_referencia_dias = max(
        (c.get("referencia_dias", 14) for crits in criterios_por_fila for c in crits
         if c.get("referencia") == "inicio"),
        default=0)

    ultimo_dia = max(_parse(f["day"]) for f in filas)
    rango_desde = min(inicio, ultimo_dia, hoy)
    if max_referencia_dias:
        rango_desde = min(rango_desde, inicio - timedelta(max_referencia_dias))
    rango_hasta = max(ultimo_dia, hoy)
    datos = _recopilar_datos(conn, person_id, rango_desde, rango_hasta)

    out = []
    for f, criterios in zip(filas, criterios_por_fila):
        dia = _parse(f["day"])
        resultado = {"id": f["id"], "day": f["day"], "titulo": f["titulo"], "nota": f["nota"]}
        if dia > hoy:
            detalle = []
            for c in criterios:
                base = objetivo = None
                if c.get("referencia") == "inicio":
                    base, objetivo = _base_objetivo(datos, c, inicio)
                detalle.append({
                    "medida": c["medida"], "sentido": c["sentido"], "valor": c.get("valor"),
                    "ventana": c["ventana"], "real": None, "estado": None,
                    "referencia": c.get("referencia"), "cambio": c.get("cambio"),
                    "referencia_dias": c.get("referencia_dias", 14) if c.get("referencia") else None,
                    "base": base, "objetivo": objetivo,
                })
            resultado["estado"] = "pendiente"
            resultado["criterios"] = detalle
            out.append(resultado)
            continue

        detalle = []
        hubo_falla = False
        hubo_gap = False
        for c in criterios:
            if c["ventana"] == "semana":
                dias_ventana = _dias_semana(fechas.lunes_de(dia))
            else:
                dias_ventana = [(inicio + timedelta(i)).isoformat() for i in range((dia - inicio).days + 1)]
            r = _real_medida(datos, c["medida"], dias_ventana)
            real = r["real"]
            referencia = c.get("referencia")
            base = objetivo = None
            objetivo_para_comparar = c.get("valor")
            if referencia == "inicio":
                base, objetivo = _base_objetivo(datos, c, inicio)
                objetivo_para_comparar = objetivo
            if real is None:
                estado_c = "sin_dato"
                hubo_gap = True
            elif referencia == "inicio" and base is None:
                estado_c = "sin_referencia"
                hubo_gap = True
            elif _cumple_valor(real, c["sentido"], objetivo_para_comparar):
                estado_c = "cumple"
            else:
                estado_c = "no_cumple"
                hubo_falla = True
            detalle.append({
                "medida": c["medida"], "sentido": c["sentido"], "valor": c.get("valor"),
                "ventana": c["ventana"], "real": real, "estado": estado_c,
                "referencia": referencia, "cambio": c.get("cambio"),
                "referencia_dias": c.get("referencia_dias", 14) if referencia else None,
                "base": base, "objetivo": objetivo,
            })
        resultado["criterios"] = detalle
        resultado["estado"] = "no_cumple" if hubo_falla else ("sin_dato" if hubo_gap else "cumple")
        out.append(resultado)
    return out


# BODY-PLAN-HOY-1 ruling 1: the ONE definition of a plan, read by every caller that used to decide
# this on its own (herramientas.py's `_leer_planes`, metas.py's own "is this a horizon" test). A
# UNION of every table a plan row can live in, never a per-candidate query -- `es_horizonte` and
# `horizontes` below each fold it into their own single statement.
_PLAN_ROW_HORIZONTES = (
    "SELECT horizonte_goal_id FROM goal WHERE horizonte_goal_id IS NOT NULL "
    "UNION SELECT horizonte_goal_id FROM horizonte_regla "
    "UNION SELECT horizonte_goal_id FROM horizonte_semana "
    "UNION SELECT horizonte_goal_id FROM horizonte_meta_semanal "
    "UNION SELECT horizonte_goal_id FROM horizonte_checkpoint "
    # BODY-PLAN-FASES-2 ruling 1: a phase is a plan row too -- a plan proposed with phases but no
    # rule, week, weekly target or checkpoint yet is still a horizon.
    "UNION SELECT horizonte_goal_id FROM horizonte_fase "
    # BODY-ENTRENO-BLOQUE-MUSCULO-1: a muscle target is a plan row too, the same reason
    # horizonte_fase joined this UNION above -- a plan proposed with only a muscle target (no
    # rule, week, weekly target, checkpoint or phase yet) is still a horizon. Still one statement:
    # a UNION member, never a second query.
    "UNION SELECT horizonte_goal_id FROM horizonte_meta_musculo"
)


def es_horizonte(conn, goal_id: int) -> bool:
    """A goal is a plan (a horizon) when it is a milestone with no horizonte_goal_id of its own AND
    it carries at least one plan row -- a child goal, a rule, a week, a weekly target line, a
    checkpoint or a phase. One bounded statement, independent of how many plan rows this goal or
    any other one has."""
    return bool(conn.execute(
        f"SELECT EXISTS(SELECT 1 FROM goal WHERE id = ? AND kind = 'milestone' "
        f"AND horizonte_goal_id IS NULL AND id IN ({_PLAN_ROW_HORIZONTES}))",
        (goal_id,),
    ).fetchone()[0])


def horizontes(conn, person_id: int, hoy: date, *, solo_activos: bool = False) -> list[int]:
    """Every goal id `person_id` can see -- their own, plus any shared household milestone, the
    same visibility rule `goals.goal_scope_sql` names -- that is a horizon by `es_horizonte`'s own
    rule, active plans first, then newest. `solo_activos` additionally requires status 'active' and
    the horizon's own span to cover `hoy`.

    BODY-PLAN-HOY-1 ruling 3: Today calls this on every view, so a person with no plan must pay at
    most one extra statement for it -- too little room for `goals.goal_scope_sql`'s own two-call
    shape (`household.household_of` first, then the listing). The household lookup is folded into
    this SAME statement instead, as a scalar subquery: a person with no household row makes it
    NULL, and 'hogar_id = NULL' is never true, so the OR's household branch drops out on its own --
    the identical net effect goal_scope_sql gets by skipping that branch's SQL text entirely when
    `household_of` returns None."""
    extra = ""
    params: tuple = (person_id, person_id)
    if solo_activos:
        extra = " AND status = 'active' AND start_day <= ? AND deadline >= ?"
        params = params + (hoy.isoformat(), hoy.isoformat())
    rows = conn.execute(
        "SELECT id FROM goal WHERE (person_id = ? OR (visibility = 'household' AND kind = 'milestone' "
        "AND hogar_id = (SELECT hogar_id FROM hogar_miembro WHERE person_id = ?))) "
        f"AND kind = 'milestone' AND horizonte_goal_id IS NULL{extra} "
        f"AND id IN ({_PLAN_ROW_HORIZONTES}) ORDER BY (status = 'active') DESC, id DESC",
        params,
    ).fetchall()
    return [r["id"] for r in rows]


def fases(conn, horizonte_goal_id: int, hoy: date | None = None) -> list[dict]:
    """BODY-PLAN-FASES-2 ruling 1/3: every phase of this horizon, in the person's own order, each
    the person's own words -- `actual` true for the one phase (never more than one, since
    validar_fases_horizonte refuses an overlap) whose [start_day, end_day] covers `hoy`. One
    statement, independent of how many phases or how long the horizon spans."""
    hoy = hoy or date.today()
    hoy_iso = hoy.isoformat()
    filas = conn.execute(
        "SELECT id, titulo, start_day, end_day, nota FROM horizonte_fase "
        "WHERE horizonte_goal_id = ? ORDER BY orden, id", (horizonte_goal_id,)
    ).fetchall()
    return [
        {"id": f["id"], "titulo": f["titulo"], "start_day": f["start_day"], "end_day": f["end_day"],
         "nota": f["nota"], "actual": f["start_day"] <= hoy_iso <= f["end_day"]}
        for f in filas
    ]


def _fase_actual_de(fases_list: list[dict], hoy: date) -> dict | None:
    """The phase, if any, `fases()` already marked `actual` -- its own week count for Hoy's
    "Fase: <titulo> - semana <n> de <m>" line: `semana` counts Mondays since the phase's own
    start_day (1-based), `semanas_total` is the phase's own span rounded up to a week."""
    f = next((x for x in fases_list if x["actual"]), None)
    if f is None:
        return None
    inicio, fin = _parse(f["start_day"]), _parse(f["end_day"])
    return {"titulo": f["titulo"], "semana": (hoy - inicio).days // 7 + 1,
            "semanas_total": (fin - inicio).days // 7 + 1}


def fase_actual(conn, horizonte_goal_id: int, hoy: date | None = None) -> dict | None:
    """BODY-PLAN-FASES-2 ruling 4: the ONE phase covering `hoy` (never more, same reason as
    `fases` above). None when no phase covers `hoy` -- "no phase" is simply the absence of a
    result, never an error. Built from `fases()`'s own list, never a second query of its own."""
    hoy = hoy or date.today()
    return _fase_actual_de(fases(conn, horizonte_goal_id, hoy=hoy), hoy)


def resumen(conn, horizonte_goal_id: int, person_id: int, hoy: date | None = None) -> dict | None:
    """Ruling 8: the horizon goal, its child goals (each with their OWN existing
    goals.evaluar_semana verdict -- never recomputed here), its experiments, this week (ruling 3),
    the next checkpoint and the days left to the deadline. A child goal of another person
    (household horizon) is read through goals.goal_access, never a raw query that skips it."""
    hoy = hoy or date.today()
    goal = conn.execute("SELECT * FROM goal WHERE id = ?", (horizonte_goal_id,)).fetchone()
    if goal is None:
        return None

    this_monday = fechas.lunes_de(hoy).isoformat()
    hijos = []
    for h in conn.execute("SELECT id FROM goal WHERE horizonte_goal_id = ?", (horizonte_goal_id,)):
        acceso = goals.goal_access(conn, h["id"], person_id)
        if acceso is None:
            continue
        verdict = goals.evaluar_semana(conn, h["id"], person_id, this_monday)
        hijos.append({"goal_id": h["id"], "acceso": acceso, "verdict": verdict})

    experimentos = [dict(r) for r in conn.execute(
        "SELECT id, titulo, estado FROM experimento WHERE goal_id = ? AND person_id = ?",
        (horizonte_goal_id, person_id))]

    semana_actual = semana(conn, horizonte_goal_id, person_id, this_monday, hoy=hoy)
    cps = checkpoints(conn, horizonte_goal_id, person_id, hoy=hoy)
    siguiente_checkpoint = next((c for c in cps if c["estado"] == "pendiente"), None)

    dias_a_deadline = (_parse(goal["deadline"]) - hoy).days if goal["deadline"] else None
    fases_list = fases(conn, horizonte_goal_id, hoy=hoy)

    return {
        "goal_id": horizonte_goal_id, "titulo": goal["title"], "start_day": goal["start_day"],
        "deadline": goal["deadline"], "dias_a_deadline": dias_a_deadline, "hijos": hijos,
        "experimentos": experimentos, "semana_actual": semana_actual,
        "siguiente_checkpoint": siguiente_checkpoint, "fases": fases_list,
        "fase_actual": _fase_actual_de(fases_list, hoy),
    }
