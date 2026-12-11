import re
import unittest
from pathlib import Path

from tests._isolate import TMP  # noqa: F401  (must come before any body import)

ROOT = Path(__file__).resolve().parent.parent
HOST_DIR = ROOT / "deploy" / "host"

ENTRY = HOST_DIR / "duna-deploy-body"
PRODUCT = HOST_DIR / "body-deploy.sh"
SUDOERS = HOST_DIR / "duna-deploy-body.sudoers"
WEB_UNIT = HOST_DIR / "body-web.service"
PULL_UNIT = HOST_DIR / "body-pull.service"
PULL_TIMER = HOST_DIR / "body-pull.timer"
PULL_HOY_UNIT = HOST_DIR / "body-pull-hoy.service"
PULL_HOY_TIMER = HOST_DIR / "body-pull-hoy.timer"
BACKFILL_UNIT = HOST_DIR / "body-backfill.service"
BACKFILL_TIMER = HOST_DIR / "body-backfill.timer"
CADDYFILE = HOST_DIR / "Caddyfile.body"
ENV_EXAMPLE = HOST_DIR / "body.env.example"
README = HOST_DIR / "README.md"

SCRIPTS = (ENTRY, PRODUCT)


def _read(path):
    return path.read_text(encoding="utf-8")


class EntryScriptBasicsTest(unittest.TestCase):
    def setUp(self):
        self.text = _read(ENTRY)

    def test_usage_allowlist_present(self):
        self.assertIn("usage: duna-deploy-body", self.text)
        self.assertIn("status", self.text)
        self.assertIn("deploy [--dry-run]", self.text)

    def test_unknown_subcommand_exits_2(self):
        m = re.search(r"\*\)\s*\n\s*usage\s*\n\s*exit 2", self.text)
        self.assertIsNotNone(m, "no catch-all *) usage / exit 2 branch found")

    def test_no_args_exits_2(self):
        m = re.search(r"\$#\s*-lt\s*1.*\n\s*usage\s*\n\s*exit 2", self.text)
        self.assertIsNotNone(m, "no $# -lt 1 -> usage/exit 2 guard found")

    def test_euid_check_before_anything_else(self):
        set_idx = self.text.index("set -Eeuo pipefail")
        euid_idx = self.text.index("EUID")
        self.assertGreater(euid_idx, set_idx)
        between = self.text[set_idx + len("set -Eeuo pipefail"):euid_idx]
        self.assertNotIn("REPO_DIR", between)
        self.assertNotIn('PATH=', between)

    def test_path_reset_present(self):
        self.assertIn('PATH="/usr/sbin:/usr/bin:/sbin:/bin"', self.text)

    def test_repo_constant_present(self):
        self.assertIn('REPO_DIR="/srv/duna/repos/duna-body"', self.text)


class ProductScriptBasicsTest(unittest.TestCase):
    def setUp(self):
        self.text = _read(PRODUCT)

    def test_repo_constant_present(self):
        self.assertIn('REPO_DIR="/srv/duna/repos/duna-body"', self.text)

    def test_path_reset_present(self):
        self.assertIn('PATH="/usr/sbin:/usr/bin:/sbin:/bin"', self.text)


class ExecBitTest(unittest.TestCase):
    def test_both_scripts_executable_in_git_index(self):
        import subprocess

        out = subprocess.run(
            ["git", "ls-files", "-s", "deploy/host/duna-deploy-body", "deploy/host/body-deploy.sh"],
            cwd=ROOT, capture_output=True, text=True, check=True,
        ).stdout
        modes = dict(
            (line.split()[3], line.split()[0]) for line in out.splitlines() if line.strip()
        )
        for path in ("deploy/host/duna-deploy-body", "deploy/host/body-deploy.sh"):
            self.assertEqual(modes.get(path), "100755", f"{path} is not executable in the index")


class NoHardcodedOwnerTest(unittest.TestCase):
    def test_owner_is_never_hardcoded_to_carlos(self):
        for path in SCRIPTS:
            text = _read(path)
            self.assertNotIn("carlos", text.lower())
            self.assertIn("owner=", text.replace(" ", ""), f"{path.name} does not read owner at runtime")


class GitOwnershipTest(unittest.TestCase):
    def test_every_git_dash_c_call_is_prefixed_by_runuser(self):
        for path in SCRIPTS:
            for lineno, line in enumerate(_read(path).splitlines(), start=1):
                unescaped = line.replace('\\"', '"')
                if "git -C" in unescaped:
                    self.assertIn(
                        'runuser -u "$owner" -- git -C', unescaped,
                        f"{path.name}:{lineno}: git call missing runuser -u \"$owner\" -- prefix: {line}",
                    )


