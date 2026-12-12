"""Read-only metrics across distinct local chats, without loading message bodies."""
import copy
import hashlib
import json
import re
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone

from . import __version__
from .activity import command_info, command_programs, tool_outcome
from .burn import compute_burn_rate, session_ref_cost
from .coldstart import extract_schema_servers, tool_server_name
from .comparison import CommandEvidence, add_task_metrics, task_metrics
from .config import estimate_cache_savings_usd, estimate_cost_usd, get_config_path, load_config
from .live import fingerprint
from .notes import get_notes_path, load_notes_store
from .parser import Analyzer, ROLLOUT_DECODER, TOKEN_KEYS, locate_events, readable, timestamp, usage
from .speed import speed_totals


METRIC_EVENTS = (b'"session_meta"', b'"token_count"', b'"token_usage_record"', b'"task_started"', b'"task_complete"', b'"turn_aborted"', b'"turn_context"', b'"compacted"',
                 b'"function_call"', b'"custom_tool_call"', b'"additional_tools"', b'<skills_instructions>', b'"AgentMessage"', b'"CommandExecution"')


class SegmentTail:
    """Consume complete logical records from verified prefixes and one growing tail."""
    def __init__(self, markers):
        self.markers = markers
        self.line = self.offset = self.bytes_read = 0
        self.state = None
        self.anchor = b""

    def can_resume(self, state):
        if self.state is None or self.state[:-1] != state[:-1]:
            return False
        old_path, _, old = self.state[-1]
        path, _, new = state[-1]
        if path != old_path or old[:2] != new[:2] or new[2] < old[2]:
            return False
        if old == new:
            return True
        return new[2] > old[2] and self._anchor(path) == self.anchor

    def _anchor(self, path):
        with path.open("rb") as stream:
            size = min(self.offset, 256)
            stream.seek(self.offset - size)
            return stream.read(size)

    def read(self, state, consume):
        segments = state if self.state is None else state[-1:]
        changed = False
        for path, limit, fp in segments:
            end = fp[2] if limit is None else limit
            offset = self.offset if self.state is not None else 0
            with path.open("rb") as stream:
                stream.seek(offset)
                while offset < end:
                    raw = stream.readline(end - offset)
                    self.bytes_read += len(raw)
                    if not raw.endswith(b"\n"):
                        break
                    offset += len(raw)
                    self.line += 1
                    if not any(mark in raw for mark in self.markers):
                        continue
                    try:
                        event = ROLLOUT_DECODER.decode(raw.decode(encoding="utf-8", errors="replace").strip())
                    except (ValueError, RecursionError):
                        continue
                    if isinstance(event, dict) and isinstance(event.get("payload"), dict):
                        consume(self.line, event)
                        changed = True
            self.offset = offset
            after = fingerprint(path)
            if after[:2] != fp[:2] or after[2] < end or (after[2] == fp[2] and after[3] != fp[3]):
                raise OSError("读取期间日志已替换或截断")
        self.anchor = self._anchor(state[-1][0])
        self.state = state
        return changed


def day_metrics():
    return {"tokens": Counter(), "turns": set(), "tools": Counter(), "programs": {}, "compactions": 0,
            "model": None, "model_usage": {}, "partial": False, "complete_split": True, "last_activity": None,
            "peak_occupancy": None, "latest_compaction": None, "input_readings": 0, "known_windows": 0, "task": task_metrics()}


def higher_occupancy(previous, candidate):
    if previous is None or candidate is None:
        return candidate or previous
    left = previous["input_tokens"] * candidate["window"]
    right = candidate["input_tokens"] * previous["window"]
    if right > left or (right == left and candidate["line"] > previous["line"]):
        return candidate
    return previous


def cache_pair(counts):
    if counts:
        total, cached = counts.get("input_tokens"), counts.get("cached_input_tokens")
        if total is not None and cached is not None and 0 <= cached <= total:
            return total, cached
    return None


def add_program(groups, name, calls, failed, line):
    row = groups.setdefault(name, {"calls": 0, "failed": 0, "line": 0})
    row["calls"] += calls
    row["failed"] += failed
    row["line"] = max(row["line"], line)


def reconciles(counts):
    pair = cache_pair(counts)
    output = counts.get("output_tokens") if counts else None
    return pair is not None and output is not None and pair[0] + output == counts.get("total_tokens")


