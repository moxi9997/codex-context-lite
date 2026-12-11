"""Throughput of completed, visible assistant messages in a local rollout."""
from datetime import datetime, timezone


def speed_totals(readings):
    """Weight message rates by their recorded durations, including across groups."""
    count = tokens = elapsed = 0
    for reading in readings:
        if reading is not None:
            count += reading.get("samples", 1)
            tokens += reading["content_tokens"]
            elapsed += reading["duration_ms"]
    return {"samples": count, "content_tokens": tokens, "duration_ms": elapsed,
            "tokens_per_second": tokens * 1000 / elapsed if elapsed else None}


class ReplySpeeds:
    def __init__(self):
        self.samples = {}

    def record(self, payload, line, turn, model):
        tokens = payload.get("content_token_count")
        start, end = payload.get("started_at_ms"), payload.get("completed_at_ms")
        if type(tokens) is not int or not 0 <= tokens < 2**63:
            return None
        if type(start) is not int or type(end) is not int or not 0 <= start < end:
            return None
        item_id = payload["item"].get("id")
        key = (turn, item_id) if isinstance(item_id, str) and item_id else (turn, start, end, tokens)
        if key in self.samples:
            return self.samples[key]
        try:
            completed = datetime.fromtimestamp(end // 1000, timezone.utc).replace(microsecond=end % 1000 * 1000)
            completed_at = completed.astimezone().isoformat(timespec="milliseconds")
        except (OverflowError, OSError, ValueError):
            return None
        duration = end - start
        sample = {"content_tokens": tokens, "duration_ms": duration, "tokens_per_second": tokens * 1000 / duration,
                  "completed_at_ms": end, "completed_at": completed_at, "line": line, "turn_id": turn, "model": model}
        self.samples[key] = sample
        return sample

    def summary(self):
        readings = self.samples.values()
        latest = max(readings, key=lambda r: (r["completed_at_ms"], r["line"]), default=None)
        return {**speed_totals(readings), "latest": latest}
