"""GET /admin/usage/daily -- Body's admin plane (admin-plane-v1, admin-plane-v1-amendment-usage;
agent-capabilities-v1 amendment 8 item 3, "the parity floor"): usage counts, provider, model,
tokens, cost and outcome ONLY -- never the question, the answer or any health figure -- so the
console's "Consumo de IA" can read Body the same way it reads every other product.

Bearer-guarded, outside Cuenta sign-in entirely: no `Depends(identity.current_person_id)`, the same
shape `/mcp` (body/rutas/mcp_http.py) already uses for a machine caller. There is no allowlist in
body/web.py or body/seguridad.py that exempts a route from the person session -- a route is exempt
simply by never taking that dependency, so joining that shape IS the exemption; this route adds
nothing to either file. `BODY_ADMIN_TOKEN` lives in the host's own environment and is read here,
never in body/config.py (Tier 1, out of this slice's reach) -- README.md's "Admin plane" section
names the hand step.
"""
from __future__ import annotations

import hmac
import os
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from .. import db
from ..agente import uso as agente_uso

router = APIRouter()

TENANT_ID = "body"
_ZONA = ZoneInfo("America/Bogota")
_MAX_DIAS = 92

# Every `superficie` value body/agente/uso.py's `registrar` writes today, mapped to the shared
# vocabulary admin-plane-v1-amendment-usage names (`assistant`, `assistant_voice`) or Body's own
# key for a surface the amendment has no shared key for yet (`food_label`, ruling 3 below).
_SURFACE_KEYS = {"asistente": "assistant", "asistente_voz": "assistant_voice", "etiqueta": "food_label"}
_SURFACE_LABELS = {"assistant": "Asistente", "assistant_voice": "Dictado por voz",
                   "food_label": "Foto de etiqueta (comida)"}


def _detalle(status_code: int, detail) -> JSONResponse:
    return JSONResponse({"detail": detail}, status_code=status_code, headers={"Cache-Control": "no-store"})


def _autorizado(request: Request, token: str) -> bool:
    auth = request.headers.get("authorization") or ""
    if not auth.startswith("Bearer "):
        return False
    return hmac.compare_digest(auth[len("Bearer "):], token)


def _fecha(valor: str | None) -> date | None:
    if not valor:
        return None
    try:
        return date.fromisoformat(valor)
    except ValueError:
        return None


def _limites_utc(desde: date, hasta: date) -> tuple[str, str]:
    inicio_local = datetime(desde.year, desde.month, desde.day, tzinfo=_ZONA)
    fin_local = datetime(hasta.year, hasta.month, hasta.day, tzinfo=_ZONA) + timedelta(days=1)
    inicio_utc = inicio_local.astimezone(timezone.utc).isoformat(timespec="seconds")
    fin_utc = fin_local.astimezone(timezone.utc).isoformat(timespec="seconds")
    return inicio_utc, fin_utc


def _fila(cubo: dict, agrupar_usuario: bool) -> dict:
    fila = {
        "day": cubo["day"], "tenant_id": TENANT_ID,
        "surface": _SURFACE_KEYS.get(cubo["surface"], cubo["surface"]),
        "provider": cubo["provider"], "model": cubo["model"],
        "user": {"id": str(cubo["person_id"]), "name": None} if agrupar_usuario else None,
        "requests": cubo["requests"], "input_tokens": cubo["input_tokens"],
        "output_tokens": cubo["output_tokens"], "cached_tokens": cubo["cached_tokens"],
        "cache_write_tokens": cubo["cache_write_tokens"],
        "cost_usd_micro": cubo["cost_usd_micro"], "unpriced": cubo["unpriced"],
        "precio_fuente": cubo["precio_fuente"],
        "input_cost_usd_micro": cubo["input_cost_usd_micro"],
        "output_cost_usd_micro": cubo["output_cost_usd_micro"],
        "cached_cost_usd_micro": cubo["cached_cost_usd_micro"],
        "cache_write_cost_usd_micro": cubo["cache_write_cost_usd_micro"],
        "ahorro_cache_usd_micro": cubo["ahorro_cache_usd_micro"],
        "costo_sin_cache_usd_micro": cubo["costo_sin_cache_usd_micro"],
        "errores": cubo["errores"],
    }
    return fila


@router.get("/admin/usage/daily")
def admin_usage_daily(request: Request) -> JSONResponse:
    token = os.environ.get("BODY_ADMIN_TOKEN")
    if not token:
        return _detalle(503, "admin_token_no_configurado")
    if not _autorizado(request, token):
        return _detalle(401, "no_autorizado")

    qp = request.query_params
    tenant_id = qp.get("tenant_id")
    if tenant_id is not None and tenant_id != TENANT_ID:
        return _detalle(404, "tenant_desconocido")

    desde = _fecha(qp.get("from"))
    hasta = _fecha(qp.get("to"))
    errores_422 = []
    if desde is None:
        errores_422.append({"loc": ["query", "from"], "msg": "required date YYYY-MM-DD", "type": "value_error"})
    if hasta is None:
        errores_422.append({"loc": ["query", "to"], "msg": "required date YYYY-MM-DD", "type": "value_error"})
    if errores_422:
        return _detalle(422, errores_422)
    if hasta < desde:
        return _detalle(422, [{"loc": ["query", "to"], "msg": "to is before from", "type": "value_error"}])
    if (hasta - desde).days + 1 > _MAX_DIAS:
        return _detalle(422, [{"loc": ["query", "to"], "msg": f"range exceeds {_MAX_DIAS} days",
                                "type": "value_error"}])

    agrupar_usuario = qp.get("group_by") == "user"
    inicio_utc, fin_utc = _limites_utc(desde, hasta)

    conn = db.connect()
    try:
        db.ensure_ready(conn)
        cubos = agente_uso.leer_uso_diario(conn, inicio_utc, fin_utc, _ZONA, por_usuario=agrupar_usuario)
    finally:
        conn.close()

    claves_superficie = {_SURFACE_KEYS.get(c["surface"], c["surface"]) for c in cubos}
    rows = sorted((_fila(c, agrupar_usuario) for c in cubos),
                  key=lambda r: (r["day"], r["tenant_id"], r["surface"], r["provider"], r["model"],
                                 r["user"]["id"] if r["user"] else ""))
    surfaces = [{"key": k, "label_es": _SURFACE_LABELS.get(k, k)} for k in sorted(claves_superficie)]
    return JSONResponse(
        {"from_date": desde.isoformat(), "to_date": hasta.isoformat(), "timezone": "America/Bogota",
         "rows": rows, "surfaces": surfaces},
        headers={"Cache-Control": "no-store"})
