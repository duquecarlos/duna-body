"""BODY-DESPENSA-ENVIO-1, reshaped by BODY-DESPENSA-EN-CASA-1: the outbox a logged meal keeps for
its own pantry draw-down at Hogar (Main's despensa-v1 contract, section 4b v3 -- Body's own copy,
docs/contracts/despensa-v1.md, is the authority for the wire shape). Owns `comida_despensa_envio`:
building a meal's own apply/proposal content, the drain (sending a row's own next action and
reading back its outcome) and the day view's own per-meal status read. Also owns `despensa_tumba`
(BODY-DESPENSA-TUMBA-1): the durable pointer a fully deleted meal's own live Hogar cut leaves
behind, drained by the SAME `procesar_pendientes` before the outbox itself. Calls Hogar ONLY through
body/despensa_adapter.py's own aplicar_o_proponer/revisar/eliminar (ruling 1: despensa_adapter is
the only reader of despensa_llave.leer) -- never httpx, never the plain key.

Ruling 1: a Casa meal (`comida.en_casa = 1`) with explicit pantry product lines cuts the pantry AT
ONCE; a Casa meal with only a description match is a plain, never-auto-applied PROPOSAL; a bought
meal (0) or an unset one (NULL) sends nothing. Ruling 1b: a meal `comida.origen = 'hogar'` never
echoes back here on any path -- its cut already happened in Hogar. Never a health figure, a
password or a key crosses this module.
"""
from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
import uuid
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from . import comidas, db, despensa_adapter, despensa_llave, household, i18n

MAX_LINEAS = 20
CAP_ENVIO_POR_PERSONA = 20

_UNIDAD_MAPA = {"g": "g", "ml": "ml", "unidad": "un"}

_MOMENTO_I18N = {
    "desayuno": "asistente.propuesta.ingesta_momento_desayuno",
    "almuerzo": "asistente.propuesta.ingesta_momento_almuerzo",
    "merienda": "asistente.propuesta.ingesta_momento_merienda",
    "cena": "asistente.propuesta.ingesta_momento_cena",
}

# Historical (estado, estado_hogar) pairs -- a row written before BODY-DESPENSA-EN-CASA-1, kept so
# it still renders (ruling 3's "existing rows of any state are kept as history"). New code never
# writes 'enviada'/'retenida', and estado_hogar stays NULL on every new row.
_ESTADOS_DIA_HISTORICO = {
    ("pendiente", None): "despensa_envio.dia.pendiente",
    ("enviada", "pendiente"): "despensa_envio.dia.en_hogar",
    ("enviada", "aplicada"): "despensa_envio.dia.aplicada",
    ("enviada", "descartada"): "despensa_envio.dia.descartada",
    ("enviada", "vencida"): "despensa_envio.dia.vencida",
    ("rechazada", None): "despensa_envio.dia.rechazada",
    ("retenida", None): "despensa_envio.dia.retenida",
}
# New-row estados whose own day-view text does not depend on any other column.
_ESTADOS_DIA_NUEVO = {
    "propuesta": "despensa_envio.dia.propuesta",
    "decide_en_hogar": "despensa_envio.dia.decide_en_hogar",
    "cerrada_en_hogar": "despensa_envio.dia.cerrada_en_hogar",
    "deshecha": "despensa_envio.dia.deshecha",
    "rechazada": "despensa_envio.dia.rechazada",
}
# Every i18n key this module's own day-view text can show, old or new -- the one list
# tests/test_despensa_envio.py's own i18n-parity test walks.
_ESTADOS_DIA_TEXTO = {
    **_ESTADOS_DIA_HISTORICO,
    **{k: v for k, v in _ESTADOS_DIA_NUEVO.items()},
    "pendiente_nuevo": "despensa_envio.dia.pendiente",
    "sin_respuesta": "despensa_envio.dia.sin_respuesta",
    "descontado": "despensa_envio.dia.descontado",
    "descontado_revisar": "despensa_envio.dia.descontado_revisar",
    "posible_doble": "despensa_envio.dia.posible_doble",
}


def _normalizar(texto: str) -> str:
    """Accent/case-insensitive compare key -- the same recipe body/productos.py's own
    `_normalizar` uses, kept local so this module never reaches into another module's private
    helper."""
    sin_acentos = "".join(c for c in unicodedata.normalize("NFKD", texto) if not unicodedata.combining(c))
    return sin_acentos.casefold().strip()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _origen_id() -> str:
    return f"body-{uuid.uuid4().hex}"


def _cantidad_unidad(cantidad: float, unidad_comida_producto: str) -> tuple[int | None, str | None]:
    """A whole-ish amount becomes an int plus the mapped Hogar unit; anything else (half a unit, an
    odd gram figure) becomes "used some, amount unknown" -- cantidad and unidad both null, never a
    guessed rounding Hogar could read as a real measurement."""
    redondeada = round(cantidad)
    if abs(cantidad - redondeada) < 1e-6:
        return int(redondeada), _UNIDAD_MAPA.get(unidad_comida_producto)
    return None, None


