from __future__ import annotations

import os
import re
import stat
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
INSTALL_SH = REPO_ROOT / "deploy" / "wsl" / "install.sh"
TEMPLATE_DIR = REPO_ROOT / "deploy" / "wsl"


def _extract_health_helpers() -> str:
    content = INSTALL_SH.read_text(encoding="utf-8")
    say_match = re.search(r"^say\(\).*$", content, re.MULTILINE)
    fail_match = re.search(r"^fail\(\).*$", content, re.MULTILINE)
    wait_match = re.search(r"^wait_for_web_health\(\) \{.*?^\}", content, re.MULTILINE | re.DOTALL)
    assert say_match and fail_match and wait_match, "health check helpers missing from install.sh"
    return "\n".join([say_match.group(0), fail_match.group(0), wait_match.group(0)])


def _write_exec(path: Path, body: str) -> None:
    path.write_text(body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


def _run_wait_harness(tmp_path: Path, *, curl_script: str, systemctl_script: str, timeout: int = 5):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _write_exec(bin_dir / "curl", curl_script)
    _write_exec(bin_dir / "systemctl", systemctl_script)
    _write_exec(bin_dir / "journalctl", "#!/usr/bin/env bash\necho 'mock journal log'\n")
    _write_exec(bin_dir / "sleep", "#!/usr/bin/env bash\nexit 0\n")

    script = tmp_path / "harness.sh"
    script.write_text(
        "#!/usr/bin/env bash\nset -euo pipefail\n"
        + _extract_health_helpers()
        + f"\nwait_for_web_health 'http://127.0.0.1:8080/api/system/status' {timeout} 1\n",
        encoding="utf-8",
    )
    env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}"}
    return subprocess.run(["bash", str(script)], capture_output=True, text=True, env=env, check=False)


