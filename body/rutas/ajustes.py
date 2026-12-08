"""Ajustes screens (BODY-WEB-ESTRUCTURA-4): language, sharing, the shift-work toggle, and «Lo que
ve el asistente» -- the screen the consent text promises. Pure move out of body/web.py.
"""
from __future__ import annotations

import json
from datetime import date
from urllib.parse import parse_qs

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse

from .. import comida_compartida, compartir, config, cuenta, db, despensa_llave, household, identity, \
    nutriente_objetivo
from ..agente import ajustes as agente_ajustes
from ..agente import cliente as agente_cliente
from ..agente import conversacion as agente_conversacion
from ..agente import herramientas as agente_herramientas
from ..agente import propuestas as agente_propuestas
from ..i18n import LANGS
from . import comun

router = APIRouter()


def _nutriente_objetivo_txt(t, defs: dict, metric_key: str, kind: str, amount: float | None,
                             sentido: str) -> str:
    return nutriente_objetivo.texto_objetivo(t, kind, amount, sentido, comun._unit(t, defs[metric_key]))


def _nutriente_vigentes_ctx(t, conn, defs: dict, person_id: int, today_local: date) -> list[dict]:
    """Ajustes' own "Metas diarias" listing (BODY-NUTRIENTE-OBJETIVO-1 ruling 6): one row per
    intake key with a live target as of today, in the catalog's own order. BODY-NUTRIENTE-
    OBJETIVO-1-M fix 2: each row names the start day the target has been in force since."""
    vigentes = nutriente_objetivo.objetivos_vigentes(conn, person_id, today_local.isoformat())
    out = []
    for k, v in vigentes.items():
        texto = _nutriente_objetivo_txt(t, defs, k, v["kind"], v["amount"], v["sentido"])
        desde = t("settings.nutriente.desde", fecha=comun._short_date(t, date.fromisoformat(v["start_day"])))
        out.append({"key": k, "label": t("metric." + k), "texto": f"{texto} · {desde}"})
    return out


def _nutriente_pendientes_ctx(t, conn, defs: dict, person_id: int) -> list[dict]:
    """Every still-pending `proponer_objetivo_nutriente` proposal, plus the most recently applied
    one per metric (BODY-NUTRIENTE-OBJETIVO-1-M fix 4) -- the SAME list shape body/rutas/hoy.py's
    own `_propuestas_vinculo_dia_ctx` uses for separar_sesion/unir_sesiones: `aplicada` decides
    whether a row's form below posts to Aplicar/Descartar or to Deshacer, and Deshacer calls the
    SAME `agente_propuestas.deshacer` the assistant uses -- no second undo path. Once a metric's
    proposal is undone its state moves to 'deshecha' and it drops off this query on its own.
    BODY-NUTRIENTE-OBJETIVO-1 ruling 3 (fix 3): each row also names the start day."""
    filas = conn.execute(
        "SELECT id, despues_json, estado FROM propuesta_agente WHERE person_id = ? "
        "AND accion = 'proponer_objetivo_nutriente' AND estado IN ('propuesta', 'aplicada') "
        "ORDER BY creada_en DESC",
        (person_id,),
    ).fetchall()
    out = []
    vistos_aplicados: set[str] = set()
    for f in filas:
        despues = json.loads(f["despues_json"])
        metric_key = despues["metric_key"]
        aplicada = f["estado"] == "aplicada"
        if aplicada:
            if metric_key in vistos_aplicados:
                continue
            vistos_aplicados.add(metric_key)
        texto = _nutriente_objetivo_txt(t, defs, metric_key, despues["kind"], despues["amount"],
                                         despues["sentido"])
        desde = t("settings.nutriente.propuesta_desde",
                  fecha=comun._short_date(t, date.fromisoformat(despues["start_day"])))
        out.append({"id": f["id"], "metric_label": t("metric." + metric_key), "texto": f"{texto} · {desde}",
                     "aplicada": aplicada})
    return out


def _lugares_estado_texto(t, conn, person: dict, person_id: int) -> str:
    """ORCH-CARLOS-DELEGATES-TIER-1-1 ruling 6: the one Lugares row Ajustes shows. «sin conectar»
    when this person has no Cuenta sub, or the host has no `BODY_LUGARES_TOKEN` configured --
    never a request attempted (body/lugares.py rulings 1-2); «sin datos desde {fecha}» when the
    last sync attempt failed (the last SUCCESSFUL sync's date, or "nunca"/"never"); otherwise the
    cached trip count."""
    if not person.get("cuenta_sub") or not config.lugares_token():
        return t("settings.lugares.sin_conectar")
    estado = db.lugares_estado(conn, person_id)
    if estado["motivo"]:
        fecha = (comun._short_date(t, date.fromisoformat(estado["ok_at"][:10]))
                 if estado["ok_at"] else t("settings.lugares.nunca"))
        return t("settings.lugares.sin_datos", fecha=fecha)
    n = estado["n_viajes"]
    key = "settings.lugares.conectado_one" if n == 1 else "settings.lugares.conectado"
    return t(key, n=n)


