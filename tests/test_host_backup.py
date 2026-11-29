"""Off-host backup (BODY-HOST-BACKUP-1): text-level checks on the shell side, mirroring
test_host_deploy.py's style. Most of this module never executes a .sh file or the entry script;
StatusArmExecutionTest (BODY-STATUS-PULL-HOY-1) is the exception -- it runs the entry script's
own `status)` arm text as a standalone bash script with systemctl/stat/runuser/git stubbed on
PATH, the same technique test_host_autoactualizar.py uses for the self-update helper, never the
real entry script (which needs EUID 0) and never a real systemd."""
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

ROOT = Path(__file__).resolve().parent.parent
HOST_DIR = ROOT / "deploy" / "host"

ENTRY = HOST_DIR / "duna-deploy-body"
DEPLOY = HOST_DIR / "body-deploy.sh"
BACKUP = HOST_DIR / "body-backup.sh"
BACKUP_UNIT = HOST_DIR / "body-backup.service"
BACKUP_TIMER = HOST_DIR / "body-backup.timer"
README = HOST_DIR / "README.md"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


class EntryAllowlistTest(unittest.TestCase):
    def setUp(self):
        self.text = _read(ENTRY)

    def test_usage_lists_backup_with_dry_run(self):
        self.assertIn("backup [--dry-run]", self.text)

    def test_backup_case_present(self):
        self.assertRegex(self.text, r"\n\s*backup\)\n")

    def test_backup_execs_body_backup_script(self):
        self.assertIn('PRODUCT_BACKUP_SCRIPT="$REPO_DIR/deploy/host/body-backup.sh"', self.text)
        self.assertIn('exec /bin/bash "$PRODUCT_BACKUP_SCRIPT"', self.text)
        self.assertIn('exec /bin/bash "$PRODUCT_BACKUP_SCRIPT" --dry-run', self.text)

    def test_backup_never_pulls(self):
        backup_exec_idx = self.text.index('exec /bin/bash "$PRODUCT_BACKUP_SCRIPT"')
        pull_idx = self.text.index("pull --ff-only")
        self.assertLess(backup_exec_idx, pull_idx)

    def test_status_includes_backup_timer_and_last_run(self):
        self.assertIn("ExecMainExitTimestamp", self.text)
        status_idx = self.text.index("status)")
        deploy_idx = self.text.index("deploy)", status_idx)
        status_body = self.text[status_idx:deploy_idx]
        self.assertIn("source", status_body)
        self.assertIn("TIMERS", status_body)
        deploy_text = _read(DEPLOY)
        self.assertIn("body-backup.timer", deploy_text)

    def test_no_carlos_hardcoded(self):
        self.assertNotIn("carlos", self.text.lower())


class BackupScriptBasicsTest(unittest.TestCase):
    def setUp(self):
        self.text = _read(BACKUP)

    def test_euid_check_before_anything_else(self):
        set_idx = self.text.index("set -Eeuo pipefail")
        euid_idx = self.text.index("EUID")
        self.assertGreater(euid_idx, set_idx)

    def test_path_reset_present(self):
        self.assertIn('PATH="/usr/sbin:/usr/bin:/sbin:/bin"', self.text)

    def test_age_refusal_names_apt_install(self):
        self.assertIn("age is missing: run once on the host: sudo apt install age", self.text)

    def test_run_helper_defined(self):
        self.assertIn("run()", self.text.replace(" ", ""))

    def test_no_carlos_hardcoded(self):
        self.assertNotIn("carlos", self.text.lower())


class EnvParsingNeverSourcesTest(unittest.TestCase):
    def setUp(self):
        self.text = _read(BACKUP)

    def test_never_sources_or_cats_the_env_file(self):
        for lineno, line in enumerate(self.text.splitlines(), start=1):
            if "ENV_FILE" in line or "body.env" in line:
                self.assertNotRegex(
                    line, r"(^|[;&|]|\s)source\s", f"line {lineno} sources the env file: {line}"
                )
                self.assertNotRegex(
                    line, r"(^|[;&|]|\s)\.\s+\$?ENV_FILE", f"line {lineno} dot-sources the env file: {line}"
                )
                self.assertNotIn("cat ", line, f"line {lineno} cats the env file: {line}")

    def test_never_echoes_a_secret_named_variable(self):
        forbidden = re.compile(
            r"\b(echo|printf)\b[^\n]*\$\{?(access_key|secret_key|recipient|BODY_R2_ACCESS_KEY_ID|BODY_R2_SECRET_ACCESS_KEY)\b"
        )
        for lineno, line in enumerate(self.text.splitlines(), start=1):
            if "printf 'user = " in line:
                continue  # the one place a value is used, piped straight into curl's stdin, never echoed
            self.assertNotRegex(line, forbidden, f"line {lineno} echoes a secret-named variable: {line}")


