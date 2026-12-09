# Body app

Carlos's "human body" app, his idea, typed in Main on 2026-11-06: *"how do I connect my Garmin data metrics to an app [...]
the Garmin knows a lot of my metrics: heart rate, resting heart rate, heart rate variability, stress, exercise,
activities, movements [...] an app interface to see how my human body performs. What if I make some plans, some
adjustments, looking for different goals, health goals [...] The whole idea is that it's automatically linked with the
Garmin data."* Its name for now is **Body app**. It is for him first; he is "thinking of offering it as a Duna product
later", so build the template, not one person: goals, metrics and plans are data, never hardcoded to him.

## How this repository is worked

This repository is worked by slices dispatched from the Body orchestrator at `C:\Duna\body\dev-protocol`. The plan is
`ROADMAP.md`. The design rules are `docs/DESIGN.md`. The ledger is `DECISIONS.md`, append-only.

The Duna contracts this product builds to -- agent capabilities, the assistant UI standard, Cuenta Duna sign-in, the
household (hogar), host deploy and its sensitive-data amendment, and the shared life-coach shapes (vida) -- live as
read-only copies in `docs/contracts/`, owned by Main and copied here. Read the relevant one before building to it,
instead of a spec's restatement of it.

## Starting direction, proposed by Main and accepted 2026-11-06

* **Data, now:** the open-source `python-garminconnect` library, running locally on his PC, pulls daily figures: resting
  HR, HRV, sleep, stress, Body Battery and activities. **Carlos signs in himself and the library keeps a token. Never
  type, store or ask for his password.** It is unofficial and can break, so keep it behind one adapter module.
* **Data, as a product:** the official Garmin Connect Developer Program (Health API) needs a business application and
  Garmin's approval. Apply when the app becomes a Duna product.
* **The idea only he has:** he works rotating shifts, including nights, at Enel. His shift schedule comes by email
  (the "TURNOS <MES> A <MES>" mails from his team lead). Correlating shifts with sleep, HRV, stress and Body Battery
  shows what a night-shift week costs and how long recovery takes. Shift data reaches this app through his Personal
  assistant session (C:\Personal), never by reading his mail from here.
* **What the app does:** a daily readiness view, weekly trends, and goals with a plan (for example lower resting HR,
  better HRV, sleep before night shifts), plus a weekly check of whether the plan is working, using his own numbers.
* **Health data is sensitive:** keep it local or on Duna's own host; never in URLs or logs; no third-party analytics.
* His phone is an Android, a Samsung S25 Ultra.

## Privacy, for every session here

Never type, store, read or ask for a password; Carlos signs in himself and only the token is kept, in `BODY_HOME`
(default `~/.body-app`), outside the repo. No health figure in a URL, a log, a commit, a ledger entry or a report;
jobs print counts and dates only. No third-party analytics. Mocks and fixtures use invented demo data.

## Tests never touch real data

Every test module imports `tests/_isolate.py` first (a test once wrote fake data into the real database, 2026-11-05).
A new test module without that import is a defect.

## Structure

`body/web.py` is the app assembler only (FastAPI construction, lifespan, middleware, the shared
exception handlers, the static mount, every `include_router()` call, and `main()`) -- it holds no
route of its own (BODY-WEB-ESTRUCTURA-8). Every route lives in `body/rutas/<dominio>.py`: ajustes,
asistente, ayuda, dispositivos, garmin (the Garmin connection and its MFA state), historial, hoy,
metas, privacidad, pwa (the PWA service worker, `/sw.js`), sesion (the Cuenta Duna sign-in session),
tendencias and turnos. Shared plumbing -- the Jinja environment, the one-connection-per-request
helpers, and names two or more domains read -- lives in `body/rutas/comun.py`, which holds no route
of its own. Tests patch the module that owns a name -- `tests/test_guardia_parches.py` enforces it
(BODY-WEB-ESTRUCTURA-1).

## The gate

The gate is still the whole suite, reconciled against the same count this discover gives:

    .venv/Scripts/python.exe -m unittest discover tests -t .

