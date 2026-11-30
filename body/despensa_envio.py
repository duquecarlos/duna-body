"""BODY-DESPENSA-ENVIO-1: the outbox of pantry draw-down proposals a logged meal makes to Hogar
(Main's despensa-v1 contract, section 4b -- Body's own copy, docs/contracts/despensa-v1.md, is the
authority for the wire shape). Owns `comida_despensa_envio`: building a meal's own lines, matching
a past meal's description against the household's pantry, the drain (sending pending rows and
reading back their outcome) and the day view's own per-meal status read. Calls Hogar ONLY through
body/despensa_adapter.py's own proponer/consultar (ruling 1: despensa_adapter is the only reader
of despensa_llave.leer) -- never httpx, never the plain key.

Proposals only: nothing in Hogar changes until the person applies the card there. Never a health
figure, a password or a key crosses this module.
"""
from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
import uuid
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from . import comidas, despensa_adapter, despensa_llave, household, i18n

MAX_LINEAS = 20
RANGO_PASADAS_DIAS_DEFECTO = 7
RANGO_PASADAS_DIAS_MAX = 60
VENTANA_DESHACER_MIN = 2  # ruling 6: a 'pendiente' row is only ever sent once it is this old
VENTANA_RESULTADO_DIAS = 8
VENTANA_CONSULTA_HORAS = 6
CAP_ENVIO_POR_PERSONA = 20
CAP_CONSULTA_POR_PERSONA = 20

_UNIDAD_MAPA = {"g": "g", "ml": "ml", "unidad": "un"}

_MOMENTO_I18N = {
    "desayuno": "asistente.propuesta.ingesta_momento_desayuno",
    "almuerzo": "asistente.propuesta.ingesta_momento_almuerzo",
    "merienda": "asistente.propuesta.ingesta_momento_merienda",
    "cena": "asistente.propuesta.ingesta_momento_cena",
}

_ESTADOS_DIA_TEXTO = {
    ("pendiente", None): "despensa_envio.dia.pendiente",
    ("enviada", "pendiente"): "despensa_envio.dia.en_hogar",
    ("enviada", "aplicada"): "despensa_envio.dia.aplicada",
    ("enviada", "descartada"): "despensa_envio.dia.descartada",
    ("enviada", "vencida"): "despensa_envio.dia.vencida",
    ("rechazada", None): "despensa_envio.dia.rechazada",
    ("retenida", None): "despensa_envio.dia.retenida",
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
    """Ruling 4: a whole-ish amount becomes an int plus the mapped Hogar unit; anything else (half
    a unit, an odd gram figure) becomes "used some, amount unknown" -- cantidad and unidad both
    null, never a guessed rounding Hogar could read as a real measurement."""
    redondeada = round(cantidad)
    if abs(cantidad - redondeada) < 1e-6:
        return int(redondeada), _UNIDAD_MAPA.get(unidad_comida_producto)
    return None, None


def elegible(conn: sqlite3.Connection, person_id: int) -> bool:
    """Ruling 5: a saved key (any estado -- even 'rechazada': the drain alone cares about that)
    with `proponer` = 1."""
    e = despensa_llave.estado(conn, person_id)
    return e["guardada_en"] is not None and bool(e["proponer"])


def _fusionar(resueltas: list[tuple[int, int | None, str | None]]) -> tuple[list[dict], int]:
    """Ruling 4: merges already-resolved (item_id, cantidad, unidad) tuples by item_id (Hogar
    refuses item_repetido on a duplicate line) and caps at MAX_LINEAS, keeping the first ones in
    line order. Returns (lineas, descartadas) -- the count cut off the end."""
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
    """Ruling 4: every comida_producto line of this meal whose product is a despensa item."""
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
    """Ruling 4: cut to 120 characters on a word boundary -- no ellipsis, nothing invented."""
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
    """Ruling 4: the meal's own ts_local with the person's own offset, else the day at 12:00."""
    tz = ZoneInfo(tz_name or "America/Bogota")
    if ts_local:
        return datetime.fromisoformat(ts_local).replace(tzinfo=tz).isoformat(timespec="seconds")
    return datetime.fromisoformat(f"{day}T12:00:00").replace(tzinfo=tz).isoformat(timespec="seconds")


def _construir_fila(conn: sqlite3.Connection, person_id: int, comida_id: int, day: str,
                     ts_local: str | None, descripcion: str | None, lineas: list[dict]) -> dict:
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
        "comida_txt": _comida_txt(label, descripcion, nombres),
        "momento": _momento_iso(ts_local, day, tz_name),
    }