class CredentialsOnlyViaCurlConfigTest(unittest.TestCase):
    def setUp(self):
        self.text = _read(BACKUP)

    def test_curl_uses_dash_k_dash(self):
        self.assertIn("-K -", self.text)

    def test_no_secret_variable_as_curl_argument(self):
        for lineno, line in enumerate(self.text.splitlines(), start=1):
            if "curl" in line:
                self.assertNotIn("$access_key", line, f"line {lineno}: secret in curl argv: {line}")
                self.assertNotIn("$secret_key", line, f"line {lineno}: secret in curl argv: {line}")

    def test_aws_sigv4_present(self):
        self.assertIn("--aws-sigv4", self.text)
        self.assertIn("aws:amz:auto:s3", self.text)

    def test_curl_runs_quiet_with_errors_shown(self):
        curl_invocations = [
            line for line in self.text.splitlines() if "--aws-sigv4" in line
        ]
        self.assertEqual(len(curl_invocations), 2, "expected the real and dry-run curl lines")
        for line in curl_invocations:
            self.assertIn("-sS", line, f"curl missing -sS: {line}")

    def test_dry_run_line_also_shows_dash_s_dash_s(self):
        dry_run_line = next(
            line for line in self.text.splitlines() if "echo \"printf" in line
        )
        self.assertIn("-sS", dry_run_line)


class PlaintextDeletionTrapTest(unittest.TestCase):
    def test_trap_removes_plain_file(self):
        text = _read(BACKUP)
        func_idx = text.index("cleanup_plain() {")
        func_end = text.index("\n}\n", func_idx)
        body = text[func_idx:func_end]
        self.assertIn("rm -f", body)
        self.assertIn("$plain_file", body)
        trap_idx = text.index("trap cleanup_plain EXIT")
        self.assertGreater(trap_idx, func_idx)

    def test_trap_also_removes_the_encrypted_copy(self):
        text = _read(BACKUP)
        func_idx = text.index("cleanup_plain() {")
        func_end = text.index("\n}\n", func_idx)
        body = text[func_idx:func_end]
        self.assertIn("$enc_file", body)


class EnvValueQuoteStrippingTest(unittest.TestCase):
    def test_read_env_var_strips_one_pair_of_surrounding_quotes(self):
        text = _read(BACKUP)
        func_idx = text.index("read_env_var() {")
        func_end = text.index("\n}\n", func_idx)
        body = text[func_idx:func_end]
        self.assertIn('"$value" == \\"*\\"', body)
        self.assertIn("\"$value\" == \\'*\\'", body)
        self.assertNotIn("echo", body)
        self.assertNotIn("printf '%s\\n' \"$value\"", body)


class SnapshotRunsWithRepoCwdTest(unittest.TestCase):
    def test_snapshot_call_sets_cwd_to_repo_dir(self):
        text = _read(BACKUP)
        snapshot_idx = text.index("-m body.backup snapshot")
        preceding = text[max(0, snapshot_idx - 200):snapshot_idx]
        self.assertIn('env -C "$REPO_DIR"', preceding)


class DeployInstallsBackupUnitsTest(unittest.TestCase):
    def setUp(self):
        self.text = _read(DEPLOY)

    def test_units_array_includes_backup(self):
        self.assertIn("body-backup.service", self.text)
        self.assertIn("body-backup.timer", self.text)

    def test_enable_line_includes_backup_timer(self):
        matches = re.findall(r"systemctl enable[^\n]*", self.text)
        self.assertTrue(matches, "no systemctl enable line found")
        self.assertTrue(any("body-backup.timer" in m or "TIMERS" in m for m in matches))


