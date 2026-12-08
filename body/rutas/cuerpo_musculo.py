"""The muscle detail pop-up's own route (BODY-MUSCULO-DETALLE-1): a read-only HTML fragment over
body/musculo_detalle.py's data, opened by a tap on the figure (body/static/giro.js).

BODY-MUSCULO-FOCO-1 (ORCH-CARLOS-DELEGATES-TIER-1-1): Carlos, 7 Dec, dictated to the desk -- the
panel now opens with a verdict line ("can I train it today"), a last-trained/recovery/rolling-
window tile row, a volume row, a 4-week chart and a numbered "what to do next" list, built from
body/musculo_detalle.py's richer `detalle()` result. Every sentence is one literal `t()` call per
branch (tests/test_i18n_paridad.py's dynamic-prefix guard), the same discipline `_frase_estado`
already followed.

BODY-MUSCULO-FOCO-1-M: measured in a browser, the tile and the why-line were reading a rolling
window (`estado.series`) under the word "this week" while the chart's own last bar was a
Monday-start calendar week -- two different numbers under one word. Every figure here now names
its own window (`_num_series`/`_tile_semana`/`_volumen_ctx`/`_historia_svg`'s own last-bar label),
and two figures sharing a word share a window.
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
    never a literal `t.num(round(x, 1), 1)` call that forced one decimal even on a whole number."""
    v = round(x, 1)
    return t.num(v, 0 if v == int(v) else 1)


def _frase_estado(t, dias: int, e: dict, ultima_valor: str | None) -> str:
    """Ruling 4's state sentence («12 series en los últimos 7 días · tu base 9»), one literal t()
    call per branch -- never a key built at runtime (tests/test_i18n_paridad.py's dynamic-prefix
    guard). BODY-MUSCULO-FOCO-1: now also names when this region was last trained, when known
    (`ultima_valor`, already localized -- "hoy"/"ayer"/"hace {n} días"). BODY-MUSCULO-FOCO-1-M:
    the dias==7 branch now says WHICH window `series` is -- the last 7 days, a rolling window,
    never "this week" (a calendar week this reading never actually was)."""
    if e["estado"] == "sin_datos":
        base = t("musculo.detalle.frase.sin_datos")
    else:
        series_txt = _num_series(t, e["series"])
        semana = dias == 7
        if e["objetivo_series"] is not None:
            objetivo_txt = _num_series(t, e["objetivo_series"])
            base = (t("musculo.detalle.frase.semana.meta", series=series_txt, objetivo=objetivo_txt) if semana
                    else t("musculo.detalle.frase.promedio.meta", series=series_txt, objetivo=objetivo_txt))
        elif e["base_semanal"] is not None:
            base_txt = _num_series(t, e["base_semanal"])
            base = (t("musculo.detalle.frase.semana.base", series=series_txt, base=base_txt) if semana
                    else t("musculo.detalle.frase.promedio.base", series=series_txt, base=base_txt))
        else:
            base = (t("musculo.detalle.frase.semana.sola", series=series_txt) if semana
                    else t("musculo.detalle.frase.promedio.sola", series=series_txt))
    if ultima_valor is None:
        return base
    return base + " · " + t("musculo.detalle.ultima.entrenado", valor=ultima_valor)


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
    over -- "Last 7 days" at dias==7 (the same rolling window the why-line reads), "Weekly
    average" at 30/90 (the SAME window the why-line's own frase.promedio.* switch already names),
    never the bare "This week" a rolling window never actually is."""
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


def _tile_recuperacion(t, recuperacion: dict) -> dict:
    if recuperacion["lista"]:
        return {"etiqueta": t("musculo.detalle.recuperacion.listo_etiqueta"),
                "sub": t("musculo.detalle.recuperacion.ahora")}
    dia_nombre, parte = _dia_y_parte(t, datetime.fromisoformat(recuperacion["desde"]))
    return {"etiqueta": dia_nombre, "sub": parte}


def _volumen_ctx(t, dias: int, volumen: dict | None) -> dict | None:
    """BODY-MUSCULO-FOCO-1-M: the SAME window as the tile -- `volumen["ventana"]` is already
    the last `dias` days' own total (dias==7) or weekly average over that window (30/90),
    musculo_detalle._volumen's own split; the 4-week average stays the calendar weeks it always
    was, named as such."""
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

    BODY-MUSCULO-FOCO-1-M: these bars are Monday-start calendar weeks, same as ever -- but the
    tile/why-line/volume above read a ROLLING window instead, and the two can disagree the moment
    `dia` is not a Monday (a set logged the Sunday before counts toward the rolling 7 days but
    not toward this still-mostly-empty calendar week). The last bar's own label, in the
    `_HISTORIA_LABEL_H` row this SVG already reserved below the bars, says so: a partial week is
    never read as if it were a full one."""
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
    `t()` call here is a literal per branch, never a key built from `s["codigo"]` at runtime."""
    codigo = s["codigo"]
    chip = False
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
        chip = True
    elif codigo == "estiramiento":
        titulo = t("musculo.detalle.sug.estiramiento.titulo")
        detalle = t("musculo.detalle.sug.estiramiento.detalle",
                    estiramiento=t("musculo.estiramiento." + s["clave"]))
    else:  # "registrar" -- the only code a sin_lectura state ever sends, alone.
        titulo = t("musculo.detalle.sug.registrar.titulo")
        detalle = t("musculo.detalle.sug.registrar.detalle")
    return {"titulo": titulo, "detalle": detalle, "chip": chip}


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
    frase = _frase_estado(t, dias, datos["estado"], _ultima_valor(t, dias_desde_mostrar))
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
        "_musculo_detalle.html", t=t, nombre=nombre, estado_texto=estado_texto, color=color, frase=frase,
        veredicto_texto=veredicto_texto,
        tile_semana=_tile_semana(t, dias, datos["estado"]),
        tile_ultima=_tile_ultima(t, datos["ultima"], dias_desde_mostrar),
        tile_recuperacion=_tile_recuperacion(t, datos["recuperacion"]),
        volumen=_volumen_ctx(t, dias, datos["volumen"]),
        historia_svg=historia_svg, tendencia_texto=tendencia_texto,
        ejercicios=ejercicios, estiramientos=estiramientos, sugerencias=sugerencias,
    )
