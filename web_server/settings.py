"""
Web 层配置装载（design/03 §7、02-D9②）

唯一的配置入口：读 config.yaml `web:` 段，环境变量覆盖。
API Key 不进本模块——认证凭据统一由 web_server/auth.py 从环境变量解析。

运行模式（D9①）：
- "local"  桌面本机形态：仅 127.0.0.1，用户即机主，/setup 首启向导可用
- "server" 工作站/Docker 形态：面向公网访客，/setup 路由不注册，prod 下关 /docs
"""

from __future__ import annotations

import os
import warnings
from dataclasses import dataclass, field
from pathlib import Path

from mcp_server.services.parser_service import ParserService

VALID_PUBLIC_ACCESS_MODES = ("open", "public_daily")


@dataclass
class WebSettings:
    """web_server 运行配置（config.yaml `web:` 段 + 环境变量覆盖）"""

    project_root: Path
    mode: str = "server"                 # "local" | "server"（D9①）
    env: str = "dev"                     # "dev" | "prod"（TRENDRADAR_ENV；prod 关 /docs）
    enabled: bool = True
    host: str = "127.0.0.1"
    port: int = 8080
    require_read_key: bool = False
    public_access_mode: str = "open"     # "open" | "public_daily"（公网公开只读白名单）
    trust_proxy: bool = False            # 仅本机回环 + 显式开启时信任 CF-Connecting-IP / X-Forwarded-For
    cache_ttl_overrides: dict = field(default_factory=dict)
    output_root_override: Path | None = None  # 精确指向 output 目录
    data_root: Path | None = None        # 旧语义：包含 output/ 的目录，仅兼容一个版本

    @property
    def output_root(self) -> Path:
        """output/ 目录：所有按日分库与报告的根（D9② 路径解析集中于此）"""
        return self.output_root_override or (self.data_root or self.project_root) / "output"


def load_web_settings(project_root: Path | str | None = None, mode: str = "server") -> WebSettings:
    """
    装载 Web 配置。

    优先级：环境变量 > config.yaml `web:` 段 > 默认值。
    配置读取走 ParserService.parse_yaml_config（原始小写嵌套 YAML，与 MCP 工具层同一来源）。
    """
    root = Path(project_root) if project_root else Path(__file__).parent.parent

    web_cfg: dict = {}
    try:
        yaml_cfg = ParserService(str(root)).parse_yaml_config() or {}
        web_cfg = yaml_cfg.get("web") or {}
    except Exception as e:  # 配置缺失/损坏不阻断启动，按默认值运行
        print(f"Warning: 读取 config.yaml web 段失败，使用默认配置: {e}")

    def _env_bool(name: str, default: bool) -> bool:
        v = os.environ.get(name)
        if v is None:
            return default
        return v.strip().lower() in ("1", "true", "yes", "on")

    storage_local = ((yaml_cfg.get("storage") or {}).get("local") or {}) if 'yaml_cfg' in locals() else {}
    output_root_env = os.environ.get("TRENDRADAR_OUTPUT_ROOT", "").strip() or None
    data_root_env = os.environ.get("TRENDRADAR_DATA_ROOT", "").strip() or None
    data_root_cfg = str(web_cfg.get("data_root") or "").strip() or None
    storage_data_dir = str(storage_local.get("data_dir") or "").strip() or None

    output_root: Path | None = None
    if output_root_env:
        output_root = Path(output_root_env).expanduser()
    elif data_root_env:
        warnings.warn(
            "TRENDRADAR_DATA_ROOT is deprecated; use TRENDRADAR_OUTPUT_ROOT pointing to output itself",
            DeprecationWarning,
            stacklevel=2,
        )
        output_root = Path(data_root_env).expanduser() / "output"
    elif storage_data_dir:
        candidate = Path(storage_data_dir).expanduser()
        output_root = candidate if candidate.is_absolute() else root / candidate
    elif data_root_cfg:
        warnings.warn(
            "web.data_root is deprecated; use storage.local.data_dir or TRENDRADAR_OUTPUT_ROOT",
            DeprecationWarning,
            stacklevel=2,
        )
        output_root = Path(data_root_cfg).expanduser() / "output"

    raw_public_mode = (
        os.environ.get("TRENDRADAR_PUBLIC_ACCESS_MODE", "").strip().lower()
        or str(web_cfg.get("public_access_mode") or "").strip().lower()
        or "open"
    )
    if raw_public_mode not in VALID_PUBLIC_ACCESS_MODES:
        raise ValueError(
            f"未知 TRENDRADAR_PUBLIC_ACCESS_MODE: {raw_public_mode!r}（须为 {'|'.join(VALID_PUBLIC_ACCESS_MODES)}）"
        )

    raw_env = os.environ.get("TRENDRADAR_ENV", "dev").strip().lower() or "dev"
    if raw_env == "production":
        raw_env = "prod"

    return WebSettings(
        project_root=root,
        mode=mode,
        env=raw_env,
        enabled=_env_bool("TRENDRADAR_WEB_ENABLED", bool(web_cfg.get("enabled", True))),
        host=os.environ.get("TRENDRADAR_WEB_HOST", "").strip() or str(web_cfg.get("host", "127.0.0.1")),
        port=int(os.environ.get("TRENDRADAR_WEB_PORT", "").strip() or web_cfg.get("port", 8080)),
        require_read_key=_env_bool("TRENDRADAR_REQUIRE_READ_KEY", bool(web_cfg.get("require_read_key", False))),
        public_access_mode=raw_public_mode,
        trust_proxy=_env_bool("TRENDRADAR_TRUST_PROXY", bool(web_cfg.get("trust_proxy", False))),
        cache_ttl_overrides=dict(web_cfg.get("cache_ttl_overrides") or {}),
        output_root_override=output_root,
        data_root=None,
    )


def resolve_data_root(settings: WebSettings) -> Path:
    """
    解析数据根目录（D9②）。

    已弃用兼容函数。返回精确 output 目录；新代码直接使用 settings.output_root。
    """
    warnings.warn("resolve_data_root is deprecated; use settings.output_root", DeprecationWarning, stacklevel=2)
    return settings.output_root
