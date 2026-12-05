"""Usage rows and daily ceilings for Body's assistant (BODY-ASISTENTE-PROVEEDOR-1, decisions 5-6;
agent-capabilities-v1 section 6, amendments 2 and 5).

One `uso_agente` row per question, including failed ones. Prices are DATA (`precio_modelo`),
seeded EMPTY -- never invented here. The daily ceiling is a spend ceiling only when every row
counted today is priced in full for its OWN model (a person may switch model mid-day); otherwise
it falls back to the COUNT breaker (amendment 5). A ceiling whose own read fails REFUSES -- fail
closed, never open. The day RANGE that bounds which rows count as "today" is the person's own
local day (their `person.timezone`, default `America/Bogota`); a dated PRICE, picked for a model
or for a usage row, always goes by the UTC date, because a vendor's price step takes effect on a
UTC date and the two must agree.
"""
from __future__ import annotations

import logging
import os
import sqlite3
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from . import precios

DEFAULT_TOPE_DIARIO_MICRO_USD = 2_000_000  # 2 USD
# BODY-ASISTENTE-ASPECTO-LOTES-1 ruling 12 (HOGAR-ASISTENTE-CUOTA-3): the hidden daily ceiling is
# now Lotes' own 40 requests a day (was 200, the unpriced fallback only); the 200/month figure
# below is the visible monthly counter, information only, never a refusal.
DEFAULT_CONTEO_DIARIO = 40
DEFAULT_CUOTA_MENSUAL = 200
_TIPOS_PRECIO = ("entrada", "salida", "cache_lectura", "cache_escritura")

_logger = logging.getLogger("body.agente.uso")
_precios_sembrados = False


def _asegurar_precios_sembrados(conn: sqlite3.Connection) -> None:
    """Fills `precio_modelo` from the seed file once per process, before the first spend
    computation, so a fresh install gets prices with no hand step. Never overwrites an
    operator's own price (`precios.sembrar` is `INSERT OR IGNORE`). A seeding failure is logged
    by its class name only and otherwise ignored -- the count breaker still applies either way
    (fail closed, amendment 5)."""
    global _precios_sembrados
    if _precios_sembrados:
        return
    _precios_sembrados = True
    try:
        precios.sembrar(conn)
    except Exception as e:
        _logger.warning("precios.sembrar failed: %s", type(e).__name__)


class TopeRefusal(Exception):
    """The daily ceiling (spend or count) is already reached, or its own read failed."""


def _ahora() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _ahora_utc() -> datetime:
    """Separated from `_ahora` so a test can freeze "now" without touching the stored format."""
    return datetime.now(timezone.utc)


def _zona_persona(conn: sqlite3.Connection, person_id: int) -> ZoneInfo:
    row = conn.execute("SELECT timezone FROM person WHERE id = ?", (person_id,)).fetchone()
    nombre = (row["timezone"] if row is not None else None) or "America/Bogota"
    return ZoneInfo(nombre)


def _rango_dia_local_utc(conn: sqlite3.Connection, person_id: int) -> tuple[str, str]:
    """[local midnight, next local midnight) in the person's own timezone, as UTC-isoformat bounds
    comparable to `creado_en` (same construction as `_ahora`: `timezone.utc`, seconds timespec)."""
    tz = _zona_persona(conn, person_id)
    hoy_local = _ahora_utc().astimezone(tz).date()
    inicio_local = datetime(hoy_local.year, hoy_local.month, hoy_local.day, tzinfo=tz)
    fin_local = inicio_local + timedelta(days=1)
    inicio_utc = inicio_local.astimezone(timezone.utc).isoformat(timespec="seconds")
    fin_utc = fin_local.astimezone(timezone.utc).isoformat(timespec="seconds")
    return inicio_utc, fin_utc


def _topes_persona(conn: sqlite3.Connection, person_id: int) -> tuple[int, int]:
    diario = int(os.environ.get("BODY_AGENTE_TOPE_DIARIO_MICRO_USD", DEFAULT_TOPE_DIARIO_MICRO_USD))
    conteo = int(os.environ.get("BODY_AGENTE_CONTEO_DIARIO", DEFAULT_CONTEO_DIARIO))
    row = conn.execute(
        "SELECT diario_micro_usd, conteo_diario FROM tope_agente WHERE person_id = ?", (person_id,)
    ).fetchone()
    if row is not None:
        if row["diario_micro_usd"] is not None:
            diario = row["diario_micro_usd"]
        if row["conteo_diario"] is not None:
            conteo = row["conteo_diario"]
    return diario, conteo


