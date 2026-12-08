"""A local Model Context Protocol server over stdio (BODY-MCP-LOCAL-1, ORCH-CARLOS-DELEGATES-
TIER-1-1): the SAME tool registry, at the SAME privacy level, the in-app assistant gets for the
person this PC resolves to (`db.local_person_id`, exactly as body/identity.py's own local-mode
path) -- for an outside caller on this same PC. Run with `python -m body.mcp`. Stdio only: no
socket, no network, no port; nothing here ever reaches anywhere else on its own initiative.
CONNECTING a caller to this server (adding it to that caller's own MCP config) is a separate step,
outside this module, that happens only once the person has said yes -- building this sends nothing
anywhere (ruling 7).

Every tool call goes through the SAME `herramientas.ejecutar` the in-app assistant's own loop
(body/agente/bucle.py) calls -- never a shortcut around it, so this server can never read or
propose more than that level already allows. There is still no apply/undo/delete tool anywhere in
`herramientas.HERRAMIENTAS`, so none of THOSE is ever listed or callable here either: a
`propuesta` tool only ever creates a card in Body's own assistant panel -- in ONE conversation per
MCP session, created lazily on the session's first proposal and tagged `origen='mcp'`
(body/agente/conversacion.py) -- for the person to tap Aplicar there themselves, or (BODY-MCP-
APLICAR-1) to say yes out loud and have this same caller tap it for them.

`aplicar_propuesta` (BODY-MCP-APLICAR-1, ORCH-CARLOS-DELEGATES-TIER-1-1 ruling 2) is the one
exception, and it lives OUTSIDE `herramientas.HERRAMIENTAS` on purpose -- never callable by the
in-app assistant, only by this outside caller. It is listed, and callable, only while the person's
own `aplicar_mcp` setting (body/db.py, changed only through Body's own /settings POST) is ON; it
applies only a proposal THIS caller made (its conversation's `origen` is 'mcp') that is still
`propuesta`, through the SAME `agente_propuestas.aplicar` the web route uses -- never undo, never
delete, never another person's or the in-app assistant's own proposal. Turning the setting back
OFF takes effect on this same long-lived process's very next `tools/list` or `tools/call`, since
both read it fresh (ruling 2).

`descartar_propuesta` (ruling 3) sits beside `aplicar_propuesta`, gated by the same setting: it
retires one of THIS caller's own still-pending proposals (a correction that left an older same-day
proposal obsolete, for instance) through the SAME `agente_propuestas.descartar` the web route's
own Descartar button uses. It writes no health data, so it needs none of `aplicar_propuesta`'s
"the person already said yes" precondition. A proposal this server creates now lives through the
end of the person's own NEXT local day, not 15 minutes (ruling 1, body/agente/propuestas.py's
EXPIRA_MCP_DIAS_SIGUIENTES) -- long enough for a relayed, asynchronous yes to still land.

Caps (ruling 4, BODY-MCP-LOCAL-1-B) bound a RATE, not a session: a rolling window of
`LIMITES["ventana_min"]` minutes holds at most `LIMITES["lecturas"]` reads and `LIMITES["propuestas"]`
proposals, the same ceilings body/agente/bucle.py's own per-question caps (MAX_LECTURAS, MAX_RONDAS)
use, now per window instead of per session -- a long-lived MCP server process (a Claude Code
session keeps one for hours or days) can never be locked out of reading past its first window, the
way a per-process counter would. A capped call's tool error names when to try again, in the
person's own language. Every call -- a read or a proposal, whether it succeeds or is refused --
writes one row to `uso_herramienta_externa` (db.registrar_uso_herramienta_externa): the tool's own
name, the UTC time and the caller id, never its params or its result (ruling 5). Nothing is ever
written to stdout but JSON-RPC frames, both streams UTF-8 regardless of the console's own code
page (BODY-MCP-LOCAL-1-B: MCP stdio is UTF-8, never the platform default); the one line this
module writes elsewhere goes to stderr, and names counts only, never a tool's params or result
(ruling 6).
"""
from __future__ import annotations

import contextlib
import json
import math
import os
import sys
import urllib.error
from collections import deque
from datetime import date, datetime, timedelta, timezone
from typing import IO
from zoneinfo import ZoneInfo

from . import db, despensa_envio, errores, garmin_cuenta, pc_cliente
from .agente import ajustes, bucle
from .agente import conversacion as agente_conversacion
from .agente import herramientas
from .agente import propuestas as agente_propuestas
from .i18n import T
from .rutas import comun

PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "body-local", "version": "1"}
CALLER = "mcp-local"
# BODY-MCP-REMOTO-SERVIDOR-1: the hosted routes' own caller tag, so an audit row names which door
# made the call -- the cap query below (ruling 4) deliberately does NOT filter on this column: it
# is one shared, cross-door budget per person, never a separate one per door.
CALLER_REMOTO = "mcp-remoto"
ORIGEN = "mcp"

# BODY-MCP-REMOTO-CLIENTE-1 ruling 1: the mode is the PC's link, read once at start -- this env var
# is the one escape hatch, read here in code, never a worker command prefix.
MODO_ENV = "BODY_MCP_MODO"
RUTA_HERRAMIENTAS = "/api/asistente/mcp/herramientas"
RUTA_LLAMAR = "/api/asistente/mcp/llamar"

# BODY-MCP-APLICAR-1 (ORCH-CARLOS-DELEGATES-TIER-1-1 ruling 2): the one apply tool, listed only
# while the person's own `aplicar_mcp` setting is ON (checked per tools/list AND per call, so
# turning it off takes effect without restarting this process) -- never part of
# herramientas.HERRAMIENTAS, since the in-app assistant may never call it (ruling 2: "never a
# proposal the in-app assistant made" cuts both ways).
NOMBRE_APLICAR = "aplicar_propuesta"
_PARAM_APLICAR_PROPUESTA = {
    "type": "object",
    "properties": {"propuesta_id": {"type": "integer"}},
    "required": ["propuesta_id"],
    "additionalProperties": False,
}
_DESCRIPCION_APLICAR_PROPUESTA = (
    "Aplica, directamente y sin que la persona tenga que tocar Aplicar en Body, una propuesta que "
    "TÚ (este mismo asistente externo) ya creaste con otra herramienta y que sigue pendiente. "
    "Llama esta herramienta SOLO después de que la persona haya dicho que sí, en palabras "
    "explícitas, en ESTA MISMA conversación -- un 'sí' que te cuenten de otra conversación no "
    "cuenta. La persona lo verá en la pantalla Hoy de Body y lo puede deshacer ahí en cualquier "
    "momento."
)

