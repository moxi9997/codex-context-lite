"""Rank tool results by their presence in reconstructed request snapshots."""
from bisect import bisect_left, bisect_right
from collections import defaultdict


def tool_residency(items, requests, events):
    readings = sorted((r.get("context_line", r["line"]), r["step"]) for r in requests
                      if not r["compaction"] and (r["input_tokens"] or 0) > 0)
    lines = [line for line, _ in readings]
    gaps = [e["line"] for e in events if e["kind"] == "compaction" and not e["history_available"]]
    ranges = defaultdict(list)
    for item in items:
        if item["category"] != "tool":
            continue
        start = bisect_left(lines, item["line"])
        end = len(lines) if item["end_line"] is None else bisect_left(lines, item["end_line"])
        gap = bisect_right(gaps, item["line"])
        if gap < len(gaps):
            end = min(end, bisect_left(lines, gaps[gap]))
        if start >= end:
            continue
        # Equal text from different calls has different origins. Only join a replay
        # to its source when the parser also recovered the same original call.
        source = item.get("original_output", item["index"])
        ranges[source].append((start, end, item["index"]))

    ranked = []
    sources = []
    for source, spans in ranges.items():
        # Items arrive in log order. Union their half-open ranges, including when
        # replacement_history contains several simultaneous copies of one result.
        covered_until = count = 0
        first_pos, _, first_item = spans[0]
        last_item = first_item
        windows = []
        for start, end, index in spans:
            if not windows or start > windows[-1][1]:
                windows.append([start, end])
            else:
                windows[-1][1] = max(windows[-1][1], end)
            if end > covered_until:
                count += end - max(start, covered_until)
                covered_until, last_item = end, index
        item = items[source]
        size = item["estimate_tokens"]
        row = [source, item["line"], item["label"], size, windows]
        if item["slot"] is not None:
            row.append(item["slot"])
        sources.append(row)
        ranked.append({"source_index": source, "line": item["line"], "slot": item["slot"],
                       "tool": item["label"], "size_estimate": size, "requests": count,
                       "token_requests_estimate": size * count,
                       "first": {"step": readings[first_pos][1], "item_index": first_item},
                       "last": {"step": readings[covered_until - 1][1], "item_index": last_item}})
    ranked.sort(key=lambda row: (-row["token_requests_estimate"], -row["requests"], row["source_index"]))
    return {"measured_requests": len(readings), "outputs": len(ranked), "sources": sources,
            "missing_histories": len(gaps), "top": ranked[:8],
            "top_repeated": next((row for row in ranked if row["requests"] > 1), None)}
