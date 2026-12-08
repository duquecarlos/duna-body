"""The muscle detail pop-up's own route (BODY-MUSCULO-DETALLE-1): a read-only HTML fragment over
body/musculo_detalle.py's data, opened by a tap on the figure (body/static/giro.js).

BODY-MUSCULO-FOCO-1 (ORCH-CARLOS-DELEGATES-TIER-1-1): Carlos, 7 Dec, dictated to the desk -- the
panel now opens with a verdict line ("can I train it today"), a rolling-window/last-trained tile
row (BODY-MUSCULO-FOCO-2: a third Recovery tile originally sat here too, see below), a volume row,
a 4-week chart and a numbered "what to do next" list, built from body/musculo_detalle.py's richer
`detalle()` result. Every sentence is one literal `t()` call per branch (tests/test_i18n_paridad.py's
dynamic-prefix guard).

BODY-MUSCULO-FOCO-1-M: measured in a browser, the tile and the why-line were reading a rolling
window (`estado.series`) under the word "this week" while the chart's own last bar was a
Monday-start calendar week -- two different numbers under one word. Every figure here now names
its own window (`_num_series`/`_tile_semana`/`_volumen_ctx`/`_historia_svg`'s own last-bar label),
and two figures sharing a word share a window.

BODY-MUSCULO-FOCO-2 (five defects measured live by the Personal desk at 375px and one by the
orchestrator on demo data): the Recovery tile is gone (its own fact is the verdict's, never said
twice -- `_tile_recuperacion` is gone with it, folded into `_veredicto_texto`'s own `solo_suave`
branch, the one state whose tile carried something the verdict did not); the why-line (`frase`,
`_frase_estado`) is gone from this panel (its own fact is the two remaining tiles' and the volume
line's); the "A good day to train" suggestion no longer carries a night-shift chip
(`musculo.detalle.sug.dia_turno.chip`, dead); the two tiles sit in a 2-column grid that wraps
instead of overflowing at 375px; and the "Last 4 weeks" bars and the volume's 4-week average now
read `_historia`/`_volumen`'s own rolling 7-day buckets (BODY-MUSCULO-FOCO-2's own ruling), so the
last bar's label reverts to the plain "Last 7 days" FOCO-1-M's partial-week caption replaced.
"""
from __future__ import annotations

import html
from datetime import date, datetime

from fastapi import APIRouter, Depends, HTTPException

from .. import fechas, giro, identity, musculo_detalle
from ..i18n import capitalizar
from . import comun

router = APIRouter()

_VENTANAS = (7, 30, 90)

_HISTORIA_WIDTH = 313
_HISTORIA_TOP = 16
_HISTORIA_PLOT_H = 58
_HISTORIA_LABEL_H = 10


def _num_series(t, x: float) -> str:
    """BODY-MUSCULO-FOCO-1-M: a whole set count prints with no decimal ("14 sets"), a fractional
    one keeps its one decimal ("3.8 sets") -- every set count this panel shows goes through this,
    never a literal `t.num(round(x, 1), 1)` call that forced one decimal even on a whole number.

    BODY-MUSCULO-FOCO-2 (defect 5): deciding "whole or fractional" off the ROUNDED value alone
    used to also catch a true positive average under 0.05, which rounds to 0.0 at one decimal and
    then reads as "a whole number, zero" -- printing the bare "0" a real, if tiny, average never
    earned. Zero is checked on `x` itself first (a true 0 still prints "0"); every other value that
    rounds to a whole number at one decimal (13.96 -> 14, the existing contract) still prints with
    no decimal; anything else -- including a value that rounds to 0.0 while x is not 0 -- keeps its
    one decimal, so a real weekly average between 0 and 1 reads as "0.7", never "0"."""
    if x == 0:
        return t.num(0, 0)
    v = round(x, 1)
    if v == int(v) and v != 0:
        return t.num(v, 0)
    return t.num(v, 1)


