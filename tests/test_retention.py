from __future__ import annotations

from datetime import datetime, timezone

from trendradar.storage.local import LocalStorageBackend


def test_cleanup_keeps_the_complete_cutoff_calendar_day(monkeypatch, tmp_path):
    backend = LocalStorageBackend(str(tmp_path), enable_txt=False, enable_html=False)
    monkeypatch.setattr(
        backend,
        "_get_configured_time",
        lambda: datetime(2026, 4, 11, 23, 59, tzinfo=timezone.utc),
    )
    news = tmp_path / "news"
    news.mkdir()
    expired = news / "2026-01-10.db"
    cutoff = news / "2026-01-11.db"
    expired.touch()
    cutoff.touch()

    assert backend.cleanup_old_data(90) == 1
    assert not expired.exists()
    assert cutoff.exists()