class BeforeShaTest(unittest.TestCase):
    def test_entry_captures_before_sha_before_pull(self):
        text = _read(ENTRY)
        cap_idx = text.index("before_sha=")
        pull_idx = text.rindex("pull --ff-only")
        self.assertLess(cap_idx, pull_idx)

    def test_entry_passes_before_sha_to_exec(self):
        text = _read(ENTRY)
        self.assertIn('exec /bin/bash "$PRODUCT_SCRIPT" --before-sha "$before_sha"', text)

    def test_entry_execs_product_script(self):
        text = _read(ENTRY)
        self.assertTrue(
            any(
                line.strip().startswith('exec /bin/bash "$PRODUCT_SCRIPT"')
                for line in text.splitlines()
            ),
            "no bare 'exec /bin/bash \"$PRODUCT_SCRIPT\"' line found",
        )

    def test_exec_line_uses_bin_bash_not_the_exec_bit(self):
        text = _read(ENTRY)
        for line in text.splitlines():
            stripped = line.strip()
            if "$INSTALLED_SCRIPT_PATH" in stripped:
                continue  # self re-exec right after an autoactualizar install: it IS the exec bit
            if stripped.startswith("exec ") or '"exec ' in stripped:
                self.assertIn(
                    "/bin/bash", stripped,
                    f"exec line does not run the script through /bin/bash: {line}",
                )

    def test_product_validates_before_sha_is_40_hex(self):
        text = _read(PRODUCT)
        self.assertIn("[0-9a-f]{40}", text)
        self.assertIn("--before-sha", text)


class HealthCheckRetryTest(unittest.TestCase):
    def test_bare_sleep_1_then_single_curl_is_gone(self):
        text = _read(PRODUCT)
        self.assertNotIn(
            'sleep 1\nif ! curl -fsS "$HEALTH_URL" >/dev/null 2>&1; then', text,
            "old single-shot 'sleep 1' + one curl check still present",
        )

    def test_retry_loop_bound_present(self):
        text = _read(PRODUCT)
        self.assertRegex(text, r"\bfor\b.*\b(1\s+20|20)\b")
        self.assertIn("health_ok", text)

    def test_health_check_succeeds_on_200_before_rollback(self):
        text = _read(PRODUCT)
        healthz_idx = text.index("HEALTH_URL")
        rollback_idx = text.rindex('rollback_and_fail "health check"')
        self.assertLess(healthz_idx, rollback_idx)
        self.assertIn("200", text)


class RollbackReinstallsDependenciesTest(unittest.TestCase):
    def test_pip_appears_inside_rollback_and_fail(self):
        text = _read(PRODUCT)
        start = text.index("rollback_and_fail() {")
        end = text.index("\n}\n", start)
        body = text[start:end]
        self.assertIn("pip", body, "rollback_and_fail does not reinstall dependencies")


class VenvCheckTest(unittest.TestCase):
    def setUp(self):
        self.text = _read(PRODUCT)

    def test_check_precedes_venv_creation_and_names_python3_venv(self):
        check_idx = self.text.index("ensurepip")
        venv_idx = self.text.index("python3 -m venv")
        self.assertLess(check_idx, venv_idx)
        self.assertIn("python3-venv is missing", self.text)
        self.assertIn("sudo apt install python3-venv", self.text)

    def test_check_runs_as_owner(self):
        check_idx = self.text.index("ensurepip")
        preceding = self.text[max(0, check_idx - 80):check_idx]
        self.assertIn('runuser -u "$owner" --', preceding)

    def test_check_failure_does_not_restart_the_service(self):
        missing_idx = self.text.index("python3-venv is missing")
        exit_idx = self.text.index("exit 1", missing_idx)
        between = self.text[missing_idx:exit_idx]
        self.assertNotIn("systemctl", between)
        self.assertNotIn("rollback_and_fail", between)
        self.assertNotIn("fail_step", between)


class CaddyValidateBeforeReloadTest(unittest.TestCase):
    def test_validate_precedes_reload(self):
        text = _read(PRODUCT)
        validate_idx = text.index("caddy validate")
        reload_idx = text.rindex("systemctl reload caddy")
        self.assertLess(validate_idx, reload_idx)

    def test_validate_failure_restores_or_removes_and_does_not_reload(self):
        text = _read(PRODUCT)
        validate_idx = text.index("caddy validate")
        reload_idx = text.rindex("systemctl reload caddy")
        between = text[validate_idx:reload_idx]
        self.assertIn("rm", between)
        self.assertIn("$CADDY_DST", between)
        self.assertIn("mv", between)
        self.assertIn("$CADDY_BAK", between)
        self.assertIn("fail_step", between)


