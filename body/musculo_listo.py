"""Carlos's go of 6 Dec on the muscle mock v2, relayed by the desk (ledger BODY-RONDA-2026-12-06):
"about the body mock, yes, go with it". The mock's first screen answers, per muscle, one of a fixed
set of codes -- "Ready -- train them today" and why -- from data Body already stores, joining
pieces that exist today but have never been read together: musculo.compute's own state and days
since the last session, the person's own baselines (one night against 30 days), the shift week's
free days and night blocks (turnos_costo), the soreness keys (anatomia.DE_AGUJETAS), an open injury
or illness (db.zonas_en_recuperacion, db.dias_marcados) and the active plan's own weekly target
(db.objetivo_musculo_por_region, already read inside musculo.compute() and reused from there). This
is the one reader, codes and figures only -- BODY-MUSCULO-PANTALLA-2 words and draws the screen.

Pure reads, like body/musculo.py and body/turnos_costo.py: no web import, no `t()`. Two entry
points: `leer(conn, person_id, dia)`, the ONE bounded read for all 19 muscles (a fixed number of
statements regardless of how many regions the caller ends up asking about -- ruling 1), and
`listo(datos, region)`, pure -- every later call for another region of the SAME `dia` costs zero
further statements.

`dia` is a local date, the caller's own "today" or any past day -- never special-cased. Nothing
dated after `dia` is read except the shift week (ruling 4 is explicitly about the days AHEAD of
`dia`, since a plan needs to look forward).

The verdict (ruling 2) is the first code that applies, in this order: lesion, periodo, recuperando,
cargado, suave -- molestia in this region, or the short-night / off-a-night-shift rule --
sin_historial, listo. Every number
this module invents on top of what it reads -- the soreness threshold, how many days make a slot
"good", how far `mejor_hoy` looks ahead, the balance pair floor and ratio, and the tono
(ok/aviso/falta) each reason gets when the spec names the figure but not the exact cut -- lives in
MODELO below, versioned, never fitted to a real reading. `tono` follows one promise everywhere in
this module: "falta" means the figure is not known, never that it reads badly; "aviso" is the only
tone that reads badly.

BODY-MUSCULO-LISTO-2 fixed six findings in BODY-MUSCULO-LISTO-1's own reading, before it ever
shipped (VERSION stays musculo-listo-v1 below -- a correction to an unreleased reader, not a new
one): (ruling 1) an injury zone now reads anatomia.ZONA_REGIONES/lesion_regiones -- its own wider
table for "what could hurt", never EJERCICIO_REGIONES' narrower "what this exercise trains" one, so
a leg injury no longer leaves the calves/shins/adductors/glutes reading "listo"; (ruling 2) `lesion`
rests only the zones a period actually names, `periodo` (every region) is now only for a row with
no mapped zone at all, and `molestia` (training through a mild issue) gets its own reason -- never
read as `lesion`; (ruling 3) a walk no longer counts as leg
training in musculo.ACTIVIDAD_GRUPOS, so a daily walker's legs are not permanently "recuperando";
(ruling 4) the weekly/balance set counts use `solo_series=True`, so a run or a ride never counts as
a "set"; (ruling 5) the tibiales-gemelos balance pair is gone (nothing a watch records trains the
shins); (ruling 6) the `recuperacion`/`semana` reasons' own `tono` now matches what actually decided
the verdict, not a guess from a different figure.

BODY-MUSCULO-LISTO-2-M (merge review, ruling 2 precedence): `molestia` is never its own precedence
step ahead of `recuperando`/`cargado` -- the less careful reading. A region's own molestia reason
still appears whenever that region carries one and neither `lesion` nor `periodo` decided, WHATEVER
the final verdict, so the person sees both: a sore muscle trained yesterday reads `recuperando` with
both reasons; an already-overloaded sore muscle reads `cargado` with both reasons; molestia alone,
deciding nothing else, reads `suave`.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, timedelta

from . import anatomia, baselines, db, fechas, musculo, turnos_costo

VERSION = "musculo-listo-v1"

# Every number this module invents, together (the same promise musculo.MODELO already makes).
MODELO: dict[str, float] = {
    # of5: a soreness reading at or above this, read on `dia` else the day before, means
    # "recuperando" on its own -- independent of musculo's own 48h/dias_desde_ultima rule.
    "umbral_molestia": 3,
    # A day qualifies as a "good slot" for a muscle only when it is at least this many days after
    # that muscle's own last session -- the same 2-day idea `recuperando` uses, re-expressed as a
    # planning floor rather than a same-day cutoff.
    "dias_buen_slot": 2,
    # The shift week ruling 4 reads: this many days starting at `dia`, `dia` itself included.
    "semana_dias": 7,
    # `antes_de_noches` is True only when the upcoming night block's first night starts at least
    # this many days after `dia` -- 3 days leaves 2 full rest days in between (the night itself is
    # not a rest day).
    "antes_de_noches_min_dias": 3,
    # `mejor_hoy` looks this many days ahead of `dia` for a later good slot.
    "mejor_hoy_ventana_dias": 2,
    # The balance window (ruling 6): 28 days ending on `dia`.
    "balance_dias": 28,
    # A pair is only judged when the LARGER side has at least this many sets in the window --
    # fewer than that and "behind" would be noise, not a finding.
    "balance_min_series_mayor": 8,
    # The smaller side is "atras" when it has under this fraction of the larger side's sets.
    "balance_ratio_atras": 0.5,
    # Ruling 5's common range, for a region with no active plan target: the wide band.
    "rango_comun_amplio_min": 10,
    "rango_comun_amplio_max": 20,
    # Ruling 5's common range: every other region.
    "rango_comun_min": 6,
    "rango_comun_max": 12,
}

# Ruling 5: the seven regions that get the wider common range when they have no plan target --
# data, never a per-region if-chain.
REGIONES_RANGO_AMPLIO: frozenset[str] = frozenset({
    "pecho", "dorsales", "espalda_alta", "cuadriceps", "isquios", "gluteos", "hombros",
})

# Ruling 6 (BODY-MUSCULO-LISTO-1): opposing-muscle pairs, as data -- built both ways below so
# either side of a pair finds its own partner with one lookup. BODY-MUSCULO-LISTO-2 ruling 5: the
# tibiales-gemelos pair is gone -- nothing a watch records (EJERCICIO_REGIONES/ACTIVIDAD_GRUPOS)
# ever trains the shins, so that pair would always read "atras" for tibiales and never mean
# anything.
_PARES_BASE: tuple[tuple[str, str], ...] = (
    ("cuadriceps", "isquios"), ("pecho", "espalda_alta"), ("biceps", "triceps"),
    ("abdomen", "lumbares"), ("hombros", "deltoides_post"),
)
PARES_BALANCE: dict[str, str] = {}
for _a, _b in _PARES_BASE:
    PARES_BALANCE[_a] = _b
    PARES_BALANCE[_b] = _a

# The inverse of anatomia.DE_AGUJETAS: one soreness key per region it covers (never more than one,
# in that table today) -- a region absent here has no soreness reading at all, ever (oblicuos,
# cuello, aductores, tibiales, antebrazos, triceps, lumbares, trapecio, gemelos).
REGION_SORENESS_KEY: dict[str, str] = {
    region: key for key, regiones in anatomia.DE_AGUJETAS.items() for region in regiones
}

_REGIONES_MUSCULO: tuple[str, ...] = tuple(r["clave"] for r in anatomia.REGIONES)


@dataclass
class Datos:
    """Everything `listo()` needs for any region of `dia`, gathered by exactly one `leer()` call --
    never re-queried per region."""
    dia: str
    dia_date: date
    dia_anterior: str
    estados: dict[str, "musculo.Estado"]
    # BODY-MUSCULO-LISTO-2 ruling 2: one period-layer reading, built once in `leer()` from a SINGLE
    # db.periodos() call -- `periodo_lesion`/`periodo_molestia` are per-region (region -> {"kind",
    # "start_day"} of the row that named it), `periodo_general` is the single whole-body row (or
    # None) from a period with excluye_del_rango and no zone that maps to any muscle at all.
    periodo_lesion: dict[str, dict]
    periodo_molestia: dict[str, dict]
    periodo_general: dict | None
    valores_hoy: dict[str, float]
    valores_ayer: dict[str, float]
    bases: dict[str, "baselines.Baseline | None"]
    trabaja_turnos: bool
    semana_dias: list[dict] | None  # None when trabaja_turnos is False (ruling 4)
    proximo_bloque: dict | None  # {"inicio", "fin"} or None -- the next night block within the week
    lunes: date
    balance_desde: date
    # BODY-MUSCULO-LISTO-2 ruling 4: ONE solo_series=True read over the 28-day balance window --
    # the Monday week is always inside it (at most 6 days back, well under the 27-day span), so the
    # weekly count and the balance both read this SAME dict, never a second series_por_dia call.
    series_por_dia_28: dict[str, dict[str, float]]


@dataclass
class Resultado:
    region: str
    veredicto: str
    razones: list[dict]
    semana: dict | None
    series_semana: dict
    balance: dict | None
    version: str = VERSION


def _capas_periodo(filas) -> tuple[dict[str, dict], dict[str, dict], dict | None]:
    """BODY-MUSCULO-LISTO-2 ruling 2: `filas` is one day's own `db.periodos()` rows (open or
    closed, whichever cover `dia`) -- resolved HERE, once, into the three layers `listo()` reads
    per region. Each row is judged on its OWN zonas, through the SAME anatomia.lesion_regiones
    table ruling 1 gives an injury zone (deliberately wider than EJERCICIO_REGIONES): a row that
    excludes the range and names at least one mapped zone rests only THOSE regions (`lesion`); a
    row that excludes the range and names no mapped zone at all (no zonas, or only words like
    "otro" that map to nothing) rests the WHOLE body (`periodo` -- at most one such row is kept,
    the first found, since the figure is the same whichever row caused it); a row that does NOT
    exclude the range (molestia) but names a mapped zone lightens just those regions (`molestia`).
    A region already in `lesion` from an earlier row is never overwritten by a later one -- first
    row found wins, same for `molestia`."""
    lesion: dict[str, dict] = {}
    molestia: dict[str, dict] = {}
    general: dict | None = None
    for fila in filas:
        info = {"kind": fila["kind"], "start_day": fila["start_day"]}
        zonas = json.loads(fila["zonas"]) if fila["zonas"] else []
        regiones = anatomia.lesion_regiones(zonas)
        if fila["_excluye_del_rango"]:
            if regiones:
                for r in regiones:
                    lesion.setdefault(r, info)
            elif general is None:
                general = info
        elif regiones:
            for r in regiones:
                molestia.setdefault(r, info)
    return lesion, molestia, general


def leer(conn, person_id: int, dia: str) -> Datos:
    """Ruling 1: one bounded read for all 19 muscles -- every statement below runs exactly once,
    whatever region `listo()` is later asked about."""
    d = date.fromisoformat(dia)
    dia_anterior = (d - timedelta(1)).isoformat()

    estados = musculo.compute(conn, dia, person_id)
    filas_periodo = db.periodos(conn, person_id, dia, dia)
    periodo_lesion, periodo_molestia, periodo_general = _capas_periodo(filas_periodo)
    valores_hoy = db.day_values(conn, dia, person_id)
    valores_ayer = db.day_values(conn, dia_anterior, person_id)
    bases = baselines.baselines(conn, ["sleep_minutes", "hrv_last_night"], dia, person_id=person_id)

    trabaja_turnos = db.trabaja_turnos_si(conn, person_id)
    semana_dias: list[dict] | None = None
    proximo_bloque: dict | None = None
    if trabaja_turnos:
        libres = turnos_costo.dias_libres(conn, person_id, d, int(MODELO["semana_dias"]))
        hasta = (d + timedelta(int(MODELO["semana_dias"]) - 1)).isoformat()
        filas_turno = conn.execute(
            "SELECT day, kind FROM shift WHERE person_id = ? AND day BETWEEN ? AND ?",
            (person_id, dia, hasta)).fetchall()
        kind_por_dia = {r["day"]: r["kind"] for r in filas_turno}
        semana_dias = [{"dia": l["dia"], "kind": kind_por_dia.get(l["dia"]), "libre": l["libre"],
                         "motivo": l["motivo"]} for l in libres]
        proximo_bloque = turnos_costo.siguiente_bloque_noche(
            conn, person_id, d, dias=int(MODELO["semana_dias"]) - 1)

    lunes = fechas.lunes_de(d)
    balance_desde = d - timedelta(int(MODELO["balance_dias"]) - 1)
    series_por_dia_28 = musculo.series_por_dia(conn, person_id, balance_desde, d, solo_series=True)

    return Datos(
        dia=dia, dia_date=d, dia_anterior=dia_anterior, estados=estados,
        periodo_lesion=periodo_lesion, periodo_molestia=periodo_molestia,
        periodo_general=periodo_general,
        valores_hoy=valores_hoy, valores_ayer=valores_ayer, bases=bases,
        trabaja_turnos=trabaja_turnos, semana_dias=semana_dias, proximo_bloque=proximo_bloque,
        lunes=lunes, balance_desde=balance_desde, series_por_dia_28=series_por_dia_28,
    )


def _dias_entre(desde: date, hasta: date):
    cur = desde
    while cur <= hasta:
        yield cur.isoformat()
        cur += timedelta(1)


def _datos_recuperacion(datos: Datos, region: str, dias_desde_ultima: int | None) -> dict:
    """Ruling 2's `recuperando`: fewer than musculo's own 48h (its own constant, read not
    retyped), OR soreness at or above MODELO's threshold, read on `dia` else the day before."""
    horas = musculo.MODELO["horas_recuperacion"]
    recup_tiempo = dias_desde_ultima is not None and dias_desde_ultima < horas / 24
    clave = REGION_SORENESS_KEY.get(region)
    soreness_valor = soreness_dia = None
    if clave:
        v = datos.valores_hoy.get(clave)
        if v is not None:
            soreness_valor, soreness_dia = v, datos.dia
        else:
            v = datos.valores_ayer.get(clave)
            if v is not None:
                soreness_valor, soreness_dia = v, datos.dia_anterior
    recup_soreness = soreness_valor is not None and soreness_valor >= MODELO["umbral_molestia"]
    return {
        "recuperando": recup_tiempo or recup_soreness,
        "horas_necesarias": horas,
        "soreness_valor": soreness_valor,
        "soreness_dia": soreness_dia,
    }


