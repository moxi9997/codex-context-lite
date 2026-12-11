"""Project visible activity from one rollout without reading encrypted reasoning."""

import hashlib
import json
import re
import shlex
from collections import Counter, defaultdict, deque
from datetime import datetime, timezone
from pathlib import PurePosixPath, PureWindowsPath

from .retries import command_key, observed_ms, retry_groups, retry_page, retry_states

PREVIEW_LIMIT = 320
PAGE_SIZE = 40
OFFLINE_LIMIT = 200
FILTERS = ("all", "tool", "failure", "turn_failure", "model", "user", "system")
TOOL_ITEMS = {
    "CommandExecution": "命令执行",
    "McpToolCall": "MCP 工具",
    "DynamicToolCall": "工具调用",
    "FileChange": "文件修改",
    "CollabAgentToolCall": "协作工具",
    "ImageView": "查看图片",
}
PANEL_TOOLS = {"context_panel", "context_snapshot", "context_sessions", "context_item", "context_activity", "context_search",
               "context_insights", "context_insights_panel"}


def preview(value, limit=PREVIEW_LIMIT):
    """Read only explicitly visible fields and retain at most a short preview."""
    if isinstance(value, str):
        return value[:limit].strip()
    if isinstance(value, dict):
        for key in ("text", "content", "output"):
            if key in value:
                return preview(value[key], limit)
        return ""
    if isinstance(value, list):
        parts = []
        remaining = limit
        for part in value[:16]:
            text = preview(part, remaining)
            if not text:
                continue
            parts.append(text)
            remaining -= len(text) + 1
            if remaining <= 0:
                break
        return "\n".join(parts)
    return ""


def command_info(value):
    if isinstance(value, list) and value and isinstance(value[0], str):
        program = PureWindowsPath(value[0]).name
        shells = ("zsh", "sh", "bash", "cmd", "cmd.exe", "powershell", "powershell.exe", "pwsh", "pwsh.exe")
        if len(value) == 3 and program.lower() in shells and isinstance(value[1], str) and value[1].lower() in ("-lc", "-c", "/c", "-command"):
            return command_info(value[2])
        return preview(" ".join(part[:PREVIEW_LIMIT] for part in value[:12] if isinstance(part, str))), preview(program, 80)
    command = preview(value)
    lexer = shlex.shlex(command, posix=False, punctuation_chars=True)
    lexer.whitespace_split = True
    lexer.commenters = ""
    try:
        for part in lexer:
            if part == "&" or re.match(r"^[A-Za-z_][A-Za-z_0-9]*=", part):
                continue
            if part not in (";", "|", "||", "&&", "(", ")"):
                return command, preview(PureWindowsPath(part.strip("\"'")).name, 80)
            break
    except ValueError:
        pass
    return command, ""


def command_programs(item, first):
    """A compound shell command can have several explicitly parsed subcommands."""
    parsed = item.get("parsed_cmd")
    names = [command_info(part["cmd"])[1] for part in parsed
             if isinstance(part, dict) and isinstance(part.get("cmd"), str)] if isinstance(parsed, list) else []
    return list(dict.fromkeys(p for p in (names + [first]) if p))


def recorded_path(path, cwd):
    absolute = PureWindowsPath(path)
    if absolute.is_absolute():
        return str(absolute)
    if not cwd:
        return path
    flavor = PureWindowsPath if PureWindowsPath(cwd).drive or "\\" in cwd else PurePosixPath
    return str(flavor(cwd) / path)


def file_evidence(item, cwd):
    """Group by logged location; keep one short, literal diff preview per record."""
    actions, patches = {}, {}
    remaining = PREVIEW_LIMIT

    def add(path, action):
        if isinstance(path, str) and path:
            key = recorded_path(path, cwd)
            labels = actions.setdefault(key, [])
            if action not in labels:
                labels.append(action)
            return key

    changes = item.get("changes")
    if isinstance(changes, dict):
        changes = changes.items()
    elif isinstance(changes, list):
        changes = ((c.get("path"), c) for c in changes if isinstance(c, dict))
    else:
        changes = ()
    for path, change in changes:
        change = change if isinstance(change, dict) else {}
        action = {"add": "新增", "update": "修改", "delete": "删除"}.get(str(change.get("type")), "修改")
        key = add(path, "移出" if change.get("move_path") else action)
        add(change.get("move_path"), "移入")
        diff = change.get("unified_diff")
        if key and isinstance(diff, str) and diff and remaining:
            patches[key] = diff[:remaining]
            remaining -= len(patches[key])
    parsed = item.get("parsed_cmd")
    for part in parsed if isinstance(parsed, list) else ():
        if isinstance(part, dict):
            add(part.get("path"), {"read": "读取", "search": "搜索", "list_files": "列目录"}.get(str(part.get("type")), "引用"))
    args = item.get("arguments")
    if isinstance(args, dict):
        for field in ("path", "file_path", "filename", "file"):
            add(args.get(field), "引用")
    return actions, patches


