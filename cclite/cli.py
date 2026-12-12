"""Portable CLI. The source Codex home is never opened for writing."""
import argparse
import json
import locale
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
import webbrowser
from pathlib import Path

from .fleet import FleetIndex
from .insights import Insights
from .live import SessionStore
from .ops import SUBCOMMANDS, run_subcommand
from .parser import analyze, estimate, read_meta, readable
from .redact import redact_text
from .report import write_html, write_snippet
from .retries import retry_page
from .updater import apply_update, check_update, sync_codex_plugin


def codex_home():
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex").expanduser()


def configure_console():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError, ValueError):
        pass
    if sys.platform == "win32" and sys.stdout.isatty():
        try:
            import ctypes
            ctypes.windll.kernel32.SetConsoleOutputCP(65001)
        except (AttributeError, OSError):
            pass


def clean(value):
    # Do not let untrusted rollout text inject terminal escapes or table rows.
    return "".join(c if not unicodedata.category(c).startswith("C") else " " for c in str(value))


def width(value):
    return sum(0 if unicodedata.combining(c) else 2 if unicodedata.east_asian_width(c) in ("W", "F") else 1 for c in value)


def table(headers, rows):
    rows = [[clean(x) for x in headers]] + [[clean(x) for x in row] for row in rows]
    widths = [max(width(row[i]) for row in rows) for i in range(len(headers))]
    border = "+" + "+".join("-" * (w + 2) for w in widths) + "+"
    lines = [border]
    for i, row in enumerate(rows):
        lines.append("| " + " | ".join(x + " " * (w - width(x)) for x, w in zip(row, widths)) + " |")
        if i == 0:
            lines.append(border)
    lines.append(border)
    return "\n".join(lines)


def fmt(value):
    if value is None:
        return "--"
    return format(value, ",.0f")


def format_output_speed(reading):
    rate = reading.get("tokens_per_second") if reading else None
    return f"{rate:.1f} tok/s" if rate is not None else "--"


def fenced_text(text):
    fence = "`" * max(3, max((len(match.group()) + 1 for match in re.finditer(r"`+", text)), default=3))
    return fence + "text\n" + text + "\n" + fence


def insights_text(report, as_markdown):
    counts = report["totals"]
    cache = report["cache_hit_rate"]
    period = report.get("period")
    scope = f"最近 {report['days']} 天修改过的聊天 · 会话全程" if report["days"] else "全部本地普通聊天"
    if period:
        scope = f"{period['start']} 至 {period['end']} · 按计量日"
    rows = [("范围", scope),
            ("会话 / 含计量", f"{len(report['sessions'])} / {report['metered']}"),
            ("处理 Token（含缓存）", fmt(counts["total_tokens"])),
            ("Input / cached", f"{fmt(counts['input_tokens'])} / {fmt(counts['cached_input_tokens'])}"),
            ("成对计量的未缓存输入", fmt(report["uncached_input_tokens"])),
            ("Output / reasoning", f"{fmt(counts['output_tokens'])} / {fmt(counts['reasoning_output_tokens'])}"),
            ("缓存命中率", f"{cache:.2%}" if cache is not None else "--"),
            ("工具调用 / 压缩", f"{fmt(report['tool_calls'])} / {fmt(report['compactions'])}"),
            ("部分历史 / 暂不可读", f"{report['partial']} / {report['unreadable']}")]
    heading = "# Codex Context Lite · Insights" if as_markdown else "codex-context-lite | Insights"
    values = "\n".join(f"- {label} · {value}" for label, value in rows) if as_markdown else table(("指标", "数值"), rows)
    sections = [heading, values]
    comparison = report.get("comparison")
    if comparison:
        week_rows = []
        for side, label in (("previous", "上期"), ("current", "本期")):
            week = comparison[side]
            average = week["average_uncached"]
            week_rows.append((label, f"{week['start']} ~ {week['end']}", fmt(week["requests"]),
                              "--" if average is None else f"{average:,.1f}",
                              f"{week['uncached_readings']}/{week['requests']}", format_output_speed(week["output_speed"]),
                              fmt(week["output_speed"]["samples"])))
        body = table(("周期", "本地日期", "普通请求", "未缓存输入/请求", "缓存计量覆盖", "正文速度", "测速回复"), week_rows)
        sections.extend(["## 两周对比" if as_markdown else "两周对比", fenced_text(body) if as_markdown else body])
    projects = [(p["cwd"] or "未记录目录", fmt(p["session_count"]), fmt(p["totals"]["total_tokens"]))
                for p in report["projects"] if p["session_count"]]
    tools = [(r["name"], fmt(r["sessions"]), fmt(r["calls"])) for r in report["tool_ranking"][:8]]
    models = []
    for model in report["model_usage"]:
        peak = model["peak_occupancy"]
        pct = format(peak["input_tokens"] / peak["window"], ".2%") if peak else "--"
        speed = model.get("output_speed")
        models.append((model["model"] or "模型未知", fmt(model["requests"]), fmt(model["uncached_input_tokens"]),
                       fmt(model["output_tokens"]), pct, format_output_speed(speed), fmt(speed["samples"] if speed else 0)))
    for title, columns, entries in (("项目用量", ("项目", "会话", "处理 Token"), projects[:8]),
                                    ("工具排行", ("工具", "涉及会话", "调用次数"), tools),
                                    ("模型用量", ("模型", "普通请求", "已知未缓存输入", "已知输出", "最高占用", "回复输出速度", "测速回复"), models)):
        if entries:
            content = table(columns, entries)
            sections.extend([("## " if as_markdown else "") + title, fenced_text(content) if as_markdown else content])
    return "\n\n".join(sections)


