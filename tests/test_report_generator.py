from __future__ import annotations

import builtins
import errno
from pathlib import Path

import pytest

from trendradar.report.generator import generate_html_report


@pytest.mark.parametrize(
    "root_error",
    [
        OSError(errno.EROFS, "Read-only file system", "index.html"),
        OSError(errno.EACCES, "Permission denied", "index.html"),
        OSError(errno.EPERM, "Operation not permitted", "index.html"),
        PermissionError("read-only sandbox"),
    ],
)
def test_generate_html_report_skips_readonly_root_index(
    monkeypatch, tmp_path: Path, capsys, root_error: OSError
):
    code_dir = tmp_path / "code"
    output_dir = tmp_path / "output"
    code_dir.mkdir()
    monkeypatch.chdir(code_dir)

    real_open = builtins.open

    def guarded_open(file, mode="r", *args, **kwargs):
        if "w" in mode and Path(file) == Path("index.html"):
            raise root_error
        return real_open(file, mode, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", guarded_open)

    snapshot_file = generate_html_report(
        stats=[],
        total_titles=0,
        mode="daily",
        output_dir=str(output_dir),
        date_folder="2026-12-20",
        time_filename="10-00",
        render_html_func=lambda *args, **kwargs: "<html>ok</html>",
    )

    expected_snapshot = output_dir / "html" / "2026-12-20" / "10-00.html"
    assert Path(snapshot_file) == expected_snapshot
    assert expected_snapshot.read_text(encoding="utf-8") == "<html>ok</html>"
    assert (output_dir / "html" / "latest" / "daily.html").read_text(encoding="utf-8") == "<html>ok</html>"
    assert (output_dir / "index.html").read_text(encoding="utf-8") == "<html>ok</html>"
    assert not (code_dir / "index.html").exists()
    assert "跳过写入根目录 index.html" in capsys.readouterr().out


def test_generate_html_report_raises_when_output_dir_unwritable(monkeypatch, tmp_path: Path):
    code_dir = tmp_path / "code"
    output_dir = tmp_path / "output"
    code_dir.mkdir()
    monkeypatch.chdir(code_dir)

    real_open = builtins.open
    output_index = output_dir / "index.html"

    def guarded_open(file, mode="r", *args, **kwargs):
        if "w" in mode and Path(file) == output_index:
            raise OSError(errno.EROFS, "Read-only file system", str(output_index))
        return real_open(file, mode, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", guarded_open)

    with pytest.raises(OSError) as exc_info:
        generate_html_report(
            stats=[],
            total_titles=0,
            mode="daily",
            output_dir=str(output_dir),
            date_folder="2026-12-20",
            time_filename="10-00",
            render_html_func=lambda *args, **kwargs: "<html>ok</html>",
        )
    assert exc_info.value.errno == errno.EROFS


def test_generate_html_report_reraises_unexpected_root_oserror(monkeypatch, tmp_path: Path):
    code_dir = tmp_path / "code"
    output_dir = tmp_path / "output"
    code_dir.mkdir()
    monkeypatch.chdir(code_dir)

    real_open = builtins.open

    def guarded_open(file, mode="r", *args, **kwargs):
        if "w" in mode and Path(file) == Path("index.html"):
            raise OSError(errno.ENOSPC, "No space left on device", "index.html")
        return real_open(file, mode, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", guarded_open)

    with pytest.raises(OSError) as exc_info:
        generate_html_report(
            stats=[],
            total_titles=0,
            mode="daily",
            output_dir=str(output_dir),
            date_folder="2026-12-20",
            time_filename="10-00",
            render_html_func=lambda *args, **kwargs: "<html>ok</html>",
        )
    assert exc_info.value.errno == errno.ENOSPC