def _precios(conn: sqlite3.Connection, proveedor: str, modelo: str, fecha: str) -> dict[str, int] | None:
    """The price in effect on `fecha` (YYYY-MM-DD): for each tipo, the row with the greatest
    `desde <= fecha` -- a row applies from its date until the next row's date for the same
    (proveedor, modelo, tipo) (BODY-MODELOS-ESTANDAR-1 decision 2). Still all-or-nothing over the
    four tipos: a model missing even one priced tipo on that date is reported as unpriced."""
    rows = conn.execute(
        "SELECT tipo, micro_usd_por_millon FROM precio_modelo AS p "
        "WHERE proveedor = ? AND modelo = ? AND desde <= ? "
        "AND desde = (SELECT MAX(desde) FROM precio_modelo AS p2 "
        "             WHERE p2.proveedor = p.proveedor AND p2.modelo = p.modelo "
        "             AND p2.tipo = p.tipo AND p2.desde <= ?)",
        (proveedor, modelo, fecha, fecha),
    ).fetchall()
    if not rows:
        return None
    precios = {r["tipo"]: r["micro_usd_por_millon"] for r in rows}
    return precios if all(t in precios for t in _TIPOS_PRECIO) else None


def _gasto_hoy_micro_usd(conn: sqlite3.Connection, person_id: int, inicio_utc: str, fin_utc: str) -> int | None:
    """Sums today's rows at EACH ROW'S OWN (proveedor, modelo) price ON ITS OWN DATE -- a person
    may switch model mid-day, and a dated price can step between rows on the same day's boundary
    (BODY-MODELOS-ESTANDAR-1). A row's date is the day of its own `creado_en`. Returns None (fall
    back to the count breaker, amendment 5) when any of today's rows was made with a model that
    has no full price on its own date."""
    rows = conn.execute(
        "SELECT proveedor, modelo, creado_en, entrada, salida, cache_lectura, cache_escritura FROM uso_agente "
        "WHERE person_id = ? AND creado_en >= ? AND creado_en < ?",
        (person_id, inicio_utc, fin_utc),
    ).fetchall()
    total_micro = 0
    precios_vistos: dict[tuple[str, str, str], dict[str, int] | None] = {}
    for r in rows:
        fecha = r["creado_en"][:10]
        clave = (r["proveedor"], r["modelo"], fecha)
        if clave not in precios_vistos:
            precios_vistos[clave] = _precios(conn, r["proveedor"], r["modelo"], fecha)
        precios = precios_vistos[clave]
        if precios is None:
            return None
        for tipo in _TIPOS_PRECIO:
            total_micro += r[tipo] * precios[tipo]
    return total_micro // 1_000_000


def _conteo_hoy(conn: sqlite3.Connection, person_id: int, inicio_utc: str, fin_utc: str) -> int:
    row = conn.execute(
        "SELECT COUNT(*) AS n FROM uso_agente "
        "WHERE person_id = ? AND creado_en >= ? AND creado_en < ? AND es_pregunta = 1",
        (person_id, inicio_utc, fin_utc),
    ).fetchone()
    return row["n"]


def verificar_tope(conn: sqlite3.Connection, person_id: int, proveedor: str, modelo: str) -> None:
    """Checked BEFORE the first model round. Raises `TopeRefusal` when today's ceiling is already
    reached, or when the ceiling's own read fails for any reason. "Today" for the day RANGE that
    bounds which rows count is the person's own local day; the dated PRICE used to decide whether
    this model is priced today is picked by the UTC date, to agree with `_gasto_hoy_micro_usd`.

    BODY-ASISTENTE-ASPECTO-LOTES-1 ruling 12: ported from Hogar's own `uso.py` at 8e16f47
    (HOGAR-ASISTENTE-CUOTA-1) -- the daily COUNT breaker now applies ALWAYS, priced model or not,
    and the spend ceiling checks ON TOP of it when the model is priced; whichever trips first
    refuses. Before this slice the count only ever ran as the unpriced fallback."""
    try:
        _asegurar_precios_sembrados(conn)
        diario, tope_conteo = _topes_persona(conn, person_id)
        inicio_utc, fin_utc = _rango_dia_local_utc(conn, person_id)
        if _conteo_hoy(conn, person_id, inicio_utc, fin_utc) >= tope_conteo:
            raise TopeRefusal()
        # A vendor's price step takes effect on a UTC date, and `_gasto_hoy_micro_usd` prices
        # each row by the UTC date of its own `creado_en` -- this check must agree with that,
        # or the two can pick different rows for the same model near a person's local midnight.
        hoy = _ahora_utc().date().isoformat()
        gasto = None
        if _precios(conn, proveedor, modelo, hoy) is not None:
            gasto = _gasto_hoy_micro_usd(conn, person_id, inicio_utc, fin_utc)
        if gasto is not None and gasto >= diario:
            raise TopeRefusal()
    except TopeRefusal:
        raise
    except Exception as e:
        raise TopeRefusal() from e