def merge_model(groups, model, reading):
    row = groups.setdefault(model, {"model": model})
    for key in ("requests", "uncached_input_tokens", "output_tokens", "uncached_readings", "output_readings", "known_windows"):
        value = reading.get(key)
        if value is not None:
            row[key] = (row.get(key) or 0) + value
        else:
            row.setdefault(key, None if key in ("uncached_input_tokens", "output_tokens") else 0)
    row["peak_occupancy"] = higher_occupancy(row.get("peak_occupancy"), reading.get("peak_occupancy"))
    if reading.get("output_speed") is not None:
        row["output_speed"] = speed_totals((row.get("output_speed"), reading["output_speed"]))


class ChatMetrics:
    def __init__(self, path, inherited, external):
        self.tail = SegmentTail(METRIC_EVENTS)
        self.inherited = inherited
        self.external = external
        self.totals = self.baseline = None
        self.previous = None if inherited else dict.fromkeys(TOKEN_KEYS, 0)
        self.daily = defaultdict(day_metrics)
        self.turns = set()
        self.tools = Counter()
        self.programs = {}
        self.command_ids = set()
        self.commands = CommandEvidence()
        self.phase_markers = []
        self.reply_markers = {}
        self.task = task_metrics()
        self.compactions = 0
        self.model = None
        self.schema_servers = {}
        self.skill_injections = 0
        self.skills_read = Counter()
        self.meter = Analyzer(path)
        self.latest_compaction = None
        self.result = None

    def consume(self, line, event):
        kind, payload = event.get("type"), event["payload"]
        subtype = payload.get("type")
        if kind == "session_meta":
            if isinstance(payload.get("cwd"), str):
                self.commands.root = payload["cwd"]
            return
        if kind == "response_item" and subtype == "additional_tools":
            self.schema_servers = extract_schema_servers(payload.get("tools", []))
            return
        if kind == "response_item" and subtype == "message" and payload.get("role") in ("developer", "user", "system"):
            if "<skills_instructions>" in readable(payload.get("content")):
                self.skill_injections += 1
            return
        if kind in ("turn_context", "token_usage_record", "compacted") or (
                kind == "event_msg" and subtype in ("task_started", "task_complete", "turn_aborted", "token_count", "item_completed")):
            self.meter.line = line
            self.meter.consume(event, metering_only=True)
        if kind == "turn_context" or kind == "event_msg" and subtype in ("task_started", "task_complete", "turn_aborted"):
            self.phase_markers.append([line, self.meter.ts, "boundary"])
        counted_tool = kind == "response_item" and subtype in ("function_call", "custom_tool_call")
        item = payload.get("item")
        command_item = kind == "event_msg" and isinstance(item, dict) and item.get("type") == "CommandExecution"
        turn = payload.get("turn_id")
        turn = turn if isinstance(turn, str) else (self.meter.current_turn if len(self.meter.open_turns) <= 1 else None)
        if (kind == "event_msg" and subtype == "item_completed" and isinstance(item, dict)
                and item.get("type") == "AgentMessage"):
            identity = item.get("id")
            timing = (payload.get("started_at_ms"), payload.get("completed_at_ms"), payload.get("content_token_count"))
            if isinstance(identity, str) and identity:
                key = (turn, identity)
            elif all(type(value) is int for value in timing):
                key = (turn, *timing)
            else:
                key = ("line", line)
            sample = self.meter.reply_speeds.samples.get(key)
            if sample:
                self.reply_markers[key] = [sample["line"], sample["completed_at"], "reply",
                                           sample["content_tokens"], sample["duration_ms"]]
            else:
                self.reply_markers.setdefault(key, [line, self.meter.ts, "reply", None, None])
        if command_item and subtype == "item_started" and isinstance(item.get("id"), str):
            self.commands.starts[turn, item["id"]] = (line, item.get("command"), item.get("cwd"))
            return
        command = command_item and subtype == "item_completed"
        measured = (usage(payload["info"].get("total_token_usage"))
                    if kind == "event_msg" and subtype == "token_count" and isinstance(payload.get("info"), dict)
                    else None)
        if kind not in ("turn_context", "compacted") and not (counted_tool or command) and measured is None:
            return
        if command and isinstance(item.get("id"), str):
            key = (turn, item["id"])
            if key in self.command_ids:
                return
            self.command_ids.add(key)
        dt = timestamp(event.get("timestamp"))
        day = None
        if dt:
            local = self.meter.clock.local(dt)
            day = self.daily[local.date().isoformat()]
            day["last_activity"] = max(day["last_activity"] or local, local)
        if command:
            _, first = command_info(item.get("command"))
            status, code = tool_outcome(item)
            evidence = self.commands.completed(payload, item, turn, line, self.meter.ts, status, code)
            label = next((t["label"] for t in evidence.get("tests", {}).values()), "命令执行")
            outcome = status
            if status == "completed" and code is None and item.get("status") not in ("success", "succeeded"):
                outcome = None
            self.phase_markers.append([line, self.meter.ts, "command", label, outcome, code,
                                       evidence.get("identified", 0), evidence.get("retry_of"), evidence.get("uncertain_of")])
            add_task_metrics(self.task, evidence)
            if day is not None:
                add_task_metrics(day["task"], evidence)
            for name in command_programs(item, first):
                add_program(self.programs, name, 1, int(status == "failed"), line)
                if day is not None:
                    add_program(day["programs"], name, 1, int(status == "failed"), line)
            for part in (item.get("parsed_cmd") if isinstance(item.get("parsed_cmd"), list) else ()):
                if isinstance(part, dict) and isinstance(part.get("path"), str):
                    norm = part["path"].replace("\\", "/")
                    if norm.lower().endswith("/skill.md") or norm.lower() == "skill.md":
                        segs = [s for s in norm.split("/") if s]
                        sname = segs[-2] if len(segs) >= 2 else "skill"
                        self.skills_read[sname] += 1
        elif kind == "turn_context":
            turn = payload.get("turn_id")
            if isinstance(turn, str):
                self.turns.add(turn)
                if isinstance(payload.get("cwd"), str):
                    self.commands.turn_dirs[turn] = payload["cwd"]
                if day is not None:
                    day["turns"].add(turn)
            if isinstance(payload.get("model"), str):
                self.model = payload["model"]
                if day is not None:
                    day["model"] = self.model
        elif kind == "compacted":
            self.compactions += 1
            self.latest_compaction = self.meter.events[-1]
            if day is not None:
                day["compactions"] += 1
                day["latest_compaction"] = self.latest_compaction
        elif counted_tool:
            name = str(payload.get("name") or "未知工具")[:160]
            self.tools[name] += 1
            if day is not None:
                day["tools"][name] += 1
            args_raw = payload.get("arguments")
            args_str = args_raw if isinstance(args_raw, str) else json.dumps(args_raw, ensure_ascii=False) if isinstance(args_raw, dict) else ""
            if "skill.md" in args_str.lower():
                for match in re.finditer(r'([\w.-]+)[/\\]+SKILL\.md\b', args_str, re.I):
                    self.skills_read[match.group(1)] += 1
        else:
            self.totals = measured
            if self.baseline is None:
                self.baseline = measured
            if day is not None:
                if self.previous is None or (measured["total_tokens"] is not None and self.previous["total_tokens"] is not None
                                        and measured["total_tokens"] < self.previous["total_tokens"]):
                    day["partial"] = True
                    day["complete_split"] = False
                else:
                    delta = {}
                    for key in TOKEN_KEYS:
                        value, prior = measured[key], self.previous[key]
                        if value is None or prior is None or value < prior:
                            day["partial"] = True
                            continue
                        delta[key] = value - prior
                    day["tokens"].update(delta)
                    pair = cache_pair(delta)
                    if pair is not None:
                        day["tokens"]["matched_cached_input_tokens"] += pair[1]
                        day["tokens"]["uncached_input_tokens"] += pair[0] - pair[1]
                    if not reconciles(delta):
                        day["complete_split"] = False
                # The first inherited reading and counter rollbacks establish a
                # new baseline. Their cumulative totals have no known date split.
            self.previous = measured

    def project(self):
        # Pair on a detached view: a later response_id may replace a token_count-only request.
        meter = copy.copy(self.meter)
        meter.requests = [dict(row) for row in self.meter.requests]
        meter.events = [dict(row) for row in self.meter.events]
        meter.counts = self.meter.counts.copy()
        daily = defaultdict(day_metrics, {key: dict(day, model_usage={}, task=dict(day["task"], tests=dict(day["task"]["tests"])))
                                          for key, day in self.daily.items()})
        task = dict(self.task, tests=dict(self.task["tests"]))
        for turn in meter.turns.values():
            duration = turn.get("duration_ms")
            if not turn["end"]:
                continue
            ended = timestamp(turn["end"])
            day = daily[ended.date().isoformat()]
            day["last_activity"] = max(day["last_activity"] or ended, ended)
            for metrics in (task, day["task"]):
                metrics["ended_turns"] += 1
                if duration is not None:
                    metrics["duration_ms"] += duration
                    metrics["timed_turns"] += 1
        totals, baseline = self.totals, self.baseline
        meter.resolve_requests()
        points = [*self.phase_markers, *self.reply_markers.values()]
        peak = None
        models = {}
        input_readings = known_windows = 0
        for request in meter.requests:
            if request["compaction"]:
                continue
            metered_at = request.get("metered_at", request["timestamp"])
            local = timestamp(metered_at)
            day = daily[local.date().isoformat()] if local else None
            has_input = request["input_tokens"] is not None
            input_readings += int(has_input)
            if day is not None:
                day["input_readings"] += int(has_input)
                day["last_activity"] = max(day["last_activity"] or local, local)
            anchor = None
            if has_input and request["window"]:
                known_windows += 1
                anchor = {k: request[k] for k in ("model", "turn_id", "response_id", "input_tokens", "window", "step")}
                anchor["line"] = request.get("token_count_line", request["line"])
                anchor["timestamp"] = metered_at
                peak = higher_occupancy(peak, anchor)
                if day is not None:
                    day["known_windows"] += 1
                    day["peak_occupancy"] = higher_occupancy(day["peak_occupancy"], anchor)
            pair = cache_pair(request["usage"])
            points.append([request.get("token_count_line", request["line"]), metered_at, "request",
                           pair[0] - pair[1] if pair else None])
            output = request["usage"]["output_tokens"]
            reading = {"requests": 1, "uncached_input_tokens": pair[0] - pair[1] if pair else None,
                       "output_tokens": output, "uncached_readings": int(pair is not None),
                       "output_readings": int(output is not None), "known_windows": int(anchor is not None),
                       "peak_occupancy": anchor}
            merge_model(models, request["model"], reading)
            if day is not None:
                merge_model(day["model_usage"], request["model"], reading)
        for sample in meter.reply_speeds.samples.values():
            completed = timestamp(sample["completed_at"])
            day = daily[completed.date().isoformat()]
            day["last_activity"] = max(day["last_activity"] or completed, completed)
            reading = {"output_speed": sample}
            merge_model(models, sample["model"], reading)
            merge_model(day["model_usage"], sample["model"], reading)
        locate_events(meter.events, meter.requests)
        by_line = {event["line"]: event for event in meter.events if event["kind"] == "compaction"}

        def compaction_anchor(event):
            if event is None:
                return None
            event = by_line[event["line"]]
            info = {k: event[k] for k in ("line", "timestamp", "turn_id", "response_id", "group_size")}
            for side in ("before", "after"):
                step = event[side + "_step"]
                info[side] = {k: meter.requests[step - 1][k] for k in ("step", "model", "input_tokens", "window")} if step else None
            return info

        for day in daily.values():
            day["latest_compaction"] = compaction_anchor(day["latest_compaction"])
        if self.external and totals:
            # A fork can inherit its parent's cumulative counters. Only sum the
            # observed increases after the first measurement in the fork.
            totals = {key: (totals[key] - baseline[key] if totals[key] is not None and baseline[key] is not None
                            and totals[key] >= baseline[key] else None) for key in TOKEN_KEYS}
        return {"phase_points": sorted(points, key=lambda r: r[0]), "totals": totals, "daily": daily, "turns": len(self.turns), "tools": self.tools, "programs": self.programs, "compactions": self.compactions,
                "model": self.model, "model_usage": models, "task": task, "partial": self.inherited, "peak_occupancy": peak, "latest_compaction": compaction_anchor(self.latest_compaction),
                "schema_servers": dict(self.schema_servers), "skill_injections": self.skill_injections, "skills_read": dict(self.skills_read),
                "input_readings": input_readings, "known_windows": known_windows}

    def refresh(self, state):
        if self.tail.state != state:
            changed = self.tail.read(state, self.consume)
            if changed or self.result is None:
                self.result = self.project()
        return self.result


