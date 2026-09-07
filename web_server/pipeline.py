"""Launch only the two fixed TrendRadar system operations."""

from __future__ import annotations

import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path


class LauncherUnavailable(Exception):
    """The fixed unit (or local worker fallback) could not be started."""


@dataclass
class PipelineLaunch:
    mode: str
    unit: str | None = None
    pid: int | None = None

    def describe(self) -> str:
        return f"unit={self.unit}" if self.unit else f"pid={self.pid}"


class PipelineRunner:
    """Narrow launcher used by pipeline and crawl endpoints.

    On WSL/systemd it can only ask systemd to start a fixed unit. On developer
    machines it starts the same Python worker directly; that worker claims and
    updates a persisted job in web.db.
    """

    UNITS = {
        "pipeline": "trendradar-scheduler.service",
        "crawl": "trendradar-crawl.service",
    }

    def __init__(self, project_root: Path, output_root: Path | None = None, python: str | None = None):
        self.project_root = Path(project_root)
        self.output_root = Path(output_root) if output_root else self.project_root / "output"
        self._python = python or sys.executable

    def _systemd_available(self) -> bool:
        return Path("/run/systemd/system").exists()

    def launch(self, kind: str = "pipeline") -> PipelineLaunch:
        if kind not in self.UNITS:
            raise ValueError(f"unsupported operation: {kind}")
        if self._systemd_available():
            return self._launch_fixed_unit(kind)
        return self._launch_local_worker(kind)

    def _launch_fixed_unit(self, kind: str) -> PipelineLaunch:
        unit = self.UNITS[kind]
        try:
            result = subprocess.run(
                ["systemctl", "start", "--no-block", unit],
                cwd=str(self.project_root),
                capture_output=True,
                timeout=15,
                check=False,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise LauncherUnavailable(f"固定服务 {unit} 启动失败") from exc
        if result.returncode != 0:
            message = (result.stderr or b"").decode(errors="replace")[:200]
            raise LauncherUnavailable(f"固定服务 {unit} 启动失败: {message}")
        return PipelineLaunch("systemd", unit=unit)

    def _launch_local_worker(self, kind: str) -> PipelineLaunch:
        log_path = self.output_root / "web" / f"{kind}.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        env = os.environ.copy()
        env["TRENDRADAR_OUTPUT_ROOT"] = str(self.output_root)
        try:
            with log_path.open("ab") as log_file:
                process = subprocess.Popen(
                    [self._python, "-m", "web_server.job_worker", kind],
                    cwd=str(self.project_root),
                    env=env,
                    stdout=log_file,
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                )
        except OSError as exc:
            raise LauncherUnavailable(f"本地 {kind} worker 启动失败") from exc
        return PipelineLaunch("local", pid=process.pid)
