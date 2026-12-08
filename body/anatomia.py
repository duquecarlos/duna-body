"""Body-view data (BODY-CUERPO-VISTA-1): the fixed map from a training exercise's categoria to the
glow groups it lights (ruling 2) -- data, never hand-placed per template, so a new category is a
change here, not in three templates.
BODY-GIRO-SISTEMAS-1 ruling 5: the 2D body views this module used to read from
body/static/anatomia/ (anclajes.json's VISTAS_POR_PANTALLA/BRILLOS, IMAGEN_POSE, VISTA_GRUPOS,
_alt(), regiones_estado(), contexto()) are gone -- the 3D spin (body/giro.py) is the only body
figure left anywhere in the app, and those assets and functions had no other reader.
"""
from __future__ import annotations

import re

from .i18n import T

# BODY-CUERPO-VISTA-1-M ruling 1: the one categoria vocabulary both training tools speak --
# `planear_entreno`'s exercise items and `registrar_entreno`'s series items alike
# (body/agente/herramientas.py). A value outside this tuple is refused at the door, never stored.
CATEGORIA_ENUM: tuple[str, ...] = (
    "pierna", "gluteo", "espalda", "pecho", "hombro", "brazo", "core", "cardio", "movilidad", "otro",
)


def normalizar_categoria(c: str) -> str:
    """BODY-MUSCULO-19-1 ruling 1: the ONE normalization a training exercise's own categoria goes
    through before any table lookup -- stripped, lower-cased, every run of spaces or hyphens
    folded to a single underscore, so Garmin's own `BENCH_PRESS` and a hand-typed "bench press"
    (or "bench-press") all read as the same `bench_press` key. Every reader of EJERCICIO_REGIONES/
    CATEGORIA_GRUPOS normalizes through this one function, never its own ad hoc `.strip().lower()`."""
    return re.sub(r"[-\s]+", "_", c.strip().lower())


# BODY-MUSCULO-19-1 ruling 1, version "ejercicio-regiones-v1": the ONE exercise/categoria -> muscle
# table, read by both the watch path (a set's own `garmin_category`, Garmin's FIT exercise
# category vocabulary, normalized through normalizar_categoria above) and the manual path (a
# person's own `person_category`, one of CATEGORIA_ENUM's ten words). Weight 1.0 = primary mover
# (one set counts one set for that region), 0.5 = secondary. A key present with an EMPTY map
# (cardio, run, warm_up, total_body, unknown, movilidad, otro) is known and deliberately lights
# nothing -- never guessed; CATEGORIA_GRUPOS below derives from this table (BODY-MUSCULO-INDIVIDUAL-
# 1-INV: before this table, a watch set's raw Garmin category was looked up directly against
# CATEGORIA_GRUPOS, keyed only by the ten CATEGORIA_ENUM words -- it never matched, so a watch
# strength set lit no muscle at all).
EJERCICIO_REGIONES: dict[str, dict[str, float]] = {
    # Garmin's own FIT exercise categories (exercises[].category, normalized).
    "bench_press": {"pecho": 1.0, "triceps": 0.5, "hombros": 0.5},
    "calf_raise": {"gemelos": 1.0},
    "carry": {"antebrazos": 1.0, "trapecio": 0.5, "abdomen": 0.5, "oblicuos": 0.5},
    "chop": {"oblicuos": 1.0, "abdomen": 0.5},
    "core": {"abdomen": 1.0, "oblicuos": 0.5},  # same key as Body's own "core" categoria -- one entry
    "crunch": {"abdomen": 1.0},
    "curl": {"biceps": 1.0, "antebrazos": 0.5},
    "deadlift": {"isquios": 1.0, "gluteos": 1.0, "lumbares": 1.0, "trapecio": 0.5, "antebrazos": 0.5},
    "flye": {"pecho": 1.0, "hombros": 0.5},
    "hip_raise": {"gluteos": 1.0, "isquios": 0.5},
    "hip_stability": {"gluteos": 1.0, "aductores": 0.5},
    "hip_swing": {"gluteos": 1.0, "isquios": 0.5, "lumbares": 0.5},
    "hyperextension": {"lumbares": 1.0, "gluteos": 0.5, "isquios": 0.5},
    "lateral_raise": {"hombros": 1.0},
    "leg_curl": {"isquios": 1.0},
    "leg_raise": {"abdomen": 1.0, "oblicuos": 0.5},
    "lunge": {"cuadriceps": 1.0, "gluteos": 1.0, "aductores": 0.5},
    "olympic_lift": {"cuadriceps": 1.0, "gluteos": 1.0, "trapecio": 1.0, "hombros": 0.5, "lumbares": 0.5},
    "plank": {"abdomen": 1.0, "oblicuos": 0.5},
    "plyo": {"cuadriceps": 1.0, "gemelos": 0.5, "gluteos": 0.5},
    "pull_up": {"dorsales": 1.0, "biceps": 0.5, "antebrazos": 0.5},
    "push_up": {"pecho": 1.0, "triceps": 0.5, "hombros": 0.5},
    "row": {"espalda_alta": 1.0, "dorsales": 1.0, "deltoides_post": 0.5, "biceps": 0.5},
    "shoulder_press": {"hombros": 1.0, "triceps": 0.5},
    "shoulder_stability": {"deltoides_post": 1.0, "hombros": 0.5},
    "shrug": {"trapecio": 1.0},
    "sit_up": {"abdomen": 1.0},
    "squat": {"cuadriceps": 1.0, "gluteos": 1.0, "aductores": 0.5, "lumbares": 0.5},
    "triceps_extension": {"triceps": 1.0},
    "cardio": {}, "run": {}, "warm_up": {}, "total_body": {}, "unknown": {},
    # Body's own CATEGORIA_ENUM words (a person's manual/corrected categoria).
    "pierna": {"cuadriceps": 1.0, "isquios": 1.0},
    "gluteo": {"gluteos": 1.0},
    "espalda": {"dorsales": 1.0, "espalda_alta": 1.0, "deltoides_post": 1.0, "lumbares": 0.5},
    "pecho": {"pecho": 1.0},
    "hombro": {"hombros": 1.0},
    "brazo": {"biceps": 1.0, "triceps": 1.0, "antebrazos": 0.5},
    "movilidad": {}, "otro": {},
}