def elegible(conn: sqlite3.Connection, person_id: int) -> bool:
    """A saved key (any estado -- even 'rechazada': the drain alone cares about that) with
    `proponer` = 1."""
    e = despensa_llave.estado(conn, person_id)
    return e["guardada_en"] is not None and bool(e["proponer"])


def _es_origen_hogar(conn: sqlite3.Connection, comida_id: int) -> bool:
    """BODY-DESPENSA-EN-CASA-1 ruling 1b: a meal Hogar itself logged through POST
    /api/hogar/registrar never sends anything back here -- its cut already happened there."""
    fila = conn.execute("SELECT origen FROM comida WHERE id = ?", (comida_id,)).fetchone()
    return fila is not None and fila["origen"] == "hogar"


def _en_casa(conn: sqlite3.Connection, comida_id: int) -> bool | None:
    fila = conn.execute("SELECT en_casa FROM comida WHERE id = ?", (comida_id,)).fetchone()
    if fila is None or fila["en_casa"] is None:
        return None
    return bool(fila["en_casa"])


def _es_compartida(conn: sqlite3.Connection, comida_id: int) -> bool:
    """Ruling 4: the author's own row of a shared pot -- `compartida: true` is display only in
    Hogar, so this never changes which lines are sent, only what the card there shows."""
    return conn.execute(
        "SELECT 1 FROM comida_compartida_porcion WHERE comida_id = ? LIMIT 1", (comida_id,)
    ).fetchone() is not None


def _fusionar(resueltas: list[tuple[int, int | None, str | None]]) -> tuple[list[dict], int]:
    """Merges already-resolved (item_id, cantidad, unidad) tuples by item_id (Hogar refuses
    item_repetido on a duplicate line) and caps at MAX_LINEAS, keeping the first ones in line
    order. Returns (lineas, descartadas) -- the count cut off the end."""
    por_item: dict[int, dict] = {}
    orden: list[int] = []
    for item_id, cantidad, unidad in resueltas:
        if item_id not in por_item:
            por_item[item_id] = {"cantidad": cantidad, "unidad": unidad}
            orden.append(item_id)
        else:
            actual = por_item[item_id]
            if actual["cantidad"] is None or cantidad is None or actual["unidad"] != unidad:
                actual["cantidad"], actual["unidad"] = None, None
            else:
                actual["cantidad"] += cantidad
    lineas = [{"item_id": iid, "cantidad": por_item[iid]["cantidad"], "unidad": por_item[iid]["unidad"],
               "se_acabo": False} for iid in orden]
    if len(lineas) > MAX_LINEAS:
        return lineas[:MAX_LINEAS], len(lineas) - MAX_LINEAS
    return lineas, 0


def _lineas_despensa_de_comida(conn: sqlite3.Connection, comida_id: int) -> tuple[list[dict], int]:
    """Ruling 2's own "default": every comida_producto line of this meal whose product is a
    despensa item -- having at least one of these is what "uses pantry products" measures."""
    filas = conn.execute(
        "SELECT cp.cantidad, cp.unidad, p.origen_ref FROM comida_producto cp "
        "JOIN producto p ON p.id = cp.producto_id "
        "WHERE cp.comida_id = ? AND p.origen = 'despensa' ORDER BY cp.id",
        (comida_id,),
    ).fetchall()
    resueltas = []
    for f in filas:
        try:
            item_id = int(f["origen_ref"])
        except (TypeError, ValueError):
            continue
        resueltas.append((item_id, *_cantidad_unidad(f["cantidad"], f["unidad"])))
    return _fusionar(resueltas)


def _lineas_no_en_despensa(conn: sqlite3.Connection, comida_id: int) -> list[dict]:
    """Ruling 2: a manual (non-despensa) comida_producto line is "what the meal used that matched
    no pantry item" -- the contract's own `no_en_despensa`, capped the same way `usados` is.
    Never derived from free text: only an explicit, named product line the picker/agent already
    resolved and that the picker's own matching (body/productos.py) did NOT tie to a pantry item."""
    filas = conn.execute(
        "SELECT cp.cantidad, cp.unidad, p.nombre, p.nombre_es, p.nombre_en FROM comida_producto cp "
        "JOIN producto p ON p.id = cp.producto_id "
        "WHERE cp.comida_id = ? AND p.origen != 'despensa' ORDER BY cp.id",
        (comida_id,),
    ).fetchall()
    out = []
    for f in filas[:MAX_LINEAS]:
        nombre = f["nombre_es"] or f["nombre_en"] or f["nombre"]
        cantidad, unidad = _cantidad_unidad(f["cantidad"], f["unidad"])
        out.append({"nombre": nombre[:60], "cantidad": cantidad, "unidad": unidad})
    return out


def _momento_label(t: i18n.T, clave: str | None) -> str | None:
    if clave is None:
        return None
    key = _MOMENTO_I18N.get(clave)
    return i18n.capitalizar(t(key) if key else clave)


