# Body app — design principles

Drawn on 2026-11-06 from Carlos's own rules across Duna (research in `docs/research/01–03`). Each rule says where it
comes from; the Body-specific reading is in *italics*. When a new rule arrives from the hub, add it here.

## The question each screen answers
| Screen | Question | Hero |
|---|---|---|
| **Hoy** | ¿Cómo llegas hoy y qué te toca? | **≈ Readiness** (Body's own score) + the shift ahead |
| **Turnos** | ¿Cuánto te cuesta una semana de noches y cuánto tardas en recuperarte? | ≈ recovery days after the last night block |
| **Tendencias** | ¿Vas mejorando? | each metric against *your own* 30-day baseline |
| **Metas** | ¿Tu plan está funcionando? | the weekly check, per goal |
| **Día** (drill-down) | ¿Qué pasó ese día? | sleep, shift, activity, every number of the day |

## Rules
1. **Data arrives by itself; you only confirm** (CARLOS-AUTO-INTAKE). *Garmin syncs each morning; shifts arrive from
   the Personal desk. Nothing is typed by hand except goals and a one-tap confirm.* Strength sets arrive with the
   sync too (BODY-PULL-SERIES-1): a watch strength workout gets its per-set detail from the same scheduled sync,
   whether or not anyone ever logs or corrects that session through the assistant.
2. **Answer first, context one step away, never deleted** (Finanzas pulido). *One hero per screen; the rest opens.*
3. **Every figure opens what made it, with a way back** (Paridad #32, Lotes P2). *Resting HR → 30-day trend → the
   nights behind it → that day. Back always returns to the same spot (Paridad #30).* Exception (ORCH-CARLOS-DELEGATES-
   TIER-1-1, 2026-11-08): a figure another person shared with you (Hoy «Tu hogar») is never a link, because nothing
   of theirs sits behind it for you to open -- the row states its provenance in words instead (who shared it, that
   it came from their watch, and the day).
4. **Measured ≠ estimated** (Lotes/Finanzas confianza). *Watch figures solid ink. Derived ones ("días para
   recuperarte", "costo de la semana") soft, rounded, with «≈» and "cómo lo calculo".*
5. **Your baseline, not a population norm.** *Every comparison is "vs. tu promedio de 30 días" or "vs. tus semanas
   de día". No judgement colours from generic tables.* Every workout gets the same comparison a night of sleep
   already gets (BODY-ENTRENO-COMPARAR-1): computed fresh each time the session is read, never stored, against four
   of the person's own pools -- similar sessions (same muscles, else same type), the last week, the last month, and
   sessions around the same kind of shift -- each read as a percentile position, with at most one pattern sentence
   naming the figure furthest from the person's own median. A pool too thin to judge says so (rule 6's "no
   comparison yet"), never a number dressed up as one.
6. **Honest gaps** (legibilidad, owner brief). *No watch that night → «—» + "sin datos del reloj". Never 0, never a
   chart of zeros. Empty states say what will appear and when.* Stale data says its own age once, above the figures
   it qualifies, not silently (BODY-HOY-STALE-DATA-1: threshold 2 days, since 0-1 is the normal morning before that
   night's sync). A screen whose whole section would be nothing but the same gap repeated shows that gap once, in
   the hero, and drops the empty section entirely (BODY-SHIFTS-REDUNDANT-EMPTY-TABLE-1); a section with at least one
   real figure stays, gaps and all -- a partial gap is still informative. A chart with no data points says so in its
   caption, never invites a tap or drag over nothing (BODY-GOAL-CHART-NO-CAPTION-1). Stale data is a flag, not a
   footnote (`.aviso`, amber tint and left bar, body-size ink text) -- the clearest "off the normal flow" state the
   app has gets more than muted `.note` grey under a giant score; amber, never red, and its link never points at a
   page that does not exist behind it (BODY-ESTADOS-VACIOS-2-M2). A chart's legend names only what it draws: an
   entry for a series with zero plotted points is omitted, not shown beside an empty line (BODY-ESTADOS-VACIOS-2-M2).
   "No comparison yet" (enough data to show, too little history to judge it against) is its own honest state, never
   folded into "no data" -- a muscle with sets in a 30/90-day window but too few prior weeks for a baseline reads
   "Not enough history to compare yet" (`historial_corto`), not "No training data" (BODY-DESPENSA-PULIDO-1).
   While a day's own minute data is still arriving, Body says up to what time it has it, rather than reading an empty
   stretch after that minute as the watch having nothing (ORCH-CARLOS-DELEGATES-TIER-1-1).
7. **Shifts are the axis.** *Days are banded by shift kind (bar + tint + word: Día, Noche, Descanso), on every
   time chart.*
8. **Simple by default, detail on demand** (Sencillo/Detallado). *Hoy shows 4 figures; "Ver todo" opens the rest.
   Plan presets come from your history ("De tus datos"); a value you change is marked "Tú" with reset.*
9. **Charts explain themselves** (Finanzas). *Legend, scale, value on tap, "Toca un día…". One colour per series.
   Card titles are questions (Paridad #33).* A night is drawn in the night's own time order, not stage totals laid
   end to end -- a clock axis under it, like every other time chart (rule 7's own "shifts are the axis," the same
   idea applied to a single night) (BODY-RONDA-A-SUENO-GRAFICO-1, ORCH-CARLOS-DELEGATES-TIER-1-1: Carlos, relayed by
   the desk, opened Día's own sleep chart and it "looked very bad"). A chart on a phone never needs hover to be
   read: every label a chart needs is visible without it (a legend below, a clock tick, a marked line's own short
   label), and the SAME information answers a tap or a drag, through the shared `profile.chart_figure`/
   `body/static/charts.js` readout -- hover is an extra, on `(hover:hover)`, never the only way in.
   **BODY-RONDA-A-SUENO-GRAFICO-1-M:** the hypnogram's own clock ticks land on whole hours strictly
   inside the window, never at an edge the plain-text line above it already names, and a tick that
   would collide with a correction mark's own label is dropped -- the mark wins; every label this
   chart draws, tick or mark, is clamped inside the svg's own width so none ever clips at the edge;
   and `.c-night-light` (light sleep) is tuned, in both themes, to read against `--card` and to
   stay lighter than `.c-night` (deep sleep) rather than darker.
10. **Plain Spanish, tú** (house voice). *Cuenta register (with «¿ ¡»). No "HRV" without a plain subtitle the first
    time ("variabilidad del pulso: más alto suele ser mejor descanso"). Units on every figure. Body speaks tú,
    everywhere, including the assistant's fixed answers; never usted (BODY-REGISTRO-TU-1). A link is never followed
    directly by punctuation -- a chat client can read it as part of the link. Both guarded by
    tests/test_registro_tu.py.*
11. **Phone first** (375 px, 44 px targets, bottom tabs; left rail ≥ 1024). Hover only under `(hover:hover)`;
    visible pressed and focus states; reduced motion respected (ui-interaccion-v1). *A target smaller than 44 px
    grows its hit area, never its drawing, with the `.hit` pattern (BODY-TAP-44-1): `position:relative` on the
    target and a borderless, see-through `::before`, inset to reach 44x44, in whatever space already surrounds
    it. A radio or checkbox counts as its full `label`, not the input alone. Exception: Tendencias' per-day chart
    anchors stay under 44 px -- the documented no-JS path (rule 9); with JS the chart's tap/drag readout is the
    target.* (BODY-ANCHO-MEDIO-1): between 769 and 1023 px the page stays centred on its own 760 px column --
    a closed or undocked assistant never reserves margin there, only a docked-open panel does. The Duna menu,
    the help link, the demo chip and the language switch share one top row on every screen, with only the chip
    allowed to wrap to a second line.
12. **Never medical advice.** *The app shows patterns in your own numbers and the plan you chose. It does not
    diagnose. Abnormal readings point to "habla con tu médico", nothing more.*
13. **Health data stays home** (Body CLAUDE.md). *Local DB; no values in URLs or logs; no third-party analytics;
    mocks use invented demo data.* Exception text from outside Body (a library's, the filesystem's, a parser's, the
    network's) is never shown, logged or stored -- the exception's TYPE name only, through `body/errores.py`
    (BODY-LOGIN-MENSAJES-1). (BODY-SEGURIDAD-1): every POST/PUT/PATCH/DELETE is same-origin only, checked by one
    middleware (`body/seguridad.py`); every response carries a fixed header set (`X-Content-Type-Options`,
    `Referrer-Policy`, `X-Frame-Options`, `Cross-Origin-Opener-Policy`) plus the Content-Security-Policy below;
    every redirect built from request data goes through `cuenta.safe_return_to`.
    (BODY-SEGURIDAD-2): no template holds an executable inline `<script>` or an inline event-handler attribute
    (`onchange=`, …) any more -- every one moved to `body/static/*.js`, loaded through `static_url(...)`, so
    `script-src 'self'` holds with no `'unsafe-inline'`. The full policy (`body/seguridad.py`'s
    `content_security_policy()`, built from named parts so a test can read each one):
    `default-src 'self'; script-src 'self'; style-src 'self';
    font-src 'self'; img-src 'self' data:; connect-src 'self'; manifest-src 'self';
    worker-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'`, plus
    Cuenta's issuer origin in `form-action` once hosted (a `/logout`, `/privacidad/consentimiento` or
    `/privacidad/borrar` POST can 303-redirect there, via `cuenta.logout_url`, and Chrome applies `form-action`
    to that redirect, not only to the form's own `action=`). `style-src` carries no `'unsafe-inline'`
    (BODY-ESTILOS-1): no template or server-built markup (Python-built SVG included) ever carries a
    `style="..."` attribute -- spacing and layout go through the named utility classes in
    `body/static/body.css` (`.mt-8`, `.gap-10`, `.text-right`, ...), and the only colours any chart or
    swatch ever needs come from a fixed data-series palette of classes (`.c-body`, `.c-night`, `.stroke-body`,
    ...), never a `var(...)` string written into markup. A dynamic bar (a goal's progress, a day's sleep
    stages, a month's training segments) is an inline SVG `<rect>` sized by geometry attributes (`width=`,
    `height=`), which CSP does not treat as style, never by a `style="width:...%"` on a `<div>` or `<span>`.
    **The trap this guards against (BODY-ESTILOS-1-M):** an inline `style=` always won the cascade, however
    specific the class it was replacing was. A plain utility class does not -- CSS breaks a tie between two
    selectors of EQUAL specificity by source order (later wins), but a component rule written as a compound
    selector (`.plan li`, `.legend i`, `.est .fig`, two classes or a class+element) is MORE specific than a
    single-class utility REGARDLESS of order, so the utility loses even placed last in the file. A utility
    or modifier class meant to override such a rule must be written as a compound selector after it too
    (`.plan li.block`, `.legend i.legend-line`, `.est .fig.c-muted`) -- on specificity, not on position -- and
    an inline `<svg>` that replaces a block `<div>` needs its own `display:block; width:100%` (`svg.bar`,
    `svg.stage`), since an `<svg>` with no CSS width renders at its `viewBox` width instead of its container's.
    `tests/test_seguridad.py` guards the no-`style=` rule (templates, Python-built markup, static scripts) and
    that `style-src` carries no `'unsafe-inline'`. No page loads anything from a third-party origin
    (**BODY-FUENTES-PROPIAS-1**): Hanken Grotesk is self-hosted, two `@font-face` rules at the top of
    `body/static/body.css` (one per subset, `latin` and `latin-ext`), from `.woff2` files committed under
    `body/static/fonts/hanken-grotesk/` with their SIL Open Font License beside them -- the same files Duna's
    own console commits (`duna-admin-ui`, ADMIN-FUENTES-LOCALES-1). `body/web.py` registers `font/woff2` with
    `mimetypes` before the `/static` mount, since Python's `mimetypes` has no entry for `.woff2` on its own.
    `tests/test_fuentes_propias.py` guards all of this: each font file served as `font/woff2` and
    byte-identical to its sha256; no template or static file names `fonts.googleapis.com` or
    `fonts.gstatic.com`; the served policy's `style-src` and `font-src` carry no `https:` origin; the LICENSE
    ships beside the fonts. A new typeface comes in the same way: committed `.woff2` files plus their licence
    under `body/static/fonts/`, never fetched from a third party at request time.
    (BODY-SEGURIDAD-4): any attempt that reaches a third party (Garmin) on a person's behalf is limited per
    person; the limit refuses before the third party is called, so Body's own server can never be used as a
    relay to try many credentials against it.
    (BODY-SEGURIDAD-3): a GET route never writes -- guarded by `tests/test_get_sin_escritura.py`, which sweeps
    every GET route against a populated database and fails if a single row changes (two routes, `/goals` and
    `/goals/{goal_id}`, broke this before by upserting a `goal_check` row through `goals.weekly_check` the
    first time anyone viewed a goal in a week, freezing that week's verdict at whoever opened it first).
    `goals.cerrar_semanas`, called once per person by the daily pull (`body/pull.py`, hosted and local), is the
    one writer of `goal_check`; it closes that person's current and previous week for every active goal they
    can see. The hosted daily pull closes weeks for every person who can see an active goal
    (`goals.personas_con_meta_activa`), not only the ones with a connected Garmin account: a habit goal's
    verdict never depends on Garmin data, so a household member with no Garmin connection, or whose pull
    failed that day, still gets theirs (BODY-SEGURIDAD-3-M). Screens compute the current week live, every
    time, with `goals.evaluar_semana` (pure, no write) and show it instead of any stored row for that same
    week.
    (BODY-RENDIMIENTO-1): a page view never writes, now guarded at the STATEMENT level, not only by content --
    `tests/_rutas.py`'s `contar_sql` traces every connection a request opens and counts write-verb statements
    (INSERT/UPDATE/DELETE/REPLACE/CREATE/ALTER/DROP, plus a COMMIT that followed one), so a write that leaves
    every row unchanged (BODY-SEGURIDAD-3's own `_dump` content-compare cannot see one) is still caught. The
    schema is made ready once per process per DB file, never on every request: `body/db.py`'s `ensure_ready(conn)`
    runs the real `init(conn)` (migrations, `CREATE ... IF NOT EXISTS`, the metric/person seed) the first time
    this process meets a given file -- keyed on the file's resolved path and inode, under a lock -- and is a
    no-op after that. Per-request code (`body/identity.py`, `body/rutas/comun.py`, `body/rutas/sesion.py`) calls
    `ensure_ready`, never `init` directly; `init` is unchanged and keeps its CLI callers (precios, demo, pull,
    shift_import, vida_export, vincular_cuenta), each already calling it once per process. Every GET route also
    carries a per-route cost ceiling on statements and connections (`tests/test_rendimiento.py`), measured on a
    populated fixture, so a route's own cost stays visible instead of hiding inside a near-constant per-request
    schema check. `body/db.py`'s `connect()` also sets `PRAGMA busy_timeout = 5000`, so a reader that collides
    with a concurrent writer (the daily pull, the assistant) waits up to 5s instead of failing immediately --
    it changes nothing in the database file, unlike a journal-mode change, which this slice deliberately leaves
    alone (BODY-RENDIMIENTO-WAL-1, not done).
    (BODY-RENDIMIENTO-2): a screen that needs one metric across many days reads that whole window ONCE, never
    once per day -- `body/lector.py`'s `Lector` loads it with one SELECT per metric, then answers
    `series`/`day_values` from memory with `body/db.py`'s own semantics. `readiness.compute` and
    `baselines.baseline` take it as an optional `lector=` keyword (default `None`, the original per-call
    queries, so every caller that does not loop over days is unchanged); the few call sites that do loop --
    `/shifts`' 56-day strip and `turnos_costo`'s block cost and recovery math -- build one `Lector` for their
    whole window and pass it through. The reader's own numbers are pinned equal to the pre-reader path by
    tests, never approximated.
    (BODY-RENDIMIENTO-3): a page is compressed by the app itself (`GZipMiddleware` in `body/web.py`, next to the
    routes and inside `SeguridadMiddleware`, so the fixed security-header set still lands on every response,
    compressed or not), so the LAN gets gzip too, not only the hosted copy behind Caddy's `encode gzip`. The
    assistant's streamed answer (`text/event-stream`) is excluded from compression and never buffered, by
    Starlette's own default exclude list, not a Body-specific rule. A `/static` file's own URL already carries
    a content hash (`static_url`'s `?v=`, rule above): a request whose `v` equals the CURRENT hash
    (`comun.STATIC_HASH`) gets `Cache-Control: public, max-age=31536000, immutable` -- that exact URL can only
    ever mean these bytes -- and any other `v` (absent, stale, or foreign) gets `no-cache`, revalidating with the
    ETag the mount already sends. The web app manifest (`manifest.webmanifest`) is a plain `/static` file like
    any other, loaded through `static_url` the same way, so it follows this same rule with no special case.
    `/sw.js` keeps `Cache-Control: no-cache` on purpose (it is not a hashed `/static` URL -- a stale service
    worker would keep serving an old cache name).
    (BODY-FUENTE-CACHE-1): a file under `/static/fonts/` gets the forever `Cache-Control` with or without
    `v`, because it is immutable by its path alone -- `tests/test_fuentes_propias.py` pins every file under
    `body/static/fonts/` by sha256, so an in-place change already fails the gate. This is what lets the
    self-hosted font (BODY-FUENTES-PROPIAS-1) get the same forever-cache as a versioned `/static` asset even
    though it carries no `v`: it is referenced from `body.css`'s `@font-face` `src:url(...)`, a static file,
    not a template, and `base.html`'s preload link must keep that exact same URL or the preload is wasted. A
    font update arrives under a new directory or file name, its hash pinned alongside the old one, with
    `body.css` and every preload link changed together to point at it.
14. **Assistant, to agent-ui-v1** (Carlos asked for it like the other apps, 2026-11-06) (one tap, 3 sizes, proposes → you confirm → undo). Built with parity: every
    screen ships with the assistant's read tool. The assistant's FRAME (launcher, panel, thread, composer, proposal
    card shell, history) is Duna's shared assistant look, agent-ui-v2 from Lotes (BODY-ASISTENTE-ASPECTO-LOTES-1) --
    Body owns its own tools, proposal content and strings, never the frame. The Personal desk reaches the same tool
    registry through the hosted MCP door (BODY-DESK-HERRAMIENTAS-1): `importar_turnos` leaves a proposed shift file
    waiting for Carlos's own confirm on the Turnos screen, exactly like a PC upload would, and `leer_semana_vida`/
    `leer_dia_vida` answer with the same vida-v1 sections Personal already read as files.

15. **Two languages from day one** (Carlos, 2026-11-06): Spanish (Colombia, tú, Cuenta register) is the default like
    every Duna app; **English** is a full version for Carlos. All copy lives in one dictionary per language; no
    string is written inside a screen. The language is a person setting.
16. **Readiness is ours, and it shows its work** (Carlos, 2026-11-06). Hero on Hoy is Body's own score, not Garmin's
    Body Battery. It is an estimate: «≈», rounded, a band word, and "cómo lo calculo" opens the parts (HRV vs normal,
    sleep vs need, Body Battery at wake, resting HR vs normal, yesterday's stress), each with its own number. With
    too little data it says so instead of guessing. Versioned (`body-v1`), so a formula change never rewrites the
    past silently.
17. **Connected to the other Duna apps** (Carlos, 2026-11-06). Where another app holds the answer, link to it
    instead of copying it (e.g. a night-shift week → its extra pay in Finanzas Personal). Body exposes a small
    summary other apps can read (readiness, sleep, shift). Same Cuenta identity when hosted.
18. **Accesibilidad estructural** (BODY-ACCESIBILIDAD-1). *Every page carries the structural basics a screen
    reader or a keyboard-only visitor needs: (a) `<html lang>` matches the person's language; (b) exactly one
    `<h1>`; (c) no duplicate `id`; (d) every `<a href>` and `<button>` has an accessible name (text content,
    `aria-label`, `aria-labelledby` pointing at an id that exists, or `title`; an `<svg>`/`<img>` child alone
    counts only if it carries its own `aria-label`/`alt`); (e) every `<input>` (except type hidden/submit/button),
    `<select>` and `<textarea>` is labelled (a `<label for>` matching its id, a wrapping `<label>`, or
    `aria-label`/`aria-labelledby`); (f) every `<img>` carries `alt` (empty allowed for decoration); (g) every
    inline `<svg>` carries `role="img"` plus an accessible name, or `aria-hidden="true"`; (h) no positive
    `tabindex`.* `tests/test_accesibilidad.py` sweeps every page this slice could reach (the populated fixture and
    the ESTADOS-VACIOS-1 sparse states A/D/E, each in es and en, local mode, plus hosted mode for the hosted-only
    pages) and guards all eight rules on every one of them, failing once with every offender listed. Tap-target
    size (rule 11's 44 px) is a layout measurement made in a real browser, not a structural one this test can see
    in server-rendered HTML -- the orchestrator checks it separately.

19. **Pantallas anchas** (ORCH-CARLOS-DELEGATES-TIER-1-1, Carlos 2026-11-08: "para pantallas más anchas deberíamos
    tener la opción en la app de llenar todo el panel"). *Full width is the default at ≥1024 px: `.wrap` fills
    `main` instead of capping at 820 px. The extra width becomes COLUMNS of cards and charts (CSS grid,
    `minmax()` + `auto-fill`/`auto-fit`, so the column count follows the real width and the assistant panel,
    open or not, with no fixed breakpoint) -- never longer lines of prose: running text (`p`, "why" lines,
    explainer paragraphs) keeps `max-width:70ch` in both modes. "Lectura" is a per-device alternative, on the
    same mechanism as the theme (localStorage `body.ancho`, read before paint by `tema.js`, changed in Ajustes
    by `ajustes_tema.js`): a centred 820 px reading column, no columns. The phone layout and the 768 px band are
    unchanged; the assistant panel still takes its width from the content, never the other way round.*
20. **A vocabulary is data, not a code branch** (BODY-PERIODO-1, BODY-ENTRENO-BLOQUE-TIPO-1). *A closed set of
    named things a person picks from -- a period kind, a training-block type -- is rows in its own small table
    (`period_kind`, `bloque_tipo`), each with an i18n key for its label and whatever small, typed properties the
    reader needs (a flag, a JSON rule); the reader is ONE interpreter of that shape. Adding a new one later is a
    row and its i18n strings, never a new `if`/`elif` branch or a new CHECK value.*

21. **A planned session moves, cancels or swaps -- never forks into a second row** (BODY-PLAN-MOVER-1,
    ORCH-CARLOS-DELEGATES-TIER-1-1). *Moving a session to another day/time, cancelling it with a reason, or
    swapping it for a different session the same day are each the SAME row, updated in place -- the row Hoy,
    the week card and every other reader already follow, with no second record to go stale. A cancel sets the
    existing "skipped" state, never a new one, with the reason from a short closed list (shift change, injury,
    travel, feeling unwell, other) -- a vocabulary, rule 20's own pattern. All three are proposals: the
    assistant drafts the card, the person approves it, nothing is stored until then. In a household, writing
    on a shared session this way is open to whoever shares it; writing on a person's own, unshared session is
    not (the same guard Hoy's shared notes use).*

22. **The figure's colours follow a chosen window** (BODY-GIRO-PERIODO-1, Carlos 29 Nov, relayed by the Personal
    desk: "show the muscles in different colors depending on the week ... or the month"). *The 3D spin's muscle
    layer is never pinned to today's 7-day acute reading alone -- a small segmented control, the same one
    Tendencias already uses for its own 7/30/90-day range, lets the window change client-side with no reload;
    the rule behind each window is data, `musculo.VENTANA` beside `musculo.MODELO` (rule 20's own pattern), read
    by one function, `musculo.compute_ventana`, that 7/30/90 all go through -- never a separate code path per
    window.*

23. **Each person connects their own pantry key, never a server-wide one** (BODY-DESPENSA-LLAVE-1, Main's
    despensa-v1 contract, section 2b). *In Ajustes, each person pastes their own Cuenta assistant key with access to
    Hogar -- encrypted at rest (`body/garmin_cuenta.py`'s own AES-256-GCM primitive, a different associated-data
    string, never a second scheme) and never shown again once saved. Hogar's own membership check is the authority;
    Body's key is only how this person asks, never a second permission system.*

24. **The pantry never blocks a meal, and never hides that it isn't there** (BODY-DESPENSA-LECTOR-1). *The meal
    product picker groups household items already at home under one small «En tu despensa» label, ahead of
    everything else -- an item that ran out moves below the fold instead of disappearing. When this person has no
    reader key, or Hogar rejected the one they saved, one muted line says so plainly («Despensa no conectada ·
    Conéctala en Ajustes») and links straight to where it's fixed; hand-typed products work exactly as they always
    have, because logging a meal is never allowed to fail on a pantry that isn't connected.*

25. **Logging a meal quietly tells the pantry what it used, and nothing in Hogar moves until someone there says
    yes** (BODY-DESPENSA-ENVIO-1, Carlos's own "quitting the meals that I already logged in body", relayed by the
    Personal desk 29 Nov). *Saving, correcting or deleting a meal that names a despensa product writes or updates
    one proposal in a small outbox, in the SAME save -- never a second step the person has to remember. A toggle in
    Ajustes, on by default once a key is saved, is the one switch for whether this happens at all. A background
    drain sends what is due and reads back Hogar's own answer; the person never watches a spinner for it. Nothing
    Body has already proposed is ever proposed again from a later edit -- a correction after Hogar has it becomes a
    held, second proposal instead, so the pantry is never drawn down twice for one meal. The backlog from before
    this existed is never swept automatically (the desk had already applied some of it by hand) -- a plain page in
    Ajustes lets the person tick exactly the past meals they want sent, nothing more.*

26. **Cardio is a family, not a typeKey list** (BODY-CARDIO-TIPOS-1, the 23 Nov audit: Carlos's own basketball
    games are his main cardio, and they counted zero toward his weekly target). *A sustained team-sport session
    (basketball, soccer -- `body/deportes.py`'s own `familia()`, by Garmin's typeKey or its folded "other" name)
    counts toward a weekly cardio target the same as a run or a ride, past the same minimum-duration floor.*
27. **Plan re-checks compare with the plan's own start by default, for a body figure** (BODY-PLAN-
    CHECKPOINT-REFERENCIA-1, the desk's own "so the next plan doesn't need this step"). *A checkpoint
    criterion carries `referencia: "inicio"` instead of a guessed absolute `valor` whenever the re-check is
    "lower/higher than when I started" -- resting heart rate, VO2 max, HRV, sleep. A target is a goal row,
    never Carlos's own number.*
28. **One figure, the 3D spin -- no switch** (BODY-GIRO-SOLO-3D-2, Carlos 29 Nov: "We now should delete all the 2D
    avatars inside the app and put only the 3D versions", 30 Nov: "why the 2d versions still appear?"; the Turnos
    brain exception this rule once carried closed by BODY-GIRO-SISTEMAS-1). *Hoy, Tendencias and Turnos show only
    the 3D spin, each restricted to the layers its own screen lights, with no 2D/3D toggle anywhere -- the spin is
    simply the page's figure. Turnos' brain is the spin's own nervios layer (lit by the sistemas model, rule 33
    below), not a separate card: there is no 2D figure left anywhere in the app.*
29. **One exercise->muscle table, read the same way for every set** (BODY-MUSCULO-19-1, Carlos 30 Nov, relayed by
    the Personal desk: "What about body and muscles painting in the avatar? ... We should use that muscle
    individualization to later offers exercises or workout focused on those, and obviously to keep track carefully
    of the workouts"). *Muscle load always comes from one versioned table (`anatomia.EJERCICIO_REGIONES`), never a
    per-vocabulary guess: a primary mover counts a full set, a secondary one half, for both a watch set's raw
    Garmin category and a person's own hand-typed one. An exercise Body cannot place lights no muscle and is
    counted as unmapped (`musculo.categorias_sin_mapa`), never silently guessed at -- the same honest-gap rule
    (rule 6) applied to a vocabulary gap instead of a missing reading.*
30. **Dictation is transcribed on Body's own server, shown for editing, never sent on its own** (BODY-AGENTE-VOZ-1,
    agent-capabilities-v1 amendment 8 floor item 6). *A tap records; a second tap transcribes and lands the text in
    the input box for the person to edit -- the assistant never answers a recording directly. The mic always reaches
    Gemini, whichever provider the person's own chat is set to, and the panel says so in plain words when those two
    differ.*
31. **The console reads Body's AI usage, never Carlos's data** (BODY-AGENTE-USO-ADMIN-1, agent-capabilities-v1
    amendment 8 floor item 3). *`GET /admin/usage/daily`, bearer-guarded and outside Cuenta sign-in entirely,
    answers Duna's console with exactly what admin-plane-v1-amendment-usage asks for: counts, provider, model,
    tokens and cost per day/surface/model (optionally per person) -- never a question, an answer or a health
    figure. A usage row stays even after the person who caused it is deleted (`body/privacidad.py`'s deletion
    today still removes it with the rest of their rows -- a gap named BODY-AGENTE-USO-RETENCION-1, a schema
    change outside this slice's reach, since usage rows are meant to outlive the data they came from).*
32. **A photo attached in the chat travels like any other block, to whichever provider the person chose**
    (BODY-AGENTE-ADJUNTOS-1, agent-capabilities-v1 amendment 8 floor item 7). *Up to 3 images per question, JPEG/PNG/
    WebP, downscaled on the device first and capped again by the server at 1,000,000 bytes decoded -- the SAME
    client-side canvas re-encode BODY-ETIQUETA-FOTO-1 built for the food label, moved to its own shared file
    (`body/static/imagen_reducir.js`) so there is ONE implementation rather than two drifting copies: the label page
    and the chat panel each load it from their own template and call it, neither keeping a private copy, even though
    the label's page loads whether or not an AI provider is configured and the chat panel does not. Stored as an
    ordinary `imagen` block beside the question's text, inside the same `mensaje_agente` row the conversation already
    uses -- no schema change, no separate upload route -- so a later turn resends it and the model still sees the
    photo, and it is exported and deleted with the rest of the conversation. A stored image is only ever reopened
    through `GET /asistente/adjunto/{mensaje_id}/{n}`, ownership-checked and served with `Cache-Control: private`,
    never as a `data:` URL once it is saved (a live pre-send thumbnail may still use one).*
33. **Four systems, one honest-gap model, lit by a mask never a colour-key** (BODY-GIRO-SISTEMAS-1). *The spin's
    non-muscle layers (corazon, pulmones, esqueleto, nervios) each light from `body/sistemas.py`'s own pure,
    versioned model over what the watch already measures -- a code-tint blend against that layer's own mask
    (`<capa>-mascara-NN.png`, never a colour-keyed image), plus a soft blurred glow and a radial halo at the
    organ's centroid for corazon/pulmones. A system with too little input in a window reads `sin_datos`, the same
    honest-gap rule as `musculo.compute` (rule 6), never a guessed level. `piel` carries no model: it is "never
    lit", its own fixed line, distinct from a system's own honest gap. The halo/glow is a stopgap for corazon and
    pulmones until BODY-GIRO-IMAGENES-1 gives them generated organ art of their own. BODY-GIRO-SISTEMAS-VENTANA-1:
    the 7-day window reads with 5 of its 7 days, not all 7 (`sistemas._floor_ventana`); when the person's own
    marked days (injury, illness) are what take a window under that floor, the honest line names THEM, never the
    watch. BODY-GIRO-SISTEMAS-VENTANA-WIRING-1: that reason now shows on the figure itself -- the window's own
    reading line, not the one fixed fallback -- since naming it only in the honest-reason map and never printing it
    still blamed the watch on screen. BODY-TENDENCIAS-COHERENCIA-1: "usual" is always the time BEFORE the period
    being judged -- at least 30 days, and never including the period itself -- the one reference the figure, the
    Trends tile and the biggest-mover sentence all read now, instead of each comparing against something slightly
    different. Marked days are left out of both the judged period and the reference.*
34. **Painted state colour, with the code tint as fallback** (BODY-GIRO-IMAGENES-1, Carlos 1 Dec, relayed by the
    desk: "the colors there will be matching exactly the muscles"). *A muscle region showing one of the four
    tracked states draws that state's own painted frame, clipped to the region's mask (`body/giro.py`'s
    `IMAGENES_ESTADO`) -- the code tint of rule 33 stays the fallback for sin_datos/historial_corto/no_medido and
    for any state this manifest has no frame for. A system layer blends one vivid painting per view over its own
    frame, weighted by its nivel and held back from any pixel already blue in that frame (the heart's own veins),
    dropping rule 33's code tint and halo wherever a painting exists. Loaded lazily, one view and state at a time,
    the same way every layer's own frames already are. BODY-GIRO-FLUIDO-1 (Carlos 6 Dec, relayed by the desk: lag
    on every turn, colours drifting between views): each view is painted once, keyed by layer, view, period,
    highlight and hatch scale, and shown again from that key rather than repainted, off the page's own main
    thread whenever the browser offers a Worker. Its colours always travel with its own picture -- a second tint
    and outline pair, one per crossfading frame, so a blend of two views never shows one view's colours lying
    over another's. BODY-GIRO-FLUIDO-2 (the orchestrator's own browser check, after FLUIDO-1 passed every test
    and still lagged on screen): a view that is not painted yet turns in grey, never in another view's colours.
    BODY-GIRO-MASCARAS-LADOS-1 (Carlos 6 Dec, relayed by the desk: "the muscles colors drip a bit when turning the
    avatar"): a view's mask follows its own painted muscle edge, never a borrowed or hand-fitted shape -- bone,
    tendon, hands and groin carry no colour. BODY-GIRO-ESTADO-HUECOS-1 (the orchestrator's own census, 7 Dec): a
    painted state frame is used only where it painted -- a region more than half skin in that frame draws the
    state's own code tint instead, so a muscle keeps its colour as the figure turns. Of the 11 state frames
    HUECOS-1 repainted, 6 shipped (recuperando-12, sobrecargado-14, subentrenado-02/04/12/14); the other 5
    (en_rango/recuperando/sobrecargado/subentrenado-15 and subentrenado-01) went back to their original bytes in
    BODY-GIRO-ESTADO-HUECOS-2, since those repaints carried another view's outline, and the fallback rule above
    already covers their holes with the code tint. A state frame's alpha must equal its own view's layer frame
    (`giro/giro-VV.webp`) pixel for pixel; a frame drawn on another view's outline paints black wherever the layer
    is solid and the frame is not.*
35. **A strength session compares by body zone, never by sport type** (BODY-FUERZA-DESCANSOS-1, the desk 2 Dec,
    relaying Carlos: "he asked for the rest intervals and a comparison with his other leg days"). *Its rest
    block (median rest, work:rest, recovery drop, volume) is judged against the person's own earlier strength
    sessions that trained the SAME dominant body zone (`anatomia`'s muscle-group keys) -- a leg day is never
    compared with a chest day just because both are "strength_training". The existing heart-rate effort card
    (BODY-PARTIDO-1 rule 6) stays exactly as it is for every non-strength session; this is an additional card,
    never a replacement.*

36. **A muscle on the figure opens its own detail, never the figure's own caption alone**
    (BODY-MUSCULO-DETALLE-1, Carlos 2 Dec morning, relayed by the desk: "tap a muscle on the figure and a
    centred pop-up shows its load, its history and recommendations"). *A centred `<dialog>`, opened by the
    existing tap: the region's load this week against its own base or plan target, its last 8 weeks as a small
    bar chart, the exercises that train it with the person's own last time doing each, a short stretch list,
    and one suggestion sentence drawn from a closed set of codes (never a dose, never advice framed as
    medical -- rules 4, 5, 12 above). Every figure is the person's own numbers; an honest empty state, never a
    bare chart or an invented exercise, when a muscle has none yet.*
37. **The figure is the centre of Today** (BODY-HOY-AVATAR-CENTRO-1, Carlos 2 Dec morning, relayed by the desk:
    "on Today the avatar is centred as the main thing" -- superseding BODY-HOY-ESCRITORIO-1 ruling 2, held when
    the figure was an unpainted silhouette and no longer the case once it carried the painted muscle state, rule
    34 above). *First on the phone, ahead of every other card; the wider of two columns from tablet width; the
    centre of three columns from desktop width, never squeezed narrower than 320px. One DOM order throughout --
    placement changes by `grid-column`, never CSS `order`, so a screen reader gets the same order the eye does.
    From an 880px content width the figure is the centre AND the widest of the three columns (sides 240-320px).*

37. **A calendar item's own part carries that part's own state colour, and selecting it lights the part on the
    main figure** (hub rule calendar-part-colour, posted 30 Nov; BODY-HISTORIA-ENTRENO-CALENDARIO-1, Carlos,
    28/30 Nov, relayed by the desk: "4/8/12-week plan blocks, a calendar of sessions... Body mock build as
    drawn and also connected with the 3d avatar and its colours"). *The training calendar's own month grid
    shows each done or planned session's muscles as small dots in their current `giro.COLORES` state (the
    same 7/30/90 scale and the same period control the figure itself uses, never a second one); a no-data
    muscle draws as a muted dashed outline, never a new colour. Tapping a day opens its numbers in place and
    lights exactly those muscles on the figure, painting the rest a quiet grey (never the state colour
    darkened), so the calendar and the body are always reading the same state.*

38. **The calendar and its figure are always on screen together, and the month opens first on a phone**
    (BODY-HISTORIA-ENTRENO-CALENDARIO-PULIDO-1, the orchestrator measuring BODY-HISTORIA-ENTRENO-
    CALENDARIO-1 against rule 37 above in a browser, 5 Dec). *One DOM order -- the calendar column (period
    control, month header, legend, grid, day panel) first, the figure column second -- placed by grid, never
    CSS `order`. From a 760px container the two sit side by side, the figure column sticky, so a day tapped
    anywhere in the grid or panel lights a figure that stays in view; below 760px the figure follows the
    calendar, capped at 60svh, and a chosen day's panel carries a "see on your figure ↓" link that scrolls to
    it. The month's own `‹`/`›` arrows are real 44x44 targets either side of the title, never a bare glyph.
    The container is a wrapper around the two-column layout, never the grid element itself -- a container
    query can never style its own container, only its descendants (BODY-HISTORIA-ENTRENO-CALENDARIO-
    PULIDO-2).*

39. **Tapping a muscle highlights it, and its pop-up opens with motion** (BODY-MUSCULO-ANIMACION-1, Carlos 5
    Dec, relayed by the desk: "the muscle distinction is done, but there's no animation in it"). *A tap that
    resolves to a muscle highlights that one region on the figure at once, with a short two-cycle pulse
    (~900ms) that then holds steady for as long as the pop-up stays open, and clears the moment it closes --
    reusing the training calendar's own highlight hook (rule 37 above), never a second one. The pop-up itself
    opens with a brief fade/rise/scale (~200ms, ease-out) and its backdrop fades in with it; closing stays
    immediate, so focus returns to the figure without delay. Reduced motion keeps the highlight but drops
    both the pulse and the pop-up's own motion.*

    BODY-MUSCULO-ANIMACION-2 (Carlos 5 Dec, relayed by the desk: "the muscle distinction is done, but
    there's no animation in it") moved the highlight to the first tap itself, before the pop-up ever opens,
    so the figure answers at once instead of lighting up behind the dialog. It now stays lit for as long as
    the caption under the figure names that muscle, survives the pop-up closing, and holds steady -- the
    ambient breathing a goal ring/injury hatch/system halo would otherwise share is scoped off for it --
    once its own two pulse cycles finish.

40. **A set's own peak and drop come from whichever curve actually covers the session, on one
    clock, decided once** (BODY-ENTRENO-MATCH-VENTANA-1, Carlos 30 Nov, relayed by the desk: "what
    about the work to match fully the minute by minute data from certain workout with the real
    activities inside the session"). *The day-level per-minute series backs the match when it
    covers the session, else the activity's own stored detail (rule 36's BODY-PARTIDO-1 fallback,
    which used to carry no per-set annotation at all) does -- the SAME matcher either way, never a
    second implementation. Before either source is matched, the session's own timed sets are
    checked against the activity's own span: as stored, or (unconfirmed clocks sometimes land a
    set's own time as GMT rather than already-local) read as GMT and shifted to the person's zone,
    whichever actually fits; neither fitting means no set gets a window at all, said once in one
    muted line, never guessed and never one line per set. A set with no watch timing at all gets
    the same honest line. The assistant's own read of a session carries the identical per-set
    window and the session's own `ventana_fuente`/`reloj`, computed by the one function the page
    itself calls.*
41. **A painted hero band renders only once its own file exists, checked once at import** (BODY-REDISENO-2-TURNOS,
    shared across the REDISENO-2 round -- Carlos 3 Dec, relayed by the desk: "This is my boy, a lot better this
    design"). *A screen's own full-bleed painted scene (`body/static/escenas/<screen>.webp`) is being painted for
    Carlos one screen at a time; each screen checks that ONE file's own existence once, at its route module's
    import (the same per-file existence convention the giro art already uses), caches the boolean, and falls back
    to the screen's plain title row whenever it is not there yet -- never the mock's own stand-in landscape, and
    never a per-request filesystem check. The title sits over the image's calm side, never centred on a busy one.
    BODY-GIRO-MASCARAS-LADOS-1 (the painted heroes of Shifts and Trends land, built hidden and seen for the first
    time): the painted band runs edge to edge, starts below the help link rather than cancelling the page's own top
    padding over it, and its words stand on a calm veil that never lets them run onto the picture.*
42. **Trends' desktop is three columns, one DOM order for both widths** (ORCH-CARLOS-DELEGATES-TIER-1-1,
    BODY-REDISENO-2-TENDENCIAS-PULIDO-1: the orchestrator's own measurement against the boards Carlos approved
    3 Dec found the figure+mover pair alone, at the wrong threshold, and a fasted-vs-fed table the boards never
    drew). *From an 880px container (Today's own threshold, rule 37's device: `container-type:inline-size` on
    the parent, the grid on its child -- a container query never styles its own container) the figure centres
    a middle track bounded 320-360px, with the biggest-mover sentence then what-pulled-readiness-down to its
    left and the measures grid then fasted-vs-fed to its right, both sides flexible so the figure stays exactly
    centred regardless of container width. One source order serves every width -- figure, mover, measures,
    pulldown, fasted-vs-fed -- placed by `grid-column`/`grid-row` alone, never `order`; below 880px (and
    whenever a docked assistant narrows the container back under it) it falls back to Today's own two-column
    tablet shape, and below 768px it is plain stacked DOM order. The full metric charts and the strength-session
    study stay below this block, full width, unmoved.*

    **Fasted vs fed is two dots, one sentence, never a table.** *Two circles on a shared horizontal scale (the
    state tokens already carry the colour: amber for fasted, the body green for fed), each labelled with its
    own reading, read the strength-session average heart rate `ayuno_entreno.comparar_tendencias` already
    returns -- never a second query, never the max-heart-rate/calories rows an earlier pass once drew as a
    table with no sentence of its own. One sentence underneath says whether fasted sessions ran about the same,
    higher, or lower, by how much, and over how many sessions each side -- the only place that comparison is
    worded, in either language.*

    **The figure never sets the height of the column beside it** (BODY-TENDENCIAS-COLUMNAS-1): it spans every
    row of the grid instead, so a short mover sentence or measures grid never leaves an empty row beside a tall
    figure, and a block with no placement rule of its own still lands beside the figure in DOM order, never
    under it.
43. **A sleep START can be corrected the same way the wake-up already was, by telling the assistant** (BODY-SUENO-
    INICIO-2, Carlos 6 Dec, relayed by the desk: he fell asleep around 20:00-21:00 the evening before, but the watch
    had no minute data from 19:30 to 23:28 and started his sleep session at 00:28). *"I fell asleep at HH:MM" is a
    third correction kind beside the existing "I kept sleeping"/"I was already up" -- the SAME `corregir_despertar`
    tool, still a proposal the person approves and can undo, never a Día button (no manual-hour UI exists anywhere
    today). Garmin's own sleep_session row is never edited; the person's own claimed instant sits beside it, and the
    daily figure reads both. A window with no watch data at all is named as such on the card -- "the watch has no
    data between X and Y, so Body takes your word" -- and the figure it produces carries that disclosure, never a
    silent guess dressed up as a measurement.*
44. **A "Duna ▾" menu, one tap to every other Duna product he has** (BODY-UNA-DUNA-MENU-1, Main's
    una-duna-v0 rule 3). *Reads the person's own `duna_productos` claim and Cuenta's public product
    directory, never anything about him. Right under the rail's brand from 1024 px; at the top of
    the page, on the left of the language-switch row, below 1024 px -- never a sixth bottom tab. Body
    is always one of its rows, named "estás aquí" when it's the current one, with "Tu cuenta Duna"
    last. Hidden entirely outside hosted mode, or on a page with no person signed in.*

45. **A meal cooked at home cuts the pantry at once** (BODY-DESPENSA-EN-CASA-1, Carlos's own "every meal, if done in
    the house, have to automatically reduce the pantry", relayed by the Personal desk 30 Nov). *A Casa meal with
    pantry products takes them off Hogar's pantry right away, with undo there; a guess from the meal's own words,
    with no product line to be sure of, is only ever a proposal Hogar still has to apply.*

46. **Selecting a muscle turns the figure to its own best angle and zooms in, and the pop-up opens as a richer
    panel** (BODY-MUSCULO-FOCO-1, Carlos 7 Dec, dictated to the desk: "an additional animation and data shown when
    a specific muscle is selected, stats, metrics, suggestions"). *A tap resolving to ONE region turns the figure
    to that muscle's own measured best view (`VISTA_FOCO`, giro.js) instead of only front/back -- several regions
    at once (the training calendar's own call) keep the front/back majority rule. Opening the panel then zooms the
    figure 1.7x toward that muscle's own centroid, put at 22% of the scene's height (no painted close-up frames:
    the 816x1432 art has headroom for a 1.7x zoom) -- the figure answers before the network, same as the
    highlight; closing the panel zooms back out and keeps the highlight. Under 600px the panel anchors to the
    bottom as a sheet (a grab mark, a tap on the backdrop closes it) instead of sitting centred. The panel's own
    order: the header (name, state chip), a bold verdict line in the state's own colour (`listo`/`sin_lectura`/
    `solo_suave`/`descansar_hasta`), two tiles (the rolling-window sets against its goal or base, and last
    trained), that same window's training volume in kg against the rolling 4-week average (hidden with no
    weighted set), the last 4 weeks as a small chart (the current week in the state's own colour) with a trend
    sentence, a numbered "what to do next" list (never more than 3) built from data codes --
    `sumar_series`/`bajar_a`/`entrenar_otro`/`mantener`/`registrar` by state, `ejercicio_olvidado` (the
    longest-forgotten main-mover exercise) or `empezar` (the first exercise or two to try, for a muscle with
    nothing logged yet), `dia_turno` (a free day with no night shift ahead), `estiramiento` -- and finally what
    trains it / stretches, now closed by default. The verdict reads `sobrecargado` as `descansar_hasta` only
    while still inside the SAME 48h recovery window every other reading uses, `solo_suave` once that window has
    passed -- overload never buys the muscle a later recovery day of its own. "What else can I train today"
    (`entrenar_otro`'s own groups: empuje/tirón/core/piernas) is read from every one of the figure's 19 regions
    at once, never the tapped region alone, so a panel never offers a group that is itself resting.

    BODY-MUSCULO-FOCO-1-M (measured in a browser): **a figure names its own window, and two figures sharing one
    word share one window.** The tile reads the rolling window (`estado.series` -- the last 7 days at dias=7, a
    weekly average over the window at 30/90) and says so ("Last 7 days" / "Weekly average"), never "this week"
    for a window that rolls; the volume line reads that SAME window, never a calendar week. A set count that is
    a whole number prints with no decimal ("14 sets"), never a forced ".0".*

    BODY-MUSCULO-FOCO-2 (five defects: four measured live by the Personal desk at 375px, describing fields never
    values; one by the orchestrator, on invented demo data). **Every window on the panel ends today; a figure
    above zero never prints as zero; each fact is said once.** The three tiles are two: the Recovery tile is
    gone, its own fact folded into the verdict (`solo_suave`'s own text now names that the 48h window has
    already passed, the one state whose tile said something the verdict did not). The why-sentence under the
    verdict is gone too -- the SAME two tiles and the volume line already carried everything it said. The two
    tiles sit in a 2-column grid (`minmax(0,1fr)`, wrapping values) so neither is cut at 375px. The "Last 4
    weeks" bars, the trend sentence and the volume's 4-week average all read the SAME rolling 7-day buckets
    ending today (never a Monday-start calendar week, which could sit a trained day in the wrong box and read a
    real week's training as empty) -- the last bar's own label goes back to a plain "Last 7 days" now that no
    bar is ever partial. A muscle with nothing EVER logged (no exercise row carries a last time, and Last
    trained has no date) says so once, in the suggestion list ("Aún no hay nada registrado... empieza con {a} o
    {b}"), never once per exercise row too; the "A good day to train" suggestion lost its stray night-shift
    chip, which repeated what its own sentence already said. A weekly set average between 0 and 1 now prints
    with its one decimal ("0.7"), never collapsed to a bare "0" the way a true zero does.*

47. **"Ready" is an answer from your own data, with its reasons beside it** (BODY-MUSCULO-LISTO-1, Carlos's go of 6
    Dec on the muscle mock v2, relayed by the desk: "about the body mock, yes, go with it"). *Every muscle's own
    "Ready -- train it today" (or whichever of the other codes applies) is read, never guessed, from pieces Body
    already stores -- how long since its last session, last night against your usual, your shift week and its next
    good slot, this week's sets against a target, and the opposing muscle that is behind. A missing reason is shown
    as missing (rule 6's "falta" tone), never read as fine -- a reason reads badly only when it actually is one. An
    open injury or a marked illness/travel day always wins over every other reading, for that muscle. This is codes
    and figures only; never medical advice, and never a recommendation to push through soreness or an injury.
    BODY-MUSCULO-LISTO-2: an injury rests its own zone -- the muscles its own zone word could actually touch -- and
    never the whole body; the whole body rests only for an illness/travel day that names no zone at all. A walk is
    movement, not training: it neither trains a muscle nor starts that muscle's own recovery window.
    BODY-MUSCULO-LISTO-2-M: a region's own `molestia` reason is never a precedence step ahead of `recuperando`/
    `cargado` -- a sore muscle trained yesterday reads `recuperando`, an already-overloaded sore muscle reads
    `cargado`, both with the molestia reason still shown beside it; `molestia` alone, deciding nothing else, reads
    `suave`.*

48. **A cross-app card reads only what Body already stores, attributes honestly, and never sends a figure back**
    (BODY-METAS-HOGAR-RECETAS-1, Carlos 4 Dec, relayed by the desk: "Body: yes, build the Hogar recipes card on
    Goals"). *When another Duna app's own act (a meal Hogar logged, a shift Pedidos moved, ...) becomes a row Body
    already stores under its own name, a card that tells the person what that relationship is doing is a pure,
    read-only derivation over Body's own tables -- never a new write path, never a call out to the other app, and
    never a number sent back to it. The sentence names the real relationship, never a stronger one: Hogar's own
    meals are counted and the days they fell on are shown, but the card never claims that eating them is WHY a
    goal was met that day -- it says the two things happened on the same days, in words that stay true even when
    they didn't cause each other. A relationship with nothing to show (no act from the other app in a long enough
    window) means no card at all, not an empty one. When the card shows but the person has no active raise/lower
    intake goal (ORCH-CARLOS-DELEGATES-TIER-1-1, BODY-METAS-HOGAR-RECETAS-META-1), it ends with one taplink, "make
    a goal from these meals", to a new-goal form seeded (never guessed) from the person's own intake data -- with a
    qualifying goal already active, the card stays exactly as it was.*
49. **A chart labels its own parts in place, never lets two labels collide, and never lets a long
    history become a wall of numbers** (BODY-RONDA-A-TURNOS-GRAFICOS-1, Carlos's complaint relayed
    by the desk, 11 Dec: "the chart is a mess" / "it doesn't make any sense that I put only big
    boxes there per day"). *A band, a shaded region or a callout names itself with a short word or
    two written ON the chart -- never a legend square sitting beside it, which the census found
    barely visible and easy to miss. Two axis labels (or two y-tick labels) are measured against
    each other before either is drawn; a pair that would overlap loses the less essential one
    rather than rendering on top of it. A day-offset axis never shrinks its own slot pitch below a
    legible floor to fit more points -- past that floor, the interior points merge into one wider
    slot instead (the same rule Trends' own gap chart already follows: aggregate, never shrink past
    legibility or grow the axis unbounded). Many days of history read as a compact heat-map --
    colour carries the one value that matters, a small mark carries a second category, and no cell
    carries a number -- rather than a grid of identical boxes each shouting its own digit.*

## Look
Duna family tokens (`docs/research/03`): ink #121212, hairlines, Hanken Grotesk with tabular numerals, no shadows,
light + dark. Duna family look **approved by Carlos 2026-11-06**. Body's own marks:
- product mark **#406F45** (calm green, Duna "ok") as the 8 px square / 3 px bar;
- shift bands: Noche **#3E5A73** (info blue-grey), Día amber tint **#FBE9C6** with amber bar, Descanso neutral inset.

**The personal palette (BODY-PALETA-COMPARTIDA-1, Carlos 24 Nov and 2 Dec 2026).** Body's surface and muted-text
tokens (paper #F2EADD/#1B1815, card #FBF6EE/#24201C, wash #F7F1E7/#2A2520, inset #E9E0D1/#302A24, soft
#E0D5C3/#3A332C, line #C7BAA5/#4E463C, muted #6B6358/#A99F92, light/dark) live in one file,
`body/static/paleta-personal.css`, shared byte-for-byte with Hogar under `docs/contracts/paleta-personal-v1.md` --
Body owns the file and the contract; Hogar vendors an identical copy. Ink is skeleton, not palette, and stays in
`body.css` with every accent and mark (--amber, --body, --danger, ...), each product's own. Duna's business
products (Lotes, Pedidos, ...) keep their own work-product table (diseno-unificado-v1's #F7F6F2/#171614) and never
import this file: the personal apps -- Body and Hogar -- share Duna's skeleton (type, components, motion,
assistant) with this warmer palette instead, never the business table.

**The rail is the Duna skeleton (BODY-RIEL-CALIDO-1, Carlos 7 Dec 2026).** The computer's left rail stays dark in
both themes, never following `prefers-color-scheme`/`data-theme` -- it is shared Duna shell, not product content.
Body's own rail is warm dark (`--rail` #15120F and its four `--rail-*` tokens), the personal palette's own direction,
so Body, Hogar and Finanzas Personal read as one family of personal apps rather than a neutral grey floating over a
warm page.

**The Duna door (BODY-ENTRADA-DUNA-1, Carlos 1 Dec 2026).** The three screens a person sees before sign-in --
`sin_acceso.html`, `acceso_rechazado.html` and the Cuenta-is-down page -- render Duna's shared pre-sign-in shell
(`docs/contracts` login-duna-v1, Tienda's exact design): the animated dune band, the horizontal D·DUNA mark and the
footer line. Body's own look starts after sign-in.

**The footer is a per-product slot (Main's login-duna-v1 Amendment 1, 5 Dec 2026, BODY-ENTRADA-LEMA-1).** Business
products keep the shared default there (`entrada.tagline` = "El sistema operativo de tu negocio." / "The operating
system of your business."); a personal product sets its own one-line tagline in the same slot, through its own
i18n. Body's line says what Body does for the person -- reading how the body responds, day by day -- and the
business default is never used here.

## Round process (how Carlos designs)
Mock with realistic demo data → his notes → Se mantiene / Cambia / Nuevo list → build → he tests on his phone →
follow-ups become rules here → transferable ones go to the hub.