def _dias_desde_mostrar(ultima: str | None, d: date) -> int | None:
    """BODY-MUSCULO-FOCO-1: "last trained" reads off `ultima` (the last day the 8-week history
    span saw an effective set), not `estado.dias_desde_ultima` -- that field is always None for a
    30/90-day window (musculo.compute_ventana's own contract), while `ultima` is window-
    independent, so "last trained" stays honest at every window the figure can show."""
    if ultima is None:
        return None
    return (d - date.fromisoformat(ultima)).days


def _ultima_valor(t, dias: int | None) -> str | None:
    if dias is None:
        return None
    if dias == 0:
        return t("musculo.detalle.ultima.hoy")
    if dias == 1:
        return t("musculo.detalle.ultima.ayer")
    return t("musculo.detalle.ultima.dias", n=dias)


def _parte_dia(t, hora: int) -> str:
    if 5 <= hora < 12:
        return t("musculo.detalle.parte.manana")
    if 12 <= hora < 18:
        return t("musculo.detalle.parte.tarde")
    return t("musculo.detalle.parte.noche")


def _dia_y_parte(t, momento: datetime) -> tuple[str, str]:
    return capitalizar(t("date.days")[momento.weekday()]), _parte_dia(t, momento.hour)


def _veredicto_texto(t, veredicto: dict) -> str:
    """BODY-MUSCULO-FOCO-2 (defect 2): the verdict is the one place recovery is said now that the
    Recovery tile is gone. `solo_suave` only ever reads once the 48h window has passed (`_veredicto`
    never gives this code while still inside it), so its own text folds that in directly -- the
    tile's own "Ready" had nothing left unsaid for any other code (`listo`/`sin_lectura` never
    carried a recovery date at all, and `descansar_hasta` already names the day and part of day
    below, the SAME fact the tile would have repeated)."""
    codigo = veredicto["codigo"]
    if codigo == "listo":
        return t("musculo.detalle.veredicto.listo")
    if codigo == "sin_lectura":
        return t("musculo.detalle.veredicto.sin_lectura")
    if codigo == "solo_suave":
        return t("musculo.detalle.veredicto.solo_suave")
    dia_nombre, parte = _dia_y_parte(t, datetime.fromisoformat(veredicto["desde"]))
    return t("musculo.detalle.veredicto.descansar_hasta", dia=dia_nombre, parte=parte)


def _tile_semana(t, dias: int, e: dict) -> dict:
    """BODY-MUSCULO-FOCO-1-M: the tile's own title now says WHICH window `e["series"]` was counted
    over -- "Last 7 days" at dias==7, "Weekly average" at 30/90 (the SAME window
    `musculo.compute_ventana` reads for that `dias`), never the bare "This week" a rolling window
    never actually is."""
    titulo = t("musculo.detalle.tile.titulo_semana") if dias == 7 else t("musculo.detalle.tile.titulo_promedio")
    objetivo = e["objetivo_series"] if e["objetivo_series"] is not None else e["base_semanal"]
    series_txt = _num_series(t, e["series"])
    if objetivo is None:
        return {"titulo": titulo, "texto": t("musculo.detalle.tile.semana_sola", series=series_txt), "pct": None}
    objetivo_txt = _num_series(t, objetivo)
    pct = max(0.0, min(1.0, e["series"] / objetivo)) if objetivo else 0.0
    return {"titulo": titulo,
            "texto": t("musculo.detalle.tile.semana_con_objetivo", series=series_txt, objetivo=objetivo_txt),
            "pct": pct}


def _tile_ultima(t, ultima: str | None, dias_desde: int | None) -> dict:
    if ultima is None:
        return {"etiqueta": t("musculo.detalle.nunca"), "fecha": None}
    valor = _ultima_valor(t, dias_desde)
    return {"etiqueta": capitalizar(valor), "fecha": comun._short_date(t, date.fromisoformat(ultima))}


