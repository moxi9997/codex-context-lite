"""On-demand, read-only rollout tailing. No daemon, socket, or filesystem writes."""
import hashlib
import json
import os
import time
import uuid
from bisect import bisect_right
from collections import OrderedDict
from pathlib import Path

from .fleet import subagent_meta
from .parser import Analyzer, ROLLOUT_DECODER, read_meta, readable


def codex_home():
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex").expanduser()


def suffix_patch(old, new):
    index = 0
    while index < min(len(old), len(new)) and old[index] == new[index]:
        index += 1
    return {"from": index, "values": new[index:]}


def view_report(report, view):
    """Keep the feed independent of session length and item previews private until needed."""
    if view == "full":
        return report
    if view not in ("activity", "history", "browser"):
        raise ValueError("未知快照视图。")
    data = dict(report, view=view)
    if view == "activity":
        data["tool_residency"] = None
        data["health"] = None
        data["cold_start"] = None
        data["reasoning"] = None
        data["friction"] = None
        data["failure_streak"] = None
        for field in ("requests", "turns", "items", "events", "tools", "tool_intervals", "phase_intervals", "log_types", "log_rows", "untimed_tools", "untimed_tool_lines", "failure_points", "file_activity"):
            data[field] = []
    elif view == "history":
        data["items"] = []
    return data


def view_patch(old, new):
    fields = {"arrays": {}}
    for key, value in new.items():
        previous = old.get(key)
        if value == previous:
            continue
        if isinstance(value, list) and isinstance(previous, list):
            common = min(len(value), len(previous))
            updates = [[i, row] for i, row in enumerate(value[:common]) if row != previous[i]]
            suffix = {"from": common, "values": value[common:]}
            if updates:
                suffix["changes"] = updates
            fields["arrays"][key] = suffix
        else:
            fields[key] = value
    return fields


def session_titles(home):
    titles = {}
    try:
        with (home / "session_index.jsonl").open(encoding="utf-8", errors="replace") as stream:
            for line in stream:
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(row, dict):
                    continue
                thread_id, title = row.get("id"), row.get("thread_name")
                if isinstance(thread_id, str) and isinstance(title, str) and title.strip():
                    titles[thread_id] = " ".join(title.split())[:160]
    except OSError:
        pass
    return titles


def thread_matches(rows, thread_id):
    if not thread_id:
        return []
    matches = ([row for row in rows if row["thread_id"] == thread_id]
               or [row for row in rows if row["session_id"] == thread_id])
    return sorted(matches, key=continuation_start, reverse=True)


def chat_key(row):
    return row["thread_id"] or row["session_id"]


def continuation_start(row):
    base = row["_base"]
    start = base.get("end_ordinal_exclusive")
    return start if base.get("thread_id") == chat_key(row) and type(start) is int and start > 0 else 0


def prefix_matches(path, cutoff, expected_lines):
    if expected_lines <= 0:
        return False
    remaining = cutoff
    lines = 0
    with path.open("rb") as stream:
        while remaining:
            chunk = stream.read(min(remaining, 1 << 20))
            if not chunk:
                return False
            remaining -= len(chunk)
            lines += chunk.count(b"\n")
        return chunk.endswith(b"\n") and lines == expected_lines


def fingerprint(path):
    stat = path.stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns


def latest_window_crossing(requests):
    previous = latest = None
    for row in sorted(requests, key=lambda r: r.get("token_count_line", r["line"])):
        if row["compaction"] or not row["window"] or row["input_tokens"] is None:
            previous = None
            continue
        scope = (row["model"], row["window"])
        above = row["input_tokens"] * 5 >= row["window"] * 4
        if above and previous == (scope, False):
            latest = {key: row[key] for key in ("model", "window", "input_tokens", "response_id", "turn_id", "step")}
            latest.update(line=row.get("token_count_line", row["line"]), timestamp=row.get("metered_at", row["timestamp"]))
        previous = (scope, above)
    return latest


