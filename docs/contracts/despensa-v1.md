> Main owns this contract; the source is `C:\Duna\body\dev-protocol\contracts\despensa-v1.md`. This is a read-only copy taken at a3e06223099fb4cb0dbb15e9833ca3b24f61b65d: re-copy it from the source, never edit it here.

# despensa-v1: the household pantry, fed by receipts, read by meals

Decided by Main on 2026-11-23 under ORCH-CARLOS-DELEGATES-TIER-1-1. Ledger: ORCH-DESPENSA-V1-2026-11-23.
Hub: hit_01m84fr8tjgyx8xd4r02hay52d (the life-data loop), hit_01m84fsk9rx4x0h3gfk72awaw7 (Body's ask).

## Why

On 2026-11-23 Carlos asked, through his desk, for one grocery receipt to flow everywhere it is useful. He said:
«having the sense of having automated to have all the data stored fully control of your life». The flow:
- Finanzas matches the transaction and keeps the line items and prices;
- Hogar keeps what is at home;
- Body offers those same products when he logs a meal.

Data is captured once and never typed twice.

## Who owns what

| Edge | Owner | Status |
|---|---|---|
| The pantry: its items, their state, and the read API | **Hogar** | live today in words only (hogar 9349d17); quantities come in HOGAR-DESPENSA-CANTIDAD-1 |
| Receipt line items: Finanzas → Hogar | **Finanzas** (feed), **Hogar** (intake) | draft: hogar/dev-protocol/contracts/finanzas-recibo-lineas-v1.md; section 3 below is PENDING |
| Reading the pantry: Hogar → Body and any other reader | **Hogar** serves, readers read | sections 2 and 2b below |
| Who may read | **Cuenta**, through hogar-v1 | household members only |

**Receipt prices reach Hogar, for Carlos's eyes only** (amended 2026-11-26, see the change at the foot). The pantry itself still carries no money; the prices feed only the shopping list's «what you usually pay».

## 1. Identity: one pantry item, many receipts

- The id of a pantry product is **always Hogar's item id**. The id is stable per household, and a brand or size change keeps it.
- **A barcode is an attribute, not the identity.** One «huevos» may arrive in several brands and barcodes over time.
- When a receipt line enters, it is matched in this order:
  1. a barcode already seen on an item;
  2. Hogar's alias table, from the printed receipt text («HUEVO AA ROJO X30» → huevos). Carlos confirms each new text once;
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

- **Unknown is null, never 0.** A null cantidad means «we don't know», which is not «none left».
- `?desde` returns only the items changed since that instant. Without it, the call returns the whole pantry.
- No money appears in this response.
- **Amendment 2026-11-23 (additive).** Carlos asked for a Spanish and an English name for every grocery item («For Pork ribs and all the groceries names I want also the spanish version available»). `nombre_es`, `nombre_en` and `alias` are optional and additive; every earlier field is unchanged, so a reader built on the first version keeps working. Item history may carry the author «escritorio» (the desk's guardar_despensa batch tool).

## 2b. What Body reads (adopted 2026-11-23, from BODY-COMIDA-PRODUCTO-1-INV)

- **Fields read:** id, nombre, nombre_es, nombre_en, alias, marca, tamano_neto, tamano_unidad, codigo_barras, en_despensa, comprado_en, actualizado_en. Body does not read lugar, estado, cantidad or unidad today; logging a meal needs neither shelf nor stock. A reader that starts reading more fields records it here first.
- **Key and cache:** Hogar's item `id`, cached per household as (hogar_id, id) in Body's own table. Nutrition hangs off that row and never travels back to Hogar. No price ever enters Body.
- **Sync:** `desde` = the newest `actualizado_en` Body holds. It runs on a schedule and again when the person opens the meal picker. An item that disappears from a full read (no `desde`) is marked gone in Body's cache, never deleted from meals already logged.
- **Who may read:** household members only. Each person holds their OWN reader key: a Cuenta assistant key whose grants include «hogar», set by that person, stored encrypted per person in Body. Never one server-wide key. **Hogar's server check is the authority**; Body's own active-household check (hogar-v1 claim) is a second guard for what it shows, not a substitute.
- **When the pantry can't be read** (401, 403, a null household, Hogar down): Body shows «despensa no conectada». Hand-typed products keep working, and a meal log never fails because of the pantry.
- **Writes:** none in this version. See section 4.

## 3. Feeding the pantry from a receipt (Finanzas → Hogar)

**PENDING on FIN-API-COMPROBANTE-LINEAS-OBS-1.** Finanzas holds no line items today: it reads only issuer, total and CUFE from a DIAN XML, and photos are not read. Its planned read, scoped to one entidad and answered on 23 Nov, gives:
- receipts since a cursor;
- per receipt: a stable id, the local date and the merchant;
- per line: the printed text as-is; the barcode or product code when the XML carries one; quantity as an exact integer plus its unit, or null when not read; and a source flag (DIAN XML exact, or confirmed photo read).

Photo lines are exposed only after Carlos corrects them in Finanzas. Per line, Finanzas ALSO sends the unit price, its unit and the line total, in centavos (amended 2026-11-26). The verbatim names land here when that work merges, and Hogar aligns its draft to them. Already fixed:
- the intake is **one proposal Carlos approves**, never a silent write;
- matching follows section 1;
- prices reach Hogar only to feed «what you usually pay» in Carlos's own view: never on the TV, the wall, the voice or
  Wendy's pages, and never in the pantry.

## 4. Used up

- An item is used up when estado is `se_acabo`. Three things set it: Carlos (a tap or his voice), the shopping list, or a logged meal that used the last of it. **A meal logged in Body never writes it directly**: Body sends a Hogar PROPOSAL and the person applies it (Hogar and Body agree, 2026-11-23). The wire is section 4b.
- The item stays in the list with its timestamp.
- Once quantities exist: a known quantity that reaches 0 sets `se_acabo`. An unknown quantity never sets it by itself.

## 4b. A meal proposes a pantry draw-down (Body → Hogar)

Written 2026-11-24 from Hogar's proposal. Hogar serves it; Body calls it.

    POST /api/hogar/despensa/propuestas
    auth: the person's own Cuenta key (product «hogar», lectura or escritura), with the same per-person
          membership check as section 2. A proposal changes nothing until that same person applies it in Hogar,
          which is why a reader key is enough.
    body {
      origen:    "body",
      origen_id: string,             # Body's meal id; idempotency key per persona
      momento:   ISO-8601,           # when it was eaten
      comida:    string, ≤120 chars, # what Body shows, e.g. "Desayuno: 3 huevos con arepa"
      usados: [{                     # ≤20 lines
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
- It shows one card on /hoy and /cocina, «Body: comiste … ¿bajo la despensa?», with Apply, Edit and Skip.
- Apply goes through the same path as Hogar's own meal log:
  - a known amount is subtracted, and a known 0 sets se_acabo;
  - se_acabo: true sets it directly;
  - an unknown amount moves hay → poco.
- Each application has one undo.
- A proposal not applied within 7 days becomes «vencida».
- If Hogar already logged the same meal itself (same persona, `momento` within ±2 h), the card says so and offers Skip first, so the pantry is never drawn down twice.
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

Carlos, 26 Nov ~08:05, dictated to the Personal desk and relayed in his words: «receive prices, everything connected
with everything.» He chose option (b) of the question Hogar raised: Finanzas sends, per household receipt line, the unit
price, its unit and the line total in centavos; Hogar uses them ONLY for his «what you usually pay», never on the TV, the
wall, the voice or Wendy's pages, and the pantry still carries no money. Hogar flips PRECIOS_DESDE_FINANZAS when
FIN-RECIBOS-LINEAS is live with the three fields; the verbatim field names land here from Finanzas's code when it merges.
Recorded in ORCH-CARLOS-PRECIOS-RECIBO-A-HOGAR-2026-11-26.