class InstallCaddySiteIfChangedTest(unittest.TestCase):
    def setUp(self):
        self.text = _read(PRODUCT)

    def test_cmp_guard_precedes_install(self):
        cmp_idx = self.text.index("cmp -s")
        self.assertIn("$CADDY_SRC", self.text[cmp_idx:cmp_idx + 60])
        self.assertIn("$CADDY_DST", self.text[cmp_idx:cmp_idx + 60])
        install_idx = self.text.index('install -o root -g root -m 644 "$CADDY_SRC" "$CADDY_DST"')
        self.assertLess(cmp_idx, install_idx)

    def test_backup_made_before_install_and_before_validate(self):
        start = self.text.index("install_caddy_site_if_changed() {")
        end = self.text.index("\n}\n", start)
        body = self.text[start:end]
        backup_idx = body.index("$CADDY_BAK")
        install_idx = body.index('install -o root -g root -m 644 "$CADDY_SRC" "$CADDY_DST"')
        validate_idx = body.index("caddy validate")
        self.assertLess(backup_idx, install_idx)
        self.assertLess(install_idx, validate_idx)

    def test_reload_only_reachable_after_a_passing_validate(self):
        start = self.text.index("install_caddy_site_if_changed() {")
        end = self.text.index("\n}\n", start)
        body = self.text[start:end]
        validate_idx = body.index("caddy validate")
        fail_step_idx = body.index("fail_step", validate_idx)
        reload_idx = body.index("systemctl reload caddy")
        self.assertLess(fail_step_idx, reload_idx)

    def test_rollback_reuses_the_same_function(self):
        start = self.text.index("rollback_and_fail() {")
        end = self.text.index("\n}\n", start)
        body = self.text[start:end]
        self.assertIn("install_caddy_site_if_changed", body)


class ServiceHardeningTest(unittest.TestCase):
    def test_umask_and_protecthome_in_every_service(self):
        for path in (WEB_UNIT, PULL_UNIT, PULL_HOY_UNIT, BACKFILL_UNIT):
            text = _read(path)
            self.assertIn("UMask=0077", text, f"{path.name} missing UMask=0077")
            self.assertIn("ProtectHome=yes", text, f"{path.name} missing ProtectHome=yes")


class NoShiftImportYetTest(unittest.TestCase):
    def test_pull_unit_runs_only_the_pull(self):
        text = _read(PULL_UNIT)
        self.assertNotIn("shift_import", text)
        exec_starts = [l for l in text.splitlines() if l.startswith("ExecStart=")]
        self.assertEqual(len(exec_starts), 1)
        self.assertIn("body.pull", exec_starts[0])

    def test_readme_says_so(self):
        text = _read(README)
        self.assertIn("shift import", text)
        self.assertIn("uploader", text)


class HonestCaddyCommentTest(unittest.TestCase):
    def test_caddyfile_states_the_confirmed_import_path(self):
        text = _read(CADDYFILE)
        self.assertIn("confirmed by Main", text)
        self.assertIn("/etc/caddy/sites/*.caddy", text)

    def test_readme_lists_hosts_facts_from_main(self):
        text = _read(README)
        for token in ("Ubuntu 24.04.4", "python3", "caddy", "duna-body", "python3-venv"):
            self.assertIn(token, text)
        self.assertNotIn("confirmed with Main", text)


class DryRunWrapperTest(unittest.TestCase):
    SIDE_EFFECT_CMDS = re.compile(r"\b(systemctl|install|useradd)\b")

    def test_no_bare_side_effecting_commands_outside_run(self):
        for path in SCRIPTS:
            for lineno, line in enumerate(_read(path).splitlines(), start=1):
                if "pip" in line and "install" in line:
                    continue  # pip's own subcommand, not the coreutils `install`
                if "is missing" in line:
                    continue  # the python3-venv refusal message, not a command
                for m in self.SIDE_EFFECT_CMDS.finditer(line):
                    prefix = line[: m.start()]
                    self.assertTrue(
                        prefix.rstrip().endswith("run"),
                        f"{path.name}:{lineno}: bare '{m.group(1)}' not wrapped by run(): {line}",
                    )

    def test_run_helper_defined_in_both_scripts(self):
        for path in SCRIPTS:
            self.assertIn("run()", _read(path).replace(" ", ""))


class EnvFileSecrecyTest(unittest.TestCase):
    def test_no_dump_of_env_file(self):
        forbidden = ("cat ", "echo ", "printf ", "source ")
        for path in SCRIPTS:
            for lineno, line in enumerate(_read(path).splitlines(), start=1):
                if "body.env" in line or "ENV_FILE" in line:
                    for f in forbidden:
                        self.assertNotIn(
                            f, line, f"{path.name}:{lineno}: dumps the env file: {line}"
                        )

    def test_no_pty_flag(self):
        for path in SCRIPTS:
            self.assertNotIn("--pty", _read(path))