def terminal(report):
    s = report["summary"]
    totals = s["totals"] or {}
    peak = s["peak"] or {}
    speed = s.get("output_speed") or {}
    rows = [
        ("Lines / bad", fmt(s["lines"]) + " / " + fmt(report["diagnostics"].get("bad_lines", 0))),
        ("Turns / context records", fmt(s["turns"]) + " / " + fmt(s["turn_context_records"])),
        ("Metered turns", fmt(s["metered_turns"])),
        ("Requests / response IDs", fmt(s["requests"]) + " / " + fmt(s["response_ids"])),
        ("Compaction requests", fmt(s["compaction_requests"])),
        ("Tool calls / compactions", fmt(s["tool_calls"]) + " / " + fmt(s["compactions"])),
        ("Total", fmt(totals.get("total_tokens"))),
        ("Input / cached", fmt(totals.get("input_tokens")) + " / " + fmt(totals.get("cached_input_tokens"))),
        ("Output / reasoning", fmt(totals.get("output_tokens")) + " / " + fmt(totals.get("reasoning_output_tokens"))),
        ("最近实测回复输出速度", format_output_speed(speed.get("latest"))),
        ("平均回复输出速度", format_output_speed(speed) + " · " + fmt(speed.get("samples", 0)) + " 条已计量回复"),
        ("Cache hit", format(s["cache_hit_rate"] * 100, ".2f") + "%" if s["cache_hit_rate"] is not None else "--"),
        ("Current / window", fmt(s["current_input"]) + " / " + fmt(s["current_window"])),
        ("Peak / window", fmt(peak.get("input_tokens")) + " / " + fmt(peak.get("window"))),
        ("Session span (seconds)", fmt(s["duration_seconds"])),
        ("Start", s["start"] or "--"), ("End", s["end"] or "--"),
    ]
    out = ["codex-context-lite | Context", "File: " + clean(report["path"]),
           "Session: " + clean(report["meta"].get("session_id") or "--"),
           "CWD: " + clean(report["meta"].get("cwd") or "--"), table(("Metric", "Value"), rows),
           "Totals source: " + s["totals_source"],
           "cached is included in input; reasoning is included in output.",
           "\nCurrent categories: 估算值，非官方分类统计 (estimate)"]
    reading = s.get("current_reading")
    if reading:
        source = "R" + str(reading["step"]) if reading["step"] else "window reset"
        out.append(" · ".join(str(v) for v in (source, clean(reading["model"] or ""), reading["timestamp"]) if v))
        pending = []
        if reading["pending_items"]:
            pending.append(fmt(reading["pending_items"]) + " visible items")
        if reading["pending_model"]:
            pending.append("model " + clean(reading["pending_model"]))
        if reading["pending_compaction"]:
            pending.append("compaction")
        if pending:
            out.append("Awaiting measurement: " + ", ".join(pending))
    current = s["current_input"]
    out.append(table(("Category", "Tokens (estimate)", "% of used input (estimate)"), [
        (category["name"], "≈" + fmt(value) if current is not None else "--",
         f"≈{100 * value / current:.1f}%" if current else "--")
        for category, value in zip(report["categories"], report["estimates"]["current"])]))
    out.append("\nTool distribution (elapsed call/output interval, includes waiting):")
    out.append(table(("Tool", "Calls", "Outputs", "Timed", "Avg sec", "Total sec"), [(t["name"], fmt(t["calls"]), fmt(t["outputs"]), fmt(t["timed_calls"]), "--" if t["average_seconds"] is None else format(t["average_seconds"], ".3f"), "--" if t["total_seconds"] is None else format(t["total_seconds"], ".3f")) for t in report["tools"]]))
    ranked = (report.get("tool_residency") or {}).get("top", [])
    if ranked:
        out.append("\n工具输出驻留排行 · ≈ estimate · 估算值，非官方分类统计")
        out.append(table(("工具", "日志行", "单份 Token", "可见请求数", "Token·请求", "首次 / 末次"), [
            (row["tool"], fmt(row["line"]), "≈" + fmt(row["size_estimate"]), fmt(row["requests"]),
             "≈" + fmt(row["token_requests_estimate"]), "R{} / R{}".format(row["first"]["step"], row["last"]["step"]))
            for row in ranked]))
    groups = report.get("activity", {}).get("retry_groups") or {}
    failed = sorted(((r["result_line"], key, r["line"]) for key, group in groups.items() for r in group
                     if r["status"] == "failed"), reverse=True)
    if failed:
        states = {"failed": "失败", "completed": "成功", "interrupted": "中止"}
        rows = []
        for _, key, line in failed[:8]:
            retry = retry_page(groups[key], line)
            latest = retry["latest"]
            rows.append(("#" + str(line), retry["count"], retry["successes"],
                         (states.get(latest["status"], "结果未注明") + " #" + str(latest["line"])) if latest else "暂无已确认重试"))
        out.append("\n失败与重试 · 最近 {} / {} 条有完整命令和目录的失败".format(len(rows), len(failed)))
        out.append(table(("失败记录", "后续次数", "成功次数", "最近结果"), rows))
    out.append("\nTurns:")
    out.append(table(("Turn ID", "Model", "Start", "End / last seen", "Peak", "Tools", "Abort"), [(t["turn_id"], ", ".join(t["models"]) or "--", t["start"] or "--", t["end"] or (t["last_seen"] or "--") + " (open)", fmt(t["peak_input"]), fmt(t["tool_calls"]), "yes" if t["aborted"] else "no") for t in report["turns"]]))
    if report["events"]:
        out.append("\nContext events:")
        out.append(table(("Step", "Type", "Time", "Description"), [(fmt(e["step"]), e["kind"], e["timestamp"] or "--", e["description"] + ((" [" + fmt(e.get("before_input")) + " -> " + fmt(e.get("after_input")) + "]") if e["kind"] == "compaction" else "")) for e in report["events"]]))
    if report.get("prompt_input"):
        p = report["prompt_input"]
        out.extend(["\nPrompt input: " + p["status"], p["note"]])
        if p.get("items"):
            out.append(table(("Item", "Chars", "Tokens (estimate)"), [(x["name"], fmt(x["chars"]), "≈" + fmt(x["estimate_tokens"])) for x in p["items"]]))
    out.extend("Note: " + x for x in report["warnings"])
    out.extend(["Note: " + report["estimates"]["method"],
                "Note: 历史分类是可见内容的重建估算；缺少加密内容、隐式注入和服务端裁剪信息。",
                "Note: 单文件口径；不合并分支/子代理。会话跨度包含空闲时间。"])
    return "\n".join(out)