def scan_chat(segments, inherited, external):
    state = tuple((path, limit, fingerprint(path)) for path, limit in segments)
    return ChatMetrics(state[-1][0], inherited, external).refresh(state)


def measured_period(daily, start, end):
    dates = sorted(day for day in daily if start <= day <= end)
    if not dates:
        return None
    combined = day_metrics()
    for day in dates:
        row = daily[day]
        combined["tokens"].update(row["tokens"])
        add_task_metrics(combined["task"], row["task"])
        combined["turns"].update(row["turns"])
        combined["tools"].update(row["tools"])
        for name, program in row["programs"].items():
            add_program(combined["programs"], name, program["calls"], program["failed"], program["line"])
        combined["compactions"] += row["compactions"]
        combined["input_readings"] += row["input_readings"]
        combined["known_windows"] += row["known_windows"]
        for model, subtotal in row["model_usage"].items():
            merge_model(combined["model_usage"], model, subtotal)
        combined["peak_occupancy"] = higher_occupancy(combined["peak_occupancy"], row["peak_occupancy"])
        latest = row["latest_compaction"]
        if latest and (not combined["latest_compaction"] or latest["line"] > combined["latest_compaction"]["line"]):
            combined["latest_compaction"] = latest
        combined["model"] = row["model"] or combined["model"]
        combined["partial"] |= row["partial"]
        combined["complete_split"] &= row["complete_split"]
        combined["last_activity"] = row["last_activity"]
    combined["turns"] = len(combined["turns"])
    combined["totals"] = {key: combined["tokens"].get(key) for key in TOKEN_KEYS} if combined["tokens"] else None
    return combined


