#!/usr/bin/env bash
# TrendRadar WSL/Linux 卸载：停用并移除 systemd 单元、受管 Caddy 配置与可选 /etc/trendradar
# 数据安全：不动 output/（新闻库与报告），不动仓库本体；web.env 默认保留（含 key）；绝不误删非 TrendRadar 管理的 Caddy 配置
set -uo pipefail

KEEP_ENV=1
PURGE_HTTPS=0
CADDY_MANAGED_MARKER="# Managed by TrendRadar deploy/wsl/setup-https.sh"

usage() {
    cat <<'EOF'
Usage: sudo uninstall.sh [--purge-env] [--purge-https]

Options:
  --purge-env    同时删除 /etc/trendradar（含 web.env / backup.env 等密钥文件）
  --purge-https  同时删除由 TrendRadar setup-https.sh 生成的受管 /etc/caddy/Caddyfile
                 （默认仅停用受管 caddy 并移除 TrendRadar 加固 drop-in；第三方 Caddyfile 绝不触碰）
  -h, --help     显示本帮助信息
EOF
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --purge-env) KEEP_ENV=0; shift ;;
        --purge-https) PURGE_HTTPS=1; shift ;;
        -h|--help) usage; exit 0 ;;
        *) echo "Unknown argument: $1" >&2; usage >&2; exit 2 ;;
    esac
done

cleanup_managed_caddy() {
    local caddyfile="${1:-/etc/caddy/Caddyfile}"
    local dropin="${2:-/etc/systemd/system/caddy.service.d/trendradar-hardening.conf}"
    local purge_https="${3:-0}"
    local dropin_dir
    dropin_dir="$(dirname "$dropin")"

    if [[ -f "$dropin" ]] && grep -qF "$CADDY_MANAGED_MARKER" "$dropin"; then
        rm -f "$dropin"
        rmdir "$dropin_dir" 2>/dev/null || true
        echo "已移除 TrendRadar Caddy 加固 drop-in：${dropin}"
    fi

    if [[ -f "$caddyfile" ]] && grep -qF "$CADDY_MANAGED_MARKER" "$caddyfile"; then
        echo "检测到 TrendRadar 受管 Caddy 配置，正在停用 caddy.service..."
        systemctl disable --now caddy.service 2>/dev/null || true
        if [[ "$purge_https" -eq 1 ]]; then
            rm -f "$caddyfile"
            echo "已删除受管 ${caddyfile}（--purge-https）"
        else
            echo "保留受管 ${caddyfile}（--purge-https 一并删除）"
        fi
    elif [[ -f "$caddyfile" ]]; then
        echo "检测到非 TrendRadar 管理的 ${caddyfile}，已跳过 caddy.service 停用与配置清理。"
    fi
}

echo "停止并禁用服务..."
systemctl disable --now trendradar-web.service 2>/dev/null || true
systemctl disable --now trendradar-scheduler.timer 2>/dev/null || true
systemctl disable --now trendradar-backup.timer 2>/dev/null || true
systemctl disable --now trendradar-restore-check.timer 2>/dev/null || true
systemctl disable --now trendradar-mcp.service 2>/dev/null || true
systemctl disable --now trendradar-cloudflared.service 2>/dev/null || true

cleanup_managed_caddy "/etc/caddy/Caddyfile" "/etc/systemd/system/caddy.service.d/trendradar-hardening.conf" "$PURGE_HTTPS"

echo "移除单元文件..."
rm -f /etc/systemd/system/trendradar-web.service \
      /etc/systemd/system/trendradar-scheduler.service \
      /etc/systemd/system/trendradar-scheduler.timer \
      /etc/systemd/system/trendradar-crawl.service \
      /etc/systemd/system/trendradar-backup.service \
      /etc/systemd/system/trendradar-backup.timer \
      /etc/systemd/system/trendradar-restore-check.service \
      /etc/systemd/system/trendradar-restore-check.timer \
      /etc/systemd/system/trendradar-mcp.service \
      /etc/systemd/system/trendradar-cloudflared.service
rm -f /etc/polkit-1/rules.d/50-trendradar.rules
systemctl daemon-reload
systemctl reset-failed 2>/dev/null || true

if [[ $KEEP_ENV -eq 1 ]]; then
    echo "保留 /etc/trendradar/web.env（--purge-env 一并删除）"
else
    rm -rf /etc/trendradar
    echo "已删除 /etc/trendradar"
fi
echo "卸载完成。output/ 数据未动；重装运行 install.sh 即可。"