# Ruling 1's last sentence: CATEGORIA_GRUPOS stays importable for any other reader, but is now
# DERIVED from EJERCICIO_REGIONES (the regions with weight > 0) -- a key whose whole map is empty
# (cardio, movilidad, otro, run, warm_up, total_body, unknown) is left out, the same "not a key at
# all" contract CATEGORIA_GRUPOS always kept for "lights nothing".
CATEGORIA_GRUPOS: dict[str, frozenset[str]] = {
    categoria: frozenset(region for region, peso in mapa.items() if peso > 0)
    for categoria, mapa in EJERCICIO_REGIONES.items() if any(peso > 0 for peso in mapa.values())
}

# Stable display order for a caption's {grupos} list -- front groups before back groups, never
# set-iteration order (which Python does not guarantee across runs for a frozenset of strings).
# BODY-MUSCULO-19-1 ruling 2: all 19 muscles musculo.compute now tracks, front then back.
GRUPOS_ORDEN: list[str] = [
    "pecho", "hombros", "biceps", "cuadriceps", "abdomen", "antebrazos", "oblicuos", "cuello",
    "aductores", "tibiales",
    "dorsales", "espalda_alta", "deltoides_post", "gluteos", "isquios", "triceps", "lumbares",
    "trapecio", "gemelos",
]

# BODY-AVATAR-3D-REGIONES-1 ruling 1, widened BODY-MUSCULO-19-1 ruling 2: the ONE canonical list of
# body regions -- originally 10 glow-group keys plus 2 organs a 2D view anchored, now (BODY-GIRO-
# SISTEMAS-1 ruling 5, closing BODY-GIRO-SOLO-3D-2) MUSCLE ONLY: the 2 organ entries (corazon,
# cerebro) are gone along with every 2D reader -- the four lit systems (body/sistemas.py) are their
# own model now, read by capa (body/giro.py CAPAS_SISTEMA), never by a REGIONES entry. Order is
# front then back -- a stable walk order for the 3D spin or anything else reading this list.
REGIONES: tuple[dict[str, str], ...] = (
    {"clave": "pecho", "tipo": "musculo", "lado": "frente"},
    {"clave": "hombros", "tipo": "musculo", "lado": "frente"},
    {"clave": "biceps", "tipo": "musculo", "lado": "frente"},
    {"clave": "cuadriceps", "tipo": "musculo", "lado": "frente"},
    {"clave": "abdomen", "tipo": "musculo", "lado": "frente"},
    {"clave": "antebrazos", "tipo": "musculo", "lado": "frente"},
    {"clave": "oblicuos", "tipo": "musculo", "lado": "frente"},
    {"clave": "cuello", "tipo": "musculo", "lado": "frente"},
    {"clave": "aductores", "tipo": "musculo", "lado": "frente"},
    {"clave": "tibiales", "tipo": "musculo", "lado": "frente"},
    {"clave": "dorsales", "tipo": "musculo", "lado": "espalda"},
    {"clave": "espalda_alta", "tipo": "musculo", "lado": "espalda"},
    {"clave": "deltoides_post", "tipo": "musculo", "lado": "espalda"},
    {"clave": "gluteos", "tipo": "musculo", "lado": "espalda"},
    {"clave": "isquios", "tipo": "musculo", "lado": "espalda"},
    {"clave": "triceps", "tipo": "musculo", "lado": "espalda"},
    {"clave": "lumbares", "tipo": "musculo", "lado": "espalda"},
    {"clave": "trapecio", "tipo": "musculo", "lado": "espalda"},
    {"clave": "gemelos", "tipo": "musculo", "lado": "espalda"},
)

