"""BODY-CARDIO-TIPOS-1 (ORCH-CARLOS-DELEGATES-TIER-1-1), ruling 1: the ONE recognition rule for a
team-sport session, kept as DATA -- a tuple of {clave, tipos, nombres_other} entries, read by every
caller that used to carry its own copy of the same rule (body/checkin_sesion.py's `_CONJUNTOS` and
body/pull.py's `_PRIORIDAD_HISTORIA` each had their own basketball entry; body/horizonte.py's cardio
count had none at all). The orchestrator's 23 Nov audit: Carlos's own basketball games are his main
cardio, and Garmin hands them out either as typeKey 'basketball' or as the generic 'other' bucket
with a basketball-shaped name -- the same two-step match every caller already applies.

Pure, no db import, no web imports -- same contract as body/entreno_sesion.py, whose `TIPO_GENERICO`
and `_normaliza_nombre` this module reads rather than re-deriving a second fold.
"""
from __future__ import annotations

from . import entreno_sesion

FAMILIAS: tuple[dict, ...] = (
    {"clave": "basketball", "tipos": frozenset({"basketball"}),
     "nombres_other": frozenset({"basketball", "baloncesto", "basquetbol"})},
    {"clave": "soccer", "tipos": frozenset({"soccer"}),
     "nombres_other": frozenset({"soccer", "futbol", "fútbol", "football"})},
)


def familia(tipo: str | None, nombre: str | None) -> str | None:
    """This session's own family clave (`FAMILIAS`'s own order; the first match wins), or None when
    it matches neither -- a non-generic type matches by its CODE alone, Garmin's generic 'other'
    bucket matches by the folded name instead (entreno_sesion._normaliza_nombre, the same fold
    checkin_sesion.set_para and pull._grupo_prioridad_historia already apply). A folded name
    matches when one of `nombres_other` is IN it, not only when the whole name equals one of
    them -- Garmin names a game "Baloncesto 3x3" or "Pickup Basketball", never bare "Baloncesto"."""
    nombre_norm = entreno_sesion._normaliza_nombre(nombre)
    for f in FAMILIAS:
        if tipo in f["tipos"]:
            return f["clave"]
        if tipo == entreno_sesion.TIPO_GENERICO and any(n in nombre_norm for n in f["nombres_other"]):
            return f["clave"]
    return None
