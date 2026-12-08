"""The ONLY module that talks to Hogar for the household pantry (BODY-DESPENSA-LECTOR-1), and the
only caller of despensa_llave.leer -- like body/lugares.py is the only module that talks to
Lugares, and body/garmin_adapter.py the only one that imports garminconnect.

Main's despensa-v1 contract, section 2b: each person reads with their OWN Cuenta key, never a
server-wide one; Hogar's own server check is the authority, this module's household-id compare
(ruling 2) is a second guard only. Never prints, logs, returns or puts in a URL the value of any
key -- only counts and class names leave this module, same discipline as garmin_cuenta.py.

Writes `producto` rows with origen='despensa' (person_id NULL, hogar_id set); every outcome
(success or not) is recorded through body/despensa_llave.py's own `marcar`/`avanzar_completa` --
despensa_adapter never touches the `despensa_llave` table directly, the same one-owner discipline
every other table in this app keeps.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

import httpx

from . import config, despensa_llave, household

_HTTP_TIMEOUT = 5.0

_UNIDADES_VALIDAS = ("g", "ml", "unidad")


# ---- network seam (patched in every test) ---------------------------------------------------

def _get_json(url: str, llave: str) -> tuple[int, dict, str | None]:
    """GETs `url` with this person's own Bearer key -- never logged, never put in an exception
    message. Returns (0, {}, None) for anything that never got an HTTP response at all (DNS,
    timeout, connection refused): 0 is never a real HTTP status, so `sincronizar` reads it as a
    network error, the same bucket as a connection that came back but made no sense."""
    try:
        with httpx.Client(timeout=_HTTP_TIMEOUT) as c:
            r = c.get(url, headers={"Authorization": f"Bearer {llave}"})
    except httpx.HTTPError:
        return 0, {}, None
    retry_after = r.headers.get("Retry-After")
    try:
        return r.status_code, r.json(), retry_after
    except ValueError:
        return r.status_code, {}, retry_after


def _post_json(url: str, llave: str, cuerpo: dict, *, metodo: str = "POST") -> tuple[int, dict, str | None]:
    """Sends `cuerpo` as JSON with this person's own Bearer key -- never logged, never put in an
    exception message. `metodo` (BODY-DESPENSA-EN-CASA-1 ruling 3): POST, PUT or DELETE, the three
    verbs despensa-v1 section 4b v3 defines on this same door. Same (status, body, retry_after)
    contract as `_get_json`; (0, {}, None) for anything that never got an HTTP response at all."""
    try:
        with httpx.Client(timeout=_HTTP_TIMEOUT) as c:
            r = c.request(metodo, url, headers={"Authorization": f"Bearer {llave}"}, json=cuerpo)
    except httpx.HTTPError:
        return 0, {}, None
    retry_after = r.headers.get("Retry-After")
    try:
        return r.status_code, r.json(), retry_after
    except ValueError:
        return r.status_code, {}, retry_after


def _propuestas_url() -> str:
    return f"{config.hogar_url()}/api/hogar/despensa/propuestas"


def _propuesta_origen_url(origen_id: str) -> str:
    return f"{config.hogar_url()}/api/hogar/despensa/propuestas/origen/body/{quote(origen_id, safe='')}"


# ---- BODY-DESPENSA-EN-CASA-1 ruling 3/5: the wire names, in ONE place (constants plus this one
# parser), so a rename on Hogar's side is a one-line change here -- `despensa_envio.py` never reads
# a response field off these calls itself. Every one of Hogar's own wire names from despensa-v1
# section 4b v3 "AS MERGED" is kept verbatim: aplicar, compartida, aplicadas, aplicada_en, lineas,
# hizo, por_revisar, posible_doble, enlace, aplicar_requiere_escritura, requiere_escritura, cambio,
# cerrada, no_encontrada, item_desconocido, llave_permiso, lista. ------------------------------

CAMPO_APLICADAS = "aplicadas"
CAMPO_APLICADA_EN = "aplicada_en"
CAMPO_LINEAS = "lineas"
CAMPO_POR_REVISAR = "por_revisar"
CAMPO_POSIBLE_DOBLE = "posible_doble"
CAMPO_ENLACE = "enlace"
CAMPO_ESTADO = "estado"
CAMPO_PROPUESTA_ID = "propuesta_id"
ERROR_APLICAR_REQUIERE_ESCRITURA = "aplicar_requiere_escritura"
ERROR_REQUIERE_ESCRITURA = "requiere_escritura"
ERROR_CAMBIO = "cambio"
ERROR_CERRADA = "cerrada"
ERROR_NO_ENCONTRADA = "no_encontrada"


def _resultado_propuesta(cuerpo: dict) -> dict:
    """Parses a 200/201 outcome off POST or PUT into the shape `despensa_envio.py` stores, reading
    only the fields section 4b v3 AS MERGED defines -- an absent or malformed field is left out
    (None), never guessed. `antes`/`despues` null-per-line (ruling, Main 3 Dec's `item_desconocido`
    follow-up) parse without error: this function never reaches into a `lineas` entry beyond what
    it stores back verbatim as JSON."""
    if not isinstance(cuerpo, dict):
        return {}
    out = {"estado": cuerpo.get(CAMPO_ESTADO), "propuesta_id": cuerpo.get(CAMPO_PROPUESTA_ID),
           "enlace": cuerpo.get(CAMPO_ENLACE)}
    if isinstance(cuerpo.get(CAMPO_APLICADAS), int) and not isinstance(cuerpo.get(CAMPO_APLICADAS), bool):
        out["aplicadas"] = cuerpo[CAMPO_APLICADAS]
    if isinstance(cuerpo.get(CAMPO_APLICADA_EN), str):
        out["aplicada_en"] = cuerpo[CAMPO_APLICADA_EN]
    if isinstance(cuerpo.get(CAMPO_LINEAS), list):
        out["lineas"] = cuerpo[CAMPO_LINEAS]
    if isinstance(cuerpo.get(CAMPO_POR_REVISAR), list):
        out["por_revisar"] = cuerpo[CAMPO_POR_REVISAR]
    if isinstance(cuerpo.get(CAMPO_POSIBLE_DOBLE), bool):
        out["posible_doble"] = cuerpo[CAMPO_POSIBLE_DOBLE]
    return out


def aplicar_o_proponer(conn: sqlite3.Connection, person_id: int, cuerpo: dict) -> tuple[int, dict, str | None]:
    """BODY-DESPENSA-EN-CASA-1 ruling 3: `POST /api/hogar/despensa/propuestas` (despensa-v1 section
    4b v3 AS MERGED) -- `cuerpo` already carries `aplicar`/`compartida` when relevant. Reads this
    person's own key itself (ruling 1: despensa_adapter is the only reader of despensa_llave.leer)
    and returns (status, body, reintentar_despues_de) -- the last already resolved from any
    Retry-After header, so body/despensa_envio.py never touches a raw header or the plain key.
    (0, {}, None) when this person has no key saved at all -- the caller is expected to have
    checked `despensa_llave.estado` first, same as `sincronizar`'s own contract. On a 403
    `aplicar_requiere_escritura`, marks this person's key 'lectura' (ruling 5) here, once, rather
    than making every caller remember to."""
    llave = despensa_llave.leer(conn, person_id)
    if llave is None:
        return 0, {}, None
    status, cuerpo_resp, retry_after = _post_json(_propuestas_url(), llave, cuerpo)
    if status == 403 and isinstance(cuerpo_resp, dict) and cuerpo_resp.get("error") == ERROR_APLICAR_REQUIERE_ESCRITURA:
        despensa_llave.marcar_nivel(conn, person_id, "lectura")
    elif status in (200, 201):
        despensa_llave.marcar_nivel(conn, person_id, "escritura")
    resultado = _resultado_propuesta(cuerpo_resp) if status in (200, 201) else (cuerpo_resp if isinstance(cuerpo_resp, dict) else {})
    return status, resultado, _reintentar_desde(retry_after)


def revisar(conn: sqlite3.Connection, person_id: int, origen_id: str, cuerpo: dict) -> tuple[int, dict, str | None]:
    """BODY-DESPENSA-EN-CASA-1 ruling 3: `PUT /api/hogar/despensa/propuestas/origen/body/{origen_id}`
    -- an edit after the row already reached Hogar. Same own-key-read discipline as
    `aplicar_o_proponer` above; marks the key's own nivel on the same two outcomes."""
    llave = despensa_llave.leer(conn, person_id)
    if llave is None:
        return 0, {}, None
    status, cuerpo_resp, retry_after = _post_json(_propuesta_origen_url(origen_id), llave, cuerpo, metodo="PUT")
    if status == 403 and isinstance(cuerpo_resp, dict) and cuerpo_resp.get("error") == ERROR_REQUIERE_ESCRITURA:
        despensa_llave.marcar_nivel(conn, person_id, "lectura")
    elif status == 200:
        despensa_llave.marcar_nivel(conn, person_id, "escritura")
    resultado = _resultado_propuesta(cuerpo_resp) if status == 200 else (cuerpo_resp if isinstance(cuerpo_resp, dict) else {})
    return status, resultado, _reintentar_desde(retry_after)