def _nombres_producto_de_comida(conn: sqlite3.Connection, comida_id: int, lang: str) -> list[str]:
    nombres = []
    for r in conn.execute(
        "SELECT p.nombre, p.nombre_es, p.nombre_en FROM comida_producto cp "
        "JOIN producto p ON p.id = cp.producto_id WHERE cp.comida_id = ? ORDER BY cp.id",
        (comida_id,),
    ):
        nombre = (r["nombre_en"] or r["nombre_es"] or r["nombre"]) if lang == "en" else \
            (r["nombre_es"] or r["nombre_en"] or r["nombre"])
        nombres.append(nombre)
    return nombres


def _cortar_120(texto: str) -> str:
    """Cut to 120 characters on a word boundary -- no ellipsis, nothing invented."""
    if len(texto) <= 120:
        return texto
    cortado = texto[:120]
    espacio = cortado.rfind(" ")
    return cortado[:espacio] if espacio > 0 else cortado


def _comida_txt(label: str | None, descripcion: str | None, nombres: list[str]) -> str:
    cuerpo = descripcion.strip() if descripcion and descripcion.strip() else ", ".join(nombres)
    texto = f"{label}: {cuerpo}" if label else cuerpo
    return _cortar_120(texto)


def _momento_iso(ts_local: str | None, day: str, tz_name: str) -> str:
    """The meal's own ts_local with the person's own offset, else the day at 12:00."""
    tz = ZoneInfo(tz_name or "America/Bogota")
    if ts_local:
        return datetime.fromisoformat(ts_local).replace(tzinfo=tz).isoformat(timespec="seconds")
    return datetime.fromisoformat(f"{day}T12:00:00").replace(tzinfo=tz).isoformat(timespec="seconds")


# ---- ruling 2's description-only fallback (a Casa meal with no despensa product line) ----------

def _pantry_items(conn: sqlite3.Connection, hogar_id: str, lang: str) -> list[dict]:
    """Every pantry item's own `id` here is Hogar's own item id (origen_ref), the SAME number space
    `_lineas_despensa_de_comida` above sends in a proposal's `usados` -- never producto's own local
    primary key, which would name the wrong item once it reaches Hogar."""
    filas = conn.execute(
        "SELECT origen_ref, nombre, nombre_es, nombre_en, alias FROM producto "
        "WHERE hogar_id = ? AND origen = 'despensa'",
        (hogar_id,),
    ).fetchall()
    out = []
    for f in filas:
        try:
            item_id = int(f["origen_ref"])
        except (TypeError, ValueError):
            continue
        alias = json.loads(f["alias"]) if f["alias"] else []
        nombres = [n for n in (f["nombre"], f["nombre_es"], f["nombre_en"], *alias) if n]
        nombre_mostrado = (f["nombre_en"] or f["nombre"]) if lang == "en" else (f["nombre_es"] or f["nombre"])
        out.append({"id": item_id, "nombre_mostrado": nombre_mostrado, "nombres_norm": [_normalizar(n) for n in nombres]})
    return out


def _items_en_descripcion(items: list[dict], descripcion: str) -> list[int]:
    """Every pantry item whose name/alias appears as a WHOLE word or phrase in `descripcion`,
    ignoring accents and case."""
    texto = _normalizar(descripcion or "")
    encontrados = []
    for it in items:
        for nombre in it["nombres_norm"]:
            if nombre and re.search(r"(?<!\w)" + re.escape(nombre) + r"(?!\w)", texto):
                encontrados.append(it["id"])
                break
    return encontrados


def _lineas_estimadas_de_descripcion(conn: sqlite3.Connection, person_id: int, descripcion: str | None) -> list[dict]:
    hogar = household.household_of(conn, person_id)
    if hogar is None:
        return []
    lang = conn.execute("SELECT language FROM person WHERE id = ?", (person_id,)).fetchone()["language"]
    items = _pantry_items(conn, hogar.id, lang)
    ids = _items_en_descripcion(items, descripcion or "")[:MAX_LINEAS]
    return [{"item_id": iid, "cantidad": None, "unidad": None, "se_acabo": False} for iid in ids]


# ---- ruling 3: building what this meal's own outbox row must now contain -----------------------

def _construir_contenido(conn: sqlite3.Connection, person_id: int, comida_id: int, day: str,
                          ts_local: str | None, descripcion: str | None, lineas: list[dict],
                          no_en_despensa: list[dict], estimado: bool, compartida: bool) -> dict:
    persona = conn.execute("SELECT language, timezone FROM person WHERE id = ?", (person_id,)).fetchone()
    lang, tz_name = persona["language"], persona["timezone"]
    t = i18n.T(lang)
    fila_comida = conn.execute("SELECT momento FROM comida WHERE id = ?", (comida_id,)).fetchone()
    momento_col = fila_comida["momento"] if fila_comida is not None else None
    clave = momento_col if momento_col is not None else comidas.momento_de(conn, person_id, ts_local)
    label = _momento_label(t, clave)
    nombres = _nombres_producto_de_comida(conn, comida_id, lang)
    return {
        "lineas_json": json.dumps(lineas),
        "no_en_despensa_json": json.dumps(no_en_despensa),
        "comida_txt": _comida_txt(label, descripcion, nombres),
        "momento": _momento_iso(ts_local, day, tz_name),
        "estimado": estimado,
        "compartida": compartida,
    }


