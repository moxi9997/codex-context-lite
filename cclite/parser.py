"""Streaming JSONL analysis. Source records and estimates remain separate."""
import hashlib
import copy
import json
import math
import os
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict, deque
from datetime import datetime
from pathlib import Path, PurePosixPath, PureWindowsPath

from .activity import ActivityLog, activity_anchor
from .coldstart import compute_cold_start, compute_friction, compute_reasoning, extract_schema_servers
from .health import compute_health
from .trace import TraceIndex
from .residency import tool_residency
from .retries import longest_failure_streak
from .speed import ReplySpeeds, speed_totals

CATEGORIES = (
    ("system", "System Prompt", "#6366f1"),
    ("tools", "Tool Schemas", "#f59e0b"),
    ("user", "User Messages", "#22c55e"),
    ("inject", "Injected Context", "#a855f7"),
    ("skill", "Skill Injections", "#f97316"),
    ("assistant", "Assistant Messages", "#3b82f6"),
    ("tool", "Tool Results", "#14b8a6"),
)
KEYS = tuple(x[0] for x in CATEGORIES)
TOKEN_KEYS = ("input_tokens", "cached_input_tokens", "output_tokens",
              "reasoning_output_tokens", "total_tokens")
ROLLOUT_DECODER = json.JSONDecoder(parse_constant=lambda _: None)


