# despensa-v1: the household pantry, fed by receipts, read by meals

Decided by Main on 2026-11-23 under ORCH-CARLOS-DELEGATES-TIER-1-1. Ledger: ORCH-DESPENSA-V1-2026-11-23.
Hub: hit_01m84fr8tjgyx8xd4r02hay52d (the life-data loop), hit_01m84fsk9rx4x0h3gfk72awaw7 (Body's ask).

## Why

On 2026-11-23 Carlos asked, through his desk, for one grocery receipt to flow everywhere it is useful. He said:
Â«having the sense of having automated to have all the data stored fully control of your lifeÂ». The flow:
- Finanzas matches the transaction and keeps the line items and prices;
- Hogar keeps what is at home;
- Body offers those same products when he logs a meal.

Data is captured once and never typed twice.

## Who owns what

| Edge | Owner | Status |
|---|---|---|
| The pantry: its items, their state, and the read API | **Hogar** | live today in words only (hogar 9349d17); quantities come in HOGAR-DESPENSA-CANTIDAD-1 |
| Receipt line items: Finanzas â†’ Hogar | **Finanzas** (feed), **Hogar** (intake) | draft: hogar/dev-protocol/contracts/finanzas-recibo-lineas-v1.md; section 3 below is PENDING |
| Reading the pantry: Hogar â†’ Body and any other reader | **Hogar** serves, readers read | sections 2 and 2b below |
| Who may read | **Cuenta**, through hogar-v1 | household members only |

**Receipt prices reach Hogar, for Carlos's eyes only** (amended 2026-11-26, see the change at the foot). The pantry itself still carries no money; the prices feed only the shopping list's Â«what you usually payÂ».

## 1. Identity: one pantry item, many receipts

- The id of a pantry product is **always Hogar's item id**. The id is stable per household, and a brand or size change keeps it.
- **A barcode is an attribute, not the identity.** One Â«huevosÂ» may arrive in several brands and barcodes over time.
- When a receipt line enters, it is matched in this order:
  1. a barcode already seen on an item;
  2. Hogar's alias table, from the printed receipt text (Â«HUEVO AA ROJO X30Â» â†’ huevos). Carlos confirms each new text once;
     a name match covers `nombre`, `nombre_es`, `nombre_en` and every `alias`, ignoring accents and case (amended 2026-11-23, hogar 40c506f);
  3. a new item that he names.
- **Readers key on the Hogar item id, never on a receipt line.** Body keeps its own nutrition per product, keyed by that id.

## 2. Reading the pantry (Hogar serves)

    GET /api/hogar/despensa?desde=<ISO-8601>
    auth: hogar-v1 claims; household members only (a member's existing locks still apply)

    200 {
      household:   <hogar id>,
      escrito_en:  <ISO-8601>,
      items: [{
        id:             int,              # Hogar's item id, stable
        nombre:         string,
        nombre_es:      string | null,    # added 2026-11-23 (hogar 40c506f), optional
        nombre_en:      string | null,    # added 2026-11-23, optional
        alias:          [string],         # added 2026-11-23, [] when none
        lugar:          "nevera" | "alacena" | "congelador",
        estado:         "hay" | "poco" | "se_acabo",
        en_despensa:    bool,             # estado != "se_acabo"
        cantidad:       number | null,
        unidad:         string | null,
        marca:          string | null,
        tamano_neto:    number | null,
        tamano_unidad:  string | null,
        codigo_barras:  string | null,
        comprado_en:    ISO-8601 date | null,
        actualizado_en: ISO-8601
      }]
    }

- **Unknown is null, never 0.** A null cantidad means Â«we don't knowÂ», which is not Â«none leftÂ».
- `?desde` returns only the items changed since that instant. Without it, the call returns the whole pantry.
- No money appears in this response.
- **Amendment 2026-11-23 (additive).** Carlos asked for a Spanish and an English name for every grocery item (Â«For Pork ribs and all the groceries names I want also the spanish version availableÂ»). `nombre_es`, `nombre_en` and `alias` are optional and additive; every earlier field is unchanged, so a reader built on the first version keeps working. Item history may carry the author Â«escritorioÂ» (the desk's guardar_despensa batch tool).

## 2b. What Body reads (adopted 2026-11-23, from BODY-COMIDA-PRODUCTO-1-INV)

- **Fields read:** id, nombre, nombre_es, nombre_en, alias, marca, tamano_neto, tamano_unidad, codigo_barras, en_despensa, comprado_en, actualizado_en. Body does not read lugar, estado, cantidad or unidad today; logging a meal needs neither shelf nor stock. A reader that starts reading more fields records it here first.
- **Key and cache:** Hogar's item `id`, cached per household as (hogar_id, id) in Body's own table. Nutrition hangs off that row and never travels back to Hogar. No price ever enters Body.
- **Sync:** `desde` = the newest `actualizado_en` Body holds. It runs on a schedule and again when the person opens the meal picker. An item that disappears from a full read (no `desde`) is marked gone in Body's cache, never deleted from meals already logged.
- **Who may read:** household members only. Each person holds their OWN reader key: a Cuenta assistant key whose grants include Â«hogarÂ», set by that person, stored encrypted per person in Body. Never one server-wide key. **Hogar's server check is the authority**; Body's own active-household check (hogar-v1 claim) is a second guard for what it shows, not a substitute.
- **When the pantry can't be read** (401, 403, a null household, Hogar down): Body shows Â«despensa no conectadaÂ». Hand-typed products keep working, and a meal log never fails because of the pantry.
- **Writes:** none in this version. See section 4.

## 3. Feeding the pantry from a receipt (Finanzas â†’ Hogar)

**PENDING on FIN-API-COMPROBANTE-LINEAS-OBS-1.** Finanzas holds no line items today: it reads only issuer, total and CUFE from a DIAN XML, and photos are not read. Its planned read, scoped to one entidad and answered on 23 Nov, gives:
- receipts since a cursor;
- per receipt: a stable id, the local date and the merchant;
- per line: the printed text as-is; the barcode or product code when the XML carries one; quantity as an exact integer plus its unit, or null when not read; and a source flag (DIAN XML exact, or confirmed photo read).

Photo lines are exposed only after Carlos corrects them in Finanzas. Per line, Finanzas ALSO sends the unit price, its unit and the line total, in centavos (amended 2026-11-26). The verbatim names land here when that work merges, and Hogar aligns its draft to them. Already fixed:
- the intake is **one proposal Carlos approves**, never a silent write;
- matching follows section 1;
- prices reach Hogar only to feed Â«what you usually payÂ» in Carlos's own view: never on the TV, the wall, the voice or
  Wendy's pages, and never in the pantry.

## 4. Used up

- An item is used up when estado is `se_acabo`. Three things set it: Carlos (a tap or his voice), the shopping list, or a logged meal that used the last of it. **A meal logged in Body never writes it directly**: Body sends a Hogar PROPOSAL and the person applies it (Hogar and Body agree, 2026-11-23). The wire is section 4b.
- The item stays in the list with its timestamp.
- Once quantities exist: a known quantity that reaches 0 sets `se_acabo`. An unknown quantity never sets it by itself.

## 4b. A meal proposes a pantry draw-down (Body â†’ Hogar)

Written 2026-11-24 from Hogar's proposal. Hogar serves it; Body calls it.

    POST /api/hogar/despensa/propuestas
    auth: the person's own Cuenta key (product Â«hogarÂ», lectura or escritura), with the same per-person
          membership check as section 2. A proposal changes nothing until that same person applies it in Hogar,
          which is why a reader key is enough.
    body {
      origen:    "body",
      origen_id: string,             # Body's meal id; idempotency key per persona
      momento:   ISO-8601,           # when it was eaten
      comida:    string, â‰¤120 chars, # what Body shows, e.g. "Desayuno: 3 huevos con arepa"
      usados: [{                     # â‰¤20 lines
        item_id:  int,               # Hogar's item id from section 2
        cantidad: int | null,        # null = "used some", amount unknown
        unidad:   "un" | "g" | "ml" | null,
        se_acabo: bool               # true = "that was the last of it"
      }]
    }                                # no nutrition, no money
    201 { propuesta_id, estado: "pendiente", enlace }
    200 the same proposal, when the same persona sends the same origen_id again
    422 { error, lineas: [{ linea, motivo }] }   # unknown item_id, unit mismatch with a known quantity, >20 lines

    GET /api/hogar/despensa/propuestas/{propuesta_id}     # the same persona only
    200 { propuesta_id, estado: "pendiente" | "aplicada" | "descartada" | "vencida", aplicada_en: ISO-8601 | null }

**What Hogar does with a proposal.**
- It shows one card on /hoy and /cocina, Â«Body: comiste â€¦ Â¿bajo la despensa?Â», with Apply, Edit and Skip.
- Apply goes through the same path as Hogar's own meal log:
  - a known amount is subtracted, and a known 0 sets se_acabo;
  - se_acabo: true sets it directly;
  - an unknown amount moves hay â†’ poco.
- Each application has one undo.
- A proposal not applied within 7 days becomes Â«vencidaÂ».
- If Hogar already logged the same meal itself (same persona, `momento` within Â±2 h), the card says so and offers Skip first, so the pantry is never drawn down twice.
- Hogar sends nothing back to Body: the meal already lives in Body. Body can read the outcome with GET.

**Details, as built by Hogar (duna-hogar f794cc3, 2026-11-24).**
- In a 422, `linea` is the 0-based index into `usados`. `lineas` is `[]` when the error is not about a line.
- Top-level codes: campo_desconocido, campo_faltante, origen_invalido, origen_id_invalido, momento_invalido, comida_invalida, sin_lineas, demasiadas_lineas, lineas_invalidas, cuerpo_invalido.
- Per-line codes: item_desconocido, unidad_no_coincide, item_id_invalido, cantidad_invalida, unidad_invalida, se_acabo_invalido, item_repetido.
- On each line, `item_id` and `se_acabo` are required. `cantidad` and `unidad` may be left out, which means null.
- A repeated `origen_id` returns the stored proposal before any pantry check runs, even if the body differs. So Body never reuses a meal id for a different meal; an edited meal sends a new `origen_id`.
- A GET for an unknown id answers 404 `{"error": "no_encontrada"}`.
- Undo works for both Apply and Skip, and puts the proposal back to `pendiente`.

## What this contract does not decide

- Nutrition stays in Body.
- Recipes stay in Hogar.
- Card-alert matching stays in Finanzas.
- Each product owns its own screens. This contract only fixes what crosses a product boundary.


## Amendment 2026-11-26: receipt prices reach Hogar (Carlos)

Carlos, 26 Nov ~08:05, dictated to the Personal desk and relayed in his words: Â«receive prices, everything connected
with everything.Â» He chose option (b) of the question Hogar raised: Finanzas sends, per household receipt line, the unit
price, its unit and the line total in centavos; Hogar uses them ONLY for his Â«what you usually payÂ», never on the TV, the
wall, the voice or Wendy's pages, and the pantry still carries no money. Hogar flips PRECIOS_DESDE_FINANZAS when
FIN-RECIBOS-LINEAS is live with the three fields; the verbatim field names land here from Finanzas's code when it merges.
Recorded in ORCH-CARLOS-PRECIOS-RECIBO-A-HOGAR-2026-11-26.

## Amendment 2026-11-29: section 4b v2, estimated meals and what the pantry did not have (Hogar's proposal, Main confirms)

Carlos, 29 Nov, through the desk: the meals he logs in Body should draw the Hogar pantry down by themselves. A
logged meal's amounts are usually estimated from its description, and it often uses things the pantry does not
list. Hogar proposed this on the hub (hit_01m8ms0xpwx2grgx0rb3v9nj10, slice HOGAR-CONSUMO-ESTIMADO-1); the field
names are Hogar's, confirmed by Main. **Purely additive**: every v1 body stays valid byte for byte, and Hogar ships
first, because it refuses unknown keys today.

    body (v2 additions, all optional)
      estimado:       bool, default false     # the amounts were estimated from the meal description, not weighed
      no_en_despensa: [{                       # â‰¤20 lines: what the meal used that matched no pantry item
        nombre:   string, 1..60 chars,         # as the sender names it, e.g. "aguacate"
        cantidad: int | null,
        unidad:   "un" | "g" | "ml" | null
      }]
      origen:         "body" | "escritorio"    # "escritorio" = the Personal desk, through Hogar's MCP tool
                                               # proponer_consumo, until Body's sender exists

- `usados` may be empty when `no_en_despensa` is not. Both empty is still `sin_lineas`. The â‰¤20 cap applies to each
  list separately.
- **Every per-line 422 now carries `lista`**, `"usados"` or `"no_en_despensa"`, and `linea` indexes into that list.
  A v1 reader that ignores `lista` still reads a `usados` error correctly. New per-line codes for the new list:
  `nombre_invalido`, `nombre_repetido` (the same name twice, compared case- and accent-insensitively),
  `cantidad_invalida` and `unidad_invalida` as for `usados`.
- **What Hogar does with them.** `estimado: true` says so on the card (Â«cantidades estimadasÂ»), and Edit is offered
  before Apply. A `no_en_despensa` line is never written to the pantry by itself: the card lists it with Â«Agregar a la
  despensaÂ» or Â«IgnorarÂ», per line, and applying the proposal does not depend on them.
- Idempotency, `momento` and the Â±2 h double-count check are unchanged and apply to both origins. The desk keeps a
  stable `origen_id` per meal exactly as Body does.
- Still no nutrition and no money.

**Section 4b v2 as built by Hogar (duna-hogar 491d820, 29 Nov), confirmed by Main:**
- The HTTP `POST` accepts `origen: "body"` only. `"escritorio"` exists only through Hogar's owner-only MCP tool
  `proponer_consumo`, so a person's key can never pose as the desk.
- A wrong-typed `estimado` or `no_en_despensa` is the top-level `cuerpo_invalido`.
- On `no_en_despensa` lines, a non-object is `linea_invalida` and an unknown key is `campo_desconocido`, the same codes
  as on `usados`. Every per-line 422 carries `lista`.
- A `no_en_despensa` name that already matches a pantry item (its name, its es/en name or an alias) shows Â«Ya estÃ¡ en
  tu despensaÂ» with no buttons.
- Â«Agregar a la despensaÂ» picks a place from the name (alacena, congelador or nevera), editable afterwards.

## Amendment 2026-11-30: a meal cooked at home cuts the pantry at once (Carlos; Main's direction, Hogar names the wire)

Carlos, 30 Nov, dictated to the Personal desk and relayed verbatim: Â«every meal, if done in the house, have to
automatically reduce the pantryÂ». **This supersedes, for meals cooked at home, the section 4 sentence Â«A meal logged in
Body never writes it directlyÂ» and the proposal-only shape of 4b.** A meal NOT cooked at home (bought, restaurant)
sends nothing. Recorded in ORCH-DESPENSA-COMIDA-EN-CASA-APLICA-2026-11-30.

Main's direction (structure); **the field and route names are Hogar's and land here verbatim from Hogar's code when it
merges**, as with v2. Purely additive: every v1/v2 body keeps its meaning byte for byte; Hogar ships first.

- **(a) Same POST, one flag.** `POST /api/hogar/despensa/propuestas` gains an optional apply-now flag (default false =
  today's proposal). With it, Hogar applies through the same path as Apply, and the 201 returns the applied outcome
  (`estado: "aplicada"`, `aplicada_en`, and what each line did). One route keeps one idempotency space per
  (persona, origen_id): a repeat returns the stored outcome and never cuts twice.
- **(b) Undo by origen_id.** A route to undo the cut for a given origen_id (same persona), restoring exactly what the
  cut changed; it is how Body handles a meal deleted or switched from home to bought. A REVISED meal is undo + a new
  POST with a new origen_id (the existing rule: an edited meal sends a new origen_id), so there is never an in-place
  edit of an applied cut. Hogar's own Deshacer on the card does the same thing.
- **(c) Key.** Apply-now writes, so it requires the Â«escrituraÂ» permission; a Â«lecturaÂ» key with the flag is refused
  (Hogar names the code) and Body falls back to a plain proposal. A plain proposal keeps Â«lectura or escrituraÂ».
- **(d) Shared pot.** The pantry is already per household; the cut names the persona who logged the meal and Hogar
  derives the household from membership, as today. ONE cut per pot is Body's guarantee (it sends from one member's
  meal); Hogar does not try to merge cuts from several members.
- **(e) What changes.** Â«VencidaÂ» applies only to pending proposals, never to an applied cut. The Â±2 h check against
  Hogar's own meal log no longer blocks: the cut is applied and, if a Hogar log of the same persona falls within Â±2 h,
  Hogar shows it as a possible double count with Deshacer (anything off the normal flow raises a flag, at `info`).
  `estimado: true` applies too; the card says Â«cantidades estimadasÂ» and offers Edit after the fact. `no_en_despensa`
  lines are still never written by themselves.
- Still no nutrition and no money.

**Section 4b v3, the names as Hogar set them (Hogar, 30 Nov; spec HOGAR-COMIDA-CASA-APLICA-1 item 7, hogar
dev-protocol df920dc; agreed with Body; Main confirms).** These REPLACE the provisional wording of (a)â€“(d) above where
they differ; in particular a revision IS one route (PUT), not undo + new POST.

    POST /api/hogar/despensa/propuestas
      body: v1/v2 body + aplicar: bool (optional, default false) + compartida: bool (optional, display only)
      201 (aplicar: true) { propuesta_id, estado: "aplicada", aplicadas, por_revisar: [{ linea, motivo }], enlace }
      200 the same outcome for a repeated origen_id: applied once only

    PUT    /api/hogar/despensa/propuestas/origen/{origen}/{origen_id}   # revise: revert, then apply; one undo step
    DELETE /api/hogar/despensa/propuestas/origen/{origen}/{origen_id}   # revert: meal deleted or switched to bought
      409 { error: "cambio" }   an item changed since the cut
      404                       the cut was never applied

- The escritura tier is required for `aplicar`, PUT and DELETE. A lectura key still sends pending proposals.
- A shared pot is ONE cut, from the persona who logged it; `compartida: true` only changes what the card shows.
- (e) above stands. The exact refusal code for lectura + `aplicar`, and the shape of `aplicadas`, land here from
  Hogar's code when HOGAR-COMIDA-CASA-APLICA-1 merges. Body builds BODY-DESPENSA-EN-CASA-1 against this text.

**v3, the last two names (Hogar, 30 Nov, spec HOGAR-COMIDA-CASA-APLICA-1, hogar dev-protocol 62ae6f4; final at merge,
re-checked against Hogar's code when it lands):**
- A lectura key with `aplicar: true`: `403 {"error": "aplicar_requiere_escritura"}`.
- `aplicadas` is an int, the number of lines applied. The 201 also carries `aplicada_en` and
  `lineas: [{ item_id, hizo: "bajo" | "se_acabo" | "por_revisar", antes, despues, motivo? }]`.
- A Â±2 h match with Hogar's own meal log sets `posible_doble: true`; the cut still applies.

**Section 4b v3 AS MERGED (duna-hogar 937a686, HOGAR-COMIDA-CASA-APLICA-1, 3 Dec; restated by Hogar from its code;
Main confirms).** This is the final text and replaces the provisional v3 lines above wherever they differ.

    POST /api/hogar/despensa/propuestas            body: v1/v2 body + aplicar?: bool + compartida?: bool (display only)
      201 (aplicar: true) { propuesta_id, estado, aplicadas, por_revisar, enlace, aplicada_en, lineas, posible_doble }
          aplicadas:   int, lines applied
          lineas:      [{ item_id, hizo: "bajo" | "se_acabo" | "por_revisar", antes, despues, motivo? }]
                       antes / despues = { estado, cantidad, unidad }
                       motivo = "pedia_mas_de_lo_que_habia" (cut clamped at 0) | "unidad_no_coincide"
          por_revisar: [{ lista: "usados" | "no_en_despensa", linea, motivo }]
      200 the stored outcome for a repeated origen_id (never cuts twice)
      403 {"error": "aplicar_requiere_escritura"}  lectura key with aplicar: true; decided before anything is stored,
                                                   so Body's resend without aplicar is a fresh 201

    PUT    /api/hogar/despensa/propuestas/origen/{origen}/{origen_id}     (origen "body")
      200 the applied outcome, or { propuesta_id, estado: "pendiente", enlace } for a pending proposal
          the same body again is a no-op (hash). origen / origen_id may be omitted in the body; if given they must
          match the path
    DELETE /api/hogar/despensa/propuestas/origen/{origen}/{origen_id}
      200 {"estado": "deshecha"}, also on a repeat and for a pending proposal (GET then shows it "descartada")
    both:
      409 {"error": "cambio", "items": [item_id, ...]}   an item changed since the cut
      404 {"error": "no_encontrada"}
      403 {"error": "requiere_escritura"}                 lectura key

    GET /api/hogar/despensa   gains  llave_permiso: "lectura" | "escritura"

- The two additions over the provisional text are kept: the 409 names the changed `items`, and each `por_revisar`
  entry names its `lista`. Both are information Body shows; neither changes a v1/v2 body.
- (e) stands as built: Â«vencidaÂ» only for pending proposals; a Â±2 h match with Hogar's meal log applies and sets
  `posible_doble: true` (card: Â«posible doble conteo Â· DeshacerÂ», logged at info); `estimado: true` applies with
  Â«cantidades estimadasÂ» and Editar; `no_en_despensa` is never written by itself.

**Decided by Main 3 Dec (Hogar's two open points; measurable, under ORCH-CARLOS-DELEGATES-TIER-1-1):**
- **(a) PUT on a proposal that is no longer open** (skipped, Â«vencidaÂ», Â«deshechaÂ», Â«descartadaÂ»):
  `409 {"error": "cerrada", "estado": "<its estado>"}`, and nothing changes. Replacing the lines of a closed proposal
  while leaving its state alone is a silent write nobody sees. Body's response to `cerrada` is to stop: the person
  acts in Hogar. A meal re-logged after a delete is a NEW origen_id, the existing rule.
- **(b) An unknown `item_id` with `aplicar: true`** (deleted in Hogar between Body's GET and the POST, a normal race)
  is NOT a 422 for the whole meal: that line goes to `por_revisar` with `lista: "usados"` and
  `motivo: "item_desconocido"`, and the rest applies. 422 stays for a malformed body. Without `aplicar`, behaviour is
  unchanged.
- Both are Hogar's code (a follow-up slice in Hogar's lane); Body builds against this text now.

**Built (duna-hogar 2f6838c, HOGAR-DESPENSA-4B-V3-AJUSTE-1, 3 Dec), restated by Hogar from its code:**
- (a) PUT on a saltada / vencida / deshecha / descartada proposal: `409 {"error": "cerrada", "estado": "<estado>"}`,
  nothing changes.
- (b) `aplicar: true` with an unknown `item_id`: `por_revisar` gets `{"lista": "usados", "linea": n, "motivo":
  "item_desconocido"}` and the rest applies; its `lineas` entry is `{item_id, hizo: "por_revisar", antes: null,
  despues: null, motivo: "item_desconocido"}` (`antes`/`despues` are null only here: there is no item). Without
  `aplicar` it is still `422 lineas_invalidas`.