pytest is not installed in `.venv` today, so `unittest` is the runner. The gate refuses to run on
anything but Python 3.12, the host's own version (BODY-GATE-PYTHON-SERVIDOR-1) -- `scripts/setup.ps1`
builds `.venv` on 3.12 for exactly that reason.

The way to RUN it (BODY-GATE-RAPIDO-1) is `scripts/gate_paralelo.py`, which runs that same
module set across concurrent `python -m unittest` subprocesses (never splitting a module) and
reconciles its own total against the discover count above. From the repository root, each group
k of G = 9 is its own foreground call:

    .venv/Scripts/python.exe scripts/gate_paralelo.py --grupo k/9

for k = 1..9 (default 6 processes; `--procesos N` to change it, never above `cpu_count() - 2`).
Group 1 holds `test_demo`, whose own ~700s to seed 90 days of data nine separate times is a
single-module floor no grouping can shrink -- expect that one call alone to run past the 600s
foreground cap. `--modulos a,b,c` re-runs a named subset (never the gate itself); `--plan` prints
the grouping and estimated wall-clock for a given N and G without running anything.

### Related tests while iterating, the full gate once before merge

This is Body's application of Main's contract `gate-changed-only-v1`
(C:\Duna\dev-protocol\contracts\gate-changed-only-v1.md, ORCH-GATE-CHANGED-ONLY-1), Carlos's own
yes, relayed by the desk: *"Yes, do it."* -- for every product. While a slice iterates, run only
the tests related to what changed, never the whole suite:

    .venv/Scripts/python.exe scripts/gate_paralelo.py --relacionados [--base <ref>]

The changed set is `git diff --name-only <base>...HEAD` (default base: `git merge-base main
HEAD`) plus uncommitted and untracked files. The selection is: every changed `tests/test_*.py`
selects itself; every test module that directly imports a changed `body/**.py` module (`import
body.x`, `from body.x import ...`, `from body import x`, scanned statically, never the
transitive closure); for `body/<...>/<stem>.py` or `scripts/<stem>.py`, also every
`tests/test_<stem>*.py`; for a changed non-Python file under `body/` (a template, a `static/`
file, an i18n json, a `.json` data file) or `docs/DESIGN.md`, every test module whose source
mentions that file's basename as a string literal -- an i18n change also selects
`tests/test_i18n_paridad.py`. A changed file outside `body/`, `tests/` and `scripts/` (other than
`docs/DESIGN.md`) is ignored by name. A changed source file whose selection is empty prints `SIN
TEST RELACIONADO: <path>` and the call exits 4 after running the rest, even if everything that
did run is green -- add a test or name the orphan in the report. Green with no orphans is exit 0;
any red is exit 1, as the gate always has been.

Once, on the final clean tree, before merge: the full gate above (the nine `--grupo k/9` calls).
Each green `--grupo k/G` call records one line in the git COMMON dir's `body-gate-verde.jsonl`
(shared by every worktree) when the tree was clean before and after; a later `--grupo k/G` call
on that same clean tree, with the same discover count, prints `YA VERDE` and exits 0 without
running (`--forzar` runs it anyway). `--estado` reports, for the current clean tree, whether every
one of some G groups is recorded green -- exit 0 means a full green gate already sits on this
tree, so a re-dispatch whose tree matches merges on that record instead of re-running the gate.

## The trunk is `main`

Slices branch from `main` and merge back to `main` with `--no-ff`.

## Tier

Tier 1 slices run in a separate read-only session with no writes and no git mutation: `deploy/` (what runs as root
on the host), the Garmin adapter
`body/garmin_adapter.py` (the only module that may import garminconnect), Garmin sign-in and token handling
`body/login.py`, where health data and the token live `body/config.py`, the SQLite schema and its migrations
`body/db.py`, the export that hands health data to another app `body/vida_export.py`, the test isolation guard
`tests/_isolate.py`, which network address the web app listens on `body/listen.py`, the import that brings
another app's shift files in `body/shift_import.py`, the client that will send anything to a model provider
`body/agente/cliente.py` (the only module that may do so, once it exists), Cuenta Duna sign-in
`body/cuenta.py`, and the identity resolver `body/identity.py` (who is signed in).

Everything else in this repository is Tier 2.