class DataDirTest(unittest.TestCase):
    def test_data_dir_mode_0700_and_owner(self):
        text = _read(ENTRY)
        self.assertIn('DATA_DIR="/srv/duna/data/body"', text)
        self.assertIn('DATA_USER="duna-body"', text)
        self.assertIn('chmod 0700 "$DATA_DIR"', text)
        self.assertIn('chown "$DATA_USER:$DATA_USER" "$DATA_DIR"', text)

    def test_system_user_created_with_its_own_group(self):
        text = _read(ENTRY)
        useradd_idx = text.index("useradd --system")
        line_end = text.index("\n", useradd_idx)
        line = text[useradd_idx:line_end]
        self.assertIn("--user-group", line)

    def test_only_rm_touches_caddy_dst_or_a_retired_unit(self):
        for path in SCRIPTS:
            for lineno, line in enumerate(_read(path).splitlines(), start=1):
                if re.search(r"\brm\b", line):
                    self.assertTrue(
                        "$CADDY_DST" in line or "$UNIT_DST_DIR" in line,
                        f"{path.name}:{lineno}: 'rm' found touching something other than "
                        f"$CADDY_DST or a retired unit: {line}",
                    )


class SudoersTest(unittest.TestCase):
    def test_exact_single_line(self):
        text = _read(SUDOERS)
        lines = [l for l in text.splitlines() if l.strip() != ""]
        self.assertEqual(len(lines), 1)
        self.assertEqual(
            lines[0], "carlos ALL=(root) NOPASSWD: /usr/local/sbin/duna-deploy-body"
        )


class ReadmeTest(unittest.TestCase):
    def test_install_lines_reference_existing_files(self):
        text = _read(README)
        for fname in (
            "duna-deploy-body",
            "duna-deploy-body.sudoers",
            "Caddyfile.body",
            "body.env.example",
            "body-deploy.sh",
        ):
            self.assertIn(fname, text)
            self.assertTrue(
                (HOST_DIR / fname).exists(), f"{fname} referenced in README but missing"
            )


class SystemdUnitTest(unittest.TestCase):
    def test_web_unit(self):
        text = _read(WEB_UNIT)
        self.assertIn("User=duna-body", text)
        self.assertIn("EnvironmentFile=", text)
        self.assertIn("8770", text)
        self.assertNotIn("--lan", text)

    def test_pull_unit_and_timer(self):
        unit = _read(PULL_UNIT)
        self.assertIn("User=duna-body", unit)
        self.assertIn("EnvironmentFile=", unit)
        timer = _read(PULL_TIMER)
        self.assertIn("OnCalendar=", timer)
        self.assertIn("Persistent=true", timer)

    def test_backfill_unit_and_timer(self):
        unit = _read(BACKFILL_UNIT)
        self.assertIn("User=duna-body", unit)
        self.assertIn("EnvironmentFile=", unit)
        self.assertIn("UMask=0077", unit)
        self.assertIn("Type=oneshot", unit)
        exec_starts = [l for l in unit.splitlines() if l.startswith("ExecStart=")]
        self.assertEqual(len(exec_starts), 1)
        self.assertIn("body.pull --backfill", exec_starts[0])
        timer = _read(BACKFILL_TIMER)
        self.assertIn("OnBootSec=2min", timer)
        self.assertIn("OnUnitActiveSec=10min", timer)

    def test_backfill_unit_installed_and_enabled(self):
        text = _read(PRODUCT)
        units_line = next(l for l in text.splitlines() if l.startswith("UNITS="))
        enable_lines = [l for l in text.splitlines() if l.startswith("run systemctl enable")]
        self.assertIn("body-backfill.service", units_line)
        self.assertIn("body-backfill.timer", units_line)
        self.assertTrue(any("body-backfill.timer" in l or "TIMERS" in l for l in enable_lines))

    def test_pull_hoy_unit_and_timer(self):
        """BODY-SYNC-VIVO-TIMER-1 ruling 2: the on-demand "today" sweep's own oneshot unit -- the
        same user/env/hardening shape as body-pull.service, ExecStart changed to --hoy -- and its
        timer, narrowed by BODY-SUENO-SONDEO-1-TIMER ruling 1 to one timer every 3 min, no catch-up
        (Persistent=false) and spread out (RandomizedDelaySec)."""
        unit = _read(PULL_HOY_UNIT)
        self.assertIn("User=duna-body", unit)
        self.assertIn("EnvironmentFile=", unit)
        self.assertIn("Type=oneshot", unit)
        exec_starts = [l for l in unit.splitlines() if l.startswith("ExecStart=")]
        self.assertEqual(len(exec_starts), 1)
        self.assertIn("body.pull --hoy", exec_starts[0])
        pull_unit_text = _read(PULL_UNIT)
        for shared in ("NoNewPrivileges=yes", "ProtectSystem=strict", "ProtectHome=yes",
                       "ReadWritePaths=/srv/duna/data/body", "PrivateTmp=yes", "UMask=0077"):
            self.assertIn(shared, unit, f"body-pull-hoy.service missing {shared}")
            self.assertIn(shared, pull_unit_text, f"body-pull.service missing {shared}")
        timer = _read(PULL_HOY_TIMER)
        self.assertIn("OnCalendar=*-*-* *:00/3:00 UTC", timer)
        self.assertIn("Persistent=false", timer)
        self.assertIn("RandomizedDelaySec=30", timer)

    def test_pull_hoy_unit_installed_and_enabled(self):
        text = _read(PRODUCT)
        units_line = next(l for l in text.splitlines() if l.startswith("UNITS="))
        enable_lines = [l for l in text.splitlines() if l.startswith("run systemctl enable")]
        self.assertIn("body-pull-hoy.service", units_line)
        self.assertIn("body-pull-hoy.timer", units_line)
        self.assertTrue(any("body-pull-hoy.timer" in l or "TIMERS" in l for l in enable_lines))

    def test_vida_unit_retired(self):
        text = _read(PRODUCT)
        units_line = next(l for l in text.splitlines() if l.startswith("UNITS="))
        enable_lines = [l for l in text.splitlines() if l.startswith("run systemctl enable")]
        self.assertNotIn("body-vida", units_line)
        self.assertTrue(all("body-vida" not in l for l in enable_lines))
        self.assertFalse((HOST_DIR / "body-vida.service").exists())
        self.assertFalse((HOST_DIR / "body-vida.timer").exists())

    def test_retired_unit_removal_goes_through_run(self):
        text = _read(PRODUCT)
        start = text.index("remove_retired_units() {")
        end = text.index("\n}\n", start)
        body = text[start:end]
        self.assertIn("RETIRED_UNITS", text)
        for cmd in ("run systemctl stop", "run systemctl disable", "run rm -f"):
            self.assertIn(cmd, body)


