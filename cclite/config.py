"""Local independent user configuration & reference model pricing (never touches CODEX_HOME)."""
import json
import os
from pathlib import Path

DEFAULT_CONFIG = {
    "currency": "USD",
    "cny_rate": 7.2,
    "burn_window_hours": 5,
    "budgets": {"today": 15.0, "d7": 80.0, "d30": 250.0},
    "pricing": {},
    "ignore_workspaces": [],
}

# Built-in reference USD pricing per 1M tokens: (input, cached_input, output)
# Explicitly presented as local reference estimates, never official OpenAI billing.
_BUILTIN_TIERS = (
    ("gpt-5-nano", (0.10, 0.01, 0.40)),
    ("gpt-5-mini", (0.25, 0.025, 2.00)),
    ("codex-mini", (1.50, 0.375, 6.00)),
    ("o4-mini", (1.10, 0.275, 4.40)),
    ("o3-mini", (1.10, 0.275, 4.40)),
    ("gpt-4.1-mini", (0.40, 0.10, 1.60)),
    ("gpt-4o-mini", (0.15, 0.075, 0.60)),
    ("gpt-5", (1.25, 0.125, 10.00)),
    ("o3", (2.00, 0.50, 8.00)),
    ("gpt-4.1", (2.00, 0.50, 8.00)),
    ("gpt-4o", (2.50, 1.25, 10.00)),
    ("opus", (15.00, 1.50, 75.00)),
    ("sonnet", (3.00, 0.30, 15.00)),
    ("claude", (3.00, 0.30, 15.00)),
    ("flash-lite", (0.10, 0.01, 0.40)),
    ("flash", (0.30, 0.03, 2.50)),
    ("gemini", (1.25, 0.125, 10.00)),
    ("deepseek", (0.28, 0.028, 0.42)),
)
DEFAULT_TIER = (1.25, 0.125, 10.00)


def get_config_path(env=None):
    src = os.environ if env is None else env
    custom = str(src.get("CODEX_CONTEXT_CONFIG") or "").strip()
    if custom:
        return Path(custom).expanduser().resolve()
    return Path.home() / ".codex-context-lite.json"


def _sanitize_pricing(raw):
    out = {}
    if not isinstance(raw, dict):
        return out
    for pattern, rule in raw.items():
        key = str(pattern or "").strip().lower()
        if not key or not isinstance(rule, dict):
            continue
        try:
            inp = float(rule.get("input"))
            out_p = float(rule.get("output"))
            raw_cache = rule.get("cache_read", rule.get("cacheRead", inp * 0.1))
            cache = float(raw_cache)
        except (TypeError, ValueError):
            continue
        if inp >= 0 and out_p >= 0 and cache >= 0:
            out[key] = {"input": inp, "cache_read": cache, "output": out_p}
    return out


def normalize_config(raw):
    src = raw if isinstance(raw, dict) else {}
    currency = "CNY" if str(src.get("currency") or "USD").upper() == "CNY" else "USD"
    try:
        cny_rate = float(src.get("cny_rate", src.get("cnyRate", 7.2)))
        if cny_rate <= 0:
            cny_rate = 7.2
    except (TypeError, ValueError):
        cny_rate = 7.2
    try:
        burn_hours = int(src.get("burn_window_hours", src.get("burnWindowHours", 5)))
        if not 1 <= burn_hours <= 72:
            burn_hours = 5
    except (TypeError, ValueError):
        burn_hours = 5
    raw_bud = src.get("budgets") if isinstance(src.get("budgets"), dict) else {}
    budgets = {}
    for key, default in DEFAULT_CONFIG["budgets"].items():
        try:
            val = float(raw_bud.get(key, default))
            budgets[key] = val if val > 0 else default
        except (TypeError, ValueError):
            budgets[key] = default
    raw_ign = src.get("ignore_workspaces", src.get("ignoreWorkspaces", []))
    ignore = [str(x).strip().lower() for x in raw_ign if str(x).strip()] if isinstance(raw_ign, list) else []
    return {
        "currency": currency,
        "cny_rate": cny_rate,
        "burn_window_hours": burn_hours,
        "budgets": budgets,
        "pricing": _sanitize_pricing(src.get("pricing")),
        "ignore_workspaces": ignore,
    }


_CACHE = {"sig": None, "cfg": None}


def load_config(config_path=None, *, bypass_cache=False):
    path = Path(config_path) if config_path else get_config_path()
    try:
        st = path.stat()
        sig = (str(path), st.st_size, st.st_mtime_ns)
        if not bypass_cache and _CACHE["sig"] == sig and _CACHE["cfg"] is not None:
            return _CACHE["cfg"]
        raw = json.loads(path.read_text(encoding="utf-8"))
        norm = normalize_config(raw)
        if not bypass_cache:
            _CACHE["sig"] = sig
            _CACHE["cfg"] = norm
        return norm
    except (OSError, ValueError, TypeError):
        return normalize_config(None)


def init_config(config_path=None, *, force=False):
    path = Path(config_path) if config_path else get_config_path()
    if not force and path.exists():
        return {"path": str(path), "created": False}
    template = {
        "currency": "USD",
        "cny_rate": 7.2,
        "burn_window_hours": 5,
        "budgets": {"today": 15, "d7": 80, "d30": 250},
        "pricing": {
            "custom-model-example": {"input": 1.5, "cache_read": 0.15, "output": 8.0},
        },
        "ignore_workspaces": [],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(template, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    _CACHE["sig"] = None
    _CACHE["cfg"] = None
    return {"path": str(path), "created": True}


def get_model_pricing(model_name="", custom_pricing=None):
    m = str(model_name or "").lower()
    overrides = custom_pricing if custom_pricing is not None else load_config()["pricing"]
    if isinstance(overrides, dict):
        for pattern, tier in overrides.items():
            if pattern and pattern in m:
                return float(tier["input"]), float(tier["cache_read"]), float(tier["output"])
    for pattern, tier in _BUILTIN_TIERS:
        if pattern in m:
            return tier
    return DEFAULT_TIER


def estimate_cost_usd(uncached_input, cached_input, output_tokens, model_name="", custom_pricing=None):
    p_in, p_cache, p_out = get_model_pricing(model_name, custom_pricing)
    return (
        (max(0.0, float(uncached_input or 0)) / 1_000_000.0) * p_in
        + (max(0.0, float(cached_input or 0)) / 1_000_000.0) * p_cache
        + (max(0.0, float(output_tokens or 0)) / 1_000_000.0) * p_out
    )


def estimate_cache_savings_usd(cached_input, model_name="", custom_pricing=None):
    p_in, p_cache, _ = get_model_pricing(model_name, custom_pricing)
    diff = max(0.0, p_in - p_cache)
    return (max(0.0, float(cached_input or 0)) / 1_000_000.0) * diff