class LiveRollout:
    def __init__(self, path, prefixes=(), incomplete=False):
        self.path = Path(path)
        self.prefixes = prefixes
        self.incomplete = incomplete
        self.reset()

    def reset(self):
        self.analyzer = Analyzer(self.path)
        self.offset = 0
        self.offsets = []
        self.fingerprint = None
        self.prefix_fingerprints = None
        self.anchor = b""
        self.generation = uuid.uuid4().hex
        self.revision = None
        self.previous_revision = None
        self.report = None
        self.previous_report = None
        self.head = self.previous_head = None
        self.replay = {}
        self.pending_bytes = 0

    def _anchor(self, offset):
        with self.path.open("rb") as stream:
            stream.seek(max(0, offset - 256))
            return stream.read(min(offset, 256))

    def _consume(self, path, length, start=0):
        # Text encoding and CRLF handling are explicit. Never consume an unterminated
        # line: a later append may complete its JSON or even a split UTF-8 character.
        offset = start
        with path.open("rb") as stream:
            stream.seek(start)
            while offset < length:
                raw = stream.readline(length - offset)
                if not raw.endswith(b"\n"):
                    break
                self.offsets.append((path, offset))
                offset += len(raw)
                self.analyzer.line += 1
                line = raw.decode(encoding="utf-8", errors="replace").strip()
                if not line:
                    self.analyzer.counts["blank_lines"] += 1
                    continue
                try:
                    event = ROLLOUT_DECODER.decode(line)
                except (ValueError, RecursionError):
                    self.analyzer.counts["bad_lines"] += 1
                    continue
                if not isinstance(event, dict):
                    self.analyzer.counts["malformed_events"] += 1
                    continue
                self.analyzer.consume(event)
        return offset

    def refresh(self):
        fp = fingerprint(self.path)
        prefix_fps = tuple(fingerprint(path) for path, _ in self.prefixes)
        if fp == self.fingerprint and prefix_fps == self.prefix_fingerprints:
            return False
        if self.fingerprint and (
            prefix_fps != self.prefix_fingerprints or fp[:2] != self.fingerprint[:2] or fp[2] < self.offset
            or (fp[2] == self.fingerprint[2] and fp[3] != self.fingerprint[3])
            or self._anchor(self.offset) != self.anchor
        ):
            self.reset()
        old = self.report
        old_offset = self.offset
        if old is None:
            for path, cutoff in self.prefixes:
                self._consume(path, cutoff)
            if self.incomplete:
                self.analyzer.warnings.append("同一聊天的前段日志缺失或续接位置无法验证，当前显示本地可读的部分。")
        self.offset = self._consume(self.path, fp[2], self.offset)
        self.pending_bytes = max(0, fp[2] - self.offset)
        self.fingerprint = fp
        self.prefix_fingerprints = prefix_fps
        self.anchor = self._anchor(self.offset)
        if old is not None and self.offset == old_offset:
            return False
        report = self.analyzer.snapshot(parts=len(self.prefixes) + 1)
        report["source_snapshot"] = {"bytes": self.offset + sum(limit for _, limit in self.prefixes),
                                     "mtime_ns": fp[3], "generation": self.generation,
                                     "parts": len(self.prefixes) + 1, "incomplete_history": self.incomplete}
        self.previous_revision = self.revision
        self.revision = uuid.uuid4().hex
        self.previous_report = old
        self.previous_head, self.head = self.head, self.analyzer.activity.page()
        self.replay.clear()
        self.report = report
        self.last_crossing = latest_window_crossing(report["requests"])
        return True

    def payload(self, since=None, view="full"):
        self.refresh()
        views = ("activity", "history", "browser")
        if view != "full" and view not in views:
            raise ValueError("未知快照视图。")
        prefix = "" if view == "full" else view + ":"
        result = {"revision": prefix + self.revision, "pending_bytes": self.pending_bytes,
                  "generation": self.generation}
        base_view, _, base_id = (since or "").partition(":")
        if since == result["revision"]:
            result["kind"] = "unchanged"
        elif (view in views and base_view in views and views.index(base_view) < views.index(view)
              and base_id in (self.revision, self.previous_revision)):
            base = self.report if base_id == self.revision else self.previous_report
            result.update(kind="patch", base_revision=since,
                          patch=view_patch(view_report(base, base_view), view_report(self.report, view)))
        elif self.previous_report is not None and since == prefix + self.previous_revision:
            old, new = view_report(self.previous_report, view), view_report(self.report, view)
            if view == "full":  # Old embedded panels understand suffixes only.
                arrays = ("requests", "items", "tool_intervals")
                patch = {k: v for k, v in new.items() if k not in arrays}
                patch["arrays"] = {k: suffix_patch(old[k], new[k]) for k in arrays}
            else:
                patch = view_patch(old, new)
            result.update(kind="patch", base_revision=since, patch=patch)
        else:
            result.update(kind="reset", report=view_report(self.report, view))
            if view == "activity":
                result["first_page"] = self.head
        if view != "full" and result["kind"] == "patch" and base_id == self.previous_revision and self.head != self.previous_head:
            old = {r["line"]: r for r in self.previous_head["entries"]}
            head = self.head["entries"]
            result["feed_delta"] = {**{k: v for k, v in self.head.items() if k != "entries"},
                                    "lines": [r["line"] for r in head],
                                    "changed": [r for r in head if r != old.get(r["line"])]}
        return result

    def replay_page(self, turn_id, after_line):
        if turn_id not in self.analyzer.turns:
            return {"kind": "replay", "entries": [], "count": 0, "next_line": None}
        if turn_id not in self.replay:
            index = self.analyzer.activity.replay_index(self.report["requests"], self.report["events"], turn_id)
            rows = index.get(turn_id, [])
            self.replay[turn_id] = ([row["line"] for row in rows], rows)
        lines, rows = self.replay[turn_id]
        first = bisect_right(lines, after_line)
        end = min(first + 40, len(rows))
        while end < len(rows) and rows[end]["line"] == rows[end - 1]["line"]:
            end += 1
        return {"kind": "replay", "entries": rows[first:end], "count": len(rows),
                "next_line": rows[end-1]["line"] if end < len(rows) else None}

    def item_text(self, index, generation):
        self.refresh()
        if generation != self.generation:
            raise ValueError("日志已替换，请刷新面板后重新展开。")
        if type(index) is not int or not 0 <= index < len(self.analyzer.items):
            raise ValueError("条目不存在。")
        item = self.analyzer.items[index]
        path, offset = self.offsets[item["line"] - 1]
        with path.open(encoding="utf-8", errors="replace", newline="") as stream:
            stream.seek(offset)
            p = json.loads(stream.readline().strip())["payload"]
        if item["source"] == "session_meta":
            text = readable(p.get("base_instructions"))
        else:
            if item["source"] == "compacted":
                p = p["replacement_history"][item["slot"]]
            typ = p.get("type")
            if typ == "additional_tools":
                text = json.dumps(p.get("tools", []), ensure_ascii=False)
            elif typ == "configuration_update":
                text = json.dumps(p, ensure_ascii=False)
            elif typ == "compaction":
                text = readable(p.get("content")) or readable(p.get("summary"))
            elif typ in ("function_call", "custom_tool_call"):
                value = p.get("arguments", p.get("input", ""))
                text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
            else:
                text = readable(p.get("content", p.get("output", p.get("summary", ""))))
                if typ == "message" and p.get("role") == "developer" and "<skills_instructions>" in text:
                    before, tail = text.split("<skills_instructions>", 1)
                    block, _, after = tail.partition("</skills_instructions>")
                    text = block if item["category"] == "skill" else before + after
        digest = hashlib.sha256((item["category"] + text).encode("utf-8", errors="replace")).hexdigest()
        if digest != item["digest"]:
            raise ValueError("源内容已变化，请刷新后重试。")
        limit = 256_000
        return {"text": text[:limit], "chars": len(text), "truncated": len(text) > limit}


