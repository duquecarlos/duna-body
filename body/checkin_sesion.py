"""The post-session check-in's own default document (BODY-PARTIDO-2, ORCH-CARLOS-DELEGATES-
TIER-1-1): a short set of questions, chosen by the session's own kind, kept as DATA -- never a
branch on one sport in code. Pure, no web imports, no t(); body/rutas/entreno_sesion.py formats
with t() and renders.

Carlos, relayed by the desk 2026-11-22: "Is basketball improving my cardio, and what kind of game
and preparation makes me play best?" -- the watch measures the effort (BODY-PARTIDO-1); it cannot
know WHAT KIND of game it was or HOW he prepared. His direction the same day: the structure applies
to ANY sport, later to other people (BODY-PARTIDO-GENERAL).

Question KEYS form one shared bank across every sport ("sensacion", "calentamiento", "comida" ride
along in every specific set), so a later slice can compare preparation across sports by clave alone.
MATCHING is data too: each specific set lists the activity `type` codes it covers and, for Garmin's
own generic 'other' bucket, the folded names (entreno_sesion._normaliza_nombre) that name it --
basketball games are not a type code Garmin hands out, they land as type 'other' with a name like
"Baloncesto" (body/demo.py's own basketball session; body/reentrada.py's own folded-name table)."""
from __future__ import annotations

from . import deportes, entreno_sesion

KIND_UNICA = "opcion_unica"
KIND_ESCALA = "escala"
KIND_SI_NO = "si_no"

_SENSACION = {"clave": "sensacion", "tipo_pregunta": KIND_ESCALA,
              "texto": "checkin_sesion.pregunta.sensacion", "opciones": None}
_CALENTAMIENTO = {"clave": "calentamiento", "tipo_pregunta": KIND_SI_NO,
                   "texto": "checkin_sesion.pregunta.calentamiento", "opciones": None}
_COMIDA = {"clave": "comida", "tipo_pregunta": KIND_UNICA, "texto": "checkin_sesion.pregunta.comida",
           "opciones": [
               {"clave": "menos_1h", "texto": "checkin_sesion.opcion.comida.menos_1h"},
               {"clave": "1_3h", "texto": "checkin_sesion.opcion.comida.1_3h"},
               {"clave": "mas_3h", "texto": "checkin_sesion.opcion.comida.mas_3h"},
           ]}

# Ruling 2: the GENERIC set -- for any session that matches no specific set below.
GENERICO = (_SENSACION, _CALENTAMIENTO, _COMIDA)

_FORMATO = {"clave": "formato", "tipo_pregunta": KIND_UNICA, "texto": "checkin_sesion.pregunta.formato",
            "opciones": [
                {"clave": "uno_uno", "texto": "checkin_sesion.opcion.formato.uno_uno"},
                {"clave": "media_cancha", "texto": "checkin_sesion.opcion.formato.media_cancha"},
                {"clave": "cancha_completa", "texto": "checkin_sesion.opcion.formato.cancha_completa"},
                {"clave": "otro", "texto": "checkin_sesion.opcion.formato.otro"},
            ]}
_TERRENO = {"clave": "terreno", "tipo_pregunta": KIND_UNICA, "texto": "checkin_sesion.pregunta.terreno",
            "opciones": [
                {"clave": "calle", "texto": "checkin_sesion.opcion.terreno.calle"},
                {"clave": "montana", "texto": "checkin_sesion.opcion.terreno.montana"},
                {"clave": "pista", "texto": "checkin_sesion.opcion.terreno.pista"},
                {"clave": "caminadora", "texto": "checkin_sesion.opcion.terreno.caminadora"},
            ]}
_ENFOQUE = {"clave": "enfoque", "tipo_pregunta": KIND_UNICA, "texto": "checkin_sesion.pregunta.enfoque",
            "opciones": [
                {"clave": "superior", "texto": "checkin_sesion.opcion.enfoque.superior"},
                {"clave": "inferior", "texto": "checkin_sesion.opcion.enfoque.inferior"},
                {"clave": "completo", "texto": "checkin_sesion.opcion.enfoque.completo"},
                {"clave": "cardio", "texto": "checkin_sesion.opcion.enfoque.cardio"},
            ]}