def _volumen_ctx(t, dias: int, volumen: dict | None) -> dict | None:
    """BODY-MUSCULO-FOCO-1-M: the SAME window as the tile -- `volumen["ventana"]` is already
    the last `dias` days' own total (dias==7) or weekly average over that window (30/90),
    musculo_detalle._volumen's own split. BODY-MUSCULO-FOCO-2: the 4-week average now reads the
    same rolling 28 days ending today `_historia`'s own bars carry, never the Monday-start
    calendar weeks a rolling window could disagree with."""
    if volumen is None:
        return None
    ventana_txt = t("musculo.detalle.volumen_kg", n=t.num(round(volumen["ventana"])))
    promedio_txt = t("musculo.detalle.volumen_kg", n=t.num(round(volumen["promedio4"])))
    if dias == 7:
        texto = t("musculo.detalle.volumen_texto.semana", ventana=ventana_txt, promedio=promedio_txt)
    else:
        texto = t("musculo.detalle.volumen_texto.promedio", ventana=ventana_txt, promedio=promedio_txt, dias=dias)
    return {"texto": texto}


def _tendencia_texto(t, tendencia: dict) -> str:
    palabra = tendencia["palabra"]
    if palabra == "estable":
        return t("musculo.detalle.tendencia.estable")
    if tendencia["cambio_pct"] is None:
        return t("musculo.detalle.tendencia.sube_sin_base")
    pct = t.num(round(abs(tendencia["cambio_pct"])))
    if palabra == "sube":
        return t("musculo.detalle.tendencia.sube", pct=pct)
    return t("musculo.detalle.tendencia.baja", pct=pct)


def _historia_svg(aria: str, t, semanas4: list[dict], objetivo: float | None, base_tipo: str,
                   color: tuple[int, int, int] | None) -> str:
    """The 4-week bar chart (BODY-MUSCULO-FOCO-1, desk review 7 Dec item 6) -- the current week's
    own bar carries `data-rgb` (giro.js paints it the state colour, the SAME pattern the chip
    already uses), the three earlier ones stay the existing `.c-other` muted token. The block
    target, when one exists, is a dashed reference line labelled "goal {n}"/"baseline {n}" at its
    right end (`base_tipo` says which) -- `.chart-svg`/`.stroke-muted`/`.c-other` are reused byte
    for byte from body/rutas/tendencias.py's own racha chart, never a second copy of the look.

    BODY-MUSCULO-FOCO-2: these bars are rolling 7-day buckets ending at `dia` (`_historia`'s own
    shape), the SAME window the tile and the volume line above read -- the Monday-start calendar
    weeks FOCO-1-M's own fix papered over (a set logged the Sunday before used to count toward the
    rolling 7 days but not toward that still-mostly-empty calendar week) are gone, replaced at the
    source rather than labelled around. The last bar's own label, in the `_HISTORIA_LABEL_H` row
    this SVG already reserved below the bars, goes back to a plain "Last 7 days": every bucket here
    is now a full 7 days, so no bar is ever partial."""
    n = len(semanas4)
    tope = max([s["series"] for s in semanas4] + ([objetivo] if objetivo else []) + [1])
    top, h = _HISTORIA_TOP, _HISTORIA_PLOT_H
    base_y = top + h
    bw = _HISTORIA_WIDTH / n
    bar_w = max(bw - 10, 1)
    partes = []
    for i, s in enumerate(semanas4):
        x0 = i * bw + (bw - bar_w) / 2
        alto = (s["series"] / tope) * h
        if alto > 0:
            es_actual = i == n - 1
            if es_actual and color:
                attrs = f' data-rgb="{",".join(str(c) for c in color)}"'
            else:
                attrs = ' class="c-other"'
            partes.append(f'<rect x="{x0:.1f}" y="{base_y - alto:.1f}" width="{bar_w:.1f}" height="{alto:.1f}"'
                          f'{attrs}/>')
        valor_txt = html.escape(_num_series(t, s["series"]))
        partes.append(f'<text x="{x0 + bar_w / 2:.1f}" y="{top - 5}" text-anchor="middle" '
                      f'class="musculo-historia-etiqueta">{valor_txt}</text>')
        if i == n - 1:
            actual_txt = html.escape(t("musculo.detalle.historia.semana_actual"))
            partes.append(f'<text x="{x0 + bar_w / 2:.1f}" y="{base_y + _HISTORIA_LABEL_H - 2:.1f}" '
                          f'text-anchor="middle" '
                          f'class="musculo-historia-etiqueta musculo-historia-etiqueta-muted">{actual_txt}</text>')
    if objetivo:
        y_obj = base_y - (objetivo / tope) * h
        partes.append(f'<line x1="0" y1="{y_obj:.1f}" x2="{_HISTORIA_WIDTH - 2}" y2="{y_obj:.1f}" '
                      f'class="stroke-muted" stroke-width="1.2" stroke-dasharray="4 4" '
                      f'vector-effect="non-scaling-stroke"/>')
        clave = "musculo.detalle.historia.meta_label" if base_tipo == "meta" else "musculo.detalle.historia.base_label"
        etiqueta = html.escape(t(clave, n=_num_series(t, objetivo)))
        partes.append(f'<text x="{_HISTORIA_WIDTH}" y="{y_obj - 3:.1f}" text-anchor="end" '
                      f'class="musculo-historia-etiqueta musculo-historia-etiqueta-muted">{etiqueta}</text>')
    full_h = base_y + _HISTORIA_LABEL_H
    return (f'<svg viewBox="0 0 {_HISTORIA_WIDTH} {full_h:.1f}" width="100%" height="{full_h:.1f}" role="img" '
            f'aria-label="{html.escape(aria)}" class="chart-svg musculo-historia-svg">{"".join(partes)}</svg>')


