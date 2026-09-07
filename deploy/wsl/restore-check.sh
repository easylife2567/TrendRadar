#!/usr/bin/env bash
# Restore the latest snapshot and verify repository plus every SQLite database.
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
BACKUP_ENV="${TRENDRADAR_BACKUP_ENV:-/etc/trendradar/backup.env}"
[[ -r "$BACKUP_ENV" ]] || { echo "missing $BACKUP_ENV" >&2; exit 1; }
set -a
source "$BACKUP_ENV"
set +a

RESTORE_DIR="$(mktemp -d -t trendradar-restore.XXXXXX)"
cleanup() { rm -rf "$RESTORE_DIR"; }
trap cleanup EXIT

restic check --read-data-subset=5%
restic restore latest --tag trendradar --target "$RESTORE_DIR"
"$PROJECT_ROOT/.venv/bin/python" - "$RESTORE_DIR" <<'PY'
import json
import sqlite3
import sys
from pathlib import Path

root = Path(sys.argv[1])
manifest = next(root.rglob("manifest.json"), None)
if manifest is None:
    raise SystemExit("manifest.json missing")
json.loads(manifest.read_text(encoding="utf-8"))
databases = list(root.rglob("*.db"))
if not databases:
    raise SystemExit("no SQLite databases restored")
for path in databases:
    with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as conn:
        check = conn.execute("PRAGMA integrity_check").fetchone()
        if not check or check[0] != "ok":
            raise SystemExit(f"integrity_check failed: {path}")
        tables = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        ).fetchall()
        for (table,) in tables:
            conn.execute(f'SELECT count(*) FROM "{table}"').fetchone()
print(f"restore drill passed: {len(databases)} databases")
PY