_DESPENSA_FORM_ERROR_KEYS = {"invalida": "settings.despensa.error.invalida",
                             "sin_cifrado": "settings.despensa.error.sin_cifrado"}


def _despensa_estado_texto(t, estado: dict) -> str:
    """BODY-DESPENSA-LLAVE-1 ruling 5: the one status line Ajustes shows, one text per `estado`
    column value (plus "no row at all" -- never saved)."""
    if estado["estado"] is None:
        return t("settings.despensa.estado.sin_conectar")
    if estado["estado"] == "sin_probar":
        fecha = comun._short_date(t, date.fromisoformat(estado["guardada_en"][:10]))
        return t("settings.despensa.estado.guardada", fecha=fecha)
    if estado["estado"] == "conectada":
        return t("settings.despensa.estado.conectada")
    if estado["estado"] == "rechazada":
        return t("settings.despensa.estado.rechazada")
    return t("settings.despensa.estado.sin_respuesta")


@router.get("/settings")
@comun._cierra_conexion
def settings(request: Request, person_id: int = Depends(identity.current_person_id)):
    conn, person, t = comun._ctx(person_id)
    nivel_datos = agente_ajustes.nivel_datos(conn, person_id)
    hh = household.household_of(conn, person_id)
    compartidas = {r["metric_key"] for r in compartir.mis_compartidas(conn, person_id)} if hh else set()
    metrics_compartir = [{"key": k, "label": t("metric." + k), "shared": k in compartidas}
                          for k in comun._defs(conn)] if hh else []
    defs = comun._defs(conn)
    despensa_error_key = _DESPENSA_FORM_ERROR_KEYS.get(request.query_params.get("despensa_error"))
    despensa_estado = despensa_llave.estado(conn, person_id)
    return comun._render("settings.html", t=t, tab="settings", nivel_datos=nivel_datos,
                   turnos=db.trabaja_turnos_si(conn, person_id),
                   lugares_estado_texto=_lugares_estado_texto(t, conn, person, person_id),
                   has_household=bool(hh), metrics_compartir=metrics_compartir,
                   aplicar_mcp=db.get_aplicar_mcp(conn, person_id),
                   recibir_comidas_compartidas=compartir.recibe_comidas(conn, person_id, hh=hh),
                   despensa_estado_texto=_despensa_estado_texto(t, despensa_estado),
                   despensa_llave_guardada=despensa_estado["guardada_en"] is not None,
                   despensa_proponer=bool(despensa_estado["proponer"]),
                   despensa_nivel=despensa_estado["nivel"],
                   despensa_error=t(despensa_error_key) if despensa_error_key else None,
                   nutriente_metric_keys=[{"key": k, "label": t("metric." + k),
                                            "sentido_defecto": nutriente_objetivo.sentido_por_defecto(k)}
                                           for k in db.INGESTA_METRIC_KEYS],
                   nutriente_vigentes=_nutriente_vigentes_ctx(t, conn, defs, person_id,
                                                               comun._today_local(person)),
                   nutriente_pendientes=_nutriente_pendientes_ctx(t, conn, defs, person_id))


@router.post("/settings/compartir")
@comun._cierra_conexion_async
async def post_compartir(request: Request, person_id: int = Depends(identity.current_person_id)):
    f = await comun._form(request)
    metric_key, accion = f.get("metric_key", ""), f.get("accion", "")
    conn, _, _ = comun._ctx(person_id)
    if accion == "compartir":
        try:
            compartir.compartir(conn, person_id, metric_key)
        except ValueError:
            pass
    elif accion == "retirar":
        compartir.retirar(conn, person_id, metric_key)
    return RedirectResponse("/settings", status_code=303)


@router.post("/settings/comidas_compartidas")
@comun._cierra_conexion_async
async def set_recibir_comidas_compartidas(request: Request,
                                           person_id: int = Depends(identity.current_person_id)):
    """BODY-COMIDA-COMPARTIDA-1 ruling 1: the ONLY way this consent ever changes -- a POST from
    the person's own session, same shape as `set_aplicar_mcp` above. Turning it off also discards
    every portion still pending for this person (ruling 1's own words), never touches an applied
    one."""
    f = parse_qs((await request.body()).decode())
    valor = f.get("valor", [""])[0]
    if valor == "si":
        conn, _, _ = comun._ctx(person_id)
        try:
            compartir.activar_recibir_comidas(conn, person_id)
        except ValueError:
            pass
    elif valor == "no":
        conn, _, _ = comun._ctx(person_id)
        compartir.desactivar_recibir_comidas(conn, person_id)
        comida_compartida.descartar_pendientes_de(conn, person_id)
    return RedirectResponse("/settings", status_code=303)


