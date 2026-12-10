"""Hoy's own image spin (BODY-CUERPO-SPIN-HOY-1), ported from Carlos's approved mock
(research/avatar-3d-mock/index.html v10). The figure is 16 painted views, 22.5 degrees apart, in
six layers (muscles, skeleton, heart, lungs, nerves, skin) -- art files under body/static/giro/,
copied in by this slice from design/giro/ (BODY-ARTE-FUERA-DEL-REPO-1). Pure data and pure
functions only: no database read, no request, no template. body/rutas/hoy.py is the one caller
that passes in body.musculo.compute's own result (already computed once there), never a second
read of it; body/rutas/turnos.py and body/rutas/tendencias.py are callers too (BODY-GIRO-SOLO-3D-2,
once the spin became every screen's own figure), each through body/rutas/comun.py's
`giro_ctx_base`, restricted to the few layers their own retired 2D figure ever showed, with no
estados/objetivo/lesion of their own -- that shape is Hoy's alone.

Only the muscle layer is ever tinted (ruling 5); the other five layers render plain.
"""
from __future__ import annotations

from . import anatomia, profile
from .i18n import T

N_VISTAS = 16

# The mock's own `REGION` array, index 0 kept as None exactly as the mock keeps it (a mask pixel's
# grey value, divided by 10, is the index into this list -- research/avatar-giro/regiones_render.py
# writes the masks this way, research/avatar-giro/regiones_ajustar.py fits them to each frame).
# Index 0 names no muscle at all.
# BODY-CUERPO-GIRO-MASCARAS-1: frames 00/02/14 have their abdomen snapped to the painted blocks
# (research/avatar-giro/regiones_pintura.py); 01/15/03/13 have it carried onto their frame by
# optical flow from those (research/avatar-giro/regiones_flujo.py) -- the model's own geometric
# box, with no rectus abdominis, used to paint the abdomen as a straight-edged rectangle, landing
# on the painted obliques (the flank) on every one of those turned frames.
# BODY-CUERPO-GIRO-HUECOS-1: all sixteen masks have their holes and uncovered painted muscle
# filled, islands cleared by a majority filter and the abdomen made solid, and frames 01/15 take
# the front's abdomen by optical flow (research/avatar-giro/regiones_huecos.py).
# BODY-GIRO-MASCARAS-LADOS-1: views 01-15's own masks are replaced wholesale -- the desk repainted
# each of those views as a flat colour map (one solid colour per muscle, no shading) and the
# orchestrator's own research/avatar-giro/mapa in the dev-protocol repository turns each of the
# eight painted maps into the mask for its view, so the mask border now follows the painted muscle
# edge directly instead of drifting from it (measured 10-31% of a mask border more than 6px from a
# painted edge before this slice, 1.4-7.4% after).
# BODY-GIRO-FRENTE-1: frame 00 now comes from a painted colour map too -- the desk's own
# research/avatar-giro/mapa/salida/mapa-000.png, fitted and closed by aplicar_mapa.py and then
# frente.py the same way regiones_render.py/regiones_ajustar.py turn each of views 01-15's own
# maps into a mask -- so all sixteen masks are made the same way now. Before this slice 00 kept
# the old geometric-fit history above, which coloured an inner-thigh strip and two knee patches
# isquios (not visible from the front) instead of aductores, jumping colour as the figure turned
# past 00.
GIRO_REGIONES: tuple[str | None, ...] = (
    None, "pecho", "hombros", "deltoides_post", "biceps", "triceps", "antebrazos", "abdomen",
    "oblicuos", "trapecio", "cuello", "espalda_alta", "dorsales", "lumbares", "gluteos",
    "cuadriceps", "aductores", "isquios", "gemelos", "tibiales",
)

# BODY-MUSCULO-19-1 ruling 2: every one of GIRO_REGIONES' 19 muscles is now a `body.musculo.compute`
# region -- the same `anatomia.REGIONES` muscle claves, read from there rather than retyped (ruling
# 5 / ruling 9). Before this slice only 10 of the 19 were tracked and the other 9 always read
# "no_medido" below; nothing returns that word for a muscle any more (it stays in the vocabulary --
# ColoresTest/EtiquetasTest still carry it -- for a muscle a future model version might drop).
_MODELADAS: frozenset[str] = frozenset(r["clave"] for r in anatomia.REGIONES if r["tipo"] == "musculo")

