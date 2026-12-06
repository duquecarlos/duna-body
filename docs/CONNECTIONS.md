# Connections to other Duna apps

DESIGN rule 17: where another app holds the answer, link to it instead of copying it. No money in Body, no health
figures in other apps. Links carry date ranges only.

## Body → Finanzas (agreed with the Finanzas orchestrator, 2026-11-06)
- URL (exists today): `https://finanzas.duna.solutions/movimientos?desde=YYYY-MM-DD&hasta=YYYY-MM-DD&direccion=ingreso`
  - `desde` and `hasta` are both inclusive. Later filters: `q` (free text, e.g. the payroll concept) and
    `categoria=<id>` (per space; never hardcode).
- The link opens in whichever space his session is in; no space ever goes in the URL. His **Personal** space is being
  built (FIN-PERSONAL-INTAKE-1). **Don't ship the link until it exists**, or it opens Duna's company books.
- **Link to the payslip date, not the night week.** Extra hours are paid in a later payslip. Use the Personal desk's
  shift-to-payroll mapping (C:\Personal\enel\turnos) to find the pay date that covers a week, then link to that pay
  date's range. Don't make Finanzas guess.
- No pay-period screen exists yet; Movimientos filtered by date is where the link lands for now.

## Finanzas → Body
- Local now: `http://127.0.0.1:8770/day/YYYY-MM-DD`. Planned: `/shifts?from=YYYY-MM-DD&to=YYYY-MM-DD` (both
  inclusive). Hosted later on a Duna subdomain behind Cuenta; the host is to be confirmed.

## Lugares, Cuenta
No orchestrator of their own; go through Main. Household: see ROADMAP "Plan — Hogar".

## Hogar → Body (despensa-v1, adopted 2026-11-30)
- Read only: `GET /api/hogar/despensa?desde=<ISO-8601>` on `BODY_HOGAR_URL` (default
  `https://hogar.duna.solutions`), through `body/despensa_adapter.py` -- the one module that talks to Hogar.
- Each person reads with their OWN Cuenta assistant key (grants include `hogar`), set in Ajustes and stored
  encrypted per person (`body/despensa_llave.py`) -- never one server-wide key. Hogar's own server check is the
  authority; Body's household-id compare is a second guard only.
- What leaves the PC: the key in a `Bearer` header and a `desde` timestamp in the query. No health figure, no money
  (despensa-v1 carries none).
- Feeds the meal product picker (`/comida/productos`) and `body/pull.py`'s own safe wrapper (at most once per person
  per hour, never for `--backfill`).

## Body → Hogar (despensa-v1 section 4b, BODY-DESPENSA-ENVIO-1, adopted 2026-11-30)
- Write, proposal only: `POST /api/hogar/despensa/propuestas` and `GET .../propuestas/{propuesta_id}`, through the
  SAME `body/despensa_adapter.py` -- still the one module that talks to Hogar, still each person's own key. Nothing
  in Hogar changes until the person applies the card there.
- A logged meal naming despensa products builds its own outbox row (`body/despensa_envio.py`, table
  `comida_despensa_envio`) in the SAME transaction as the meal; `body/pull.py`'s own drain sends what is due and
  reads back the outcome, at most once per person per hour, never for `--backfill`.
- What leaves the PC: the key in a `Bearer` header, the proposal body (item ids, whole-ish amounts or "amount
  unknown", a short description, a moment) and a proposal id on the read-back. No health figure, no money.
- A person's own toggle in Ajustes ("Proponer a Hogar lo que como") is the one switch for whether this happens at
  all; a separate page there lets them send a backlog of PAST meals by hand, never automatically.

## Hogar → Body (writes, HOGAR-COCINE-A-BODY-1, BODY-HOGAR-ESCRIBE-2, BODY-HOGAR-DESHACER-1)
- Hogar logs meals into Body through its own `hogar:escribir` device key (`body/rutas/dispositivos.py`), never the
  despensa key above -- a separate scope, a separate door.
- `GET /api/hogar/herramientas` -- discovery. `{"herramientas": [{"name", "description", "inputSchema"}, ...],
  "deshacer": true}`. `herramientas` lists the write tools this key may call by name (today `registrar_comida`,
  `anotar_sesion`); `deshacer` is a flag, not a third tool -- true once this Body offers `POST
  /api/hogar/deshacer`, so Hogar shows its own «Deshacer» only when the flag is there.
- `POST /api/hogar/registrar` -- `{"herramienta": "<name>", "argumentos": {...}, "ref": "<optional idempotency
  key>"}`. Runs the tool and auto-applies it under conversation origin "hogar". `ref` (1..128 chars) makes a retry
  safe: the same `ref` again answers `{"ok": true, "propuesta_id", "resultado", "estado": "ya_estaba"}` without
  writing again, even after the write has since been undone through `/api/hogar/deshacer` below. Every applied
  write with a `ref` is recorded in `escritura_externa` (person_id, origen "hogar", ref, herramienta,
  propuesta_id) -- the row Hogar's own undo looks up, and it is never deleted.
- `POST /api/hogar/deshacer` -- `{"ref": "<the ref the original /registrar call sent>"}`. Looks up that same
  `escritura_externa` row (person-scoped: another person's `ref`, or an unknown one, answers 404 the same way) and
  undoes it through the SAME `agente_propuestas.deshacer` Body's own assistant card uses -- one undo writer, never
  a second. Answers: `{"ok": true, "estado": "deshecha"}` (200, first time and every repeat alike -- nothing is
  touched twice); `{"ok": false, "motivo": "no_encontrada"}` (404, unknown or another person's `ref`); `{"ok":
  false, "motivo": "cambio"}` (409, the meal was edited in Body since -- the person decides there); `{"ok": false,
  "motivo": "sin_deshacer"}` (409, the tool's own kind has no undo). `ref` is validated exactly as `/registrar`'s
  own (1..128 chars, else 400).
- What leaves the PC: the key in a `Bearer` header and the `ref`/`herramienta`/`argumentos` bodies above. No
  health figure ever named in a URL; every answer here is a machine-readable state word, never a person-language
  sentence.