def _datos_noche(datos: Datos) -> dict:
    sleep_val = datos.valores_hoy.get("sleep_minutes")
    hrv_val = datos.valores_hoy.get("hrv_last_night")
    sleep_base = datos.bases.get("sleep_minutes")
    hrv_base = datos.bases.get("hrv_last_night")
    sleep_corto = sleep_val is not None and sleep_base is not None and sleep_val < sleep_base.low
    hrv_bajo = hrv_val is not None and hrv_base is not None and hrv_val < hrv_base.low
    return {
        "sleep_val": sleep_val, "sleep_base": sleep_base, "sleep_corto": sleep_corto,
        "hrv_val": hrv_val, "hrv_base": hrv_base, "hrv_bajo": hrv_bajo,
    }


def _hrv_estado(hrv_val: float | None, hrv_base) -> str | None:
    if hrv_val is None or hrv_base is None:
        return None
    if hrv_val < hrv_base.low:
        return "bajo"
    if hrv_val > hrv_base.high:
        return "alto"
    return "dentro"


def _sale_de_noche(datos: Datos) -> bool:
    """Ruling 2's `suave` second branch: `turnos_costo._motivo_de_turnos`' own 'sale_de_noche',
    read off `dias_libres`'s own first day (today) -- that function is this precedence's one
    source for it, never a second copy of its turno/off/night-before logic."""
    if not datos.semana_dias:
        return False
    motivo = datos.semana_dias[0]["motivo"]
    return motivo is not None and motivo.get("tipo") == "sale_de_noche"