# The six layers, file-prefix order -- the muscle layer's own file/data-capa prefix is "giro" (the
# mock's own choice, kept), not "musculos"; the i18n key suffix for its label is "musculos" (ruling 7).
CAPAS: tuple[str, ...] = ("giro", "esqueleto", "corazon", "pulmones", "nervios", "piel")
_CAPA_CLAVE_I18N: dict[str, str] = {
    "giro": "musculos", "esqueleto": "esqueleto", "corazon": "corazon", "pulmones": "pulmones",
    "nervios": "nervios", "piel": "piel",
}

# The mock's own `ESTADO` rgb values (ruling 5), plus `no_medido` -- both untinted, same as
# `sin_datos` (a region with no colour draws plain, same as a layer that is never tinted at all).
# BODY-DESPENSA-PULIDO-1 ruling 4: `historial_corto` untinted too -- no comparison means no
# judgement, so it draws exactly as quiet as `sin_datos`, never a colour of its own.
COLORES: dict[str, tuple[int, int, int] | None] = {
    "en_rango": (120, 190, 120),
    "recuperando": (120, 165, 230),
    "subentrenado": (240, 200, 110),
    "sobrecargado": (235, 120, 100),
    "sin_datos": None,
    "historial_corto": None,
    "no_medido": None,
}

# Ruling 4's three jump views -- the mock's own data-ir frame indices.
VISTAS_SALTO: tuple[tuple[str, int], ...] = (("frente", 0), ("lado", 4), ("espalda", 8))

# aria-valuetext per frame (0-15): each frame names the nearest of the three jump views above, by
# circular distance -- "lado" covers both the mock's left and right thirds, since ruling 7 gives
# this slice only one word for "side" (never the mock's own per-frame English sentences, which
# ruling 7 does not approve). Computed once, not hand-typed, so N_VISTAS staying 16 is the only
# thing that could ever change it.
_CARDINAL_INDICES: tuple[int, ...] = tuple(i for _, i in VISTAS_SALTO) + (12,)
_CARDINAL_NOMBRE: dict[int, str] = {0: "frente", 4: "lado", 8: "espalda", 12: "lado"}


def _vista_mas_cercana(indice: int) -> str:
    mejor = min(_CARDINAL_INDICES, key=lambda c: min(abs(indice - c), N_VISTAS - abs(indice - c)))
    return _CARDINAL_NOMBRE[mejor]


def construir_estados(estados_modelo: dict[str, str]) -> dict[str, str]:
    """Ruling 5: one state per GIRO_REGIONES muscle (18 of them -- index 0 is skipped, it names
    none) -- musculo.compute's own word for each (`estados_modelo`, the SAME dict body/rutas/hoy.py
    already built once for the 2D view, never a second `musculo.compute` call). BODY-MUSCULO-19-1:
    every GIRO_REGIONES muscle is now in `_MODELADAS`, so "no_medido" never fires in practice any
    more -- it stays below for a muscle a future model version might drop from tracking, the same
    reason COLORES/ColoresTest/EtiquetasTest still carry the word."""
    return {clave: (estados_modelo.get(clave, "sin_datos") if clave in _MODELADAS else "no_medido")
            for clave in GIRO_REGIONES if clave is not None}


# BODY-REDISENO-2-METAS ruling 2: the Goals screen's own figure is lit by the active training
# block's weekly per-muscle targets (horizonte.series_por_musculo_semana's own `estado`:
# corto/en_meta/pasado), never a second painted-state vocabulary -- mapped onto three of giro's
# own four painted states (ruling 2's own words: "on target, short, recovering"; `sobrecargado`
# stays unused here, the same way the mock's own legend names only these three). `corto` is
# literally "short" and lands on `subentrenado` (COLORES' amber, the mock's own amber "short"
# swatch); `pasado` (this week's sets already past the target) lands on `recuperando` (COLORES'
# blue, the mock's own blue "recovering" swatch) -- there being no fourth word left for it once
# "short" and "on target" are taken, and a region already past its target this early needs rest,
# not more work, the same idea `recuperando` already carries for musculo.compute. ONE table, no
# new colour (shared ruling A).
_ESTADO_MUSCULO_SEMANA: dict[str, str] = {
    "corto": "subentrenado", "en_meta": "en_rango", "pasado": "recuperando",
}


