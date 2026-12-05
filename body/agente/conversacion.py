"""Conversations with Body's assistant, stored per person (BODY-ASISTENTE-PROVEEDOR-1, decision
4). Tool results are stored too -- they are the person's own data, on Body's own disk -- so the
history sent back to the provider is rebuilt server-side from these rows (agent-capabilities-v1
section 7: a server-stored history needs no signing).
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone


class ConversacionAjena(Exception):
    """A conversacion_id that exists but belongs to another person, or does not exist at all."""


def _ahora() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _ahora_dt() -> datetime:
    """Real UTC now, as a datetime -- its own patchable name (BODY-VENCE-MCP-ROJO-1) so a test can
    pin `pendientes_mcp`'s own default clock without touching the ISO-string `_ahora()` above,
    which `crear`'s `creada_en` still uses unpinned."""
    return datetime.now(timezone.utc)


def crear(conn: sqlite3.Connection, person_id: int, titulo: str | None = None,
          origen: str | None = None) -> int:
    with conn:
        cur = conn.execute(
            "INSERT INTO conversacion_agente (person_id, creada_en, titulo, origen) VALUES (?, ?, ?, ?)",
            (person_id, _ahora(), titulo, origen),
        )
    return cur.lastrowid


def origen_de(conn: sqlite3.Connection, conversacion_id: int) -> str | None:
    """This conversation's `origen` column (BODY-MCP-LOCAL-1): None for one started in Body's own
    chat panel, 'mcp' for one the local MCP server started -- so the panel can label its proposal
    cards. None too for an id that does not exist; the caller already owns the ownership check."""
    row = conn.execute("SELECT origen FROM conversacion_agente WHERE id = ?", (conversacion_id,)).fetchone()
    return row["origen"] if row else None


def pendientes_mcp(conn: sqlite3.Connection, person_id: int,
                    ahora: datetime | None = None) -> tuple[int, int | None, str | None]:
    """(count, newest conversation id, soonest expira_en) of proposals still in state 'propuesta'
    AND still in force -- `expira_en` strictly after `ahora` -- sitting in a conversation whose
    `origen` is the outside caller ('mcp') -- BODY-MCP-LOCAL-1-B, the person's own visibility into
    what their personal assistant proposed through the local MCP server, widened by BODY-MCP-
    PENDIENTES-VIGENCIA-1: a proposal's expiry is set at creation (propuestas.py's own
    EXPIRA_MINUTOS or next-local-day rule) but only marked 'expirada' lazily, the next time
    something touches it -- so without this filter a proposal nobody ever opened would count and
    link here forever, past its own expira_en. Hoy's own line and the assistant panel's default
    both read this, one statement, so the route cost the same person-level fact reaches two screens
    from costs only once. BODY-HOY-LO-QUE-VENCE-1: the third value, the SOONEST `expira_en` among
    those still in force, is Hoy's own "coming due" strip's `dia` for this fact -- the same
    statement, one more column, never a second read. `ahora`: real UTC now by default, an
    injectable clock for tests. (0, None, None) when there is none still in force."""
    ahora_iso = (ahora or _ahora_dt()).isoformat(timespec="seconds")
    row = conn.execute(
        "SELECT COUNT(*) AS n, MAX(p.conversacion_id) AS id, MIN(p.expira_en) AS expira FROM propuesta_agente p "
        "JOIN conversacion_agente c ON c.id = p.conversacion_id "
        "WHERE p.person_id = ? AND p.estado = 'propuesta' AND p.expira_en > ? AND c.origen = 'mcp'",
        (person_id, ahora_iso),
    ).fetchone()
    return row["n"], row["id"], row["expira"]


def aplicados_mcp_recientes(conn: sqlite3.Connection, person_id: int, ahora: datetime,
                             horas: int = 24, via: str = "mcp") -> tuple[int, int | None]:
    """(count, newest conversation id) of proposals this OUTSIDE caller applied itself in the last
    `horas` hours, through its own `aplicar_propuesta` tool (`aplicada_via = via`, 'mcp' set only by
    body/mcp.py, 'hogar' set only by Hogar's own write-through -- BODY-HOGAR-ESCRIBE-1/2 -- never by
    Body's own /asistente/propuestas/{id}/aplicar route) -- BODY-MCP-APLICAR-1, ORCH-CARLOS-
    DELEGATES-TIER-1-1 ruling 5, widened by BODY-APERTURA-AUTOMATICA-1 ruling 1: Hoy's own 24h-wide
    aviso line after an outside apply, so nothing lands silently. `via` defaults to 'mcp' so every
    caller and test that predates this parameter is unchanged. Deliberately NOT "any <via>-origin
    proposal now in state aplicada" -- the person tapping Aplicar themselves, in Body, on a
    proposal their assistant or Hogar merely proposed, is not an outside apply and must never raise
    this line (a case tests/test_mcp_visible.py's own HoyLineaTest and tests/test_hogar_aplica_
    aviso.py both exercise). `ahora` is the caller's own clock (real time in production, an
    injectable fake in tests, so a test can cross the 24h edge without sleeping). (0, None) when
    there is none, or once every such apply has aged past the window."""
    corte = (ahora - timedelta(hours=horas)).isoformat(timespec="seconds")
    row = conn.execute(
        "SELECT COUNT(*) AS n, MAX(conversacion_id) AS id FROM propuesta_agente "
        "WHERE person_id = ? AND estado = 'aplicada' AND aplicada_via = ? AND resuelta_en >= ?",
        (person_id, via, corte),
    ).fetchone()
    return row["n"], row["id"]