def scope_metrics(rows):
    totals = {}
    for key in TOKEN_KEYS:
        values = [row["totals"][key] for row in rows if row["totals"] and row["totals"][key] is not None]
        totals[key] = sum(values) if values else None
    calls, tool_sessions = Counter(), Counter()
    models = {}
    mcp_acc = defaultdict(lambda: {"sessions": 0, "active_sessions": 0, "unused_sessions": 0, "calls": 0, "schema_tokens_sum": 0, "schema_sessions": 0})
    skill_inj_sessions = 0
    skill_inj_total = 0
    skills_read_calls, skills_read_sessions = Counter(), Counter()
    for row in rows:
        calls.update(row["tool_counts"])
        tool_sessions.update(row["tool_counts"].keys())
        for subtotal in row["model_usage"]:
            merge_model(models, subtotal["model"], subtotal)
        srv_calls = Counter()
        for tname, cnt in row["tool_counts"].items():
            srv = tool_server_name(tname)
            if srv != "builtin":
                srv_calls[srv] += cnt
        schemas = row.get("schema_servers") or {}
        for srv in (set(schemas) | set(srv_calls)) - {"builtin"}:
            st = mcp_acc[srv]
            st["sessions"] += 1
            c = srv_calls.get(srv, 0)
            st["calls"] += c
            if c > 0:
                st["active_sessions"] += 1
            elif schemas.get(srv, {}).get("schema_tools", 0) > 0:
                st["unused_sessions"] += 1
            if srv in schemas:
                st["schema_tokens_sum"] += schemas[srv].get("schema_tokens_estimate", 0)
                st["schema_sessions"] += 1
        inj = row.get("skill_injections") or 0
        if inj:
            skill_inj_sessions += 1
            skill_inj_total += inj
        for sname, cnt in (row.get("skills_read") or {}).items():
            skills_read_calls[sname] += cnt
            skills_read_sessions[sname] += 1
    mcp_ranking = [
        {
            "server": srv,
            "sessions": st["sessions"],
            "active_sessions": st["active_sessions"],
            "unused_sessions": st["unused_sessions"],
            "calls": st["calls"],
            "avg_schema_tokens_estimate": round(st["schema_tokens_sum"] / st["schema_sessions"]) if st["schema_sessions"] else 0,
            "total_schema_tokens_estimate": st["schema_tokens_sum"],
        }
        for srv, st in mcp_acc.items()
    ]
    mcp_ranking.sort(key=lambda x: (-x["total_schema_tokens_estimate"], -x["calls"], x["server"]))
    skills_summary = {
        "injected_sessions": skill_inj_sessions,
        "total_injections": skill_inj_total,
        "skills_read": [{"name": name, "reads": cnt, "sessions": skills_read_sessions[name]}
                        for name, cnt in sorted(skills_read_calls.items(), key=lambda it: (-it[1], it[0]))],
    }
    ranking = [{"name": name, "calls": count, "sessions": tool_sessions[name]}
               for name, count in sorted(calls.items(), key=lambda item: (-item[1], item[0]))]
    pairs = [row["cache_usage"] for row in rows if row["cache_usage"] is not None]
    paired_input = sum(pair["input_tokens"] for pair in pairs)
    paired_cached = sum(pair["cached_input_tokens"] for pair in pairs)
    complete = [row["totals"] for row in rows if row["composition_complete"]]
    composition = {"sessions": len(complete),
                   "cached_input_tokens": sum(count["cached_input_tokens"] for count in complete),
                   "uncached_input_tokens": sum(count["input_tokens"] - count["cached_input_tokens"] for count in complete),
                   "output_tokens": sum(count["output_tokens"] for count in complete)} if complete else None
    return {"session_count": len(rows), "totals": totals, "metered": sum(row["totals"] is not None for row in rows),
            "partial": sum(row["partial"] for row in rows), "tool_calls": sum(calls.values()),
            "compactions": sum(row["compactions"] for row in rows), "cache_sessions": len(pairs),
            "cache_hit_rate": paired_cached / paired_input if paired_input else None,
            "uncached_input_tokens": paired_input - paired_cached if pairs else None, "composition": composition,
            "tools": [(r["name"], r["calls"]) for r in ranking[:12]], "tool_ranking": ranking,
            "mcp_ranking": mcp_ranking, "skills_summary": skills_summary,
            "model_usage": sorted(models.values(), key=lambda m: (-m["requests"], m["model"] or ""))}


