"""The portable diagnostic format only carries numbers, booleans and nulls."""
from datetime import datetime, timezone
from pathlib import Path


USAGE_FIELDS = {"cached": "cached_input_tokens", "output": "output_tokens", "reasoning": "reasoning_output_tokens"}
EVENT_KINDS = ("compaction", "model", "abort", "skill", "settings")
TEMPLATE = Path(__file__).with_name("snippet.html")
MAX_INTEGER = 2**53 - 1
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def integer(value):
    if type(value) is float and value.is_integer():
        value = int(value)
    return value if type(value) is int and 0 <= value <= MAX_INTEGER else None


def milliseconds(timestamp):
    if not isinstance(timestamp, str):
        return None
    try:
        stamp = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
        if stamp.tzinfo is not None:
            delta = stamp - EPOCH
            return (delta.days * 86400 + delta.seconds) * 1000 + delta.microseconds // 1000
    except (ValueError, OverflowError):
        pass
    return None


def build_snippet(report, target=None, base=None, bounds=None):
    """Project a report to its shareable fields. R numbers refer to this snapshot."""
    requests = report["requests"]
    count = len(requests)
    if not count:
        raise ValueError("此会话没有可导出的请求读数。")
    if target is None:
        target = bounds[1] if bounds else count
    if type(target) is not int or not 1 <= target <= count:
        raise ValueError(f"选中请求越界，可选 R1–R{count}。")
    if base is None and target > 1:
        base = target - 1
    if bounds is None:
        first = max(1, min(target - 29, count - 59))
        bounds = (first, min(count, first + 59))
    first, last = bounds
    if not all(type(n) is int and 1 <= n <= count for n in (first, last)):
        raise ValueError(f"请求或范围越界，可选 R1–R{count}。")
    if last < first:
        raise ValueError("范围的起始请求须早于或等于结束请求。")
    if base is not None and (type(base) is not int or not 1 <= base <= count or base == target):
        raise ValueError(f"对照请求须在 R1–R{count} 内，并与选中请求不同。")
    steps = set(range(first, last + 1))
    steps.add(target)
    if base is not None:
        steps.add(base)
    origin = next((t for r in requests[first - 1:last] if (t := milliseconds(r.get("timestamp"))) is not None), None)
    models = {}
    rows = []
    for step in sorted(steps):
        r = requests[step - 1]
        model = r.get("model")
        stamp = milliseconds(r.get("timestamp"))
        line = integer(r.get("line"))
        row = {
            "step": step, "line": line,
            "snapshot": line if r.get("context_line") is None else integer(r["context_line"]),
            "meter": line if r.get("token_count_line") is None else integer(r["token_count_line"]),
            "ms": stamp - origin if stamp is not None and origin is not None else None,
            "model": models.setdefault(model, len(models) + 1) if isinstance(model, str) and model else None,
            "window": integer(r.get("window")), "input": integer(r.get("input_tokens")),
            "compact": r.get("compaction") is True,
        }
        usage = r["usage"] if isinstance(r.get("usage"), dict) else {}
        for dest, field in USAGE_FIELDS.items():
            row[dest] = integer(usage.get(field))
        rows.append(row)
    events = []
    for e in report.get("events", ()):
        step, line, kind = integer(e.get("step")), integer(e.get("line")), e.get("kind")
        if step in steps and line and kind in EVENT_KINDS:
            events.append([step, line, EVENT_KINDS.index(kind)])
    return dict(version=1, first=first, last=last, target=target, base=base, event_line=None, rows=rows, events=events)