def verificar_propiedad(conn: sqlite3.Connection, conversacion_id: int, person_id: int) -> None:
    row = conn.execute(
        "SELECT person_id FROM conversacion_agente WHERE id = ?", (conversacion_id,)
    ).fetchone()
    if row is None or row["person_id"] != person_id:
        raise ConversacionAjena()


def agregar_mensaje(conn: sqlite3.Connection, conversacion_id: int, person_id: int, rol: str,
                     bloques: list[dict]) -> None:
    with conn:
        conn.execute(
            "INSERT INTO mensaje_agente (conversacion_id, person_id, rol, contenido_json, creado_en) "
            "VALUES (?, ?, ?, ?, ?)",
            (conversacion_id, person_id, rol, json.dumps(bloques, ensure_ascii=False), _ahora()),
        )


def historial(conn: sqlite3.Connection, conversacion_id: int, person_id: int) -> list[dict]:
    """BODY-AGENTE-ADJUNTOS-1: each entry also carries its own stored `id` -- never read by the
    provider adapters (they only ever look at `rol`/`bloques`), but `turnos_visibles` below needs
    it to build the attached image's own `/asistente/adjunto/{mensaje_id}/{n}` URL."""
    rows = conn.execute(
        "SELECT id, rol, contenido_json FROM mensaje_agente WHERE conversacion_id = ? AND person_id = ? "
        "ORDER BY id",
        (conversacion_id, person_id),
    ).fetchall()
    return [{"id": r["id"], "rol": r["rol"], "bloques": json.loads(r["contenido_json"])} for r in rows]


def turnos_visibles(conn: sqlite3.Connection, conversacion_id: int, person_id: int) -> list[dict]:
    """The visible turns of a conversation, for the panel to redraw after a page change: the
    person's own questions and the assistant's answers, each `{"rol": "persona"|"asistente",
    "texto": str, "pasos": int}`. Tool calls and tool results (stored as "usuario" blocks with no
    "texto") never appear -- they are rebuilt from `pasos`, a count, not raw tool output.
    Raises `ConversacionAjena` for another person's id or an id that does not exist.
    """
    verificar_propiedad(conn, conversacion_id, person_id)
    turnos: list[dict] = []
    actual: dict | None = None
    for mensaje in historial(conn, conversacion_id, person_id):
        bloques = mensaje["bloques"]
        if mensaje["rol"] == "usuario":
            textos = [b["texto"] for b in bloques if b.get("tipo") == "texto"]
            if textos:
                turno = {"rol": "persona", "texto": "".join(textos), "pasos": 0}
                # BODY-AGENTE-ADJUNTOS-1: an attached image's own count and the message's own id,
                # for the panel to build "/asistente/adjunto/{mensaje_id}/{n}" thumbnails -- left
                # out entirely for a text-only turn, so every existing reader's shape is unchanged.
                n_imagenes = sum(1 for b in bloques if b.get("tipo") == "imagen")
                if n_imagenes:
                    turno["imagenes"] = n_imagenes
                    turno["mensaje_id"] = mensaje["id"]
                turnos.append(turno)
                actual = None
            continue
        textos = [b["texto"] for b in bloques if b.get("tipo") == "texto" and b.get("texto")]
        pasos_n = sum(1 for b in bloques if b.get("tipo") == "llamada_herramienta")
        if actual is None:
            actual = {"rol": "asistente", "texto": "", "pasos": 0}
            turnos.append(actual)
        if textos:
            actual["texto"] += "".join(textos)
        actual["pasos"] += pasos_n
    return turnos


# ---- BODY-ASISTENTE-ASPECTO-LOTES-1 ruling 12 (HOGAR-ASISTENTE-HISTORIAL-1): «Historial», Lotes'
# own GET/GET/DELETE /agente/conversaciones shape, ported through Hogar's conversacion.py. --------

