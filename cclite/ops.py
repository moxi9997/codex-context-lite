"""Operator CLI subcommands: status, statusline, doctor, watch, search, fleet, compare, update."""
import argparse
import json
import sys
import time
from datetime import date, timedelta
from pathlib import Path

from . import __version__
from .burn import compute_burn_rate
from .config import get_config_path, init_config, load_config
from .fleet import FleetIndex
from .insights import Insights
from .live import LiveRollout, SessionStore
from .lookup import ActivitySearch
from .notes import list_noted_sessions, save_session_note
from .parser import analyze
from .redact import redact_text
from .updater import apply_update, check_update, sync_codex_plugin

SUBCOMMANDS = frozenset({"status", "statusline", "doctor", "watch", "search", "fleet", "compare", "update", "burn", "note", "notes", "config", "check"})


def _short_num(value):
    if value is None:
        return "--"
    n = float(value)
    if abs(n) >= 1_000_000:
        return f"{n / 1_000_000:.2f}M"
    if abs(n) >= 1_000:
        return f"{n / 1_000:.1f}k"
    return str(int(round(n)))


def _ascii_bar(ratio, width=20):
    clamped = max(0.0, min(1.0, float(ratio)))
    filled = int(round(clamped * width))
    return "[" + "#" * filled + "." * max(0, width - filled) + "]"


def _latest_model(report):
    for turn in reversed(report.get("turns") or ()):
        models = turn.get("models") or ()
        if models:
            return models[-1]
    for req in reversed(report.get("requests") or ()):
        if req.get("model"):
            return req["model"]
    return None


def _status_payload(report, fleet=None):
    s = report["summary"]
    totals = s.get("totals") or {}
    cur_in, cur_win = s.get("current_input"), s.get("current_window")
    occ = (100.0 * cur_in / cur_win) if (cur_in is not None and isinstance(cur_win, int) and cur_win > 0) else None
    speed = s.get("output_speed") or {}
    health = report.get("health") or {}
    act = report.get("activity") or {}
    return {
        "version": __version__,
        "path": report.get("path"),
        "session_id": (report.get("meta") or {}).get("session_id"),
        "cwd": (report.get("meta") or {}).get("cwd"),
        "model": _latest_model(report),
        "running": bool(act.get("running")),
        "latest_line": act.get("latest_line"),
        "turns": s.get("turns", 0),
        "requests": s.get("requests", 0),
        "compactions": s.get("compactions", 0),
        "current_input": cur_in,
        "current_window": cur_win,
        "occupancy_pct": round(occ, 2) if occ is not None else None,
        "total_tokens": totals.get("total_tokens"),
        "input_tokens": totals.get("input_tokens"),
        "cached_input_tokens": totals.get("cached_input_tokens"),
        "output_tokens": totals.get("output_tokens"),
        "cache_hit_rate": s.get("cache_hit_rate"),
        "output_speed_tps": speed.get("tokens_per_second") if speed.get("samples") else None,
        "failures": act.get("failures", 0),
        "pending_tools": len(act.get("pending_tools") or ()),
        "health_grade": health.get("grade"),
        "health_score": health.get("score"),
        "subagents": fleet["subagent_count"] if fleet else 0,
    }


def format_statusline(payload, fmt_mode="plain"):
    if fmt_mode == "json":
        return json.dumps(payload, ensure_ascii=False, allow_nan=False)
    occ = payload["occupancy_pct"]
    occ_str = f"{occ:.1f}%" if occ is not None else "--%"
    win_str = f"{_short_num(payload['current_input'])}/{_short_num(payload['current_window'])}"
    cache = payload["cache_hit_rate"]
    cache_str = f"cache {cache * 100:.0f}%" if cache is not None else "cache --"
    tps = payload["output_speed_tps"]
    tps_str = f"{tps:.0f} tok/s" if tps is not None else None
    grade = payload["health_grade"]
    score = payload["health_score"]
    health_str = f"{grade}({score})" if grade and score is not None else None
    fail = payload["failures"] or 0
    sub = payload["subagents"] or 0

    if fmt_mode == "tmux":
        color = "red" if (occ is not None and occ > 85) else "yellow" if (occ is not None and occ > 70) else "green"
        parts = [f"#[fg=cyan]codex#[default] #[fg={color}]{occ_str}#[default] {win_str}", cache_str]
        if tps_str:
            parts.append(tps_str)
        if health_str:
            parts.append(health_str)
        if fail:
            parts.append(f"#[fg=red]!{fail}#[default]")
        if sub:
            parts.append(f"+{sub}sub")
        return " · ".join(parts)

    parts = [f"codex {occ_str} {win_str}", cache_str]
    if tps_str:
        parts.append(tps_str)
    if health_str:
        parts.append(health_str)
    if fail:
        parts.append(f"fail:{fail}")
    if sub:
        parts.append(f"sub:{sub}")
    return " | ".join(parts)


