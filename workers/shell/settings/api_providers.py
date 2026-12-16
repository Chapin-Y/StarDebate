"""API 服务商预设注册表 v1.0

所有预置服务商均提供 OpenAI Chat Completions 兼容端点，
接入新服务商只需在此表登记（id / 名称 / 端点 / 模型清单）。

统一从此模块取数，禁止在其他文件硬编码服务商信息：
  - workers/shell/settings/pages/api_config.py   （UI 构建）
  - workers/platform/app_config/config_manager.py   （配置读写 / 迁移 / 展开）
  - workers/shell/settings/api_test_worker.py    （连接测试）

配置存储结构（api_config.json，v3.1 起）：
  {
      "active_provider": "deepseek",
      "providers": {
          "deepseek": {"api_key": "...", "model": "..."},
          "qwen":     {...}, "kimi": {...}, "zhipu": {...},
          "custom":   {"api_url": "...", "api_key": "...", "model": "..."}
      },
      "provider_type": "api",
      ...其余公共键（max_tokens / temperature / webai_*）...
  }

兼容函数：
  - migrate_config(raw)  旧扁平结构 → 分桶结构（首次读取时调用）
  - expand_config(cfg)   分桶结构 → 扁平视图（消费端零改动）
"""

# ── 服务商 ID 常量 ──
PROVIDER_DEEPSEEK = "deepseek"
PROVIDER_QWEN = "qwen"
PROVIDER_KIMI = "kimi"
PROVIDER_ZHIPU = "zhipu"
PROVIDER_CUSTOM = "custom"

DEFAULT_ACTIVE_PROVIDER = PROVIDER_DEEPSEEK

# ── 预设注册表 ──
# web_supported: 是否存在对应的网页版（Playwright）Provider。
#   目前仅 DeepSeek 有网页版，其余服务商必须走 API 模式。
API_PROVIDERS = {
    PROVIDER_DEEPSEEK: {
        "name": "DeepSeek",
        "api_url": "https://api.deepseek.com/v1/chat/completions",
        "default_model": "deepseek-v4-flash",
        "models": ["deepseek-v4-flash", "deepseek-v4", "deepseek-reasoner"],
        "web_supported": True,
    },
    PROVIDER_QWEN: {
        "name": "通义千问",
        # 官方文档「其他 AI 工具」：按量计费的 OpenAI 兼容端点为
        # https://maas.qianwenaiapi.com/compatible-mode/v1 （无区域前缀）
        # Token Plan 为 https://token-plan.maas.qianwenaiapi.com/compatible-mode/v1
        "api_url": "https://maas.qianwenaiapi.com/compatible-mode/v1/chat/completions",
        "default_model": "qwen3.8-max",
        "models": ["qwen3.8-max", "qwen3.8-flash"],
        "web_supported": False,
    },
    PROVIDER_KIMI: {
        "name": "Kimi（月之暗面）",
        "api_url": "https://api.moonshot.cn/v1/chat/completions",
        "default_model": "moonshot-v1-8k",
        "models": ["moonshot-v1-8k", "moonshot-v1-32k", "moonshot-v1-128k"],
        "web_supported": False,
    },
    PROVIDER_ZHIPU: {
        "name": "智谱 GLM",
        "api_url": "https://open.bigmodel.cn/api/paas/v4/chat/completions",
        "default_model": "glm-4-flash",
        "models": ["glm-4-flash", "glm-4-air", "glm-4-plus"],
        "web_supported": False,
    },
    PROVIDER_CUSTOM: {
        "name": "自定义",
        "api_url": "",
        "default_model": "",
        "models": [],
        "web_supported": False,
    },
}


def get_provider(provider_id: str) -> dict:
    """获取服务商预设；未知 ID 回退到自定义，保证调用方永不 KeyError"""
    return API_PROVIDERS.get(provider_id, API_PROVIDERS[PROVIDER_CUSTOM])


_FALLBACK_API_DEFAULTS = {
    "active_provider": DEFAULT_ACTIVE_PROVIDER,
    "provider_type": "auto",
    "max_tokens": 16384,
    "temperature": 0.7,
    "webai_timeout": 60,
    "webai_max_retries": 2,
}


def default_api_config() -> dict:
    """API 配置默认值（唯一来源：随包 config.defaults.json 的 api 分区）。"""
    import copy

    base = copy.deepcopy(_FALLBACK_API_DEFAULTS)
    base["providers"] = {pid: {} for pid in API_PROVIDERS}
    try:
        from workers.platform.app_config.config_paths import get_default_section
        section = get_default_section("api")
    except Exception:
        section = {}
    if isinstance(section, dict):
        for key, value in section.items():
            if key == "providers":
                continue
            base[key] = copy.deepcopy(value)
        defaults_providers = section.get("providers")
        if isinstance(defaults_providers, dict):
            for pid, bucket in defaults_providers.items():
                if isinstance(bucket, dict):
                    merged = dict(base["providers"].get(pid) or {})
                    merged.update(copy.deepcopy(bucket))
                    base["providers"][pid] = merged
    for pid in API_PROVIDERS:
        base["providers"].setdefault(pid, {})
    return base