def _safe_volver(raw: str) -> str:
    """BODY-IDIOMA-HOGAR-1 ruling 1: `volver` may be any same-site path -- starts with "/" and not
    "//" or "/\\" (a browser reads a backslash as a forward slash, so "/\\evil.example" is a
    protocol-relative redirect off this site exactly like "//evil.example"), and never carries a
    "://" scheme separator -- falling back to /settings. The same allow-list idea
    set_trabaja_turnos's own `volver` below uses, broadened to accept any such path rather than
    only "/" and "/settings"."""
    if raw and raw.startswith("/") and (len(raw) == 1 or raw[1] not in ("/", "\\")) \
            and "\\" not in raw and "://" not in raw:
        return raw
    return "/settings"


@router.post("/settings/language")
@comun._cierra_conexion_async
async def set_language(request: Request, person_id: int = Depends(identity.current_person_id)):
    f = parse_qs((await request.body()).decode())
    lang = f.get("lang", [""])[0]
    if lang in LANGS:
        conn, _, _ = comun._ctx(person_id)
        db.set_language(conn, lang, person_id)
    volver = _safe_volver(f.get("volver", [""])[0])
    return RedirectResponse(volver, status_code=303)


@router.post("/settings/trabaja_turnos")
@comun._cierra_conexion_async
async def set_trabaja_turnos(request: Request, person_id: int = Depends(identity.current_person_id)):
    f = parse_qs((await request.body()).decode())
    valor = f.get("valor", [""])[0]
    if valor in ("si", "no"):
        conn, _, _ = comun._ctx(person_id)
        db.set_trabaja_turnos(conn, valor == "si", person_id)
    volver = f.get("volver", ["/settings"])[0]
    if volver not in ("/", "/settings"):
        volver = "/settings"
    return RedirectResponse(volver, status_code=303)


@router.post("/settings/despensa")
@comun._cierra_conexion_async
async def post_despensa_guardar(request: Request, person_id: int = Depends(identity.current_person_id)):
    f = await comun._form(request)
    conn, _, _ = comun._ctx(person_id)
    try:
        despensa_llave.guardar(conn, person_id, f.get("llave") or "")
    except despensa_llave.LlaveInvalida:
        return RedirectResponse("/settings?despensa_error=invalida", status_code=303)
    except despensa_llave.SinCifrado:
        return RedirectResponse("/settings?despensa_error=sin_cifrado", status_code=303)
    return RedirectResponse("/settings", status_code=303)


@router.post("/settings/despensa/quitar")
@comun._cierra_conexion
def post_despensa_quitar(person_id: int = Depends(identity.current_person_id)):
    conn, _, _ = comun._ctx(person_id)
    despensa_llave.quitar(conn, person_id)
    return RedirectResponse("/settings", status_code=303)


@router.post("/settings/despensa/proponer")
@comun._cierra_conexion_async
async def post_despensa_proponer(request: Request, person_id: int = Depends(identity.current_person_id)):
    """BODY-DESPENSA-ENVIO-1 ruling 2: the person's own checkbox -- whether a meal naming pantry
    products is proposed to Hogar at all."""
    f = parse_qs((await request.body()).decode())
    valor = f.get("valor", [""])[0]
    if valor in ("si", "no"):
        conn, _, _ = comun._ctx(person_id)
        despensa_llave.establecer_proponer(conn, person_id, valor == "si")
    return RedirectResponse("/settings", status_code=303)


@router.post("/settings/aplicar_mcp")
@comun._cierra_conexion_async
async def set_aplicar_mcp(request: Request, person_id: int = Depends(identity.current_person_id)):
    """ORCH-CARLOS-DELEGATES-TIER-1-1 ruling 1: the ONLY way this setting ever changes -- a POST
    from the person's own session, behind the same identity.current_person_id every other Ajustes
    route uses. Neither body/mcp.py nor the in-app assistant's tool registry imports
    db.set_aplicar_mcp."""
    f = parse_qs((await request.body()).decode())
    valor = f.get("valor", [""])[0]
    if valor in ("si", "no"):
        conn, _, _ = comun._ctx(person_id)
        db.set_aplicar_mcp(conn, person_id, valor == "si")
    return RedirectResponse("/settings", status_code=303)


# ---- «Lo que ve el asistente» (BODY-NIVEL-DATOS-UI-1): the screen the consent text promises -------