def test_install_sh_syntax_is_valid():
    result = subprocess.run(["bash", "-n", str(INSTALL_SH)], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr


def test_wait_for_web_health_succeeds_after_slow_startup(tmp_path: Path):
    counter = tmp_path / "curl_calls"
    res = _run_wait_harness(
        tmp_path,
        timeout=10,
        curl_script=(
            "#!/usr/bin/env bash\n"
            f"n=$(cat '{counter}' 2>/dev/null || echo 0)\n"
            "n=$((n + 1))\n"
            f"echo \"$n\" > '{counter}'\n"
            "[[ $n -ge 4 ]]\n"
        ),
        systemctl_script=(
            "#!/usr/bin/env bash\n"
            "case \"$1\" in\n"
            "  is-failed) exit 1 ;;\n"
            "  is-active) exit 0 ;;\n"
            "esac\n"
        ),
    )
    assert res.returncode == 0, res.stderr
    assert "Web API health check passed" in res.stdout
    assert int(counter.read_text(encoding="utf-8").strip()) == 4


def test_wait_for_web_health_fails_fast_when_unit_enters_failed_state(tmp_path: Path):
    checks = tmp_path / "failed_checks"
    res = _run_wait_harness(
        tmp_path,
        timeout=30,
        curl_script="#!/usr/bin/env bash\nexit 7\n",
        systemctl_script=(
            "#!/usr/bin/env bash\n"
            "if [[ \"$1\" == 'is-failed' ]]; then\n"
            f"  n=$(cat '{checks}' 2>/dev/null || echo 0)\n"
            "  n=$((n + 1))\n"
            f"  echo \"$n\" > '{checks}'\n"
            "  [[ $n -ge 2 ]]\n"
            "  exit $?\n"
            "fi\n"
            "exit 1\n"
        ),
    )
    assert res.returncode != 0
    assert "entered failed state" in res.stderr
    assert "journalctl -u trendradar-web.service" in res.stderr
    assert int(checks.read_text(encoding="utf-8").strip()) == 2


def test_wait_for_web_health_times_out_with_actionable_error(tmp_path: Path):
    res = _run_wait_harness(
        tmp_path,
        timeout=3,
        curl_script="#!/usr/bin/env bash\nexit 7\n",
        systemctl_script=(
            "#!/usr/bin/env bash\n"
            "case \"$1\" in\n"
            "  is-failed) exit 1 ;;\n"
            "  is-active) exit 0 ;;\n"
            "esac\n"
        ),
    )
    assert res.returncode != 0
    assert "timed out after 3s" in res.stderr
    assert "journalctl -u trendradar-web.service" in res.stderr


def test_systemd_unit_templates_render_with_strict_sandbox():
    replacements = {
        "@PROJECT_ROOT@": "/opt/trendradar",
        "@RUN_USER@": "trendradar",
        "@WEB_PORT@": "8080",
        "@MCP_PORT@": "3333",
        "@OUTPUT_ROOT@": "/opt/trendradar/output",
        "@TIMER_MINUTES@": "15",
    }
    for name, expected_rw in [
        ("trendradar-scheduler.service.template", "ReadWritePaths=/opt/trendradar/output"),
        ("trendradar-crawl.service.template", "ReadWritePaths=/opt/trendradar/output"),
        ("trendradar-web.service.template", "ReadWritePaths=/opt/trendradar/output/web"),
    ]:
        rendered = (TEMPLATE_DIR / name).read_text(encoding="utf-8")
        for key, value in replacements.items():
            rendered = rendered.replace(key, value)
        non_comment = "\n".join(
            line for line in rendered.splitlines() if not line.lstrip().startswith("#")
        )
        assert not re.search(r"@[A-Z_]+@", non_comment), f"unreplaced placeholder in {name}"
        assert "ProtectSystem=strict" in non_comment
        assert expected_rw in non_comment


def test_all_deploy_shell_scripts_syntax_is_valid():
    for name in ("install.sh", "uninstall.sh", "setup-tunnel.sh", "setup-https.sh", "smoke_api.sh"):
        path = TEMPLATE_DIR / name
        res = subprocess.run(["bash", "-n", str(path)], capture_output=True, text=True, check=False)
        assert res.returncode == 0, f"{name}: {res.stderr}"


def test_cloudflared_service_template_security_invariants():
    tpl = (TEMPLATE_DIR / "trendradar-cloudflared.service.template").read_text(encoding="utf-8")
    rendered = tpl.replace("@RUN_USER@", "trendradar").replace("@CLOUDFLARED_BIN@", "/usr/bin/cloudflared")
    non_comment = "\n".join(line for line in rendered.splitlines() if not line.lstrip().startswith("#"))

    assert not re.search(r"@[A-Z_]+@", non_comment)
    assert "EnvironmentFile=/etc/trendradar/cloudflared.env" in non_comment
    assert "ExecStart=/usr/bin/cloudflared tunnel --no-autoupdate run" in non_comment
    assert "--token" not in non_comment
    assert "TUNNEL_TOKEN" not in non_comment
    assert "3333" not in non_comment
    assert "ProtectSystem=strict" in non_comment
    assert "NoNewPrivileges=true" in non_comment


def test_setup_tunnel_rejects_invalid_arguments_and_non_root():
    setup_sh = TEMPLATE_DIR / "setup-tunnel.sh"
    help_res = subprocess.run(["bash", str(setup_sh), "--help"], capture_output=True, text=True, check=False)
    assert help_res.returncode == 0
    assert "--skip-install" in help_res.stdout

    unknown = subprocess.run(["bash", str(setup_sh), "--bogus"], capture_output=True, text=True, check=False)
    assert unknown.returncode == 2

    if os.geteuid() != 0:
        non_root = subprocess.run(
            ["bash", str(setup_sh), "--project-root", str(REPO_ROOT), "--run-user", "trendradar", "--skip-install"],
            capture_output=True,
            text=True,
            check=False,
        )
        assert non_root.returncode != 0
        assert "sudo" in non_root.stderr


def test_wait_for_web_health_uses_api_key_from_web_env_via_stdin(tmp_path: Path):
    web_env = tmp_path / "web.env"
    web_env.write_text("TRENDRADAR_API_KEY=unit-test-secret\n", encoding="utf-8")
    argv_log = tmp_path / "curl_argv"
    stdin_log = tmp_path / "curl_stdin"

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _write_exec(
        bin_dir / "curl",
        "#!/usr/bin/env bash\n"
        f"printf '%s\\n' \"$*\" > '{argv_log}'\n"
        f"cat > '{stdin_log}'\n"
        "exit 0\n",
    )
    _write_exec(
        bin_dir / "systemctl",
        "#!/usr/bin/env bash\n"
        "[[ \"$1\" == 'is-active' ]] && exit 0\n"
        "exit 1\n",
    )
    _write_exec(bin_dir / "journalctl", "#!/usr/bin/env bash\nexit 0\n")
    _write_exec(bin_dir / "sleep", "#!/usr/bin/env bash\nexit 0\n")

    script = tmp_path / "harness_env.sh"
    script.write_text(
        "#!/usr/bin/env bash\nset -euo pipefail\n"
        f"WEB_ENV='{web_env}'\n"
        + _extract_health_helpers()
        + "\nwait_for_web_health 'http://127.0.0.1:8080/api/system/status' 3 1\n",
        encoding="utf-8",
    )
    env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}"}
    res = subprocess.run(["bash", str(script)], capture_output=True, text=True, env=env, check=False)
    assert res.returncode == 0, res.stderr
    assert "unit-test-secret" not in argv_log.read_text(encoding="utf-8")
    assert 'header = "X-API-Key: unit-test-secret"' in stdin_log.read_text(encoding="utf-8")