def estados_desde_series_musculo(filas: list[dict]) -> dict[str, str]:
    """`horizonte.series_por_musculo_semana`'s own rows -> a `construir_estados`-ready
    `estados_modelo` dict. A region the block sets no target for is simply absent here, so
    `construir_estados` reads it as `sin_datos` -- unlit (ruling 2's "regions the block sets no
    target for stay unlit")."""
    return {f["region"]: _ESTADO_MUSCULO_SEMANA[f["estado"]] for f in filas}


def nombre_cuadro(capa: str, indice: int) -> str:
    return f"{capa}-{indice:02d}.webp"


def nombre_mascara(indice: int) -> str:
    return f"giro-regiones-{indice:02d}.png"


# BODY-GIRO-SISTEMAS-1 ruling 1: the four lit systems -- each its own 16-mask set, loaded lazily
# exactly like a layer's frames (on that layer's first choice, never before). "piel" carries no
# mask and no model: ruling 2's own word, "never lit".
CAPAS_SISTEMA: tuple[str, ...] = ("corazon", "pulmones", "esqueleto", "nervios")


def nombre_mascara_sistema(capa: str, indice: int) -> str:
    return f"{capa}-mascara-{indice:02d}.png"


# BODY-GIRO-IMAGENES-1 ruling 0/2: the four painted muscle states -- COLORES' own tinted subset,
# the three untinted words (sin_datos/historial_corto/no_medido) keep the plain code tint, no
# painted frame of their own. The 128-entry manifest below is built from this tuple, CAPAS_SISTEMA
# and N_VISTAS -- data, never 128 literal lines.
ESTADOS_PINTADOS: tuple[str, ...] = ("en_rango", "recuperando", "subentrenado", "sobrecargado")


def nombre_imagen_estado(capa: str, estado: str, indice: int) -> str:
    """The painted state image's own path under body/static/giro/estado/ -- a muscle frame
    (`musculo-<estado>-NN.webp`) for "giro" (the muscle layer's own file prefix, CAPAS[0]), a vivid
    system painting (`sistema-<clave>-alto-NN.webp`) for one of CAPAS_SISTEMA (its only state is
    "alto", the one this slice's manifest ever asks for)."""
    nombre = "musculo" if capa == "giro" else f"sistema-{capa}"
    return f"estado/{nombre}-{estado}-{indice:02d}.webp"


# ruling 0/2: the render seam's own manifest -- (capa, estado, vista) -> the painted frame's path,
# reaching the page as one flat blob (comun.giro_ctx_base's `rutas_imagenes_estado`), keyed
# "capa|estado|NN" there since a tuple cannot be a JSON object key. 128 entries: the muscle layer's
# 4 painted states x 16 views, plus each of the 4 systems' own "alto" x 16 views.
IMAGENES_ESTADO: dict[tuple[str, str, int], str] = {
    **{("giro", estado, i): nombre_imagen_estado("giro", estado, i)
       for estado in ESTADOS_PINTADOS for i in range(N_VISTAS)},
    **{(capa, "alto", i): nombre_imagen_estado(capa, "alto", i)
       for capa in CAPAS_SISTEMA for i in range(N_VISTAS)},
}