def patch_changes(text):
    """Extract only explicit file headers from a legacy apply_patch input."""
    if not isinstance(text, str) or not text.startswith("*** Begin Patch"):
        return {}
    headers = re.finditer(r"^\*\*\* (Add File|Update File|Delete File|Move to): ([^\r\n]+)|^\*\*\* End Patch\r?$", text, re.M)
    changes = {}
    current = None
    body = 0
    remaining = PREVIEW_LIMIT
    for header in headers:
        if current is not None and remaining and header.start() > body:
            excerpt = text[body:min(body + remaining, header.start())].strip("\r\n")
            if excerpt:
                current["unified_diff"] = excerpt
                remaining -= len(excerpt)
        kind, path = header.groups()
        if kind is None:
            break
        if kind == "Move to":
            if current is not None:
                current["move_path"] = path
        else:
            current = changes.setdefault(path, {"type": {"Add File":"add", "Update File":"update", "Delete File":"delete"}[kind]})
        body = header.end()
    return changes


def file_paths(item):
    """Keep logged path fields, including rename destinations, without opening files."""
    paths = []
    changes = item.get("changes")
    if isinstance(changes, dict):
        paths.extend(changes)
        changes = changes.values()
    elif not isinstance(changes, list):
        changes = ()
    for change in changes:
        if isinstance(change, dict):
            paths.extend((change.get("path"), change.get("move_path")))
    parsed = item.get("parsed_cmd")
    if isinstance(parsed, list):
        paths.extend(part.get("path") for part in parsed if isinstance(part, dict))
    args = item.get("arguments")
    if isinstance(args, dict):
        paths.extend(args.get(key) for key in ("path", "file_path", "filename", "file"))
    return list(dict.fromkeys(p for p in paths if isinstance(p, str) and p))


def activity_anchor(row):
    fields = [row.get(k) for k in ("line", "turn_id", "item_id", "timestamp", "label", "command",
                                   "paths", "preview", "status", "exit_code", "duration_ms", "start_ms", "end_ms",
                                   "updated_line", "updated_at", "command_key", "error_key", "programs", "files", "patches")]
    if row.get("_retry_key"):
        fields.append(row["_retry_key"])
    return hashlib.blake2s(json.dumps(fields, ensure_ascii=True).encode("ascii"), digest_size=16).hexdigest()


def changed_files(changes):
    if isinstance(changes, dict):
        paths = changes.keys()
    elif isinstance(changes, list):
        paths = (change.get("path") for change in changes if isinstance(change, dict))
    else:
        return ""
    names = [PureWindowsPath(path).name[:80] for path in paths if isinstance(path, str) and path]
    return "、".join(names[:2]) + (f" 等 {len(names)} 个文件" if len(names) > 2 else "")


def failure_preview(item):
    stderr = preview(item.get("stderr"))
    if stderr:
        return stderr
    error = item.get("error")
    message = preview(error.get("message")) if isinstance(error, dict) else preview(error)
    if message:
        return message
    output = item.get("aggregated_output", item.get("output", item.get("content")))
    if isinstance(output, str):
        # Mixed stdout/stderr can have a lengthy successful preamble.
        for section in (output[:8192], output[-8192:] if len(output) > 8192 else ""):
            for line in section.splitlines():
                if re.search(r"\b(?:error|fatal|exception|traceback)\b|错误", line, re.I):
                    return preview(line)
    return preview(output)


def milliseconds(item, fields):
    for data in (item, fields):
        for key in ("duration_ms", "durationMs"):
            value = data.get(key)
            if type(value) in (float, int) and 0 <= value <= 1e12:
                return value
    duration = item.get("duration")
    if isinstance(duration, dict):
        secs, nanos = duration.get("secs"), duration.get("nanos", 0)
        if type(secs) is int and 0 <= secs <= 10**9 and type(nanos) is int and 0 <= nanos < 10**9:
            return secs * 1000 + nanos / 10**6
    start, end = fields.get("started_at_ms"), fields.get("completed_at_ms")
    if type(start) is int and type(end) is int and 0 < start <= end <= start + 10**12:
        return end - start
    return None


def completed_time(value, timestamp):
    # task_complete uses Unix seconds. Accept ISO timestamps and milliseconds as well.
    if type(value) in (int, float):
        try:
            dt = datetime.fromtimestamp(value / 1000 if value >= 10**11 else value, timezone.utc)
            return dt.astimezone().isoformat(timespec="milliseconds")
        except (ValueError, OSError, OverflowError):
            pass
    elif isinstance(value, str):
        try:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return dt.astimezone().isoformat(timespec="milliseconds") if dt.tzinfo else timestamp
        except ValueError:
            pass
    return timestamp


def tool_outcome(item):
    result = item.get("result", item.get("output"))
    result = result if isinstance(result, dict) else {}
    exit_code = item.get("exit_code", result.get("exit_code"))
    exit_code = exit_code if type(exit_code) is int else None
    status = item.get("status")
    if status in ("declined", "cancelled", "canceled", "aborted", "interrupted"):
        return "interrupted", exit_code
    if status in ("failed", "error", "errored") or (exit_code is not None and exit_code != 0) or any(
        data.get(key) is True for data in (item, result) for key in ("isError", "is_error")
    ):
        return "failed", exit_code
    if status in ("completed", "success", "succeeded") or exit_code == 0 or result.get("isError") is False:
        return "completed", exit_code
    return None, exit_code


def panel_tool(server, name):
    return isinstance(name, str) and (
        (str(server).replace("_", "-") == "context-lite" and name in PANEL_TOOLS)
        or name.startswith("mcp__context_lite__")
    )


