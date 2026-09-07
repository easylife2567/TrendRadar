#!/usr/bin/env bash
# Consistent SQLite snapshots + encrypted restic upload to Cloudflare R2.
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
WEB_ENV="${TRENDRADAR_WEB_ENV:-/etc/trendradar/web.env}"
BACKUP_ENV="${TRENDRADAR_BACKUP_ENV:-/etc/trendradar/backup.env}"

[[ -r "$WEB_ENV" ]] || { echo "missing $WEB_ENV" >&2; exit 1; }
[[ -r "$BACKUP_ENV" ]] || { echo "missing $BACKUP_ENV" >&2; exit 1; }
set -a
source "$WEB_ENV"
source "$BACKUP_ENV"
set +a

: "${TRENDRADAR_OUTPUT_ROOT:?TRENDRADAR_OUTPUT_ROOT is required}"
: "${RESTIC_REPOSITORY:?RESTIC_REPOSITORY is required}"
: "${RESTIC_PASSWORD_FILE:?RESTIC_PASSWORD_FILE is required}"
: "${AWS_ACCESS_KEY_ID:?AWS_ACCESS_KEY_ID is required}"
: "${AWS_SECRET_ACCESS_KEY:?AWS_SECRET_ACCESS_KEY is required}"

command -v restic >/dev/null 2>&1 || { echo "restic is not installed" >&2; exit 1; }
STATUS_FILE="$TRENDRADAR_OUTPUT_ROOT/web/backup-status.json"
mkdir -p "$(dirname "$STATUS_FILE")"
SNAPSHOT_DIR="$(mktemp -d -t trendradar-backup.XXXXXX)"
cleanup() { rm -rf "$SNAPSHOT_DIR"; }
failed() {
    printf '{"status":"failed","completed_at":"%s","error":"backup failed; inspect journal"}\n' "$(date -u +%FT%TZ)" > "$STATUS_FILE"
}
trap cleanup EXIT
trap failed ERR

"$PROJECT_ROOT/.venv/bin/python" "$PROJECT_ROOT/deploy/wsl/create_snapshot.py" \
    --project-root "$PROJECT_ROOT" \
    --output-root "$TRENDRADAR_OUTPUT_ROOT" \
    --destination "$SNAPSHOT_DIR"

if ! restic snapshots >/dev/null 2>&1; then
    restic init
fi

(
    cd "$SNAPSHOT_DIR"
    restic backup . --tag trendradar --host "$(hostname)"
)
restic forget --tag trendradar --keep-daily 14 --keep-weekly 8 --keep-monthly 12 --prune
SNAPSHOT_ID="$(restic snapshots --tag trendradar --latest 1 --json | "$PROJECT_ROOT/.venv/bin/python" -c 'import json,sys; rows=json.load(sys.stdin); print(rows[-1]["short_id"] if rows else "")')"
printf '{"status":"succeeded","completed_at":"%s","snapshot_id":"%s","error":null}\n' \
    "$(date -u +%FT%TZ)" "$SNAPSHOT_ID" > "$STATUS_FILE"
chmod 0644 "$STATUS_FILE"
trap - ERR
echo "Encrypted backup completed: $SNAPSHOT_ID"