def doctor_text(report, as_markdown=False):
    health = report.get("health") or {}
    grade = health.get("grade", "--")
    score = health.get("score", "--")
    label = health.get("label", "--")
    dim_rows = [
        (d["label"], f"{d['score']} / {d['max']}", "已计量" if d.get("measured") else "未计量", d.get("detail", ""))
        for d in health.get("dimensions") or ()
    ]
    lines = [
        "# codex-context-lite · 会话体检" if as_markdown else "codex-context-lite | 会话体检",
        f"评级: {grade} ({score}/100 · {label}) · {health.get('note', '启发式体检分，非官方指标')}",
        "File: " + clean(report.get("path") or "--"),
        "CWD: " + clean((report.get("meta") or {}).get("cwd") or "--"),
    ]
    if dim_rows:
        tbl = table(("维度", "得分", "状态", "说明"), dim_rows)
        lines.append(fenced_text(tbl) if as_markdown else tbl)
    findings = health.get("findings") or []
    if findings:
        lines.append("\n## 关键发现" if as_markdown else "\n关键发现:")
        for item in findings:
            loc = (item.get("target") or {}).get("label")
            suffix = f" ({loc})" if loc else ""
            lines.append(f"- [{item.get('severity', 'info')}] {clean(item['title'])}{suffix}: {clean(item['detail'])}")
    else:
        lines.append("\n未检测到明显风险项。")
    recs = health.get("recommendations") or []
    if recs:
        lines.append("\n## 省钱与提速建议" if as_markdown else "\n省钱与提速建议:")
        for rec in recs:
            lines.append("- " + clean(rec))
    cmd = health.get("smart_compact_cmd")
    if cmd:
        lines.append("\n## 定制 /compact 建议" if as_markdown else "\n定制 /compact 建议:")
        lines.append(fenced_text(cmd) if as_markdown else clean(cmd))
    return "\n".join(lines) + ("\n" if as_markdown else "")