# ORCH-CARLOS-DELEGATES-TIER-1-1 ruling 3: a sibling tool, listed and gated by the exact same
# `aplicar_mcp` setting as NOMBRE_APLICAR above -- but it writes no health data itself (it only
# moves a proposal OF THIS SAME CALLER's own making from 'propuesta' to the existing 'descartada'
# state, through the same agente_propuestas.descartar the web route's own Descartar button uses),
# so it needs no "the person already said yes" precondition the way aplicar_propuesta does.
NOMBRE_DESCARTAR = "descartar_propuesta"
_PARAM_DESCARTAR_PROPUESTA = {
    "type": "object",
    "properties": {"propuesta_id": {"type": "integer"}},
    "required": ["propuesta_id"],
    "additionalProperties": False,
}
_DESCRIPCION_DESCARTAR_PROPUESTA = (
    "Descarta una propuesta que TÚ (este mismo asistente externo) ya creaste con otra herramienta "
    "y que sigue pendiente -- por ejemplo, una propuesta vieja que una corrección tuya volvió "
    "obsoleta. No necesitas que la persona diga que sí primero: esto no guarda ningún dato de "
    "salud, solo retira la propuesta vieja para que no la vean dos veces."
)

# A rolling window, not a per-process total (BODY-MCP-LOCAL-1-B): "ventana_min" bounds how often
# this caller may call in AT ALL -- a short while, unrelated to how long any ONE proposal stays
# valid now that ORCH-CARLOS-DELEGATES-TIER-1-1 ruling 1 gave an mcp-made proposal its own, much
# longer life. It reuses body/agente/propuestas.py's own EXPIRA_MINUTOS constant only because both
# happen to want "a short while" -- read here rather than restated as a bare number; "lecturas"/
# "propuestas" mirror body/agente/bucle.py's own per-question caps (MAX_LECTURAS, MAX_RONDAS) --
# the same ceiling the in-app assistant holds itself to for one question, now the ceiling for one
# window instead of one session.
#
# "aplicaciones" (BODY-MCP-APLICAR-1, ORCH-CARLOS-DELEGATES-TIER-1-1 ruling 6): an apply is a real
# write, not a mere proposal, so it gets bucle.MAX_LECTURAS -- the same tighter ceiling a read
# already carries, instead of the looser MAX_RONDAS "propuestas" reuses.
LIMITES = {"ventana_min": agente_propuestas.EXPIRA_MINUTOS, "lecturas": bucle.MAX_LECTURAS,
           "propuestas": bucle.MAX_RONDAS, "aplicaciones": bucle.MAX_LECTURAS}

# ORCH-CARLOS-DELEGATES-TIER-1-1 ruling 2: LIMITES["lecturas"] above (bucle.MAX_LECTURAS, unchanged)
# was written for the IN-APP assistant's own per-question budget -- a model call per round, so a
# tight ceiling. The remote door's own reads cost Body only database time, no model call, and the
# person's own key already reaches every figure a read could return, so it gets its OWN, much
# larger per-window ceiling here -- never used by the local stdio door (`_Sesion`, still
# LIMITES["lecturas"]) or by "propuestas"/"aplicaciones" on either door, both unchanged.
MCP_MAX_LECTURAS = 120

# BODY-MCP-REMOTO-SERVIDOR-1 ruling 4: every tool name that counts as "lectura"/"propuesta" for
# the DB-backed remote caps, read off the SAME registry the local in-memory _Tope's own dispatch
# already keys on (herramientas.tipo_de) -- never a second, hand-typed list. NOMBRE_APLICAR is its
# own cap (one tool, not a set); NOMBRE_DESCARTAR is uncapped, same as the local door.
_NOMBRES_LECTURA = frozenset(h["nombre"] for h in herramientas.HERRAMIENTAS if h["tipo"] == "lectura")
_NOMBRES_PROPUESTA = frozenset(h["nombre"] for h in herramientas.HERRAMIENTAS if h["tipo"] == "propuesta")

_PARSE_ERROR = {"code": -32700, "message": "Parse error"}
_METHOD_NOT_FOUND = {"code": -32601, "message": "Method not found"}


class RehusoMCP(herramientas.ToolError):
    """A refusal the shared core (below) raises for one of ITS OWN named reasons (a cap, the
    aplicar_mcp setting, a proposal that is not this caller's own) -- carrying a machine `codigo`
    and raw, unlocalized `campos` alongside the usual localized message. IS-A `herramientas.
    ToolError`, so the local stdio door's existing `except herramientas.ToolError` handling (and
    its `errores.texto_propio(e)` text) needs no change (BODY-MCP-REMOTO-SERVIDOR-1 ruling 2): the
    message is still exactly what it always raised. The remote door (body/rutas/mcp_remoto.py)
    reads `codigo`/`campos` instead -- `campos` carries only a raw ISO timestamp or a plain count,
    never pre-localised text, so the PC's own future client can render it with these same
    `_mensaje_*` functions, reading the person's OWN language setting locally."""

    def __init__(self, mensaje: str, codigo: str, **campos):
        super().__init__(mensaje)
        self.codigo = codigo
        self.campos = campos


class _Tope:
    """One capability's own rolling window: at most `cupo` calls in the last `ventana_min`
    minutes. `reloj` is a zero-argument callable returning the current UTC time -- real time in
    production, an injectable fake in tests, so a test can cross the window without sleeping."""

    def __init__(self, ventana_min: int, cupo: int, reloj):
        self._ventana = timedelta(minutes=ventana_min)
        self._cupo = cupo
        self._reloj = reloj
        self._llamadas: deque = deque()

    def _purgar(self) -> None:
        corte = self._reloj() - self._ventana
        while self._llamadas and self._llamadas[0] < corte:
            self._llamadas.popleft()

    def permite(self) -> bool:
        self._purgar()
        return len(self._llamadas) < self._cupo

    def registrar(self) -> None:
        self._llamadas.append(self._reloj())

    def minutos_para_reintentar(self) -> int:
        self._purgar()
        if not self._llamadas:
            return 0
        resto = (self._llamadas[0] + self._ventana) - self._reloj()
        return max(1, math.ceil(resto.total_seconds() / 60))


