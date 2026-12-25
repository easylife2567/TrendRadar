#!/usr/bin/env bash
# Idempotent WSL/systemd installation for the Track A Web service.
set -euo pipefail

PROJECT_ROOT="/opt/trendradar"
RUN_USER="${SUDO_USER:-}"
TIMER_MINUTES=15
WITH_MCP=0
UPGRADE=0

usage() {
    echo "Usage: sudo install.sh [--project-root PATH|--target PATH] --run-user USER [--timer 15|30] [--with-mcp] [--upgrade]"
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --project-root|--target) PROJECT_ROOT="$2"; shift 2 ;;
        --run-user) RUN_USER="$2"; shift 2 ;;
        --timer) TIMER_MINUTES="$2"; shift 2 ;;
        --with-mcp) WITH_MCP=1; shift ;;
        --upgrade) UPGRADE=1; shift ;;
        -h|--help) usage; exit 0 ;;
        *) echo "Unknown argument: $1" >&2; usage; exit 2 ;;
    esac
done

say() { printf '\n[%s] %s\n' "$(date +%H:%M:%S)" "$*"; }
fail() { echo "ERROR: $*" >&2; exit 1; }

[[ "$EUID" -eq 0 ]] || fail "installer must run with sudo"
[[ "$PROJECT_ROOT" = /* ]] || fail "--project-root must be an absolute path"
[[ "$RUN_USER" =~ ^[a-z_][a-z0-9_-]*$ ]] || fail "--run-user is required and must be a local user name"
[[ "$RUN_USER" != "root" ]] || fail "root is not a valid runtime user"
id "$RUN_USER" >/dev/null 2>&1 || fail "runtime user does not exist: $RUN_USER"
[[ "$TIMER_MINUTES" == "15" || "$TIMER_MINUTES" == "30" ]] || fail "--timer must be 15 or 30"
[[ -d /run/systemd/system ]] || fail "systemd is not running; enable it in /etc/wsl.conf and restart WSL"
[[ -f "$PROJECT_ROOT/pyproject.toml" ]] || fail "pyproject.toml not found below $PROJECT_ROOT"
command -v uv >/dev/null 2>&1 || fail "uv is required"
command -v openssl >/dev/null 2>&1 || fail "openssl is required"
command -v curl >/dev/null 2>&1 || fail "curl is required"

TEMPLATE_DIR="$PROJECT_ROOT/deploy/wsl"
ENV_DIR="/etc/trendradar"
WEB_ENV="$ENV_DIR/web.env"
BACKUP_ENV="$ENV_DIR/backup.env"
OUTPUT_ROOT="$PROJECT_ROOT/output"

if [[ -r "$WEB_ENV" ]]; then
    EXISTING_OUTPUT="$(sed -n 's/^TRENDRADAR_OUTPUT_ROOT=//p' "$WEB_ENV" | tail -1)"
    [[ -z "$EXISTING_OUTPUT" ]] || OUTPUT_ROOT="$EXISTING_OUTPUT"
fi
[[ "$OUTPUT_ROOT" = /* ]] || OUTPUT_ROOT="$PROJECT_ROOT/$OUTPUT_ROOT"

say "Preparing output ownership"
install -d -m 0750 -o "$RUN_USER" -g "$RUN_USER" "$OUTPUT_ROOT"
for name in news rss html txt web meta; do
    install -d -m 0750 -o "$RUN_USER" -g "$RUN_USER" "$OUTPUT_ROOT/$name"
done

say "Synchronizing the locked Python environment"
cd "$PROJECT_ROOT"
uv sync --locked
if [[ "$UPGRADE" -eq 1 ]]; then
    echo "Upgrade mode reused the existing checkout and refreshed locked dependencies."
fi

say "Writing protected environment files"
install -d -m 0700 -o root -g root "$ENV_DIR"
if [[ ! -f "$WEB_ENV" ]]; then
    umask 077
    {
        echo "TRENDRADAR_API_KEY=$(openssl rand -hex 32)"
        echo "AI_API_KEY="
        echo "TRENDRADAR_ENV=prod"
        echo "TRENDRADAR_OUTPUT_ROOT=$OUTPUT_ROOT"
        echo "LOCAL_RETENTION_DAYS=90"
        echo "# 公网 HTTPS（Caddy / Cloudflare Tunnel）+ public_daily 推荐配置："
        echo "#   TRENDRADAR_ENV=prod                 # 生产模式关闭 /docs 与 /redoc（亦兼容 production）"
        echo "#   TRENDRADAR_PUBLIC_ACCESS_MODE=public_daily  # 每日全景公开只读，写与运维接口锁定 X-API-Key"
        echo "#   TRENDRADAR_TRUST_PROXY=true         # 仅在 127.0.0.1 回环反代下按真实客户端 IP 限流"
        echo "# TRENDRADAR_PUBLIC_ACCESS_MODE=public_daily"
        echo "# TRENDRADAR_TRUST_PROXY=true"
        echo "# 若改用全站私密访问（配合 Cloudflare Access），可开启："
        echo "# TRENDRADAR_REQUIRE_READ_KEY=true"
    } > "$WEB_ENV"
else
    grep -q '^TRENDRADAR_API_KEY=' "$WEB_ENV" || echo "TRENDRADAR_API_KEY=$(openssl rand -hex 32)" >> "$WEB_ENV"
    grep -q '^AI_API_KEY=' "$WEB_ENV" || echo "AI_API_KEY=" >> "$WEB_ENV"
    grep -q '^TRENDRADAR_ENV=' "$WEB_ENV" || echo "TRENDRADAR_ENV=prod" >> "$WEB_ENV"
    grep -q '^TRENDRADAR_OUTPUT_ROOT=' "$WEB_ENV" || echo "TRENDRADAR_OUTPUT_ROOT=$OUTPUT_ROOT" >> "$WEB_ENV"
    grep -q '^LOCAL_RETENTION_DAYS=' "$WEB_ENV" || echo "LOCAL_RETENTION_DAYS=90" >> "$WEB_ENV"
fi
chmod 0600 "$WEB_ENV"
if [[ ! -f "$BACKUP_ENV" ]]; then
    install -m 0600 "$TEMPLATE_DIR/backup.env.example" "$BACKUP_ENV"
fi

say "Rendering fixed systemd units"
render() {
    sed \
        -e "s|@PROJECT_ROOT@|$PROJECT_ROOT|g" \
        -e "s|@RUN_USER@|$RUN_USER|g" \
        -e "s|@WEB_PORT@|8080|g" \
        -e "s|@MCP_PORT@|3333|g" \
        -e "s|@OUTPUT_ROOT@|$OUTPUT_ROOT|g" \
        -e "s|@TIMER_MINUTES@|$TIMER_MINUTES|g" \
        "$1" > "/etc/systemd/system/$2"
}
render "$TEMPLATE_DIR/trendradar-web.service.template" trendradar-web.service
render "$TEMPLATE_DIR/trendradar-scheduler.service.template" trendradar-scheduler.service
render "$TEMPLATE_DIR/trendradar-crawl.service.template" trendradar-crawl.service
render "$TEMPLATE_DIR/trendradar-scheduler.timer" trendradar-scheduler.timer
render "$TEMPLATE_DIR/trendradar-backup.service.template" trendradar-backup.service
render "$TEMPLATE_DIR/trendradar-backup.timer" trendradar-backup.timer
render "$TEMPLATE_DIR/trendradar-restore-check.service.template" trendradar-restore-check.service
render "$TEMPLATE_DIR/trendradar-restore-check.timer" trendradar-restore-check.timer
if [[ "$WITH_MCP" -eq 1 ]]; then
    render "$TEMPLATE_DIR/trendradar-mcp.service.template" trendradar-mcp.service
fi

say "Installing narrow polkit authorization"
POLKIT_RULE="/etc/polkit-1/rules.d/50-trendradar.rules"
install -d -m 0755 /etc/polkit-1/rules.d
{
    echo "polkit.addRule(function(action, subject) {"
    echo "  if (action.id == 'org.freedesktop.systemd1.manage-units' && subject.user == '$RUN_USER') {"
    echo "    var unit = action.lookup('unit');"
    echo "    var verb = action.lookup('verb');"
    echo "    if (verb == 'start' && (unit == 'trendradar-scheduler.service' || unit == 'trendradar-crawl.service')) return polkit.Result.YES;"
    echo "  }"
    echo "});"
} > "$POLKIT_RULE"
chmod 0644 "$POLKIT_RULE"

say "Starting loopback-only services"
systemctl daemon-reload
systemctl enable trendradar-web.service trendradar-scheduler.timer
systemctl restart trendradar-web.service
systemctl restart trendradar-scheduler.timer
if [[ "$WITH_MCP" -eq 1 ]]; then
    systemctl enable trendradar-mcp.service
    systemctl restart trendradar-mcp.service
else
    systemctl disable --now trendradar-mcp.service 2>/dev/null || true
fi

if grep -q '^RESTIC_REPOSITORY=.\+' "$BACKUP_ENV" && grep -q '^AWS_ACCESS_KEY_ID=.\+' "$BACKUP_ENV"; then
    command -v restic >/dev/null 2>&1 || fail "backup.env is configured but restic is not installed"
    systemctl enable --now trendradar-backup.timer trendradar-restore-check.timer
else
    echo "Backup timers are installed but disabled until $BACKUP_ENV is configured."
fi

wait_for_web_health() {
    local url="${1:-http://127.0.0.1:8080/api/system/status}"
    local timeout="${2:-30}"
    local interval="${3:-1}"
    local elapsed=0
    local env_file="${WEB_ENV:-}"
    local api_key=""
    if [[ -n "$env_file" && -r "$env_file" ]]; then
        api_key="$(sed -n 's/^TRENDRADAR_API_KEY=//p' "$env_file" | tail -1 | tr -d '[:space:]')"
    fi

    _probe_web() {
        if [[ -n "$api_key" ]]; then
            printf 'header = "X-API-Key: %s"\n' "$api_key" | curl -fsS --max-time 2 -K - "$url" >/dev/null 2>&1
        else
            curl -fsS --max-time 2 "$url" >/dev/null 2>&1
        fi
    }

    say "Waiting for Web API health check (timeout ${timeout}s)"
    while (( elapsed < timeout )); do
        if systemctl is-failed --quiet trendradar-web.service; then
            journalctl -u trendradar-web.service -n 30 --no-pager || true
            fail "trendradar-web.service entered failed state; inspect with: journalctl -u trendradar-web.service -n 50 --no-pager"
        fi
        if _probe_web && systemctl is-active --quiet trendradar-web.service; then
            echo "Web API health check passed (${elapsed}s): $url"
            return 0
        fi
        sleep "$interval"
        elapsed=$((elapsed + interval))
    done

    if systemctl is-failed --quiet trendradar-web.service; then
        journalctl -u trendradar-web.service -n 30 --no-pager || true
        fail "trendradar-web.service entered failed state; inspect with: journalctl -u trendradar-web.service -n 50 --no-pager"
    fi
    if _probe_web && systemctl is-active --quiet trendradar-web.service; then
        echo "Web API health check passed (${elapsed}s): $url"
        return 0
    fi

    journalctl -u trendradar-web.service -n 30 --no-pager || true
    fail "Web API health check timed out after ${timeout}s ($url); inspect logs with: journalctl -u trendradar-web.service -n 50 --no-pager"
}

wait_for_web_health \
    "${WEB_HEALTH_URL:-http://127.0.0.1:8080/api/system/status}" \
    "${WEB_HEALTH_TIMEOUT:-30}" \
    "${WEB_HEALTH_INTERVAL:-1}"

say "Installation complete"
echo "Web and MCP remain bound to loopback. From macOS use:"
echo "  ssh -N -L 8080:127.0.0.1:8080 <windows-host>"
echo "For direct public HTTPS (Caddy), run: sudo bash $TEMPLATE_DIR/setup-https.sh --domain <your-domain>"
echo "Set AI_API_KEY in $WEB_ENV and R2/restic credentials in $BACKUP_ENV."