class BackupUnitsTest(unittest.TestCase):
    def test_service_is_oneshot_root(self):
        text = _read(BACKUP_UNIT)
        self.assertIn("Type=oneshot", text)
        self.assertIn("User=root", text)
        self.assertIn("ExecStart=/usr/local/sbin/duna-deploy-body backup", text)

    def test_timer_daily_0330_bogota(self):
        text = _read(BACKUP_TIMER)
        self.assertIn("OnCalendar=*-*-* 03:30:00 America/Bogota", text)
        self.assertIn("Persistent=true", text)


class ExecBitAndLineEndingTest(unittest.TestCase):
    def test_backup_script_executable_in_index(self):
        out = subprocess.run(
            ["git", "ls-files", "-s", "deploy/host/body-backup.sh"],
            cwd=ROOT, capture_output=True, text=True, check=True,
        ).stdout
        self.assertTrue(out.strip(), "body-backup.sh not tracked")
        mode = out.split()[0]
        self.assertEqual(mode, "100755", "body-backup.sh is not executable in the index")

    def test_new_host_files_are_lf(self):
        for path in (BACKUP, BACKUP_UNIT, BACKUP_TIMER):
            raw = path.read_bytes()
            self.assertNotIn(b"\r\n", raw, f"{path.name} has CRLF line endings")


class StatusReportsJobOutcomeTest(unittest.TestCase):
    """BODY-HOST-BACKUP-ESTADO-1 ruling 1/2: status names each job's own result. Extended by
    BODY-STATUS-PULL-HOY-1: exit 3 now covers every TIMERS job's FAILED or STALE, not backup
    alone."""

    def setUp(self):
        self.text = _read(ENTRY)
        status_idx = self.text.index("status)")
        deploy_idx = self.text.index("deploy)", status_idx)
        self.body = self.text[status_idx:deploy_idx]

    def test_loops_derive_job_units_from_timers(self):
        """BODY-STATUS-PULL-HOY-1 ruling 1: no hand-written job list -- the job loop derives
        each job's .service name from TIMERS, the same array the active-state loop above it
        reads, so a timer added there later is covered with no edit here."""
        self.assertIn('for timer_unit in "${TIMERS[@]}"; do', self.body)
        self.assertIn('job_unit="${timer_unit%.timer}.service"', self.body)
        self.assertNotIn("for job_unit in body-backup.service", self.body)

    def test_prints_last_run_line_for_every_job(self):
        self.assertIn('echo "$job_unit last run: ${job_last_run:-never}"', self.body)

    def test_prints_success_and_failed_lines(self):
        self.assertIn('echo "$job_unit last result: success"', self.body)
        self.assertIn(
            'echo "$job_unit last result: FAILED (${job_result}, exit ${job_exit_status})"',
            self.body,
        )

    def test_reads_result_and_exec_main_status(self):
        self.assertIn('systemctl show -p Result --value "$job_unit"', self.body)
        self.assertIn('systemctl show -p ExecMainStatus --value "$job_unit"', self.body)

    def test_exit_code_three_applies_to_any_failed_job_not_just_backup(self):
        """BODY-STATUS-PULL-HOY-1 ruling 4: FAILED sets status_exit=3 for any job -- the
        body-backup-only guard this used to check for is gone."""
        fail_echo_idx = self.body.index('echo "$job_unit last result: FAILED')
        after_fail_echo = self.body[fail_echo_idx:fail_echo_idx + 200]
        self.assertRegex(after_fail_echo, r'FAILED[^\n]*\)"\s*\n\s*status_exit=3')
        self.assertNotIn("body-backup.service", after_fail_echo)

    def test_never_run_job_prints_no_result_line(self):
        never_guard_idx = self.body.index('if [[ -n "$job_last_run" ]]; then')
        before_guard = self.body[:never_guard_idx]
        self.assertIn('echo "$job_unit last run: ${job_last_run:-never}"', before_guard)
        self.assertNotIn("last result", before_guard)

    def test_exits_with_status_exit_variable(self):
        self.assertIn("status_exit=0", self.body)
        self.assertIn('exit "$status_exit"', self.body)

    def test_data_dir_line_still_prints_before_exit(self):
        data_dir_idx = self.body.index('echo "data dir:')
        exit_idx = self.body.rindex('exit "$status_exit"')
        self.assertLess(data_dir_idx, exit_idx)

    def test_bound_missing_prints_a_line_never_silently_skipped(self):
        """BODY-STATUS-PULL-HOY-1 ruling 2: a unit with no bound prints a line saying so."""
        self.assertIn('echo "$job_unit: no bound configured"', self.body)

    def test_stale_line_format_for_an_old_run(self):
        """BODY-STATUS-PULL-HOY-1 ruling 3."""
        self.assertIn(
            'echo "$job_unit STALE: last run $age_min min ago, bound $bound_min min"',
            self.body,
        )
        self.assertIn("status_exit=3", self.body)

    def test_stale_line_for_a_job_never_run_while_its_timer_is_active(self):
        """BODY-STATUS-PULL-HOY-1 ruling 3: never ran since boot, timer active -- read from the
        timer_state captured in the active-state loop above, never guessed."""
        self.assertIn(
            'echo "$job_unit STALE: last run never, bound $bound_min min"',
            self.body,
        )
        self.assertIn('"${timer_state[$timer_unit]:-}" == "active"', self.body)

    def test_bound_read_from_job_bound_min_table(self):
        self.assertIn('bound_min="${JOB_BOUND_MIN[$job_unit]:-}"', self.body)

    def test_age_computed_from_systemctl_timestamp_never_guessed(self):
        self.assertIn('now_epoch="$(date -u +%s)"', self.body)
        self.assertIn('last_epoch="$(date -u -d "$job_last_run" +%s', self.body)
        self.assertIn("age_min=$(( (now_epoch - last_epoch) / 60 ))", self.body)

    def test_no_person_sub_or_health_figure_in_the_status_arm(self):
        self.assertNotIn("cuenta_sub", self.body)
        self.assertNotIn("carlos", self.body.lower())


