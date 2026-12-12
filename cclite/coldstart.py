"""Cold-start prefix / MCP schema cost breakdown and reasoning ratio insights."""
import json
import math
from collections import defaultdict


def _estimate_tokens(text):
    return math.ceil(len(str(text or "").encode("utf-8")) / 4) if text else 0


def tool_server_name(tool_name):
    """Extract MCP server name from Codex tool naming conventions (e.g. mcp__server__tool)."""
    name = str(tool_name or "").strip()
    if name.startswith("mcp__"):
        parts = name[5:].split("__", 1)
        if parts[0]:
            return parts[0]
    if name.startswith("mcp.") and "." in name[4:]:
        return name[4:].split(".", 1)[0]
    return "builtin"


def extract_schema_servers(schemas):
    """Aggregate tool schema count and estimated token footprint per MCP server."""
    by_server = defaultdict(lambda: {"schema_tools": 0, "schema_tokens_estimate": 0})
    if not isinstance(schemas, list):
        return {}
    for entry in schemas:
        if not isinstance(entry, dict):
            continue
        fn = entry.get("function") if isinstance(entry.get("function"), dict) else {}
        name = entry.get("name") or fn.get("name") or ""
        server = tool_server_name(name)
        tok = _estimate_tokens(json.dumps(entry, ensure_ascii=False))
        by_server[server]["schema_tools"] += 1
        by_server[server]["schema_tokens_estimate"] += tok
    return dict(by_server)


def compute_cold_start(requests, categories, schema_servers, tools_list, activity_rows):
    """Compute R1 prefix tax and per-MCP-server schema vs actual usage breakdown."""
    ordinary = sorted(
        (r for r in (requests or ()) if not r.get("compaction") and r.get("input_tokens") is not None),
        key=lambda r: (r.get("context_line", r.get("line", 0)), r.get("step", 0)),
    )
    first = ordinary[0] if ordinary else None
    cat_keys = [c["key"] if isinstance(c, dict) else c[0] for c in (categories or ())]
    prefix_keys = ("system", "tools", "inject", "skill")
    prefix_breakdown = {}
    prefix_total = 0
    if first:
        est = first.get("categories_estimate") or []
        for idx, key in enumerate(cat_keys):
            if key in prefix_keys and idx < len(est):
                prefix_breakdown[key] = est[idx]
                prefix_total += est[idx]
    first_in = first.get("input_tokens") if first else None
    first_win = first.get("window") if first else None

    # Aggregate actual calls, timing, and failures per server
    usage = defaultdict(lambda: {"calls": 0, "failures": 0, "total_seconds": 0.0, "timed_calls": 0})
    for t in tools_list or ():
        srv = tool_server_name(t.get("name"))
        usage[srv]["calls"] += int(t.get("calls") or 0)
        usage[srv]["timed_calls"] += int(t.get("timed_calls") or 0)
        if t.get("total_seconds") is not None:
            usage[srv]["total_seconds"] += float(t["total_seconds"])
    for row in activity_rows or ():
        if row.get("kind") == "tool" and row.get("status") == "failed":
            srv = tool_server_name(row.get("label"))
            usage[srv]["failures"] += 1

    all_servers = set(schema_servers or ()) | set(usage)
    servers = []
    unused_count = 0
    unused_tokens = 0
    for srv in all_servers:
        sc = (schema_servers or {}).get(srv) or {}
        us = usage.get(srv) or {}
        s_tools = int(sc.get("schema_tools") or 0)
        s_tok = int(sc.get("schema_tokens_estimate") or 0)
        calls = int(us.get("calls") or 0)
        unused = srv != "builtin" and s_tools > 0 and calls == 0
        if unused:
            unused_count += 1
            unused_tokens += s_tok
        servers.append({
            "server": srv,
            "is_mcp": srv != "builtin",
            "schema_tools": s_tools,
            "schema_tokens_estimate": s_tok,
            "calls": calls,
            "failures": int(us.get("failures") or 0),
            "total_seconds": round(us.get("total_seconds") or 0.0, 3) if us.get("timed_calls") else None,
            "unused": unused,
        })
    servers.sort(key=lambda x: (not x["is_mcp"], -x["schema_tokens_estimate"], -x["calls"], x["server"]))

    return {
        "note": "前缀分类与 schema 体积为 ≈ estimate；调用与失败来自日志实测",
        "first_step": first["step"] if first else None,
        "first_input_tokens": first_in,
        "first_window": first_win,
        "first_occupancy_pct": round(100.0 * first_in / first_win, 2) if (first_in is not None and first_win) else None,
        "prefix_categories": prefix_breakdown,
        "prefix_total_estimate": prefix_total if first else None,
        "prefix_share_of_r1_pct": round(100.0 * prefix_total / first_in, 1) if (first_in and first_in > 0) else None,
        "prefix_share_of_window_pct": round(100.0 * prefix_total / first_win, 1) if (first and first_win) else None,
        "mcp_servers": servers,
        "unused_mcp_count": unused_count,
        "unused_schema_tokens_estimate": unused_tokens,
    }