def _rango_mes_local(conn: sqlite3.Connection, person_id: int) -> tuple[str, str, str]:
    """BODY-ASISTENTE-ASPECTO-LOTES-1 ruling 12 (Lotes' GET /agente/cuota): the person's current
    local month as a UTC [inicio, fin) range, plus the first day of next local month
    (`reinicia_en`, YYYY-MM-01) -- the same per-person timezone `_rango_dia_local_utc` already
    reads, widened from a day to a month."""
    tz = _zona_persona(conn, person_id)
    hoy_local = _ahora_utc().astimezone(tz).date()
    inicio_local = datetime(hoy_local.year, hoy_local.month, 1, tzinfo=tz)
    fin_local = datetime(hoy_local.year + (hoy_local.month == 12), hoy_local.month % 12 + 1, 1, tzinfo=tz)
    return (inicio_local.astimezone(timezone.utc).isoformat(timespec="seconds"),
            fin_local.astimezone(timezone.utc).isoformat(timespec="seconds"),
            fin_local.date().isoformat())


def cuota_mensual() -> int:
    """The monthly allowance the counter shows; env-overridable like the daily ceilings."""
    return int(os.environ.get("BODY_AGENTE_CUOTA_MENSUAL_PREGUNTAS", DEFAULT_CUOTA_MENSUAL))


def preguntas_mes(conn: sqlite3.Connection, person_id: int) -> int:
    """Questions (`es_pregunta` rows, failed ones included, as every row here) in the person's
    current local month."""
    inicio, fin, _ = _rango_mes_local(conn, person_id)
    row = conn.execute(
        "SELECT COUNT(*) AS n FROM uso_agente WHERE person_id = ? AND creado_en >= ? AND creado_en < ? "
        "AND es_pregunta = 1", (person_id, inicio, fin),
    ).fetchone()
    return row["n"]


def cuota(conn: sqlite3.Connection, person_id: int) -> dict:
    """`GET /asistente/cuota`'s body, the names the panel reads (preguntas_mes, cuota_mensual,
    reinicia_en, Lotes' own). Information only: nothing here ever refuses a question -- the daily
    40-request ceiling stays hidden, exactly as Lotes' and Hogar's."""
    _, _, reinicia_en = _rango_mes_local(conn, person_id)
    return {"preguntas_mes": preguntas_mes(conn, person_id), "cuota_mensual": cuota_mensual(),
            "reinicia_en": reinicia_en}