def _suave(datos: Datos, noche: dict) -> bool:
    return (noche["sleep_corto"] and noche["hrv_bajo"]) or _sale_de_noche(datos)


def _buen_slot_tribool(info: dict, dias_desde_sesion: int | None) -> bool | None:
    """A day qualifies when it carries a stored shift row (ruling 4: "unknown is unknown, never
    free"), is free by `turnos_costo.dias_libres`, and sits at least MODELO['dias_buen_slot'] days
    after the muscle's own last session (or there is no last session to wait on at all).
    None -- unknown -- only when the day's own shift status was never stored."""
    if info["kind"] is None:
        return None
    if not info["libre"]:
        return False
    if dias_desde_sesion is None:
        return True
    return dias_desde_sesion >= MODELO["dias_buen_slot"]


def _tribool_and(*vals: bool | None) -> bool | None:
    if any(v is False for v in vals):
        return False
    if any(v is None for v in vals):
        return None
    return True


def _tribool_or(*vals: bool | None) -> bool | None:
    if any(v is True for v in vals):
        return True
    if any(v is None for v in vals):
        return None
    return False


def _semana_region(datos: Datos, region: str, dias_desde_ultima: int | None, veredicto: str) -> dict | None:
    """Ruling 4. `siguiente` treats an unknown-shift day as simply not a slot (no slot found there,
    never a reason to call the WHOLE week unknown); `mejor_hoy` cannot do that -- an unknown day
    inside its own window means `mejor_hoy` itself is not known, so it is computed in three-valued
    logic (True/False/None) and only ever collapses to a plain bool at the very end."""
    if datos.semana_dias is None:
        return None
    ultima = (datos.dia_date - timedelta(dias_desde_ultima)) if dias_desde_ultima is not None else None

    antes_de_noches = None
    if datos.proximo_bloque is not None:
        inicio = date.fromisoformat(datos.proximo_bloque["inicio"])
        antes_de_noches = (inicio - datos.dia_date).days >= MODELO["antes_de_noches_min_dias"]

    def _dias_desde_sesion(d: date) -> int | None:
        return (d - ultima).days if ultima is not None else None

    siguiente = None
    for info in datos.semana_dias:
        d = date.fromisoformat(info["dia"])
        if (d - datos.dia_date).days < MODELO["dias_buen_slot"]:
            continue
        if bool(_buen_slot_tribool(info, _dias_desde_sesion(d))):
            siguiente = info["dia"]
            break

    hoy_info = datos.semana_dias[0]
    dia_bueno = _buen_slot_tribool(hoy_info, _dias_desde_sesion(datos.dia_date))
    ventana = int(MODELO["mejor_hoy_ventana_dias"])
    posteriores = [
        _buen_slot_tribool(info, _dias_desde_sesion(date.fromisoformat(info["dia"])))
        for info in datos.semana_dias[1:1 + ventana]
    ]
    hay_despues = _tribool_or(*posteriores)
    no_hay_despues = None if hay_despues is None else (not hay_despues)
    mejor_hoy = _tribool_and(veredicto == "listo", dia_bueno, no_hay_despues)

    return {"dias": datos.semana_dias, "antes_de_noches": antes_de_noches, "siguiente": siguiente,
            "mejor_hoy": mejor_hoy}