def _ultima_fila(conn: sqlite3.Connection, comida_id: int) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM comida_despensa_envio WHERE comida_id = ? ORDER BY revision DESC LIMIT 1",
        (comida_id,),
    ).fetchone()


def _insertar_fila(conn: sqlite3.Connection, comida_id: int, revision: int, origen_id: str,
                    accion: str, aplicar: bool, contenido: dict) -> None:
    conn.execute(
        "INSERT INTO comida_despensa_envio (comida_id, revision, origen_id, origen, estado, accion, "
        "aplicar, estimado, compartida, lineas_json, no_en_despensa_json, comida_txt, momento, "
        "intentos, creada_en) VALUES (?, ?, ?, 'comida', 'pendiente', ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)",
        (comida_id, revision, origen_id, accion, int(aplicar), int(contenido["estimado"]),
         int(contenido["compartida"]), contenido["lineas_json"], contenido["no_en_despensa_json"],
         contenido["comida_txt"], contenido["momento"], _now()),
    )


def _actualizar_contenido(conn: sqlite3.Connection, fila_id: int, accion: str, aplicar: bool,
                           contenido: dict) -> None:
    conn.execute(
        "UPDATE comida_despensa_envio SET estado = 'pendiente', accion = ?, aplicar = ?, estimado = ?, "
        "compartida = ?, lineas_json = ?, no_en_despensa_json = ?, comida_txt = ?, momento = ? WHERE id = ?",
        (accion, int(aplicar), int(contenido["estimado"]), int(contenido["compartida"]),
         contenido["lineas_json"], contenido["no_en_despensa_json"], contenido["comida_txt"],
         contenido["momento"], fila_id),
    )


# Rows in one of these estados already reached Hogar in some form; a further edit is a PUT. A row
# still 'pendiente' never left this machine (or is mid-retry) and is simply overwritten in place --
# it was never sent with its old content, so there is nothing in Hogar yet to revise.
_ESTADOS_YA_EN_HOGAR = ("aplicada", "propuesta", "decide_en_hogar")
# A row in one of these is terminal -- Hogar will never accept another PUT/DELETE on its own
# origen_id (cerrada_en_hogar: Main's 3 Dec ruling; deshecha: already undone). A further edit starts
# a fresh origen_id, as a new revision of the SAME comida_id (history is kept, never overwritten).
_ESTADOS_TERMINALES = ("cerrada_en_hogar", "deshecha")


def actualizar_para_comida(conn: sqlite3.Connection, person_id: int, comida_id: int, day: str,
                            ts_local: str | None, descripcion: str | None, *,
                            compartida: bool | None = None) -> None:
    """Called from db.py's `_crear_comida_tx` and `corregir_comida`, in the SAME transaction as the
    meal. Ruling 1b: skipped outright for a meal Hogar itself logged. Ruling 2: skipped unless
    `comida.en_casa` is explicitly true -- a bought or unstated meal sends nothing, however many
    pantry products it names. A meal save never calls the network and never fails because of the
    outbox -- every write here is plain SQL on the connection already inside the caller's own
    transaction; the actual send is scheduled by the caller's OWN caller (the web route, through
    FastAPI BackgroundTasks) right after this transaction commits."""
    if not elegible(conn, person_id):
        return
    if _es_origen_hogar(conn, comida_id):
        return
    anterior = _ultima_fila(conn, comida_id)
    if not _en_casa(conn, comida_id):
        _marcar_eliminar_si_corresponde(conn, comida_id, anterior)
        return
    lineas, _descartadas = _lineas_despensa_de_comida(conn, comida_id)
    no_en_despensa = _lineas_no_en_despensa(conn, comida_id)
    estimado = False
    if not lineas:
        lineas = _lineas_estimadas_de_descripcion(conn, person_id, descripcion)
        estimado = bool(lineas)
    if not lineas and not no_en_despensa:
        _marcar_eliminar_si_corresponde(conn, comida_id, anterior)
        return
    # Ruling 4: `compartida` is given explicitly by comida_compartida.compartir_comida's own
    # author call -- at THAT point in its own transaction, the comida_compartida_porcion row that
    # `_es_compartida` would otherwise look for does not exist yet (it is inserted right after this
    # call returns). Any OTHER caller (an edit, through db.corregir_comida) leaves it out and gets
    # the query, which by then finds that same row correctly.
    if compartida is None:
        compartida = _es_compartida(conn, comida_id)
    contenido = _construir_contenido(conn, person_id, comida_id, day, ts_local, descripcion, lineas,
                                      no_en_despensa, estimado, compartida)
    aplicar = not estimado
    if anterior is None:
        _insertar_fila(conn, comida_id, 1, _origen_id(), "post", aplicar, contenido)
        return
    if anterior["estado"] == "pendiente":
        # A pending 'delete' means the cut WAS live at Hogar before this same edit flipped the
        # meal back to something sendable (bought -> Casa again, before the drain even ran) --
        # Hogar still holds that cut, so the right next action is a PUT (revise it), never a
        # second POST under the same origen_id.
        accion = "put" if anterior["accion"] == "delete" else anterior["accion"]
        _actualizar_contenido(conn, anterior["id"], accion, aplicar, contenido)
    elif anterior["estado"] in _ESTADOS_YA_EN_HOGAR:
        _actualizar_contenido(conn, anterior["id"], "put", aplicar, contenido)
    elif anterior["estado"] in _ESTADOS_TERMINALES:
        _insertar_fila(conn, comida_id, anterior["revision"] + 1, _origen_id(), "post", aplicar, contenido)
    else:  # 'rechazada' (malformed before) -- retry fresh on the SAME row/origen_id
        _actualizar_contenido(conn, anterior["id"], "post", aplicar, contenido)