def etiquetas_regiones(t: T) -> dict[str, str]:
    """Ruling 7: reuse the existing `cuerpo.grupo.<clave>` keys for the 10 muscles the 2D caption
    already names; the other 9 get this slice's own new `cuerpo.giro.region.<clave>` keys. Every
    call here passes a literal string straight to `t(...)` (tests/test_i18n_paridad.py's dynamic-
    prefix guard needs each one typed out, not built from `clave` at runtime)."""
    return {
        "pecho": t("cuerpo.grupo.pecho"),
        "hombros": t("cuerpo.grupo.hombros"),
        "deltoides_post": t("cuerpo.grupo.deltoides_post"),
        "biceps": t("cuerpo.grupo.biceps"),
        "triceps": t("cuerpo.giro.region.triceps"),
        "antebrazos": t("cuerpo.giro.region.antebrazos"),
        "abdomen": t("cuerpo.grupo.abdomen"),
        "oblicuos": t("cuerpo.giro.region.oblicuos"),
        "trapecio": t("cuerpo.giro.region.trapecio"),
        "cuello": t("cuerpo.giro.region.cuello"),
        "espalda_alta": t("cuerpo.grupo.espalda_alta"),
        "dorsales": t("cuerpo.grupo.dorsales"),
        "lumbares": t("cuerpo.giro.region.lumbares"),
        "gluteos": t("cuerpo.grupo.gluteos"),
        "cuadriceps": t("cuerpo.grupo.cuadriceps"),
        "aductores": t("cuerpo.giro.region.aductores"),
        "isquios": t("cuerpo.grupo.isquios"),
        "gemelos": t("cuerpo.giro.region.gemelos"),
        "tibiales": t("cuerpo.giro.region.tibiales"),
    }


def etiquetas_estado(t: T) -> dict[str, str]:
    """Ruling 7's new state words -- the legend's and the tap line's own text, one literal `t()`
    call each, same reason as `etiquetas_regiones` above. BODY-DESPENSA-PULIDO-1 ruling 3 adds
    `historial_corto`, the same way."""
    return {
        "en_rango": t("cuerpo.giro.estado.en_rango"),
        "recuperando": t("cuerpo.giro.estado.recuperando"),
        "subentrenado": t("cuerpo.giro.estado.subentrenado"),
        "sobrecargado": t("cuerpo.giro.estado.sobrecargado"),
        "sin_datos": t("cuerpo.giro.estado.sin_datos"),
        "historial_corto": t("cuerpo.giro.estado.historial_corto"),
        "no_medido": t("cuerpo.giro.estado.no_medido"),
    }


def etiqueta_leyenda_lesion(t: T) -> str:
    """BODY-CUERPO-GIRO-LESION-1 ruling 3: the legend's own lesion entry, its `{n}` placeholder
    filled in by giro.js with the count of regions `lesion` names -- one literal t() call, same
    reason etiquetas_regiones above gives one per region."""
    return t("cuerpo.giro.leyenda.lesion")


def etiqueta_detalle_lesion(t: T) -> str:
    """ruling 3: the tap card's own second line for a region the person marked as injured."""
    return t("cuerpo.giro.detalle.lesion")


# BODY-GIRO-PERIODO-1 ruling 3: the periodo control's own three windows, Tendencias' own range
# words reused byte for byte (trends.r.7/30/90) -- never a new vocabulary for the same three days.
VENTANAS: tuple[int, ...] = (7, 30, 90)


def etiqueta_periodo_aria(t: T) -> str:
    """ruling 3: the periodo control's own group label -- a new key (the control itself is new)."""
    return t("cuerpo.giro.periodo.aria")


def etiqueta_periodo_caption(t: T) -> str:
    """ruling 3: the muted caption under the legend, its `{n}` placeholder filled in by giro.js
    with whichever window is showing -- the raw, unformatted template, same reason
    `cuerpo.giro.vista.angulo` is read raw for the dial's own angle text."""
    return t("cuerpo.giro.periodo.caption")


def etiquetas_capas(t: T) -> dict[str, str]:
    return {
        "giro": t("cuerpo.giro.capa.musculos"),
        "esqueleto": t("cuerpo.giro.capa.esqueleto"),
        "corazon": t("cuerpo.giro.capa.corazon"),
        "pulmones": t("cuerpo.giro.capa.pulmones"),
        "nervios": t("cuerpo.giro.capa.nervios"),
        "piel": t("cuerpo.giro.capa.piel"),
    }