def _ultima_revision(conn: sqlite3.Connection, comida_id: int) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM comida_despensa_envio WHERE comida_id = ? ORDER BY revision DESC LIMIT 1",
        (comida_id,),
    ).fetchone()


def _ya_enviada_alguna_vez(conn: sqlite3.Connection, comida_id: int) -> bool:
    return conn.execute(
        "SELECT 1 FROM comida_despensa_envio WHERE comida_id = ? AND estado = 'enviada' LIMIT 1",
        (comida_id,),
    ).fetchone() is not None


def _insertar_fila(conn: sqlite3.Connection, comida_id: int, revision: int, origen: str, estado: str,
                    fila: dict) -> None:
    conn.execute(
        "INSERT INTO comida_despensa_envio (comida_id, revision, origen_id, origen, estado, "
        "lineas_json, comida_txt, momento, intentos, creada_en) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?)",
        (comida_id, revision, _origen_id(), origen, estado, fila["lineas_json"], fila["comida_txt"],
         fila["momento"], _now()),
    )


def actualizar_para_comida(conn: sqlite3.Connection, person_id: int, comida_id: int, day: str,
                            ts_local: str | None, descripcion: str | None) -> None:
    """Ruling 5: called from db.py's `_crear_comida_tx` and `corregir_comida`, in the SAME
    transaction as the meal, only when this person has a saved key with proponer = 1. Builds this
    meal's own despensa lines fresh from `comida_producto` and decides what the outbox must look
    like now:

    * no previous row and at least one line -> write revision 1, 'pendiente';
    * a previous row and the lines now differ from its own -- if nothing of this meal was ever
      actually SENT to Hogar, the previous (unsent) revision is deleted and a fresh 'pendiente'
      revision takes its place (nothing was lost, nothing was sent twice); once ANY revision of
      this meal has reached 'enviada', every later edit is written as a NEW 'retenida' revision
      instead, on top of the ones already there -- Hogar already holds an earlier proposal, and a
      second one could draw the pantry down twice;
    * the lines are now empty -- an unsent ('pendiente') row is deleted (nothing to send); a row
      that already reached Hogar is left exactly as it is.

    A meal save never calls the network and never fails because of the outbox -- every write here
    is plain SQL on the connection already inside the caller's own transaction."""
    if not elegible(conn, person_id):
        return
    lineas, _descartadas = _lineas_despensa_de_comida(conn, comida_id)
    anterior = _ultima_revision(conn, comida_id)
    if not lineas:
        if anterior is not None and anterior["estado"] == "pendiente":
            conn.execute("DELETE FROM comida_despensa_envio WHERE id = ?", (anterior["id"],))
        return
    nuevas_lineas_json = json.dumps(lineas)
    if anterior is not None and anterior["lineas_json"] == nuevas_lineas_json:
        return  # nothing actually changed about what this meal would send
    fila = _construir_fila(conn, person_id, comida_id, day, ts_local, descripcion, lineas)
    if anterior is None:
        _insertar_fila(conn, comida_id, 1, "comida", "pendiente", fila)
        return
    nueva_revision = anterior["revision"] + 1
    if _ya_enviada_alguna_vez(conn, comida_id):
        _insertar_fila(conn, comida_id, nueva_revision, anterior["origen"], "retenida", fila)
        return
    if anterior["estado"] in ("pendiente", "rechazada"):
        conn.execute("DELETE FROM comida_despensa_envio WHERE id = ?", (anterior["id"],))
    _insertar_fila(conn, comida_id, nueva_revision, anterior["origen"], "pendiente", fila)


