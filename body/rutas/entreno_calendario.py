"""The training calendar (BODY-HISTORIA-ENTRENO-CALENDARIO-1): a read-only month grid over
body/entreno_calendario.py's data, connected to the 3D avatar the same way Hoy's own figure is
(comun.giro_ctx_base, musculo.compute/compute_ventana) -- Carlos, 30 Nov, relayed by the desk:
"Body mock build as drawn and also connected with the 3d avatar and its colours."

The day panel opens IN PLACE: a tap fetches `GET /entreno/calendario/dia/{day}` and swaps a
server-rendered fragment into the page (body/static/entreno_calendario.js) -- built here as a
plain HTML string (html.escape throughout, the same precedent body/rutas/cuerpo_musculo.py's own
`_historia_svg` sets), never a Jinja macro reached across `{% extends %}` via `.module`, which this
codebase has no precedent for calling externally.
"""
from __future__ import annotations

import html
from datetime import date

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import HTMLResponse

from .. import db, entreno_calendario, giro, history, identity, musculo
from ..i18n import T
from . import comun

router = APIRouter()

_VENTANAS = (7, 30, 90)
_PUNTOS_MAX = 4  # a session's own region dots, capped for the cell's size; the highlight hook
                 # still reads every region through data-regiones, never just the capped ones.


def _mes_arrow(anio: int, mes_n: int, delta: int) -> str:
    total = anio * 12 + (mes_n - 1) + delta
    return f"{total // 12:04d}-{total % 12 + 1:02d}"


def _item_ctx(item: dict, familia: str, planeada: bool) -> dict:
    return {"familia": familia, "planeada": planeada,
            "dots": [{"estado": r["estado"]} for r in item["regiones"][:_PUNTOS_MAX]]}


def _dia_cell_ctx(t: T, d: dict) -> dict:
    items = [_item_ctx(s, s["familia"], False) for s in d["sesiones"]]
    items += [_item_ctx(p, "planeada", True) for p in d["planeadas"]]
    regiones_union: list[str] = []
    vistos: set[str] = set()
    for s in d["sesiones"] + d["planeadas"]:
        for r in s["regiones"]:
            if r["region"] not in vistos:
                vistos.add(r["region"])
                regiones_union.append(r["region"])
    n_items = len(items)
    partes = [comun._short_date(t, date.fromisoformat(d["day"]))]
    if n_items:
        partes.append(t("calendario.aria_sesiones_one") if n_items == 1
                       else t("calendario.aria_sesiones_other", n=t.num(n_items)))
    if d["noche"]:
        partes.append(t("calendario.aria_turno_noche"))
    return {"day": d["day"], "num": int(d["day"][8:10]), "en_mes": d["en_mes"], "noche": d["noche"],
            "entradas": items, "n_items": n_items, "regiones_union": regiones_union,
            "aria": ", ".join(partes)}


def _mes_ctx(t: T, datos: dict, anio: int, mes_n: int) -> dict:
    conteos = datos["conteos"]
    n_sesiones = conteos["sesiones"]
    fuerza_txt, cardio_txt = t.num(conteos["fuerza"]), t.num(conteos["cardio"])
    conteo_linea = None
    if n_sesiones:
        conteo_linea = (t("calendario.conteo_one", fuerza=fuerza_txt, cardio=cardio_txt) if n_sesiones == 1
                         else t("calendario.conteo_other", n=t.num(n_sesiones), fuerza=fuerza_txt, cardio=cardio_txt))
    return {
        "mes_label": t.month_year(date(anio, mes_n, 1)),
        "conteo_linea": conteo_linea,
        "sin_datos": conteos["sesiones"] == 0 and conteos["planeadas"] == 0,
        "celdas": [_dia_cell_ctx(t, d) for d in datos["dias"]],
        "dias_letra": comun._week_letters(t),
        "mes_prev": _mes_arrow(anio, mes_n, -1),
        "mes_next": _mes_arrow(anio, mes_n, 1),
        "mes_iso": f"{anio:04d}-{mes_n:02d}",
    }


_CAPAS_CALENDARIO = ["giro", "nervios"]


def _cuerpo_ctx(t: T, conn, person_id: int, today_local: date, dias: int) -> dict:
    """The SAME figure Hoy shows. The muscle layer is this screen's whole point; "nervios" rides
    along as the one CAPAS_SISTEMA member every capas_ids list here needs so `giro_ctx_base`'s own
    system blobs (rutas_mascaras_sistema, sistemas_nivel/lectura) are real reads, never the
    all-empty fallback `{}` that a muscle-only capas_ids would otherwise leave behind (the same
    `["nervios", "piel"]` choice body/rutas/turnos.py already made, for the same reason) --
    tests/test_estados_vacios.py's own leak sweep flags a bare `{}` anywhere in the page.
    `dias` (the page's own 7/30/90 link row) is the figure's own fixed window too
    (`periodo_control=False`), so there is only ONE such control on this screen, the same choice
    BODY-TENDENCIAS-ARREGLO-1 ruling 4 already made for Tendencias."""
    estados_modelo = {c: e.estado for c, e in musculo.compute(conn, today_local.isoformat(), person_id).items()}
    estados_30 = {c: e.estado for c, e in musculo.compute_ventana(conn, today_local.isoformat(), person_id, 30).items()}
    estados_90 = {c: e.estado for c, e in musculo.compute_ventana(conn, today_local.isoformat(), person_id, 90).items()}
    sistemas_texto = comun.construir_sistemas_texto(t, conn, person_id, today_local, ["nervios"])
    base = comun.giro_ctx_base(t, _CAPAS_CALENDARIO, periodo_control=False, periodo_inicial=str(dias),
                                sistemas_texto=sistemas_texto)
    base.update({"estados": giro.construir_estados(estados_modelo),
                 "ventana_30": giro.construir_estados(estados_30),
                 "ventana_90": giro.construir_estados(estados_90)})
    return {"giro": base, "caption": t("calendario.figura_caption"), "caption_limitada": None}


