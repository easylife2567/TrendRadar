"""Worker entry point for fixed systemd units and local development fallback."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys

from .settings import load_web_settings
from .web_db import WebDatabase


class PipelineExitError(RuntimeError):
    """Raised when the trendradar pipeline subprocess exits with a non-zero status."""

    def __init__(self, exit_code: int):
        super().__init__(f"pipeline exited with status {exit_code}")
        self.exit_code = exit_code


def run_pipeline(db: WebDatabase, project_root) -> dict:
    result = subprocess.run(
        [sys.executable, "-m", "trendradar"],
        cwd=str(project_root),
        env={**os.environ, "TRENDRADAR_OUTPUT_ROOT": str(db.output_root)},
        check=False,
    )
    if result.returncode:
        raise PipelineExitError(result.returncode)
    return {"exit_code": 0}


def run_crawl(db: WebDatabase, project_root, payload: dict) -> dict:
    from mcp_server.tools.system import SystemManagementTools

    tools = SystemManagementTools(str(project_root), output_root=str(db.output_root))
    result = tools.trigger_crawl(
        platforms=payload.get("platforms") or None,
        save_to_local=bool(payload.get("save_to_local", True)),
        include_url=bool(payload.get("include_url", False)),
    )
    if not result.get("success", False):
        error = result.get("error") or {}
        raise RuntimeError(error.get("message") or error.get("code") or "crawl failed")
    return {key: value for key, value in result.items() if key != "success"}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("kind", choices=("pipeline", "crawl"))
    args = parser.parse_args(argv)

    settings = load_web_settings()
    db = WebDatabase(settings.output_root)
    job = db.claim_next(args.kind)
    if job is None and args.kind == "pipeline":
        db.create_job("pipeline", {"source": "timer"})
        job = db.claim_next("pipeline")
    if job is None:
        return 0

    try:
        if args.kind == "pipeline":
            result = run_pipeline(db, settings.project_root)
        else:
            result = run_crawl(db, settings.project_root, job["payload"])
        db.succeed(job["task_id"], result)
        return 0
    except PipelineExitError as exc:
        db.fail(job["task_id"], "OPERATION_FAILED", exc, result={"exit_code": exc.exit_code})
        return 1
    except Exception as exc:
        db.fail(job["task_id"], "OPERATION_FAILED", exc)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