def borrar_para_comida(conn: sqlite3.Connection, comida_id: int) -> None:
    """Ruling 5's last bullet: `borrar_comida` (and the assistant's own undo) deletes every outbox
    row of this meal, whatever its estado -- an unsent row is never sent; a sent proposal is left
    to Hogar's own Skip and 7-day expiry, since Hogar has no cancel code."""
    conn.execute("DELETE FROM comida_despensa_envio WHERE comida_id = ?", (comida_id,))


# ---- "Enviar comidas pasadas" (ruling 7) -----------------------------------------------------

def _pantry_items(conn: sqlite3.Connection, hogar_id: str, lang: str) -> list[dict]:
    """Every pantry item's own `id` here is Hogar's own item id (origen_ref), the SAME number
    space `_lineas_despensa_de_comida` above sends in a proposal's `usados` -- never producto's
    own local primary key, which would name the wrong item once it reaches Hogar.

    Ruling 3 (BODY-DESPENSA-ENVIO-2): the name shown is the one for the person's own language,
    falling back to the plain `nombre` when that one is empty -- never the OTHER language, which
    `nombres_norm` (matching) already covers through all four names regardless."""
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


def _item_por_nombre(items: list[dict], nombre: str) -> int | None:
    clave = _normalizar(nombre)
    for it in items:
        if clave in it["nombres_norm"]:
            return it["id"]
    return None


def _items_en_descripcion(items: list[dict], descripcion: str) -> list[int]:
    """Ruling 7: every pantry item whose name/alias appears as a WHOLE word or phrase in
    `descripcion`, ignoring accents and case."""
    texto = _normalizar(descripcion or "")
    encontrados = []
    for it in items:
        for nombre in it["nombres_norm"]:
            if nombre and re.search(r"(?<!\w)" + re.escape(nombre) + r"(?!\w)", texto):
                encontrados.append(it["id"])
                break
    return encontrados


def _lineas_para_pasada(conn: sqlite3.Connection, items: list[dict], comida_id: int,
                        descripcion: str | None) -> list[dict]:
    """Ruling 7's matching, per meal: a despensa comida_producto line is used as is; a hand-typed
    (manual) comida_producto line is matched by its own product name against the pantry; a meal
    with NO comida_producto rows at all falls back to scanning its description for pantry names
    (cantidad/unidad null)."""
    filas = conn.execute(
        "SELECT cp.cantidad, cp.unidad, p.origen, p.origen_ref, p.nombre FROM comida_producto cp "
        "JOIN producto p ON p.id = cp.producto_id WHERE cp.comida_id = ? ORDER BY cp.id",
        (comida_id,),
    ).fetchall()
    if not filas:
        ids = _items_en_descripcion(items, descripcion or "")[:MAX_LINEAS]
        return [{"item_id": iid, "cantidad": None, "unidad": None, "se_acabo": False} for iid in ids]
    resueltas = []
    for f in filas:
        if f["origen"] == "despensa":
            try:
                item_id = int(f["origen_ref"])
            except (TypeError, ValueError):
                continue
        else:
            item_id = _item_por_nombre(items, f["nombre"])
            if item_id is None:
                continue
        resueltas.append((item_id, *_cantidad_unidad(f["cantidad"], f["unidad"])))
    lineas, _descartadas = _fusionar(resueltas)
    return lineas


class FechaInvalida(Exception):
    """desde is in the future, or more than RANGO_PASADAS_DIAS_MAX days back."""


