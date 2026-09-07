from __future__ import annotations

from pathlib import Path

import pytest

from mcp_server.services.parser_service import ParserService
from trendradar.commands.doctor import _resolve_output_root
from web_server.settings import WebSettings, load_web_settings


def write_config(root: Path, data_dir: str = "runtime-output") -> None:
    config = root / "config"
    config.mkdir()
    (config / "config.yaml").write_text(
        f"storage:\n  local:\n    data_dir: {data_dir}\nweb:\n  port: 9000\n",
        encoding="utf-8",
    )


def test_output_root_priority(monkeypatch, tmp_path):
    write_config(tmp_path)
    settings = load_web_settings(tmp_path)
    assert settings.output_root == tmp_path / "runtime-output"
    assert settings.port == 9000

    exact = tmp_path / "exact"
    monkeypatch.setenv("TRENDRADAR_OUTPUT_ROOT", str(exact))
    assert load_web_settings(tmp_path).output_root == exact


def test_legacy_data_root_warns(monkeypatch, tmp_path):
    write_config(tmp_path)
    monkeypatch.setenv("TRENDRADAR_DATA_ROOT", str(tmp_path / "legacy"))
    with pytest.warns(DeprecationWarning):
        settings = load_web_settings(tmp_path)
    assert settings.output_root == tmp_path / "legacy" / "output"


def test_web_settings_default_output(tmp_path):
    assert WebSettings(project_root=tmp_path).output_root == tmp_path / "output"


def test_parser_uses_exact_output_root(monkeypatch, tmp_path):
    exact = tmp_path / "data"
    (exact / "news").mkdir(parents=True)
    (exact / "news" / "2026-01-02.db").touch()
    monkeypatch.setenv("TRENDRADAR_OUTPUT_ROOT", str(exact))
    parser = ParserService(str(tmp_path), readonly=True)
    assert parser.output_root == exact
    assert parser.get_available_dates() == ["2026-01-02"]


def test_doctor_uses_loaded_storage_output_root(monkeypatch, tmp_path):
    monkeypatch.delenv("TRENDRADAR_OUTPUT_ROOT", raising=False)
    configured = tmp_path / "configured-output"
    assert _resolve_output_root({"STORAGE": {"LOCAL": {"DATA_DIR": str(configured)}}}) == configured
    exact = tmp_path / "exact-output"
    monkeypatch.setenv("TRENDRADAR_OUTPUT_ROOT", str(exact))
    assert _resolve_output_root({}) == exact