LIMITE_HISTORIAL = 50  # Lotes' own figure: the newest 50
LARGO_TITULO = 80  # Lotes' LARGO_CONVERSACION_TITULO


def recortar_titulo(texto: str) -> str:
    """Lotes' `_recortar_titulo`: the first question, cut at 80 characters on the last space at or
    before the limit; one word longer than that is cut hard."""
    texto = " ".join(texto.split())
    if len(texto) <= LARGO_TITULO:
        return texto
    corte = texto.rfind(" ", 0, LARGO_TITULO + 1)
    return texto[:LARGO_TITULO] if corte <= 0 else texto[:corte]


def _titulo(guardado: str | None, primera_json: str | None) -> str | None:
    """The stored `titulo` when there is one (Body's chat never writes it today), else the first
    question cut short, computed on read and never stored; None when neither exists."""
    if guardado:
        return guardado
    if not primera_json:
        return None
    try:
        textos = [b["texto"] for b in json.loads(primera_json) if b.get("tipo") == "texto" and b.get("texto")]
    except (ValueError, TypeError, AttributeError, KeyError):
        return None
    return recortar_titulo("".join(textos)) or None


def listar(conn: sqlite3.Connection, person_id: int, limite: int = LIMITE_HISTORIAL) -> list[dict]:
    """This person's own conversations, newest activity first (ties: newest id), the newest
    `limite`. Each `{"id", "titulo", "creada_en", "actualizada_en"}`. A conversation with no stored
    message (a question that failed before any answer) is not listed: there is nothing to reopen."""
    rows = conn.execute(
        "SELECT c.id, c.titulo, c.creada_en, MAX(m.creado_en) AS actualizada_en, "
        "  (SELECT p.contenido_json FROM mensaje_agente p WHERE p.conversacion_id = c.id AND p.person_id = c.person_id "
        "   AND p.rol = 'usuario' ORDER BY p.id LIMIT 1) AS primera "
        "FROM conversacion_agente c JOIN mensaje_agente m ON m.conversacion_id = c.id AND m.person_id = c.person_id "
        "WHERE c.person_id = ? GROUP BY c.id ORDER BY actualizada_en DESC, c.id DESC LIMIT ?",
        (person_id, limite),
    ).fetchall()
    return [{"id": r["id"], "titulo": _titulo(r["titulo"], r["primera"]), "creada_en": r["creada_en"],
             "actualizada_en": r["actualizada_en"]} for r in rows]


def resumen(conn: sqlite3.Connection, conversacion_id: int, person_id: int) -> dict:
    """One conversation's own `{"id", "titulo", "creada_en", "actualizada_en"}` (`actualizada_en`
    falls back to `creada_en` when nothing is stored yet). Raises `ConversacionAjena` for another
    person's id or an unknown one."""
    verificar_propiedad(conn, conversacion_id, person_id)
    r = conn.execute(
        "SELECT c.id, c.titulo, c.creada_en, "
        "  (SELECT MAX(m.creado_en) FROM mensaje_agente m WHERE m.conversacion_id = c.id AND m.person_id = c.person_id) "
        "  AS ultima, "
        "  (SELECT p.contenido_json FROM mensaje_agente p WHERE p.conversacion_id = c.id AND p.person_id = c.person_id "
        "   AND p.rol = 'usuario' ORDER BY p.id LIMIT 1) AS primera "
        "FROM conversacion_agente c WHERE c.id = ? AND c.person_id = ?",
        (conversacion_id, person_id),
    ).fetchone()
    return {"id": r["id"], "titulo": _titulo(r["titulo"], r["primera"]), "creada_en": r["creada_en"],
            "actualizada_en": r["ultima"] or r["creada_en"]}


def eliminar(conn: sqlite3.Connection, conversacion_id: int, person_id: int) -> bool:
    """A HARD delete (Lotes' own `ConversacionStore.eliminar`): the conversation, every stored
    message and every proposal card of it, in one transaction. Usage rows (`uso_agente`) carry no
    conversation and stay, so a deleted conversation never gives questions back to the month or the
    day. False for another person's id or an unknown one (the route answers both with the same
    404)."""
    try:
        verificar_propiedad(conn, conversacion_id, person_id)
    except ConversacionAjena:
        return False
    with conn:
        conn.execute("DELETE FROM mensaje_agente WHERE conversacion_id = ? AND person_id = ?",
                     (conversacion_id, person_id))
        conn.execute("DELETE FROM propuesta_agente WHERE conversacion_id = ? AND person_id = ?",
                     (conversacion_id, person_id))
        conn.execute("DELETE FROM conversacion_agente WHERE id = ? AND person_id = ?",
                     (conversacion_id, person_id))
    return True
