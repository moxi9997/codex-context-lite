"""Body-free source index and timed, structured completion records."""
import re


_KINDS = {"Reasoning": "reasoning", "AgentMessage": "reply", "ContextCompaction": "compaction"}
_TYPE = re.compile(r"[a-zA-Z_][a-zA-Z_0-9]{0,63}\Z")


class TraceIndex:
    def __init__(self):
        self.types = []
        self.rows = []
        self._types = {}
        self.spans = []
        self._ids = {}

    def record(self, line, top, payload, dt, turn):
        item = payload.get("item")
        item_type = item.get("type") if isinstance(item, dict) else None
        sub = payload.get("type")
        name = ".".join(value for value in (top, sub, item_type)
                        if isinstance(value, str) and _TYPE.fullmatch(value)) or "unknown"
        if name not in self._types:
            self._types[name] = len(self.types)
            self.types.append(name)
        if line > len(self.rows) + 1:
            self.rows.extend([None] * (line - len(self.rows) - 1))
        self.rows.append((self._types[name], round(dt.timestamp() * 1000) if dt else None))
        if top != "event_msg" or sub != "item_completed" or not isinstance(item_type, str) or item_type not in _KINDS:
            return
        start, end = payload.get("started_at_ms"), payload.get("completed_at_ms")
        timed = type(start) is int and type(end) is int and 0 <= start <= end < 253402300800000
        span = {"lane": _KINDS[item_type], "line": line, "turn_id": turn,
                "start_ms": start if timed else None, "end_ms": end if timed else None}
        identity = item.get("id")
        if isinstance(identity, str) and identity:
            key = (turn, item_type, identity)
            if key in self._ids:
                i = self._ids[key]
                if timed and self.spans[i]["start_ms"] is None:
                    self.spans[i] = span
                return
            self._ids[key] = len(self.spans)
        self.spans.append(span)
