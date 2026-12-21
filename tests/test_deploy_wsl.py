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