def eliminar(conn: sqlite3.Connection, person_id: int, origen_id: str) -> tuple[int, dict, str | None]:
    """BODY-DESPENSA-EN-CASA-1 ruling 3: `DELETE /api/hogar/despensa/propuestas/origen/body/{origen_id}`
    -- a meal switched to bought, or deleted. Same own-key-read discipline as `aplicar_o_proponer`."""
    llave = despensa_llave.leer(conn, person_id)
    if llave is None:
        return 0, {}, None
    status, cuerpo_resp, retry_after = _post_json(_propuesta_origen_url(origen_id), llave, {}, metodo="DELETE")
    if status == 403 and isinstance(cuerpo_resp, dict) and cuerpo_resp.get("error") == ERROR_REQUIERE_ESCRITURA:
        despensa_llave.marcar_nivel(conn, person_id, "lectura")
    return status, (cuerpo_resp if isinstance(cuerpo_resp, dict) else {}), _reintentar_desde(retry_after)


def _url(desde: str | None) -> str:
    base = f"{config.hogar_url()}/api/hogar/despensa"
    return f"{base}?desde={quote(desde, safe='')}" if desde else base


def _desde(conn: sqlite3.Connection, hogar_id: str) -> str | None:
    """Contract section 2b: the newest `actualizado_en` this household's own despensa rows hold,
    stored directly in `producto.sincronizado_en` (ruling 2 -- no separate `actualizado_en` column:
    Body never needs a second "when Body wrote this" timestamp distinct from Hogar's own one)."""
    row = conn.execute(
        "SELECT MAX(sincronizado_en) AS m FROM producto WHERE hogar_id = ? AND origen = 'despensa'",
        (hogar_id,),
    ).fetchone()
    return row["m"] if row else None