def test_caddyfile_template_and_render_only_security_invariants(tmp_path: Path):
    setup_https = TEMPLATE_DIR / "setup-https.sh"

    out_plain = tmp_path / "Caddyfile.plain"
    res = subprocess.run(
        [
            "bash",
            str(setup_https),
            "--domain",
            "ZRJCUC.XYZ",
            "--project-root",
            str(REPO_ROOT),
            "--render-only",
            str(out_plain),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stderr
    rendered = out_plain.read_text(encoding="utf-8")
    assert "# Managed by TrendRadar deploy/wsl/setup-https.sh" in rendered
    assert "zrjcuc.xyz {" in rendered
    assert "admin 127.0.0.1:2019" in rendered
    assert "\temail " not in rendered
    assert "reverse_proxy 127.0.0.1:8080 {" in rendered
    assert "header_up -CF-Connecting-IP" in rendered
    assert "header_up X-Forwarded-For {remote_host}" in rendered
    assert "header_up X-Real-IP {remote_host}" in rendered
    assert "encode zstd gzip" in rendered
    assert "max_size 2MB" in rendered
    assert "-Server" in rendered
    assert 'X-Content-Type-Options "nosniff"' in rendered
    assert 'Referrer-Policy "strict-origin-when-cross-origin"' in rendered
    assert 'X-Frame-Options "SAMEORIGIN"' in rendered
    assert "defer" in rendered

    non_comment = "\n".join(line for line in rendered.splitlines() if not line.lstrip().startswith("#"))
    assert "3333" not in non_comment
    assert not re.search(r"@[A-Z_]+@", non_comment), f"unreplaced placeholder:\n{non_comment}"

    out_email = tmp_path / "Caddyfile.email"
    res_email = subprocess.run(
        [
            "bash",
            str(setup_https),
            "--domain",
            "zrjcuc.xyz",
            "--email",
            "ops@zrjcuc.xyz",
            "--upstream",
            "[::1]:8080",
            "--project-root",
            str(REPO_ROOT),
            "--render-only",
            str(out_email),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_email.returncode == 0, res_email.stderr
    rendered_email = out_email.read_text(encoding="utf-8")
    assert "\temail ops@zrjcuc.xyz" in rendered_email
    assert "reverse_proxy [::1]:8080 {" in rendered_email


def test_setup_https_validates_arguments_and_requires_root(tmp_path: Path):
    setup_https = TEMPLATE_DIR / "setup-https.sh"
    out_file = tmp_path / "Caddyfile"

    help_res = subprocess.run(["bash", str(setup_https), "--help"], capture_output=True, text=True, check=False)
    assert help_res.returncode == 0
    assert "--domain" in help_res.stdout
    assert "--render-only" in help_res.stdout
    assert "--skip-install" in help_res.stdout

    missing_domain = subprocess.run(
        ["bash", str(setup_https), "--project-root", str(REPO_ROOT), "--render-only", str(out_file)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert missing_domain.returncode == 2

    unknown = subprocess.run(["bash", str(setup_https), "--bogus"], capture_output=True, text=True, check=False)
    assert unknown.returncode == 2

    for bad_domain in (
        "*.zrjcuc.xyz",
        "https://zrjcuc.xyz",
        "zrjcuc.xyz/admin",
        "bad domain.com",
        "localhost",
        "zrjcuc.xyz;rm",
        "-bad.xyz",
    ):
        res = subprocess.run(
            [
                "bash",
                str(setup_https),
                "--domain",
                bad_domain,
                "--project-root",
                str(REPO_ROOT),
                "--render-only",
                str(out_file),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        assert res.returncode != 0, f"expected invalid domain to fail: {bad_domain}"

    bad_email = subprocess.run(
        [
            "bash",
            str(setup_https),
            "--domain",
            "zrjcuc.xyz",
            "--email",
            "not-an-email",
            "--project-root",
            str(REPO_ROOT),
            "--render-only",
            str(out_file),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert bad_email.returncode != 0

    for bad_upstream in (
        "127.0.0.1:3333",
        "[::1]:3333",
        "0.0.0.0:8080",
        "192.168.1.10:8080",
        "example.com:8080",
        "http://127.0.0.1:8080",
        "127.0.0.1:0",
        "127.0.0.1:70000",
    ):
        res = subprocess.run(
            [
                "bash",
                str(setup_https),
                "--domain",
                "zrjcuc.xyz",
                "--upstream",
                bad_upstream,
                "--project-root",
                str(REPO_ROOT),
                "--render-only",
                str(out_file),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        assert res.returncode != 0, f"expected invalid upstream to fail: {bad_upstream}"
        if "3333" in bad_upstream:
            assert "3333" in res.stderr

    if os.geteuid() != 0:
        non_root = subprocess.run(
            ["bash", str(setup_https), "--domain", "zrjcuc.xyz", "--project-root", str(REPO_ROOT), "--skip-install"],
            capture_output=True,
            text=True,
            check=False,
        )
        assert non_root.returncode != 0
        assert "sudo" in non_root.stderr


def test_uninstall_sh_only_cleans_managed_caddy_config(tmp_path: Path):
    uninstall_sh = TEMPLATE_DIR / "uninstall.sh"
    help_res = subprocess.run(["bash", str(uninstall_sh), "--help"], capture_output=True, text=True, check=False)
    assert help_res.returncode == 0
    assert "--purge-https" in help_res.stdout
    assert "--purge-env" in help_res.stdout

    content = uninstall_sh.read_text(encoding="utf-8")
    marker_match = re.search(r'^CADDY_MANAGED_MARKER=.*$', content, re.MULTILINE)
    fn_match = re.search(r"^cleanup_managed_caddy\(\) \{.*?^\}", content, re.MULTILINE | re.DOTALL)
    assert marker_match and fn_match, "cleanup_managed_caddy missing from uninstall.sh"

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    systemctl_log = tmp_path / "systemctl.log"
    _write_exec(
        bin_dir / "systemctl",
        f"#!/usr/bin/env bash\nprintf '%s\\n' \"$*\" >> '{systemctl_log}'\nexit 0\n",
    )
    env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}"}

    def run_cleanup(caddyfile: Path, dropin: Path, purge_https: int):
        systemctl_log.write_text("", encoding="utf-8")
        harness = tmp_path / "cleanup_harness.sh"
        harness.write_text(
            "#!/usr/bin/env bash\nset -uo pipefail\n"
            + marker_match.group(0)
            + "\n"
            + fn_match.group(0)
            + f"\ncleanup_managed_caddy '{caddyfile}' '{dropin}' '{purge_https}'\n",
            encoding="utf-8",
        )
        return subprocess.run(["bash", str(harness)], capture_output=True, text=True, env=env, check=False)

    # 1. 受管配置且不传 --purge-https：停用 caddy、删受管 drop-in、保留 Caddyfile
    managed_caddy = tmp_path / "managed_keep" / "Caddyfile"
    managed_dropin = tmp_path / "managed_keep" / "caddy.service.d" / "trendradar-hardening.conf"
    managed_caddy.parent.mkdir(parents=True)
    managed_dropin.parent.mkdir(parents=True)
    managed_caddy.write_text("# Managed by TrendRadar deploy/wsl/setup-https.sh\nzrjcuc.xyz {}\n", encoding="utf-8")
    managed_dropin.write_text("# Managed by TrendRadar deploy/wsl/setup-https.sh\n[Service]\nUMask=0077\n", encoding="utf-8")

    r1 = run_cleanup(managed_caddy, managed_dropin, 0)
    assert r1.returncode == 0
    assert "disable --now caddy.service" in systemctl_log.read_text(encoding="utf-8")
    assert not managed_dropin.exists()
    assert managed_caddy.exists()

    # 2. 受管配置且传 --purge-https：停用 caddy、删受管 drop-in、删受管 Caddyfile
    managed_caddy2 = tmp_path / "managed_purge" / "Caddyfile"
    managed_dropin2 = tmp_path / "managed_purge" / "caddy.service.d" / "trendradar-hardening.conf"
    managed_caddy2.parent.mkdir(parents=True)
    managed_dropin2.parent.mkdir(parents=True)
    managed_caddy2.write_text("# Managed by TrendRadar deploy/wsl/setup-https.sh\nzrjcuc.xyz {}\n", encoding="utf-8")
    managed_dropin2.write_text("# Managed by TrendRadar deploy/wsl/setup-https.sh\n[Service]\nUMask=0077\n", encoding="utf-8")

    r2 = run_cleanup(managed_caddy2, managed_dropin2, 1)
    assert r2.returncode == 0
    assert "disable --now caddy.service" in systemctl_log.read_text(encoding="utf-8")
    assert not managed_dropin2.exists()
    assert not managed_caddy2.exists()

    # 3. 非受管（第三方）Caddy 配置：即使 --purge-https 也绝不停用 caddy 也不删除第三方文件
    foreign_caddy = tmp_path / "foreign" / "Caddyfile"
    foreign_dropin = tmp_path / "foreign" / "caddy.service.d" / "custom.conf"
    foreign_caddy.parent.mkdir(parents=True)
    foreign_dropin.parent.mkdir(parents=True)
    foreign_caddy.write_text("other.example.com {\n\trespond \"ok\"\n}\n", encoding="utf-8")
    foreign_dropin.write_text("[Service]\nLimitNOFILE=65536\n", encoding="utf-8")

    r3 = run_cleanup(foreign_caddy, foreign_dropin, 1)
    assert r3.returncode == 0
    assert systemctl_log.read_text(encoding="utf-8").strip() == ""
    assert foreign_caddy.exists()
    assert foreign_dropin.exists()


def test_install_sh_upgrade_keeps_caddy_untouched_and_documents_public_https():
    content = INSTALL_SH.read_text(encoding="utf-8")
    assert "/etc/caddy/Caddyfile" not in content
    assert "TRENDRADAR_PUBLIC_ACCESS_MODE=public_daily" in content
    assert "TRENDRADAR_TRUST_PROXY=true" in content
    assert "TRENDRADAR_ENV=prod" in content
