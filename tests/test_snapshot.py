from __future__ import annotations

import json
import sqlite3
from contextlib import closing

import yaml

from deploy.wsl.create_snapshot import main


def test_snapshot_uses_sqlite_backup_and_scrubs_config(monkeypatch, tmp_path):
    project = tmp_path / "project"
    output = project / "output"
    news = output / "news"
    news.mkdir(parents=True)
    with closing(sqlite3.connect(news / "2026-01-02.db")) as conn:
        conn.execute("CREATE TABLE news_items(id INTEGER PRIMARY KEY, title TEXT)")
        conn.execute("INSERT INTO news_items(title) VALUES ('fixture')")
        conn.commit()
    config = project / "config"
    config.mkdir()
    (config / "config.yaml").write_text(
        "ai:\n  api_key: should-not-leak\nstorage:\n  local:\n    data_dir: output\n",
        encoding="utf-8",
    )
    (config / "timeline.yaml").write_text("periods: {}\n", encoding="utf-8")
    destination = tmp_path / "snapshot"
    monkeypatch.setattr(
        "sys.argv",
        [
            "create_snapshot.py",
            "--project-root",
            str(project),
            "--output-root",
            str(output),
            "--destination",
            str(destination),
        ],
    )
    assert main() == 0
    with closing(sqlite3.connect(destination / "output" / "news" / "2026-01-02.db")) as conn:
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert conn.execute("SELECT count(*) FROM news_items").fetchone()[0] == 1
    scrubbed = yaml.safe_load((destination / "config" / "config.sanitized.yaml").read_text())
    assert scrubbed["ai"]["api_key"] == ""
    manifest = json.loads((destination / "manifest.json").read_text())
    assert any(row["path"].endswith(".db") for row in manifest["files"])