class CaddyfileTest(unittest.TestCase):
    def test_proxies_and_blocks_backchannel(self):
        text = _read(CADDYFILE)
        self.assertIn("reverse_proxy 127.0.0.1:8770", text)
        self.assertIn("respond /login/cuenta/logout-token 404", text)

    def test_no_log_directive(self):
        text = _read(CADDYFILE)
        for line in text.splitlines():
            stripped = line.strip()
            if stripped.startswith("#"):
                continue
            self.assertFalse(
                re.match(r"log\b", stripped), f"unexpected log directive: {line}"
            )


class EnvExampleTest(unittest.TestCase):
    NAMES = [
        "BODY_CUENTA_CLIENT_SECRET",
        "BODY_CUENTA_ISSUER",
        "BODY_PUBLIC_URL",
        "BODY_TOKEN_KEY",
        "BODY_BACKUP_AGE_RECIPIENT",
        "BODY_R2_ACCESS_KEY_ID",
        "BODY_R2_SECRET_ACCESS_KEY",
        "BODY_R2_ENDPOINT",
        "BODY_R2_BUCKET",
        "BODY_AGENTE_PROVEEDOR",
        "BODY_AGENTE_ANTHROPIC_API_KEY",
        "BODY_AGENTE_MODELO_ANTHROPIC",
        "BODY_AGENTE_OPENAI_API_KEY",
        "BODY_AGENTE_MODELO_OPENAI",
        "BODY_AGENTE_GEMINI_API_KEY",
        "BODY_AGENTE_MODELO_GEMINI",
        "BODY_TUTORIALES_BASE_URL",
        "BODY_LUGARES_TOKEN",
    ]
    FIXED = {
        "BODY_CUENTA_ISSUER": "https://cuenta.duna.solutions",
        "BODY_PUBLIC_URL": "https://body.duna.solutions",
        "BODY_R2_BUCKET": "duna-respaldo",
        "BODY_AGENTE_MODELO_ANTHROPIC": "claude-sonnet-5-5",
        "BODY_AGENTE_MODELO_OPENAI": "gpt-6.1-sol",
        "BODY_AGENTE_MODELO_GEMINI": "gemini-3.8-flash",
    }

    def test_every_name_present_and_values_blank_except_fixed(self):
        text = _read(ENV_EXAMPLE)
        assignments = dict(re.findall(r"^(BODY_[A-Z0-9_]+)=(.*)$", text, re.MULTILINE))
        for name in self.NAMES:
            self.assertIn(name, assignments, f"{name} missing from body.env.example")
        self.assertEqual(set(assignments) - set(self.NAMES), set())
        for name, value in assignments.items():
            if name in self.FIXED:
                self.assertEqual(value, self.FIXED[name])
            else:
                self.assertEqual(value, "", f"{name} has a non-blank value: {value!r}")