class JobBoundTableTest(unittest.TestCase):
    """BODY-STATUS-PULL-HOY-1 ruling 2: one bound per TIMERS job, as data, next to TIMERS in
    body-deploy.sh, with a one-line reason per value."""

    def setUp(self):
        self.text = _read(DEPLOY)
        timers_idx = self.text.index("TIMERS=(")
        bound_idx = self.text.index("declare -A JOB_BOUND_MIN", timers_idx)
        close_idx = self.text.index(")\n", bound_idx)
        self.table = self.text[bound_idx:close_idx]

    def test_declared_next_to_timers(self):
        self.assertIn("declare -A JOB_BOUND_MIN", self.text)
        timers_idx = self.text.index("TIMERS=(")
        bound_idx = self.text.index("declare -A JOB_BOUND_MIN")
        self.assertLess(timers_idx, bound_idx)
        between = self.text[timers_idx:bound_idx]
        self.assertLess(len(between), 400, "JOB_BOUND_MIN should sit right next to TIMERS")

    def test_every_timers_unit_has_a_bound_entry(self):
        timers_line = self.text[self.text.index("TIMERS=(") : self.text.index(")", self.text.index("TIMERS=("))]
        for timer_unit in re.findall(r"body-[\w-]+\.timer", timers_line):
            job_unit = timer_unit[: -len(".timer")] + ".service"
            self.assertIn(f"[{job_unit}]=", self.table, f"no JOB_BOUND_MIN entry for {job_unit}")

    def test_pull_and_backup_bound_is_26_hours(self):
        self.assertIn("[body-pull.service]=1560", self.table)
        self.assertIn("[body-backup.service]=1560", self.table)
        self.assertIn("09:30", self.table)
        self.assertIn("03:30", self.table)

    def test_pull_hoy_bound_is_75_minutes(self):
        self.assertIn("[body-pull-hoy.service]=75", self.table)
        self.assertIn("30 min", self.table)

    def test_backfill_bound_is_30_minutes(self):
        self.assertIn("[body-backfill.service]=30", self.table)
        self.assertIn("10 min", self.table)

    def test_each_value_has_a_reason_comment(self):
        for line in self.table.splitlines():
            stripped = line.strip()
            if stripped.startswith("[body-"):
                self.assertIn("#", stripped, f"no reason comment on: {stripped}")