@router.get("/entreno/calendario")
@comun._cierra_conexion
def entreno_calendario_view(m: str | None = None, dias: int = 30,
                             person_id: int = Depends(identity.current_person_id)):
    conn, person, t = comun._ctx(person_id)
    today_local = comun._today_local(person)
    if m:
        try:
            anio, mes_n = int(m[:4]), int(m[5:7])
            date(anio, mes_n, 1)
        except (ValueError, IndexError):
            raise HTTPException(404)
    else:
        anio, mes_n = today_local.year, today_local.month
    if dias not in _VENTANAS:
        dias = 30

    datos = entreno_calendario.mes(conn, person_id, anio, mes_n, dias, hoy=today_local)
    ctx = _mes_ctx(t, datos, anio, mes_n)
    cuerpo = _cuerpo_ctx(t, conn, person_id, today_local, dias)

    return comun._render("entreno_calendario.html", t=t, tab="trends",
                          turnos=db.trabaja_turnos_si(conn, person_id), cuerpo=cuerpo, dias=dias,
                          colores=giro.COLORES, **ctx)


def _etiqueta_sesion(t: T, titulo: str | None, tipo: str | None) -> str:
    """Duplicated from body/rutas/metas.py's own `_etiqueta_sesion` (itself duplicated from
    entreno_sesion.py's `_nombre`/hoy.py's `_activity_name`, DESIGN rule 10, BODY-METAS-SEMANA-1):
    a nameless done session shows its translated kind when Garmin's own type code is one this app
    knows, never the raw code."""
    if titulo:
        return titulo
    if tipo in history.KNOWN_ACTIVITY_TYPES:
        return t("activity.type." + tipo)
    return t("activity.generic")


def _panel_dia_html(t: T, day: str, datos: dict) -> str:
    d = date.fromisoformat(day)
    partes = [
        '<div class="top mt-0"><div><h1>', html.escape(t.long_date(d)), '</h1></div>',
        '<button type="button" class="asis-icon-btn cal-panel-cerrar" aria-label="',
        html.escape(t("calendario.cerrar")),
        '"><svg viewBox="0 0 24 24" width="18" height="18" stroke="currentColor" fill="none" '
        'stroke-width="1.8" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18"/></svg></button></div>',
    ]
    if not datos["sesiones"] and not datos["planeadas"]:
        partes.append(f'<p class="note m-0">{html.escape(t("calendario.panel.vacio"))}</p>')
    for s in datos["sesiones"]:
        partes.append('<div class="card">')
        partes.append(f'<div class="q">{html.escape(_etiqueta_sesion(t, s["titulo"], s["tipo"]))}</div>')
        cifras = []
        if s["duration_s"]:
            cifras.append(t.minutes(s["duration_s"] / 60))
        if s["n_sets"]:
            cifras.append(t("calendario.panel.series", n=t.num(s["n_sets"])))
        if s["volumen_kg"]:
            cifras.append(f'{t.num(round(s["volumen_kg"]))} kg')
        if s["avg_hr"]:
            cifras.append(f'{t.num(round(s["avg_hr"]))} {t("unit.bpm")}')
        if cifras:
            partes.append(f'<p class="k mt-2 mb-0">{html.escape(" · ".join(cifras))}</p>')
        partes.append(f'<p class="note mt-2 mb-0">{html.escape(t("calendario.panel.efecto_sin_dato"))}</p>')
        if s["nota_sesion"]:
            partes.append(f'<p class="read mt-4 mb-0">“{html.escape(s["nota_sesion"])}”</p>')
        if s["href"]:
            partes.append(f'<a class="taplink mt-6" href="{html.escape(s["href"])}">'
                           f'{html.escape(t("calendario.panel.abrir"))}</a>')
        partes.append("</div>")
    for p in datos["planeadas"]:
        partes.append('<div class="card">')
        partes.append(f'<div class="q">{html.escape(p["title"])}</div>')
        if p["time"]:
            partes.append(f'<p class="k mt-2 mb-0">{html.escape(p["time"])}</p>')
        partes.append(f'<p class="note mt-2 mb-0">{html.escape(t("calendario.panel.planeada"))}</p>')
        partes.append("</div>")
    return "".join(partes)


@router.get("/entreno/calendario/dia/{day}")
@comun._cierra_conexion
def entreno_calendario_dia(day: str, person_id: int = Depends(identity.current_person_id)):
    conn, person, t = comun._ctx(person_id)
    try:
        date.fromisoformat(day)
    except ValueError:
        raise HTTPException(404)
    datos = entreno_calendario.dia(conn, person_id, day)
    return HTMLResponse(_panel_dia_html(t, day, datos))