# Running type codes body/history.py's own KNOWN_ACTIVITY_TYPES carries (census, not a guess).
_TIPOS_RUNNING = frozenset({"running", "trail_running", "treadmill_running", "track_running"})

# ORCH-CARLOS-DELEGATES-TIER-1-1 (BODY-ENTRENO-BLOQUE-PULIDO-1) ruling 5: a training exercise's
# categoria (anatomia.CATEGORIA_ENUM) -> the 'enfoque' bucket it answers for -- its own table,
# beside _ENFOQUE, since anatomia's own CATEGORIA_GRUPOS maps a categoria to glow-muscle groups,
# not to upper/lower (grepped, no such mapping exists there). core/cardio/movilidad/otro carry no
# entry on purpose: they say nothing about upper vs lower, and cardio is never derived.
_ENFOQUE_GRUPO: dict[str, str] = {
    "pierna": "inferior", "gluteo": "inferior",
    "espalda": "superior", "pecho": "superior", "hombro": "superior", "brazo": "superior",
}


def enfoque_de_sets(sets: list[dict]) -> str | None:
    """Ruling 5: the session's own non-excluded sets' categorias, folded through _ENFOQUE_GRUPO --
    'superior', 'inferior', or 'completo' once both buckets appear. None with no sets, or none
    whose own categoria maps to a bucket (a cardio/core/movilidad/otro-only session reads the
    same as no sets: the enfoque question is still asked). Each set is a plain dict carrying its
    own 'category' and 'excluded_by_person' -- entreno_sesion.series'/db.exercise_sets' own shape
    -- so a caller passes exactly the list it already has, never a second read."""
    grupos = {_ENFOQUE_GRUPO[c] for s in sets
              if not s.get("excluded_by_person") and (c := s.get("category")) in _ENFOQUE_GRUPO}
    if not grupos:
        return None
    return "completo" if len(grupos) > 1 else next(iter(grupos))

# BODY-CARDIO-TIPOS-1 ruling 1: the basketball entry's own `tipos`/`nombres_other` now comes from
# deportes.FAMILIAS -- the one recognition rule -- instead of a second copy of it here.
_FAMILIA_BASKETBALL = next(f for f in deportes.FAMILIAS if f["clave"] == "basketball")

# Each entry: the Garmin `type` codes this set covers, the folded 'other' names that also cover it
# (basketball is never a type code Garmin hands out -- it lands as 'other'), and the preguntas in
# display order. Checked in order; the first match wins.
_CONJUNTOS: tuple[dict, ...] = (
    {"tipos": _FAMILIA_BASKETBALL["tipos"], "nombres_other": _FAMILIA_BASKETBALL["nombres_other"],
     "preguntas": (_FORMATO, _SENSACION, _CALENTAMIENTO, _COMIDA)},
    {"tipos": _TIPOS_RUNNING, "nombres_other": frozenset(),
     "preguntas": (_TERRENO, _SENSACION, _CALENTAMIENTO, _COMIDA)},
    {"tipos": frozenset({"strength_training"}), "nombres_other": frozenset(),
     "preguntas": (_ENFOQUE, _SENSACION, _CALENTAMIENTO)},
)


def set_para(tipo: str | None, nombre: str | None) -> list[dict]:
    """Ruling 2: the matched default set for a session's own (tipo, nombre) -- a non-generic type
    matches by its CODE alone; Garmin's generic 'other' bucket matches by the folded name instead.
    GENERICO for anything that matches no specific set (ruling 2's own "for ANY session that
    matches no specific set")."""
    nombre_norm = entreno_sesion._normaliza_nombre(nombre)
    for c in _CONJUNTOS:
        if tipo in c["tipos"]:
            return list(c["preguntas"])
        if tipo == entreno_sesion.TIPO_GENERICO and nombre_norm in c["nombres_other"]:
            return list(c["preguntas"])
    return list(GENERICO)