def markdown(report):
    # Keep literal table text safe even if a log includes a Markdown fence.
    return "# codex-context-lite · Context\n\n" + fenced_text(terminal(report)) + "\n"


def discover(home):
    return [p for p in (home / "sessions").glob("*/*/*/rollout-*.jsonl") if p.is_file()]


def select_session(home, selector=None):
    if selector:
        path = Path(selector).expanduser()
        if path.is_file():
            return path
    files = discover(home)
    if not selector:
        if not files:
            raise ValueError("未找到 rollout；可用 --session 指定 JSONL 文件。")
        return max(files, key=lambda p: p.stat().st_mtime_ns)
    matches = []
    for p in files:
        meta = read_meta(p)
        ids = (meta.get("id"), meta.get("session_id"))
        if any(isinstance(x, str) and x.startswith(selector) for x in ids):
            matches.append((p, meta))
    if not matches:
        raise ValueError("没有匹配的 session ID 或文件路径。")
    roots = [p for p, m in matches if m.get("id") == m.get("session_id")]
    if len(roots) == 1:
        return roots[0]
    if len(matches) == 1:
        return matches[0][0]
    raise ValueError("session ID 匹配多个分支，请使用完整文件路径：\n" + "\n".join(str(p) for p, _ in matches))


def decode_output(data):
    if isinstance(data, str):
        return data
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode(locale.getpreferredencoding(False), errors="replace")


def command_for(executable, args, platform=None):
    if (platform or sys.platform) == "win32" and Path(executable).suffix.lower() in (".cmd", ".bat"):
        return ["cmd", "/c", executable] + list(args)
    return [executable] + list(args)


