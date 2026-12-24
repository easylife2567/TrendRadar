#!/usr/bin/env bash
# Idempotent Cloudflare Tunnel (Token mode) setup for TrendRadar Web (127.0.0.1:8080 only).
# Security invariants:
#   - TUNNEL_TOKEN lives in /etc/trendradar/cloudflared.env (root:root 0600) via EnvironmentFile
#   - Token is NEVER passed on the command line (invisible to ps / /proc/<pid>/cmdline)
#   - Only Web (127.0.0.1:8080) should be configured as a Public Hostname; MCP (3333) is never exposed
set -euo pipefail

PROJECT_ROOT="/opt/trendradar"
RUN_USER="${SUDO_USER:-}"
SKIP_INSTALL=0
CLOUDFLARED_BIN=""

usage() {
    echo "Usage: sudo setup-tunnel.sh [--project-root PATH|--target PATH] --run-user USER [--skip-install] [--cloudflared-bin PATH]"
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --project-root|--target) PROJECT_ROOT="$2"; shift 2 ;;
        --run-user) RUN_USER="$2"; shift 2 ;;
        --skip-install) SKIP_INSTALL=1; shift ;;
        --cloudflared-bin) CLOUDFLARED_BIN="$2"; shift 2 ;;
        -h|--help) usage; exit 0 ;;
        *) echo "Unknown argument: $1" >&2; usage; exit 2 ;;
    esac
done

say() { printf '\n[%s] %s\n' "$(date +%H:%M:%S)" "$*"; }
fail() { echo "ERROR: $*" >&2; exit 1; }

[[ "$EUID" -eq 0 ]] || fail "setup-tunnel.sh must run with sudo"
[[ "$PROJECT_ROOT" = /* ]] || fail "--project-root must be an absolute path"
[[ "$RUN_USER" =~ ^[a-z_][a-z0-9_-]*$ ]] || fail "--run-user is required and must be a local user name"
[[ "$RUN_USER" != "root" ]] || fail "root is not a valid runtime user"
id "$RUN_USER" >/dev/null 2>&1 || fail "runtime user does not exist: $RUN_USER"
[[ -d /run/systemd/system ]] || fail "systemd is not running"

TEMPLATE_DIR="$PROJECT_ROOT/deploy/wsl"
UNIT_TEMPLATE="$TEMPLATE_DIR/trendradar-cloudflared.service.template"
ENV_EXAMPLE="$TEMPLATE_DIR/cloudflared.env.example"
[[ -f "$UNIT_TEMPLATE" ]] || fail "service template not found: $UNIT_TEMPLATE"
[[ -f "$ENV_EXAMPLE" ]] || fail "env template not found: $ENV_EXAMPLE"

install_cloudflared() {
    if command -v cloudflared >/dev/null 2>&1; then
        echo "cloudflared already installed: $(command -v cloudflared)"
        return 0
    fi
    command -v apt-get >/dev/null 2>&1 || fail "automatic install requires apt-get (Ubuntu/Debian); install cloudflared manually and pass --skip-install"
    command -v curl >/dev/null 2>&1 || fail "curl is required to install cloudflared"

    say "Installing cloudflared from official Cloudflare apt repository"
    install -d -m 0755 /usr/share/keyrings
    curl -fsSL https://pkg.cloudflare.com/cloudflare-main.gpg | tee /usr/share/keyrings/cloudflare-main.gpg >/dev/null
    chmod 0644 /usr/share/keyrings/cloudflare-main.gpg
    echo 'deb [signed-by=/usr/share/keyrings/cloudflare-main.gpg] https://pkg.cloudflare.com/cloudflared any main' \
        > /etc/apt/sources.list.d/cloudflared.list
    apt-get update -qq
    DEBIAN_FRONTEND=noninteractive apt-get install -y cloudflared
}

if [[ -z "$CLOUDFLARED_BIN" ]]; then
    if [[ "$SKIP_INSTALL" -eq 0 ]]; then
        install_cloudflared
    fi
    CLOUDFLARED_BIN="$(command -v cloudflared || true)"
fi

[[ -n "$CLOUDFLARED_BIN" && -x "$CLOUDFLARED_BIN" ]] || fail "cloudflared binary not found or not executable; install cloudflared or omit --skip-install"

ENV_DIR="/etc/trendradar"
TUNNEL_ENV="$ENV_DIR/cloudflared.env"
say "Preparing protected tunnel environment file ($TUNNEL_ENV)"
install -d -m 0700 -o root -g root "$ENV_DIR"
if [[ ! -f "$TUNNEL_ENV" ]]; then
    install -m 0600 -o root -g root "$ENV_EXAMPLE" "$TUNNEL_ENV"
else
    chown root:root "$TUNNEL_ENV"
    chmod 0600 "$TUNNEL_ENV"
fi

say "Rendering trendradar-cloudflared.service"
sed \
    -e "s|@RUN_USER@|$RUN_USER|g" \
    -e "s|@CLOUDFLARED_BIN@|$CLOUDFLARED_BIN|g" \
    "$UNIT_TEMPLATE" > /etc/systemd/system/trendradar-cloudflared.service
chmod 0644 /etc/systemd/system/trendradar-cloudflared.service

systemctl daemon-reload

TOKEN_VAL="$(sed -n 's/^TUNNEL_TOKEN=//p' "$TUNNEL_ENV" | tail -1 | tr -d '[:space:]')"
if [[ -n "$TOKEN_VAL" ]]; then
    say "Starting trendradar-cloudflared.service"
    systemctl enable trendradar-cloudflared.service
    systemctl restart trendradar-cloudflared.service
    sleep 1
    if systemctl is-active --quiet trendradar-cloudflared.service; then
        echo "trendradar-cloudflared.service is active."
    else
        journalctl -u trendradar-cloudflared.service -n 30 --no-pager || true
        fail "trendradar-cloudflared.service failed to stay active"
    fi
else
    say "Unit installed, waiting for TUNNEL_TOKEN"
    echo "Fill TUNNEL_TOKEN in $TUNNEL_ENV (root:600), then run:"
    echo "  sudo systemctl enable --now trendradar-cloudflared.service"
fi

say "Tunnel setup complete"
echo "Reminder:"
echo "  1. In Cloudflare Zero Trust Dashboard, map your Public Hostname ONLY to http://127.0.0.1:8080"
echo "  2. NEVER expose MCP port 3333 to the public internet."
echo "  3. Enable TRENDRADAR_PUBLIC_ACCESS_MODE=public_daily and TRENDRADAR_TRUST_PROXY=true in /etc/trendradar/web.env, then restart trendradar-web.service."
