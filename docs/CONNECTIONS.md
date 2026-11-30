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