def _reintentar_desde(retry_after: str | None) -> str | None:
    if not retry_after or not retry_after.isdigit():
        return None
    return (datetime.now(timezone.utc) + timedelta(seconds=int(retry_after))).isoformat(timespec="seconds")


def _validar_item(item) -> dict | None:
    """One Hogar item -> the row to upsert, or None when it fails any check (counted as invalid,
    never stored, never raises). Fields read, contract section 2b: id, nombre, nombre_es,
    nombre_en, alias, marca, tamano_neto, tamano_unidad, codigo_barras, en_despensa, comprado_en,
    actualizado_en -- nothing else."""
    if not isinstance(item, dict):
        return None
    item_id = item.get("id")
    if not isinstance(item_id, int) or isinstance(item_id, bool):
        return None
    nombre = item.get("nombre")
    if not isinstance(nombre, str) or not nombre.strip():
        return None
    actualizado_en = item.get("actualizado_en")
    if not isinstance(actualizado_en, str) or not actualizado_en:
        return None
    nombre_es = item.get("nombre_es") if isinstance(item.get("nombre_es"), str) else None
    nombre_en = item.get("nombre_en") if isinstance(item.get("nombre_en"), str) else None
    alias_raw = item.get("alias")
    alias_lista = [a for a in alias_raw if isinstance(a, str)] if isinstance(alias_raw, list) else []
    marca = item.get("marca") if isinstance(item.get("marca"), str) else None
    tamano_neto = item.get("tamano_neto")
    if isinstance(tamano_neto, bool) or not isinstance(tamano_neto, (int, float)):
        tamano_neto = None
    tamano_unidad = item.get("tamano_unidad")
    if tamano_unidad not in _UNIDADES_VALIDAS:  # ruling 2: outside g/ml/unidad is stored NULL
        tamano_unidad = None
    codigo_barras = item.get("codigo_barras") if isinstance(item.get("codigo_barras"), str) else None
    comprado_en = item.get("comprado_en") if isinstance(item.get("comprado_en"), str) else None
    return {
        "origen_ref": str(item_id), "nombre": nombre.strip(), "nombre_es": nombre_es, "nombre_en": nombre_en,
        "alias": json.dumps(alias_lista) if alias_lista else None, "marca": marca,
        "tamano_neto": float(tamano_neto) if tamano_neto is not None else None, "tamano_unidad": tamano_unidad,
        "codigo_barras": codigo_barras, "en_despensa": 1 if item.get("en_despensa") else 0,
        "comprado_en": comprado_en, "sincronizado_en": actualizado_en,
    }