class SessionStore:
    def __init__(self, home=None):
        self.home = Path(home) if home is not None else codex_home()
        self.root = (self.home / "sessions").resolve()
        self.catalog = []
        self.scanned = None
        self.readers = OrderedDict()
        self.chains = {}
        self.prefix_checks = {}

    def sessions(self, force=False):
        if not force and self.scanned is not None and time.monotonic() - self.scanned < 10:
            return self.catalog
        titles = session_titles(self.home)
        rows = []
        for path in self.root.glob("*/*/*/rollout-*.jsonl"):
            try:
                real = path.resolve()
                if self.root not in real.parents or not real.is_file():
                    continue
                stat = real.stat()
                meta = read_meta(real)
                sid = meta.get("session_id") or meta.get("id")
                if not isinstance(sid, str):
                    continue
                tid = meta.get("id")
                tid = tid if isinstance(tid, str) else None
                source = meta.get("source")
                subagent = source == "subagent" or (isinstance(source, dict) and "subagent" in source)
                parent_tid, agent_role, agent_nickname = subagent_meta(meta)
                relative = str(path.relative_to(self.root))
                rows.append({"source_id": hashlib.sha256(relative.encode("utf-8")).hexdigest()[:24],
                             "session_id": sid, "thread_id": tid, "title": titles.get(tid or sid), "cwd": meta.get("cwd"),
                             "file": path.name, "modified": stat.st_mtime_ns, "_path": real, "_subagent": subagent,
                             "_parent_thread_id": parent_tid, "_agent_role": agent_role, "_agent_nickname": agent_nickname,
                             "_base": meta.get("history_base") if isinstance(meta.get("history_base"), dict) else {},
                             "_size": stat.st_size})
            except OSError:
                continue
        rows.sort(key=lambda row: row["modified"], reverse=True)
        self.catalog = rows
        self.chains.clear()
        current = {row["_path"]: (row["_size"], row["modified"]) for row in rows}
        self.prefix_checks = {key: valid for key, valid in self.prefix_checks.items()
                              if current.get(key[0]) == key[1][2:]}
        self.scanned = time.monotonic()
        return rows

    def chats(self, current=None):
        excluded = chat_key(current) if current is not None else None
        chosen = {}
        for row in self.sessions():
            identity = chat_key(row)
            if row["_subagent"] or identity == excluded:
                continue
            prior = chosen.get(identity)
            if prior is None or continuation_start(row) > continuation_start(prior):
                chosen[identity] = row
        return sorted(chosen.values(), key=lambda row: row["modified"], reverse=True)

    def chain(self, row):
        key = row["source_id"]
        identity = chat_key(row)
        # An earlier segment can rotate between two catalog scans.
        candidates_fp = []
        if row["_base"].get("thread_id") == identity:
            for other in self.catalog:
                if other["source_id"] != key and chat_key(other) == identity:
                    try:
                        candidates_fp.append((other["source_id"], fingerprint(other["_path"])))
                    except OSError:
                        continue
        if key in self.chains and self.chains[key][0] == candidates_fp:
            return self.chains[key][1]
        prefixes = []
        visited = {key}
        base = row["_base"]
        incomplete = False
        while base.get("thread_id") == identity:
            offset, end = base.get("end_byte_offset"), base.get("end_ordinal_exclusive")
            if type(offset) is not int or offset <= 0 or type(end) is not int or end <= 0:
                incomplete = True
                break
            candidates = []
            for parent in self.catalog:
                if chat_key(parent) != identity or parent["source_id"] in visited or parent["_size"] < offset:
                    continue
                start = parent["_base"].get("end_ordinal_exclusive", 0)
                if type(start) is not int or not 0 <= start < end:
                    continue
                try:
                    path = parent["_path"]
                    if path.is_symlink():
                        continue
                    check = (path, fingerprint(path), offset, end - start)
                    if check not in self.prefix_checks:
                        self.prefix_checks[check] = prefix_matches(path, offset, end - start)
                    if self.prefix_checks[check]:
                        candidates.append(parent)
                except OSError:
                    continue
            if len(candidates) != 1:
                incomplete = True
                break
            parent = candidates[0]
            prefixes.append((parent["_path"], offset))
            visited.add(parent["source_id"])
            base = parent["_base"]
        result = tuple(reversed(prefixes)), incomplete, bool(base)
        self.chains[key] = candidates_fp, result
        return result

    def listing(self, thread_id=None):
        rows = self.sessions()
        groups = {}
        for row in rows:
            groups[row["session_id"]] = groups.get(row["session_id"], 0) + 1
        matches = thread_matches(rows, thread_id)
        current = matches[0] if matches else None
        listed = [current] if current is not None else []
        for row in self.chats(current):
            listed.append(row)
            if len(listed) == 100:
                break
        return [{k: v for k, v in dict(row, files_in_session=groups[row["session_id"]],
                                     is_current=row is current).items() if not k.startswith("_")}
                for row in listed]

    def select(self, source_id=None, thread_id=None):
        rows = self.sessions()
        if source_id:
            matches = [r for r in rows if r["source_id"] == source_id]
        else:
            matches = thread_matches(rows, thread_id)
        if not matches:
            return None
        # A chat can have several rollouts. Resolve its newest matching file.
        chosen = matches[0]
        path = chosen["_path"].resolve()
        if self.root not in path.parents:
            raise ValueError("日志路径已变化。")
        key = chosen["source_id"]
        prefixes, incomplete, _ = self.chain(chosen)
        reader = self.readers.pop(key, None)
        if reader is None or reader.path != path or reader.prefixes != prefixes or reader.incomplete != incomplete:
            reader = LiveRollout(path, prefixes, incomplete)
        self.readers[key] = reader
        while len(self.readers) > 4:
            self.readers.popitem(last=False)
        return chosen, reader, len(matches)