def validar_desde(desde: date, hoy: date) -> None:
    if desde > hoy or (hoy - desde).days > RANGO_PASADAS_DIAS_MAX:
        raise FechaInvalida()


def candidatos_pasados(conn: sqlite3.Connection, person_id: int, desde: date, hasta: date) -> list[dict]:
    """Ruling 7's preview: every meal from `desde` through `hasta` with NO outbox row at all that
    yields at least one matched line. Each item carries its own ready-to-send lines (hidden in a
    form field by the caller) so the POST never re-derives them a second, possibly different, way."""
    lang = conn.execute("SELECT language FROM person WHERE id = ?", (person_id,)).fetchone()["language"]
    hogar = household.household_of(conn, person_id)
    items = _pantry_items(conn, hogar.id, lang) if hogar is not None else []
    filas = conn.execute(
        "SELECT id, day, ts_local, descripcion, momento FROM comida WHERE person_id = ? "
        "AND day BETWEEN ? AND ? AND id NOT IN (SELECT comida_id FROM comida_despensa_envio) "
        "ORDER BY day, COALESCE(ts_local, '')",
        (person_id, desde.isoformat(), hasta.isoformat()),
    ).fetchall()
    nombres_items = {it["id"]: it["nombre_mostrado"] for it in items}
    out = []
    for f in filas:
        lineas = _lineas_para_pasada(conn, items, f["id"], f["descripcion"])
        if not lineas:
            continue
        out.append({
            "comida_id": f["id"], "day": f["day"], "ts_local": f["ts_local"],
            "texto": f["descripcion"] or ", ".join(_nombres_producto_de_comida(conn, f["id"], lang)) or "—",
            "items": [nombres_items.get(l["item_id"], str(l["item_id"])) for l in lineas],
            "lineas_json": json.dumps(lineas),
        })
    return out


def enviar_pasadas(conn: sqlite3.Connection, person_id: int, filas: list[dict]) -> int:
    """Ruling 7's POST: writes exactly the ticked candidates -- `filas` is a subset of what
    `candidatos_pasados` returned, re-validated here (still no outbox row at all) rather than
    trusted blindly from a hidden form field. Returns how many were actually written."""
    persona = conn.execute("SELECT language, timezone FROM person WHERE id = ?", (person_id,)).fetchone()
    tz_name = persona["timezone"]
    t = i18n.T(persona["language"])
    escritas = 0
    with conn:
        for f in filas:
            comida_id = f["comida_id"]
            ya = conn.execute(
                "SELECT 1 FROM comida_despensa_envio WHERE comida_id = ? LIMIT 1", (comida_id,)
            ).fetchone()
            if ya is not None:
                continue
            comida = conn.execute(
                "SELECT day, ts_local, descripcion, momento FROM comida WHERE id = ? AND person_id = ?",
                (comida_id, person_id),
            ).fetchone()
            if comida is None:
                continue
            lineas = json.loads(f["lineas_json"])
            clave = comida["momento"] if comida["momento"] is not None else \
                comidas.momento_de(conn, person_id, comida["ts_local"])
            label = _momento_label(t, clave)
            nombres = _nombres_producto_de_comida(conn, comida_id, persona["language"])
            fila = {
                "lineas_json": json.dumps(lineas),
                "comida_txt": _comida_txt(label, comida["descripcion"], nombres),
                "momento": _momento_iso(comida["ts_local"], comida["day"], tz_name),
            }
            _insertar_fila(conn, comida_id, 1, "pasada", "pendiente", fila)
            escritas += 1
    return escritas


# ---- the drain (ruling 6) ---------------------------------------------------------------------

def _filas_pendientes(conn: sqlite3.Connection, person_id: int, limite: int) -> list[sqlite3.Row]:
    corte = (datetime.now(timezone.utc) - timedelta(minutes=VENTANA_DESHACER_MIN)).isoformat(timespec="seconds")
    return conn.execute(
        "SELECT cde.* FROM comida_despensa_envio cde JOIN comida c ON c.id = cde.comida_id "
        "WHERE c.person_id = ? AND cde.estado = 'pendiente' AND cde.creada_en <= ? "
        "ORDER BY cde.creada_en LIMIT ?",
        (person_id, corte, limite),
    ).fetchall()