def prompt_input(report):
    result = {"status": "skipped", "items": [], "note": ""}
    executable = shutil.which("codex")
    cwd = report["meta"].get("cwd")
    if not executable:
        result["note"] = "未找到 codex，已跳过 --prompt-input。"
        return result
    if not isinstance(cwd, str) or not Path(cwd).is_dir():
        result["note"] = "会话 cwd 在本机不可用，已跳过 --prompt-input，避免错误的 AGENTS.md 上下文。"
        return result
    # A throwaway home prevents diagnostic logs/config from modifying the user's
    # Codex home. No auth, remote plugins or MCP server configuration is copied.
    # This is a local debug command, never 'exec', 'login', or an API request.
    with tempfile.TemporaryDirectory(prefix="codex-context-prompt-") as temp:
        env = os.environ.copy()
        env["CODEX_HOME"] = temp
        for key in ("OPENAI_API_KEY", "OPENAI_BASE_URL", "CODEX_API_KEY"):
            env.pop(key, None)
        config = Path(temp) / "config.toml"
        config.write_text('[analytics]\nenabled = false\n[feedback]\nenabled = false\n', encoding="utf-8")
        command = command_for(executable, ["debug", "prompt-input", "hello"])
        try:
            completed = subprocess.run(command, cwd=Path(cwd), env=env, capture_output=True,
                                       timeout=30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.TimeoutExpired) as exc:
            result["note"] = "本地 prompt-input 诊断不可用，已跳过：" + type(exc).__name__
            return result
        if completed.returncode:
            result["note"] = "当前 codex 不支持或无法运行 debug prompt-input，已跳过。"
            result["detail"] = clean(decode_output(completed.stderr))[:300]
            return result
        text = decode_output(completed.stdout)
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        result["note"] = "prompt-input 返回非 JSON，格式未确认；保留诊断预览，不猜测分类。"
        result["preview"] = text[:320]
        return result
    # Supported structured variants; do not guess classifications from plain prose.
    parts = []
    if isinstance(data, dict):
        for key in ("additional_tools", "base_instructions", "skills", "skills_instructions", "environment", "user_prompt", "input", "messages"):
            if key in data:
                parts.append((key, data[key]))
    elif isinstance(data, list):
        for item in data:
            if not isinstance(item, dict):
                continue
            typ, role = item.get("type"), item.get("role")
            visible = readable(item)
            if typ == "additional_tools":
                name, value = "additional_tools", item.get("tools", [])
            elif "<skills_instructions>" in visible and role == "developer":
                name, value = "skills", visible
            elif visible.lstrip().startswith("<environment_context>"):
                name, value = "environment", visible
            elif visible.lstrip().startswith("<multi_agent_role>"):
                name, value = "multi-agent role", visible
            elif visible.lstrip().startswith("<multi_agent_mode>"):
                name, value = "multi-agent mode", visible
            elif role == "user" and visible == "hello":
                name, value = "user prompt", visible
            elif role == "developer" and visible.startswith("You are Codex"):
                name, value = "base instructions", visible
            else:
                name, value = str(role or typ or "item"), visible or item
            parts.append((name, value))
    for key, value in parts:
        visible = readable(value) or json.dumps(value, ensure_ascii=False)
        result["items"].append({"name": key, "chars": len(visible), "preview": visible[:320], "estimate_tokens": estimate(visible)})
    result["status"] = "ok" if parts else "skipped"
    result["note"] = "本机当前版本的隔离诊断，cwd 与被分析会话一致；临时 CODEX_HOME 未复制原用户配置/插件，输出可含本机内置 skills，不代表历史请求。估算值，非官方分类统计 · estimate。" if parts else "未知 prompt-input JSON 结构，已跳过分类。"
    return result


def validate_output(path, source, home):
    resolved = path.resolve()
    for protected in (home.resolve(), (Path.home() / ".codex").resolve()):
        if resolved == protected or protected in resolved.parents:
            raise ValueError("输出路径不能位于 Codex home 内。")
    if source is not None and resolved == source.resolve():
        raise ValueError("输出路径不能覆盖输入 rollout。")
    if source is not None and path.exists() and source.exists() and path.samefile(source):
        raise ValueError("输出路径不能是输入 rollout 的硬链接。")
    name = path.name
    if any(c in '<>:"/\\|?*' or ord(c) < 32 for c in name) or name.endswith((" ", ".")):
        raise ValueError("输出文件名包含 Windows 不支持的字符。")
    stem = name.split(".")[0].upper()
    if stem in {"CON", "PRN", "AUX", "NUL"} | {"COM" + str(i) for i in range(1, 10)} | {"LPT" + str(i) for i in range(1, 10)}:
        raise ValueError("输出文件名是 Windows 保留名称。")