class TraverseAclTest(unittest.TestCase):
    def setUp(self):
        self.text = _read(PRODUCT)

    def test_grant_is_traverse_only_and_guarded(self):
        func_idx = self.text.index("ensure_traverse_acl() {")
        end = self.text.index("\n}\n", func_idx)
        body = self.text[func_idx:end]
        self.assertIn("setfacl -m", body)
        self.assertIn('u:$DATA_USER:x', body)
        self.assertNotIn(":rwx", body)
        self.assertNotIn("-R", body)
        self.assertIn("test -x", body)
        self.assertIn("command -v setfacl", body)
        self.assertIn("exit 1", body)

    def test_parent_dir_derived_from_repo_dir(self):
        self.assertIn('PARENT_DIR="$(dirname "$(dirname "$REPO_DIR")")"', self.text)

    def test_grant_called_before_first_unit_action_in_main_flow(self):
        venv_idx = self.text.index('python3 -m venv "$REPO_DIR/.venv"')
        acl_call_idx = self.text.index("ensure_traverse_acl", venv_idx)
        install_call_idx = self.text.index("install_units\n", venv_idx)
        enable_idx = self.text.index("systemctl enable", venv_idx)
        self.assertLess(acl_call_idx, install_call_idx)
        self.assertLess(acl_call_idx, enable_idx)


class TimersEnabledNowTest(unittest.TestCase):
    def test_timers_enabled_with_now_separately_from_web(self):
        text = _read(PRODUCT)
        enable_lines = [l for l in text.splitlines() if l.strip().startswith("run systemctl enable")]
        now_lines = [l for l in enable_lines if "--now" in l]
        self.assertTrue(now_lines, "no systemctl enable --now line found")
        for l in now_lines:
            self.assertNotIn("body-web.service", l)
        web_lines = [l for l in enable_lines if "body-web.service" in l]
        self.assertTrue(web_lines)
        for l in web_lines:
            self.assertNotIn("--now", l)
        self.assertTrue(any("body-pull.timer" in l or "TIMERS" in l for l in now_lines))
        self.assertTrue(any("body-backfill.timer" in l or "TIMERS" in l for l in now_lines))
        self.assertTrue(any("body-backup.timer" in l or "TIMERS" in l for l in now_lines))


class RollbackRestartsTimersTest(unittest.TestCase):
    def test_rollback_restarts_timers(self):
        text = _read(PRODUCT)
        start = text.index("rollback_and_fail() {")
        end = text.index("\n}\n", start)
        body = text[start:end]
        self.assertIn("systemctl restart", body)
        self.assertIn('"${TIMERS[@]}"', body)


class PullVerbTest(unittest.TestCase):
    """BODY-SYNC-VIVO-TIMER-1 ruling 3: the `pull` verb -- runs today's full Garmin pull now
    (body-pull.service, the daily 09:30 job) and prints that run's own journal lines."""

    def setUp(self):
        self.text = _read(ENTRY)

    def test_usage_lists_pull(self):
        start = self.text.index("usage: duna-deploy-body")
        end = self.text.index("USAGE", start)
        self.assertIn("pull", self.text[start:end])

    def test_pull_case_arm_rejects_extra_args(self):
        m = re.search(r"pull\)\s*\n\s*if \[\[ \$# -ne 0 \]\]; then\s*\n\s*usage\s*\n\s*exit 2", self.text)
        self.assertIsNotNone(m, "no pull) case arm rejecting extra args found")

    def test_pull_starts_body_pull_service_through_run_and_waits(self):
        start = self.text.index('if [[ "$cmd" == "pull" ]]; then')
        end = self.text.index("\nfi\n", start)
        body = self.text[start:end]
        self.assertIn("run systemctl start --wait body-pull.service", body)

    def test_pull_prints_only_that_runs_journal_counts_and_dates(self):
        start = self.text.index('if [[ "$cmd" == "pull" ]]; then')
        end = self.text.index("\nfi\n", start)
        body = self.text[start:end]
        self.assertIn("journalctl -u body-pull", body)
        self.assertIn("--since", body)
        self.assertIn("-o cat", body)

    def test_pull_exit_status_is_the_services_own(self):
        start = self.text.index('if [[ "$cmd" == "pull" ]]; then')
        end = self.text.index("\nfi\n", start)
        body = self.text[start:end]
        self.assertIn("estado=$?", body)
        self.assertIn('exit "$estado"', body)

    def test_pull_handled_before_the_generic_owner_fallback(self):
        pull_idx = self.text.index('if [[ "$cmd" == "pull" ]]; then')
        owner_idx = self.text.rindex('owner="$(stat -c %U "$REPO_DIR")"')
        self.assertLess(pull_idx, owner_idx)