def _formatear_422(error: str, lineas: list[dict]) -> str:
    """ultimo_error for a 422: the top-level code, and, when Hogar also named line errors, each as
    `motivo:linea` -- codes only, never a body, never a health figure."""
    if not lineas:
        return error
    partes = ",".join(f"{l.get('motivo')}:{l.get('linea')}" for l in lineas if isinstance(l, dict))
    return f"{error}:{partes}" if partes else error


def enviar_pendientes(conn: sqlite3.Connection, person_id: int) -> dict:
    """Ruling 6: sends this person's own 'pendiente' rows at least VENTANA_DESHACER_MIN minutes
    old, oldest first, at most CAP_ENVIO_POR_PERSONA per run, honouring a pending Retry-After
    backoff on the key. Returns counts only -- never a line's own content."""
    llave_estado = despensa_llave.estado(conn, person_id)
    if llave_estado["guardada_en"] is None:
        return {"enviadas": 0, "rechazadas": 0, "en_espera": 0}
    if llave_estado["reintentar_despues_de"] and \
            datetime.now(timezone.utc) < datetime.fromisoformat(llave_estado["reintentar_despues_de"]):
        return {"enviadas": 0, "rechazadas": 0, "en_espera": 0}
    enviadas = rechazadas = en_espera = 0
    with conn:
        for fila in _filas_pendientes(conn, person_id, CAP_ENVIO_POR_PERSONA):
            cuerpo = {
                "origen": "body", "origen_id": fila["origen_id"], "momento": fila["momento"],
                "comida": fila["comida_txt"], "usados": json.loads(fila["lineas_json"]),
            }
            status, cuerpo_resp, reintentar = despensa_adapter.proponer(conn, person_id, cuerpo)
            ahora = _now()
            if status in (200, 201):
                conn.execute(
                    "UPDATE comida_despensa_envio SET estado = 'enviada', propuesta_id = ?, "
                    "estado_hogar = 'pendiente', enviada_en = ?, intentos = intentos + 1 WHERE id = ?",
                    (cuerpo_resp.get("propuesta_id"), ahora, fila["id"]),
                )
                enviadas += 1
            elif status == 422:
                error = _formatear_422(cuerpo_resp.get("error", "cuerpo_invalido"), cuerpo_resp.get("lineas") or [])
                conn.execute(
                    "UPDATE comida_despensa_envio SET estado = 'rechazada', ultimo_error = ?, "
                    "intentos = intentos + 1 WHERE id = ?", (error, fila["id"]),
                )
                rechazadas += 1
            elif status in (401, 403):
                conn.execute(
                    "UPDATE comida_despensa_envio SET intentos = intentos + 1, ultimo_error = ? WHERE id = ?",
                    (str(status), fila["id"]),
                )
                despensa_llave.marcar(conn, person_id, "rechazada", str(status))
                en_espera += 1
                break
            else:
                motivo = str(status) if status else "red"
                conn.execute(
                    "UPDATE comida_despensa_envio SET intentos = intentos + 1, ultimo_error = ? WHERE id = ?",
                    (motivo, fila["id"]),
                )
                despensa_llave.marcar(conn, person_id, "sin_respuesta", motivo, reintentar_despues_de=reintentar)
                en_espera += 1
                break
    return {"enviadas": enviadas, "rechazadas": rechazadas, "en_espera": en_espera}