def _ejercicio_ctx(t, e: dict) -> dict:
    ultima = (comun._short_date(t, date.fromisoformat(e["ultima_vez"])) if e["ultima_vez"] else None)
    return {"clave": e["clave"], "ultima_vez_texto": ultima}


def _grupo_nombre(t, g: str) -> str:
    if g == "empuje":
        return t("musculo.grupo.empuje")
    if g == "tiron":
        return t("musculo.grupo.tiron")
    if g == "core":
        return t("musculo.grupo.core")
    return t("musculo.grupo.piernas")


def _sugerencia_ctx(t, s: dict) -> dict:
    """BODY-MUSCULO-FOCO-1: one main line + one muted detail line per suggestion code -- every
    `t()` call here is a literal per branch, never a key built from `s["codigo"]` at runtime.
    BODY-MUSCULO-FOCO-2 (defect 3): no code carries a chip any more -- `dia_turno`'s own detail
    line already names the day and says it has no night shift, so the stray "shifts" chip repeated
    a fact the sentence already stated."""
    codigo = s["codigo"]
    if codigo == "sumar_series":
        titulo = t("musculo.detalle.sug.sumar_series.titulo")
        detalle = (t("musculo.detalle.sug.sumar_series.detalle_con", faltan=t.num(s["faltan"]))
                   if "faltan" in s else t("musculo.detalle.sug.sumar_series.detalle_sin"))
    elif codigo == "bajar_a":
        titulo = t("musculo.detalle.sug.bajar_a.titulo")
        detalle = (t("musculo.detalle.sug.bajar_a.detalle_con", objetivo=_num_series(t, s["objetivo"]))
                   if "objetivo" in s else t("musculo.detalle.sug.bajar_a.detalle_sin"))
    elif codigo == "entrenar_otro":
        titulo = t("musculo.detalle.sug.entrenar_otro.titulo")
        grupos_txt = ", ".join(_grupo_nombre(t, g) for g in s["grupos"])
        detalle = t("musculo.detalle.sug.entrenar_otro.detalle", grupos=grupos_txt)
    elif codigo == "mantener":
        titulo = t("musculo.detalle.sug.mantener.titulo")
        detalle = (t("musculo.detalle.sug.mantener.detalle_con", faltan=t.num(s["faltan"]))
                   if "faltan" in s else t("musculo.detalle.sug.mantener.detalle_sin"))
    elif codigo == "ejercicio_olvidado":
        titulo = t("musculo.detalle.sug.ejercicio_olvidado.titulo")
        ejercicio_txt = t("musculo.ejercicio." + s["clave"])
        detalle = (t("musculo.detalle.sug.ejercicio_olvidado.detalle_con", ejercicio=ejercicio_txt, dias=s["dias"])
                   if "dias" in s
                   else t("musculo.detalle.sug.ejercicio_olvidado.detalle_sin", ejercicio=ejercicio_txt))
    elif codigo == "dia_turno":
        titulo = t("musculo.detalle.sug.dia_turno.titulo")
        detalle = t("musculo.detalle.sug.dia_turno.detalle",
                    dia=comun._short_date(t, date.fromisoformat(s["dia"])))
    elif codigo == "estiramiento":
        titulo = t("musculo.detalle.sug.estiramiento.titulo")
        detalle = t("musculo.detalle.sug.estiramiento.detalle",
                    estiramiento=t("musculo.estiramiento." + s["clave"]))
    elif codigo == "empezar":
        titulo = t("musculo.detalle.sug.empezar.titulo")
        a_txt = t("musculo.ejercicio." + s["a"])
        detalle = (t("musculo.detalle.sug.empezar.detalle_dos", a=a_txt, b=t("musculo.ejercicio." + s["b"]))
                   if "b" in s else t("musculo.detalle.sug.empezar.detalle_uno", a=a_txt))
    else:  # "registrar" -- the only code a sin_lectura state ever sends, alone.
        titulo = t("musculo.detalle.sug.registrar.titulo")
        detalle = t("musculo.detalle.sug.registrar.detalle")
    return {"titulo": titulo, "detalle": detalle}