def _marcar_eliminar_si_corresponde(conn: sqlite3.Connection, comida_id: int, anterior: sqlite3.Row | None) -> None:
    """Ruling 3: a meal switched to bought, or edited away from every pantry product/match, with a
    cut already live at Hogar -- queues a DELETE on the SAME row (comida survives this edit, so the
    durable drain can retry it like any other row). A row never sent, or already settled, is simply
    left (or quietly dropped if it was never sent at all)."""
    if anterior is None:
        return
    if anterior["estado"] == "pendiente" and anterior["accion"] == "post":
        conn.execute("DELETE FROM comida_despensa_envio WHERE id = ?", (anterior["id"],))
    elif anterior["estado"] in _ESTADOS_YA_EN_HOGAR:
        conn.execute(
            "UPDATE comida_despensa_envio SET estado = 'pendiente', accion = 'delete' WHERE id = ?",
            (anterior["id"],),
        )
    # already 'pendiente'+'delete' (idempotent no-op), or terminal/rechazada: nothing to do.


def borrar_para_comida(conn: sqlite3.Connection, person_id: int, comida_id: int) -> bool:
    """A meal fully deleted (db.borrar_comida / db._borrar_comida_tx). Ruling 1b: a Hogar-origin
    meal never had a row. When the cut was never live at Hogar (never sent, already a plain
    proposal still pending there, or already closed/undone), the outbox row is simply deleted --
    nothing left to do. When the cut IS live (applied, or needing a decision in Hogar), the comida
    row is about to disappear (and so its outbox row, FK'd to it), so BODY-DESPENSA-TUMBA-1 writes a
    durable, person-scoped `despensa_tumba` row -- the SAME origen_id, the meal's own day -- in this
    SAME transaction, for the drain (`procesar_pendientes` below) to retry until Hogar answers.
    Returns True exactly when that tombstone was written, False otherwise (including a Hogar-origin
    meal) -- every caller schedules `procesar_pendientes_en_segundo_plano(person_id)` on True,
    exactly as after a save."""
    fila = _ultima_fila(conn, comida_id)
    conn.execute("DELETE FROM comida_despensa_envio WHERE comida_id = ?", (comida_id,))
    if fila is None or fila["estado"] not in _ESTADOS_YA_EN_HOGAR:
        return False
    dia = conn.execute("SELECT day FROM comida WHERE id = ?", (comida_id,)).fetchone()["day"]
    conn.execute(
        "INSERT OR IGNORE INTO despensa_tumba (person_id, origen_id, dia, creada_en) VALUES (?, ?, ?, ?)",
        (person_id, fila["origen_id"], dia, _now()),
    )
    return True


# ---- the drain: one row's own next action against Hogar ----------------------------------------

def _filas_pendientes(conn: sqlite3.Connection, person_id: int, limite: int) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT cde.* FROM comida_despensa_envio cde JOIN comida c ON c.id = cde.comida_id "
        "WHERE c.person_id = ? AND cde.estado = 'pendiente' ORDER BY cde.creada_en LIMIT ?",
        (person_id, limite),
    ).fetchall()


def _cuerpo_propuesta(fila: sqlite3.Row, *, aplicar: bool) -> dict:
    cuerpo = {
        "origen": "body", "origen_id": fila["origen_id"], "momento": fila["momento"],
        "comida": fila["comida_txt"], "usados": json.loads(fila["lineas_json"]),
    }
    no_en_despensa = json.loads(fila["no_en_despensa_json"]) if fila["no_en_despensa_json"] else []
    if no_en_despensa:
        cuerpo["no_en_despensa"] = no_en_despensa
    if fila["estimado"]:
        cuerpo["estimado"] = True
    if fila["compartida"]:
        cuerpo["compartida"] = True
    if aplicar:
        cuerpo["aplicar"] = True
    return cuerpo