def _razones(datos: Datos, dias_desde_ultima: int | None, veredicto: str, recuperacion: dict,
             noche: dict, semana: dict | None, capa: tuple[str, dict] | None) -> list[dict]:
    razones: list[dict] = []
    if capa is not None:
        codigo, fila = capa
        razones.append({"codigo": codigo, "tono": "aviso",
                         "figuras": {"kind": fila["kind"], "start_day": fila["start_day"]}})

    # BODY-MUSCULO-LISTO-2 ruling 6: "aviso" whenever `recuperando` actually decided the verdict
    # (soreness alone, with no known session, counts) -- "falta" only when NEITHER a session nor a
    # soreness reading decided it, because the session itself is unknown.
    if recuperacion["recuperando"]:
        tono_r = "aviso"
    elif dias_desde_ultima is None:
        tono_r = "falta"
    else:
        tono_r = "ok"
    razones.append({"codigo": "recuperacion", "tono": tono_r, "figuras": {
        "dias_desde": dias_desde_ultima, "horas_necesarias": recuperacion["horas_necesarias"],
        "soreness": recuperacion["soreness_valor"], "soreness_dia": recuperacion["soreness_dia"],
        # Ruling 6: musculo.compute's own lookback (its own constants, read not retyped) -- so
        # "sin_historial" reads as "nothing in these days", never "never".
        "dias_vistos": musculo._DIAS_ACUTE + musculo._DIAS_BASE,
    }})

    falta_noche = (noche["sleep_val"] is None or noche["hrv_val"] is None
                   or noche["sleep_base"] is None or noche["hrv_base"] is None)
    tono_n = "falta" if falta_noche else ("aviso" if (noche["sleep_corto"] or noche["hrv_bajo"]) else "ok")
    sleep_diff = (round(noche["sleep_val"] - noche["sleep_base"].mean, 1)
                  if noche["sleep_val"] is not None and noche["sleep_base"] is not None else None)
    razones.append({"codigo": "noche", "tono": tono_n, "figuras": {
        "sleep_minutes": noche["sleep_val"], "sleep_diff": sleep_diff, "hrv": noche["hrv_val"],
        "hrv_estado": _hrv_estado(noche["hrv_val"], noche["hrv_base"]),
    }})

    if semana is not None:
        # Ruling 6: a known-bad `antes_de_noches` is "aviso" even when `mejor_hoy` itself could not
        # be decided -- the one figure that IS known already reads badly.
        if semana["antes_de_noches"] is False:
            tono_s = "aviso"
        elif semana["mejor_hoy"] is None:
            tono_s = "falta"
        else:
            tono_s = "ok"
        razones.append({"codigo": "semana", "tono": tono_s, "figuras": {
            "antes_de_noches": semana["antes_de_noches"], "siguiente": semana["siguiente"],
            "mejor_hoy": semana["mejor_hoy"],
        }})

    return razones


