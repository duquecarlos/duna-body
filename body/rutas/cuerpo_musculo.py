"""The muscle detail pop-up's own route (BODY-MUSCULO-DETALLE-1): a read-only HTML fragment over
body/musculo_detalle.py's data, opened by a tap on the figure (body/static/giro.js).
"""
from __future__ import annotations

import html
from datetime import date

from fastapi import APIRouter, Depends, HTTPException

from .. import fechas, giro, identity, musculo_detalle
from . import comun

router = APIRouter()

_VENTANAS = (7, 30, 90)

_HISTORIA_WIDTH = 313
_HISTORIA_TOP = 4
_HISTORIA_PLOT_H = 70
_HISTORIA_LABEL_H = 10


def _frase_estado(t, dias: int, e: dict) -> str:
    """Ruling 4's state sentence («12 series esta semana · tu base 9»), one literal t() call per
    branch -- never a key built at runtime (tests/test_i18n_paridad.py's dynamic-prefix guard)."""
    if e["estado"] == "sin_datos":
        return t("musculo.detalle.frase.sin_datos")
    series_txt = t.num(round(e["series"], 1), 1)
    semana = dias == 7
    if e["objetivo_series"] is not None:
        objetivo_txt = t.num(round(e["objetivo_series"], 1), 1)
        return (t("musculo.detalle.frase.semana.meta", series=series_txt, objetivo=objetivo_txt) if semana
                else t("musculo.detalle.frase.promedio.meta", series=series_txt, objetivo=objetivo_txt))
    if e["base_semanal"] is not None:
        base_txt = t.num(round(e["base_semanal"], 1), 1)
        return (t("musculo.detalle.frase.semana.base", series=series_txt, base=base_txt) if semana
                else t("musculo.detalle.frase.promedio.base", series=series_txt, base=base_txt))
    return (t("musculo.detalle.frase.semana.sola", series=series_txt) if semana
            else t("musculo.detalle.frase.promedio.sola", series=series_txt))


def _historia_svg(aria: str, historia: dict) -> str:
    """The 8-week bar chart (ruling 4) -- bars in the existing --muted token (`.c-other`, already
    used by body.css's other small charts), the block target as a dashed reference line
    (`.stroke-muted`) when one exists. Both classes, and `.chart-svg`, are reused byte for byte
    from body/rutas/tendencias.py's own racha chart, never a second copy of the same look."""
    semanas = historia["semanas"]
    n = len(semanas)
    objetivo = historia["objetivo"]
    tope = max([s["series"] for s in semanas] + ([objetivo] if objetivo else []) + [1])
    top, h = _HISTORIA_TOP, _HISTORIA_PLOT_H
    base_y = top + h
    bw = _HISTORIA_WIDTH / n
    bar_w = max(bw - 3, 1)
    partes = []
    for i, s in enumerate(semanas):
        alto = (s["series"] / tope) * h
        if alto > 0:
            x0 = i * bw + (bw - bar_w) / 2
            partes.append(f'<rect x="{x0:.1f}" y="{base_y - alto:.1f}" width="{bar_w:.1f}" height="{alto:.1f}" '
                          f'class="c-other"/>')
    if objetivo:
        y_obj = base_y - (objetivo / tope) * h
        partes.append(f'<line x1="0" y1="{y_obj:.1f}" x2="{_HISTORIA_WIDTH}" y2="{y_obj:.1f}" class="stroke-muted" '
                      f'stroke-width="1.2" stroke-dasharray="4 4" vector-effect="non-scaling-stroke"/>')
    full_h = base_y + _HISTORIA_LABEL_H
    return (f'<svg viewBox="0 0 {_HISTORIA_WIDTH} {full_h:.1f}" width="100%" height="{full_h:.1f}" role="img" '
            f'aria-label="{html.escape(aria)}" class="chart-svg musculo-historia-svg">{"".join(partes)}</svg>')


def _ejercicio_ctx(t, e: dict) -> dict:
    ultima = (comun._short_date(t, date.fromisoformat(e["ultima_vez"])) if e["ultima_vez"] else None)
    return {"clave": e["clave"], "ultima_vez_texto": ultima}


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

    nombre = giro.etiquetas_regiones(t)[region]
    estado_texto = giro.etiquetas_estado(t)[datos["estado"]["estado"]]
    color = giro.COLORES.get(datos["estado"]["estado"])
    frase = _frase_estado(t, dias, datos["estado"])
    historia = datos["historia"]
    historia_vacia = historia["objetivo"] is None and not any(s["series"] for s in historia["semanas"])
    historia_svg = None if historia_vacia else _historia_svg(t("musculo.detalle.historia_titulo"), historia)
    ejercicios = [_ejercicio_ctx(t, e) for e in datos["ejercicios"]]
    estiramientos = datos["estiramientos"]
    sugerencia_texto = t("musculo.sugerencia." + datos["sugerencia"])

    return comun._render(
        "_musculo_detalle.html", t=t, nombre=nombre, estado_texto=estado_texto, color=color, frase=frase,
        historia_svg=historia_svg, ejercicios=ejercicios, estiramientos=estiramientos,
        sugerencia_texto=sugerencia_texto,
    )