def _guardar_aplicada(conn: sqlite3.Connection, fila_id: int, resultado: dict) -> None:
    conn.execute(
        "UPDATE comida_despensa_envio SET estado = 'aplicada', propuesta_id = ?, aplicadas = ?, "
        "por_revisar_json = ?, posible_doble = ?, enlace = ?, actualizada_en = ? WHERE id = ?",
        (resultado.get("propuesta_id"), resultado.get("aplicadas"),
         json.dumps(resultado.get("por_revisar") or []),
         int(bool(resultado.get("posible_doble"))) if "posible_doble" in resultado else 0,
         resultado.get("enlace"), _now(), fila_id),
    )


def _guardar_propuesta(conn: sqlite3.Connection, fila_id: int, resultado: dict) -> None:
    conn.execute(
        "UPDATE comida_despensa_envio SET estado = 'propuesta', propuesta_id = ?, enlace = ?, "
        "actualizada_en = ? WHERE id = ?",
        (resultado.get("propuesta_id"), resultado.get("enlace"), _now(), fila_id),
    )


def _guardar_decide_en_hogar(conn: sqlite3.Connection, fila_id: int, *, items: list | None = None,
                              enlace: str | None = None) -> None:
    conn.execute(
        "UPDATE comida_despensa_envio SET estado = 'decide_en_hogar', cambio_items_json = ?, "
        "enlace = ?, actualizada_en = ? WHERE id = ?",
        (json.dumps(items) if items is not None else None, enlace, _now(), fila_id),
    )


def _procesar_fila(conn: sqlite3.Connection, person_id: int, fila: sqlite3.Row) -> str:
    """Sends this ONE row's own next action, writes the outcome, and returns a bucket name:
    'hecho' (something changed, settled or terminal), 'en_espera' (network/backoff -- stop the
    run), 'reintentar' (keep going; the row is still 'pendiente' with new content to send next
    pass -- a 404 on PUT, or the lectura fallback after a 403)."""
    if fila["accion"] == "delete":
        status, cuerpo, reintentar = despensa_adapter.eliminar(conn, person_id, fila["origen_id"])
        if status in (200, 404):
            conn.execute(
                "UPDATE comida_despensa_envio SET estado = 'deshecha', actualizada_en = ? WHERE id = ?",
                (_now(), fila["id"]))
            return "hecho"
        if status == 409 and cuerpo.get("error") == despensa_adapter.ERROR_CAMBIO:
            _guardar_decide_en_hogar(conn, fila["id"], items=cuerpo.get("items"), enlace=cuerpo.get("enlace"))
            return "hecho"
        if status == 403:
            _guardar_decide_en_hogar(conn, fila["id"], enlace=cuerpo.get("enlace"))
            return "hecho"
        conn.execute("UPDATE comida_despensa_envio SET intentos = intentos + 1, ultimo_error = ? WHERE id = ?",
                     (str(status) if status else "red", fila["id"]))
        _marcar_llave_en_espera(conn, person_id, status, reintentar)
        return "en_espera"

    if fila["accion"] == "put":
        cuerpo_envio = _cuerpo_propuesta(fila, aplicar=bool(fila["aplicar"]))
        status, cuerpo, reintentar = despensa_adapter.revisar(conn, person_id, fila["origen_id"], cuerpo_envio)
        if status == 200:
            if cuerpo.get("estado") == "pendiente":
                _guardar_propuesta(conn, fila["id"], cuerpo)
            else:
                _guardar_aplicada(conn, fila["id"], cuerpo)
            return "hecho"
        if status == 409 and cuerpo.get("error") == despensa_adapter.ERROR_CAMBIO:
            _guardar_decide_en_hogar(conn, fila["id"], items=cuerpo.get("items"), enlace=cuerpo.get("enlace"))
            return "hecho"
        if status == 409 and cuerpo.get("error") == despensa_adapter.ERROR_CERRADA:
            conn.execute(
                "UPDATE comida_despensa_envio SET estado = 'cerrada_en_hogar', cerrada_estado = ?, "
                "actualizada_en = ? WHERE id = ?", (cuerpo.get("estado"), _now(), fila["id"]))
            return "hecho"
        if status == 404:
            # Ruling 3: the cut was never stored -- resend as a fresh POST with the SAME origen_id.
            conn.execute("UPDATE comida_despensa_envio SET accion = 'post' WHERE id = ?", (fila["id"],))
            return "reintentar"
        if status == 403:
            _guardar_decide_en_hogar(conn, fila["id"], enlace=cuerpo.get("enlace"))
            return "hecho"
        conn.execute("UPDATE comida_despensa_envio SET intentos = intentos + 1, ultimo_error = ? WHERE id = ?",
                     (str(status) if status else "red", fila["id"]))
        _marcar_llave_en_espera(conn, person_id, status, reintentar)
        return "en_espera"

    # accion == 'post'
    cuerpo_envio = _cuerpo_propuesta(fila, aplicar=bool(fila["aplicar"]))
    status, cuerpo, reintentar = despensa_adapter.aplicar_o_proponer(conn, person_id, cuerpo_envio)
    if status in (200, 201):
        if cuerpo.get("estado") == "pendiente":
            _guardar_propuesta(conn, fila["id"], cuerpo)
        else:
            _guardar_aplicada(conn, fila["id"], cuerpo)
        return "hecho"
    if status == 403 and cuerpo.get("error") == despensa_adapter.ERROR_APLICAR_REQUIERE_ESCRITURA:
        # Ruling 3: resend the SAME meal as a plain proposal, same origen_id.
        conn.execute("UPDATE comida_despensa_envio SET aplicar = 0 WHERE id = ?", (fila["id"],))
        return "reintentar"
    if status == 422:
        conn.execute(
            "UPDATE comida_despensa_envio SET estado = 'rechazada', ultimo_error = ?, "
            "intentos = intentos + 1 WHERE id = ?", (str(cuerpo.get("error", "cuerpo_invalido")), fila["id"]))
        return "hecho"
    conn.execute("UPDATE comida_despensa_envio SET intentos = intentos + 1, ultimo_error = ? WHERE id = ?",
                 (str(status) if status else "red", fila["id"]))
    _marcar_llave_en_espera(conn, person_id, status, reintentar)
    return "en_espera"