def main(argv=None):
    configure_console()
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    if raw_argv and raw_argv[0] in SUBCOMMANDS:
        try:
            return run_subcommand(
                raw_argv[0], raw_argv[1:],
                helpers={"codex_home": codex_home, "select_session": select_session, "table": table,
                         "clean": clean, "fmt": fmt, "doctor_text": doctor_text, "fenced_text": fenced_text},
            )
        except BrokenPipeError:
            return 0
        except (OSError, ValueError) as exc:
            print("codex-context-lite: " + str(exc), file=sys.stderr)
            return 1
    parser = argparse.ArgumentParser(prog="codex-context-lite", description="只读、离线的 Codex rollout Context 报告 (Python 3.9+)")
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--last", action="store_true", help="最近修改的单个 rollout（默认）")
    selection.add_argument("--session", metavar="ID_OR_PATH")
    selection.add_argument("--days", type=int, metavar="N", help="汇总最近 N 个本地日期内修改过的聊天")
    selection.add_argument("--meter-days", type=int, metavar="N", help="按计量日期汇总最近 N 个本地日期的用量")
    selection.add_argument("--all", action="store_true", help="汇总所有本地普通聊天")
    output = parser.add_mutually_exclusive_group()
    output.add_argument("--json", action="store_true", help="UTF-8 JSON 到 stdout")
    output.add_argument("--md", action="store_true", help="Markdown 到 stdout")
    output.add_argument("--html", nargs="?", const="codex-context-report.html", metavar="OUT", help="终端报告 + 单文件离线 HTML")
    output.add_argument("--snippet", metavar="OUT", help="导出单会话脱敏诊断 HTML")
    parser.add_argument("--request", type=int, metavar="B", help="片段打开时定位的请求编号")
    parser.add_argument("--compare", type=int, metavar="A", help="片段的对照请求编号（默认上一次请求）")
    parser.add_argument("--range", type=int, nargs=2, metavar=("FIRST","LAST"), help="片段内的连续请求范围（含两端）")
    parser.add_argument("--open", action="store_true", help="打开 HTML；未指定 --html 时使用默认文件名")
    parser.add_argument("--prompt-input", action="store_true", help="一次隔离的本地 codex debug prompt-input 诊断")
    parser.add_argument("--doctor", action="store_true", help="输出单会话 5 维启发式体检与定制 /compact 建议")
    parser.add_argument("--redact", action="store_true", help="对终端与 Markdown 文本输出脱敏（掩码路径用户名、邮箱与密钥）")
    parser.add_argument("--check-update", action="store_true", help="手动检查 GitHub Releases 是否有新版本（默认零后台联网）")
    parser.add_argument("--update", action="store_true", help="下载并应用 SHA-256 校验通过的最新更新包（失败自动回滚）")
    parser.add_argument("--sync-codex", action="store_true", help="配合 --update 下载校验平台 ZIP 并同步 Codex 插件缓存")
    parser.add_argument("--force", action="store_true", help="配合 --update 强制重新应用最新更新包")
    parser.add_argument("--dry-run", action="store_true", help="配合 --update 仅下载与校验，不写入本地文件")
    parser.add_argument("--no-color", action="store_true", help="禁用颜色（当前版本所有终端输出均无 ANSI）")
    args = parser.parse_args(argv)
    if args.check_update or args.update:
        if args.check_update and args.update:
            parser.error("--check-update 与 --update 不能同时指定。")
        if args.update and args.sync_codex:
            res = sync_codex_plugin(dry_run=args.dry_run)
        elif args.update:
            res = apply_update(force=args.force, dry_run=args.dry_run)
        else:
            res = check_update()
        if args.json:
            print(json.dumps(res, ensure_ascii=False, allow_nan=False))
        elif not res.get("ok"):
            print("codex-context-lite: " + clean(res.get("error") or "操作失败"), file=sys.stderr)
            return 1
        elif args.update:
            print(clean(res.get("message") or "更新完成。"))
        else:
            print(f"codex-context-lite | 版本检查")
            print(f"当前版本: v{res['current_version']}")
            print(f"最新版本: v{res['latest_version']}" if res.get("latest_version") else "最新版本: --")
            if res.get("has_update"):
                hint = "可运行 --update 一键更新" if res.get("can_auto_apply") else "请前往发布页下载更新"
                print(f"状态: 发现新版本（{hint}）")
            else:
                print("状态: 当前已是最新版本")
            print("发布页: " + str(res.get("releases_url") or ""))
        return 0 if res.get("ok") else 1
    aggregate = args.all or args.days is not None or args.meter_days is not None
    if args.snippet is None and any(v is not None for v in (args.request, args.compare, args.range)):
        parser.error("--request、--compare 和 --range 需配合 --snippet。")
    if args.snippet is not None and (aggregate or args.prompt_input or args.doctor):
        parser.error("--snippet 只读取单个会话的既有计量。")
    if args.doctor and aggregate:
        parser.error("--doctor 需要指定单个会话。")
    if args.days is not None and args.days <= 0:
        parser.error("--days 必须是正整数。")
    if args.meter_days is not None and args.meter_days <= 0:
        parser.error("--meter-days 必须是正整数。")
    if aggregate and args.prompt_input:
        parser.error("--prompt-input 需要指定单个会话。")
    if args.open and (args.json or args.md):
        parser.error("--open 需搭配 HTML 输出，不能与 --json / --md 同用。")
    try:
        home = codex_home()
        source = None if aggregate else select_session(home, args.session)
        out = Path(args.snippet).expanduser() if args.snippet is not None else None
        if out is None and (args.html is not None or args.open):
            out = Path(args.html or "codex-context-report.html").expanduser()
        if out:
            validate_output(out, source, home)
        report = Insights(SessionStore(home)).report(args.days, meter_days=args.meter_days, include_phases=out is not None) if aggregate else analyze(source)
        if args.prompt_input:
            report["prompt_input"] = prompt_input(report)
            if report["prompt_input"]["status"] != "ok":
                print(report["prompt_input"]["note"], file=sys.stderr)
        if out and args.snippet is None:
            if not aggregate and source is not None:
                store = SessionStore(home)
                resolved_src = Path(source).resolve()
                match_row = next((r for r in store.sessions() if r["_path"] == resolved_src), None)
                if match_row is not None:
                    flt = FleetIndex(store).build(match_row, anchor_report=report)
                    if flt["subagent_count"] > 0:
                        report["fleet"] = flt
            write_html(report, out)
        if args.snippet is not None:
            clip = write_snippet(report, out, target=args.request, base=args.compare, bounds=args.range)
            print(f"脱敏诊断片段 · R{clip['target']} · 范围 R{clip['first']}–R{clip['last']}")
        elif args.json:
            payload = report["health"] if args.doctor else report
            print(json.dumps(payload, ensure_ascii=False, allow_nan=False))
        elif args.doctor:
            text = doctor_text(report, as_markdown=args.md)
            print(redact_text(text) if args.redact else text, end="" if args.md else "\n")
        elif aggregate:
            text = insights_text(report, args.md)
            print(redact_text(text) if args.redact else text)
        elif args.md:
            text = markdown(report)
            print(redact_text(text) if args.redact else text)
        else:
            text = terminal(report)
            print(redact_text(text) if args.redact else text)
        if out:
            print("\nHTML: " + str(out.resolve()))
        if args.open and out:
            try:
                if not webbrowser.open(out.resolve().as_uri()):
                    print("浏览器未自动打开；可双击生成的 HTML。", file=sys.stderr)
            except (OSError, webbrowser.Error):
                print("浏览器未自动打开；可双击生成的 HTML。", file=sys.stderr)
        return 0
    except BrokenPipeError:
        return 0
    except (OSError, ValueError) as exc:
        print("codex-context-lite: " + str(exc), file=sys.stderr)
        return 1