class DiagnosticoPersonasVerbTest(unittest.TestCase):
    """BODY-GARMIN-PERSONA-1 ruling 5: the `diagnostico-personas` verb -- takes no arguments,
    forwards to body-import-pc.sh, which runs the counts-only diagnostic as the data user."""

    def setUp(self):
        self.text = _read(ENTRY)

    def test_usage_lists_diagnostico_personas(self):
        start = self.text.index("usage: duna-deploy-body")
        end = self.text.index("USAGE", start)
        self.assertIn("diagnostico-personas", self.text[start:end])

    def test_diagnostico_personas_case_arm_rejects_extra_args(self):
        m = re.search(
            r"diagnostico-personas\)\s*\n\s*if \[\[ \$# -ne 0 \]\]; then\s*\n\s*usage\s*\n\s*exit 2",
            self.text,
        )
        self.assertIsNotNone(m, "no diagnostico-personas) case arm rejecting extra args found")

    def test_diagnostico_personas_execs_the_product_import_script(self):
        self.assertIn(
            'exec /bin/bash "$PRODUCT_IMPORT_SCRIPT" diagnostico-personas', self.text
        )

    def test_diagnostico_personas_handled_before_the_generic_owner_fallback(self):
        dispatch_idx = self.text.index(
            'exec /bin/bash "$PRODUCT_IMPORT_SCRIPT" diagnostico-personas'
        )
        owner_idx = self.text.rindex('owner="$(stat -c %U "$REPO_DIR")"')
        self.assertLess(dispatch_idx, owner_idx)


class RelinkarGarminVerbTest(unittest.TestCase):
    """BODY-GARMIN-PERSONA-1 ruling 5: the `relinkar-garmin` verb -- validates --desde/--hacia as
    positive integers in bash before forwarding every argument, untouched, to body-import-pc.sh."""

    def setUp(self):
        self.text = _read(ENTRY)

    def test_usage_lists_relinkar_garmin(self):
        start = self.text.index("usage: duna-deploy-body")
        end = self.text.index("USAGE", start)
        self.assertIn(
            "relinkar-garmin --desde <id> --hacia <id> [--apply]", self.text[start:end]
        )

    def test_relinkar_garmin_case_arm_present(self):
        self.assertRegex(self.text, r"\n\s*relinkar-garmin\)\n")

    def test_ids_validated_as_positive_integers_before_dispatch(self):
        case_idx = self.text.index("relinkar-garmin)")
        esac_idx = self.text.index(";;", case_idx)
        body = self.text[case_idx:esac_idx]
        m = re.search(
            r'if \[\[ ! "\$relinkar_desde" =~ \^\[0-9\]\+\$ \]\] \|\| '
            r'\[\[ ! "\$relinkar_hacia" =~ \^\[0-9\]\+\$ \]\]; then\s*\n\s*echo .*\n\s*exit 2',
            body,
        )
        self.assertIsNotNone(m, "no positive-integer validation of --desde/--hacia found")

    def test_args_forwarded_untouched_to_the_product_import_script(self):
        self.assertIn('exec /bin/bash "$PRODUCT_IMPORT_SCRIPT" relinkar-garmin "$@"', self.text)

    def test_relinkar_garmin_handled_before_the_generic_owner_fallback(self):
        dispatch_idx = self.text.index(
            'exec /bin/bash "$PRODUCT_IMPORT_SCRIPT" relinkar-garmin "$@"'
        )
        owner_idx = self.text.rindex('owner="$(stat -c %U "$REPO_DIR")"')
        self.assertLess(dispatch_idx, owner_idx)


class CoberturaVerbTest(unittest.TestCase):
    """BODY-HISTORIA-MINUTO-2 ruling 2: the `cobertura` verb -- read-only, no timer stopped, no
    backup taken, forwards every argument untouched to body-import-pc.sh, which validates
    --cuenta-sub and --json."""

    def setUp(self):
        self.text = _read(ENTRY)

    def test_usage_lists_cobertura(self):
        start = self.text.index("usage: duna-deploy-body")
        end = self.text.index("USAGE", start)
        self.assertIn("cobertura --cuenta-sub <sub> [--json]", self.text[start:end])

    def test_cobertura_case_arm_present(self):
        self.assertRegex(self.text, r"\n\s*cobertura\)\n")

    def test_args_forwarded_untouched_to_the_product_import_script(self):
        self.assertIn('exec /bin/bash "$PRODUCT_IMPORT_SCRIPT" cobertura "$@"', self.text)

    def test_cobertura_handled_before_the_generic_owner_fallback(self):
        dispatch_idx = self.text.index('exec /bin/bash "$PRODUCT_IMPORT_SCRIPT" cobertura "$@"')
        owner_idx = self.text.rindex('owner="$(stat -c %U "$REPO_DIR")"')
        self.assertLess(dispatch_idx, owner_idx)