def _marcar_llave_en_espera(conn: sqlite3.Connection, person_id: int, status: int, reintentar: str | None) -> None:
    if status in (401,):
        despensa_llave.marcar(conn, person_id, "rechazada", str(status))
    else:
        motivo = str(status) if status else "red"
        despensa_llave.marcar(conn, person_id, "sin_respuesta", motivo, reintentar_despues_de=reintentar)


# ---- BODY-DESPENSA-TUMBA-1: the durable tombstone, drained before the outbox itself ------------

TUMBA_DIAS_PERDIDA = 14


def _tumbas_pendientes(conn: sqlite3.Connection, person_id: int, limite: int) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM despensa_tumba WHERE person_id = ? AND estado = 'pendiente' "
        "ORDER BY creada_en LIMIT ?",
        (person_id, limite),
    ).fetchall()


def _marcar_tumbas_perdidas(conn: sqlite3.Connection, person_id: int) -> None:
    """Ruling 4: a tombstone still 'pendiente' TUMBA_DIAS_PERDIDA days after it was written is
    never sent again -- kept, 'perdida', for the visible flag of the next slice
    (BODY-DESPENSA-TUMBA-AVISO-1)."""
    limite = (datetime.now(timezone.utc) - timedelta(days=TUMBA_DIAS_PERDIDA)).isoformat(timespec="seconds")
    conn.execute(
        "UPDATE despensa_tumba SET estado = 'perdida', actualizada_en = ? "
        "WHERE person_id = ? AND estado = 'pendiente' AND creada_en < ?",
        (_now(), person_id, limite),
    )


def _procesar_tumba(conn: sqlite3.Connection, person_id: int, fila: sqlite3.Row) -> str:
    """Ruling 4's own answers for one tombstone row. 200/204/404 -- Hogar no longer has the cut
    (the contract's repeat DELETE also answers 200, docs/contracts/despensa-v1.md:278-282) -- the
    row is deleted, 'hecho'. 403 requiere_escritura -- despensa_adapter.eliminar already marked the
    key 'lectura'; the row stays 'pendiente' with ultimo_error '403', 'hecho' (not a backoff: a
    future escritura key can still retry it). Anything else (0 no key, 401, 429, 5xx, network) --
    intentos + 1, ultimo_error, the key's own backoff exactly as `_marcar_llave_en_espera` does for
    the outbox, 'en_espera' (stop this run)."""
    status, cuerpo, reintentar = despensa_adapter.eliminar(conn, person_id, fila["origen_id"])
    if status in (200, 204, 404):
        conn.execute("DELETE FROM despensa_tumba WHERE id = ?", (fila["id"],))
        return "hecho"
    if status == 403:
        conn.execute(
            "UPDATE despensa_tumba SET ultimo_error = ?, actualizada_en = ? WHERE id = ?",
            ("403", _now(), fila["id"]),
        )
        return "hecho"
    conn.execute(
        "UPDATE despensa_tumba SET intentos = intentos + 1, ultimo_error = ?, actualizada_en = ? WHERE id = ?",
        (str(status) if status else "red", _now(), fila["id"]),
    )
    _marcar_llave_en_espera(conn, person_id, status, reintentar)
    return "en_espera"