def etiqueta_vista(t: T, nombre: str) -> str:
    if nombre == "frente":
        return t("cuerpo.giro.vista.frente")
    if nombre == "lado":
        return t("cuerpo.giro.vista.lado")
    return t("cuerpo.giro.vista.espalda")


def vistas_texto(t: T) -> list[str]:
    """One aria-valuetext per of the 16 frames -- the JS slider reads this array by frame index,
    the same shape the mock's own `NOMBRES` array has, built from this slice's own 3 view words
    instead of the mock's 16 invented English sentences (ruling 7 approves no such text)."""
    return [etiqueta_vista(t, _vista_mas_cercana(i)) for i in range(N_VISTAS)]


# BODY-GIRO-SISTEMAS-1: the ONE place that calls t() for a body.sistemas result -- sistemas.py
# itself stays pure (no t(), the same contract body.musculo.py and body.esfuerzo_sesion.py keep).
# ruling 4's own three-way phrase (below/above/equal to usual) for a baseline-compared figure.
# BODY-TENDENCIAS-COHERENCIA-1 ruling 2: "equal to usual" no longer fires only once a rounded
# whole-unit diff reaches exactly 0 -- it reads `profile.es_igual`, the SAME "under 15% of the
# reference spread, or rounds to 0" rule the trend tile (body/rutas/tendencias.py's `_compare`)
# reads too, over the window's own reference spread (`r["resting"]["spread"]`, sistemas.py's own
# ruling-1 reference). Four literal functions, never one taking a runtime-built key -- the same
# reason anatomia.py's old `_alt()` gave: tests/test_i18n_paridad.py scans the SOURCE TEXT for a
# literal right after `t(`, so a key only known at a call site (never assembled from a variable)
# is the one shape its scanner can see.
def _comparacion_corazon_resting(t: T, diff: float, spread: float) -> str:
    if profile.es_igual(diff, spread):
        return t("sistemas.lectura.corazon.resting_igual")
    n = abs(round(diff))
    if diff < 0:
        return t("sistemas.lectura.corazon.resting_debajo", n=n)
    return t("sistemas.lectura.corazon.resting_encima", n=n)


def _comparacion_nervios_sueno(t: T, diff: float, spread: float) -> str:
    if profile.es_igual(diff, spread):
        return t("sistemas.lectura.nervios.sueno_igual")
    n = abs(round(diff))
    if diff < 0:
        return t("sistemas.lectura.nervios.sueno_debajo", n=n)
    return t("sistemas.lectura.nervios.sueno_encima", n=n)


def _comparacion_nervios_hrv(t: T, diff: float, spread: float) -> str:
    if profile.es_igual(diff, spread):
        return t("sistemas.lectura.nervios.hrv_igual")
    n = abs(round(diff))
    if diff < 0:
        return t("sistemas.lectura.nervios.hrv_debajo", n=n)
    return t("sistemas.lectura.nervios.hrv_encima", n=n)


def _comparacion_nervios_estres(t: T, diff: float, spread: float) -> str:
    if profile.es_igual(diff, spread):
        return t("sistemas.lectura.nervios.estres_igual")
    n = abs(round(diff))
    if diff < 0:
        return t("sistemas.lectura.nervios.estres_debajo", n=n)
    return t("sistemas.lectura.nervios.estres_encima", n=n)


# Same reasoning as the four comparison functions above -- a literal t() call per known capa,
# never `t(resultado["fuente_key"])` (a runtime dict value the scanner cannot see at all). Public
# (no leading underscore): comun.py's construir_sistemas_texto calls this directly, once per capa
# -- the source line is window-independent, unlike nivel/lectura (ruling 4 below).
def fuente_sistema(t: T, capa: str) -> str:
    if capa == "corazon":
        return t("sistemas.fuente.corazon")
    if capa == "pulmones":
        return t("sistemas.fuente.pulmones")
    if capa == "esqueleto":
        return t("sistemas.fuente.esqueleto")
    return t("sistemas.fuente.nervios")