def compute_reasoning(summary, requests, turns, phase_intervals):
    """Compute session and per-turn reasoning output ratio and recorded effort insights."""
    totals = summary.get("totals") or {}
    tot_out = totals.get("output_tokens")
    tot_reason = totals.get("reasoning_output_tokens")
    measured = tot_out is not None and tot_reason is not None and tot_out > 0
    ratio = round(tot_reason / tot_out, 4) if measured else None

    turn_usage = defaultdict(lambda: {"out": 0, "reason": 0, "has_reason": False})
    for r in requests or ():
        tid = r.get("turn_id")
        u = r.get("usage") or {}
        if tid and u.get("output_tokens") is not None:
            turn_usage[tid]["out"] += int(u["output_tokens"])
            if u.get("reasoning_output_tokens") is not None:
                turn_usage[tid]["reason"] += int(u["reasoning_output_tokens"])
                turn_usage[tid]["has_reason"] = True

    reason_ms_by_turn = defaultdict(int)
    for sp in phase_intervals or ():
        if sp.get("lane") == "reasoning" and sp.get("turn_id") and sp.get("start_ms") is not None and sp.get("end_ms") is not None:
            reason_ms_by_turn[sp["turn_id"]] += max(0, int(sp["end_ms"]) - int(sp["start_ms"]))

    efforts = []
    turn_rows = []
    heavy_count = 0
    for idx, t in enumerate(turns or (), start=1):
        tid = t.get("turn_id")
        eff = t.get("effort")
        if eff and eff not in efforts:
            efforts.append(eff)
        tu = turn_usage.get(tid) or {"out": 0, "reason": 0, "has_reason": False}
        t_ratio = round(tu["reason"] / tu["out"], 4) if (tu["has_reason"] and tu["out"] > 0) else None
        heavy = bool(t_ratio is not None and t_ratio >= 0.70 and tu["out"] >= 500)
        if heavy:
            heavy_count += 1
        r_ms = reason_ms_by_turn.get(tid) or None
        if tu["out"] > 0 or r_ms or eff:
            turn_rows.append({
                "index": idx,
                "turn_id": tid,
                "model": (t.get("models") or [None])[-1],
                "effort": eff,
                "output_tokens": tu["out"] if tu["out"] > 0 else None,
                "reasoning_tokens": tu["reason"] if tu["has_reason"] else None,
                "reasoning_ratio": t_ratio,
                "reasoning_ms": r_ms,
                "duration_ms": t.get("duration_ms"),
                "heavy_reasoning": heavy,
            })

    return {
        "total_output_tokens": tot_out,
        "total_reasoning_tokens": tot_reason,
        "reasoning_ratio": ratio,
        "measured": measured,
        "efforts": efforts,
        "heavy_turns_count": heavy_count,
        "turns": turn_rows,
    }


_FRICTION_PATTERNS = (
    "permission denied",
    "operation not permitted",
    "read-only file system",
    "sandbox",
    "rejected by user",
    "user rejected",
    "approval",
    "not allowed",
    "access is denied",
)


def compute_friction(turns, activity_rows, tool_intervals, anchor_fn):
    """Detect aborted turns, interrupted calls, sandbox/approval denials and long tool waits."""
    aborted_turns = [t for t in (turns or ()) if t.get("aborted")]
    aborted_ms = sum(t.get("duration_ms") or 0 for t in aborted_turns if isinstance(t.get("duration_ms"), (int, float)))

    interrupted = []
    sandbox_denials = []
    for row in activity_rows or ():
        if row.get("kind") != "tool":
            continue
        status = str(row.get("status") or "").lower()
        if status in ("interrupted", "cancelled", "canceled", "aborted"):
            interrupted.append({
                "line": row["line"], "label": row.get("label") or "tool",
                "reason": "调用中止/取消", "anchor": anchor_fn(row),
            })
        elif status != "completed":
            blob = " ".join(
                str(row.get(k) or "")
                for k in ("preview", "result_preview", "result_excerpt", "_result_excerpt", "search_error")
            ).lower()
            has_nonzero = status == "failed" or ("exit code:" in blob and "exit code: 0" not in blob)
            if any(pat in blob for pat in _FRICTION_PATTERNS) and (has_nonzero or "permission denied" in blob or "operation not permitted" in blob or "rejected" in blob):
                sandbox_denials.append({
                    "line": row["line"], "label": row.get("label") or "tool",
                    "reason": "疑似沙箱/审批/权限拦截", "anchor": anchor_fn(row),
                })

    long_waits = [
        {"line": sp["line"], "label": sp.get("name") or "tool",
         "duration_ms": sp["duration_ms"], "reason": f"长等待 {sp['duration_ms'] / 1000:.1f}s",
         "anchor": sp.get("anchor")}
        for sp in (tool_intervals or ())
        if isinstance(sp.get("duration_ms"), (int, float)) and sp["duration_ms"] >= 30_000
    ]
    long_waits.sort(key=lambda x: (-x["duration_ms"], x["line"]))

    samples = (sandbox_denials[:4] + interrupted[:4] + long_waits[:4])[:8]
    return {
        "aborted_turns": len(aborted_turns),
        "aborted_duration_ms": int(aborted_ms),
        "interrupted_tools": len(interrupted),
        "sandbox_or_approval_errors": len(sandbox_denials),
        "long_wait_tools": len(long_waits),
        "total_events": len(aborted_turns) + len(interrupted) + len(sandbox_denials) + len(long_waits),
        "samples": samples,
    }