def _filas_por_consultar(conn: sqlite3.Connection, person_id: int, limite: int) -> list[sqlite3.Row]:
    corte_edad = (datetime.now(timezone.utc) - timedelta(days=VENTANA_RESULTADO_DIAS)).isoformat(timespec="seconds")
    corte_consulta = (datetime.now(timezone.utc) - timedelta(hours=VENTANA_CONSULTA_HORAS)).isoformat(
        timespec="seconds")
    return conn.execute(
        "SELECT cde.* FROM comida_despensa_envio cde JOIN comida c ON c.id = cde.comida_id "
        "WHERE c.person_id = ? AND cde.estado = 'enviada' AND cde.estado_hogar = 'pendiente' "
        "AND cde.creada_en >= ? AND (cde.consultada_en IS NULL OR cde.consultada_en <= ?) "
        "ORDER BY COALESCE(cde.consultada_en, cde.creada_en) LIMIT ?",
        (person_id, corte_edad, corte_consulta, limite),
    ).fetchall()


def leer_resultados(conn: sqlite3.Connection, person_id: int) -> dict:
    """Ruling 6: reads the outcome of up to CAP_CONSULTA_POR_PERSONA 'enviada' rows still
    'pendiente' in Hogar, at most once per VENTANA_CONSULTA_HORAS per row."""
    llave_estado = despensa_llave.estado(conn, person_id)
    if llave_estado["guardada_en"] is None:
        return {"consultadas": 0, "vencidas": 0}
    if llave_estado["reintentar_despues_de"] and \
            datetime.now(timezone.utc) < datetime.fromisoformat(llave_estado["reintentar_despues_de"]):
        return {"consultadas": 0, "vencidas": 0}
    consultadas = vencidas = 0
    with conn:
        for fila in _filas_por_consultar(conn, person_id, CAP_CONSULTA_POR_PERSONA):
            status, cuerpo, _reintentar = despensa_adapter.consultar(conn, person_id, fila["propuesta_id"])
            ahora = _now()
            if status == 200:
                conn.execute(
                    "UPDATE comida_despensa_envio SET estado_hogar = ?, consultada_en = ? WHERE id = ?",
                    (cuerpo.get("estado"), ahora, fila["id"]),
                )
                consultadas += 1
            elif status == 404:
                conn.execute(
                    "UPDATE comida_despensa_envio SET estado_hogar = 'vencida', consultada_en = ? WHERE id = ?",
                    (ahora, fila["id"]),
                )
                vencidas += 1
            elif status in (401, 403):
                conn.execute(
                    "UPDATE comida_despensa_envio SET consultada_en = ? WHERE id = ?", (ahora, fila["id"]),
                )
                despensa_llave.marcar(conn, person_id, "rechazada", str(status))
                break
            else:
                conn.execute(
                    "UPDATE comida_despensa_envio SET consultada_en = ? WHERE id = ?", (ahora, fila["id"]),
                )
    return {"consultadas": consultadas, "vencidas": vencidas}


# ---- the day view's own per-meal line (ruling 8) ----------------------------------------------
# Built and tested here; wired into /day/{day}'s own context in body/rutas/hoy.py's own
# `_comidas_dia_ctx` (BODY-DESPENSA-ENVIO-1.W).

def estado_dia(conn: sqlite3.Connection, person_id: int, day: str) -> dict[int, str]:
    """One statement for the whole day (ruling 8): comida_id -> the i18n key for its own muted
    line, the newest revision deciding when a meal has more than one row."""
    filas = conn.execute(
        "SELECT cde.comida_id, cde.estado, cde.estado_hogar FROM comida_despensa_envio cde "
        "JOIN comida c ON c.id = cde.comida_id WHERE c.person_id = ? AND c.day = ? "
        "ORDER BY cde.comida_id, cde.revision DESC",
        (person_id, day),
    ).fetchall()
    out: dict[int, str] = {}
    for f in filas:
        if f["comida_id"] in out:
            continue  # the first row seen per comida_id, at DESC revision order, is the newest
        out[f["comida_id"]] = _ESTADOS_DIA_TEXTO[(f["estado"], f["estado_hogar"])]
    return out