def _to_msys_path(path: Path) -> str:
    text = str(path).replace("\\", "/")
    if len(text) >= 2 and text[1] == ":":
        text = "/" + text[0].lower() + text[2:]
    return text


class StatusArmExecutionTest(unittest.TestCase):
    """BODY-STATUS-PULL-HOY-1: runs the entry script's own `status)` arm text as a standalone
    bash script, with systemctl/stat/runuser/git stubbed on PATH -- never the real entry script
    (which needs EUID 0) and never a real systemd. Mirrors test_host_autoactualizar.py's
    BashHarness: nothing here touches a real unit or a real host."""

    _BASH_TIMEOUT_S = 60

    def setUp(self):
        self._tmp_ctx = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp_ctx.name)
        self.addCleanup(self._tmp_ctx.cleanup)
        self.fakebin = self.tmp / "fakebin"
        self.fakebin.mkdir()
        self.repo_dir = self.tmp / "repo"
        self.repo_dir.mkdir()
        self.data_dir = self.tmp / "data"

    def _arm_body(self) -> str:
        text = _read(ENTRY)
        start = text.index("status)")
        header_end = text.index("\n", start) + 1
        exit_stmt = 'exit "$status_exit"'
        end = text.index(exit_stmt, start) + len(exit_stmt)
        return text[header_end:end]

    def _fresh_show(self) -> dict:
        show = {}
        for unit in (
            "body-pull.service", "body-pull-hoy.service",
            "body-backfill.service", "body-backup.service",
        ):
            show[("ExecMainExitTimestamp", unit)] = self._ts(5)
            show[("Result", unit)] = "success"
            show[("ExecMainStatus", unit)] = "0"
        return show

    def _ts(self, minutes_ago: int) -> str:
        import datetime

        when = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=minutes_ago)
        return when.strftime("%a %Y-%m-%d %H:%M:%S UTC")

    def _write_stub(self, name: str, body: str):
        stub = self.fakebin / name
        stub.write_text("#!/usr/bin/env bash\n" + body, encoding="utf-8", newline="\n")
        stub.chmod(0o755)

    def _write_product_stub(self, extra_timers=(), extra_bounds=None):
        timers = ["body-pull.timer", "body-pull-hoy.timer", "body-backfill.timer", "body-backup.timer"]
        timers.extend(extra_timers)
        timers_src = " ".join(timers)
        bounds = {
            "body-pull.service": 1560,
            "body-backup.service": 1560,
            "body-pull-hoy.service": 75,
            "body-backfill.service": 30,
        }
        if extra_bounds:
            bounds.update(extra_bounds)
        bound_lines = "\n".join(f"  [{unit}]={minutes}" for unit, minutes in bounds.items())
        product = self.tmp / "body-deploy.sh"
        product.write_text(
            "TIMERS=(" + timers_src + ")\n"
            "declare -A JOB_BOUND_MIN=(\n" + bound_lines + "\n)\n",
            encoding="utf-8",
            newline="\n",
        )
        return product

    def _write_systemctl_stub(self, is_active=None, show=None):
        is_active = is_active or {}
        show = show or {}
        lines = []
        for unit, state in is_active.items():
            lines.append(
                f'if [[ "$1" == "is-active" && "$2" == "{unit}" ]]; then echo "{state}"; exit 0; fi'
            )
        for (prop, unit), value in show.items():
            lines.append(
                'if [[ "$1" == "show" && "$3" == "' + prop + '" && "$5" == "' + unit + '" ]]; '
                f'then echo "{value}"; exit 0; fi'
            )
        lines.append('echo ""')
        lines.append("exit 0")
        self._write_stub("systemctl", "\n".join(lines) + "\n")

    def _run(self, is_active, show, extra_timers=(), extra_bounds=None):
        self._write_systemctl_stub(is_active=is_active, show=show)
        self._write_stub("stat", 'echo "unittest"\n')
        self._write_stub("runuser", 'shift 3\nexec "$@"\n')
        self._write_stub("git", "printf '%040d\\n' 0\n")
        product = self._write_product_stub(extra_timers=extra_timers, extra_bounds=extra_bounds)
        script = (
            "#!/usr/bin/env bash\n"
            "set -Eeuo pipefail\n"
            'export PATH="' + _to_msys_path(self.fakebin) + ':$PATH"\n'
            'REPO_DIR="' + _to_msys_path(self.repo_dir) + '"\n'
            'DATA_DIR="' + _to_msys_path(self.data_dir) + '"\n'
            'PRODUCT_SCRIPT="' + _to_msys_path(product) + '"\n'
            "run() { \"$@\"; }\n"
            + self._arm_body()
        )
        script_path = self.tmp / "run.sh"
        script_path.write_text(script, encoding="utf-8", newline="\n")
        return subprocess.run(
            ["bash", str(script_path)], capture_output=True, text=True,
            timeout=self._BASH_TIMEOUT_S,
        )

    def test_all_fresh_and_successful_exits_zero_with_no_stale(self):
        result = self._run(
            is_active={
                "body-web.service": "active", "body-pull.timer": "active",
                "body-pull-hoy.timer": "active", "body-backfill.timer": "active",
                "body-backup.timer": "active",
            },
            show=self._fresh_show(),
        )
        self.assertNotIn("STALE", result.stdout, result.stderr)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("body-pull-hoy.service last result: success", result.stdout)

    def test_stale_body_pull_hoy_ninety_minutes_old_exits_three(self):
        ts = self._ts(90)
        result = self._run(
            is_active={
                "body-web.service": "active", "body-pull.timer": "active",
                "body-pull-hoy.timer": "active", "body-backfill.timer": "active",
                "body-backup.timer": "active",
            },
            show={
                ("ExecMainExitTimestamp", "body-pull-hoy.service"): ts,
                ("Result", "body-pull-hoy.service"): "success",
                ("ExecMainStatus", "body-pull-hoy.service"): "0",
            },
        )
        self.assertIn("body-pull-hoy.service STALE: last run 90 min ago, bound 75 min", result.stdout)
        self.assertEqual(result.returncode, 3, result.stdout + result.stderr)

    def test_failed_body_pull_exits_three(self):
        result = self._run(
            is_active={
                "body-web.service": "active", "body-pull.timer": "active",
                "body-pull-hoy.timer": "active", "body-backfill.timer": "active",
                "body-backup.timer": "active",
            },
            show={
                ("ExecMainExitTimestamp", "body-pull.service"): self._ts(5),
                ("Result", "body-pull.service"): "failed",
                ("ExecMainStatus", "body-pull.service"): "1",
            },
        )
        self.assertIn("body-pull.service last result: FAILED (failed, exit 1)", result.stdout)
        self.assertEqual(result.returncode, 3, result.stdout + result.stderr)

    def test_never_run_while_timer_active_is_stale(self):
        result = self._run(
            is_active={
                "body-web.service": "active", "body-pull.timer": "active",
                "body-pull-hoy.timer": "active", "body-backfill.timer": "active",
                "body-backup.timer": "active",
            },
            show={},
        )
        self.assertIn("body-pull.service STALE: last run never, bound 1560 min", result.stdout)
        self.assertEqual(result.returncode, 3, result.stdout + result.stderr)

    def test_a_fifth_timer_added_is_covered_with_no_edit_to_the_entry_script(self):
        """BODY-STATUS-PULL-HOY-1 ruling 6: a TIMERS unit added later is picked up by the same
        unmodified entry script."""
        result = self._run(
            is_active={
                "body-web.service": "active", "body-pull.timer": "active",
                "body-pull-hoy.timer": "active", "body-backfill.timer": "active",
                "body-backup.timer": "active", "body-extra.timer": "active",
            },
            show={
                **self._fresh_show(),
                ("ExecMainExitTimestamp", "body-extra.service"): self._ts(5),
                ("Result", "body-extra.service"): "success",
                ("ExecMainStatus", "body-extra.service"): "0",
            },
            extra_timers=("body-extra.timer",),
            extra_bounds={"body-extra.service": 60},
        )
        self.assertIn("body-extra.service last result: success", result.stdout)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_unit_with_no_bound_prints_a_line_and_is_not_skipped(self):
        result = self._run(
            is_active={
                "body-web.service": "active", "body-pull.timer": "active",
                "body-pull-hoy.timer": "active", "body-backfill.timer": "active",
                "body-backup.timer": "active", "body-extra.timer": "active",
            },
            show={
                **self._fresh_show(),
                ("ExecMainExitTimestamp", "body-extra.service"): self._ts(5),
                ("Result", "body-extra.service"): "success",
                ("ExecMainStatus", "body-extra.service"): "0",
            },
            extra_timers=("body-extra.timer",),
            extra_bounds={},
        )
        self.assertIn("body-extra.service: no bound configured", result.stdout)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