@router.get("/cuerpo/musculo/{region}")
@comun._cierra_conexion
def musculo_detalle_fragmento(region: str, dias: int = 7, dia: str | None = None,
                               person_id: int = Depends(identity.current_person_id)):
    conn, person, t = comun._ctx(person_id)
    if dias not in _VENTANAS:
        raise HTTPException(404)
    if dia is not None:
        try:
            date.fromisoformat(dia)
        except ValueError:
            raise HTTPException(404)
    else:
        dia = fechas.hoy_local(person).isoformat()
    datos = musculo_detalle.detalle(conn, person_id, region, dia, dias)
    if datos is None:
        raise HTTPException(404)

    d = date.fromisoformat(dia)
    nombre = giro.etiquetas_regiones(t)[region]
    estado_texto = giro.etiquetas_estado(t)[datos["estado"]["estado"]]
    color = giro.COLORES.get(datos["estado"]["estado"])
    dias_desde_mostrar = _dias_desde_mostrar(datos["ultima"], d)
    veredicto_texto = _veredicto_texto(t, datos["veredicto"])

    semanas4 = datos["semanas4"]
    historia_vacia = datos["historia"]["objetivo"] is None and not any(s["series"] for s in semanas4)
    historia_svg = None if historia_vacia else _historia_svg(
        t("musculo.detalle.historia_titulo"), t, semanas4, datos["historia"]["objetivo"],
        datos["estado"]["base_tipo"], color)
    tendencia_texto = _tendencia_texto(t, datos["tendencia"])

    ejercicios = [_ejercicio_ctx(t, e) for e in datos["ejercicios"]]
    estiramientos = datos["estiramientos"]
    sugerencias = [_sugerencia_ctx(t, s) for s in datos["sugerencias"]]

    return comun._render(
        "_musculo_detalle.html", t=t, nombre=nombre, estado_texto=estado_texto, color=color,
        veredicto_texto=veredicto_texto,
        tile_semana=_tile_semana(t, dias, datos["estado"]),
        tile_ultima=_tile_ultima(t, datos["ultima"], dias_desde_mostrar),
        volumen=_volumen_ctx(t, dias, datos["volumen"]),
        historia_svg=historia_svg, tendencia_texto=tendencia_texto,
        ejercicios=ejercicios, ejercicios_nunca=datos["nunca_entrenado"],
        estiramientos=estiramientos, sugerencias=sugerencias,
    )