def _lectura_corazon(t: T, r: dict) -> str | None:
    partes = []
    if r["zona"] is not None:
        partes.append(t("sistemas.lectura.corazon.zona", min=round(r["zona"]["minutos_semana"]),
                         ref=round(r["zona"]["referencia"])))
    if r["resting"] is not None:
        partes.append(_comparacion_corazon_resting(t, r["resting"]["diff"], r["resting"]["spread"]))
    return " · ".join(partes) if partes else None


def _lectura_pulmones(t: T, r: dict) -> str | None:
    partes = []
    if r["vo2"] is not None:
        cambio = round(r["vo2"]["cambio"], 1)
        if cambio == 0:
            partes.append(t("sistemas.lectura.pulmones.vo2_estable"))
        elif cambio > 0:
            partes.append(t("sistemas.lectura.pulmones.vo2_sube", n=abs(cambio)))
        else:
            partes.append(t("sistemas.lectura.pulmones.vo2_baja", n=abs(cambio)))
    if r["zona2"] is not None:
        partes.append(t("sistemas.lectura.pulmones.zona2", min=round(r["zona2"]["minutos_semana"]),
                         ref=round(r["zona2"]["referencia"])))
    return " · ".join(partes) if partes else None


def _lectura_esqueleto(t: T, r: dict) -> str:
    return " · ".join([
        t("sistemas.lectura.esqueleto.fuerza", n=round(r["fuerza"]["semanal"], 1),
          ref=round(r["fuerza"]["referencia"])),
        t("sistemas.lectura.esqueleto.impacto", n=round(r["impacto"]["semanal"], 1),
          ref=round(r["impacto"]["referencia"])),
    ])


def _lectura_nervios(t: T, r: dict) -> str | None:
    partes = []
    if r["sueno"] is not None:
        partes.append(_comparacion_nervios_sueno(t, r["sueno"]["diff"], r["sueno"]["spread"]))
    if r["hrv"] is not None:
        partes.append(_comparacion_nervios_hrv(t, r["hrv"]["diff"], r["hrv"]["spread"]))
    if r["estres"] is not None:
        partes.append(_comparacion_nervios_estres(t, r["estres"]["diff"], r["estres"]["spread"]))
    return " · ".join(partes) if partes else None


_LECTURA_FN = {"corazon": _lectura_corazon, "pulmones": _lectura_pulmones,
               "esqueleto": _lectura_esqueleto, "nervios": _lectura_nervios}


def lectura_sistema(t: T, resultado: dict) -> str | None:
    """ruling 4: one system's own one-line reading in the person's own numbers, None when
    `estado` is sin_datos -- giro.js treats a null `nivel` (sistemas.py's own result, passed
    through comun.py unchanged) as the single honest-gap signal, so this never carries a separate
    estado/lit_pct of its own (test_avatar3d.py's own flat-blob rule: every script tag comun.py
    hands the template is capa -> scalar, never capa -> {nested dict} -- that nesting is what
    produced a legitimate but indistinguishable-from-a-bug "}}" in rendered HTML)."""
    if resultado["estado"] == "sin_datos":
        return None
    return _LECTURA_FN[resultado["clave"]](t, resultado)


def sin_datos_texto(t: T, resultado: dict | None = None) -> str:
    """ruling 4: the honest-gap line a system with no level shows. BODY-GIRO-SISTEMAS-VENTANA-1
    ruling 2: when `resultado` (sistemas.py's own result for that system and window) carries
    `"motivo": "marcados"` -- the window stored enough days to clear its own floor but the
    person's own marked days (injury, illness) excluded enough of them -- this names that reason
    instead of blaming the watch; `resultado` omitted, None, or carrying any other motivo keeps
    the original window- and capa-independent line comun.py already reads once for the whole
    figure."""
    if resultado is not None and resultado.get("motivo") == "marcados":
        return t("sistemas.estado.sin_datos_marcados")
    return t("sistemas.estado.sin_datos")


def linea_piel(t: T) -> str:
    """ruling 2: piel is never lit -- its own honest line, distinct from a system's sin_datos
    (this is never measured at all, not merely empty this period)."""
    return t("sistemas.piel.linea")