class UsageDocumentsStatusExitCodeTest(unittest.TestCase):
    def test_usage_mentions_exit_3(self):
        text = _read(ENTRY)
        usage_idx = text.index("usage: duna-deploy-body")
        usage_end = text.index("USAGE", usage_idx)
        usage_body = text[usage_idx:usage_end]
        self.assertIn("exits 3", usage_body)


class UploadFailureNamesR2ReasonTest(unittest.TestCase):
    """BODY-HOST-BACKUP-ESTADO-1 ruling 5: --fail-with-body surfaces R2's own error reply."""

    def setUp(self):
        self.text = _read(BACKUP)

    def test_fail_with_body_used_in_both_curl_invocations(self):
        curl_lines = [line for line in self.text.splitlines() if "--aws-sigv4" in line]
        self.assertEqual(len(curl_lines), 2, "expected the real and dry-run curl lines")
        for line in curl_lines:
            self.assertIn("--fail-with-body", line)

    def test_exit_status_captured_without_breaking_set_e(self):
        self.assertIn("|| upload_rc=$?", self.text)

    def test_failure_message_and_curl_version_printed_to_stderr(self):
        fail_idx = self.text.index("upload failed (curl exit $upload_rc)")
        line_start = self.text.rindex("\n", 0, fail_idx) + 1
        line_end = self.text.index("\n", fail_idx)
        self.assertIn(">&2", self.text[line_start:line_end])
        self.assertIn("R2's reply is above", self.text[line_start:line_end])
        version_idx = self.text.index("curl --version", fail_idx)
        version_line_end = self.text.index("\n", version_idx)
        self.assertIn(">&2", self.text[version_idx:version_line_end])

    def test_exits_with_uploads_own_status(self):
        self.assertIn('exit "$upload_rc"', self.text)

    def test_secret_still_never_in_curl_argv(self):
        for lineno, line in enumerate(self.text.splitlines(), start=1):
            if "curl" in line and "--fail-with-body" in line:
                self.assertNotIn("$access_key", line, f"line {lineno}: secret in curl argv: {line}")
                self.assertNotIn("$secret_key", line, f"line {lineno}: secret in curl argv: {line}")

    def test_failure_handling_only_in_real_path_not_dry_run(self):
        dry_run_idx = self.text.index('if [[ -n "$DRY_RUN" ]]; then')
        else_idx = self.text.index("\nelse\n", dry_run_idx)
        dry_run_body = self.text[dry_run_idx:else_idx]
        self.assertNotIn("upload_rc", dry_run_body)