def _resolve_fleet(home, source_path, report):
    store = SessionStore(home)
    resolved = Path(source_path).resolve()
    row = next((r for r in store.sessions() if r["_path"] == resolved), None)
    if row is None:
        return None
    return FleetIndex(store).build(row, anchor_report=report)


def _emit(text, *, redact=False):
    print(redact_text(text) if redact else text)


def run_subcommand(cmd, argv, *, helpers):
    """Execute one operator subcommand; helpers provides codex_home, select_session, table, clean, fmt, doctor_text, fenced_text."""
    codex_home = helpers["codex_home"]
    select_session = helpers["select_session"]
    table = helpers["table"]
    clean = helpers["clean"]
    fmt = helpers["fmt"]
    doctor_text = helpers["doctor_text"]
    fenced_text = helpers["fenced_text"]

    if cmd == "status":
        p = argparse.ArgumentParser(prog="codex-context-lite status")
        p.add_argument("--session", metavar="ID_OR_PATH")
        p.add_argument("--json", action="store_true")
        p.add_argument("--redact", action="store_true")
        args = p.parse_args(argv)
        home = codex_home()
        source = select_session(home, args.session)
        report = analyze(source)
        fleet = _resolve_fleet(home, source, report)
        payload = _status_payload(report, fleet)
        if args.json:
            print(json.dumps(payload, ensure_ascii=False, allow_nan=False))
            return 0
        occ = payload["occupancy_pct"]
        bar = (_ascii_bar(occ / 100.0) + f" {occ:.1f}%") if occ is not None else "--"
        rows = [
            ("状态 / 模型", ("运行中" if payload["running"] else "已静默") + " · " + clean(payload["model"] or "--")),
            ("窗口占用", f"{bar} ({fmt(payload['current_input'])} / {fmt(payload['current_window'])})"),
            ("累计 Token", f"{fmt(payload['total_tokens'])} (in {fmt(payload['input_tokens'])} / cached {fmt(payload['cached_input_tokens'])} / out {fmt(payload['output_tokens'])})"),
            ("缓存命中率", f"{payload['cache_hit_rate'] * 100:.2f}%" if payload["cache_hit_rate"] is not None else "--"),
            ("回复速度 / 轮次", (f"{payload['output_speed_tps']:.1f} tok/s" if payload["output_speed_tps"] is not None else "--") + f" · {payload['turns']} 轮 / {payload['requests']} 请求 / {payload['compactions']} 压缩"),
            ("失败 / 待返回", f"{payload['failures']} 次失败 · {payload['pending_tools']} 个待返回工具"),
            ("会话体检 (启发式)", f"{payload['health_grade']} ({payload['health_score']}/100)" if payload["health_grade"] else "--"),
            ("子代理数", str(payload["subagents"])),
        ]
        out = "\n".join([
            f"codex-context-lite v{__version__} | Status",
            "File: " + clean(payload["path"] or "--"),
            "CWD: " + clean(payload["cwd"] or "--"),
            table(("指标", "数值"), rows),
        ])
        _emit(out, redact=args.redact)
        return 0

    if cmd == "statusline":
        p = argparse.ArgumentParser(prog="codex-context-lite statusline")
        p.add_argument("--session", metavar="ID_OR_PATH")
        p.add_argument("--format", choices=("plain", "tmux", "json"), default="plain")
        args = p.parse_args(argv)
        home = codex_home()
        source = select_session(home, args.session)
        report = analyze(source)
        fleet = _resolve_fleet(home, source, report)
        print(format_statusline(_status_payload(report, fleet), args.format))
        return 0

    if cmd == "doctor":
        p = argparse.ArgumentParser(prog="codex-context-lite doctor")
        p.add_argument("--session", metavar="ID_OR_PATH")
        p.add_argument("--md", action="store_true")
        p.add_argument("--json", action="store_true")
        p.add_argument("--redact", action="store_true")
        args = p.parse_args(argv)
        source = select_session(codex_home(), args.session)
        report = analyze(source)
        if args.json:
            print(json.dumps(report["health"], ensure_ascii=False, allow_nan=False))
            return 0
        text = doctor_text(report, as_markdown=args.md)
        print(redact_text(text) if args.redact else text, end="" if args.md else "\n")
        return 0

    if cmd == "watch":
        p = argparse.ArgumentParser(prog="codex-context-lite watch")
        p.add_argument("--session", metavar="ID_OR_PATH")
        p.add_argument("--interval", type=float, default=2.0)
        p.add_argument("--iterations", type=int, default=0, help="运行指定轮数后退出（0 表示持续运行直到 Ctrl+C）")
        p.add_argument("--json", action="store_true")
        p.add_argument("--redact", action="store_true")
        args = p.parse_args(argv)
        if args.interval <= 0:
            p.error("--interval 必须大于 0。")
        if args.iterations < 0:
            p.error("--iterations 不能为负数。")
        source = select_session(codex_home(), args.session)
        reader = LiveRollout(source)
        tick = 0
        try:
            while True:
                changed = reader.refresh()
                report = reader.report
                payload = _status_payload(report)
                payload["tick"] = tick + 1
                payload["changed"] = changed
                if args.json:
                    print(json.dumps(payload, ensure_ascii=False, allow_nan=False), flush=True)
                else:
                    line_txt = format_statusline(payload, "plain")
                    head = reader.head["entries"][:3] if reader.head else []
                    lines = [f"[{time.strftime('%H:%M:%S')}] {line_txt} | line #{payload['latest_line'] or 0}"]
                    for entry in head:
                        lines.append(f"  L{entry['line']} [{entry['kind']}] {clean(entry.get('label') or '')}: {clean(entry.get('command') or entry.get('preview') or '')[:80]}")
                    text = "\n".join(lines)
                    print(redact_text(text) if args.redact else text, flush=True)
                tick += 1
                if args.iterations and tick >= args.iterations:
                    return 0
                time.sleep(args.interval)
        except KeyboardInterrupt:
            return 0

    if cmd == "search":
        p = argparse.ArgumentParser(prog="codex-context-lite search")
        p.add_argument("query", help="要搜索的命令片段、文件路径、报错或用户提问关键词")
        p.add_argument("--kind", choices=("all", "command", "file", "error", "user"), default="all")
        p.add_argument("--days", type=int, metavar="N", help="仅搜索最近 N 天")
        p.add_argument("--limit", type=int, default=20)
        p.add_argument("--json", action="store_true")
        p.add_argument("--redact", action="store_true")
        args = p.parse_args(argv)
        if args.days is not None and args.days <= 0:
            p.error("--days 必须是正整数。")
        if args.limit <= 0:
            p.error("--limit 必须是正整数。")
        start = (date.today() - timedelta(days=args.days - 1)).isoformat() if args.days else None
        searcher = ActivitySearch(SessionStore(codex_home()))
        hits = []
        offset = 0
        total = 0
        unreadable = 0
        while len(hits) < args.limit:
            page = searcher.search(args.query, offset=offset, start=start, kind=args.kind)
            total = page["count"]
            unreadable = page["unreadable"]
            hits.extend(page["entries"])
            if page["next_offset"] is None:
                break
            offset = page["next_offset"]
        hits = hits[:args.limit]
        if args.json:
            print(json.dumps({"query": args.query, "count": total, "unreadable": unreadable, "entries": hits},
                             ensure_ascii=False, allow_nan=False))
            return 0
        if not hits:
            _emit(f"未找到包含「{args.query}」的记录。", redact=args.redact)
            return 0
        rows = [
            ((h.get("timestamp") or "--")[:19], h.get("kind") or "--", clean(h.get("title") or h.get("source_id") or "--")[:28],
             f"L{h['line']}", clean(h.get("excerpt") or "")[:64])
            for h in hits
        ]
        out = f"codex-context-lite | 日志搜索 · {len(hits)} / {total} 条命中\n" + table(("时间", "类型", "会话", "行号", "摘录"), rows)
        _emit(out, redact=args.redact)
        return 0

    if cmd == "fleet":
        p = argparse.ArgumentParser(prog="codex-context-lite fleet")
        p.add_argument("--session", metavar="ID_OR_PATH")
        p.add_argument("--json", action="store_true")
        p.add_argument("--redact", action="store_true")
        args = p.parse_args(argv)
        home = codex_home()
        source = select_session(home, args.session)
        report = analyze(source)
        fleet = _resolve_fleet(home, source, report)
        if fleet is None:
            # Standalone file outside CODEX_HOME/sessions
            s = report["summary"]
            totals = s.get("totals") or {}
            fleet = {
                "kind": "fleet",
                "root_source_id": None,
                "root_thread_id": (report.get("meta") or {}).get("id"),
                "current_source_id": None,
                "member_count": 1,
                "subagent_count": 0,
                "running_count": 1 if (report.get("activity") or {}).get("running") else 0,
                "metered_members": 1 if totals.get("total_tokens") is not None else 0,
                "totals": {
                    "total_tokens": totals.get("total_tokens"),
                    "input_tokens": totals.get("input_tokens"),
                    "cached_input_tokens": totals.get("cached_input_tokens"),
                    "output_tokens": totals.get("output_tokens"),
                    "requests": s.get("requests", 0),
                    "failures": (report.get("activity") or {}).get("failures", 0),
                },
                "members": [{
                    "source_id": None, "thread_id": (report.get("meta") or {}).get("id"),
                    "is_root": True, "is_self": True, "depth": 0, "role": "主线程",
                    "title": Path(source).name, "model": _latest_model(report),
                    "running": bool((report.get("activity") or {}).get("running")),
                    "turns": s.get("turns", 0), "requests": s.get("requests", 0),
                    "failures": (report.get("activity") or {}).get("failures", 0),
                    "total_tokens": totals.get("total_tokens"),
                }],
            }
        if args.json:
            print(json.dumps(fleet, ensure_ascii=False, allow_nan=False))
            return 0
        rows = []
        for m in fleet["members"]:
            prefix = "" if m["depth"] == 0 else ("  " * (m["depth"] - 1) + "|- ")
            mark = "*" if m.get("is_self") else ""
            rows.append((
                prefix + mark + clean(m["role"]),
                clean(m["title"])[:32],
                clean(m.get("model") or "--"),
                "运行中" if m.get("running") else "静默",
                f"{m['turns']} / {m['requests']}",
                fmt(m.get("total_tokens")),
                str(m.get("failures", 0)),
            ))
        tot = fleet["totals"]
        out = "\n".join([
            f"codex-context-lite | 编队拓扑 · {fleet['member_count']} 个线程（子代理 {fleet['subagent_count']} · 运行中 {fleet['running_count']}）",
            f"编队合计: Token {fmt(tot['total_tokens'])} · 请求 {fmt(tot['requests'])} · 失败 {fmt(tot['failures'])} ({fleet['metered_members']}/{fleet['member_count']} 含计量)",
            table(("角色", "会话 / 任务", "模型", "状态", "轮次/请求", "总 Token", "失败"), rows),
        ])
        _emit(out, redact=args.redact)
        return 0

    if cmd == "compare":
        p = argparse.ArgumentParser(prog="codex-context-lite compare")
        p.add_argument("session_a", metavar="SESSION_A")
        p.add_argument("session_b", metavar="SESSION_B")
        p.add_argument("--md", action="store_true")
        p.add_argument("--json", action="store_true")
        p.add_argument("--redact", action="store_true")
        args = p.parse_args(argv)
        home = codex_home()
        path_a = select_session(home, args.session_a)
        path_b = select_session(home, args.session_b)
        rep_a, rep_b = analyze(path_a), analyze(path_b)
        pa, pb = _status_payload(rep_a), _status_payload(rep_b)

        def uncached(rep):
            t = (rep["summary"].get("totals") or {})
            inp, cached = t.get("input_tokens"), t.get("cached_input_tokens")
            return (inp - cached) if (inp is not None and cached is not None) else None

        ua, ub = uncached(rep_a), uncached(rep_b)
        result = {"a": {**pa, "uncached_input_tokens": ua}, "b": {**pb, "uncached_input_tokens": ub}}
        if args.json:
            print(json.dumps(result, ensure_ascii=False, allow_nan=False))
            return 0

        def delta_str(va, vb, suffix="", digits=0):
            if va is None or vb is None:
                return "--"
            diff = vb - va
            sign = "+" if diff > 0 else ""
            if digits:
                return f"{sign}{diff:.{digits}f}{suffix}"
            return f"{sign}{fmt(diff)}{suffix}"

        rows = [
            ("模型", clean(pa["model"] or "--"), clean(pb["model"] or "--"), "--"),
            ("轮次 / 请求", f"{pa['turns']} / {pa['requests']}", f"{pb['turns']} / {pb['requests']}", delta_str(pa["requests"], pb["requests"], " 请求")),
            ("总处理 Token", fmt(pa["total_tokens"]), fmt(pb["total_tokens"]), delta_str(pa["total_tokens"], pb["total_tokens"])),
            ("未缓存输入", fmt(ua), fmt(ub), delta_str(ua, ub)),
            ("缓存命中率", f"{pa['cache_hit_rate'] * 100:.2f}%" if pa["cache_hit_rate"] is not None else "--",
             f"{pb['cache_hit_rate'] * 100:.2f}%" if pb["cache_hit_rate"] is not None else "--",
             delta_str(pa["cache_hit_rate"] * 100 if pa["cache_hit_rate"] is not None else None,
                       pb["cache_hit_rate"] * 100 if pb["cache_hit_rate"] is not None else None, " pp", 2)),
            ("当前窗口占用", f"{pa['occupancy_pct']:.1f}%" if pa["occupancy_pct"] is not None else "--",
             f"{pb['occupancy_pct']:.1f}%" if pb["occupancy_pct"] is not None else "--",
             delta_str(pa["occupancy_pct"], pb["occupancy_pct"], " pp", 1)),
            ("回复均速", f"{pa['output_speed_tps']:.1f} tok/s" if pa["output_speed_tps"] is not None else "--",
             f"{pb['output_speed_tps']:.1f} tok/s" if pb["output_speed_tps"] is not None else "--",
             delta_str(pa["output_speed_tps"], pb["output_speed_tps"], " tok/s", 1)),
            ("工具失败", str(pa["failures"]), str(pb["failures"]), delta_str(pa["failures"], pb["failures"])),
            ("体检评分 (启发式)", f"{pa['health_grade']} ({pa['health_score']})", f"{pb['health_grade']} ({pb['health_score']})",
             delta_str(pa["health_score"], pb["health_score"])),
        ]
        tbl = table(("指标", "会话 A", "会话 B", "B - A"), rows)
        header = "# codex-context-lite · A/B 对照" if args.md else "codex-context-lite | A/B 对照"
        body = f"{header}\nA: {clean(pa['path'])}\nB: {clean(pb['path'])}\n\n" + (fenced_text(tbl) if args.md else tbl)
        _emit(body, redact=args.redact)
        return 0

    if cmd == "update":
        p = argparse.ArgumentParser(prog="codex-context-lite update")
        p.add_argument("--check", action="store_true", help="仅检查版本，不应用更新")
        p.add_argument("--sync-codex", action="store_true", help="下载校验平台 ZIP 并调用 codex plugin add 同步 Codex 插件缓存")
        p.add_argument("--platform", choices=("macos", "windows"), default=None)
        p.add_argument("--install-dir", default=None)
        p.add_argument("--dry-run", action="store_true")
        p.add_argument("--force", action="store_true")
        p.add_argument("--json", action="store_true")
        args = p.parse_args(argv)
        if args.sync_codex:
            res = sync_codex_plugin(platform=args.platform, install_dir=args.install_dir, dry_run=args.dry_run)
        elif args.check:
            res = check_update()
        else:
            res = apply_update(force=args.force, dry_run=args.dry_run)
        if args.json:
            print(json.dumps(res, ensure_ascii=False, allow_nan=False))
        elif not res.get("ok"):
            print("codex-context-lite: " + clean(res.get("error") or "操作失败"), file=sys.stderr)
            return 1
        elif args.check:
            print(f"当前版本: v{res['current_version']} | 最新版本: v{res.get('latest_version') or '--'} | " +
                  ("发现新版本" if res.get("has_update") else "已是最新"))
        else:
            print(clean(res.get("message") or "更新完成。"))
        return 0 if res.get("ok") else 1

    if cmd == "burn":
        p = argparse.ArgumentParser(prog="codex-context-lite burn")
        p.add_argument("--hours", type=int, default=None)
        p.add_argument("--json", action="store_true")
        args = p.parse_args(argv)
        if args.hours is not None and not 1 <= args.hours <= 72:
            p.error("--hours 必须为 1 至 72 之间的整数。")
        rep = Insights(SessionStore(codex_home())).report()
        res = compute_burn_rate(rep["sessions"], window_hours=args.hours)
        if args.json:
            print(json.dumps(res, ensure_ascii=False, allow_nan=False))
            return 0
        sym, rate = ("¥", res["cny_rate"]) if res["currency"] == "CNY" else ("$", 1.0)
        rows = [
            ("滚动窗口", f"最近 {res['window_hours']} 小时 · {res['sessions_count']} 个活跃会话"),
            ("Token 速率", f"{fmt(res['tokens_per_min'])} tok/min · 窗口总计 {fmt(res['total_tokens'])}"),
            ("参考消费 (估算)", f"{sym}{res['estimated_cost_usd'] * rate:.2f} ({sym}{res['usd_per_hour'] * rate:.2f}/h)"),
            ("缓存命中省钱", f"{sym}{res['estimated_cache_savings_usd'] * rate:.2f}"),
            ("8h 工作日预测", f"{sym}{res['projected_workday_usd'] * rate:.2f}"),
            ("日预算进度", f"{_ascii_bar(res['window_budget_pct'] / 100.0)} {res['window_budget_pct']:.1f}% / {sym}{res['daily_budget_usd'] * rate:.2f}"),
            ("预算触顶预计", "已触顶" if res["hours_to_budget_cap"] == 0 else (f"约 {res['hours_to_budget_cap']} 小时" if res["hours_to_budget_cap"] is not None else "--")),
        ]
        print(f"codex-context-lite | 滚动燃尽率 ({res['note']})\n" + table(("指标", "数值"), rows))
        return 0

    if cmd == "note":
        p = argparse.ArgumentParser(prog="codex-context-lite note")
        p.add_argument("session_key", help="会话 ID / thread_id / source_id")
        star_grp = p.add_mutually_exclusive_group()
        star_grp.add_argument("--star", action="store_true")
        star_grp.add_argument("--unstar", action="store_true")
        p.add_argument("--tag", default=None, help="逗号分隔的标签，例如 perf,cache")
        p.add_argument("--text", default=None, help="复盘批注内容")
        p.add_argument("--json", action="store_true")
        args = p.parse_args(argv)
        starred = True if args.star else False if args.unstar else None
        res = save_session_note(args.session_key, starred=starred, tags=args.tag, note=args.text)
        if args.json:
            print(json.dumps(res, ensure_ascii=False, allow_nan=False))
        else:
            e = res["entry"]
            star_txt = "★" if e["starred"] else "☆"
            tags_txt = " ".join("#" + t for t in e["tags"]) or "--"
            print(f"已保存批注 [{star_txt}] {args.session_key} · 标签: {tags_txt}")
            if e["note"]:
                print("批注: " + clean(e["note"]))
        return 0

    if cmd == "notes":
        p = argparse.ArgumentParser(prog="codex-context-lite notes")
        p.add_argument("--starred", action="store_true")
        p.add_argument("--tag", default="")
        p.add_argument("--json", action="store_true")
        args = p.parse_args(argv)
        items = list_noted_sessions(starred_only=args.starred, tag=args.tag)
        if args.json:
            print(json.dumps({"count": len(items), "entries": items}, ensure_ascii=False, allow_nan=False))
            return 0
        if not items:
            print("暂无匹配的星标或批注会话。")
            return 0
        rows = [
            ("★" if it["starred"] else " ", clean(it["session_key"])[:24],
             ", ".join("#" + t for t in it["tags"]) or "--", clean(it["note"])[:56] or "--")
            for it in items
        ]
        print(f"codex-context-lite | 本地复盘批注 · {len(items)} 条\n" + table(("星", "会话", "标签", "批注"), rows))
        return 0

    if cmd == "config":
        p = argparse.ArgumentParser(prog="codex-context-lite config")
        p.add_argument("action", nargs="?", choices=("show", "init", "path"), default="show")
        p.add_argument("--force", action="store_true")
        p.add_argument("--json", action="store_true")
        args = p.parse_args(argv)
        if args.action == "path":
            print(str(get_config_path()))
            return 0
        if args.action == "init":
            res = init_config(force=args.force)
            if args.json:
                print(json.dumps(res, ensure_ascii=False, allow_nan=False))
            else:
                print(("已创建配置文件: " if res["created"] else "配置文件已存在（加 --force 覆盖）: ") + res["path"])
            return 0
        cfg = load_config(bypass_cache=True)
        print(json.dumps({"path": str(get_config_path()), "config": cfg}, ensure_ascii=False, indent=2))
        return 0

    if cmd == "check":
        p = argparse.ArgumentParser(prog="codex-context-lite check", description="Agent 质量门禁检查（不达标返回退出码 2）")
        p.add_argument("--session", metavar="ID_OR_PATH")
        p.add_argument("--max-occupancy", type=float, default=None, help="最大允许窗口占用百分比，如 85")
        p.add_argument("--min-cache", type=float, default=None, help="最低允许缓存命中率（0-1 或 0-100），如 0.75 或 75")
        p.add_argument("--max-failures", type=int, default=None, help="最大允许工具失败次数，如 2")
        p.add_argument("--min-health", type=int, default=None, help="最低允许启发式体检分（0-100），如 75")
        p.add_argument("--max-reasoning-ratio", type=float, default=None, help="最大允许推理输出占比（0-1 或 0-100），如 0.7 或 70")
        p.add_argument("--json", action="store_true")
        args = p.parse_args(argv)
        home = codex_home()
        source = select_session(home, args.session)
        report = analyze(source)
        payload = _status_payload(report)
        reason = report.get("reasoning") or {}

        def norm_ratio(val):
            return val / 100.0 if val > 1.0 else val

        checks = []

        def add_check(name, actual, threshold, passed, actual_str, threshold_str):
            checks.append({
                "name": name, "actual": actual, "threshold": threshold,
                "passed": bool(passed), "actual_text": actual_str, "threshold_text": threshold_str,
            })

        if args.max_occupancy is not None:
            occ = payload["occupancy_pct"]
            add_check("max_occupancy", occ, args.max_occupancy, occ is None or occ <= args.max_occupancy,
                      f"{occ:.1f}%" if occ is not None else "未计量", f"<= {args.max_occupancy:.1f}%")
        if args.min_cache is not None:
            th = norm_ratio(args.min_cache)
            hit = payload["cache_hit_rate"]
            add_check("min_cache", hit, th, hit is None or hit >= th,
                      f"{hit * 100:.1f}%" if hit is not None else "未计量", f">= {th * 100:.1f}%")
        if args.max_failures is not None:
            fail = payload["failures"]
            add_check("max_failures", fail, args.max_failures, fail <= args.max_failures,
                      str(fail), f"<= {args.max_failures}")
        if args.min_health is not None:
            sc = payload["health_score"]
            add_check("min_health", sc, args.min_health, sc is not None and sc >= args.min_health,
                      f"{sc}/100" if sc is not None else "未计量", f">= {args.min_health}/100")
        if args.max_reasoning_ratio is not None:
            th = norm_ratio(args.max_reasoning_ratio)
            rr = reason.get("reasoning_ratio")
            add_check("max_reasoning_ratio", rr, th, rr is None or rr <= th,
                      f"{rr * 100:.1f}%" if rr is not None else "未计量", f"<= {th * 100:.1f}%")

        if not checks:
            # Default balanced baseline when no flags are explicitly passed
            occ = payload["occupancy_pct"]
            sc = payload["health_score"]
            add_check("max_occupancy", occ, 85.0, occ is None or occ <= 85.0,
                      f"{occ:.1f}%" if occ is not None else "未计量", "<= 85.0%")
            add_check("min_health", sc, 60, sc is not None and sc >= 60,
                      f"{sc}/100" if sc is not None else "未计量", ">= 60/100")

        ok = all(c["passed"] for c in checks)
        result = {"ok": ok, "path": payload["path"], "checks": checks}
        if args.json:
            print(json.dumps(result, ensure_ascii=False, allow_nan=False))
        else:
            rows = [("PASS" if c["passed"] else "FAIL", c["name"], c["actual_text"], c["threshold_text"]) for c in checks]
            print(f"codex-context-lite | 质量门禁 · {'PASS' if ok else 'FAIL'}\n" + table(("结果", "检查项", "实测值", "阈值"), rows))
        return 0 if ok else 2

    raise ValueError("未知子命令: " + str(cmd))