class _Sesion:
    """One MCP session's own state: the connection and person it serves, the one conversation its
    proposals land in (created lazily), and this session's own rolling-window caps (BODY-MCP-
    LOCAL-1-B) plus a plain running total of each, for main()'s own stderr summary.

    This is the local stdio door's own half of the shared core's duck-typed contract (conn,
    person_id, caller, conversacion(), tope_lecturas/tope_propuestas/tope_aplicaciones, contar_*)
    -- `_SesionRemota` below is the remote door's other half, read by the exact same functions
    (BODY-MCP-REMOTO-SERVIDOR-1 ruling 2: one implementation, two doors)."""

    caller = CALLER

    def __init__(self, conn, person_id: int, reloj=None):
        self.conn = conn
        self.person_id = person_id
        self.conversacion_id: int | None = None
        reloj = reloj or (lambda: datetime.now(timezone.utc))
        self.tope_lecturas = _Tope(LIMITES["ventana_min"], LIMITES["lecturas"], reloj)
        self.tope_propuestas = _Tope(LIMITES["ventana_min"], LIMITES["propuestas"], reloj)
        self.tope_aplicaciones = _Tope(LIMITES["ventana_min"], LIMITES["aplicaciones"], reloj)
        self.total_lecturas = 0
        self.total_propuestas = 0
        self.total_aplicaciones = 0

    @property
    def puede_aplicar(self) -> bool:
        """BODY-MCP-HTTP-1: read fresh every time (never cached on the session), exactly as
        before -- turning the person's own `aplicar_mcp` setting off takes effect on this
        long-lived process's very next `tools/list` or `tools/call` (mcp.py's own ruling 2)."""
        return db.get_aplicar_mcp(self.conn, self.person_id)

    def conversacion(self) -> int:
        if self.conversacion_id is None:
            self.conversacion_id = agente_conversacion.crear(self.conn, self.person_id, origen=ORIGEN)
        return self.conversacion_id

    def contar_lectura(self) -> None:
        self.total_lecturas += 1

    def contar_propuesta(self) -> None:
        self.total_propuestas += 1

    def contar_aplicacion(self) -> None:
        self.total_aplicaciones += 1


class _TopeDB:
    """A cap backed by the audit table itself (BODY-MCP-REMOTO-SERVIDOR-1 ruling 4) rather than an
    in-memory window: one bounded query -- COUNT and the oldest matching row's timestamp together,
    cached on first use so `permite()` followed by `minutos_para_reintentar()` costs one query, not
    two -- counting ALL of this person's `uso_herramienta_externa` rows (either door, ruling 4
    deliberately gives both doors ONE shared budget) whose `herramienta` is one of `nombres`, in
    the trailing `ventana_min` minutes.

    `_llamar_herramienta`'s own first line writes THIS call's own audit row before any cap is ever
    consulted (the same order the local stdio door already used, ruling 5's "every call, refused
    or not, is audited"), so the count this query reads already includes the current attempt --
    `permite()` allows it through at `<= cupo`, not `< cupo`, for exactly that reason. `registrar()`
    is a no-op: the write that already happened is the count."""

    def __init__(self, conn, person_id: int, nombres, ventana_min: int, cupo: int, reloj):
        self._conn = conn
        self._person_id = person_id
        self._nombres = tuple(nombres)
        self._ventana_min = ventana_min
        self._cupo = cupo
        self._reloj = reloj
        self._consultado = False
        self._n = 0
        self._oldest: str | None = None
        self._ahora: datetime | None = None

    def _consultar(self) -> None:
        if self._consultado:
            return
        self._ahora = self._reloj()
        corte = (self._ahora - timedelta(minutes=self._ventana_min)).isoformat(timespec="seconds")
        placeholders = ",".join("?" * len(self._nombres))
        row = self._conn.execute(
            f"SELECT COUNT(*) AS n, MIN(llamada_en) AS oldest FROM uso_herramienta_externa "
            f"WHERE person_id = ? AND llamada_en >= ? AND herramienta IN ({placeholders})",
            (self._person_id, corte, *self._nombres),
        ).fetchone()
        self._n, self._oldest = row["n"], row["oldest"]
        self._consultado = True

    def permite(self) -> bool:
        self._consultar()
        return self._n <= self._cupo

    def registrar(self) -> None:
        pass

    def minutos_para_reintentar(self) -> int:
        self._consultar()
        if self._oldest is None:
            return 0
        resto = (datetime.fromisoformat(self._oldest) + timedelta(minutes=self._ventana_min)) - self._ahora
        return max(1, math.ceil(resto.total_seconds() / 60))


class _SesionRemota:
    """One HTTP call's own context for the shared MCP core (BODY-MCP-REMOTO-SERVIDOR-1 ruling 2):
    the same shape `_Sesion` carries, so `_lista_herramientas`/`_llamar_herramienta`/
    `_aplicar_propuesta_mcp`/`_descartar_propuesta_mcp` run UNCHANGED for either door -- but every
    cap is a `_TopeDB` read from the audit table instead of an in-memory window, and
    `conversacion_id` is the CLIENT's own, already verified by the route (ruling 3) before this is
    ever built -- `conversacion()` only ever creates one when the client sent none, exactly once,
    never twice, for this one call."""

    caller = CALLER_REMOTO

    def __init__(self, conn, person_id: int, conversacion_id: int | None,
                 puede_aplicar: bool | None = None, reloj=None):
        self.conn = conn
        self.person_id = person_id
        self.conversacion_id = conversacion_id
        # BODY-MCP-HTTP-1 ruling 2: None (every call site this slice did not touch) keeps the
        # ORIGINAL behaviour -- read the person's own `aplicar_mcp` setting fresh -- while an
        # explicit bool lets a caller (the hosted device door's own `aplicar_mcp`, or /mcp's own
        # `permiso == "escritura"`) decide it instead, without this session reading the DB setting
        # at all.
        self._puede_aplicar = puede_aplicar
        reloj = reloj or (lambda: datetime.now(timezone.utc))
        # ORCH-CARLOS-DELEGATES-TIER-1-1 ruling 2: MCP_MAX_LECTURAS, not LIMITES["lecturas"] -- the
        # one difference between this door's own reads cap and the local stdio door's below.
        self.tope_lecturas = _TopeDB(conn, person_id, _NOMBRES_LECTURA, LIMITES["ventana_min"],
                                      MCP_MAX_LECTURAS, reloj)
        self.tope_propuestas = _TopeDB(conn, person_id, _NOMBRES_PROPUESTA, LIMITES["ventana_min"],
                                        LIMITES["propuestas"], reloj)
        self.tope_aplicaciones = _TopeDB(conn, person_id, (NOMBRE_APLICAR,), LIMITES["ventana_min"],
                                          LIMITES["aplicaciones"], reloj)

    @property
    def puede_aplicar(self) -> bool:
        if self._puede_aplicar is not None:
            return self._puede_aplicar
        return db.get_aplicar_mcp(self.conn, self.person_id)

    def conversacion(self) -> int:
        if self.conversacion_id is None:
            self.conversacion_id = agente_conversacion.crear(self.conn, self.person_id, origen=ORIGEN)
        return self.conversacion_id

    def contar_lectura(self) -> None:
        pass

    def contar_propuesta(self) -> None:
        pass

    def contar_aplicacion(self) -> None:
        pass


