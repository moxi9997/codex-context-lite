"""Rolling N-hour burn-rate and reference budget guard (local reference estimate)."""
import time

from .config import estimate_cache_savings_usd, estimate_cost_usd, load_config


def session_ref_cost(session_row, cfg=None):
    """Estimate reference USD cost & cache savings for one Insights session summary row."""
    cfg = cfg or load_config()
    totals = session_row.get("totals") or {}
    inp = totals.get("input_tokens")
    cached = totals.get("cached_input_tokens")
    out = totals.get("output_tokens")
    if inp is None and out is None:
        return {"cost_usd": None, "cache_savings_usd": None}
    models = session_row.get("models") or ()
    model = session_row.get("model") or (models[-1] if models else "")
    cached_val = cached if cached is not None else 0
    uncached_val = max(0, (inp or 0) - cached_val)
    cost = estimate_cost_usd(uncached_val, cached_val, out or 0, model, cfg["pricing"])
    savings = estimate_cache_savings_usd(cached_val, model, cfg["pricing"])
    return {"cost_usd": round(cost, 4), "cache_savings_usd": round(savings, 4)}


def compute_burn_rate(sessions, *, window_hours=None, now_sec=None, cfg=None):
    """Compute rolling N-hour token velocity, reference spend rate and daily budget ETA."""
    cfg = cfg or load_config()
    win_hrs = max(1, min(72, int(window_hours or cfg["burn_window_hours"] or 5)))
    now = float(time.time() if now_sec is None else now_sec)
    cutoff = now - win_hrs * 3600.0

    matched = 0
    total_tokens = 0
    uncached_tokens = 0
    cached_tokens = 0
    output_tokens = 0
    total_cost = 0.0
    total_savings = 0.0
    total_turns = 0
    earliest = None
    latest = None

    for row in sessions or ():
        mod_ns = row.get("modified")
        ts = (mod_ns / 1e9) if isinstance(mod_ns, (int, float)) and mod_ns > 1e12 else float(mod_ns or 0)
        if not ts or ts < cutoff:
            continue
        matched += 1
        totals = row.get("totals") or {}
        inp = totals.get("input_tokens") or 0
        cached = totals.get("cached_input_tokens") or 0
        out = totals.get("output_tokens") or 0
        total_tokens += totals.get("total_tokens") or (inp + out)
        uncached_tokens += max(0, inp - cached)
        cached_tokens += cached
        output_tokens += out
        total_turns += row.get("turns") or 0
        econ = session_ref_cost(row, cfg)
        if econ["cost_usd"] is not None:
            total_cost += econ["cost_usd"]
        if econ["cache_savings_usd"] is not None:
            total_savings += econ["cache_savings_usd"]
        if earliest is None or ts < earliest:
            earliest = ts
        if latest is None or ts > latest:
            latest = ts

    active_span_hours = max(0.25, min(float(win_hrs), (now - earliest) / 3600.0)) if (matched and earliest) else float(win_hrs)
    tokens_per_min = round(total_tokens / (active_span_hours * 60.0))
    usd_per_hour = round(total_cost / active_span_hours, 3)
    projected_workday = round(usd_per_hour * 8.0, 2)
    daily_cap = max(0.01, float(cfg["budgets"]["today"]))
    budget_pct = round(100.0 * total_cost / daily_cap, 1)
    if total_cost >= daily_cap:
        hours_to_cap = 0.0
    elif usd_per_hour > 0.005:
        hours_to_cap = round((daily_cap - total_cost) / usd_per_hour, 1)
    else:
        hours_to_cap = None
    level = "danger" if budget_pct >= 90 else "warn" if budget_pct >= 65 else "ok"

    return {
        "note": "≈ ref cost · 按本地参考单价估算，非官方账单",
        "window_hours": win_hrs,
        "currency": cfg["currency"],
        "cny_rate": cfg["cny_rate"],
        "sessions_count": matched,
        "total_tokens": total_tokens,
        "uncached_input_tokens": uncached_tokens,
        "cached_input_tokens": cached_tokens,
        "output_tokens": output_tokens,
        "total_turns": total_turns,
        "estimated_cost_usd": round(total_cost, 3),
        "estimated_cache_savings_usd": round(total_savings, 3),
        "tokens_per_min": tokens_per_min,
        "usd_per_hour": usd_per_hour,
        "projected_workday_usd": projected_workday,
        "daily_budget_usd": daily_cap,
        "window_budget_pct": budget_pct,
        "hours_to_budget_cap": hours_to_cap,
        "level": level,
        "latest_ts": latest,
    }
