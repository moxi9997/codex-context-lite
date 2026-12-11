"""On-demand in-memory search of recorded commands, file paths and tool failures."""
from datetime import date

from .activity import ActivityLog, TOOL_ITEMS, activity_anchor
from .insights import SegmentTail, rollout_state
from .parser import LocalClock, timestamp


MARKERS = (b'"session_meta"', b'"turn_context"', b'"task_started"', b'"task_complete"', b'"turn_aborted"',
           b'"function_call"', b'"custom_tool_call"', b'"function_call_output"', b'"custom_tool_call_output"',
           *(name.encode("ascii") for name in TOOL_ITEMS))
PAGE = 20


class SearchLog:
    def __init__(self):
        self.tail = SegmentTail(MARKERS)
        self.log = ActivityLog(for_search=True)
        self.clock = LocalClock()
        self.turn = None
        self.identity = None

    def consume(self, line, event):
        typ, p = event.get("type"), event["payload"]
        sub = p.get("type")
        if typ == "session_meta":
            self.identity = p.get("id") or p.get("session_id")
            self.log.consume(typ, p, line, None, None)
            return
        meta = p.get("internal_chat_message_metadata_passthrough")
        explicit = p.get("turn_id") or (meta.get("turn_id") if isinstance(meta, dict) else None)
        turn = explicit if isinstance(explicit, str) else self.turn
        if typ == "turn_context" or (typ == "event_msg" and sub == "task_started"):
            self.turn = turn
        if typ == "response_item" and sub not in ("function_call", "custom_tool_call", "function_call_output", "custom_tool_call_output"):
            return
        if typ == "event_msg" and sub in ("item_started", "item_completed"):
            item = p.get("item")
            if not isinstance(item, dict) or not isinstance(item.get("type"), str) or item["type"] not in TOOL_ITEMS:
                return
        if typ not in ("response_item", "event_msg", "turn_context"):
            return
        dt = timestamp(event.get("timestamp"))
        self.log.consume(typ, p, line, self.clock.local(dt).isoformat(timespec="milliseconds") if dt else None, turn)

    def hits(self, needle, start, end):
        for row in self.log.visible():
            if row["kind"] != "tool":
                continue
            fields = [("文件", path) for path in row.get("paths", ())]
            if row["status"] == "failed":
                fields.extend([("报错", row["preview"]), ("报错", row.get("search_error"))])
            fields.extend([("命令", row["command"]), ("命令", row.get("search_command"))])
            for kind, value in fields:
                if not value:
                    continue
                pos = value.casefold().find(needle)
                if pos < 0:
                    continue
                when = (row.get("updated_at") if kind == "报错" else None) or row["timestamp"]
                if (start or end) and (not when or (start and when[:10] < start) or (end and when[:10] > end)):
                    continue
                left = max(0, pos - 50)
                excerpt = ("…" if left else "") + value[left:left + 220] + ("…" if len(value) > left + 220 else "")
                yield {"line": row["line"], "timestamp": when, "turn_id": row["turn_id"], "kind": kind,
                       "label": row["label"], "excerpt": excerpt, "anchor": activity_anchor(row)}
                break


class ActivitySearch:
    def __init__(self, store):
        self.store = store
        self.logs = {}

    def search(self, query="", offset=0, project_source_id=None, start=None, end=None):
        if not query.strip():
            return {"kind": "search", "entries": [], "count": 0, "next_offset": None, "unreadable": 0}
        for day in (start, end):
            if day is not None and date.fromisoformat(day).isoformat() != day:
                raise ValueError("日期格式应为 YYYY-MM-DD")
        if start and end and start > end:
            raise ValueError("日期区间无效")
        chats = self.store.chats()
        ids = {row["source_id"]: row for row in chats}
        self.logs = {key: value for key, value in self.logs.items() if key in ids}
        if project_source_id is not None and project_source_id not in ids:
            raise ValueError("所选项目的会话已变化，请刷新。")
        query = query.strip().casefold()
        hits, failures = [], 0
        for row in chats:
            if project_source_id and row["cwd"] != ids[project_source_id]["cwd"]:
                continue
            key = row["source_id"]
            try:
                state, _, _ = rollout_state(self.store, row)
                index = self.logs.get(key)
                if index is None or not index.tail.can_resume(state):
                    index = self.logs[key] = SearchLog()
                if index.tail.state != state:
                    index.tail.read(state, index.consume)
                if index.identity != (row["thread_id"] or row["session_id"]):
                    self.store.scanned = None
                    failures += 1
                    continue
                for hit in index.hits(query, start, end):
                    hits.append(dict(hit, source_id=key, title=row["title"], cwd=row["cwd"]))
            except OSError:
                self.logs.pop(key, None)
                failures += 1
        hits.sort(key=lambda h: (h["timestamp"] or "", h["source_id"], h["line"]), reverse=True)
        next_offset = offset + PAGE
        return {"kind": "search", "entries": hits[offset:next_offset], "count": len(hits),
                "next_offset": next_offset if next_offset < len(hits) else None, "unreadable": failures}