class _SesionCliente:
    """Remote mode's own half of the shared JSON-RPC envelope (BODY-MCP-REMOTO-CLIENTE-1 ruling 2):
    no DB connection at all -- the hosted server already audits and caps every call, so this side
    only needs the device-key HTTP calls through body/pc_cliente.py's `llamar`, this stdio
    session's own `conversacion_id` (held for the session's life, sent back on every call once the
    server has returned one), the person's interface language (read off `tools/list`'s own
    response, ruling 3), and the same running totals `_Sesion` keeps for main()'s stderr summary."""

    caller = CALLER_REMOTO

    def __init__(self):
        self.conversacion_id: int | None = None
        self.idioma = "es"
        self.total_lecturas = 0
        self.total_propuestas = 0
        self.total_aplicaciones = 0


class _RehusoClienteMCP(herramientas.ToolError):
    """Remote mode's own refusal (ruling 2): `mensaje` is ALREADY the fully localized text to
    show -- `_procesar_mensaje`'s existing `except herramientas.ToolError` branch
    (`errores.texto_propio(e)`) renders it unchanged, so the shared JSON-RPC envelope needs no new
    branch for the client's own backend."""


def _modo_remoto() -> bool:
    """Ruling 1: read once, at start -- a link on this PC means REMOTE, `EnlaceFaltante` means
    LOCAL exactly as before. `BODY_MCP_MODO=local` is the one escape hatch, checked first."""
    if os.environ.get(MODO_ENV) == "local":
        return False
    try:
        pc_cliente.leer_enlace()
    except pc_cliente.EnlaceFaltante:
        return False
    return True


def _mensaje_aplicar_expirada_remoto(idioma: str, expira_en, zona=None) -> str:
    """The remote client's own rendering of `aplicar_expirada` (ruling 3): same i18n key and
    placeholders as `_mensaje_aplicar_expirada` above, but this side has no DB to read the
    person's configured timezone from, so it converts the server's raw UTC timestamp using this
    PC's own local timezone (`astimezone(None)`, the default) instead -- the PC the person's own
    desk session runs on, same as the message's own "render it locally" intent. `zona`: an
    explicit override so a test can make the conversion deterministic regardless of the machine
    it runs on; production never passes one."""
    t = T(idioma)
    if not isinstance(expira_en, str):
        return t("mcp.remoto.error_interno")
    try:
        local = datetime.fromisoformat(expira_en).astimezone(zona)
    except ValueError:
        return t("mcp.remoto.error_interno")
    return t("asistente.mcp.aplicar_expirada", fecha=t.long_date(local.date()),
             hora=f"{local.hour:02d}:{local.minute:02d}")


def _error_remoto_a_rehuso(sesion: _SesionCliente, nombre_str: str, data: dict) -> _RehusoClienteMCP:
    """Maps one POST /llamar refusal body `{"error": codigo, ...campos}` to the SAME localized
    text the local door already shows for that reason (ruling 3) -- `_mensaje_tope_*` already take
    a bare `idioma`, reused verbatim; the others normally take a `_Sesion` to read its `.conn` for
    the language (and, for `aplicar_expirada`, the timezone) -- this side has neither, so it reads
    the same i18n keys directly instead of calling those `_Sesion`-shaped functions. Byte-identical
    output text either way. BODY-MCP-HTTP-1: body/rutas/mcp_http.py, which knows the signed-in
    person's language but keeps no `_SesionCliente` of its own, builds a bare one
    (`_SesionCliente()`, `.idioma` set) just to call this -- this signature stays exactly as
    tests/test_mcp_cliente_remoto.py (outside this slice's touches) already calls it."""
    idioma = sesion.idioma
    t = T(idioma)
    codigo = data.get("error")
    if codigo == "limite":
        minutos = data.get("minutos")
        minutos = minutos if isinstance(minutos, int) else 1
        if nombre_str == NOMBRE_APLICAR:
            texto = _mensaje_tope_aplicaciones(idioma, minutos)
        elif herramientas.tipo_de(nombre_str) == "lectura":
            texto = _mensaje_tope_lecturas(idioma, minutos)
        else:
            texto = _mensaje_tope_propuestas(idioma, minutos)
        return _RehusoClienteMCP(texto)
    if codigo == "aplicar_apagado":
        return _RehusoClienteMCP(t("asistente.mcp.aplicar_apagado"))
    if codigo == "aplicar_no_propia":
        return _RehusoClienteMCP(t("asistente.mcp.aplicar_no_propia"))
    if codigo == "aplicar_no_vigente":
        return _RehusoClienteMCP(t("asistente.mcp.aplicar_no_vigente"))
    if codigo == "aplicar_expirada":
        return _RehusoClienteMCP(_mensaje_aplicar_expirada_remoto(idioma, data.get("expira_en")))
    if codigo == "descartar_apagado":
        return _RehusoClienteMCP(t("asistente.mcp.descartar_apagado"))
    if codigo == "conversacion_ajena":
        return _RehusoClienteMCP(t("mcp.remoto.conversacion_ajena"))
    if codigo == "herramienta_rechazada":
        mensaje = data.get("mensaje")
        # BODY-MCP-LISTA-CAMBIADA-1 ruling 3: the hosted door's own `motivo` (set only for the
        # three schema-shape errors, or BODY-HOGAR-NOTA-SESION-GUARD-1's guard) rides along onto
        # this `_RehusoClienteMCP`, so `_procesar_mensaje`'s existing `except ToolError` branch
        # above carries it into `_meta.motivo` the same way a local-mode refusal does.
        motivo = data.get("motivo")
        return _RehusoClienteMCP(mensaje if isinstance(mensaje, str) else t("mcp.remoto.error_interno"),
                                  motivo if isinstance(motivo, str) else None)
    return _RehusoClienteMCP(t("mcp.remoto.error_interno"))


def _lista_herramientas_remota(sesion: _SesionCliente) -> list[dict]:
    """Ruling 4: tools/list failing never stops `initialize` from answering -- any failure here
    (network, a non-200 status, a malformed body) is logged (class or status, never the tool
    name -- there is none for a list call) and answered with an empty tool list, never raised."""
    try:
        status, data = pc_cliente.llamar("GET", RUTA_HERRAMIENTAS)
    except Exception as e:
        print(f"mcp remoto tools/list error: {type(e).__name__}", file=sys.stderr)
        return []
    if status != 200 or not isinstance(data, dict):
        print(f"mcp remoto tools/list error: status={status}", file=sys.stderr)
        return []
    idioma = data.get("idioma")
    if isinstance(idioma, str):
        sesion.idioma = idioma
    tools = data.get("herramientas")
    return tools if isinstance(tools, list) else []