class ActivityLog:
    def __init__(self, *, for_search=False):
        self.for_search = for_search
        self.rows = []
        self.completed_rows = {}
        self.structured = set()
        self.tool_rows = {}
        self.waiting = {}
        self.call_aliases = {}
        self.finished_calls = set()
        self.closed_turns = set()
        self.active_turns = set()
        self.last_turn = None
        self.last_end = None
        self.last_end_kind = None
        self.revision = 0
        self._visible = None
        self.session_cwd = None
        self.turn_cwds = {}
        self.turn_numbers = {}
        self._groups = {}
        self._failures = None
        self._retries = None

    def _changed(self):
        self.revision += 1
        self._visible = None
        self._groups.clear()
        self._failures = None
        self._retries = None

    def bind_call_ids(self, turn, call_id, item_id):
        if not all(isinstance(v, str) and v for v in (call_id, item_id)) or call_id == item_id:
            return
        alias = (turn, item_id)
        key = (turn, call_id)
        changed = self.call_aliases.get(alias) != key
        self.call_aliases[alias] = key
        prior = self.waiting.pop(alias, None)
        if alias in self.finished_calls:
            self.finished_calls.add(key)
        if key in self.finished_calls:
            prior = self.waiting.pop(key, None) or prior
        elif prior and (key not in self.waiting or prior["line"] < self.waiting[key]["line"]):
            self.waiting[key] = prior
        if prior or changed:
            self._changed()

    def begin_wait(self, call_id, turn, line, timestamp, label, command=""):
        if not isinstance(call_id, str) or not call_id or turn in self.closed_turns:
            return
        key = self.call_aliases.get((turn, call_id), (turn, call_id))
        if key in self.finished_calls:
            return
        if key not in self.waiting:
            self.waiting[key] = dict(line=line, timestamp=timestamp, label=label, command=command, turn_id=turn)
            self._changed()
        return self.waiting[key]

    def end_wait(self, call_id, turn, explicit_turn):
        if not isinstance(call_id, str) or not call_id:
            return None, None
        key = self.call_aliases.get((turn, call_id), (turn, call_id))
        if not explicit_turn:
            candidates = [other for other in self.waiting
                          if other == self.call_aliases.get((other[0], call_id), (other[0], call_id))]
            if len(candidates) > 1:
                return None, None
            if len(candidates) == 1:
                key = candidates[0]
        self.finished_calls.add(key)
        began = self.waiting.pop(key, None)
        if began is not None:
            self._changed()
        return key, began

    def add(self, kind, label, line, timestamp, turn, *, text="", command="", status=None,
            exit_code=None, duration_ms=None, fallback=False):
        row = {
            "line": line, "timestamp": timestamp, "kind": kind, "label": label,
            "preview": text, "command": command, "status": status, "exit_code": exit_code,
            "duration_ms": duration_ms, "turn_id": turn,
        }
        if status == "failed":
            row["failed_at_line"] = line
        self.rows.append((row, fallback))
        self._changed()
        return len(self.rows) - 1

    def consume(self, typ, payload, line, timestamp, turn, reply_speed=None):
        sub = payload.get("type")
        if typ == "session_meta" and isinstance(payload.get("cwd"), str):
            self.session_cwd = payload["cwd"]
        if typ == "turn_context" and turn:
            self.turn_numbers.setdefault(turn, len(self.turn_numbers) + 1)
            if isinstance(payload.get("cwd"), str):
                self.turn_cwds[turn] = payload["cwd"]
        meta = payload.get("internal_chat_message_metadata_passthrough")
        explicit = payload.get("turn_id") or (meta.get("turn_id") if isinstance(meta, dict) else None)
        if not explicit and self.active_turns and (len(self.active_turns) > 1 or turn not in self.active_turns):
            item = payload.get("item")
            if (typ == "response_item" and sub in ("function_call", "custom_tool_call", "function_call_output", "custom_tool_call_output")
                    or isinstance(item, dict) and isinstance(item.get("type"), str) and item["type"] in TOOL_ITEMS):
                turn = None
        if turn and (typ == "turn_context" or (typ == "event_msg" and sub in ("task_started", "task_complete", "turn_aborted"))):
            if self.last_turn != turn:
                self.last_turn = turn
                self._changed()
        if typ == "response_item":
            self._fallback(payload, sub, line, timestamp, turn)
        elif typ == "compacted":
            self.add("system", "上下文压缩", line, timestamp, turn)
        elif typ == "event_msg":
            if sub in ("item_started", "item_completed"):
                item = payload.get("item")
                began = None
                if isinstance(item, dict) and isinstance(item.get("type"), str) and item["type"] in TOOL_ITEMS:
                    if not panel_tool(item.get("server"), item.get("tool")):
                        call_id = item.get("call_id") or payload.get("call_id") or item.get("id")
                        self.bind_call_ids(turn, call_id, item.get("id"))
                        if sub == "item_started":
                            label = preview(item.get("tool"), 100) or TOOL_ITEMS[item["type"]]
                            command, _ = command_info(item.get("command"))
                            waiting = self.begin_wait(call_id, turn, line, completed_time(payload.get("started_at_ms"), timestamp), label, command)
                            if waiting is not None and item["type"] == "CommandExecution":
                                self._command_identity(waiting, item.get("command"), item.get("cwd"), waiting["line"])
                        else:
                            _, began = self.end_wait(call_id, turn, payload.get("turn_id"))
                if sub == "item_started":
                    return
                self._completed(payload, line, timestamp, turn, reply_speed, began)
            elif sub == "task_started":
                self.closed_turns.discard(turn)
                self.active_turns.add(turn)
                self.add("system", "轮次开始", line, timestamp, turn)
            elif sub in ("task_complete", "turn_aborted"):
                self.active_turns.discard(turn)
                self.closed_turns.add(turn)
                for key in list(self.waiting):
                    if key[0] == turn or (key[0] is None and not self.active_turns):
                        del self.waiting[key]
                end = completed_time(payload.get("completed_at"), timestamp)
                self.last_end = end
                self.last_end_kind = "aborted" if sub == "turn_aborted" else "completed"
                self.add("system", "轮次中止" if sub == "turn_aborted" else "轮次结束", line,
                         end, turn, text=preview(payload.get("reason")),
                         duration_ms=milliseconds({}, payload))

    def _completed(self, payload, line, timestamp, turn, reply_speed, began):
        item = payload.get("item")
        if not isinstance(item, dict):
            return
        item_type = item.get("type")
        if item_type == "UserMessage":
            kind, label = "user", "用户消息"
        elif item_type == "AgentMessage":
            kind, label = "model", "模型消息"
        elif isinstance(item_type, str) and item_type in TOOL_ITEMS:
            kind, label = "tool", TOOL_ITEMS[item_type]
        else:
            return
        if item_type == "McpToolCall" and panel_tool(item.get("server"), item.get("tool")):
            return
        item_id = item.get("id")
        key = None
        if isinstance(item_id, str) and item_id:
            key = (item_type, turn, item_id)
            if key in self.completed_rows:
                row = self.rows[self.completed_rows[key]][0]
                if reply_speed and "output_speed" not in row:
                    row["output_speed"] = reply_speed
                    self._changed()
                return
        elif reply_speed and reply_speed["line"] != line:
            return
        if turn:
            self.structured.add((turn, kind))

        text = preview(item.get("content"))
        command = ""
        status, exit_code = None, None
        if kind == "tool":
            status, exit_code = tool_outcome(item)
            if item_type == "CommandExecution":
                command, program = command_info(item.get("command"))
                if program:
                    label += " · " + program
                if status == "failed":
                    text = failure_preview(item) or text
            elif item_type == "FileChange":
                names = changed_files(item.get("changes"))
                if names:
                    label += " · " + names
                if status == "failed":
                    text = failure_preview(item) or text
            elif item_type in ("McpToolCall", "DynamicToolCall"):
                label = preview(item.get("tool"), 100) or label
                args = item.get("arguments")
                text = preview(args.get("title")) if isinstance(args, dict) else ""
                result = item.get("result")
                if status == "failed":
                    text = failure_preview(result) if isinstance(result, dict) else preview(result)
                    text = text or failure_preview(item)
            elif status == "failed":
                text = preview(item.get("stderr"))
        index = self.add(kind, label, line, timestamp, turn, text=text, command=command, status=status,
                         exit_code=exit_code, duration_ms=milliseconds(item, payload))
        row = self.rows[index][0]
        if kind == "tool":
            if turn in self.turn_numbers:
                row["turn_number"] = self.turn_numbers[turn]
            if item_type == "CommandExecution":
                row["programs"] = command_programs(item, program)
                row["command_record"] = True
                call = self.call_aliases.get((turn, item_id), (turn, item_id)) if isinstance(item_id, str) else None
                raw = self.tool_rows.get(call)
                raw_call = self.rows[raw][0] if raw is not None else {}
                started = began if began and began.get("_retry_key") else raw_call
                start_line = began["line"] if began else raw_call.get("_start_line")
                cwd = item.get("cwd")
                if item.get("command") is None and started.get("_retry_key") and (cwd is None or cwd == started["_command_dir"]):
                    row.update(_retry_key=started["_retry_key"], _command_dir=started["_command_dir"],
                               command=started["command"], _start_line=started["line"])
                else:
                    self._command_identity(row, item.get("command"), cwd if cwd is not None else started.get("_command_dir"), start_line)
                if item.get("status") in ("success", "succeeded"):
                    row["_reported_success"] = True
            self._file_details(row, item, item.get("cwd"))
            if status == "failed":
                raw_key = self.call_aliases.get((turn, item_id), (turn, item_id)) if isinstance(item_id, str) else None
                prior = self.tool_rows.get(raw_key)
                row["failed_at_line"] = self.rows[prior][0].get("failed_at_line", line) if prior is not None else line
            row["result_preview"] = preview(item.get("result") or item.get("aggregated_output") or
                                            item.get("aggregatedOutput") or item.get("stdout"), 160)
            if isinstance(item_id, str):
                row["item_id"] = item_id
            paths = file_paths(item)
            if paths:
                row["paths"] = paths
            start, end = payload.get("started_at_ms"), payload.get("completed_at_ms")
            if type(start) is int and type(end) is int and 0 <= start <= end < 253402300800000:
                row.update(start_ms=start, end_ms=end)
            self._search_fields(row, item.get("command"), item)
        if key is not None:
            self.completed_rows[key] = index
        if reply_speed:
            self.rows[index][0]["output_speed"] = reply_speed

    def _command_identity(self, row, command, cwd, start_line, options=None):
        turn = row["turn_id"]
        base = self.turn_cwds.get(turn) or (self.session_cwd if turn or not self.active_turns else None)
        if cwd is None:
            cwd = base
        elif isinstance(cwd, str) and cwd and not (PurePosixPath(cwd).is_absolute() or PureWindowsPath(cwd).is_absolute()):
            cwd = recorded_path(cwd, base) if base else None
        if not isinstance(cwd, str) or not (PurePosixPath(cwd).is_absolute() or PureWindowsPath(cwd).is_absolute()):
            return
        key = command_key(cwd, command, options)
        if key:
            row.update(_retry_key=key, _command_dir=cwd)
            # Older writers sometimes give a wrapper and its shell command unrelated
            # IDs. Only equate text and argv for a short list of literal words.
            words = command.split(" ", 12) if isinstance(command, str) else command
            if not options and len(words) <= 12 and sum(map(len, words)) + len(words) <= PREVIEW_LIMIT and all(
                    re.fullmatch(r"[\w./:@%+=-]+", word) for word in words):
                row["_mirror_command"] = " ".join(words)
            if start_line is not None:
                row["_start_line"] = start_line

    def _file_details(self, row, item, cwd):
        if not isinstance(cwd, str):
            cwd = self.turn_cwds.get(row["turn_id"], self.session_cwd)
        actions, patches = file_evidence(item, cwd)
        if actions:
            row["files"] = actions
        if patches:
            row["patches"] = patches

    def _fallback(self, payload, sub, line, timestamp, turn):
        if sub == "message":
            role = payload.get("role")
            if role not in ("user", "assistant"):
                return
            text = preview(payload.get("content"))
            if not text or text.startswith(("<environment_context>", "<user_environment_context>", "# AGENTS.md", "<INSTRUCTIONS>")):
                return
            kind = "user" if role == "user" else "model"
            self.add(kind, "用户消息" if kind == "user" else "模型消息", line, timestamp, turn,
                     text=text, fallback=True)
        elif sub in ("function_call", "custom_tool_call"):
            name = preview(payload.get("name"), 100) or "工具调用"
            if panel_tool(payload.get("namespace"), name):
                return
            call_id = payload.get("call_id")
            self.bind_call_ids(turn, call_id, payload.get("id"))
            if isinstance(call_id, str) and (turn, call_id) in self.tool_rows:
                return
            args = payload.get("arguments", payload.get("input"))
            shell_call = name in ("exec", "exec_command", "shell", "shell_command") and payload.get("namespace") in (None, "functions")
            if isinstance(args, str) and (len(args) <= 8192 or shell_call) and args.startswith("{"):
                try:
                    args = json.loads(args)
                except (ValueError, RecursionError):
                    pass
            patch = None
            if name == "apply_patch":
                patch = args.get("patch", args.get("input")) if isinstance(args, dict) else args
            args = args if isinstance(args, dict) else {}
            command, program = command_info(args.get("cmd", args.get("command")))
            label = name + " · " + program if program and program != name else name
            self.begin_wait(call_id, turn, line, timestamp, label, command)
            index = self.add("tool", label, line, timestamp, turn, fallback=True,
                             text=preview(args.get("title")), command=command)
            row = self.rows[index][0]
            if shell_call:
                options = {k: args[k] for k in ("shell", "login", "env", "environment", "tty") if k in args}
                self._command_identity(row, args.get("cmd", args.get("command")), args.get("workdir", args.get("cwd")),
                                       line, options or None)
            if turn in self.turn_numbers:
                row["turn_number"] = self.turn_numbers[turn]
            if program:
                row["programs"] = [program]
            detail = {"arguments": args}
            if patch:
                detail["changes"] = patch_changes(patch)
            self._file_details(row, detail, args.get("workdir") or args.get("cwd"))
            if isinstance(call_id, str):
                row["item_id"] = call_id
            paths = file_paths(detail)
            if paths:
                row["paths"] = paths
            self._search_fields(row, args.get("cmd", args.get("command")), {})
            if isinstance(call_id, str) and call_id:
                self.tool_rows[(turn, call_id)] = index
        elif sub in ("function_call_output", "custom_tool_call_output"):
            call_id = payload.get("call_id")
            metadata = payload.get("internal_chat_message_metadata_passthrough")
            key, _ = self.end_wait(call_id, turn, payload.get("turn_id") or (isinstance(metadata, dict) and metadata.get("turn_id")))
            index = self.tool_rows.get(key)
            status, exit_code = tool_outcome(payload)
            error = ""
            if status == "failed":
                output = payload.get("output")
                error = failure_preview(output) if isinstance(output, dict) else failure_preview(payload)
                error = error or preview(output)
            if index is not None:
                row = self.rows[index][0]
                if status == "failed" and row["status"] == status and row["exit_code"] == exit_code and row["preview"] == error:
                    return
                row["updated_line"] = line
                if row.get("_retry_key") and ("_retry_result_line" not in row or status and row["status"] != status):
                    row["_retry_result_line"] = line
                    row["_retry_result_time"] = timestamp
                row["result_preview"] = preview(payload.get("output"), 160)
                if timestamp:
                    row["updated_at"] = timestamp
                if status:
                    row["status"], row["exit_code"] = status, exit_code
                    row["_reported_success"] = payload.get("status") in ("success", "succeeded")
                if status == "failed":
                    row["preview"] = error
                    row.setdefault("failed_at_line", line)
                    self._search_fields(row, None, payload)
                row["duration_ms"] = milliseconds({}, payload)
                self._changed()
            elif status == "failed":
                name = preview(payload.get("name"), 100) or "工具结果"
                if not panel_tool(payload.get("namespace"), name):
                    index = self.add("tool", name, line, timestamp, turn, status=status,
                                     exit_code=exit_code, text=error, fallback=True)
                    self._search_fields(self.rows[index][0], None, payload)
                    if key is not None:
                        self.tool_rows[key] = index

    def _search_fields(self, row, command, item):
        def remember(field, value):
            if value:
                row[field + "_key"] = hashlib.blake2s(value.encode("utf-8", "surrogatepass"), digest_size=12).hexdigest()
                if self.for_search:
                    row["search_" + field] = value
        if isinstance(command, list):
            command = " ".join(part[:8192] for part in command[:32] if isinstance(part, str))
        if isinstance(command, str):
            remember("command", command[:8192])
        if row["status"] == "failed":
            result = item.get("result")
            result = result if isinstance(result, dict) else item
            message = result.get("stderr") or result.get("error") or result.get("aggregated_output") or result.get("output") or result.get("content")
            if isinstance(message, dict):
                message = message.get("message") or message.get("text") or message.get("output")
            if isinstance(message, str) and len(message) > 8192:
                remember("error", message[:4096] + "\n…\n" + message[-4096:])
            elif message:
                remember("error", preview(message, 8192))

    def visible(self):
        if self._visible is not None:
            return self._visible

        def identity(row):
            key = row["turn_id"], row.get("item_id")
            return self.call_aliases.get(key, key)

        def evidence(row):
            if row.get("_retry_key"):
                if "_mirror_command" in row:
                    return row["turn_id"], "command", row["_command_dir"], row["_mirror_command"]
                return row["turn_id"], "command_key", row["_retry_key"]
            if row["command"] and len(row["command"]) < PREVIEW_LIMIT:
                return row["turn_id"], "command", row.get("_command_dir"), row["command"]
            if row.get("files"):
                return row["turn_id"], "files", tuple(sorted(row["files"]))
            return None

        # An explicitly paired completion consumes only its own call. Some older
        # writers use unrelated IDs for shell wrappers; match each description at
        # most once, retaining other identifiable operations in that same turn.
        paired = set()
        unmatched = defaultdict(deque)
        for row, fallback in self.rows:
            if not fallback and row["kind"] == "tool":
                key = identity(row)
                if key in self.tool_rows:
                    paired.add(key)
                else:
                    signature = evidence(row)
                    if signature:
                        unmatched[(signature, row["status"])].append(row)
        visible = []
        first_failures = {}
        for row, fallback in self.rows:
            if fallback and (row["turn_id"], row["kind"]) in self.structured:
                signature = evidence(row) if row["kind"] == "tool" else None
                if not signature or identity(row) in paired:
                    continue
                statuses = (row["status"], None) if row["status"] else (None, "completed", "failed", "interrupted")
                candidates = []
                for status in statuses:
                    mirrors = unmatched.get((signature, status))
                    while mirrors and mirrors[0]["line"] < row["line"]:
                        mirrors.popleft()
                    if mirrors:
                        candidate = mirrors[0]
                        result_line = row.get("_retry_result_line", row.get("updated_line"))
                        if result_line is not None and candidate.get("_start_line", 0) > result_line:
                            continue
                        observed = observed_ms(row.get("_retry_result_time") or row.get("updated_at"))
                        if observed is not None and candidate.get("start_ms", 0) > observed:
                            continue
                        candidates.append(mirrors)
                if candidates:
                    mirror = min(candidates, key=lambda rows: rows[0]["line"]).popleft()
                    if row["status"] == mirror["status"] == "failed":
                        first_failures[mirror["line"]] = min(row.get("failed_at_line", row["line"]), mirror["line"])
                    continue
            visible.append(row)
        self._visible = [dict(row, failed_at_line=first_failures[row["line"]]) if row["line"] in first_failures else row
                         for row in visible] if first_failures else visible
        return self._visible

    def failure_turns(self):
        if self.active_turns:
            return sorted(turn for turn in self.active_turns if turn)
        return [self.last_turn] if self.last_turn else []

    def tool_intervals(self):
        result = []
        for row in self.visible():
            if row["kind"] != "tool":
                continue
            start, end = row.get("start_ms"), row.get("end_ms")
            elapsed = row["duration_ms"]
            source = "item"
            if start is None and row.get("updated_at") and row["timestamp"]:
                a, b = (datetime.fromisoformat(row[key].replace("Z", "+00:00")).timestamp() for key in ("timestamp", "updated_at"))
                if b >= a:
                    start, end, source = round(a * 1000), round(b * 1000), "call_output"
            if start is not None or elapsed is not None:
                result.append({"line": row["line"], "turn_id": row["turn_id"], "name": row["label"], "anchor": activity_anchor(row),
                               "start_ms": start, "end_ms": end, "source": source,
                               "duration_ms": elapsed if elapsed is not None else end - start})
        return result

    def failure_rows(self):
        if self._failures is None:
            self._failures = sorted((row for row in self.visible() if row["status"] == "failed"),
                                    key=lambda row: row.get("updated_line", row["line"]), reverse=True)
        return self._failures

    def failures_after(self, line):
        return [row for row in self.failure_rows() if row.get("failed_at_line", row["line"]) > line]

    def retry_groups(self):
        if self._retries is None:
            self._retries = retry_groups(self.visible(), activity_anchor)
            self._retry_states = retry_states(self._retries)
        return self._retries

    def retry_page(self, group, line, offset):
        return retry_page(self.retry_groups().get(group, ()), line, offset)

    def _entry(self, row, history=False, anchor=None):
        entry = {k: v for k, v in row.items() if not k.startswith("_") and k not in
                 ("command_key", "error_key", "item_id", "start_ms", "end_ms", "result_preview", "failed_at_line")}
        if row["status"] == "failed" and row.get("_retry_key"):
            self.retry_groups()
            entry.update(retry_group=row["_retry_key"], retry_cwd=row["_command_dir"],
                         retry_state=self._retry_states.get(row["line"]))
        if history:
            entry["anchor"] = anchor or activity_anchor(row)
            if row.get("result_preview"):
                entry["result_excerpt"] = row["result_preview"]
        return entry

    def groups(self, group, query="", offset=0):
        if group not in ("program", "file"):
            raise ValueError("请选择程序或文件。")
        field = "programs" if group == "program" else "files"
        if group not in self._groups:
            totals = {}
            for row in self.visible():
                for name in row.get(field, ()):
                    value = totals.setdefault(name, {"name": name, "count": 0, "failures": 0})
                    value["count"] += 1
                    value["failures"] += int(row["status"] == "failed")
            self._groups[group] = sorted(totals.values(), key=lambda v: (-v["count"], v["name"]))
        needle = query.strip().casefold()
        values = [v for v in self._groups[group] if needle in v["name"].casefold()]
        return {"kind": "groups", "entries": values[offset:offset + PAGE_SIZE], "count": len(values)}

    def summary(self, include_preview=False, intervals=None):
        visible = self.visible()
        latest = visible[-1] if visible else {}
        failures = self.failure_rows()
        turns = self.failure_turns()
        turn_failures = [row for row in failures if row["turn_id"] in turns]
        observed = max((row for row in visible if row.get("updated_at") or row["timestamp"]),
                       key=lambda row: row.get("updated_line", row["line"]), default={})
        for call in self.waiting.values():
            if call["timestamp"] and call["line"] > observed.get("updated_line", observed.get("line", 0)):
                observed = call
        result = {
            "revision": self.revision, "total": len(visible),
            "failures": len(failures), "failure_turns": turns,
            "turn_failures": len(turn_failures) if turns else None,
            "latest_line": latest.get("line"), "latest_at": latest.get("timestamp"),
            "running": bool(self.active_turns),
            "pending_tools": [{k: v for k, v in call.items() if not k.startswith("_")} for call in self.waiting.values()],
            "last_activity_at": observed.get("updated_at") or observed.get("timestamp"),
            "ended_at": None if self.active_turns else self.last_end,
            "end_kind": None if self.active_turns else self.last_end_kind,
        }
        if include_preview:
            result["retry_groups"] = self.retry_groups()
            by_turn = {}
            for span in intervals if intervals is not None else self.tool_intervals():
                by_turn.setdefault(span["turn_id"], []).append(span)
            timed_anchors = {s["line"]: s["anchor"] for spans in by_turn.values() for s in spans}
            anchors = {s["line"]: s["anchor"] for group in by_turn.values()
                       for s in sorted(group, key=lambda s: (-s["duration_ms"], s["line"]))[:5]}

            def entry(row):
                history = row["line"] in timed_anchors or row["status"] == "failed" or row.get("programs") or row.get("files") or row.get("_retry_key")
                return self._entry(row, history=bool(history), anchor=timed_anchors.get(row["line"]))

            result["entries"] = [entry(row) for row in reversed(visible[-OFFLINE_LIMIT:])]
            lines = {row["line"] for row in result["entries"]}
            result["older_failures"] = []
            for row in failures[:1] + turn_failures[:1]:
                if row["line"] not in lines:
                    result["older_failures"].append(entry(row))
                    lines.add(row["line"])
            result["older_slow_tools"] = [entry(row) for row in visible
                                          if row["kind"] == "tool" and row["line"] in anchors and row["line"] not in lines]
            lines.update(anchors)
            result["older_history"] = [entry(row) for row in reversed(visible) if row["line"] not in lines
                                       and (row["line"] in timed_anchors or row["status"] == "failed" or
                                            row.get("programs") or row.get("files") or row.get("_retry_key"))]
        return result

    def _replay_activity(self, selected):
        rows = [(r, fallback) for r, fallback in self.rows
                if r["turn_id"] and (selected is None or r["turn_id"] == selected)]
        # A turn can contain both structured completions and raw-only operations.
        # Consume mirrored messages once, preserving repeated identical prompts.
        messages = Counter((r["turn_id"], r["kind"], r["preview"]) for r, fallback in rows
                           if not fallback and r["kind"] in ("user", "model"))
        completed = {}
        raw_keys = set()
        for row, fallback in rows:
            if row["kind"] == "tool" and row.get("item_id"):
                identity = (row["turn_id"], row["item_id"])
                key = self.call_aliases.get(identity, identity)
                if fallback:
                    raw_keys.add(key)
                else:
                    completed[key] = row
        for row, fallback in rows:
            if fallback and row["kind"] in ("user", "model"):
                key = (row["turn_id"], row["kind"], row["preview"])
                if messages[key]:
                    messages[key] -= 1
                    continue
            if row["kind"] == "tool" and row.get("item_id"):
                identity = (row["turn_id"], row["item_id"])
                key = self.call_aliases.get(identity, identity)
                if not fallback and key in raw_keys:
                    continue
                if fallback and key in completed:
                    end = completed[key]
                    row = dict(row, updated_line=row.get("updated_line", end["line"]),
                               updated_at=row.get("updated_at") or end["timestamp"],
                               status=end["status"] or row["status"],
                               exit_code=end["exit_code"] if end["exit_code"] is not None else row["exit_code"],
                               result_preview=end["preview"] or row.get("result_preview") or end.get("result_preview"))
            yield row

    def replay_index(self, requests, events, selected=None):
        """Ordered visible evidence by turn. Never copy reasoning or replacement history."""
        index = {}
        seen = set()

        def add(turn, line, ts, kind, label, detail="", **extra):
            if not turn or (selected is not None and turn != selected):
                return
            row = {"line": line, "kind": kind, "label": label}
            if ts:
                row["timestamp"] = ts
            if detail:
                row["detail"] = detail[:240]
            row.update(extra)
            index.setdefault(turn, []).append(row)
            seen.add((turn, line))

        for row in self._replay_activity(selected):
            turn, line = row["turn_id"], row["line"]
            outcome = row.get("status")
            code = row.get("exit_code")
            status = {"failed": "失败", "completed": "完成", "success": "成功", "interrupted": "中止"}.get(outcome, "")
            if code is not None:
                status += " · 退出码 " + str(code)
            detail = row["command"] or row["preview"]
            label = row["label"]
            if row["kind"] == "tool" and row.get("updated_line"):
                add(turn, line, row["timestamp"], "tool", label, row["command"] or ("工具调用" if outcome == "failed" else detail))
                add(turn, row["updated_line"], row.get("updated_at"), "failure" if outcome == "failed" else "result",
                    "工具结果 · " + label + (" · " + status if status else ""), row.get("result_preview") or row["preview"])
            else:
                add(turn, line, row["timestamp"], "failure" if outcome == "failed" else row["kind"],
                    label + (" · " + status if status else ""), row["preview"] if outcome == "failed" else detail or row.get("result_preview"))
        for event in events:
            if (event["turn_id"], event["line"]) not in seen:
                add(event["turn_id"], event["line"], event["timestamp"], "system", event["description"])
        for r in requests:
            add(r["turn_id"], r.get("context_line", r["line"]), r.get("metered_at") or r["timestamp"],
                "request", ("压缩请求" if r["compaction"] else "请求") + " R" + str(r["step"]), step=r["step"])
        for rows in index.values():
            rows.sort(key=lambda row: row["line"])
        return index

    def page(self, kind="all", query="", before_line=None, anchor=None, after_line=None, *,
             group=None, subject=None, failed_after=None, start=None, end=None, command_records=False, retry_state=None):
        if kind not in FILTERS:
            raise ValueError("未知实时流筛选类型。")
        query = query.strip().casefold()
        if (kind == "all" and not query and before_line is None and anchor is None and after_line is None
                and not group and failed_after is None and not retry_state):
            rows = self.visible()
            entries = [self._entry(row) for row in reversed(rows[-PAGE_SIZE:])]
            return {"entries": entries, "count": len(rows), "head_line": entries[0]["line"] if entries else None,
                    "next_before_line": entries[-1]["line"] if len(rows) > PAGE_SIZE else None}
        numbered = query.startswith("#") and query[1:].isdigit()
        matches = []
        count = 0
        newer = 0
        more = False
        last_order = None
        head = None
        failed = kind in ("failure", "turn_failure")
        turns = self.failure_turns() if kind == "turn_failure" else None
        rows = (self.failures_after(failed_after) if failed_after is not None else self.failure_rows()) if failed else reversed(self.visible())
        if retry_state:
            self.retry_groups()
        for row in rows:
            if retry_state and self._retry_states.get(row["line"]) != retry_state:
                continue
            if group:
                if command_records and not row.get("command_record"):
                    continue
                if subject not in row.get("programs" if group == "program" else "files", ()):
                    continue
                day = (row.get("timestamp") or "")[:10]
                if (start or end) and (not day or start and day < start or end and day > end):
                    continue
            if turns is not None and row["turn_id"] not in turns:
                continue
            if not failed and kind != "all" and row["kind"] != kind:
                continue
            if numbered and query[1:] != str(row["line"]):
                continue
            if anchor is not None and (not numbered or activity_anchor(row) != anchor):
                continue
            if query and not numbered:
                searchable = " ".join((row["label"], row["preview"], row["command"], *row.get("paths", ()),
                                       str(row["exit_code"] or "")))
                if query not in searchable.casefold():
                    continue
            count += 1
            order = row.get("updated_line", row["line"]) if failed else row["line"]
            if head is None:
                head = order
            if after_line is not None and order > after_line:
                newer += 1
            if before_line is not None and order >= before_line:
                continue
            if len(matches) < PAGE_SIZE:
                matches.append(self._entry(row, history=bool(group or anchor)))
                last_order = order
            else:
                more = True
        page = {"entries": matches, "count": count, "head_line": head, "next_before_line": last_order if more else None}
        if after_line is not None:
            page["newer_count"] = newer
        return page