def number(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value >= 0 else None


def timestamp(value):
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return dt if dt.tzinfo else None
    except (AttributeError, TypeError, ValueError):
        return None


def local_time(value):
    dt = timestamp(value)
    return dt.astimezone().isoformat(timespec="milliseconds") if dt else None


class LocalClock:
    """A burst of rollout events often shares a wall-clock second."""
    def __init__(self):
        self.second = None
        self.local_second = None

    def local(self, dt):
        second = dt.replace(microsecond=0)
        if second != self.second:
            self.local_second = second.astimezone()
            self.second = second
        return self.local_second.replace(microsecond=dt.microsecond)


def usage(value):
    if not isinstance(value, dict):
        return None
    result = {key: number(value.get(key)) for key in TOKEN_KEYS}
    if all(x is None for x in result.values()):
        return None
    if result["total_tokens"] is None and all(result[k] is not None for k in ("input_tokens", "output_tokens")):
        result["total_tokens"] = result["input_tokens"] + result["output_tokens"]
    return result


def signature(value):
    return tuple((value or {}).get(k) for k in TOKEN_KEYS)


def readable(value):
    """Extract readable text; never tokenize encrypted reasoning or image blobs."""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "\n".join(filter(None, (readable(x) for x in value)))
    if isinstance(value, dict):
        if isinstance(value.get("text"), str):
            return value["text"]
        for k in ("content", "summary", "output"):
            if k in value:
                return readable(value[k])
        return ""
    return ""


def estimate(text):
    # A deliberately simple, reproducible heuristic, NOT a model tokenizer.
    return math.ceil(len(text.encode("utf-8", errors="replace")) / 4)


def allocate(weights, total):
    if total is None or sum(weights) <= 0:
        return [0] * len(KEYS)
    denom = sum(weights)
    raw = [w * total / denom for w in weights]
    vals = [int(x) for x in raw]
    for i in sorted(range(len(vals)), key=lambda i: raw[i] - vals[i], reverse=True)[:int(total - sum(vals))]:
        vals[i] += 1
    return vals


def read_meta(path):
    """Read headers only when resolving an ID; never infer identity from suffix."""
    try:
        with Path(path).open(encoding="utf-8", errors="replace") as stream:
            for n, line in enumerate(stream):
                if n >= 100:
                    break
                try:
                    event = ROLLOUT_DECODER.decode(line.strip())
                except (ValueError, RecursionError):
                    continue
                if isinstance(event, dict) and event.get("type") == "session_meta":
                    p = event.get("payload")
                    return p if isinstance(p, dict) else {}
    except OSError:
        pass
    return {}


def locate_events(events, requests):
    """Locate each compression between ordinary input measurements in log order."""
    lines = [request["line"] for request in requests]
    readings = sorted((r for r in requests if not r["compaction"] and r["input_tokens"] is not None),
                      key=lambda r: r.get("context_line", r["line"]))
    measured_lines = [r.get("context_line", r["line"]) for r in readings]
    intervals = defaultdict(list)
    prior_history_available = True
    for event in events:
        pos = bisect_left(lines, event["line"])
        event["step"] = min(pos + 1, len(lines)) if lines else None
        if event["kind"] != "compaction":
            continue
        event["prior_history_available"] = prior_history_available
        prior_history_available = event["history_available"]
        pos = bisect_left(measured_lines, event["line"])
        before = readings[pos - 1] if pos else None
        after = readings[pos] if pos < len(readings) else None
        event.update(before_step=before["step"] if before else None,
                     after_step=after["step"] if after else None,
                     before_input=before["input_tokens"] if before else None,
                     after_input=after["input_tokens"] if after else None)
        event["step"] = event["after_step"] or event["before_step"] or event["step"]
        intervals[pos].append(event)
    for members in intervals.values():
        for index, event in enumerate(members):
            event.update(group_line=members[0]["line"], group_index=index + 1, group_size=len(members), delta=None)
        first = members[0]
        if first["before_input"] is not None and first["after_input"] is not None:
            first["delta"] = first["after_input"] - first["before_input"]


def compaction_trends(events, requests):
    """Follow ordinary requests in snapshot order, up to the first observed 80%."""
    ordinary = sorted((r for r in requests if not r["compaction"]), key=lambda r: r.get("context_line", r["line"]))
    lines = [r.get("context_line", r["line"]) for r in ordinary]
    cuts = [e for e in events if e["kind"] in ("compaction", "model")]
    for i, event in enumerate(cuts):
        if event["kind"] != "compaction":
            continue
        boundary = cuts[i + 1] if i + 1 < len(cuts) else None
        start = bisect_right(lines, event["line"])
        stop = bisect_left(lines, boundary["line"]) if boundary else len(ordinary)
        reason = boundary["kind"] if boundary else "end"
        steps = []
        for n in range(start, stop):
            row = ordinary[n]
            if row["input_tokens"] is None or not row["window"] or not row["model"]:
                reason = "missing"
                break
            if row["model"] != ordinary[start]["model"]:
                reason = "model"
                break
            if row["window"] != ordinary[start]["window"]:
                reason = "window"
                break
            steps.append(row["step"])
            if row["input_tokens"] * 100 >= row["window"] * 80:
                reason = "threshold"
                break
        event["trend"] = {"steps": steps, "stop": reason}


class Analyzer:
    def __init__(self, path):
        self.path = Path(path)
        self.meta = {}
        self.items = []
        self.active = set()
        self.digests = {}
        self.weights = [0] * len(KEYS)
        self.requests = []
        self.record_ids = {}
        self.record_candidates = defaultdict(list)
        self.token_samples = []
        self.seen_counts = {}
        self.events = []
        self.turns = {}
        self.turn_models = {}
        self.started_windows = {}
        self.tools = {}
        self.pending_calls = defaultdict(deque)
        self.call_origins = defaultdict(dict)
        self.output_origins = {}
        self.open_turns = set()
        self.compaction_ids = set()
        self.current_turn = None
        self.model = None
        self.window = None
        self.counts = Counter()
        self.first = None
        self.last = None
        self.first_dt = None
        self.last_dt = None
        self.total = None
        self.thread_total = None
        self.latest_sample = None
        self.declared_model = None
        self.model_line = 0
        self.peak = None
        self.base = ""
        self.base_line = 0
        self.line = 0
        self.ts = None
        self.warnings = []
        self.activity = ActivityLog()
        self.trace = TraceIndex()
        self.schema_servers = {}
        self.clock = LocalClock()
        self.reply_speeds = ReplySpeeds()

    def turn(self, turn_id, ts=None):
        if not turn_id:
            return None
        if turn_id not in self.turns:
            self.turns[turn_id] = {"turn_id": turn_id, "models": [], "start": ts,
                                   "end": None, "last_seen": ts, "peak_input": None,
                                   "tool_calls": 0, "requests": 0, "aborted": False,
                                   "context_records": 0, "ttft_ms": None, "duration_ms": None,
                                   "user_preview": ""}
        t = self.turns[turn_id]
        if ts:
            if not t["start"] or timestamp(ts) < timestamp(t["start"]):
                t["start"] = ts
            if not t["last_seen"] or timestamp(ts) > timestamp(t["last_seen"]):
                t["last_seen"] = ts
        return t

    def event(self, kind, description, **extra):
        row = {"kind": kind, "description": description, "line": self.line,
               "timestamp": self.ts, "turn_id": self.current_turn}
        row.update(extra)
        self.events.append(row)
        if kind in ("model", "skill"):
            label = "模型切换" if kind == "model" else "技能注入"
            self.activity.add("system", label, self.line, self.ts, self.current_turn, text=description)
        return row

    def retire(self, index):
        item = self.items[index]
        item["end_line"] = self.line
        self.weights[KEYS.index(item["category"])] -= item["estimate_tokens"]
        self.active.discard(index)
        self.digests.pop(item["digest"], None)

    def add_item(self, category, label, text, source="response_item", slot=None, dedupe=False, *, summary=False):
        if not text:
            return
        digest = hashlib.sha256((category + text).encode("utf-8", errors="replace")).hexdigest()
        if dedupe and digest in self.digests:
            return
        index = len(self.items)
        item = {"index": index, "category": category, "label": label, "preview": text[:320],
                "chars": len(text), "estimate_tokens": estimate(text), "line": self.line,
                "end_line": None, "source": source, "slot": slot, "digest": digest,
                "turn_id": self.current_turn}
        if summary:
            item["compaction_summary"] = True
        self.items.append(item)
        self.active.add(index)
        self.digests[digest] = index
        self.weights[KEYS.index(category)] += item["estimate_tokens"]
        return item

    @staticmethod
    def call_for_turn(origins, turn):
        if turn is not None and turn in origins:
            return origins[turn]
        if len(origins) == 1 and (turn is None or None in origins):
            return next(iter(origins.values()))
        return None

    def content(self, p, source="response_item", slot=None, injection_event=True, history_calls=None, pending=None, explicit_turn=None):
        typ = p.get("type")
        if typ == "additional_tools":
            # additional_tools is a schema snapshot, not a tool invocation.
            for i in list(self.active):
                if self.items[i]["category"] == "tools":
                    self.retire(i)
            schemas = p.get("tools", [])
            self.schema_servers = extract_schema_servers(schemas)
            self.add_item("tools", "additional_tools", json.dumps(schemas, ensure_ascii=False), source, slot)
        elif typ == "message":
            role = p.get("role")
            text = readable(p.get("content"))
            if text == self.base and text:
                self.add_item("system", "base instructions", text, source, slot, True)
                return
            category = {"user": "user", "assistant": "assistant", "system": "system", "developer": "inject"}.get(role, "inject")
            if role == "user" and text.lstrip().startswith(("<environment_context>", "# AGENTS.md", "<INSTRUCTIONS>")):
                category = "inject"
            if role == "developer" and "<skills_instructions>" in text:
                # Only explicit developer skill blocks count as injection events.
                before, tail = text.split("<skills_instructions>", 1)
                block, sep, after = tail.partition("</skills_instructions>")
                self.add_item("inject", "developer context", before + after, source, slot, True)
                self.add_item("skill", "skills_instructions", block, source, slot, True)
                if injection_event:
                    self.event("skill", "显式 skills_instructions 注入（不等同于技能执行次数）")
                return
            self.add_item(category, role or "message", text, source, slot, role in ("system", "developer"))
            t = self.turns.get(self.current_turn)
            if t and category == "user" and source == "response_item" and not t["user_preview"]:
                t["user_preview"] = text[:200]
        elif typ in ("function_call", "custom_tool_call"):
            value = p.get("arguments", p.get("input", ""))
            text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
            name = str(p.get("name") or typ)
            item = self.add_item("assistant", name, text, source, slot)
            call_id = p.get("call_id")
            if isinstance(call_id, str) and call_id:
                origin = (name, self.line, item["index"] if item else None)
                if history_calls is None:
                    self.call_origins[call_id][self.current_turn] = origin
                else:
                    saved = self.call_for_turn(self.call_origins.get(call_id, {}), explicit_turn)
                    history_calls.setdefault(call_id, {})[explicit_turn] = saved or origin
        elif typ in ("function_call_output", "custom_tool_call_output"):
            name = p.get("name")
            call_id = p.get("call_id")
            call_id = call_id if isinstance(call_id, str) and call_id else None
            origin = pending[0] if pending else self.call_for_turn(self.call_origins.get(call_id, {}), explicit_turn)
            if history_calls is not None:
                origin = self.call_for_turn(history_calls.get(call_id, {}), explicit_turn) or origin
            item = self.add_item("tool", str(name or (origin and origin[0]) or "tool output"), readable(p.get("output")), source, slot)
            if item and origin:
                item.update(call_line=origin[1], call_index=origin[2])
            if item and call_id:
                key = (call_id, origin[1] if origin else None, item["digest"])
                if source == "response_item":
                    self.output_origins[key] = item["index"] if key not in self.output_origins else None
                elif origin and self.output_origins.get(key) is not None:
                    item["original_output"] = self.output_origins[key]
        elif typ == "reasoning":
            self.add_item("assistant", "reasoning summary (可见摘要)", readable(p.get("summary")), source, slot)
        elif typ == "compaction":
            self.add_item("inject", "压缩摘要", readable(p.get("content")) or readable(p.get("summary")), source, slot, summary=True)
        elif typ == "configuration_update":
            self.add_item("inject", "configuration_update", json.dumps(p, ensure_ascii=False), source, slot, True)

    def tool(self, name):
        if name not in self.tools:
            self.tools[name] = {"name": name, "calls": 0, "outputs": 0, "timed_calls": 0,
                                "total_seconds": 0.0, "average_seconds": None,
                                "duration_source": "call/output 记录时间间隔（含等待，非纯执行时间）"}
        return self.tools[name]

    def request(self, u, source, response_id=None, turn_id=None):
        owner = turn_id or self.current_turn
        turn = self.turns.get(owner, {})
        model = self.turn_models.get(owner) if owner else self.model
        window = turn.get("window") if owner else self.window
        return {"line": self.line, "timestamp": self.ts, "turn_id": owner,
                "model": model, "window": window, "usage": u,
                "input_tokens": u.get("input_tokens"), "response_id": response_id,
                "source": source, "weights": list(self.weights), "compaction": False}

    def consume(self, event, *, metering_only=False):
        typ = event.get("type")
        p = event.get("payload")
        if not isinstance(p, dict):
            self.counts["malformed_events"] += 1
            return
        dt = timestamp(event.get("timestamp"))
        self.ts = self.clock.local(dt).isoformat(timespec="milliseconds") if dt else None
        if dt:
            if self.first_dt is None or dt < self.first_dt:
                self.first_dt, self.first = dt, self.ts
            if self.last_dt is None or dt > self.last_dt:
                self.last_dt, self.last = dt, self.ts
        sub = p.get("type")
        self.counts[str(typ)] += 1
        if sub:
            self.counts[str(typ) + "/" + str(sub)] += 1
        meta = p.get("internal_chat_message_metadata_passthrough") or {}
        explicit_turn = p.get("turn_id") or (meta.get("turn_id") if isinstance(meta, dict) else None)
        if not isinstance(explicit_turn, str):
            explicit_turn = None
        owner = explicit_turn or self.current_turn
        ambiguous_owner = not explicit_turn and bool(self.open_turns) and (
            len(self.open_turns) > 1 or owner not in self.open_turns)
        if ambiguous_owner:
            owner = None
        t = self.turn(owner, self.ts)
        speed = None
        if typ == "event_msg" and sub == "item_completed":
            item = p.get("item")
            if isinstance(item, dict) and item.get("type") == "AgentMessage":
                turn = None if ambiguous_owner else owner
                speed = self.reply_speeds.record(p, self.line, turn, self.turn_models.get(turn))
        if not metering_only:
            self.trace.record(self.line, typ, p, dt, owner)
            self.activity.consume(typ, p, self.line, self.ts, owner, speed)
        if typ == "session_meta":
            self.meta = {k: p.get(k) for k in ("id", "session_id", "cwd", "model_provider", "cli_version", "originator", "parent_thread_id", "source", "history_base")}
            self.base = readable(p.get("base_instructions"))
            self.base_line = self.line
            self.meta["base_instructions"] = {"chars": len(self.base), "preview": self.base[:320], "estimate_tokens": estimate(self.base)}
            self.add_item("system", "base instructions", self.base, "session_meta", dedupe=True)
        elif typ == "turn_context":
            self.current_turn = owner
            model = p.get("model") if isinstance(p.get("model"), str) else None
            effort = p.get("effort") or p.get("reasoning_effort")
            if not effort and isinstance(p.get("collaboration_mode"), dict):
                effort = p["collaboration_mode"].get("reasoning_effort") or (p["collaboration_mode"].get("settings") or {}).get("reasoning_effort")
            if t:
                t["context_records"] += 1
                if isinstance(effort, str) and effort:
                    t["effort"] = effort
                if model:
                    if self.turn_models.get(owner) not in (None, model):
                        t["window"] = self.started_windows.get(owner)
                    self.started_windows.pop(owner, None)
                    self.turn_models[owner] = model
                    if model not in t["models"]:
                        t["models"].append(model)
                self.window = t.get("window")
            elif model and self.model != model:
                self.window = None
            if model and self.model and model != self.model:
                self.event("model", self.model + " → " + model)
            self.model = model or self.model
            if model:
                self.declared_model, self.model_line = model, self.line
        elif typ == "response_item":
            previous = self.current_turn
            self.current_turn = owner
            pending = queue = None
            call_id = p.get("call_id")
            if sub in ("function_call_output", "custom_tool_call_output") and isinstance(call_id, str):
                queue = self.pending_calls.get(call_id)
                if queue:
                    if explicit_turn is not None:
                        pending = next((v for v in queue if v[2] == explicit_turn), None)
                    if pending is None and len(queue) == 1 and (explicit_turn is None or queue[0][2] is None):
                        pending = queue[0]
            self.content(p, pending=pending, explicit_turn=explicit_turn)
            self.current_turn = previous
            if sub in ("function_call", "custom_tool_call"):
                name = str(p.get("name") or "(unknown)")
                self.tool(name)["calls"] += 1
                if t:
                    t["tool_calls"] += 1
                if isinstance(call_id, str) and call_id:
                    self.pending_calls[call_id].append((self.call_origins[call_id][owner], self.ts, owner))
            elif sub in ("function_call_output", "custom_tool_call_output"):
                if pending:
                    queue.remove(pending)
                    origin, started, _ = pending
                    row = self.tool(origin[0])
                    a, b = timestamp(started), timestamp(self.ts)
                    if a and b and b >= a:
                        row["total_seconds"] += (b - a).total_seconds()
                        row["timed_calls"] += 1
                else:
                    row = self.tool(str(p.get("name") or "(unmatched output)"))
                    self.counts["unmatched_tool_outputs"] += 1
                row["outputs"] += 1
        elif typ == "token_usage_record":
            u = usage(p.get("usage"))
            if not u:
                return
            response_id = p.get("response_id") if isinstance(p.get("response_id"), str) else None
            if response_id and response_id in self.record_ids:
                self.counts["duplicate_usage_records"] += 1
                return
            row = self.request(u, "token_usage_record", response_id, owner)
            row["turn_id"] = owner
            if isinstance(p.get("model"), str) and p["model"].strip():
                if ambiguous_owner or p["model"] != row["model"]:
                    row["window"] = None
                row.update(model=p["model"], model_source="usage")
            elif ambiguous_owner:
                row.update(model=None, window=None)
            index = len(self.requests)
            if response_id:
                self.record_ids[response_id] = index
            else:
                self.counts["records_without_response_id"] += 1
            self.requests.append(row)
            self.record_candidates[signature(u)].append(index)
            candidate = usage(p.get("thread_token_usage"))
            if candidate:
                self.thread_total = candidate
        elif typ == "compacted":
            response_id = p.get("compaction_response_id")
            latest = p.get("latest_token_usage_record") or {}
            response_id = response_id or (latest.get("response_id") if isinstance(latest, dict) else None)
            if isinstance(response_id, str):
                self.compaction_ids.add(response_id)
            else:
                response_id = None
            history = p.get("replacement_history")
            event = self.event("compaction", "上下文压缩", response_id=response_id, turn_id=owner,
                               history_available=isinstance(history, list), encrypted_summaries=0)
            if metering_only:
                return
            if isinstance(history, list):
                for i in list(self.active):
                    if self.items[i]["category"] != "system":
                        self.retire(i)
                previous_turn = self.current_turn
                history_calls = {}
                for slot, item in enumerate(history):
                    if isinstance(item, dict):
                        metadata = item.get("internal_chat_message_metadata_passthrough")
                        item_turn = item.get("turn_id") or (metadata.get("turn_id") if isinstance(metadata, dict) else None)
                        self.current_turn = item_turn if isinstance(item_turn, str) else None
                        if (item.get("type") == "compaction" and item.get("encrypted_content")
                                and not readable(item.get("content")) and not readable(item.get("summary"))):
                            event["encrypted_summaries"] += 1
                        self.content(item, "compacted", slot, injection_event=False, history_calls=history_calls,
                                     explicit_turn=self.current_turn)
                self.current_turn = previous_turn
            else:
                self.counts["compactions_without_history"] += 1
        elif typ == "event_msg":
            if sub == "token_count":
                info = p.get("info")
                if not isinstance(info, dict):
                    self.counts["token_count_without_info"] += 1
                    return
                total = usage(info.get("total_token_usage"))
                if total:
                    self.total = total
                u = usage(info.get("last_token_usage"))
                window = number(info.get("model_context_window"))
                inp = u.get("input_tokens") if u else None
                sig = (signature(total), signature(u), window)
                if total and sig in self.seen_counts:
                    self.counts["duplicate_token_counts"] += 1
                    if inp is not None:
                        self.latest_sample = self.seen_counts[sig]
                    return
                if window and not ambiguous_owner:
                    if t:
                        t["window"] = window
                    self.started_windows.pop(owner, None)
                    if owner == self.current_turn or owner is None:
                        self.window = window
                if not u:
                    return
                row = self.request(u, "token_count", turn_id=owner)
                row["turn_id"] = owner
                if ambiguous_owner:
                    row["model"] = None
                row["window"] = window
                row["total"] = total
                if total:
                    self.seen_counts[sig] = row
                if inp is not None:
                    self.latest_sample = row
                    if self.peak is None or inp > self.peak["input_tokens"]:
                        self.peak = {k: row[k] for k in ("input_tokens", "window", "line", "timestamp", "model")}
                if inp == 0 and (u.get("total_tokens") or 0) > 0:
                    self.counts["reset_token_counts"] += 1
                    return
                self.token_samples.append(row)
            elif sub == "task_started":
                if owner:
                    self.open_turns.add(owner)
                self.current_turn = owner
                window = number(p.get("model_context_window"))
                self.window = window or (t.get("window") if t else None)
                if t:
                    t["window"] = self.window
                    if window:
                        self.started_windows[owner] = window
                    t["start"] = local_time(p.get("started_at")) or t["start"]
            elif sub in ("task_complete", "turn_aborted"):
                self.open_turns.discard(owner)
                if t:
                    t["end"] = local_time(p.get("completed_at")) or self.ts
                    t["duration_ms"] = number(p.get("duration_ms"))
                    t["ttft_ms"] = number(p.get("time_to_first_token_ms"))
                    t["aborted"] = t["aborted"] or sub == "turn_aborted"
                if sub == "turn_aborted":
                    self.event("abort", "turn_aborted: " + str(p.get("reason") or "未记录原因"), turn_id=owner)
            elif sub == "thread_settings_applied":
                settings = p.get("thread_settings") or {}
                if isinstance(settings, dict) and isinstance(settings.get("model"), str) and settings["model"]:
                    self.declared_model, self.model_line = settings["model"], self.line
                names = ("model", "reasoning_effort", "service_tier", "approval_policy")
                desc = ", ".join(k + "=" + str(settings[k]) for k in names if k in settings) if isinstance(settings, dict) else "设置更新"
                self.event("settings", desc or "thread settings 更新")

    def snapshot(self, *, parts=1):
        """Finalize a detached view, retaining streaming state for the next append."""
        view = copy.copy(self)
        for name in ("requests", "items", "events"):
            setattr(view, name, [dict(row) for row in getattr(self, name)])
        for name in ("turns", "tools"):
            setattr(view, name, copy.deepcopy(getattr(self, name)))
        view.counts = self.counts.copy()
        view.weights = list(self.weights)
        view.meta = copy.deepcopy(self.meta)
        view.warnings = list(self.warnings)
        return view.finish(activity_preview=False, parts=parts)

    def resolve_requests(self):
        """Pair the two metering streams once, on a finished scan or detached view."""
        matched = set()
        current_request = peak_request = None
        for sample in self.token_samples:
            candidates = self.record_candidates.get(signature(sample["usage"]), [])
            eligible = [i for i in candidates if i not in matched]
            same_turn = [i for i in eligible if sample["turn_id"] and self.requests[i]["turn_id"] == sample["turn_id"]]
            near = same_turn or [i for i in eligible if not (sample["turn_id"] and self.requests[i]["turn_id"])
                                 and abs(self.requests[i]["line"] - sample["line"]) < 100]
            if near:
                i = min(near, key=lambda i: abs(self.requests[i]["line"] - sample["line"]))
                matched.add(i)
                request = self.requests[i]
                if not request["turn_id"] and sample["turn_id"]:
                    request["turn_id"] = sample["turn_id"]
                request["window"] = sample["window"]
                request["token_count_line"] = sample["line"]
                if sample["timestamp"] and sample["timestamp"] != request["timestamp"]:
                    request["metered_at"] = sample["timestamp"]
                if sample["line"] < request["line"]:
                    # Some versions emit token_count before the response ID.
                    request["context_line"] = sample["line"]
                    request["weights"] = sample["weights"]
                    if sample["turn_id"] == request["turn_id"] and sample["model"] and request.get("model_source") != "usage":
                        request["model"] = sample["model"]
            else:
                request = dict(sample)
                self.requests.append(request)
                if self.record_ids:
                    self.counts["unpaired_token_counts"] += 1
            if sample is self.latest_sample:
                current_request = request
            if self.peak and sample["line"] == self.peak["line"]:
                peak_request = request
        self.requests.sort(key=lambda x: x["line"])
        for i, row in enumerate(self.requests):
            row["step"] = i + 1
            row["compaction"] = row["response_id"] in self.compaction_ids if row["response_id"] else False
        return current_request, peak_request

    def finish(self, *, activity_preview=True, parts=1):
        current_request, peak_request = self.resolve_requests()
        peak = dict(self.peak) if self.peak else None
        input_categories = [0] * len(KEYS)
        for row in self.requests:
            row["categories_estimate"] = allocate(row.pop("weights"), row["input_tokens"])
            if not row["compaction"]:
                input_categories = [a + b for a, b in zip(input_categories, row["categories_estimate"])]
            t = self.turn(row["turn_id"], row["timestamp"])
            if t:
                t["requests"] += 1
                inp = row["input_tokens"]
                if not row["compaction"] and inp is not None:
                    t["peak_input"] = max(t["peak_input"] or 0, inp)
        if self.total:
            totals, total_source = self.total, "token_count.info.total_token_usage"
        elif self.thread_total:
            totals, total_source = self.thread_total, "token_usage_record.thread_token_usage"
            self.warnings.append("缺少 token_count：累计量取最后的 thread_token_usage，可能含压缩请求，与 /status 口径不同。")
        elif self.requests:
            totals = {k: sum(r["usage"][k] or 0 for r in self.requests) if any(r["usage"][k] is not None for r in self.requests) else None for k in TOKEN_KEYS}
            total_source = "deduplicated_usage_sum_partial"
            self.warnings.append("缺少官方累计量：仅汇总可见去重 usage，可能不完整，不声称与 /status 一致。")
        else:
            totals, total_source = None, "unavailable"
            self.warnings.append("没有 token 计量；未知值显示为 —，不当作 0。")
        if self.latest_sample is None:
            current_request = next((r for r in reversed(self.requests) if not r["compaction"] and r["input_tokens"] is not None), None)
        measured = self.latest_sample or current_request
        current = measured["input_tokens"] if measured else None
        window = measured["window"] if measured else self.window
        current_source = "token_count.last_token_usage" if self.latest_sample else "token_usage_record.usage" if current_request else "unavailable"
        current_reading = None
        if measured:
            anchor = current_request if current_request and current_request["line"] <= measured["line"] else measured
            line = anchor["line"]
            model = (current_request or measured)["model"] or anchor["model"]
            current_reading = {"line": line, "timestamp": anchor["timestamp"], "model": model,
                               "step": current_request["step"] if current_request else None,
                               "pending_items": sum(self.items[i]["line"] > line for i in self.active),
                               "pending_model": self.declared_model if self.model_line > line and self.declared_model != model else None,
                               "pending_compaction": any(e["kind"] == "compaction" and e["line"] > line for e in self.events)}
        if peak is None:
            valid = [r for r in self.requests if r["input_tokens"] is not None and not r["compaction"]]
            if valid:
                peak_request = max(valid, key=lambda r: r["input_tokens"])
                peak = {k: peak_request[k] for k in ("input_tokens", "window", "line", "timestamp", "model")}
        if peak_request:
            peak["model"] = peak_request["model"] or peak["model"]
            peak["step"] = peak_request["step"]
        for tool in self.tools.values():
            if tool["timed_calls"]:
                tool["average_seconds"] = tool["total_seconds"] / tool["timed_calls"]
            else:
                tool["total_seconds"] = None
        locate_events(self.events, self.requests)
        compaction_trends(self.events, self.requests)
        first_occurrence = {}
        for item in self.items:
            key = (item["category"], item.pop("digest"))
            first = first_occurrence.setdefault(key, item["index"])
            if first != item["index"]:
                item["content_ref"] = first
        if self.counts["bad_lines"] or self.counts["malformed_events"]:
            self.warnings.append("已跳过坏行或结构异常事件，详见 diagnostics。")
        if self.counts["compactions_without_history"]:
            self.warnings.append("部分压缩缺少 replacement_history，分类状态无法完整重建。")
        base = self.meta.get("history_base")
        identity = self.meta.get("id") or self.meta.get("session_id")
        if isinstance(base, dict) and identity and base.get("thread_id") == identity:
            if parts == 1:
                self.warnings.append("此文件是同一聊天的续写段，单文件报告仅覆盖该段。")
        elif base or self.meta.get("parent_thread_id"):
            self.warnings.append("此文件含分支/子代理标记；报告只分析本文件，不合并父会话历史。")
        first, last = timestamp(self.first), timestamp(self.last)
        turn_speeds = defaultdict(list)
        for sample in self.reply_speeds.samples.values():
            turn_speeds[sample["turn_id"]].append(sample)
        for turn_id, samples in turn_speeds.items():
            if turn_id in self.turns:
                self.turns[turn_id]["output_speed"] = speed_totals(samples)
        input_total = totals.get("input_tokens") if totals else None
        cached = totals.get("cached_input_tokens") if totals else None
        intervals = self.activity.tool_intervals()
        timed_lines = {span["line"] for span in intervals}
        untimed = []
        for row in self.activity.visible():
            if row["kind"] == "tool" and row["line"] not in timed_lines:
                untimed.append([row["line"], row["turn_id"]])
            turn = self.turns.get(row["turn_id"])
            if turn and row["kind"] == "user" and not turn["user_preview"]:
                turn["user_preview"] = row["preview"][:200]
        act_summary = self.activity.summary(include_preview=activity_preview, intervals=intervals)
        summary = {"lines": self.line, "turn_context_records": self.counts["turn_context"],
                   "turns": len([t for t in self.turns.values() if t["context_records"]]),
                   "metered_turns": len([t for t in self.turns.values() if t["requests"]]),
                   "requests": len(self.requests), "response_ids": len(self.record_ids),
                   "compaction_requests": sum(r["compaction"] for r in self.requests),
                   "tool_calls": sum(t["calls"] for t in self.tools.values()),
                   "compactions": self.counts["compacted"], "totals": totals,
                   "totals_source": total_source, "cache_hit_rate": cached / input_total if input_total and cached is not None else None,
                   "current_input": current, "current_window": window, "current_source": current_source,
                   "output_speed": self.reply_speeds.summary(),
                   "current_reading": current_reading, "peak": peak, "start": self.first, "end": self.last,
                   "duration_seconds": (last - first).total_seconds() if first and last else None}
        residency = tool_residency(self.items, self.requests, self.events)
        streak = longest_failure_streak(self.activity.retry_groups())
        turns_list = list(self.turns.values())
        file_map = {}
        for row in self.activity.visible():
            files = row.get("files") or {}
            patches = row.get("patches") or {}
            for fpath, actions in files.items():
                if not fpath or not actions:
                    continue
                rec = file_map.get(fpath)
                if rec is None:
                    name = PureWindowsPath(fpath).name if ("\\" in fpath or PureWindowsPath(fpath).drive) else PurePosixPath(fpath).name
                    rec = file_map[fpath] = {"path": fpath, "name": name or fpath, "reads": 0, "edits": 0, "writes": 0, "deletes": 0, "total": 0, "events": []}
                rec["total"] += 1
                if "读取" in actions:
                    rec["reads"] += 1
                if "修改" in actions or "移入" in actions or "移出" in actions:
                    rec["edits"] += 1
                if "新增" in actions:
                    rec["writes"] += 1
                if "删除" in actions:
                    rec["deletes"] += 1
                ev = {"line": row["line"], "timestamp": row.get("timestamp"), "actions": list(actions),
                      "status": row.get("status"), "anchor": activity_anchor(row)}
                if fpath in patches:
                    ev["patch"] = patches[fpath]
                rec["events"].append(ev)
        file_activity = sorted(file_map.values(), key=lambda x: (-x["total"], -x["reads"], x["name"]))[:40]
        for rec in file_activity:
            rec["events"] = rec["events"][-12:]
        tools_sorted = sorted(self.tools.values(), key=lambda x: (-x["calls"], x["name"]))
        visible_rows = self.activity.visible()
        phase_list = list(self.trace.spans)
        cold_start_data = compute_cold_start(self.requests, CATEGORIES, self.schema_servers, tools_sorted, visible_rows)
        reasoning_data = compute_reasoning(summary, self.requests, turns_list, phase_list)
        friction_data = compute_friction(turns_list, visible_rows, intervals, activity_anchor)
        return {
            **({"turn_replay": self.activity.replay_index(self.requests, self.events)} if activity_preview else {}),
            "schema_version": 1, "path": str(self.path), "meta": self.meta,
            "activity": act_summary,
            "categories": [{"key": k, "name": n, "color": c} for k, n, c in CATEGORIES],
            "summary": summary,
            "estimates": {"method": "UTF-8 bytes / 4，向上取整；按可见内容权重校准至 request input；不是模型 tokenizer。",
                          "note": "估算值，非官方分类统计 · estimate；加密/未记录内容不可恢复，分类不代表收费类别。",
                          "current": current_request["categories_estimate"] if current_request else [0] * len(KEYS),
                          "live_weights": self.weights,
                          "request_input_sum": input_categories},
            "requests": self.requests, "items": self.items, "events": self.events,
            "tool_residency": residency,
            "file_activity": file_activity,
            "cold_start": cold_start_data,
            "reasoning": reasoning_data,
            "friction": friction_data,
            "health": compute_health(summary, self.requests, residency, streak, visible_rows,
                                     turns_list, self.events, activity_failures=act_summary["failures"],
                                     cold_start=cold_start_data, reasoning=reasoning_data, friction=friction_data),
            "tool_intervals": intervals, "phase_intervals": phase_list,
            "log_types": list(self.trace.types), "log_rows": list(self.trace.rows),
            "untimed_tool_lines": [row[0] for row in untimed], "untimed_tools": untimed,
            "failure_points": [{"line": r["line"], "result_line": r.get("failed_at_line", r.get("updated_line", r["line"])),
                                "name": r["label"], "anchor": activity_anchor(r)} for r in self.activity.failure_rows()],
            "failure_streak": streak,
            "turns": turns_list, "tools": tools_sorted,
            "diagnostics": dict(self.counts), "warnings": self.warnings,
        }


def analyze(path):
    analyzer = Analyzer(path)
    # A byte budget fixes the snapshot even when a writer finishes a partial line mid-read.
    with Path(path).open("rb") as stream:
        initial = os.fstat(stream.fileno())
        remaining = initial.st_size
        while remaining:
            raw = stream.readline(remaining)
            if not raw:
                break
            remaining -= len(raw)
            analyzer.line += 1
            stripped = raw.decode(encoding="utf-8", errors="replace").strip()
            if not stripped:
                analyzer.counts["blank_lines"] += 1
                continue
            try:
                event = ROLLOUT_DECODER.decode(stripped)
            except (ValueError, RecursionError):
                analyzer.counts["bad_lines"] += 1
                continue
            if not isinstance(event, dict):
                analyzer.counts["malformed_events"] += 1
                continue
            analyzer.consume(event)
    report = analyzer.finish()
    report["source_snapshot"] = {"bytes": initial.st_size - remaining, "mtime_ns": initial.st_mtime_ns}
    return report