def _llamar_herramienta_remota(sesion: _SesionCliente, nombre, argumentos: dict) -> tuple[str, dict, bool]:
    """Ruling 5: never a silent fallback to the local database on ANY failure -- every way this
    can go wrong (a connection failure, a non-200/non-dict response, a refusal the server sent)
    raises `_RehusoClienteMCP` with the already-localized text instead, so `_procesar_mensaje`'s
    existing `except herramientas.ToolError` branch (unchanged) is the only path that ever runs
    for it; stderr carries the exception class or HTTP status and the tool NAME only (ruling 5)."""
    nombre_str = nombre if isinstance(nombre, str) else str(nombre)
    cuerpo: dict = {"nombre": nombre_str, "argumentos": argumentos}
    if sesion.conversacion_id is not None:
        cuerpo["conversacion_id"] = sesion.conversacion_id
    body_bytes = json.dumps(cuerpo, ensure_ascii=False).encode("utf-8")
    try:
        status, data = pc_cliente.llamar("POST", RUTA_LLAMAR, body=body_bytes,
                                          headers={"Content-Type": "application/json"})
    except urllib.error.URLError as e:
        print(f"mcp remoto tools/call error: {type(e).__name__} herramienta={nombre_str!r}", file=sys.stderr)
        raise _RehusoClienteMCP(T(sesion.idioma)("mcp.remoto.red_fallo")) from e
    except Exception as e:
        print(f"mcp remoto tools/call error: {type(e).__name__} herramienta={nombre_str!r}", file=sys.stderr)
        raise _RehusoClienteMCP(T(sesion.idioma)("mcp.remoto.error_interno")) from e
    if status == 401:
        print(f"mcp remoto tools/call error: status=401 herramienta={nombre_str!r}", file=sys.stderr)
        raise _RehusoClienteMCP(T(sesion.idioma)("mcp.remoto.clave_invalida"))
    if status == 403:
        print(f"mcp remoto tools/call error: status=403 herramienta={nombre_str!r}", file=sys.stderr)
        raise _RehusoClienteMCP(T(sesion.idioma)("mcp.remoto.sin_permiso"))
    if status != 200 or not isinstance(data, dict):
        print(f"mcp remoto tools/call error: status={status} herramienta={nombre_str!r}", file=sys.stderr)
        raise _RehusoClienteMCP(T(sesion.idioma)("mcp.remoto.error_interno"))
    if "error" in data:
        raise _error_remoto_a_rehuso(sesion, nombre_str, data)
    conversacion_id = data.get("conversacion_id")
    if isinstance(conversacion_id, int):
        sesion.conversacion_id = conversacion_id
    tipo, salida = data.get("tipo"), data.get("salida")
    if not isinstance(tipo, str) or not isinstance(salida, dict):
        print(f"mcp remoto tools/call error: esquema herramienta={nombre_str!r}", file=sys.stderr)
        raise _RehusoClienteMCP(T(sesion.idioma)("mcp.remoto.error_interno"))
    if tipo == "lectura":
        sesion.total_lecturas += 1
    elif tipo == "propuesta":
        sesion.total_propuestas += 1
    elif tipo == "aplicacion":
        sesion.total_aplicaciones += 1
    return tipo, salida, bool(data.get("aviso_reloj"))


def _herramienta_mcp(especificacion: dict) -> dict:
    return {"name": especificacion["nombre"], "description": especificacion["descripcion"],
            "inputSchema": especificacion["parametros"]}


def _nivel(sesion: _Sesion) -> str:
    herramientas.fijar_turnos_actual(db.trabaja_turnos_si(sesion.conn, sesion.person_id))
    return ajustes.nivel_datos(sesion.conn, sesion.person_id)


def _herramienta_aplicar() -> dict:
    return {"name": NOMBRE_APLICAR, "description": _DESCRIPCION_APLICAR_PROPUESTA,
            "inputSchema": _PARAM_APLICAR_PROPUESTA}


def _herramienta_descartar() -> dict:
    return {"name": NOMBRE_DESCARTAR, "description": _DESCRIPCION_DESCARTAR_PROPUESTA,
            "inputSchema": _PARAM_DESCARTAR_PROPUESTA}


def _lista_herramientas(sesion) -> list[dict]:
    if isinstance(sesion, _SesionCliente):
        return _lista_herramientas_remota(sesion)
    nivel = _nivel(sesion)
    tools = [_herramienta_mcp(e) for e in bucle._tool_specs(nivel)]
    if sesion.puede_aplicar:
        tools.append(_herramienta_aplicar())
        tools.append(_herramienta_descartar())
    return tools


def _idioma(sesion: _Sesion) -> str:
    return db.person(sesion.conn, sesion.person_id)["language"]


def _dia_mas_reciente_garmin(conn, person_id: int) -> str | None:
    """BODY-MCP-COPIA-PC-1 ruling 1: `garmin_cuenta.dias_garmin_con_valor`'s own shape (no window
    -- this person's whole history, one query), never `db.days_with_data` (counts an all-NULL/
    empty Garmin day as data -- the same distinction body/agente/herramientas.py:1004-1005 already
    draws). `None` when this home has never stored a Garmin value at all."""
    dias = garmin_cuenta.dias_garmin_con_valor(conn, person_id)
    return max(dias) if dias else None


def _titulo_copia_pc(sesion: "_Sesion") -> str:
    """Ruling 2: serverInfo's own `title`, the same short label `_linea_copia_pc` below opens
    with, in the person's own language."""
    return T(_idioma(sesion))("asistente.mcp.copia_pc_titulo")


def _linea_copia_pc(sesion: "_Sesion") -> str:
    """Ruling 1, 2: this home's own data is this PC's own copy, never the server's -- every LOCAL
    tools/call result (`_con_copia_pc` below) and `initialize`'s own `instructions` open with this
    one line, naming the person's last day with a stored Garmin value (ruling 4's marker census,
    DECISIONS.md BODY-MCP-COPIA-PC-1: this home carries no marker that it was ever moved or
    exported to a server, so this sentence is the only one built)."""
    t = T(_idioma(sesion))
    dia = _dia_mas_reciente_garmin(sesion.conn, sesion.person_id)
    if dia is None:
        return t("asistente.mcp.copia_pc_sin_fecha")
    return t("asistente.mcp.copia_pc_con_fecha", fecha=comun._short_date(t, date.fromisoformat(dia)))


