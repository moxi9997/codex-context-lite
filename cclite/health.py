"""Heuristic 5-dimension session health summary and tailored /compact prompt."""
from collections import Counter
from pathlib import PurePosixPath, PureWindowsPath

from .activity import activity_anchor

_EDIT_ACTIONS = frozenset({"新增", "修改", "删除", "移入", "移出"})


def _basename(path):
    if not path:
        return ""
    if "\\" in path or PureWindowsPath(path).drive:
        return PureWindowsPath(path).name or path
    return PurePosixPath(path).name or path


def _collapse(text, limit=64):
    clean = " ".join(str(text or "").split())
    if len(clean) <= limit:
        return clean
    return clean[: max(1, limit - 1)] + "…"


def _snapshot_line(request):
    return request.get("context_line", request.get("line", 0))


def _cache_hit(request):
    inp = request.get("input_tokens")
    cached = (request.get("usage") or {}).get("cached_input_tokens")
    if inp is None or inp <= 0 or cached is None:
        return None
    return max(0.0, min(1.0, cached / inp))


def compute_health(summary, requests, residency, failure_streak, activity_rows, turns, events, activity_failures=0,
                   *, cold_start=None, reasoning=None, friction=None):
    """Compute an evidence-linked heuristic health check (0-100) and /compact draft."""
    ordinary = sorted(
        (r for r in (requests or ()) if not r.get("compaction")),
        key=lambda r: (_snapshot_line(r), r.get("step", 0)),
    )
    compaction_lines = [e["line"] for e in (events or ()) if e.get("kind") == "compaction" and isinstance(e.get("line"), int)]

    # 1. Cache efficiency (max 30)
    paired_hits = []
    sharp_drops = []
    prev = None
    for req in ordinary:
        hit = _cache_hit(req)
        if hit is not None:
            paired_hits.append((req, hit))
            if prev is not None:
                p_req, p_hit = prev
                same_ctx = (
                    p_req.get("model") and req.get("model") == p_req.get("model")
                    and p_req.get("window") and req.get("window") == p_req.get("window")
                )
                line_a, line_b = _snapshot_line(p_req), _snapshot_line(req)
                has_compaction = any(line_a < c <= line_b for c in compaction_lines)
                drop = p_hit - hit
                if same_ctx and not has_compaction and drop >= 0.15:
                    fresh_delta = max(0, (req.get("input_tokens") or 0) - ((req.get("usage") or {}).get("cached_input_tokens") or 0))
                    sharp_drops.append({
                        "from_step": p_req["step"],
                        "to_step": req["step"],
                        "line": line_b,
                        "before": round(p_hit, 4),
                        "after": round(hit, 4),
                        "drop": round(drop, 4),
                        "uncached": fresh_delta,
                    })
            prev = (req, hit)
        else:
            prev = None

    cache_rate = summary.get("cache_hit_rate")
    cache_measured = len(paired_hits) >= 2 and cache_rate is not None
    if cache_measured:
        base_cache = 30 if cache_rate >= 0.90 else 25 if cache_rate >= 0.80 else 19 if cache_rate >= 0.65 else 12 if cache_rate >= 0.45 else 6
        cache_score = max(0, base_cache - min(10, len(sharp_drops) * 3))
        cache_detail = f"命中率 {cache_rate * 100:.1f}% · 同模型突降 {len(sharp_drops)} 次"
    else:
        cache_score = 30
        cache_detail = f"可比请求 {len(paired_hits)} 次（不足 2 次）"

    # 2. Context window headroom (max 25)
    cur_in = summary.get("current_input")
    cur_win = summary.get("current_window")
    win_measured = cur_in is not None and isinstance(cur_win, int) and cur_win > 0
    usage_pct = (100.0 * cur_in / cur_win) if win_measured else None
    if win_measured:
        win_score = 25 if usage_pct <= 55 else 21 if usage_pct <= 70 else 16 if usage_pct <= 80 else 9 if usage_pct <= 90 else 4
        win_detail = f"当前占用 {usage_pct:.1f}% ({cur_in:,} / {cur_win:,})"
    else:
        win_score = 25
        win_detail = "缺少当前输入或窗口计量"

    # 3. Stability: failures & consecutive command retries (max 20)
    streak_count = failure_streak["count"] if failure_streak else 0
    stab_score = 20 - min(12, activity_failures * 2) - (min(8, (streak_count - 1) * 3) if streak_count >= 2 else 0)
    stab_score = max(0, stab_score)
    stab_detail = f"工具失败 {activity_failures} 次" + (f" · 同命令连败 {streak_count} 次" if streak_count >= 2 else "")

    # 4. Context lean efficiency: repeated file reads + heavy tool residency (max 15)
    read_counts = Counter()
    edited_order = []
    edited_seen = set()
    for row in activity_rows or ():
        files = row.get("files") or {}
        for path, actions in files.items():
            if not path or not actions:
                continue
            if "读取" in actions:
                read_counts[path] += 1
            if _EDIT_ACTIONS.intersection(actions):
                base = _basename(path)
                if base not in edited_seen:
                    edited_seen.add(base)
                    edited_order.append(base)
    repeated_reads = sorted(
        ((path, count) for path, count in read_counts.items() if count >= 3),
        key=lambda item: (-item[1], item[0]),
    )
    top_residency = (residency or {}).get("top") or []
    heavy_residency = [
        row for row in top_residency
        if (row.get("requests", 0) >= 2 and row.get("token_requests_estimate", 0) >= 40_000)
        or row.get("size_estimate", 0) >= 18_000
    ]
    eff_score = max(0, 15 - min(9, len(repeated_reads) * 3) - min(6, len(heavy_residency) * 2))
    eff_measured = bool(top_residency or read_counts)
    eff_detail = f"高驻留输出 {len(heavy_residency)} 项 · 重复读文件 {len(repeated_reads)} 个"

    # 5. Speed / responsiveness (max 10)
    speed_info = summary.get("output_speed") or {}
    tps = speed_info.get("tokens_per_second") if speed_info.get("samples") else None
    ttfts = [t["ttft_ms"] for t in (turns or ()) if isinstance(t.get("ttft_ms"), (int, float)) and t["ttft_ms"] > 0]
    avg_ttft = (sum(ttfts) / len(ttfts)) if ttfts else None
    speed_measured = tps is not None or avg_ttft is not None
    speed_score = 10
    if tps is not None:
        if tps < 25:
            speed_score -= 4
        elif tps < 50:
            speed_score -= 2
    if avg_ttft is not None:
        if avg_ttft > 15_000:
            speed_score -= 4
        elif avg_ttft > 8_000:
            speed_score -= 2
    speed_score = max(0, speed_score)
    parts = []
    if tps is not None:
        parts.append(f"均速 {tps:.1f} tok/s")
    if avg_ttft is not None:
        parts.append(f"平均 TTFT {avg_ttft / 1000:.1f}s")
    speed_detail = " · ".join(parts) if parts else "暂无速度或 TTFT 计量"

    total = max(0, min(100, round(cache_score + win_score + stab_score + eff_score + speed_score)))
    if total >= 88:
        grade, label = "A", "优秀"
    elif total >= 72:
        grade, label = "B", "良好"
    elif total >= 55:
        grade, label = "C", "需关注"
    else:
        grade, label = "D", "建议优化"

    findings = []
    if win_measured and usage_pct >= 72:
        last_req = ordinary[-1] if ordinary else None
        findings.append({
            "id": "window_pressure",
            "severity": "high" if usage_pct >= 85 else "medium",
            "title": f"上下文窗口接近警戒线（{usage_pct:.1f}%）",
            "detail": (
                "已超过 80% 观察线，建议优先复制下方定制 /compact 压缩指令或缩短高驻留工具输出。"
                if usage_pct >= 80
                else "窗口占用已过 72%，建议提前规划压缩点或裁剪长输出。"
            ),
            "target": {"kind": "request", "step": last_req["step"], "label": f"查看 R{last_req['step']}"} if last_req else None,
        })
    if sharp_drops:
        worst = max(sharp_drops, key=lambda d: (d["drop"], d["uncached"]))
        findings.append({
            "id": "cache_drops",
            "severity": "high" if len(sharp_drops) >= 3 or worst["drop"] >= 0.4 else "medium",
            "title": f"同模型缓存命中突降 {len(sharp_drops)} 次（最大 -{worst['drop'] * 100:.1f} 个百分点）",
            "detail": f"最显著一次发生在 R{worst['from_step']} → R{worst['to_step']}（{worst['before'] * 100:.1f}% → {worst['after'] * 100:.1f}%）。",
            "target": {
                "kind": "cache_pair",
                "from_step": worst["from_step"],
                "to_step": worst["to_step"],
                "label": f"核对 R{worst['from_step']} → R{worst['to_step']}",
            },
        })
    if heavy_residency:
        top = heavy_residency[0]
        findings.append({
            "id": "tool_residency",
            "severity": "high" if top["token_requests_estimate"] >= 150_000 else "medium",
            "title": f"高驻留工具输出：{top['tool']}（≈{top['token_requests_estimate']:,} Token·请求）",
            "detail": f"单份 ≈{top['size_estimate']:,} Token（estimate），跨 {top['requests']} 个请求驻留，可用摘要试算评估收益。",
            "target": {
                "kind": "residency",
                "step": top["first"]["step"],
                "item_index": top["first"]["item_index"],
                "line": top["line"],
                "label": f"查看 L{top['line']} · R{top['first']['step']}",
            },
        })
    if streak_count >= 2 or activity_failures >= 3:
        target = None
        if failure_streak:
            last = failure_streak["last"]
            target = {
                "kind": "activity_line",
                "line": last["line"],
                "anchor": last.get("anchor"),
                "label": f"查看 L{last['line']}",
            }
        else:
            latest_fail = next((r for r in reversed(activity_rows or ()) if r.get("status") == "failed"), None)
            if latest_fail:
                target = {
                    "kind": "activity_line",
                    "line": latest_fail["line"],
                    "anchor": activity_anchor(latest_fail),
                    "label": f"查看 L{latest_fail['line']}",
                }
        findings.append({
            "id": "command_failures",
            "severity": "high" if streak_count >= 3 or activity_failures >= 6 else "medium",
            "title": f"失败与重试损耗：累计失败 {activity_failures} 次" + (f"，同命令连败 {streak_count} 次" if streak_count >= 2 else ""),
            "detail": "建议先隔离前置条件或拆分易失败命令，避免相同报错持续占用上下文。",
            "target": target,
        })
    if repeated_reads:
        top_path, top_count = repeated_reads[0]
        findings.append({
            "id": "repeated_reads",
            "severity": "high" if top_count >= 5 else "info",
            "title": f"重复读取同一文件：{_basename(top_path)}（{top_count} 次）",
            "detail": f"共 {len(repeated_reads)} 个文件被读取 ≥3 次，建议按行号范围读取以减少上下文重复。",
            "target": {"kind": "file_subject", "subject": top_path, "label": f"查看 {_basename(top_path)} 历史"},
        })
    if friction and (friction.get("sandbox_or_approval_errors") or friction.get("aborted_turns") or friction.get("interrupted_tools")):
        sample = (friction.get("samples") or [None])[0]
        findings.append({
            "id": "sandbox_friction",
            "severity": "medium" if (friction.get("sandbox_or_approval_errors", 0) + friction.get("aborted_turns", 0)) >= 2 else "info",
            "title": (
                f"沙箱/审批与中止摩擦：拦截 {friction.get('sandbox_or_approval_errors', 0)} 次 · "
                f"中止轮次 {friction.get('aborted_turns', 0)} · 中断工具 {friction.get('interrupted_tools', 0)}"
            ),
            "detail": "建议排查权限拦截命令或放宽对应目录的 Codex 审批规则，减少无效重试与等待。",
            "target": {"kind": "activity_line", "line": sample["line"], "anchor": sample.get("anchor"),
                       "label": f"查看 L{sample['line']}"} if sample else None,
        })

    recommendations = []
    if cold_start and cold_start.get("unused_mcp_count"):
        unused_names = [s["server"] for s in (cold_start.get("mcp_servers") or ()) if s.get("unused")][:3]
        recommendations.append(
            f"精简 MCP：停用本会话未调用的 MCP Server（{', '.join(unused_names)}），"
            f"每轮可减少 ≈{cold_start.get('unused_schema_tokens_estimate', 0):,} Token 固定 schema 前缀。"
        )
    if heavy_residency:
        top = heavy_residency[0]
        recommendations.append(
            f"缩短工具输出：L{top['line']} 的 {top['tool']} 输出跨 {top['requests']} 个请求驻留"
            f"（≈{top['token_requests_estimate']:,} Token·请求），建议命令增加行数限制或分页过滤。"
        )
    if reasoning and reasoning.get("heavy_turns_count"):
        recommendations.append(
            f"调节思考深度：共 {reasoning['heavy_turns_count']} 轮推理输出占比 ≥70%，"
            "简单修改/查询任务可适当降低 effort 以节省输出 Token 与等待时间。"
        )
    if friction and (friction.get("sandbox_or_approval_errors") or friction.get("long_wait_tools")):
        recommendations.append(
            f"减少审批/长等待摩擦：检测到 {friction.get('sandbox_or_approval_errors', 0)} 次疑似沙箱/权限拦截与 "
            f"{friction.get('long_wait_tools', 0)} 次 ≥30s 工具等待，建议预检权限并拆分阻塞命令。"
        )
    if repeated_reads:
        recommendations.append(
            f"避免反复整文件读入：{_basename(repeated_reads[0][0])} 等 {len(repeated_reads)} 个文件被读取 ≥3 次，建议按行号范围读取。"
        )

    goal = next((t.get("user_preview") for t in reversed(turns or ()) if t.get("user_preview")), "")
    goal_snippet = _collapse(goal, 64)
    recent_edited = edited_order[-5:][::-1]
    compact_parts = []
    if goal_snippet:
        compact_parts.append(f"当前目标「{goal_snippet}」")
    if recent_edited:
        compact_parts.append("关键改动文件：" + ", ".join(recent_edited))
    compact_parts.append("保留未完成计划、关键结论与报错根因，丢弃已完成的中间读文件全文与历史重试日志")
    smart_compact_cmd = "/compact 请压缩上下文并保留：" + "；".join(compact_parts) + "。"

    return {
        "method": "heuristic",
        "note": "启发式体检分，非官方指标",
        "score": total,
        "grade": grade,
        "label": label,
        "dimensions": [
            {"key": "cache", "label": "缓存效率", "score": cache_score, "max": 30, "measured": cache_measured, "detail": cache_detail},
            {"key": "window", "label": "窗口余量", "score": win_score, "max": 25, "measured": win_measured, "detail": win_detail},
            {"key": "stability", "label": "运行稳定", "score": stab_score, "max": 20, "measured": True, "detail": stab_detail},
            {"key": "efficiency", "label": "上下文精简", "score": eff_score, "max": 15, "measured": eff_measured, "detail": eff_detail},
            {"key": "speed", "label": "响应速度", "score": speed_score, "max": 10, "measured": speed_measured, "detail": speed_detail},
        ],
        "findings": findings[:6],
        "recommendations": recommendations[:5],
        "edited_files": recent_edited,
        "repeated_reads": [{"path": p, "name": _basename(p), "count": c} for p, c in repeated_reads[:5]],
        "smart_compact_cmd": smart_compact_cmd,
    }