def daily_series(days, dates):
    result = []
    for day in dates:
        counts = days.get(day, {})
        result.append({"day": day, "tokens": counts.get("total_tokens", 0), "metered": "total_tokens" in counts,
                       "cached_input_tokens": counts.get("cached_input_tokens"),
                       "uncached_input_tokens": counts.get("uncached_input_tokens"),
                       "output_tokens": counts.get("output_tokens")})
    return result


def comparison_weeks(end):
    if end.toordinal() < 14:
        return None
    def week(offset):
        last = end - timedelta(days=offset)
        return {"start": (last - timedelta(days=6)).isoformat(), "end": last.isoformat()}
    return {"current": week(0), "previous": week(7)}


def week_usage(daily, week):
    rows = [row for day, row in daily.items() if week["start"] <= day <= week["end"]]
    models = [m for row in rows for m in row["model_usage"].values()]
    requests = sum(m["requests"] for m in models)
    covered = sum(m["uncached_readings"] for m in models)
    return {"requests": requests, "uncached_readings": covered,
            "uncached_input_tokens": sum(m["uncached_input_tokens"] or 0 for m in models),
            "output_speed": speed_totals(m.get("output_speed") for m in models),
            "unmetered_activity": any(not any(m["requests"] for m in row["model_usage"].values())
                                      for row in rows)}


