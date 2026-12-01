# Admin plane v1, amendment: AI usage in every product

Owner: dev-protocol (the console's orchestrator). Written 2026-10-13, under Carlos's ruling
ORCH-CARLOS-CONSOLA-PARIDAD-POR-PRODUCTO-1: one console that treats every product the same, with SHARED screens --
*"AI usage, but in real cost [...] Daily, historical, maybe some chart, maybe per product, per specific thing, per
WhatsApp bot"*, *"also optional selectable per user"*, and on currency: *"USD in the AI usage and an approximate in COP
based on TRM (modifyable) then we'll census real costs in finanzas money movements / invoices"*.

Measured the same day (`research/admin-paridad-productos-censo-2026-10-13.md`): Pedidos answers usage by MONTH with
cost, split assistant / bot; Lotes answers four windows of counts and its cost read is not merged; Finanzas answers
windows with a money figure per company but no metered usage read; Tienda records every call with its cost and exposes
nothing. Four shapes, no day, no history, no person. This amendment is the ONE read every product answers so the
console draws one screen.

## The product dimension

As in the telemetry amendment: a product does NOT add a `product` field. The console knows which plane it called and
stamps it.

## The read each product exposes

`GET /admin/usage/daily` on its admin plane (bearer as in admin-plane-v1), with query parameters:

| Param | Required | Meaning |
|---|---|---|
| `from`, `to` | yes | dates `YYYY-MM-DD`, inclusive, in America/Bogota. At most 92 days per request; 422 beyond |
| `tenant_id` | no | ONE client of the product. Omitted = every client (the cross-client view) |
| `group_by` | no | `user` adds the person dimension (below). Omitted = no person on any row |

Answer 200:

    { "from_date": "YYYY-MM-DD", "to_date": "YYYY-MM-DD", "timezone": "America/Bogota",
      "rows": [ { "day": "YYYY-MM-DD", "tenant_id": str, "surface": str, "provider": str, "model": str,
                  "user": { "id": str, "name": str | null } | null,
                  "requests": int, "input_tokens": int, "output_tokens": int, "cached_tokens": int | null,
                  "cost_usd_micro": int | null, "unpriced": bool } ],
      "surfaces": [ { "key": str, "label_es": str } ] }

* **One row per (day, tenant, surface, provider, model[, user]).** Days with no usage have NO row; the console draws
  the zero. Rows are ordered by `day` ascending, then `tenant_id`, `surface`, `provider`, `model`.
* **`day` is the Bogotá calendar day of the call**, computed in the product, never by the console from a UTC stamp.
  Bogotá for EVERY client, whatever the client's own zone, so days add up across clients and products; a product's
  other reads may use the client's zone and differ by a few calls at midnight -- expected.
* **`surface` is the THING that spent it**, from a closed list the product owns and returns in `surfaces` with a
  Spanish label a person reads. The shared keys, used wherever they apply so the console can add across products:
  `assistant` (a person's question to the product's assistant), `assistant_voice` (dictation for that assistant),
  `bot` (an automated agent talking to END customers, e.g. the WhatsApp ordering bot), `bot_media` (that bot reading a
  voice note or a receipt image), `console_agent` (the admin console's own agent; Pedidos' plane only, `tenant_id`
  = `"duna"`). A product may add its own key; it must then label it. **If a product cannot separate two surfaces from
  what it records today, it returns the merged one and says so in the label** -- it never invents a split.
* **`cost_usd_micro` is the product's own estimate in millionths of a US dollar**, from its own price table at the
  time it answers (or stored at call time, if it stores it). `null` with `unpriced: true` when the model has no
  price: an unknown cost is never 0. The console adds, charts and converts; a product never converts to COP.
* **`input_tokens` is the WHOLE input, cached part included; `cached_tokens` is the part of it that was served from
  cache** -- a subset, never an addition (a product that stores them the other way converts on the way out). It is
  `null` when the product does not record it, never a fabricated 0. The console never adds the two.
* **`user` only under `group_by=user`:** the product-LOCAL id of the person whose action caused the call (the owner or
  staff member who asked the assistant), and a display name if the product has one. `null` for a surface with no
  person (the bot). Never an end customer, never a `sub`, never an e-mail. A product that does not record who asked
  answers `group_by=user` with every `user` null -- it does not refuse.
* **`requests` counts completed requests to the product's AI entry point** (one question to the assistant, one
  dictation, one bot turn), NOT the provider round-trips inside it; the tokens of every round are summed into the row.
