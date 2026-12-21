from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import trendradar.__main__ as tr_main
from web_server import job_worker
from web_server.web_db import WebDatabase


def _make_stub_analyzer(debug: bool, fail_with: Exception | None = None):
    cleaned = {"called": False}

    class StubContext:
        def __init__(self):
            self.config = {"DEBUG": debug}

        def cleanup(self):
            cleaned["called"] = True

    analyzer = tr_main.NewsAnalyzer.__new__(tr_main.NewsAnalyzer)
    analyzer.ctx = StubContext()
    analyzer._initialize_and_check_config = lambda: True
    analyzer._get_mode_strategy = lambda: {"should_send_notification": False}

    def fake_crawl():
        if fail_with is not None:
            raise fail_with
        return {}, {}, []

    analyzer._crawl_data = fake_crawl
    analyzer._crawl_rss_data = lambda: (None, None, None, set())
    analyzer._execute_mode_strategy = lambda *args, **kwargs: None
    return analyzer, cleaned


def test_analyzer_run_exits_nonzero_on_error_when_debug_false(capsys):
    analyzer, cleaned = _make_stub_analyzer(debug=False, fail_with=RuntimeError("pipeline boom"))
    with pytest.raises(SystemExit) as exc_info:
        analyzer.run()
    assert exc_info.value.code == 1
    assert cleaned["called"] is True
    assert "分析流程执行出错: pipeline boom" in capsys.readouterr().out


def test_analyzer_run_reraises_on_error_when_debug_true(capsys):
    analyzer, cleaned = _make_stub_analyzer(debug=True, fail_with=RuntimeError("debug boom"))
    with pytest.raises(RuntimeError, match="debug boom"):
        analyzer.run()
    assert cleaned["called"] is True
    assert "分析流程执行出错: debug boom" in capsys.readouterr().out


def test_analyzer_run_returns_normally_on_success():
    analyzer, cleaned = _make_stub_analyzer(debug=False, fail_with=None)
    assert analyzer.run() is None
    assert cleaned["called"] is True


def test_main_exits_nonzero_on_config_missing(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["trendradar"])
    monkeypatch.setattr(tr_main, "load_config", lambda: (_ for _ in ()).throw(FileNotFoundError("config.yaml")))
    with pytest.raises(SystemExit) as exc_info:
        tr_main.main()
    assert exc_info.value.code == 1


def test_main_exits_nonzero_on_runtime_error_when_debug_false(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["trendradar"])
    monkeypatch.setattr(tr_main, "load_config", lambda: {"DEBUG": False})
    monkeypatch.setattr(
        tr_main,
        "NewsAnalyzer",
        lambda config=None: (_ for _ in ()).throw(RuntimeError("init failure")),
    )
    with pytest.raises(SystemExit) as exc_info:
        tr_main.main()
    assert exc_info.value.code == 1
    assert "程序运行错误: init failure" in capsys.readouterr().out


def test_main_reraises_on_runtime_error_when_debug_true(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["trendradar"])
    monkeypatch.setattr(tr_main, "load_config", lambda: {"DEBUG": True})
    monkeypatch.setattr(
        tr_main,
        "NewsAnalyzer",
        lambda config=None: (_ for _ in ()).throw(RuntimeError("init debug failure")),
    )
    with pytest.raises(RuntimeError, match="init debug failure"):
        tr_main.main()


def test_main_cli_subcommands_preserve_exit_behavior(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["trendradar", "--doctor"])
    monkeypatch.setattr(tr_main, "run_doctor", lambda: True)
    assert tr_main.main() is None

    monkeypatch.setattr(tr_main, "run_doctor", lambda: False)
    with pytest.raises(SystemExit) as exc_info:
        tr_main.main()
    assert exc_info.value.code == 1

    called = {"schedule": False}
    monkeypatch.setattr(sys, "argv", ["trendradar", "--show-schedule"])
    monkeypatch.setattr(tr_main, "load_config", lambda: {"DEBUG": False})
    monkeypatch.setattr(tr_main, "handle_status_commands", lambda cfg: called.__setitem__("schedule", True))
    assert tr_main.main() is None
    assert called["schedule"] is True

    monkeypatch.setattr(sys, "argv", ["trendradar", "--test-notification"])
    monkeypatch.setattr(tr_main, "run_test_notification", lambda cfg: True)
    assert tr_main.main() is None

    monkeypatch.setattr(tr_main, "run_test_notification", lambda cfg: False)
    with pytest.raises(SystemExit) as exc_info:
        tr_main.main()
    assert exc_info.value.code == 1


def test_job_worker_records_failed_pipeline_with_exit_code(monkeypatch, tmp_path: Path):
    output_root = tmp_path / "output"
    settings = SimpleNamespace(output_root=output_root, project_root=tmp_path)
    monkeypatch.setattr(job_worker, "load_web_settings", lambda: settings)
    monkeypatch.setattr(
        job_worker.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(returncode=2),
    )

    rc = job_worker.main(["pipeline"])
    assert rc == 1

    db = WebDatabase(output_root)
    job = db.latest_job("pipeline")
    assert job is not None
    assert job["status"] == "failed"
    assert job["error"]["code"] == "OPERATION_FAILED"
    assert "status 2" in job["error"]["message"]
    assert job["result"] == {"exit_code": 2}


def test_job_worker_records_succeeded_pipeline_with_zero_exit_code(monkeypatch, tmp_path: Path):
    output_root = tmp_path / "output"
    settings = SimpleNamespace(output_root=output_root, project_root=tmp_path)
    monkeypatch.setattr(job_worker, "load_web_settings", lambda: settings)
    monkeypatch.setattr(
        job_worker.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(returncode=0),
    )

    rc = job_worker.main(["pipeline"])
    assert rc == 0

    db = WebDatabase(output_root)
    job = db.latest_job("pipeline")
    assert job is not None
    assert job["status"] == "succeeded"
    assert job["error"] is None
    assert job["result"] == {"exit_code": 0}
