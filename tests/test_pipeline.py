from __future__ import annotations

from types import SimpleNamespace

import pytest

from web_server.pipeline import LauncherUnavailable, PipelineRunner


def test_local_worker_uses_fixed_module(monkeypatch, tmp_path):
    runner = PipelineRunner(tmp_path, tmp_path / "output", python="python-fixture")
    monkeypatch.setattr(runner, "_systemd_available", lambda: False)
    captured = {}

    def fake_popen(args, **kwargs):
        captured["args"] = args
        captured["env"] = kwargs["env"]
        return SimpleNamespace(pid=42)

    monkeypatch.setattr("web_server.pipeline.subprocess.Popen", fake_popen)
    launch = runner.launch("crawl")
    assert launch.pid == 42
    assert captured["args"] == ["python-fixture", "-m", "web_server.job_worker", "crawl"]
    assert captured["env"]["TRENDRADAR_OUTPUT_ROOT"] == str(tmp_path / "output")


def test_systemd_launcher_only_uses_fixed_unit(monkeypatch, tmp_path):
    runner = PipelineRunner(tmp_path)
    monkeypatch.setattr(runner, "_systemd_available", lambda: True)
    captured = {}

    def fake_run(args, **kwargs):
        captured["args"] = args
        return SimpleNamespace(returncode=0, stderr=b"")

    monkeypatch.setattr("web_server.pipeline.subprocess.run", fake_run)
    launch = runner.launch("pipeline")
    assert launch.unit == "trendradar-scheduler.service"
    assert captured["args"] == ["systemctl", "start", "--no-block", "trendradar-scheduler.service"]
    with pytest.raises(ValueError):
        runner.launch("arbitrary-command")


def test_systemd_failure_is_safe(monkeypatch, tmp_path):
    runner = PipelineRunner(tmp_path)
    monkeypatch.setattr(runner, "_systemd_available", lambda: True)
    monkeypatch.setattr(
        "web_server.pipeline.subprocess.run",
        lambda *args, **kwargs: SimpleNamespace(returncode=1, stderr=b"denied"),
    )
    with pytest.raises(LauncherUnavailable):
        runner.launch("pipeline")
