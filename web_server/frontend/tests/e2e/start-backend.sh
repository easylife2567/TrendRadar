#!/usr/bin/env bash
set -euo pipefail
REPO_ROOT="$(cd "$(dirname "$0")/../../../.." && pwd)"
OUTPUT_ROOT="/tmp/trendradar-e2e-output"
TODAY="$(date +%F)"
rm -rf "$OUTPUT_ROOT"
mkdir -p "$OUTPUT_ROOT/news" "$OUTPUT_ROOT/html/latest"
"$REPO_ROOT/.venv/bin/python" "$REPO_ROOT/tests/fixtures/create_news_db.py" "$OUTPUT_ROOT/news/$TODAY.db" --schema "$REPO_ROOT/trendradar/storage/schema.sql"
printf '<!doctype html><html><body><h1>E2E report</h1></body></html>\n' > "$OUTPUT_ROOT/html/latest/latest.html"
cd "$REPO_ROOT"
TRENDRADAR_OUTPUT_ROOT="$OUTPUT_ROOT" TRENDRADAR_API_KEY="e2e-key" \
  exec .venv/bin/python -m web_server --host 127.0.0.1 --port 8080