class PersonasConteoVerbTest(unittest.TestCase):
    """BODY-HISTORIA-MINUTO-2 ruling 3: the standing-deploy-go census -- `personas --conteo` is
    the one extra argument the existing `personas` verb accepts; the plain mode is unchanged."""

    def setUp(self):
        self.text = _read(ENTRY)

    def test_usage_mentions_conteo(self):
        start = self.text.index("usage: duna-deploy-body")
        end = self.text.index("USAGE", start)
        self.assertIn("--conteo", self.text[start:end])

    def test_personas_case_arm_accepts_conteo_and_still_rejects_other_args(self):
        start = self.text.index("\n  personas)")
        end = self.text.index(";;", start)
        body = self.text[start:end]
        self.assertIn('"$1" == "--conteo"', body)
        self.assertIn("$# -ne 0", body)
        self.assertIn("exit 2", body)

    def test_personas_dispatch_forwards_args(self):
        self.assertIn('exec /bin/bash "$PRODUCT_IMPORT_SCRIPT" personas "$@"', self.text)


class PullNowReadmeTest(unittest.TestCase):
    """BODY-SYNC-VIVO-TIMER-1 ruling 3's README step and ruling 4's ceiling paragraph, updated by
    BODY-HOST-AUTOACTUALIZAR-1: the wrapper now updates itself, so the hand-reinstall callout that
    used to sit in this section is gone."""

    def setUp(self):
        self.text = _read(README)

    def test_pull_now_line_present_and_no_hand_reinstall_callout(self):
        self.assertIn("sudo -n /usr/local/sbin/duna-deploy-body pull", self.text)
        section_idx = self.text.index("## Pull now")
        next_section_idx = self.text.index("## Off-host backup")
        section = self.text[section_idx:next_section_idx]
        self.assertNotIn(
            "sudo install -o root -g root -m 755 deploy/host/duna-deploy-body "
            "/usr/local/sbin/duna-deploy-body", section)
        self.assertIn("updates itself", section)

    def test_ceiling_paragraph_gives_its_figures(self):
        """BODY-SUENO-SONDEO-1-TIMER ruling 1 narrows the timer to one every 3 min and splits the
        sweep's own cadence in three (30 min stable, 10 min urgent, 3 min dense while the night is
        still missing) -- these figures replace the two-cadence math (40/52/364) this test checked
        before."""
        for figure in ("30", "9", "34", "73", "511", "15 minute", "7 Garmin"):
            self.assertIn(figure, self.text, f"ceiling paragraph missing {figure!r}")


class StatusDerivesUnitListTest(unittest.TestCase):
    def test_status_sources_product_script_and_covers_backfill_not_vida(self):
        text = _read(ENTRY)
        status_idx = text.index("status)")
        deploy_idx = text.index("deploy)", status_idx)
        body = text[status_idx:deploy_idx]
        self.assertIn('source "$PRODUCT_SCRIPT"', body)
        self.assertIn("TIMERS", body)
        self.assertNotIn("body-vida", body)
        product_text = _read(PRODUCT)
        self.assertIn("body-backfill.timer", product_text)


class StatusJobUnitsMatchRealUnitFilesTest(unittest.TestCase):
    """BODY-HOST-BACKUP-ESTADO-1, extended by BODY-STATUS-PULL-HOY-1 ruling 1: the job units
    status reports a result for are derived from TIMERS -- the same array body-deploy.sh
    installs/enables from -- not a hand-written list."""

    def test_status_job_units_derive_from_timers_not_a_hand_written_list(self):
        text = _read(ENTRY)
        status_idx = text.index("status)")
        deploy_idx = text.index("deploy)", status_idx)
        body = text[status_idx:deploy_idx]
        for unit_file in (PULL_UNIT, PULL_HOY_UNIT, BACKFILL_UNIT):
            self.assertTrue(unit_file.exists(), f"{unit_file.name} missing")
        self.assertIn('for timer_unit in "${TIMERS[@]}"; do', body)
        self.assertIn('job_unit="${timer_unit%.timer}.service"', body)
        self.assertNotIn("body-backup.service body-pull.service body-backfill.service", body)


class LineEndingTest(unittest.TestCase):
    def test_every_file_under_deploy_host_is_lf(self):
        for path in HOST_DIR.iterdir():
            if path.is_file():
                raw = path.read_bytes()
                self.assertNotIn(b"\r\n", raw, f"{path.name} has CRLF line endings")


if __name__ == "__main__":
    unittest.main()