def _con_copia_pc(sesion, contenido: list[dict]) -> list[dict]:
    """Ruling 1: every LOCAL-mode tools/call result -- a read, a proposal, an apply, a discard, a
    refusal or an internal error alike -- begins with `_linea_copia_pc`'s own line. REMOTE mode
    (`_SesionCliente`) never reaches this function with anything but `False` from the isinstance
    check below, and the hosted `/mcp` (`body/rutas/mcp_http.py`) has its own `_procesar_uno`, so
    it never reaches `_procesar_mensaje` at all -- ruling 1's "REMOTE mode and the hosted /mcp add
    nothing"."""
    if not isinstance(sesion, _Sesion):
        return contenido
    return [{"type": "text", "text": _linea_copia_pc(sesion)}] + contenido


def _mensaje_tope_lecturas(idioma: str, minutos: int) -> str:
    return T(idioma)("asistente.mcp.limite_lecturas", minutos=minutos)


def _mensaje_tope_propuestas(idioma: str, minutos: int) -> str:
    return T(idioma)("asistente.mcp.limite_propuestas", minutos=minutos)


def _mensaje_tope_aplicaciones(idioma: str, minutos: int) -> str:
    return T(idioma)("asistente.mcp.limite_aplicaciones", minutos=minutos)


def _mensaje_aplicar_apagado(sesion: _Sesion) -> str:
    return T(_idioma(sesion))("asistente.mcp.aplicar_apagado")


def _mensaje_aplicar_no_propia(sesion: _Sesion) -> str:
    return T(_idioma(sesion))("asistente.mcp.aplicar_no_propia")


def _mensaje_aplicar_no_vigente(sesion: _Sesion) -> str:
    return T(_idioma(sesion))("asistente.mcp.aplicar_no_vigente")


def _mensaje_aplicar_expirada(sesion: _Sesion, expira_en: str) -> str:
    """Ruling 4: when `aplicar_propuesta` meets a proposal that turned out to be expired, the
    message names WHEN it expired -- in the person's own language and local time -- and says to
    propose again, never just the generic "no longer pending" every other non-apply outcome still
    gets from `_mensaje_aplicar_no_vigente`."""
    t = T(_idioma(sesion))
    tz = ZoneInfo(db.person(sesion.conn, sesion.person_id).get("timezone") or "America/Bogota")
    local = datetime.fromisoformat(expira_en).astimezone(tz)
    return t("asistente.mcp.aplicar_expirada", fecha=t.long_date(local.date()),
             hora=f"{local.hour:02d}:{local.minute:02d}")


def _mensaje_descartar_apagado(sesion: _Sesion) -> str:
    return T(_idioma(sesion))("asistente.mcp.descartar_apagado")


def _aplicar_propuesta_mcp(sesion: _Sesion, argumentos: dict) -> dict:
    """`aplicar_propuesta` (BODY-MCP-APLICAR-1, ORCH-CARLOS-DELEGATES-TIER-1-1 rulings 2, 3, 6):
    refuses with a plain tool error when the setting is OFF, when `propuesta_id` is not an int,
    when the row does not exist, is not this person's, was not made by this same outside caller
    (its conversation's `origen` must be 'mcp' -- never a proposal the in-app assistant made), or
    is no longer in state 'propuesta' (already applied, discarded, expired, or drifted). Applies
    through the SAME `agente_propuestas.aplicar` the web route uses, then ties the row to this
    outside apply (db.marcar_aplicada_via_mcp) for the panel's own label."""
    if not sesion.puede_aplicar:
        raise RehusoMCP(_mensaje_aplicar_apagado(sesion), "aplicar_apagado")
    if not sesion.tope_aplicaciones.permite():
        minutos = sesion.tope_aplicaciones.minutos_para_reintentar()
        raise RehusoMCP(_mensaje_tope_aplicaciones(_idioma(sesion), minutos), "limite", minutos=minutos)
    propuesta_id = argumentos.get("propuesta_id")
    if not isinstance(propuesta_id, int):
        raise herramientas.ToolError("propuesta_id debe ser un entero")
    fila = sesion.conn.execute(
        "SELECT conversacion_id FROM propuesta_agente WHERE id = ? AND person_id = ?",
        (propuesta_id, sesion.person_id),
    ).fetchone()
    if fila is None or agente_conversacion.origen_de(sesion.conn, fila["conversacion_id"]) != ORIGEN:
        raise RehusoMCP(_mensaje_aplicar_no_propia(sesion), "aplicar_no_propia")
    resultado = agente_propuestas.aplicar(sesion.conn, sesion.person_id, propuesta_id)
    if resultado["estado"] == "expirada":
        raise RehusoMCP(_mensaje_aplicar_expirada(sesion, resultado["expira_en"]), "aplicar_expirada",
                         expira_en=resultado["expira_en"])
    if resultado["estado"] != "aplicada":
        raise RehusoMCP(_mensaje_aplicar_no_vigente(sesion), "aplicar_no_vigente")
    db.marcar_aplicada_via_mcp(sesion.conn, propuesta_id)
    sesion.tope_aplicaciones.registrar()
    sesion.contar_aplicacion()
    # BODY-DESPENSA-EN-CASA-1 ruling 3: this door has no FastAPI BackgroundTasks of its own (a
    # stdio JSON-RPC loop, not an HTTP request) -- a synchronous, best-effort send right here,
    # never raised past this call: cheap and safe even when this proposal was never about a meal
    # at all (nothing pending, nothing sent).
    try:
        despensa_envio.procesar_pendientes(sesion.conn, sesion.person_id)
    except Exception:
        pass
    return {"propuesta_id": propuesta_id, "estado": resultado["estado"]}


def _descartar_propuesta_mcp(sesion: _Sesion, argumentos: dict) -> dict:
    """`descartar_propuesta` (ORCH-CARLOS-DELEGATES-TIER-1-1 ruling 3): refuses with a plain tool
    error when the setting is OFF, when `propuesta_id` is not an int, when the row does not exist,
    is not this person's, or was not made by this same outside caller (its conversation's `origen`
    must be 'mcp'), or is no longer in state 'propuesta' (already applied, discarded, expired, or
    drifted) -- naming why in each case, in the person's own language, the same two refusal
    messages `aplicar_propuesta` above already carries. Discards through the SAME
    `agente_propuestas.descartar` the web route's own Descartar button uses; writes no health
    data itself, so it carries no drift check and needs no "the person already said yes"
    precondition."""
    if not sesion.puede_aplicar:
        raise RehusoMCP(_mensaje_descartar_apagado(sesion), "descartar_apagado")
    propuesta_id = argumentos.get("propuesta_id")
    if not isinstance(propuesta_id, int):
        raise herramientas.ToolError("propuesta_id debe ser un entero")
    fila = sesion.conn.execute(
        "SELECT conversacion_id FROM propuesta_agente WHERE id = ? AND person_id = ?",
        (propuesta_id, sesion.person_id),
    ).fetchone()
    if fila is None or agente_conversacion.origen_de(sesion.conn, fila["conversacion_id"]) != ORIGEN:
        raise RehusoMCP(_mensaje_aplicar_no_propia(sesion), "aplicar_no_propia")
    resultado = agente_propuestas.descartar(sesion.conn, sesion.person_id, propuesta_id)
    if resultado["estado"] != "descartada":
        raise RehusoMCP(_mensaje_aplicar_no_vigente(sesion), "aplicar_no_vigente")
    return {"propuesta_id": propuesta_id, "estado": resultado["estado"]}


