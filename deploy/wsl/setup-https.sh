#!/usr/bin/env bash
# Idempotent Caddy HTTPS reverse-proxy setup for TrendRadar Web (127.0.0.1:8080 only).
# Security invariants:
#   - Reverse-proxies ONLY loopback TrendRadar Web upstream (default 127.0.0.1:8080)
#   - Explicitly refuses MCP port 3333 and any non-loopback upstream
#   - Strips client-supplied CF-Connecting-IP and overwrites X-Forwarded-For / X-Real-IP with {remote_host}
#   - Hardens /var/lib/caddy (0700) and Caddy systemd drop-in (UMask=0077, ProtectSystem=full, etc.)
set -euo pipefail

PROJECT_ROOT="/opt/trendradar"
DOMAIN=""
ACME_EMAIL=""
UPSTREAM="127.0.0.1:8080"
SKIP_INSTALL=0
RENDER_ONLY=""

MANAGED_MARKER="# Managed by TrendRadar deploy/wsl/setup-https.sh"

usage() {
    cat <<'EOF'
Usage: sudo setup-https.sh --domain DOMAIN [--email EMAIL] [--project-root PATH|--target PATH] [--upstream HOST:PORT] [--skip-install] [--render-only PATH]

Options:
  --domain DOMAIN       Required FQDN for automatic HTTPS (e.g. zrjcuc.xyz)
  --email EMAIL         Optional ACME contact email for Let's Encrypt expiry alerts
  --project-root PATH   TrendRadar checkout directory (default: /opt/trendradar)
  --target PATH         Alias for --project-root
  --upstream HOST:PORT  Loopback Web upstream only (default: 127.0.0.1:8080; port 3333 forbidden)
  --skip-install        Skip apt installation of Caddy (use pre-installed binary)
  --render-only PATH    Render and validate parameters into PATH without modifying system state
  -h, --help            Show this help message
EOF
}

say() { printf '\n[%s] %s\n' "$(date +%H:%M:%S)" "$*"; }
fail() { echo "ERROR: $*" >&2; exit 1; }
usage_fail() { echo "ERROR: $*" >&2; usage >&2; exit 2; }

require_arg() {
    local flag="$1"
    local count="$2"
    [[ "$count" -ge 2 ]] || usage_fail "Missing value for $flag"
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --domain)
            require_arg "$1" "$#"
            DOMAIN="$2"
            shift 2
            ;;
        --email)
            require_arg "$1" "$#"
            ACME_EMAIL="$2"
            shift 2
            ;;
        --project-root|--target)
            require_arg "$1" "$#"
            PROJECT_ROOT="$2"
            shift 2
            ;;
        --upstream)
            require_arg "$1" "$#"
            UPSTREAM="$2"
            shift 2
            ;;
        --skip-install)
            SKIP_INSTALL=1
            shift
            ;;
        --render-only)
            require_arg "$1" "$#"
            RENDER_ONLY="$2"
            shift 2
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        *)
            usage_fail "Unknown argument: $1"
            ;;
    esac
done