def compare_periods(weeks, chats):
    if weeks is None:
        return None
    result = {}
    for side, bounds in weeks.items():
        values = [chat[side] for chat in chats]
        covered = sum(v["uncached_readings"] for v in values)
        fresh = sum(v["uncached_input_tokens"] for v in values)
        result[side] = dict(bounds, requests=sum(v["requests"] for v in values), uncached_readings=covered,
                            average_uncached=fresh / covered if covered else None,
                            unmetered_sessions=sum(v["unmetered_activity"] for v in values),
                            output_speed=speed_totals(v["output_speed"] for v in values))
    changes = []
    for chat in chats:
        current, previous = chat["current"], chat["previous"]
        if any(not v["uncached_readings"] and (v["requests"] or v["unmetered_activity"] or chat["partial_history"])
               for v in (current, previous)):
            continue
        a, b = previous["uncached_input_tokens"], current["uncached_input_tokens"]
        if a != b:
            partial = chat["partial_history"] or any(v["requests"] != v["uncached_readings"] or v["unmetered_activity"]
                                                    for v in (current, previous))
            changes.append({k: chat[k] for k in ("source_id", "title", "cwd")} |
                           {"previous": a, "current": b, "delta": b - a, "partial": partial})
    changes.sort(key=lambda r: (-abs(r["delta"]), r["title"], r["source_id"]))
    result["changes"] = changes[:5]
    return result


def rollout_state(store, row):
    prefixes, incomplete, inherited = store.chain(row)
    parts = (*prefixes, (row["_path"], None))
    if any(path.is_symlink() for path, _ in parts):
        raise OSError("日志位置已变化")
    return tuple((path, limit, fingerprint(path)) for path, limit in parts), incomplete, inherited


