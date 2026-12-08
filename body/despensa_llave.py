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
from datetime import datetime, timedelta, timezone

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
    fresh, even over a key that was previously 'rechazada'. `proponer` (BODY-DESPENSA-ENVIO-1
    ruling 2) is left untouched: it is the person's own standing choice, not reset by pasting a
    replacement key -- the schema's own DEFAULT 1 covers the first INSERT alone."""
    recortada = _validar(llave)
    try:
        cifrado, nonce = garmin_cuenta.cifrar(recortada, _aad(person_id))
    except RuntimeError as e:
        raise SinCifrado() from e
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with conn:
        conn.execute(
            "INSERT INTO despensa_llave (person_id, llave_cifrada, nonce, guardada_en, estado, "
            "estado_en, ultimo_error, completa_en, reintentar_despues_de, nivel) VALUES "
            "(?, ?, ?, ?, 'sin_probar', NULL, NULL, NULL, NULL, NULL) "
            "ON CONFLICT(person_id) DO UPDATE SET llave_cifrada = excluded.llave_cifrada, "
            "nonce = excluded.nonce, guardada_en = excluded.guardada_en, estado = 'sin_probar', "
            "estado_en = NULL, ultimo_error = NULL, completa_en = NULL, reintentar_despues_de = NULL, "
            "nivel = NULL",
            (person_id, cifrado, nonce, now),
        )


def establecer_proponer(conn: sqlite3.Connection, person_id: int, valor: bool) -> None:
    """BODY-DESPENSA-ENVIO-1 ruling 2: the person's own checkbox in Ajustes -- whether a meal with
    pantry products is proposed to Hogar at all. No-op when this person has no key saved (nothing
    to flip)."""
    with conn:
        conn.execute(
            "UPDATE despensa_llave SET proponer = ? WHERE person_id = ?", (1 if valor else 0, person_id)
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
    """estado, guardada_en, estado_en, ultimo_error, completa_en, reintentar_despues_de, proponer
    -- never the key. `estado` is None when this person has never saved one (no row), one of
    ESTADOS otherwise. `estado_en` doubles as "this person's own last sync attempt" (BODY-
    DESPENSA-LECTOR-1 ruling 5a): `marcar` below sets it on every outcome, success or not.
    `proponer` (BODY-DESPENSA-ENVIO-1 ruling 2) is None with no row, else a bool. `nivel`
    (BODY-DESPENSA-EN-CASA-1 ruling 5) is None with no row or not known yet, else 'lectura' or
    'escritura'."""
    row = conn.execute(
        "SELECT estado, guardada_en, estado_en, ultimo_error, completa_en, reintentar_despues_de, "
        "proponer, nivel FROM despensa_llave WHERE person_id = ?",
        (person_id,),
    ).fetchone()
    if row is None:
        return {"estado": None, "guardada_en": None, "estado_en": None, "ultimo_error": None,
                "completa_en": None, "reintentar_despues_de": None, "proponer": None, "nivel": None}
    d = dict(row)
    d["proponer"] = bool(d["proponer"])
    return d


def marcar(conn: sqlite3.Connection, person_id: int, estado_nuevo: str, error: str | None = None,
           reintentar_despues_de: str | None = None) -> None:
    """A 401/403 from Hogar marks 'rechazada', a network/5xx failure marks 'sin_respuesta', a 200
    marks 'conectada' -- NEVER deletes the row (ruling 4). No-op when this person has no key saved
    at all (nothing to mark). `reintentar_despues_de` (BODY-DESPENSA-LECTOR-1 ruling 4, "Retry-
    After honoured"): the backoff instant a 503 asked for, or None -- any OTHER outcome clears a
    stale backoff left over from an earlier failure, the same single-write discipline
    garmin_cuenta.registrar_intento already uses."""
    if estado_nuevo not in ESTADOS:
        raise ValueError(f"estado desconocido: {estado_nuevo!r}")
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with conn:
        conn.execute(
            "UPDATE despensa_llave SET estado = ?, estado_en = ?, ultimo_error = ?, "
            "reintentar_despues_de = ? WHERE person_id = ?",
            (estado_nuevo, now, error, reintentar_despues_de, person_id),
        )


def marcar_nivel(conn: sqlite3.Connection, person_id: int, nivel: str) -> None:
    """BODY-DESPENSA-EN-CASA-1 ruling 5: records this person's own key tier -- 'lectura' or
    'escritura' -- from Hogar's own `llave_permiso` on a pantry read, or set directly by
    body/despensa_adapter.py on a 403 `aplicar_requiere_escritura`/`requiere_escritura` (lectura) or
    a successful apply/PUT/DELETE (escritura). No-op when this person has no key saved at all."""
    if nivel not in ("lectura", "escritura"):
        raise ValueError(f"nivel desconocido: {nivel!r}")
    with conn:
        conn.execute("UPDATE despensa_llave SET nivel = ? WHERE person_id = ?", (nivel, person_id))


def avanzar_completa(conn: sqlite3.Connection, person_id: int, fecha: str) -> None:
    """BODY-DESPENSA-LECTOR-1 ruling 2: records `fecha` (a UTC date, YYYY-MM-DD) as this person's
    own last FULL pantry read -- the despensa adapter's own "one full read per day" decision.
    No-op when this person has no key saved at all."""
    with conn:
        conn.execute("UPDATE despensa_llave SET completa_en = ? WHERE person_id = ?", (fecha, person_id))


def intento_reciente(conn: sqlite3.Connection, person_ids: list[int], minutos: int) -> bool:
    """BODY-DESPENSA-LECTOR-1 ruling 5b: whether ANY of these people's own last sync attempt
    (`estado_en`) falls within the last `minutos` minutes -- the picker's own household-wide sync
    throttle, read across every member's own key, never only the asking person's."""
    if not person_ids:
        return False
    marcadores = ",".join("?" * len(person_ids))
    row = conn.execute(
        f"SELECT MAX(estado_en) AS m FROM despensa_llave WHERE person_id IN ({marcadores})",
        tuple(person_ids),
    ).fetchone()
    if row is None or row["m"] is None:
        return False
    return datetime.now(timezone.utc) - datetime.fromisoformat(row["m"]) < timedelta(minutes=minutos)