* **USAGE ROWS ARE DUNA'S COST RECORD AND OUTLIVE THE DATA THEY CAME FROM** (added 2026-10-13, after Lotes measured
  that a purge and a demo-to-real conversion delete every usage row of the tenant): the AI calls were made and paid
  for whatever happened to the business afterwards. A purge, a demo conversion, a deleted conversation or a deleted
  tenant removes content and keeps the usage rows (tenant id, day, surface, model, counts -- none of it is the
  client's data). A deleted tenant's rows stay readable on the cross-client view; the console shows the id with
  «cliente eliminado». A product that deletes them today stops doing so as part of answering this read; what was
  already deleted is gone and is not reconstructed.
* **No message text, no conversation id, no customer data, ever, on this read.**
* Refusals: an inverted or over-92-day range is **422**, an unknown tenant is **404**, each in the product's own
  admin-plane error envelope as its other routes answer. The console keys on the STATUS; a machine code
  (`invalid_range`, `unknown_tenant`) is welcome where the product's envelope has a field for one and is not required. **`tenant_id` naming a
  DELETED client that still has usage rows answers 200 with those rows** -- the id came from this same read, so the
  console must be able to open it; 404 is only for an id with no tenant AND no usage row. An empty range is 200 with
  `rows: []`.

## The exchange rate (the console's side, not a product's)

Cost is USD. The console shows **an approximate COP beside it**, from the TRM, modifiable by staff:

* One store of rates, on the console's home plane (Pedidos): `GET /admin/exchange-rates?from&to` and
  `PUT /admin/exchange-rates/{day}` `{ "usd_cop": number, "source": "manual" | "trm" }`, recording who set it.
* A day with no rate of its own uses the most recent earlier rate; the screen says which day's rate each figure used.
  A past day's COP never moves because today's rate did.
* Every COP figure on screen is labelled an estimate. The REAL cost is reconciled later in Duna Finanzas against the
  providers' invoices and money movements (not part of this amendment).

## What each product has to do

| Product | Today | To answer this read |
|---|---|---|
| Pedidos (`duna-orders`) | monthly usage-cost, assistant vs bot; rows carry a timestamp | the daily route over `owner_agent_usage`, `parse_log`, `bot_media_usage`, `admin_agent_usage`; `user` if the owner's id is on the row; the exchange-rate store |
| Lotes (`duna-lotes-api`) | four windows of counts; a MONTHLY cost read on main since 2026-10-04 (`GET /admin/agente/uso-costo`, priced from `LOTES_AGENTE_PRECIOS`) -- corrected 2026-10-13 by Lotes' own measurement; the console's census had read it as unmerged from a stale mirror comment | one migration (a recorded surface and the product-local user id, from now on), then the daily route. Old rows: `assistant` when they were a question, otherwise its own key `assistant_unsplit` («Asistente y dictado, sin separar»); `user` null; `user.name` always null (Lotes keeps no display name) |
| Finanzas (`duna-finanzas-api`) | windows with money per company; caps; `uso_agente` is one row per request with actor and a dictation flag (its own measurement, 2026-10-13) | the daily route, no migration; surfaces `assistant` and `assistant_voice`; `user` = the socio; one new column grant for the admin role (a deploy step) |
| Tienda (`duna-tienda`) | `AsistenteUso` per round with cost and `userId`; nothing on the plane | the daily route on `/api/plataforma/admin` |

The existing per-product usage reads stay until the console's shared screen replaces their use; nobody removes a route
another repository still calls.

## The console

`ADMIN-CONSUMO-IA-CENTRAL-1`: ONE screen, «Consumo de IA», for every product -- by day, with a range and a history;
filters for product, client, surface and (optionally) person; an interactive chart; totals in USD with the estimated
COP beside them; the rate used and where to change it. A product whose plane does not answer yet shows as «todavía no
informa su consumo», never as zero.