def _aplicar_items(conn: sqlite3.Connection, hogar_id: str, items: list, completa: bool) -> int:
    """Upserts every valid item as a 'despensa' producto row of this household, keyed by Hogar's
    own item id (the existing `idx_producto_origen_ref` unique index). On a FULL read (ruling 3),
    any despensa row of this household NOT seen in this response is set en_despensa=0 -- never
    deleted, so a meal already logged keeps its product. Returns the count actually applied."""
    ahora = datetime.now(timezone.utc).isoformat(timespec="seconds")
    vistos: list[str] = []
    aplicados = 0
    with conn:
        for item in items:
            fila = _validar_item(item)
            if fila is None:
                continue
            vistos.append(fila["origen_ref"])
            conn.execute(
                "INSERT INTO producto (hogar_id, origen, origen_ref, nombre, nombre_es, nombre_en, alias, "
                "marca, tamano_neto, tamano_unidad, codigo_barras, en_despensa, comprado_en, "
                "sincronizado_en, created_at) VALUES (?, 'despensa', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(origen, hogar_id, origen_ref) WHERE origen_ref IS NOT NULL DO UPDATE SET "
                "nombre = excluded.nombre, nombre_es = excluded.nombre_es, nombre_en = excluded.nombre_en, "
                "alias = excluded.alias, marca = excluded.marca, tamano_neto = excluded.tamano_neto, "
                "tamano_unidad = excluded.tamano_unidad, codigo_barras = excluded.codigo_barras, "
                "en_despensa = excluded.en_despensa, comprado_en = excluded.comprado_en, "
                "sincronizado_en = excluded.sincronizado_en",
                (hogar_id, fila["origen_ref"], fila["nombre"], fila["nombre_es"], fila["nombre_en"],
                 fila["alias"], fila["marca"], fila["tamano_neto"], fila["tamano_unidad"],
                 fila["codigo_barras"], fila["en_despensa"], fila["comprado_en"], fila["sincronizado_en"], ahora),
            )
            aplicados += 1
        if completa:
            if vistos:
                marcadores = ",".join("?" * len(vistos))
                conn.execute(
                    f"UPDATE producto SET en_despensa = 0 WHERE hogar_id = ? AND origen = 'despensa' "
                    f"AND origen_ref NOT IN ({marcadores})",
                    (hogar_id, *vistos),
                )
            else:
                conn.execute(
                    "UPDATE producto SET en_despensa = 0 WHERE hogar_id = ? AND origen = 'despensa'",
                    (hogar_id,),
                )
    return aplicados


def sincronizar(conn: sqlite3.Connection, person_id: int) -> dict:
    """Ruling 2: {"estado": "sin_hogar"} when this person is in no household at all (nothing to
    read, no request); {"estado": "sin_llave"} when they have no reader key saved (no request).
    Otherwise one GET -- no `desde` on the first read and on this person's own first read of each
    UTC day (ruling 2's "one full read per day", `despensa_llave.completa_en`), `desde` otherwise.
    A household mismatch between the response and this person's own active household
    (body/household.py, a second guard over Hogar's own authority) stores nothing and marks the
    key 'rechazada' (error 'hogar_distinto'). 200 with a valid body upserts every item (ruling 3/4)
    and marks the key 'conectada'; 401/403 mark it 'rechazada'; a network failure, a malformed
    body or any other status marks it 'sin_respuesta' (ruling 4's Retry-After honoured) -- the key
    itself is never deleted (despensa_llave.marcar's own contract). Never raises."""
    hogar = household.household_of(conn, person_id)
    if hogar is None:
        return {"estado": "sin_hogar"}
    llave = despensa_llave.leer(conn, person_id)
    if llave is None:
        return {"estado": "sin_llave"}

    hoy = datetime.now(timezone.utc).date().isoformat()
    completa = despensa_llave.estado(conn, person_id)["completa_en"] != hoy
    desde = None if completa else _desde(conn, hogar.id)
    estado_http, cuerpo, retry_after = _get_json(_url(desde), llave)

    if estado_http == 200:
        household_resp = cuerpo.get("household") if isinstance(cuerpo, dict) else None
        if household_resp != hogar.id:
            despensa_llave.marcar(conn, person_id, "rechazada", "hogar_distinto")
            return {"estado": "error", "motivo": "hogar_distinto"}
        items = cuerpo.get("items") if isinstance(cuerpo, dict) else None
        if not isinstance(items, list):
            despensa_llave.marcar(conn, person_id, "sin_respuesta", "formato")
            return {"estado": "error", "motivo": "formato"}
        aplicados = _aplicar_items(conn, hogar.id, items, completa)
        despensa_llave.marcar(conn, person_id, "conectada")
        # BODY-DESPENSA-EN-CASA-1 ruling 5: Hogar's own `llave_permiso` on this same read -- an
        # absent or unknown value leaves `nivel` unchanged, never guessed.
        permiso = cuerpo.get("llave_permiso") if isinstance(cuerpo, dict) else None
        if permiso in ("lectura", "escritura"):
            despensa_llave.marcar_nivel(conn, person_id, permiso)
        if completa:
            despensa_llave.avanzar_completa(conn, person_id, hoy)
        return {"estado": "ok", "items": aplicados}

    if estado_http in (401, 403):
        motivo = str(estado_http)
        despensa_llave.marcar(conn, person_id, "rechazada", motivo)
        return {"estado": "error", "motivo": motivo}

    motivo = str(estado_http) if estado_http else "red"
    despensa_llave.marcar(conn, person_id, "sin_respuesta", motivo, reintentar_despues_de=_reintentar_desde(retry_after))
    return {"estado": "error", "motivo": motivo}