def leer_uso_diario(conn: sqlite3.Connection, inicio_utc: str, fin_utc: str, zona: ZoneInfo, *,
                     por_usuario: bool) -> list[dict]:
    """The admin plane's one bounded read (GET /admin/usage/daily, admin-plane-v1-amendment-usage;
    agent-capabilities-v1 amendment 8 item 3): every `uso_agente` row in [inicio_utc, fin_utc),
    bucketed by (day, surface, provider, model[, person_id]) and priced with each call's OWN dated
    price -- no per-day query. Never reads a question, an answer or a health figure: this SELECT
    names only counts, provider/model strings and the error code column. `day` is `creado_en`'s
    Bogota calendar day (admin-plane-v1-amendment-usage: Bogota for every person, never the
    person's own timezone, so days add up the same way across a tenant). Costs are summed as raw
    (tokens x micro_usd_por_millon) products and divided by 1_000_000 only ONCE per bucket, the same
    order of operations `_gasto_hoy_micro_usd` already uses, to avoid compounding rounding loss
    across many small rows."""
    _asegurar_precios_sembrados(conn)
    filas = conn.execute(
        "SELECT person_id, creado_en, proveedor, modelo, entrada, salida, cache_lectura, "
        "cache_escritura, codigo_error, superficie FROM uso_agente "
        "WHERE creado_en >= ? AND creado_en < ? ORDER BY creado_en",
        (inicio_utc, fin_utc),
    ).fetchall()
    cubos: dict[tuple, dict] = {}
    precios_vistos: dict[tuple[str, str, str], dict[str, int] | None] = {}
    for f in filas:
        dia = datetime.fromisoformat(f["creado_en"]).astimezone(zona).date().isoformat()
        clave = (dia, f["superficie"], f["proveedor"], f["modelo"], f["person_id"] if por_usuario else None)
        cubo = cubos.get(clave)
        if cubo is None:
            cubo = {"day": dia, "surface": f["superficie"], "provider": f["proveedor"], "model": f["modelo"],
                    "person_id": f["person_id"] if por_usuario else None, "requests": 0, "input_tokens": 0,
                    "output_tokens": 0, "cached_tokens": 0, "cache_write_tokens": 0, "errores": 0,
                    "_entrada_costo": 0, "_salida_costo": 0, "_cache_lectura_costo": 0,
                    "_cache_escritura_costo": 0, "_ahorro": 0, "_fuentes": set()}
            cubos[clave] = cubo
        cubo["requests"] += 1
        cubo["input_tokens"] += f["entrada"] + f["cache_lectura"] + f["cache_escritura"]
        cubo["output_tokens"] += f["salida"]
        cubo["cached_tokens"] += f["cache_lectura"]
        cubo["cache_write_tokens"] += f["cache_escritura"]
        if f["codigo_error"] is not None:
            cubo["errores"] += 1
        fecha_precio = f["creado_en"][:10]
        clave_precio = (f["proveedor"], f["modelo"], fecha_precio)
        if clave_precio not in precios_vistos:
            precios_vistos[clave_precio] = _precios(conn, f["proveedor"], f["modelo"], fecha_precio)
        precios = precios_vistos[clave_precio]
        if precios is None:
            cubo["_fuentes"].add("sin_precio")
            continue
        cubo["_fuentes"].add("tabla")
        cubo["_entrada_costo"] += f["entrada"] * precios["entrada"]
        cubo["_salida_costo"] += f["salida"] * precios["salida"]
        cubo["_cache_lectura_costo"] += f["cache_lectura"] * precios["cache_lectura"]
        cubo["_cache_escritura_costo"] += f["cache_escritura"] * precios["cache_escritura"]
        cubo["_ahorro"] += f["cache_lectura"] * (precios["entrada"] - precios["cache_lectura"])

    resultado = []
    for cubo in cubos.values():
        fuentes = cubo.pop("_fuentes")
        entrada_costo = cubo.pop("_entrada_costo")
        salida_costo = cubo.pop("_salida_costo")
        cache_lectura_costo = cubo.pop("_cache_lectura_costo")
        cache_escritura_costo = cubo.pop("_cache_escritura_costo")
        ahorro_bruto = cubo.pop("_ahorro")
        if fuentes == {"tabla"}:
            fuente = "tabla"
        elif fuentes == {"sin_precio"}:
            fuente = "sin_precio"
        else:
            fuente = "mixto"
        unpriced = "sin_precio" in fuentes
        if unpriced:
            for campo in ("cost_usd_micro", "input_cost_usd_micro", "output_cost_usd_micro",
                          "cached_cost_usd_micro", "cache_write_cost_usd_micro",
                          "ahorro_cache_usd_micro", "costo_sin_cache_usd_micro"):
                cubo[campo] = None
        else:
            cubo["input_cost_usd_micro"] = entrada_costo // 1_000_000
            cubo["output_cost_usd_micro"] = salida_costo // 1_000_000
            cubo["cached_cost_usd_micro"] = cache_lectura_costo // 1_000_000
            cubo["cache_write_cost_usd_micro"] = cache_escritura_costo // 1_000_000
            cubo["cost_usd_micro"] = (cubo["input_cost_usd_micro"] + cubo["output_cost_usd_micro"]
                                       + cubo["cached_cost_usd_micro"] + cubo["cache_write_cost_usd_micro"])
            cubo["ahorro_cache_usd_micro"] = ahorro_bruto // 1_000_000
            cubo["costo_sin_cache_usd_micro"] = cubo["cost_usd_micro"] + cubo["ahorro_cache_usd_micro"]
        cubo["unpriced"] = unpriced
        cubo["precio_fuente"] = fuente
        resultado.append(cubo)
    return resultado


def registrar(conn: sqlite3.Connection, person_id: int, proveedor: str, modelo: str, uso,
              rondas: int, motivo_fin: str | None, codigo_error: str | None,
              es_pregunta: bool = True, superficie: str = "asistente") -> None:
    with conn:
        conn.execute(
            "INSERT INTO uso_agente (person_id, creado_en, proveedor, modelo, entrada, salida, "
            "cache_lectura, cache_escritura, rondas, motivo_fin, codigo_error, es_pregunta, superficie) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (person_id, _ahora(), proveedor, modelo, uso.entrada, uso.salida, uso.cache_lectura,
             uso.cache_escritura, rondas, motivo_fin, codigo_error, 1 if es_pregunta else 0, superficie),
        )