# BODY-AVATAR-3D-REGIONES-1 ruling 2: BODY-AGUJETAS-1's own soreness keys (body/db.py's
# ENTEROS_MEDIDA_PERSONAL/RANGOS_MEDIDA_PERSONAL, grepped, never retyped from a spec sentence) ->
# REGIONES. A soreness reading has no per-view pose, so a key maps to every region it covers,
# front and back alike.
DE_AGUJETAS: dict[str, tuple[str, ...]] = {
    "soreness_legs": ("cuadriceps", "isquios"),
    "soreness_glutes": ("gluteos",),
    "soreness_back": ("dorsales", "espalda_alta", "deltoides_post"),
    "soreness_chest": ("pecho",),
    "soreness_shoulders": ("hombros",),
    "soreness_arms": ("biceps",),
    "soreness_core": ("abdomen",),
}

# BODY-MUSCULO-LISTO-2 ruling 1: an injury/molestia period's own zona word is CATEGORIA_ENUM's
# vocabulary (what a person names when something hurts), never EJERCICIO_REGIONES' narrower
# exercise vocabulary -- a leg injury rests the calves, shins, adductors and glutes too, not only
# the two muscles a leg EXERCISE happens to load. This table answers "what could hurt", so it is
# DELIBERATELY WIDER than EJERCICIO_REGIONES' own "pierna"/"espalda"/etc entries (which answer
# "what does this exercise train") -- the two tables are never meant to agree. cardio, movilidad and
# otro name no muscle at all, so they are absent here (ZONA_SIN_MUSCULO names them instead of a
# muscle mapping, the same "absent means nothing" contract EJERCICIO_REGIONES' own empty maps keep).
ZONA_REGIONES: dict[str, tuple[str, ...]] = {
    "pierna": ("cuadriceps", "isquios", "gluteos", "aductores", "tibiales", "gemelos"),
    "gluteo": ("gluteos",),
    "espalda": ("dorsales", "espalda_alta", "deltoides_post", "lumbares", "trapecio"),
    "pecho": ("pecho",),
    "hombro": ("hombros", "deltoides_post"),
    "brazo": ("biceps", "triceps", "antebrazos"),
    "core": ("abdomen", "oblicuos", "lumbares"),
}

# The CATEGORIA_ENUM words that name no muscle at all -- never a candidate for ZONA_REGIONES, a
# lesion/molestia period naming one of these rests no specific muscle (BODY-MUSCULO-LISTO-2 ruling
# 2's "periodo" case, never "lesion").
ZONA_SIN_MUSCULO: frozenset[str] = frozenset({"cardio", "movilidad", "otro"})


def lesion_regiones(zonas) -> list[str] | None:
    """BODY-MUSCULO-LISTO-2 ruling 1: every region an injury/molestia period's own zonas could
    touch, in REGIONES' own order, or None for no zonas and for zonas that map to nothing
    (ZONA_SIN_MUSCULO, or an unrecognised word). Reads ZONA_REGIONES above, never
    EJERCICIO_REGIONES/CATEGORIA_GRUPOS -- "what could hurt" is wider than "what this exercise
    trains" on purpose (see ZONA_REGIONES' own comment)."""
    union: set[str] = set()
    for z in zonas:
        union |= set(ZONA_REGIONES.get(z, ()))
    out = [r["clave"] for r in REGIONES if r["clave"] in union]
    return out or None


def grupos_de_categorias(categorias) -> frozenset[str]:
    """Union of glow groups for a session's own list of categoria strings -- an unrecognised,
    empty or missing categoria contributes nothing."""
    out: set[str] = set()
    for c in categorias:
        if c:
            out |= CATEGORIA_GRUPOS.get(normalizar_categoria(c), frozenset())
    return frozenset(out)


def grupos_ordenados(grupos) -> list[str]:
    return [g for g in GRUPOS_ORDEN if g in grupos]