PROVEEDOR_LABEL_KEYS = {
    "anthropic": "ajustes.asistente.proveedor.anthropic",
    "openai": "ajustes.asistente.proveedor.openai",
    "gemini": "ajustes.asistente.proveedor.gemini",
}


@router.get("/ajustes/asistente")
@comun._cierra_conexion
def nivel_datos_view(request: Request, person_id: int = Depends(identity.current_person_id)):
    conn, _, t = comun._ctx(person_id)
    nivel = agente_ajustes.nivel_datos(conn, person_id)
    configurados = agente_cliente.proveedores_configurados()
    proveedores = None
    proveedor_actual = None
    if len(configurados) >= 2:
        proveedores = [{"nombre": n, "etiqueta": t(PROVEEDOR_LABEL_KEYS[n])} for n in configurados]
        proveedor_actual = agente_cliente.nombre_elegido(configurados, conn, person_id)
    guardado = request.query_params.get("guardado") == "1"
    resp = comun._render("asistente_datos.html", t=t, tab="settings", nivel=nivel, guardado=guardado,
                   proveedores=proveedores, proveedor_actual=proveedor_actual,
                   turnos=db.trabaja_turnos_si(conn, person_id))
    resp.headers["Cache-Control"] = "no-store"
    return resp


@router.post("/ajustes/asistente")
@comun._cierra_conexion_async
async def nivel_datos_guardar(request: Request, person_id: int = Depends(identity.current_person_id)):
    f = await comun._form(request)
    nivel = f.get("nivel") or ""
    if nivel not in agente_ajustes.NIVELES:
        raise HTTPException(400)
    conn, _, _ = comun._ctx(person_id)
    agente_ajustes.set_nivel_datos(conn, person_id, nivel)
    proveedor = f.get("proveedor")
    if proveedor:
        if proveedor not in agente_cliente.proveedores_configurados():
            raise HTTPException(400)
        agente_ajustes.set_proveedor(conn, person_id, proveedor)
    return RedirectResponse("/ajustes/asistente?guardado=1", status_code=303)


# ---- «Metas diarias» (BODY-NUTRIENTE-OBJETIVO-1 ruling 6): raises the SAME propose/apply/undo ----
# flow the chat and MCP tool use, never a direct write (this form is not special-cased).

@router.post("/settings/nutriente/proponer")
@comun._cierra_conexion_async
async def nutriente_proponer(request: Request, person_id: int = Depends(identity.current_person_id)):
    f = await comun._form(request)
    conn, _, _ = comun._ctx(person_id)
    conversacion_id = agente_conversacion.crear(conn, person_id)
    try:
        agente_herramientas._proponer_objetivo_nutriente(
            conn, person_id, conversacion_id, f.get("metric_key", ""), f.get("kind", ""),
            f.get("sentido", ""), amount=f.get("amount") or None,
        )
    except agente_herramientas.ToolError:
        pass
    back = cuenta.safe_return_to(f.get("back") or "/settings")
    return RedirectResponse(back, status_code=303)


@comun._cierra_conexion_async
async def _nutriente_propuesta_resolver(request: Request, propuesta_id: int, person_id: int, accion) -> RedirectResponse:
    conn, _, _ = comun._ctx(person_id)
    try:
        accion(conn, person_id, propuesta_id)
    except agente_propuestas.PropuestaAjena:
        pass
    f = await comun._form(request)
    back = cuenta.safe_return_to(f.get("back") or "/settings")
    return RedirectResponse(back, status_code=303)


@router.post("/settings/nutriente/propuestas/{propuesta_id}/aplicar")
async def nutriente_propuesta_aplicar(propuesta_id: int, request: Request,
                                       person_id: int = Depends(identity.current_person_id)):
    return await _nutriente_propuesta_resolver(request, propuesta_id, person_id, agente_propuestas.aplicar)


@router.post("/settings/nutriente/propuestas/{propuesta_id}/descartar")
async def nutriente_propuesta_descartar(propuesta_id: int, request: Request,
                                         person_id: int = Depends(identity.current_person_id)):
    return await _nutriente_propuesta_resolver(request, propuesta_id, person_id, agente_propuestas.descartar)


@router.post("/settings/nutriente/propuestas/{propuesta_id}/deshacer")
async def nutriente_propuesta_deshacer(propuesta_id: int, request: Request,
                                        person_id: int = Depends(identity.current_person_id)):
    """BODY-NUTRIENTE-OBJETIVO-1-M fix 4: the SAME `agente_propuestas.deshacer` body/rutas/hoy.py's
    own `entreno_propuesta_deshacer` calls -- no second undo path."""
    return await _nutriente_propuesta_resolver(request, propuesta_id, person_id, agente_propuestas.deshacer)