def get_provider_name(provider_id: str) -> str:
    """获取服务商显示名"""
    return get_provider(provider_id)["name"]


def is_preset(provider_id: str) -> bool:
    """是否为预置服务商（非自定义）"""
    return provider_id in API_PROVIDERS and provider_id != PROVIDER_CUSTOM


def web_supported(provider_id: str) -> bool:
    """该服务商是否有网页版模式"""
    return get_provider(provider_id).get("web_supported", False)


# ═══════════════════════════════════════
#  配置结构迁移与展开
# ═══════════════════════════════════════

def default_providers_section() -> dict:
    """返回默认的分桶结构（每个服务商一个 dict，含默认模型等字段）。"""
    import copy
    providers = default_api_config().get("providers") or {}
    return {pid: copy.deepcopy(providers.get(pid) or {}) for pid in API_PROVIDERS}


def migrate_config(raw: dict) -> dict:
    """将任意版本的配置迁移为分桶结构（幂等，可直接对已迁移配置调用）。

    缺失的公共键/桶内字段以 config.defaults.json 的 api 默认值为准。

    旧扁平结构（v3.0）：
        {api_url, api_key, model, provider_type, ...}
    迁移规则：
        - api_url 与 DeepSeek 预设一致（或为空）→ 移入 deepseek 桶
        - api_url 为其他值（用户手改过文件）→ 移入 custom 桶并激活
        - api_key / model 为空 → 保持 deepseek 激活（使用预设默认值）
    """
    defaults = default_api_config()
    if not isinstance(raw, dict) or not raw:
        raw = {}

    if isinstance(raw.get("providers"), dict):
        # 已是分桶结构：默认值打底 + 用户桶覆盖 + 补齐缺失桶 + 校验 active_provider
        cfg = dict(defaults)
        for key, value in raw.items():
            if key != "providers":
                cfg[key] = value
        providers = {}
        raw_providers = raw.get("providers") or {}
        for pid in API_PROVIDERS:
            bucket = dict((defaults.get("providers") or {}).get(pid) or {})
            raw_bucket = raw_providers.get(pid)
            if isinstance(raw_bucket, dict):
                bucket.update(raw_bucket)
            providers[pid] = bucket
        for pid, raw_bucket in raw_providers.items():
            if pid not in providers and isinstance(raw_bucket, dict):
                providers[pid] = dict(raw_bucket)
        cfg["providers"] = providers
        if cfg.get("active_provider") not in API_PROVIDERS:
            cfg["active_provider"] = defaults.get(
                "active_provider", DEFAULT_ACTIVE_PROVIDER)
        return cfg

    # ── 旧扁平结构 → 分桶 ──
    api_url = (raw.get("api_url") or "").strip()
    api_key = (raw.get("api_key") or "").strip()
    model = (raw.get("model") or "").strip()

    deepseek_url = API_PROVIDERS[PROVIDER_DEEPSEEK]["api_url"]
    if api_url and api_url != deepseek_url:
        target = PROVIDER_CUSTOM
    elif api_key or model:
        target = PROVIDER_DEEPSEEK
    else:
        target = defaults.get("active_provider", DEFAULT_ACTIVE_PROVIDER)

    cfg = dict(defaults)
    for key, value in raw.items():
        if key not in ("api_url", "api_key", "model"):
            cfg[key] = value
    cfg["providers"] = default_providers_section()
    bucket = {}
    if target == PROVIDER_CUSTOM:
        bucket["api_url"] = api_url
    if api_key:
        bucket["api_key"] = api_key
    if model:
        bucket["model"] = model
    if bucket:
        merged_bucket = dict(cfg["providers"].get(target) or {})
        merged_bucket.update(bucket)
        cfg["providers"][target] = merged_bucket
    cfg["active_provider"] = target if bucket else defaults.get(
        "active_provider", DEFAULT_ACTIVE_PROVIDER)

    if not cfg.get("provider_type"):
        cfg["provider_type"] = defaults.get("provider_type", "auto")
    return cfg


def expand_config(config: dict) -> dict:
    """分桶结构 → 扁平视图（供 Worker / 插件消费，字段与 v3.0 完全一致）。

    返回的 dict 不含 providers 桶，额外携带：
        active_provider / provider_id（= active_provider）
    """
    if not isinstance(config, dict) or not config:
        config = {}
    if not isinstance(config.get("providers"), dict):
        config = migrate_config(config)

    active = config.get("active_provider")
    if active not in API_PROVIDERS:
        active = DEFAULT_ACTIVE_PROVIDER

    bucket = config["providers"].get(active) or {}
    preset = get_provider(active)

    flat = {k: v for k, v in config.items() if k != "providers"}
    flat["api_url"] = bucket.get("api_url") or preset["api_url"]
    flat["api_key"] = bucket.get("api_key", "")
    flat["model"] = bucket.get("model") or preset["default_model"]
    flat["active_provider"] = active
    flat["provider_id"] = active  # 兼容 web_ai 等旧字段名
    return flat