def _llamar_herramienta(sesion, nombre, argumentos: dict) -> tuple[str, dict, bool]:
    """Dispatches one `tools/call` -- every attempt, successful or refused, is audited first
    (ruling 5). A read goes straight to `herramientas.ejecutar`; a proposal gets this session's one
    lazily-created, 'mcp'-tagged conversation; `aplicar_propuesta` (BODY-MCP-APLICAR-1) goes to
    `_aplicar_propuesta_mcp`, which carries its own refusals. Raises `herramientas.ToolError`
    (caught by the caller) for an unknown name, a cap reached (its message naming when to try
    again, BODY-MCP-LOCAL-1-B), or anything `herramientas.ejecutar` itself refuses. Returns (tipo,
    salida, aviso_reloj) -- the caller needs `tipo` to decide whether the result also gets the
    "you'll see this on Hoy" line (a plain proposal) or the "applied, undo it in Body" line (an
    apply); `aviso_reloj` (BODY-SERIES-UNIDAD-1 ruling 3) is True only for a `registrar_entreno`
    proposal whose own watch-sets read failed, so the caller can add the one extra line telling
    the person's sets were saved without the watch's.

    BODY-MCP-REMOTO-CLIENTE-1 ruling 2: a `_SesionCliente` has no DB at all, so it dispatches to
    `_llamar_herramienta_remota` instead -- the one thing that differs between the two backends;
    the JSON-RPC envelope that calls this function (`_procesar_mensaje`) is unchanged either way."""
    if isinstance(sesion, _SesionCliente):
        return _llamar_herramienta_remota(sesion, nombre, argumentos)
    nombre_str = nombre if isinstance(nombre, str) else str(nombre)
    db.registrar_uso_herramienta_externa(sesion.conn, sesion.person_id, nombre_str, sesion.caller)
    if nombre_str == NOMBRE_APLICAR:
        return "aplicacion", _aplicar_propuesta_mcp(sesion, argumentos), False
    if nombre_str == NOMBRE_DESCARTAR:
        return "descarte", _descartar_propuesta_mcp(sesion, argumentos), False
    nivel = _nivel(sesion)
    tipo = herramientas.tipo_de(nombre) if isinstance(nombre, str) else None
    if tipo is None:
        # BODY-MCP-LISTA-CAMBIADA-1: this is the SAME "unknown tool" case herramientas.ejecutar's
        # own check raises for a caller that reaches it directly (body/agente/bucle.py) -- this
        # site short-circuits before ejecutar is ever called (tipo is needed below to pick the
        # lectura/propuesta branch), so it carries the identical code and sentence by hand.
        raise herramientas.ToolError(f"herramienta desconocida: {nombre_str!r}" + herramientas.AVISO_LISTA_CAMBIADA,
                                      codigo=herramientas.CODIGO_LISTA_CAMBIADA)
    if tipo == "lectura":
        if not sesion.tope_lecturas.permite():
            minutos = sesion.tope_lecturas.minutos_para_reintentar()
            raise RehusoMCP(_mensaje_tope_lecturas(_idioma(sesion), minutos), "limite", minutos=minutos)
        salida = herramientas.ejecutar(sesion.conn, sesion.person_id, nombre, argumentos, nivel)
        sesion.tope_lecturas.registrar()
        sesion.contar_lectura()
        return tipo, salida, False
    if not sesion.tope_propuestas.permite():
        minutos = sesion.tope_propuestas.minutos_para_reintentar()
        raise RehusoMCP(_mensaje_tope_propuestas(_idioma(sesion), minutos), "limite", minutos=minutos)
    conversacion_id = sesion.conversacion()
    salida = herramientas.ejecutar(sesion.conn, sesion.person_id, nombre, argumentos, nivel, conversacion_id)
    registro = salida.pop("_registro", None)
    aviso_reloj = bool(registro and registro.get("despues_json", {}).get("reloj_fallo"))
    sesion.tope_propuestas.registrar()
    sesion.contar_propuesta()
    return tipo, salida, aviso_reloj


def _responder(id_, *, resultado=None, error=None) -> dict:
    msg = {"jsonrpc": "2.0", "id": id_}
    if error is not None:
        msg["error"] = error
    else:
        msg["result"] = resultado
    return msg