class ReadmeDocumentsStatusAndUploadFailureTest(unittest.TestCase):
    def setUp(self):
        self.text = _read(README)

    def test_journalctl_command_documented(self):
        self.assertIn("journalctl -u body-backup.service -n 50 --no-pager", self.text)

    def test_success_log_line_shape_documented(self):
        self.assertIn("size=", self.text)

    def test_fail_with_body_and_r2_error_codes_documented(self):
        self.assertIn("--fail-with-body", self.text)
        for code in ("InvalidArgument", "SignatureDoesNotMatch", "AccessDenied", "NoSuchBucket"):
            self.assertIn(code, self.text)

    def test_status_exit_three_documented(self):
        self.assertIn("exits 3", self.text)


class ReadmeMentionsBackupTest(unittest.TestCase):
    def setUp(self):
        self.text = _read(README)

    def test_readme_no_longer_says_not_implemented(self):
        self.assertNotIn("is not implemented yet", self.text)

    def test_readme_names_lifecycle_rule_and_restore_check(self):
        self.assertIn("duna-respaldo", self.text)
        self.assertIn("lifecycle", self.text.lower())
        self.assertIn("restore", self.text.lower())
        self.assertIn("30 days", self.text)

    def test_readme_names_age_install_command(self):
        self.assertIn("sudo apt install age", self.text)


if __name__ == "__main__":
    unittest.main()
