# Admin plane contract, v1 — what duna-admin-ui expects from every Duna product's admin API

Owner: dev-protocol (the orchestrator that owns duna-admin-ui). Proposed 2026-09-14 to the duna-lotes and
duna-finanzas orchestrators; duna-orders' `/admin/*` already conforms. Ledger: ORCH-ADMIN-CONSOLE-BUILDS-LOTES-AND-FINANZAS-1.

## Transport and auth

- A separate admin router in each product's backend, never a widened client surface.
- A static bearer token per product (`Authorization: Bearer <token>`), held only in the console's server-side
  environment. The console calls every admin plane server-side (`import "server-only"`, no `NEXT_PUBLIC_*`,
  guarded by `token-isolation.test.ts`). No product adds `/admin/*` to its own UI's same-origin proxy.
- All products share one host; the console reaches each over loopback via its own base URL.
- **Who acted (`X-Duna-Admin-Id`) is ASSERTED BY THE CONSOLE, and the bearer token is the trust boundary.**
  Every admin-plane write carries the acting admin's id taken from the console's own authenticated admin
  session (duna-orders `admins`, live login) -- measured 2026-09-22: 34 `requireAdminSession()` call sites, 33
  `session.adminId` uses, and no write that passes an id from anywhere else. A product records that id verbatim
  and does not re-verify it: it cannot, and any holder of the bearer token already holds full admin power, so a
  signature keyed on that same token would add nothing. **The consequences are two rules:** the token lives only
  in the console's server-side environment (above), and a product must never accept `X-Duna-Admin-Id` on a route
  that is NOT behind the bearer. If Duna ever runs a second console or per-person admin tokens, this line is
  where a signed actor assertion would begin (raised by Lotes' security census, LOTES-ADMIN-ACTOR-VERIFICADO-1,
  decided here as a documented trust model, not a build).

## Status and body per outcome

| Status | Meaning | Body |
|---|---|---|
| 2xx | success | the route's documented DTO |
| 401 | the token the console holds does not match the product's | `{"detail": "<sentence or code>"}` |
| 503 | the product has no admin token configured (a deployment fix, distinct from 401) | `{"detail": "<sentence or code>"}` |
| 404 | unknown tenant / entity / resource | `{"detail": "<sentence or code>"}` |
| 422 | body shape or field validation | `{"detail": [{"loc": [...], "msg": str, "type": str}]}` (FastAPI standard) |
| 409 | a business rule or state refusal (duplicate, incomplete activation, wrong state, out-of-order step) | the same list shape as 422, one entry per reason |

- `type` is a stable machine code; the console branches on status + `type` only and maps `type` to its own copy.
- `loc` names the field (`["body", "nit"]`) or, for completeness, the missing item (`["completeness", "skus"]`).
- `msg` and a string `detail` are OPAQUE to the console: a product may put a human sentence there (duna-orders)
  or the code itself (duna-lotes, which emits no copy in any language). The console never keys on them and
  never requires a sentence; its copy comes from status + `type`.
- `type` codes are each product's own vocabulary, in its own language, documented in that product's contract.

## PATCH: omitted and `null` are different statements

Added 2026-09-19, from `FIN-ADMIN-ZONA-WIRE-1` and the hazard beside it (`FIN-ADMIN-PATCH-NULL-1`).

- An omitted PATCH field means **leave it as it is**. `null` means **clear it**, and only where the
  product documents clearing as meaningful (Finanzas: `nit`). Everywhere else the product refuses `null`
  with a 422 on that field's `loc`.
- **The console never sends `null` on a field the product has not documented as clearable** -- even when
  the openapi types the field `anyOf [T, null]`, which every optional PATCH field is, so a generated client
  type will permit it. A permissive type is not a permission.
- A field that is editable only in some states (Finanzas' `borrador`-only `moneda_base` and `zona_horaria`)
  is refused with 409 **whenever it is present** in the wrong state, even unchanged. So the console omits
  such a field entirely rather than resending its current value, and follows one shape per product for
  deciding when to include it.
- Found by reading, not yet fixed upstream: duna-finanzas' identity PATCH accepts an explicit `null` on
  `nombre`, `regimen`, `moneda_base` or `es_demo` and would write it into a NOT NULL column. **Measured
  2026-09-19: this console does not send one** (`saveEmpresaIdentity` sends `null` only on `nit`). The rule
  above is what keeps that true.

## Product-owned rules the console never re-implements

- Completeness and activation are computed and enforced by the product; the console renders the product's
  report and forwards the action.
- Creation accepts an optional Duna customer id and mints when absent. No product grows a column named after
  the registry.
- Cross-customer views expose only what the product's confidentiality rulings allow (Lotes and Finanzas:
  configuration and shape-only, no business figures).
- Telemetry: surface and action only; no magnitudes and no identifiers, in a value or a key.

## Acceptance

- duna-finanzas, 2026-09-14: accepted for its admin plane from day one. Its tenant surface keeps its own
  published 409 `{"detail", "motivo"}`, which the console never calls. Also adopted: the console never sets or
  displays a password; an admin triggers an invite or reset and the person sets their own.
- duna-lotes, 2026-09-14: accepted, with `msg` == `type` and string `detail` as a code (no copy emitted, guarded by
  its tests); the amendment is folded in above. Its contract: `C:\Duna\lotes\dev-protocol\contracts\lotes-admin-api-v0.md`.

## Change log

- **2026-09-19, duna-finanzas `FIN-ADMIN-ZONA-REQUIRED-1` (their `0ae02a6`):** `POST /admin/entidades` now REQUIRES
  `zona_horaria`; omitted -> 422 `type "missing"`, `loc ["body","zona_horaria"]`. PATCH unchanged (optional,
  borrador-only, never null); every identity response carries it; pre-existing rows read the column default.
  **Sequenced as agreed:** the console sent the field on every create first (`ADMIN-FINANZAS-ZONA-REQUIRED-1`,
  duna-admin-ui `fce4871`, which requires a choice and pre-fills nothing), THEN the product made it required.
  Measured after: duna-admin-ui's `finanzas-openapi-drift.test.ts` against the new snapshot, **70/70 green**.
  **The pattern this establishes for any product tightening a field the console sends: console always-sends first,
  product requires second, drift test run between them.**