def _series_semana_region(datos: Datos, region: str, estado: "musculo.Estado") -> dict:
    """Ruling 5. `estado.objetivo_series`/`estado.base_tipo` are musculo.compute's OWN target read
    for `dia` (db.objetivo_musculo_por_region, already read once inside that call) -- reused
    here, never re-queried, since a weekly target is the same number whichever 7 days it is shown
    against."""
    total = sum(datos.series_por_dia_28[d].get(region, 0.0)
                for d in _dias_entre(datos.lunes, datos.dia_date))
    if estado.base_tipo == "meta" and estado.objetivo_series is not None:
        objetivo = {"origen": "plan", "series_semana": estado.objetivo_series}
    elif region in REGIONES_RANGO_AMPLIO:
        objetivo = {"origen": "comun", "min": MODELO["rango_comun_amplio_min"],
                    "max": MODELO["rango_comun_amplio_max"]}
    else:
        objetivo = {"origen": "comun", "min": MODELO["rango_comun_min"], "max": MODELO["rango_comun_max"]}
    return {"series": total, "objetivo": objetivo}


def _balance_region(datos: Datos, region: str) -> dict | None:
    """Ruling 6. An injured region is never named `atras` -- it is resting on purpose."""
    pareja = PARES_BALANCE.get(region)
    if pareja is None:
        return None
    dias = list(_dias_entre(datos.balance_desde, datos.dia_date))
    propio = sum(datos.series_por_dia_28[d].get(region, 0.0) for d in dias)
    de_pareja = sum(datos.series_por_dia_28[d].get(pareja, 0.0) for d in dias)

    atras = None
    if de_pareja >= MODELO["balance_min_series_mayor"] and propio < MODELO["balance_ratio_atras"] * de_pareja:
        atras = region
    elif propio >= MODELO["balance_min_series_mayor"] and de_pareja < MODELO["balance_ratio_atras"] * propio:
        atras = pareja
    if atras is not None and atras in datos.periodo_lesion:
        atras = None

    return {"pareja": pareja, "series_propio": propio, "series_pareja": de_pareja, "atras": atras}


