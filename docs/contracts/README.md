# Duna contracts, read-only copies

Eleven of these twelve files are read-only copies of contracts Main (the main orchestrator) owns at
`C:\Duna\dev-protocol\contracts\` (two of them, `hogar-v1.md` and `vida-v1.md`, say so themselves at FORK-1). **Main owns
the source. A change is made there and copied here (`BODY-CONTRATOS-1`'s copy step: `shutil.copyfile` per file, verified
byte for byte by sha256). Never edit a file in this directory directly** -- edit the source and re-copy.

The twelfth, `paleta-personal-v1.md`, is the exception: it is **Body-owned**, not a copy of Main's -- Body is the
source, and Hogar vendors a byte-identical copy of the CSS file it describes. See its own first lines.

Workers rooted in this repository read the relevant contract here before building to it, instead of relying on a spec's
restatement of it.

| File | What Body implements from it | sha256 |
|---|---|---|
| `admin-plane-v1.md` | Copy of Main's: the bearer-token admin plane transport, auth and per-outcome status/body shapes `body/rutas/admin_uso.py`'s `GET /admin/usage/daily` follows. | `8554f3ccc194bc65e91531b89319a2d573ec3c144c9f414eade39246197e7162` |
| `admin-plane-v1-amendment-usage.md` | Copy of Main's: the `GET /admin/usage/daily` shape every Duna product serves, which `body/rutas/admin_uso.py` implements so the console's «Consumo de IA» can read Body. | `d1c69154c9543646e3ff19387e685fe540b9921037fafe7054039a628ae34301` |
| `agent-capabilities-v1.md` | The capability and write-confirmation rules behind Body's assistant: server-side proposals, confirm-in-chat before a write, the capability-tier vocabulary; now including AMENDMENT 8 (the parity floor), item 3 of which this slice builds. | `8e94d6f8521058a48652753eed724e917839dc0037bf0c9144cfa8b22ac26732` |
| `agent-ui-v1.md` | The standard assistant UI (six rules) that `BODY-ASISTENTE-PANEL-1` built the assistant panel to, on every screen. | `bb40b06e3d171d62031c16b2e0173a94e8dd1279fcf64a857ba4bb63e690c9da` |
| `cuenta-duna-v1.md` | Sign-in through Cuenta Duna (`body/cuenta.py`) and who-is-signed-in (`body/identity.py`): identity is Cuenta's, authorization stays local to Body. | `7657ffeba2803d9a36a0e2537c56cf33615d47e68d9a75375f74deb83e1b29b4` |
| `hogar-v1.md` | Household plans and goals: Body reads the hogar claim from Cuenta sign-in (or the service API) once it has a Cuenta client, and keeps health figures private within the household unless a person shares one. | `54f74c133df0665328db3e4f54f871fa5819e93c94892d37dba615017c59233d` |
| `host-deploy-v1.md` | How Body's own `deploy/` scripts reach `duna-prod-1` over SSH: root-owned scripts, `sudo` without a password only for them. | `19ecacf85d340414c301c204b76441b82cbcf76a9431cc845da31c910b989813` |
| `host-deploy-v1-amendment-sensitive-data.md` | Body is the amendment's first case: health data kept in a SQLite file on the host (not Neon), never in a log/URL/hub item/worker report, with consent, export and delete at sign-in. | `902de086f0930a4beec5ec67260f085c855291dd02d18be0a567710ab40139e8` |
| `modelos-ia-v1.md` | Duna's one set of AI models every assistant uses: Body's code defaults for all three providers (`claude-sonnet-5-5`, `gpt-6.1-sol`, `gemini-3.8-flash`), its dated prices in `precio_modelo`, and the host env example naming the standard. | `77422651a7d0e1704ea6d854740273ee0fbc603bc8375b36831637088ece0862` |
| `paleta-personal-v1.md` | **Body-owned.** The warm personal-palette surface tokens Body and Hogar share, `body/static/paleta-personal.css` -- Hogar vendors a byte-identical copy. | `ce98ac0569302b533dbdfe2899590b5538b21177c902ce6ad04d3d601e4b4ccf` |
| `tutoriales-v1.md` | The task census `tutoriales/catalogo.json` (chapters and tasks from Body's real routes and assistant tools) and the seeded demo tenant `python -m body.demo` that a recording can drive, per section 8 steps 1-2. | `11d44b94eaae10147aabe654aaa4611f4ee38b4bbd57c2d9ad6b093d52a63865` |
| `vida-v1.md` | The shared life-coach shapes (Event, Metric, Goal, `goal_check`) that Body's own `body/db.py` and weekly check adopted, with `body.*` namespaced metric keys and Garmin as a `source`. | `ff3354e1e10c4987570825fb41e60ac3f22fe76771998f884086e7b4a60dac7b` |