class Insights:
    def __init__(self, store):
        self.store = store
        self.cache = {}

    def report(self, days=None, *, meter_days=None, meter_date=None, since=None, phase_source=None, include_phases=False):
        today = date.today()
        if sum(value is not None for value in (days, meter_days, meter_date)) > 1:
            raise ValueError("请选择一种会话统计范围。")
        if meter_days is not None and meter_days < 1:
            raise ValueError("计量天数必须是正整数。")
        end = date.fromisoformat(meter_date) if meter_date else today
        if meter_date is not None and (meter_date != end.isoformat() or end > today):
            raise ValueError("请选择今天或更早的计量日期。")
        start = date.fromordinal(max(1, end.toordinal() - (meter_days or 1) + 1))
        period = ({"start": start.isoformat(), "end": end.isoformat(), "days": meter_days, "day": meter_date}
                  if meter_days or meter_date else None)
        earliest = date.fromordinal(max(1, today.toordinal() - days + 1)) if days else None
        digest = hashlib.blake2s(digest_size=16)
        digest.update(repr((__version__, today, days, meter_days, meter_date)).encode("ascii"))
        sources = []
        failures = 0
        active_keys = set()
        for row in self.store.chats():
            modified = datetime.fromtimestamp(row["modified"] / 1e9, tz=timezone.utc).astimezone()
            if earliest and modified.date() < earliest:
                continue
            key = row["source_id"]
            active_keys.add(key)
            try:
                path = row["_path"]
                state, incomplete, inherited = rollout_state(self.store, row)
                cache_key = state, incomplete, inherited
                cached = self.cache.get(key)
                external = inherited and not incomplete
                if (cached is None or cached.inherited != inherited or cached.external != external
                        or not cached.tail.can_resume(state)):
                    cached = self.cache[key] = ChatMetrics(path, inherited, external)
                metrics = cached.refresh(state)
            except OSError:
                self.cache.pop(key, None)
                failures += 1
                continue
            digest.update(repr((key, row["title"], row["cwd"], row["modified"], cache_key)).encode("utf-8", "backslashreplace"))
            sources.append((row, modified, metrics))
        self.cache = {key: value for key, value in self.cache.items() if key in active_keys}
        digest.update(str(failures).encode("ascii"))
        for aux_path in (get_config_path(), get_notes_path()):
            try:
                st = aux_path.stat()
                digest.update(f"{aux_path}:{st.st_size}:{st.st_mtime_ns}".encode("utf-8"))
            except OSError:
                pass
        revision = digest.hexdigest()
        def phase_points(metrics):
            rows = metrics["phase_points"]
            return [r for r in rows if r[1] and period["start"] <= r[1][:10] <= period["end"]] if period else rows

        if phase_source is not None:
            for row, _, metrics in sources:
                if row["source_id"] == phase_source:
                    return {"kind": "phase", "revision": revision, "source_id": phase_source, "points": phase_points(metrics)}
            raise ValueError("所选会话已移出当前范围。")
        if since == revision:
            return {"kind": "unchanged", "revision": revision}

        daily_dates = [(today - timedelta(days=offset)).isoformat() for offset in range(55, -1, -1)]
        sessions = []
        project_sessions = defaultdict(list)
        project_days = defaultdict(lambda: defaultdict(Counter))
        project_sources = {}
        weeks = comparison_weeks(end)
        project_comparisons = defaultdict(list)
        cfg = load_config()
        ignored_ws = cfg.get("ignore_workspaces") or ()
        notes_map = load_notes_store()["sessions"]
        total_ref_cost = 0.0
        total_cache_savings = 0.0
        cost_metered = 0
        for row, modified, metrics in sources:
            cwd = row["cwd"] if isinstance(row["cwd"], str) and row["cwd"] else None
            if ignored_ws and cwd and any(pat in cwd.lower() for pat in ignored_ws):
                continue
            project_sources.setdefault(cwd, row["source_id"])
            if weeks:
                comparison = {side: week_usage(metrics["daily"], bounds) for side, bounds in weeks.items()}
                project_comparisons[cwd].append(dict(comparison, source_id=row["source_id"], title=row["title"], cwd=cwd,
                                                     partial_history=metrics["partial"]))
            days_for_project = project_days[cwd]
            for day, recorded in metrics["daily"].items():
                if daily_dates[0] <= day <= daily_dates[-1] and recorded["tokens"]:
                    days_for_project[day].update(recorded["tokens"])
            view = measured_period(metrics["daily"], period["start"], period["end"]) if period else metrics
            if view is None:
                continue
            activity = view["last_activity"] if period else modified
            if period:
                matched_cached = view["tokens"].get("matched_cached_input_tokens")
                pair = ((matched_cached + view["tokens"]["uncached_input_tokens"], matched_cached)
                        if matched_cached is not None else None)
            else:
                pair = cache_pair(view["totals"])
            session = dict(
                {k: row[k] for k in ("source_id", "title", "modified")}, cwd=cwd,
                session_key=row.get("thread_id") or row.get("session_id") or row["source_id"],
                modified_at=modified.isoformat(timespec="seconds"), activity_at=activity.isoformat(timespec="seconds"),
                totals=view["totals"], tool_counts=dict(view["tools"]), programs={k: dict(v) for k, v in view["programs"].items()},
                cache_usage={"input_tokens": pair[0], "cached_input_tokens": pair[1]} if pair is not None else None,
                composition_complete=view.get("complete_split", True) and reconciles(view["totals"]),
                turns=view["turns"], compactions=view["compactions"], tool_calls=sum(view["tools"].values()),
                peak_occupancy=view["peak_occupancy"], latest_compaction=view["latest_compaction"],
                input_readings=view["input_readings"], known_windows=view["known_windows"],
                model_usage=list(view["model_usage"].values()),
                task=view["task"],
                schema_servers=metrics.get("schema_servers") or {},
                skill_injections=metrics.get("skill_injections") or 0,
                skills_read=metrics.get("skills_read") or {},
                model=view["model"] or metrics["model"], partial=view["partial"],
            )
            econ = session_ref_cost(session, cfg)
            session["ref_cost_usd"] = econ["cost_usd"]
            session["cache_savings_usd"] = econ["cache_savings_usd"]
            if econ["cost_usd"] is not None:
                cost_metered += 1
                total_ref_cost += econ["cost_usd"]
                total_cache_savings += econ["cache_savings_usd"] or 0.0
            note_entry = notes_map.get(session["session_key"]) or notes_map.get(session["source_id"])
            if note_entry:
                session["note"] = note_entry
            if include_phases:
                session["phase_points"] = phase_points(metrics)
            sessions.append(session)
            project_sessions[cwd].append(session)
        burn = compute_burn_rate(sessions, cfg=cfg)
        budget_key = "today" if (days == 1 or meter_days == 1 or meter_date) else "d7" if (days == 7 or meter_days == 7) else "d30"
        budget_cap = cfg["budgets"][budget_key]
        economy = {
            "note": "≈ ref cost · 按本地配置参考单价估算，非官方账单",
            "currency": cfg["currency"],
            "cny_rate": cfg["cny_rate"],
            "cost_usd": round(total_ref_cost, 4),
            "cache_savings_usd": round(total_cache_savings, 4),
            "metered_sessions": cost_metered,
            "budget_key": budget_key,
            "budget_cap_usd": budget_cap,
            "budget_pct": round(100.0 * total_ref_cost / budget_cap, 1) if budget_cap > 0 else 0.0,
            "burn_rate": burn,
        }
        def enrich_models(model_rows):
            for m in model_rows:
                uncached = m.get("uncached_input_tokens") or 0
                inp = m.get("input_tokens") or 0
                cached = max(0, inp - uncached) if inp >= uncached else 0
                out_tok = m.get("output_tokens") or 0
                if inp or out_tok or uncached:
                    m["ref_cost_usd"] = round(estimate_cost_usd(uncached, cached, out_tok, m.get("model") or "", cfg["pricing"]), 4)
                    m["cache_savings_usd"] = round(estimate_cache_savings_usd(cached, m.get("model") or "", cfg["pricing"]), 4)
            return model_rows

        daily = defaultdict(Counter)
        projects = []
        for cwd, series in project_days.items():
            for day, counts in series.items():
                daily[day].update(counts)
            scoped = scope_metrics(project_sessions[cwd])
            enrich_models(scoped["model_usage"])
            proj_cost = round(sum(s.get("ref_cost_usd") or 0.0 for s in project_sessions[cwd]), 4)
            proj_save = round(sum(s.get("cache_savings_usd") or 0.0 for s in project_sessions[cwd]), 4)
            projects.append({"cwd": cwd, "project_source_id": project_sources[cwd], **scoped,
                             "ref_cost_usd": proj_cost, "cache_savings_usd": proj_save,
                             "comparison": compare_periods(weeks, project_comparisons[cwd]),
                             "daily": daily_series(series, sorted(series))})
        projects.sort(key=lambda p: (-(p["totals"]["total_tokens"] if p["totals"]["total_tokens"] is not None else -1),
                                     -p["session_count"], p["cwd"] or ""))
        top_scope = scope_metrics(sessions)
        enrich_models(top_scope["model_usage"])
        return {"kind": "insights", "revision": revision, "days": days, "period": period, "sessions": sessions, "projects": projects,
                "comparison": compare_periods(weeks, [chat for group in project_comparisons.values() for chat in group]),
                "economy": economy,
                **top_scope, "unreadable": failures, "daily": daily_series(daily, daily_dates)}