def _procesar_mensaje(sesion: _Sesion, msg: dict) -> dict | None:
    id_ = msg.get("id")
    es_notificacion = "id" not in msg
    metodo = msg.get("method")
    if metodo == "initialize":
        if isinstance(sesion, _Sesion):
            # BODY-MCP-COPIA-PC-1 ruling 2: LOCAL mode only -- the same line as every tools/call
            # result, so the very first thing a client reads already says where the data lives.
            return _responder(id_, resultado={
                "protocolVersion": PROTOCOL_VERSION,
                "serverInfo": {**SERVER_INFO, "title": _titulo_copia_pc(sesion)},
                "capabilities": {"tools": {}}, "instructions": _linea_copia_pc(sesion),
            })
        return _responder(id_, resultado={
            "protocolVersion": PROTOCOL_VERSION, "serverInfo": SERVER_INFO,
            "capabilities": {"tools": {}},
        })
    if metodo == "notifications/initialized":
        return None
    if metodo == "tools/list":
        return _responder(id_, resultado={"tools": _lista_herramientas(sesion)})
    if metodo == "tools/call":
        params = msg.get("params")
        params = params if isinstance(params, dict) else {}
        nombre = params.get("name")
        argumentos = params.get("arguments")
        argumentos = argumentos if isinstance(argumentos, dict) else {}
        try:
            tipo, salida, aviso_reloj = _llamar_herramienta(sesion, nombre, argumentos)
        except herramientas.ToolError as e:
            texto = errores.texto_propio(e)
            resultado = {"content": _con_copia_pc(sesion, [{"type": "text", "text": texto}]), "isError": True}
            # BODY-MCP-LISTA-CAMBIADA-1 ruling 3: a stable machine word, carried only when the
            # raise set one (today, only the three schema-shape errors and
            # BODY-HOGAR-NOTA-SESION-GUARD-1's own guard) -- every other ToolError's bytes on the
            # wire are unchanged.
            if e.codigo is not None:
                resultado["_meta"] = {"motivo": e.codigo}
            return _responder(id_, resultado=resultado)
        except Exception as e:
            # Ruling 4 (BODY-SERIES-UNIDAD-1): the server never dies on a tool call -- anything
            # else `_llamar_herramienta` raises (a bad Garmin payload, a DB error, ...) answers
            # THIS request only, rolls back whatever it left half-done, and the next line is still
            # read. Only the exception's TYPE and the tool's own name reach stderr (ruling 6
            # already in force above); never its message, never the call's arguments.
            sesion.conn.rollback()
            nombre_str = nombre if isinstance(nombre, str) else str(nombre)
            print(f"mcp tools/call error: {errores.texto_seguro(e)} herramienta={nombre_str!r}", file=sys.stderr)
            t = T(_idioma(sesion))
            return _responder(id_, resultado={
                "content": _con_copia_pc(sesion, [{"type": "text", "text": t("asistente.mcp.error_interno")}]),
                "isError": True,
            })
        contenido = [{"type": "text", "text": json.dumps(salida, ensure_ascii=False)}]
        if tipo == "propuesta":
            # BODY-MCP-LOCAL-1-B: a proposal only ever creates a card on Body's own Hoy screen --
            # this plain sentence is the one place the caller is told so, since a bare
            # propuesta_id/estado pair names nothing the caller could show the person itself.
            t = T(_idioma(sesion))
            contenido.insert(0, {"type": "text",
                                  "text": t("asistente.mcp.resultado_ubicacion", pantalla=t("nav.today"))})
            if aviso_reloj:
                # Ruling 3 (BODY-SERIES-UNIDAD-1): the watch's sets were a help, not a
                # precondition -- this is the one place the caller (who cannot see the Hoy card
                # directly) is told the proposal still saved on the person's own spoken sets.
                contenido.insert(0, {"type": "text", "text": t("asistente.mcp.entreno_reloj_fallo")})
        elif tipo == "aplicacion":
            # BODY-MCP-APLICAR-1: says what was applied and that it can be undone in Body (THE
            # WORK step 2) -- never "tap Aplicar", since this call already did that.
            t = T(_idioma(sesion))
            contenido.insert(0, {"type": "text",
                                  "text": t("asistente.mcp.aplicar_resultado", pantalla=t("nav.today"))})
        elif tipo == "descarte":
            # Ruling 3: this caller never sees the Hoy card directly, so this is the one place it
            # is told the old proposal is gone.
            t = T(_idioma(sesion))
            contenido.insert(0, {"type": "text", "text": t("asistente.mcp.descartar_resultado")})
        return _responder(id_, resultado={"content": _con_copia_pc(sesion, contenido)})
    if es_notificacion:
        return None
    return _responder(id_, error=_METHOD_NOT_FOUND)


def _bucle_jsonrpc(sesion, entrada: IO[str], salida: IO[str]) -> None:
    """The one JSON-RPC read/respond loop, shared by `ejecutar` (local, a DB-backed `_Sesion`) and
    `ejecutar_remoto` (a `_SesionCliente`, no DB at all) -- reads newline-delimited requests from
    `entrada`, writes newline-delimited responses to `salida`, until `entrada` is exhausted (the
    caller's pipe closed)."""
    for linea in entrada:
        linea = linea.strip()
        if not linea:
            continue
        try:
            msg = json.loads(linea)
        except ValueError:
            respuesta = _responder(None, error=_PARSE_ERROR)
        else:
            respuesta = _procesar_mensaje(sesion, msg) if isinstance(msg, dict) else _responder(
                None, error=_PARSE_ERROR)
        if respuesta is not None:
            salida.write(json.dumps(respuesta, ensure_ascii=False))
            salida.write("\n")
            salida.flush()


def ejecutar(entrada: IO[str], salida: IO[str], conn, person_id: int, reloj=None) -> _Sesion:
    """Returns the session, so a caller (tests/test_mcp.py, or main() below for its own stderr
    summary) can read its final counters. `reloj`: BODY-MCP-LOCAL-1-B's injectable clock for the
    rolling-window caps, real time (the default) in production, a fake in tests that must cross a
    window without sleeping."""
    sesion = _Sesion(conn, person_id, reloj)
    _bucle_jsonrpc(sesion, entrada, salida)
    return sesion


def ejecutar_remoto(entrada: IO[str], salida: IO[str]) -> _SesionCliente:
    """BODY-MCP-REMOTO-CLIENTE-1 ruling 1: remote mode's own entry point -- never opens the local
    database, never touches `db` at all. Returns the session for main()'s own stderr summary,
    exactly as `ejecutar` does for local mode."""
    sesion = _SesionCliente()
    _bucle_jsonrpc(sesion, entrada, salida)
    return sesion


def main() -> None:
    # MCP stdio is UTF-8, never whatever code page the console happens to be in (BODY-MCP-LOCAL-1-B):
    # on Windows, a tool description carrying "é" written in the console's own encoding arrives as a
    # single byte a UTF-8 client cannot decode, and a client's own UTF-8 "ñ" on stdin would be
    # mis-decoded the same way without this. `hasattr` guards a test double (e.g. io.StringIO) that
    # carries no `reconfigure` of its own; a real stdin/stdout always has one.
    if hasattr(sys.stdin, "reconfigure"):
        sys.stdin.reconfigure(encoding="utf-8", newline="\n")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    if _modo_remoto():
        # Ruling 1: remote mode never opens the local database -- no db.connect, no ensure_ready,
        # no local_person_id.
        sesion = ejecutar_remoto(sys.stdin, sys.stdout)
        print(f"body.mcp: {sesion.total_lecturas} lecturas, {sesion.total_propuestas} propuestas, "
              f"{sesion.total_aplicaciones} aplicaciones", file=sys.stderr)
        return
    conn = db.connect()
    with contextlib.closing(conn):
        db.ensure_ready(conn)
        person_id = db.local_person_id(conn)
        sesion = ejecutar(sys.stdin, sys.stdout, conn, person_id)
        print(f"body.mcp: {sesion.total_lecturas} lecturas, {sesion.total_propuestas} propuestas, "
              f"{sesion.total_aplicaciones} aplicaciones", file=sys.stderr)


if __name__ == "__main__":
    main()
