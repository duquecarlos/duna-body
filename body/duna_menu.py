"""The shared Duna product switcher (ORCH-CARLOS-DELEGATES-TIER-1-1): the "Duna ▾" menu every Duna
product carries, one tap from Body to every other Duna product he has. Reads two things that never
carry health data of their own -- the person's own `duna_productos` claim (body/cuenta.py's
`guardar_productos` writes it; this module only reads it) and Cuenta's public product directory --
and turns them into the menu's rows. A failed directory read never breaks a page: it falls back to
the claim alone (ruling 3), and the next read is never sooner than CACHE_SEGUNDOS later (ruling 2).
"""
from __future__ import annotations

import time
from urllib.parse import quote

import httpx

CLIENT_ID_BODY = "body"
NOMBRE_BODY = "Body"
HREF_BODY = "/"
CACHE_SEGUNDOS = 60.0
_HTTP_TIMEOUT = 2.0

# Process-level cache (ruling 2): `productos` is the last successfully read list, or None if no
# read has ever succeeded; `fetched_at` is the monotonic time of the last ATTEMPT (success or
# failure) -- so a failure is not retried for another CACHE_SEGUNDOS either, same as a success.
_cache: dict = {"productos": None, "fetched_at": float("-inf")}


def _reset_cache_for_tests() -> None:
    _cache["productos"] = None
    _cache["fetched_at"] = float("-inf")


def _get_json(url: str) -> dict:
    """The one network seam this module has, separate from body/cuenta.py's own -- tests replace
    this, never body.cuenta._get_json, so a test that only cares about sign-in or the household
    mirror is never asked to also stub the product directory."""
    with httpx.Client(timeout=_HTTP_TIMEOUT) as c:
        r = c.get(url)
        r.raise_for_status()
        return r.json()


def _item_valido(item) -> bool:
    if not isinstance(item, dict):
        return False
    client_id, nombre, orden = item.get("client_id"), item.get("nombre"), item.get("orden")
    if not isinstance(client_id, str) or not client_id:
        return False
    if not isinstance(nombre, str) or not nombre:
        return False
    if isinstance(orden, bool) or not isinstance(orden, (int, float)):
        return False
    return True


def obtener_lista_productos(issuer: str, ahora: float | None = None) -> list[dict] | None:
    """Cuenta's public product directory (ruling 2): `GET {issuer}/api/productos`, no credentials,
    cached CACHE_SEGUNDOS. An entry missing a non-empty string `client_id`/`nombre` or a number
    `orden` is dropped; the rest is sorted by `orden`. A failed read (network error, non-2xx, bad
    JSON, not a dict, no list under "productos") keeps the LAST GOOD list -- None if there has
    never been one -- and is not retried for another CACHE_SEGUNDOS. Never raises."""
    ahora = time.monotonic() if ahora is None else ahora
    if ahora - _cache["fetched_at"] < CACHE_SEGUNDOS:
        return _cache["productos"]
    # Fix (c), BODY-UNA-DUNA-MENU-1-M: set BEFORE the read, not after -- a request that arrives
    # while this one is still reading sees fetched_at already current and answers with the last
    # good list (or the claim alone) at once, instead of waiting on this read too.
    _cache["fetched_at"] = ahora
    try:
        data = _get_json(f"{issuer}/api/productos")
        items = data.get("productos") if isinstance(data, dict) else None
        if isinstance(items, list):
            validos = [i for i in items if _item_valido(i)]
            validos.sort(key=lambda i: i["orden"])
            _cache["productos"] = validos
    except Exception:
        pass
    return _cache["productos"]


def _link(client_id: str, url_inicio, issuer: str) -> str:
    prefijo = f"{issuer}/ir/"
    if isinstance(url_inicio, str) and url_inicio.startswith(prefijo):
        return url_inicio
    return f"{prefijo}{quote(client_id, safe='')}"


def construir_filas(claim: list | None, lista: list[dict] | None, actual: str, issuer: str) -> list[dict]:
    """Pure (ruling 3): (claim, list, current, issuer) -> rows. With a list, the claim's own
    products that are ALSO in that list, sorted by `orden`, named by `nombre`, linked by
    `url_inicio` when it already points at `{issuer}/ir/`, rebuilt from `client_id` otherwise. With
    no list at all, the claim alone, in its own order, each named after its own key, capitalised.
    `CLIENT_ID_BODY` is always a row, forced to its own fixed name and its own local link `/`
    wherever it lands -- inserted first when the claim and the list both never mention it at all.
    Never raises, never returns an empty list."""
    claim_limpio = [c for c in (claim or []) if isinstance(c, str) and c]

    if lista is not None:
        por_id = {item["client_id"]: item for item in lista}
        candidatos = sorted((por_id[c] for c in claim_limpio if c in por_id), key=lambda i: i["orden"])
        filas = [
            {"client_id": i["client_id"], "nombre": i["nombre"],
             "href": _link(i["client_id"], i.get("url_inicio"), issuer)}
            for i in candidatos
        ]
    else:
        filas = [{"client_id": c, "nombre": c.capitalize(), "href": _link(c, None, issuer)} for c in claim_limpio]

    for fila in filas:
        if fila["client_id"] == CLIENT_ID_BODY:
            fila["nombre"], fila["href"] = NOMBRE_BODY, HREF_BODY
            break
    else:
        filas.insert(0, {"client_id": CLIENT_ID_BODY, "nombre": NOMBRE_BODY, "href": HREF_BODY})

    for fila in filas:
        fila["actual"] = fila["client_id"] == actual
    return filas