def grupos_entrenado_pendiente(categorias_entrenadas, categorias_planeadas) -> tuple[frozenset[str], frozenset[str]]:
    """BODY-HOY-ESCRITORIO-1 ruling 3: today's own TRAINED (solid) and STILL TO COME (dashed)
    groups, as a pure union/minus over category lists -- hoy.py only reads the result, never
    computes it. TRAINED is every one of today's logged sets' own categoria, unioned into glow
    groups; STILL TO COME is the planned session's own groups minus whatever is already trained,
    so a planned group already done shows solid only, never both. `categorias_planeadas` is None
    when no plan covers today at all (contexto's own "no session" reading) -- read the same as an
    empty list here (no groups still to come), since the caller keeps the distinction for its own
    caption wording, not for this union/minus math."""
    entrenado = grupos_de_categorias(categorias_entrenadas)
    planeado = grupos_de_categorias(categorias_planeadas) if categorias_planeadas is not None else frozenset()
    pendiente = planeado - entrenado
    return entrenado, pendiente


def objetivo_regiones(categorias_planeadas) -> list[str] | None:
    """BODY-CUERPO-ESTADO-MUSCULO-1 ruling 2: today's PLAN as its own target layer, separate from
    the model's state -- every region a planned categoria's own CATEGORIA_GRUPOS maps to, in
    REGIONES' own order, whether or not that region is already trained (unlike
    grupos_entrenado_pendiente's "pendiente", this never subtracts what today's logged training
    already covers: the plan still targets it either way). `categorias_planeadas` is the same list
    hoy.py's own `_plan_categorias_hoy` reads (None when no plan covers today). Never [] -- None
    both for no plan and for a plan whose categorias all map to nothing recognised, the same
    "absent means nothing to show" contract `regiones_estado`'s own empty dict already keeps."""
    if categorias_planeadas is None:
        return None
    grupos = grupos_de_categorias(categorias_planeadas)
    out = [r["clave"] for r in REGIONES if r["clave"] in grupos]
    return out or None


# BODY-MUSCULO-DETALLE-1 ruling 2, version "estiramientos-v1": one common, well-known stretch per
# muscle region -- plain names only (no durations, no repetitions, no claims), es/en names under
# `musculo.estiramiento.<key>` in body/i18n. Every one of anatomia.REGIONES' 19 muscle keys has at
# least one entry (tests/test_anatomia_regiones.py's own EstiramientosTest pins it).
ESTIRAMIENTOS_VERSION = "estiramientos-v1"
ESTIRAMIENTOS: dict[str, tuple[str, ...]] = {
    "pecho": ("estiramiento_pecho_marco",),
    "hombros": ("estiramiento_hombro_cruzado",),
    "biceps": ("estiramiento_biceps_pared",),
    "cuadriceps": ("estiramiento_cuadriceps_de_pie",),
    "abdomen": ("estiramiento_cobra",),
    "antebrazos": ("estiramiento_antebrazo_muneca",),
    "oblicuos": ("estiramiento_lateral_de_pie",),
    "cuello": ("estiramiento_cuello_lateral",),
    "aductores": ("estiramiento_mariposa",),
    "tibiales": ("estiramiento_tibial_rodillas",),
    "dorsales": ("estiramiento_dorsal_colgado",),
    "espalda_alta": ("estiramiento_gato_vaca",),
    "deltoides_post": ("estiramiento_hombro_posterior",),
    "gluteos": ("estiramiento_figura_4",),
    "isquios": ("estiramiento_isquios_de_pie",),
    "triceps": ("estiramiento_triceps_sobre_cabeza",),
    "lumbares": ("estiramiento_rodillas_al_pecho",),
    "trapecio": ("estiramiento_trapecio_lateral",),
    "gemelos": ("estiramiento_gemelo_pared",),
}


def texto_liviano_a_proposito(t: T, zonas) -> str | None:
    """BODY-LESION-ZONA-1 ruling 2: the one shared plain line every training read shows for a set
    (or session) whose categoria falls inside an open lesion period's own zonas -- so leer_entreno,
    leer_dia, Día's training section and the registrar_entreno card all say exactly the same
    words. None for no zonas at all; CATEGORIA_ENUM's own order keeps several zonas in a stable,
    readable order, never set-iteration order."""
    ordenadas = [z for z in CATEGORIA_ENUM if z in set(zonas)]
    if not ordenadas:
        return None
    nombres = ", ".join(t("entreno.categoria." + z) for z in ordenadas)
    return t("entreno.liviano_proposito", zona=nombres)
