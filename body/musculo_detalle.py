"""The muscle detail pop-up's own data (BODY-MUSCULO-DETALLE-1, ORCH-CARLOS-DELEGATES-TIER-1-1):
Carlos, 2 Dec morning, relayed by the desk (ledger BODY-RONDA-2026-12-02 A2) -- tap a muscle on the
figure and a centred pop-up shows its load, its history and recommendations (exercises, stretching).

Pure reads only, like body/musculo.py and body/sistemas.py: no web import, no `t()`. `detalle()` is
the one entry point; every number in its result is read from `musculo.compute`/`compute_ventana`
(never a second formula) or counted directly off `workout_set`/`activity`.
"""
from __future__ import annotations

from datetime import date, timedelta

from . import anatomia, db, fechas, musculo

# Every constant this module uses, together (the same promise musculo.MODELO already makes).
MODELO: dict[str, object] = {
    "version": "musculo-detalle-v1",
    # The history chart's own span: this many Monday-start local weeks, oldest first, ending with
    # the week that carries `dia`.
    "semanas_historia": 8,
}

# Ruling 1: one suggestion CODE per musculo.compute/compute_ventana state word -- data, never
# prose; the view turns it into a sentence through i18n (musculo.sugerencia.<code>).
_SUGERENCIA_POR_ESTADO: dict[str, str] = {
    "subentrenado": "sumar_series",
    "en_rango": "mantener",
    "recuperando": "descansar",
    "sobrecargado": "descansar",
    "sin_datos": "registrar",
    "historial_corto": "registrar",
    "no_medido": "registrar",
}

_REGIONES_MUSCULO: frozenset[str] = frozenset(r["clave"] for r in anatomia.REGIONES if r["tipo"] == "musculo")


def _inversa_ejercicios(region: str) -> list[tuple[str, float]]:
    """Ruling 1: the inverse of anatomia.EJERCICIO_REGIONES for `region` -- every (clave, peso)
    whose map names it with a weight above zero, main (1.0) movers before secondary (0.5) ones;
    ties keep EJERCICIO_REGIONES' own dict order (a stable sort), never set-iteration order."""
    pares = [(clave, mapa[region]) for clave, mapa in anatomia.EJERCICIO_REGIONES.items()
             if mapa.get(region, 0) > 0]
    pares.sort(key=lambda par: -par[1])
    return pares


def _ultima_vez_por_categoria(conn, person_id: int) -> dict[str, str]:
    """The last day this person logged an active, not-excluded set of each categoria they have
    ever used -- ONE statement (a GROUP BY on the effective category), never one query per
    exercise. Raw category spellings are normalized and folded together (the later/newer of two
    spellings for the same normalized key wins, ISO dates compare correctly as strings)."""
    filas = conn.execute(
        "SELECT (CASE WHEN w.corrected_by_person THEN w.person_category ELSE w.garmin_category END) "
        "AS categoria, MAX(a.day) AS ultimo "
        "FROM workout_set w JOIN activity a ON a.person_id = w.person_id AND a.source = w.activity_source "
        "AND a.source_id = w.activity_source_id "
        "WHERE w.person_id = ? AND "
        "(CASE WHEN w.corrected_by_person THEN 'active' ELSE w.set_type END) = 'active' "
        "AND w.excluded_by_person = 0 "
        "GROUP BY categoria",
        (person_id,),
    ).fetchall()
    out: dict[str, str] = {}
    for f in filas:
        if not f["categoria"]:
            continue
        clave = anatomia.normalizar_categoria(f["categoria"])
        if clave not in out or f["ultimo"] > out[clave]:
            out[clave] = f["ultimo"]
    return out


def _ejercicios(conn, person_id: int, region: str) -> list[dict]:
    pares = _inversa_ejercicios(region)
    if not pares:
        return []
    ultimas = _ultima_vez_por_categoria(conn, person_id)
    return [{"clave": clave, "peso": peso, "ultima_vez": ultimas.get(clave)} for clave, peso in pares]


def _historia(conn, person_id: int, region: str, dia: date, objetivo_series: float | None) -> dict:
    """Weekly effective sets for `region` over MODELO["semanas_historia"] local weeks (Monday-
    start, fechas.lunes_de), oldest first, a zero week kept as 0 -- one musculo.series_por_dia call
    over the whole span, never one per week. `objetivo` is the SAME weekly target the figure's own
    Estado already carries (musculo.compute/compute_ventana), a flat reference line, never a second
    read."""
    n = MODELO["semanas_historia"]
    lunes_final = fechas.lunes_de(dia)
    lunes_inicial = lunes_final - timedelta(weeks=n - 1)
    conteos = musculo.series_por_dia(conn, person_id, lunes_inicial, lunes_final + timedelta(days=6))
    semanas = []
    for i in range(n):
        lunes = lunes_inicial + timedelta(weeks=i)
        total = sum(conteos.get((lunes + timedelta(days=d)).isoformat(), {}).get(region, 0) for d in range(7))
        semanas.append({"semana": lunes.isoformat(), "series": total})
    return {"semanas": semanas, "objetivo": objetivo_series}


def detalle(conn, person_id: int, region: str, dia: str, dias: int) -> dict | None:
    """The whole pop-up's data for `region` as of `dia` (a local YYYY-MM-DD), over the figure's own
    `dias` window (7/30/90) -- None for a region that is not one of anatomia.REGIONES' 19 muscle
    keys. `estado` is read whole from musculo.compute_ventana (which returns compute()'s own result
    byte for byte when dias == 7), never a second formula."""
    if region not in _REGIONES_MUSCULO:
        return None
    d = date.fromisoformat(dia)
    estados = musculo.compute_ventana(conn, dia, person_id, dias)
    estado = estados[region]
    return {
        "region": region,
        "estado": {
            "estado": estado.estado,
            "series": estado.series_7d,
            "base_semanal": estado.base_semanal,
            "objetivo_series": estado.objetivo_series,
            "base_tipo": estado.base_tipo,
            "dias_desde_ultima": estado.dias_desde_ultima,
        },
        "historia": _historia(conn, person_id, region, d, estado.objetivo_series),
        "ejercicios": _ejercicios(conn, person_id, region),
        "estiramientos": list(anatomia.ESTIRAMIENTOS.get(region, ())),
        "sugerencia": _SUGERENCIA_POR_ESTADO[estado.estado],
    }