validate_domain() {
    local raw="$1"
    [[ -n "$raw" ]] || usage_fail "--domain is required"
    if [[ ${#raw} -gt 253 ]]; then
        fail "invalid --domain (exceeds 253 characters): $raw"
    fi
    if [[ ! "$raw" =~ ^([A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,63}$ ]]; then
        fail "invalid --domain (must be a plain FQDN without scheme, wildcard, port, path, or whitespace): $raw"
    fi
    DOMAIN="$(printf '%s' "$raw" | tr '[:upper:]' '[:lower:]')"
}

validate_email() {
    local raw="$1"
    [[ -n "$raw" ]] || return 0
    if [[ ! "$raw" =~ ^[A-Za-z0-9._%+-]+@([A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,63}$ ]]; then
        fail "invalid --email address: $raw"
    fi
}

validate_upstream() {
    local raw="$1"
    local port=""
    if [[ "$raw" =~ ^127\.0\.0\.1:([0-9]{1,5})$ ]]; then
        port="${BASH_REMATCH[1]}"
    elif [[ "$raw" =~ ^\[::1\]:([0-9]{1,5})$ ]]; then
        port="${BASH_REMATCH[1]}"
    else
        fail "invalid --upstream (only loopback 127.0.0.1:PORT or [::1]:PORT is allowed): $raw"
    fi
    # Reject leading zeros like 08080 and out-of-range ports
    if [[ "$port" =~ ^0 ]] || (( 10#$port < 1 || 10#$port > 65535 )); then
        fail "invalid --upstream port (must be 1-65535): $raw"
    fi
    if [[ "$port" == "3333" ]]; then
        fail "refusing to proxy MCP port 3333; only loopback TrendRadar Web (default 127.0.0.1:8080) may be exposed"
    fi
}

render_caddyfile() {
    local template_path="$1"
    local output_path="$2"
    local email_line=""
    if [[ -n "$ACME_EMAIL" ]]; then
        email_line=$'\temail '"$ACME_EMAIL"$'\n'
    fi

    local content
    content="$(cat "$template_path")"
    content="${content//@DOMAIN@/$DOMAIN}"
    content="${content//@UPSTREAM@/$UPSTREAM}"
    content="${content//@ACME_EMAIL_LINE@/$email_line}"
    printf '%s\n' "$content" > "$output_path"
}

validate_domain "$DOMAIN"
validate_email "$ACME_EMAIL"
validate_upstream "$UPSTREAM"
[[ "$PROJECT_ROOT" = /* ]] || fail "--project-root must be an absolute path"

TEMPLATE_PATH="$PROJECT_ROOT/deploy/wsl/Caddyfile.template"
[[ -f "$TEMPLATE_PATH" ]] || fail "Caddyfile template not found: $TEMPLATE_PATH"

if [[ -n "$RENDER_ONLY" ]]; then
    render_parent="$(dirname "$RENDER_ONLY")"
    [[ -d "$render_parent" ]] || fail "output directory does not exist for --render-only: $render_parent"
    render_caddyfile "$TEMPLATE_PATH" "$RENDER_ONLY"
    echo "Rendered Caddyfile to $RENDER_ONLY (domain=$DOMAIN, upstream=$UPSTREAM)"
    exit 0
fi

[[ "$EUID" -eq 0 ]] || fail "setup-https.sh must run with sudo"
[[ -d /run/systemd/system ]] || fail "systemd is not running"

install_caddy() {
    if command -v caddy >/dev/null 2>&1; then
        echo "caddy already installed: $(command -v caddy) ($(caddy version 2>/dev/null || echo unknown))"
        return 0
    fi
    command -v apt-get >/dev/null 2>&1 || fail "automatic install requires apt-get (Ubuntu/Debian); install caddy manually and pass --skip-install"

    say "Installing Caddy from official Debian/Ubuntu apt repository"
    apt-get update -qq
    DEBIAN_FRONTEND=noninteractive apt-get install -y \
        debian-keyring debian-archive-keyring apt-transport-https curl gnupg
    install -d -m 0755 /usr/share/keyrings
    curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' \
        | gpg --dearmor --yes -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
    chmod 0644 /usr/share/keyrings/caddy-stable-archive-keyring.gpg
    curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' \
        | tee /etc/apt/sources.list.d/caddy-stable.list >/dev/null
    chmod 0644 /etc/apt/sources.list.d/caddy-stable.list
    apt-get update -qq
    DEBIAN_FRONTEND=noninteractive apt-get install -y caddy
}

if [[ "$SKIP_INSTALL" -eq 0 ]]; then
    install_caddy
fi

CADDY_BIN="$(command -v caddy || true)"
[[ -n "$CADDY_BIN" && -x "$CADDY_BIN" ]] || fail "caddy binary not found or not executable; install caddy or omit --skip-install"

CADDY_DIR="/etc/caddy"
CADDYFILE="$CADDY_DIR/Caddyfile"
CADDY_TMP="$CADDY_DIR/.Caddyfile.trendradar.tmp.$$"
trap 'rm -f "$CADDY_TMP"' EXIT

say "Rendering and validating $CADDYFILE"
install -d -m 0755 "$CADDY_DIR"
render_caddyfile "$TEMPLATE_PATH" "$CADDY_TMP"
"$CADDY_BIN" validate --config "$CADDY_TMP" --adapter caddyfile

if [[ -f "$CADDYFILE" ]] && ! grep -qF "$MANAGED_MARKER" "$CADDYFILE"; then
    backup_path="${CADDYFILE}.bak.$(date +%Y%m%d%H%M%S)"
    cp -p "$CADDYFILE" "$backup_path"
    echo "Existing non-TrendRadar Caddyfile backed up to: $backup_path"
fi

mv "$CADDY_TMP" "$CADDYFILE"
trap - EXIT
if getent group caddy >/dev/null 2>&1; then
    chown root:caddy "$CADDYFILE"
    chmod 0640 "$CADDYFILE"
else
    chown root:root "$CADDYFILE"
    chmod 0644 "$CADDYFILE"
fi

say "Hardening Caddy certificate storage and systemd drop-in"
if id caddy >/dev/null 2>&1; then
    install -d -m 0700 -o caddy -g caddy /var/lib/caddy
    chmod 0700 /var/lib/caddy
fi

DROPIN_DIR="/etc/systemd/system/caddy.service.d"
DROPIN_FILE="$DROPIN_DIR/trendradar-hardening.conf"
DROPIN_TMP="$(mktemp)"
cat > "$DROPIN_TMP" <<'EOF'
# Managed by TrendRadar deploy/wsl/setup-https.sh
# Minimal systemd hardening without breaking port 80/443 binding or /var/lib/caddy cert writes
[Unit]
After=network-online.target trendradar-web.service
Wants=network-online.target

[Service]
UMask=0077
NoNewPrivileges=true
ProtectSystem=full
ProtectHome=true
PrivateTmp=true
PrivateDevices=true
ReadWritePaths=/var/lib/caddy
EOF

DROPIN_CHANGED=0
install -d -m 0755 "$DROPIN_DIR"
if [[ ! -f "$DROPIN_FILE" ]] || ! cmp -s "$DROPIN_TMP" "$DROPIN_FILE"; then
    install -m 0644 -o root -g root "$DROPIN_TMP" "$DROPIN_FILE"
    DROPIN_CHANGED=1
fi
rm -f "$DROPIN_TMP"

say "Validating final Caddyfile and applying systemd state"
"$CADDY_BIN" validate --config "$CADDYFILE" --adapter caddyfile
systemctl daemon-reload
systemctl enable caddy

if systemctl is-active --quiet caddy; then
    if [[ "$DROPIN_CHANGED" -eq 1 ]]; then
        systemctl restart caddy
    else
        systemctl reload caddy || systemctl restart caddy
    fi
else
    systemctl start caddy
fi

sleep 1
if systemctl is-active --quiet caddy; then
    echo "caddy.service is active."
else
    journalctl -u caddy -n 30 --no-pager || true
    fail "caddy.service failed to stay active"
fi

check_web_env() {
    local web_env="/etc/trendradar/web.env"
    local missing=()
    if [[ ! -r "$web_env" ]]; then
        missing+=("file $web_env not found (run install.sh first)")
    else
        local env_val pub_mode trust_val read_key
        env_val="$(sed -n 's/^TRENDRADAR_ENV=//p' "$web_env" | tail -1 | tr -d '[:space:]' | tr '[:upper:]' '[:lower:]')"
        pub_mode="$(sed -n 's/^TRENDRADAR_PUBLIC_ACCESS_MODE=//p' "$web_env" | tail -1 | tr -d '[:space:]' | tr '[:upper:]' '[:lower:]')"
        trust_val="$(sed -n 's/^TRENDRADAR_TRUST_PROXY=//p' "$web_env" | tail -1 | tr -d '[:space:]' | tr '[:upper:]' '[:lower:]')"
        read_key="$(sed -n 's/^TRENDRADAR_REQUIRE_READ_KEY=//p' "$web_env" | tail -1 | tr -d '[:space:]' | tr '[:upper:]' '[:lower:]')"

        if [[ "$env_val" != "prod" && "$env_val" != "production" ]]; then
            missing+=("TRENDRADAR_ENV=prod")
        fi
        if [[ "$pub_mode" != "public_daily" && "$read_key" != "true" && "$read_key" != "1" && "$read_key" != "yes" && "$read_key" != "on" ]]; then
            missing+=("TRENDRADAR_PUBLIC_ACCESS_MODE=public_daily")
        fi
        if [[ "$trust_val" != "true" && "$trust_val" != "1" && "$trust_val" != "yes" && "$trust_val" != "on" ]]; then
            missing+=("TRENDRADAR_TRUST_PROXY=true")
        fi
    fi

    if [[ ${#missing[@]} -gt 0 ]]; then
        say "Action recommended: update /etc/trendradar/web.env for public HTTPS"
        echo "Missing or non-public settings detected (existing secrets left untouched):"
        for item in "${missing[@]}"; do
            echo "  - $item"
        done
        echo "Edit /etc/trendradar/web.env with sudoedit and apply:"
        echo "  sudoedit /etc/trendradar/web.env"
        echo "  sudo systemctl restart trendradar-web.service"
    else
        echo "Verified /etc/trendradar/web.env has production + proxy-aware public access settings."
    fi
}

check_web_env

if systemctl is-active --quiet trendradar-cloudflared.service 2>/dev/null; then
    say "WARNING: trendradar-cloudflared.service is also active"
    echo "Running both direct Caddy HTTPS and Cloudflare Tunnel creates two public entrypoints."
    echo "Disable the unused tunnel service if you switched to direct HTTPS:"
    echo "  sudo systemctl disable --now trendradar-cloudflared.service"
fi

say "HTTPS setup complete for https://$DOMAIN -> http://$UPSTREAM"
echo "Firewall / Cloud Security Group checklist:"
echo "  - Allow inbound TCP 80  (ACME HTTP-01 challenge + automatic 308 redirect to HTTPS)"
echo "  - Allow inbound TCP 443 (HTTPS public traffic)"
echo "  - Keep TCP 8080 and TCP 3333 CLOSED externally (loopback only)"
echo ""
echo "Post-deploy verification commands:"
echo "  dig +short $DOMAIN A"
echo "  curl -I http://$DOMAIN/"
echo "  curl -fsS https://$DOMAIN/api/daily/latest/overview | head -c 200"
echo "  curl -s -o /dev/null -w '%{http_code}\n' https://$DOMAIN/api/system/status   # expect 401"
echo "  curl -s -o /dev/null -w '%{http_code}\n' https://$DOMAIN/docs                # expect 404"
echo "  ss -lntp | grep -E ':(80|443|8080|3333)'"