def listo(datos: Datos, region: str) -> Resultado:
    """Ruling 1's second entry point: pure, no connection, no statement of its own -- every figure
    comes out of `datos`, so calling this again for another region of the same `leer()` costs
    nothing further."""
    estado = datos.estados[region]
    dias_desde_ultima = estado.dias_desde_ultima
    recuperacion = _datos_recuperacion(datos, region, dias_desde_ultima)
    noche = _datos_noche(datos)

    # BODY-MUSCULO-LISTO-2 ruling 2, reordered by BODY-MUSCULO-LISTO-2-M: lesion (this region's own
    # zone) wins, then periodo (a whole-body excluding row with no mapped zone) -- `capa` carries
    # whichever of those two fired. `molestia` is never a precedence step ahead of `recuperando`/
    # `cargado` -- the less careful reading for a sore region that was also trained yesterday or is
    # already overloaded -- but its reason still shows whenever this region carries one and neither
    # `lesion` nor `periodo` decided, whatever the verdict below turns out to be.
    capa: tuple[str, dict] | None = None
    fila_lesion = datos.periodo_lesion.get(region)
    fila_molestia = datos.periodo_molestia.get(region)
    if fila_lesion is not None:
        veredicto = "lesion"
        capa = ("lesion", fila_lesion)
    elif datos.periodo_general is not None:
        veredicto = "periodo"
        capa = ("periodo", datos.periodo_general)
    else:
        if fila_molestia is not None:
            capa = ("molestia", fila_molestia)
        if recuperacion["recuperando"]:
            veredicto = "recuperando"
        elif estado.estado == "sobrecargado":
            veredicto = "cargado"
        elif fila_molestia is not None or _suave(datos, noche):
            veredicto = "suave"
        elif dias_desde_ultima is None:
            veredicto = "sin_historial"
        else:
            veredicto = "listo"

    semana = _semana_region(datos, region, dias_desde_ultima, veredicto)
    razones = _razones(datos, dias_desde_ultima, veredicto, recuperacion, noche, semana, capa)
    series_semana = _series_semana_region(datos, region, estado)
    balance = _balance_region(datos, region)

    return Resultado(region=region, veredicto=veredicto, razones=razones, semana=semana,
                      series_semana=series_semana, balance=balance)
