# Body app -- host deploy (duna-prod-1)

This directory holds Body's host-deploy-v1 deploy shape: a root-owned entry script, the systemd
units it installs, and the Caddy site for `body.duna.solutions`. Nothing in this directory ran on
the host while this was built -- it was written and tested as text plus `--dry-run`. Carlos
installs the entry script himself, and every deploy waits for his go.

## One-time install (as Carlos, with sudo)

    sudo install -o root -g root -m 755 deploy/host/duna-deploy-body /usr/local/sbin/duna-deploy-body
    sudo install -o root -g root -m 440 deploy/host/duna-deploy-body.sudoers /etc/sudoers.d/duna-deploy-body
    sudo visudo -c

This assumes the repository is already checked out, owned by Carlos's own host user, at
`/srv/duna/repos/duna-body`. `duna-deploy-body` creates the `duna-body` system user and
`/srv/duna/data/body` itself the first time it runs, and never deletes that directory.

Write `/srv/duna/env/body.env` by hand (owner root, group `duna-body`, mode 0640) from
`deploy/host/body.env.example` -- that file names every variable and how to generate it; no value
is ever committed to this repository.

Before the first deploy, Caddy needs somewhere to proxy to, so copy the site once by hand (the
host's main Caddyfile imports `/etc/caddy/sites/*.caddy`, confirmed by Main, 2026-11-06):

    sudo cp deploy/host/Caddyfile.body /etc/caddy/sites/body.caddy
    sudo systemctl reload caddy

Every later `deploy` installs/updates `Caddyfile.body` itself, so this copy is only needed once.

## Running it

    sudo -n /usr/local/sbin/duna-deploy-body status
    sudo -n /usr/local/sbin/duna-deploy-body deploy --dry-run
    sudo -n /usr/local/sbin/duna-deploy-body deploy

`deploy --dry-run` prints the exact command sequence and runs none of it -- no git, no systemctl,
no network. A real `deploy` pulls the repository as its own owner, then hands off (`exec`) to
`deploy/host/body-deploy.sh`, which builds the venv and installs the systemd units and the Caddy
site as root. After restarting the web service it checks `http://127.0.0.1:8770/healthz` (added by
BODY-CUENTA-RP-1); on any failure it rolls back to the commit that was deployed before the pull,
reinstalls, restarts, and exits non-zero naming the step that failed.

`body-pull.service` runs only the Garmin pull, not the shift import: shift files reach the host
through an uploader that is not built yet (BODY-SHIFT-UPLOAD-1).

## Self-updating wrapper (BODY-HOST-AUTOACTUALIZAR-1)

The wrapper updates itself on every `deploy`, right after the pull: it compares the freshly pulled
`deploy/host/duna-deploy-body` and `deploy/host/duna-deploy-body.sudoers` against what is installed
at `/usr/local/sbin/duna-deploy-body` and `/etc/sudoers.d/duna-deploy-body`. When both already
match, it prints `entry script: up to date` and goes straight on to `body-deploy.sh` as before.
When either changed, it validates the candidate sudoers file (exactly one
`<user> ALL=(root) NOPASSWD: /usr/local/sbin/duna-deploy-body` line) and runs `visudo -cf` on it --
either check failing refuses, with nothing installed. Otherwise it prints a diff of each changed
file, backs up the currently installed copies to `/usr/local/sbin/duna-deploy-body.prev` and
`/etc/sudoers.d/.duna-deploy-body.prev` (the leading dot keeps sudo from ever reading the backup as
a live rule), installs the new copies (mode 0755 for the script, 0440 for the sudoers rule), then
re-execs itself so the rest of that `deploy` runs under the new wrapper. This is the same mechanism
Lotes and Lugares already run.

`deploy --dry-run` shows the same plan without installing anything (`dry-run: entry script: up to
date`, or the diffs and `dry-run: sudoers check: would pass|would FAIL: <reason>`). If a bad
sudoers file ever ends up installed, `rollback-script` restores both files from their `.prev`
backups:

    sudo -n /usr/local/sbin/duna-deploy-body rollback-script

No hand reinstall is needed any more, for this or any later change to the wrapper: the very first
`deploy` after this change still runs under the OLD wrapper, so `body-deploy.sh` itself installs the
new wrapper and sudoers rule (through this same mechanism, as root, with no re-exec) before doing
anything else.

## Pull now (BODY-SYNC-VIVO-TIMER-1)

A relayed "pull now" uses the `pull` verb on `duna-deploy-body`. The wrapper updates itself on every
`deploy` (see "Self-updating wrapper" above), so no hand reinstall is needed to pick up this verb --
the first `deploy` after this change installed it through `body-deploy.sh`.

As Carlos himself or an orchestrator relaying his own go:

    sudo -n /usr/local/sbin/duna-deploy-body pull

This runs today's full Garmin pull right now -- `body-pull.service`, the exact job
`body-pull.timer` already runs at 09:30 America/Bogota, today plus its own healing window -- waits
for it to finish, then prints that run's own journal lines (`journalctl -u body-pull`, counts and
dates only, the job's own print lines) and exits with the service's own exit status.

### The on-demand sweep's own ceiling

`body-pull-hoy.timer` sweeps today alone for every connected person every 3 minutes
(`body-pull-hoy.service`, `python -m body.pull --hoy`) -- BODY-PULL-TURNO-1 first widened it from
every 30 minutes to every 10 so a person whose night still has not arrived could be looked at more
often; BODY-SUENO-SONDEO-1-TIMER narrows the timer itself to every 3 minutes and moves every
cadence into one versioned table in code (`CADENCIA_HOY`), on the desk's own measured yes that
Body's own hop from a landed night to Hoy's own card was running above 5 minutes at the old rate.
A tick that pulls nobody makes no Garmin call, so the faster tick alone never raises anyone's
steady rate. Each person's own daytime window still starts at their own `inicio_dia`
(`body/pull.py`, a wake time this person's own history predicts, clamped to 03:00-06:00) through
23:00 -- 17 to 20 hours depending on the person, never the fixed 06:00-23:00 alone -- still
enforced in code, not by the timer, so one timer safely covers several zones and wake times.
Inside that window, with today's sleep_session still missing: the first 90 minutes after
`inicio_dia` (`CADENCIA_HOY["denso_ventana_min"]`) pull one person every 3 minutes
(`CADENCIA_HOY["denso_min"]`); the rest of the 3 hours after `inicio_dia`
(`CADENCIA_HOY["urgente_ventana_h"]`) every 10 minutes (`CADENCIA_HOY["urgente_min"]`, the old
rate). Past that window, or once the night has landed -- which ends the dense phase AT ONCE, so a
normal morning adds only a few pulls -- every 30 minutes (`CADENCIA_HOY["estable_min"]`), same as
before BODY-PULL-TURNO-1. Worst case (the night missing for the whole 3-hour window, every single
day): the dense phase lands at most 30 times (90 / 3), the urgent phase up to 9 more (90 / 10),
and the steady rate up to 34 more over the rest of a 20-hour window ((1200 - 180) / 30), for at
most **73 "today"-pulls a day per person** -- against 52 at the old 10-minute-timer rate. The
live, in-app trigger (`pull_hoy_ahora`, BODY-SYNC-VIVO-2) can still also fire inside that window,
at most once every 15 minutes (`ESPACIO_MIN_HOY`, unchanged by this slice) -- both write the SAME
`garmin_cuenta.ultimo_intento_en` column, so an on-demand pull still resets the sweep's own clock
for that person, same as before this slice. Each "today"-pull makes 7 Garmin calls (the 6 feeds
`garmin_adapter.fetch_day` reads, plus one read of the watch's own last-sync instant), and a
person inside a recorded backoff (2 hours after a 429, 15 minutes after a 5xx) makes none of them
until it expires -- so the sweep's own ceiling is ~73 x 7 = **~511 Garmin calls a day per person**
in the worst case, against 364 before this slice; the daytime window, the three-phase cadence and
any backoff together keep the practical count well under, and once the night lands the dense
phase ends at once, so the vast majority of mornings never see more than a handful of extra
pulls.

## Off-host backup (BODY-HOST-BACKUP-1)

A daily timer runs `duna-deploy-body backup`, which execs `deploy/host/body-backup.sh` (no pull):
it takes a consistent copy of the database (`sqlite3.Connection.backup()`, never a plain file
copy), encrypts it with `age` to the public key in `BODY_BACKUP_AGE_RECIPIENT`, uploads it to the
`duna-respaldo` R2 bucket under `body/` with `curl --aws-sigv4`, and deletes every local plaintext
and encrypted copy (the plaintext deletion is in a `trap`, so it runs even on failure). R2
credentials reach `curl` only through its `-K -` stdin config, never as a command argument.

    sudo -n /usr/local/sbin/duna-deploy-body backup --dry-run
    sudo -n /usr/local/sbin/duna-deploy-body backup

If the host is missing the `age` CLI, `backup` refuses and names the exact command to run once:
`sudo apt install age` (same for `curl`, which Ubuntu 24.04 ships at 8.x with `--aws-sigv4` built in).

`status` reports every job's own outcome, not just whether its timer is active -- derived from the
same `TIMERS` array `body-deploy.sh` installs/enables from (BODY-STATUS-PULL-HOY-1), so a job added
there later needs no edit here: `<unit> last run: <timestamp or never>`, and, once a job has run at
least once, `<unit> last result: success` or `<unit> last result: FAILED (<Result>, exit <N>)`.

Each job also has a staleness bound, read next to `TIMERS` in `body-deploy.sh`'s own
`JOB_BOUND_MIN` table: `body-pull.service` and `body-backup.service` 26h (their daily timers,
`Persistent=true`), `body-pull-hoy.service` 75 min (every 30 min, `Persistent=false`, up to 2 min
random delay), `body-backfill.service` 30 min (every 10 min after boot). When a job's last run is
older than its bound, or it has never run while its timer is active, `status` prints `<unit>
STALE: last run <N> min ago, bound <M> min` (or `last run never` when there is no run to age). A
unit with no bound configured prints `<unit>: no bound configured` instead of being silently
skipped. `status` exits 3 when any job is FAILED or STALE -- not scoped to backup alone any
more -- so a failing or dead-looking job cannot read as healthy. To see why a job
failed, read its journal: `journalctl -u body-backup.service -n 50 --no-pager`. The script prints
the object key and size on success (`body/body-<stamp>.sqlite.age size=<bytes>`); a run with no such
line in the journal did not upload. A failed upload now shows R2's own error reply (curl
`--fail-with-body`), including its `<Code>`/`<Message>`, e.g. `InvalidArgument`,
`SignatureDoesNotMatch`, `AccessDenied` or `NoSuchBucket` -- usually one of the `BODY_R2_*` env
values: `InvalidArgument` on the credential often means an API token was pasted where the R2 access
key ID belongs (a Cloudflare API token is a different length and shape than an R2 access key ID).

**Retention is a hand step, not code**: in the Cloudflare R2 dashboard, add a lifecycle rule on
bucket `duna-respaldo`, prefix `body/`, that deletes objects after 30 days.

**Restore check, once at the first deploy, on Carlos's PC** (where the `age` private key lives,
never on the server):

    # install age for Windows once: winget install FiloSottile.age
    # download the newest body/*.age object from the R2 dashboard, then:
    age -d -i duna-backup.key -o restore.sqlite <file>.age
    .venv\Scripts\python.exe -m body.backup check restore.sqlite
    # expect: ok, a table count, and per-table row counts -- never a value from any row
    del restore.sqlite

## Importar desde el PC (una vez) (BODY-MUDANZA-HOST-VERBO-1)

Moves one person's Body data from the PC's own `body.db` into this host, using the tool
BODY-MUDANZA-HERRAMIENTA-1 built (`python -m body.mudanza importar`). The snapshot travels by
`scp` over the same SSH access used for every other admin task here -- never `age`: its private
half lives on the PC, not on this host, so the host could never decrypt it. The wrapper already
carries these verbs -- it updates itself on every `deploy` (see "Self-updating wrapper" above), so
no hand reinstall is needed first. Carlos runs each step himself, in order:

1. On the PC, take a consistent snapshot (never the live file itself), then copy it to the host:

       .venv\Scripts\python.exe -m body.backup snapshot --out pc-snapshot.sqlite
       scp pc-snapshot.sqlite <host-user>@<host>:<staging-path>

2. Find the destination `sub` -- `personas` prints only a `cuenta_sub`, a display name and a
   first-consent date, never a health figure:

       sudo -n /usr/local/sbin/duna-deploy-body personas

3. Dry run -- prints the tool's per-table counts, writes nothing:

       sudo -n /usr/local/sbin/duna-deploy-body importar-pc --cuenta-sub <sub> --archivo <staging-path>

4. Apply -- takes a host backup first (the rollback point, printed, never uploaded), stops
   `body-pull.timer` and `body-backfill.timer` for the window, runs the import as `duna-body`,
   then restarts the timers and deletes the uploaded file, whether it succeeds or fails:

       sudo -n /usr/local/sbin/duna-deploy-body importar-pc --cuenta-sub <sub> --archivo <staging-path> --apply

5. Check the hosted app is healthy:

       curl -fsS https://body.duna.solutions/healthz

6. Reconnect Garmin on the hosted page -- the Garmin token never travels with the import
   (BODY-GARMIN-HOST-1): sign in again at `https://body.duna.solutions/garmin/conectar`.

**Rollback**: if step 5 fails, the timers are already restarted and the failure names the rollback
snapshot's path, printed just before the import ran. There is no restore command yet -- that is a
followup this slice did not build, not an oversight to paper over. Until one exists, restoring it
is a hand procedure: stop `body-web.service`, `body-pull.timer` and `body-backfill.timer`, copy
the rollback snapshot over `/srv/duna/data/body/body.db` as root, fix its ownership
(`duna-body:duna-body`) and mode (`0600`), then start the services again.

## Garmin connected to the wrong person (BODY-GARMIN-PERSONA-1)

A hosted Garmin connection can end up attached to a person row the Cuenta sign-in key no longer
reaches -- for instance, a web session minted before a sub moved. Two verbs exist to see and fix
this; the wrapper already carries both (see "Self-updating wrapper" above), so no hand reinstall
is needed first.

**Diagnostic -- counts only, never a `cuenta_sub`, a name or a figure:**

    sudo -n /usr/local/sbin/duna-deploy-body diagnostico-personas

One line per person row: whether it has a `cuenta_sub` and a real display name, whether Garmin is
connected and since when, how many of the last 14 days and of all time have a stored Garmin value,
the most recent such day, how many rows this person has typed by hand, and how many device keys
and live sessions they hold. A person with Garmin connected but no `cuenta_sub` is the shape this
slice exists to find.

**Repair -- moves one person's hosted Garmin connection and every Garmin-written row to another
person, day by day; a day the destination already has Garmin data for is skipped whole, never
merged or overwritten. Dry run by default:**

    sudo -n /usr/local/sbin/duna-deploy-body relinkar-garmin --desde <id> --hacia <id>

This refuses outright, writing nothing, if the two ids are equal or either does not exist, if the
destination has no `cuenta_sub`, if the source has one (it would be a second real person's own
sign-in, not a stray connection), if the destination already has its own Garmin connection, or if
the source has any row it looks like a person typed by hand -- named with its own count, e.g. a
manual activity, a goal, a shift, a check-in. Merging two real people's data is the one
irreversible mistake this tool exists to prevent, so it never guesses past that refusal.

**Apply -- this is Carlos's own go, never run on an orchestrator's or an agent's say alone.** It
takes the existing off-host backup first (`body-backup.sh`, the same job the daily timer runs) and
refuses to run the move at all if that backup fails; the move itself runs in one database
transaction, so a failure partway rolls back everything, not just the row it failed on:

    sudo -n /usr/local/sbin/duna-deploy-body relinkar-garmin --desde <id> --hacia <id> --apply

The source person's row, sessions, consents and device keys are never deleted -- only the Garmin
connection and the Garmin-written rows move. Recovery and shift heart-rate figures derived from the
moved activities are recomputed for the destination afterwards; the source's own already-computed
derived rows that are left behind are reported, not touched -- except a `recuperacion_actividad` row
tied to an activity that just moved, which cannot be left behind (its own foreign key points at that
activity) and is removed as a counted exception rather than silently kept or left dangling.

## Coverage -- what is actually stored (BODY-HISTORIA-MINUTO-2)

Read-only: no write, no migration, no network, no Garmin call -- never stops a timer, never takes
a backup. Prints counts and dates only, one block per stream (intraday heart rate and stress by
source, the sleep payload's five per-minute keys, the body-battery feed's own array, and the
keeper's own 130-day gap check), never a health figure:

    sudo -n /usr/local/sbin/duna-deploy-body cobertura --cuenta-sub <sub>
    sudo -n /usr/local/sbin/duna-deploy-body cobertura --cuenta-sub <sub> --json

**The standing deploy go's own expiry (ruling 3)** -- Carlos's standing go for Body holds "until
someone other than me uses Body"; `personas --conteo` measures exactly that, read-only, as two
counts only, never a `cuenta_sub`, a name or an email:

    sudo -n /usr/local/sbin/duna-deploy-body personas --conteo

## Host facts, confirmed by Main (2026-11-06)

* the host is Ubuntu 24.04.4, so `python3` is 3.12
* the main Caddyfile imports `/etc/caddy/sites/*.caddy` -- the `.caddy` suffix is required
* the Caddy site is installed the way Lugares and Pagos do it (`install_caddy_site_if_changed`
  in `body-deploy.sh`): only if changed, the previous file kept as a `.bak`, restored (no reload)
  if `caddy validate` fails
* the repository owner is read at runtime with `stat -c %U`, never hardcoded
* `duna-body` is a system user created with its own group (`useradd --system --user-group ...`)
* `/srv/duna` itself is `duna:duna` mode 750, so `duna-body` cannot traverse into it by default;
  `body-deploy.sh` checks this before starting any unit and grants traverse-only access itself
  (`setfacl -m u:duna-body:x /srv/duna`, never recursive, never read or write) if the check fails,
  then checks again -- idempotent, and it stops naming the exact command if `setfacl` is missing
  or the grant still doesn't take

Ubuntu ships `python3-venv` separately from `python3`, so if the venv build step refuses with
"python3-venv is missing", run once, by hand:

    sudo apt install python3-venv

`deploy` checks for this itself and names the exact command if it's missing; it does not try a
second way to build the venv.

## What installs where

| File | Installed to | By |
| --- | --- | --- |
| `duna-deploy-body` | `/usr/local/sbin/duna-deploy-body` | Carlos, by hand, once; itself on every later `deploy` |
| `duna-deploy-body.sudoers` | `/etc/sudoers.d/duna-deploy-body` | Carlos, by hand, once; itself on every later `deploy` |
| `body-deploy.sh` | stays in the checkout | execed by `duna-deploy-body` |
| `body-web.service` | `/etc/systemd/system/body-web.service` | `body-deploy.sh` |
| `body-pull.service`, `body-pull.timer` | `/etc/systemd/system/` | `body-deploy.sh` |
| `body-backup.service`, `body-backup.timer` | `/etc/systemd/system/` | `body-deploy.sh` |
| `Caddyfile.body` | `/etc/caddy/sites/body.caddy` | `body-deploy.sh` (and Carlos, once, above) |

## Layout on the host

* `/srv/duna/repos/duna-body` -- the checkout, owned by Carlos's own host user. `.venv` lives
  inside it; the host is the only place `pip install` runs, and it always runs as that owner, not
  as root.
* `/srv/duna/data/body` (`BODY_HOME`) -- owned by the `duna-body` system user, mode 0700. The web
  and pull services run as that same user and only read the checkout. The weekly vida-v1 export
  (BODY-DISPOSITIVO-1) is no longer a host timer: it is built on demand, per person, by
  `GET /api/vida/semana`, so a leftover `body-vida.service`/`.timer` from an earlier deploy is
  stopped, disabled and removed by `body-deploy.sh` instead of installed.
* `/srv/duna/data/body/backup-tmp` -- scratch directory for `body-backup.sh`, mode 0700, owned by
  `duna-body`; it never holds anything once a backup run finishes (both the plaintext and the
  encrypted copy are deleted locally after the upload).
* `/srv/duna/env/body.env` -- root:duna-body, mode 0640, written by Carlos from
  `body.env.example`.
* The web service listens on `127.0.0.1:8770` only; Caddy is the only way in, over HTTPS, at
  `body.duna.solutions`. The back-channel path `/login/cuenta/logout-token` answers 404 at the
  Caddy layer too, so it is reachable only on loopback (where Cuenta Duna calls it).