def procesar_pendientes(conn: sqlite3.Connection, person_id: int) -> dict:
    """The drain (ruling 3/4): sends this person's own pending tombstones FIRST (BODY-DESPENSA-
    TUMBA-1, oldest first), then the outbox's own 'pendiente' rows, oldest first, sharing
    CAP_ENVIO_POR_PERSONA and the key's own Retry-After backoff between the two. Called right
    after a meal's own save or delete commits (through FastAPI BackgroundTasks, best effort), from
    mcp.py's apply path, and periodically by body/pull.py's own drain -- safe to call twice: each
    row is guarded by its own `estado = 'pendiente'` the UPDATE only ever flips once per call.
    Returns counts only -- never a line's own content."""
    llave_estado = despensa_llave.estado(conn, person_id)
    if llave_estado["guardada_en"] is None:
        return {"procesadas": 0, "en_espera": 0}
    if llave_estado["reintentar_despues_de"] and \
            datetime.now(timezone.utc) < datetime.fromisoformat(llave_estado["reintentar_despues_de"]):
        return {"procesadas": 0, "en_espera": 0}
    procesadas = en_espera = 0
    restantes = CAP_ENVIO_POR_PERSONA
    with conn:
        _marcar_tumbas_perdidas(conn, person_id)
        for fila in _tumbas_pendientes(conn, person_id, restantes):
            resultado = _procesar_tumba(conn, person_id, fila)
            restantes -= 1
            if resultado == "en_espera":
                en_espera += 1
                return {"procesadas": procesadas, "en_espera": en_espera}
            procesadas += 1
            if restantes <= 0:
                break
        while restantes > 0:
            filas = _filas_pendientes(conn, person_id, restantes)
            if not filas:
                break
            avanzo = False
            for fila in filas:
                resultado = _procesar_fila(conn, person_id, fila)
                restantes -= 1
                if resultado == "en_espera":
                    en_espera += 1
                    return {"procesadas": procesadas, "en_espera": en_espera}
                procesadas += 1
                if resultado == "reintentar":
                    avanzo = True
                if restantes <= 0:
                    break
            if not avanzo:
                break
    return {"procesadas": procesadas, "en_espera": en_espera}


def procesar_pendientes_en_segundo_plano(person_id: int) -> None:
    """The one shape every FastAPI BackgroundTasks caller uses (rutas/comida.py's save route,
    rutas/asistente.py's propuesta_aplicar and its undo): a request's own `conn` is already closed
    by the time a background task runs (BODY-CONEXIONES-CERRADAS-1's own per-request connection,
    closed the instant the route function returns -- before Starlette ever gets to a background
    task), so this opens a FRESH connection of its own, exactly like body/pull.py's own per-person
    jobs do. Never raises: a failure here is retried by pull.py's own periodic drain."""
    conn = db.connect()
    try:
        db.ensure_ready(conn)
        procesar_pendientes(conn, person_id)
    except Exception:
        pass
    finally:
        conn.close()


# ---- the day view's own per-meal line -----------------------------------------------------------

def _info_nueva(f: sqlite3.Row) -> dict:
    estado = f["estado"]
    if estado == "pendiente":
        clave = "despensa_envio.dia.sin_respuesta" if f["ultimo_error"] else "despensa_envio.dia.pendiente"
        return {"clave": clave, "n": None, "enlace": None}
    if estado == "aplicada":
        if f["posible_doble"]:
            return {"clave": "despensa_envio.dia.posible_doble", "n": None, "enlace": f["enlace"]}
        por_revisar = json.loads(f["por_revisar_json"]) if f["por_revisar_json"] else []
        if por_revisar:
            return {"clave": "despensa_envio.dia.descontado_revisar", "n": len(por_revisar), "enlace": f["enlace"]}
        return {"clave": "despensa_envio.dia.descontado", "n": None, "enlace": f["enlace"]}
    clave = _ESTADOS_DIA_NUEVO.get(estado, "despensa_envio.dia.pendiente")
    enlace = f["enlace"] if estado in ("propuesta", "decide_en_hogar", "cerrada_en_hogar") else None
    return {"clave": clave, "n": None, "enlace": enlace}


def estado_dia(conn: sqlite3.Connection, person_id: int, day: str) -> dict[int, dict]:
    """One statement for the whole day: comida_id -> {"clave", "n", "enlace"} for its own muted
    line, the newest revision deciding when a meal has more than one row."""
    filas = conn.execute(
        "SELECT cde.comida_id, cde.estado, cde.estado_hogar, cde.ultimo_error, cde.posible_doble, "
        "cde.por_revisar_json, cde.enlace FROM comida_despensa_envio cde "
        "JOIN comida c ON c.id = cde.comida_id WHERE c.person_id = ? AND c.day = ? "
        "ORDER BY cde.comida_id, cde.revision DESC",
        (person_id, day),
    ).fetchall()
    out: dict[int, dict] = {}
    for f in filas:
        if f["comida_id"] in out:
            continue  # the first row seen per comida_id, at DESC revision order, is the newest
        # 'enviada'/'retenida' are the two estado values new code never writes again -- any row
        # carrying one is history from before this ruling, looked up by its own (estado,
        # estado_hogar) pair; everything else (including a historical 'pendiente'/'rechazada',
        # whose OLD and NEW meaning are the same text) goes through the new per-estado logic.
        if f["estado"] in ("enviada", "retenida"):
            clave = _ESTADOS_DIA_HISTORICO.get((f["estado"], f["estado_hogar"]))
            out[f["comida_id"]] = {"clave": clave, "n": None, "enlace": None} if clave else \
                {"clave": "despensa_envio.dia.pendiente", "n": None, "enlace": None}
        else:
            out[f["comida_id"]] = _info_nueva(f)
    return out
