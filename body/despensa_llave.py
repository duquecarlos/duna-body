"""The only module that reads or writes `despensa_llave` (BODY-DESPENSA-LLAVE-1): each person's
OWN Hogar reader key -- a Cuenta assistant key whose grants include "hogar", pasted by that person
in Ajustes (Main's despensa-v1 contract, section 2b). Encrypted at rest through
body/garmin_cuenta.py's own `cifrar`/`descifrar` (ruling 2: the same AES-256-GCM primitive, a
different associated-data string, never a second scheme or a second key), so a row copied to
another person's id fails to decrypt instead of silently handing over their Hogar access.

Never prints, logs, returns or stores the key anywhere but this one encrypted column -- `leer` is
for the next slice's Hogar adapter only, never a route or a template.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone

from . import garmin_cuenta

MAX_LEN = 4096

ESTADOS = ("sin_probar", "conectada", "rechazada", "sin_respuesta")


class LlaveInvalida(Exception):
    """Empty after trimming, over MAX_LEN characters, or carrying internal whitespace."""


class SinCifrado(Exception):
    """Local mode with no BODY_TOKEN_KEY configured -- never a 500; the route turns this into the
    plain "this device cannot store keys yet" line. Hosted mode with no key already refuses to
    start (garmin_cuenta.ensure_configured), so this is reached only in local mode."""


def _aad(person_id: int) -> bytes:
    return b"body-despensa:" + str(person_id).encode()


def _validar(llave: str) -> str:
    recortada = llave.strip()
    if not recortada or len(recortada) > MAX_LEN or any(c.isspace() for c in recortada):
        raise LlaveInvalida()
    return recortada


def guardar(conn: sqlite3.Connection, person_id: int, llave: str) -> None:
    """Saving a new key resets `estado` to 'sin_probar' (ruling 4) -- the next read attempt starts
    fresh, even over a key that was previously 'rechazada'."""
    recortada = _validar(llave)
    try:
        cifrado, nonce = garmin_cuenta.cifrar(recortada, _aad(person_id))
    except RuntimeError as e:
        raise SinCifrado() from e
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with conn:
        conn.execute(
            "INSERT INTO despensa_llave (person_id, llave_cifrada, nonce, guardada_en, estado, "
            "estado_en, ultimo_error) VALUES (?, ?, ?, ?, 'sin_probar', NULL, NULL) "
            "ON CONFLICT(person_id) DO UPDATE SET llave_cifrada = excluded.llave_cifrada, "
            "nonce = excluded.nonce, guardada_en = excluded.guardada_en, estado = 'sin_probar', "
            "estado_en = NULL, ultimo_error = NULL",
            (person_id, cifrado, nonce, now),
        )


def leer(conn: sqlite3.Connection, person_id: int) -> str | None:
    """For the next slice's Hogar adapter only -- never called from a route or a template."""
    row = conn.execute(
        "SELECT llave_cifrada, nonce FROM despensa_llave WHERE person_id = ?", (person_id,)
    ).fetchone()
    if row is None:
        return None
    return garmin_cuenta.descifrar(row["llave_cifrada"], row["nonce"], _aad(person_id))


def quitar(conn: sqlite3.Connection, person_id: int) -> None:
    with conn:
        conn.execute("DELETE FROM despensa_llave WHERE person_id = ?", (person_id,))


def estado(conn: sqlite3.Connection, person_id: int) -> dict:
    """estado, guardada_en, estado_en, ultimo_error -- never the key. `estado` is None when this
    person has never saved one (no row), one of ESTADOS otherwise."""
    row = conn.execute(
        "SELECT estado, guardada_en, estado_en, ultimo_error FROM despensa_llave WHERE person_id = ?",
        (person_id,),
    ).fetchone()
    if row is None:
        return {"estado": None, "guardada_en": None, "estado_en": None, "ultimo_error": None}
    return dict(row)


def marcar(conn: sqlite3.Connection, person_id: int, estado_nuevo: str, error: str | None = None) -> None:
    """For the next slice (LECTOR): a 401/403 from Hogar marks 'rechazada', a network/5xx failure
    marks 'sin_respuesta', a 200 marks 'conectada' -- NEVER deletes the row (ruling 4). No-op when
    this person has no key saved at all (nothing to mark)."""
    if estado_nuevo not in ESTADOS:
        raise ValueError(f"estado desconocido: {estado_nuevo!r}")
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with conn:
        conn.execute(
            "UPDATE despensa_llave SET estado = ?, estado_en = ?, ultimo_error = ? WHERE person_id = ?",
            (estado_nuevo, now, error, person_id),
        )
