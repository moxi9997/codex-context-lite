"""Read-only command outcome history, scoped to one logical rollout."""
import hashlib
import json
from datetime import datetime
from itertools import groupby

PAGE_SIZE = 20


def observed_ms(timestamp):
    if timestamp:
        try:
            end = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
            if end.tzinfo is not None:
                return round(end.timestamp() * 1000)
        except (ValueError, OSError, OverflowError):
            pass
    return None


def command_key(cwd, command, options=None):
    if not cwd or not (isinstance(command, str) and command.strip() or
                       isinstance(command, list) and command and all(isinstance(arg, str) for arg in command)):
        return None
    # Keep argument boundaries, shell options, case and the complete command.
    # Only the digest and the ordinary bounded activity preview leave the parser.
    identity = json.dumps([cwd, command, options], ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    return hashlib.blake2s(identity.encode("ascii"), digest_size=16).hexdigest()


def retry_groups(rows, anchor_for):
    groups = {row["_retry_key"]: [] for row in rows if row.get("_retry_key") and row["status"] == "failed"}
    for row in rows:
        key = row.get("_retry_key")
        if key not in groups or not (row.get("command_record") or row.get("updated_line")):
            continue
        status = row["status"]
        if status == "completed" and row["exit_code"] is None and not row.get("_reported_success"):
            status = None
        entry = {"line": row["line"], "result_line": row.get("_retry_result_line", row.get("updated_line", row["line"])),
                 "status": status, "anchor": anchor_for(row)}
        for field, target in (("_start_line", "start_line"), ("start_ms", "start_ms"), ("end_ms", "end_ms"),
                              ("turn_number", "turn_number"), ("exit_code", "exit_code")):
            if row.get(field) is not None:
                entry[target] = row[field]
        if row["status"] == "failed" and "end_ms" not in entry:
            observed = row.get("_retry_result_time") or row.get("updated_at") or row["timestamp"]
            end = observed_ms(observed)
            if end is not None:
                entry["end_ms"] = end
        groups[key].append(entry)
    for group in groups.values():
        group.sort(key=lambda entry: entry["result_line"], reverse=True)
    return groups


class LaterStarts:
    """Latest comparable start among the results already visited in reverse log order."""
    def __init__(self):
        self.clock = self.line = self.unclocked_line = -1

    def add(self, run):
        line = run.get("start_line", -1)
        self.line = max(self.line, line)
        if "start_ms" in run:
            self.clock = max(self.clock, run["start_ms"])
        else:
            self.unclocked_line = max(self.unclocked_line, line)

    def after(self, origin):
        if "end_ms" in origin:
            return (self.clock >= 0 and self.clock >= origin["end_ms"]) or self.unclocked_line > origin["result_line"]
        return self.line > origin["result_line"]


def retry_states(groups):
    states = {}
    for runs in groups.values():
        all_starts, successes = LaterStarts(), LaterStarts()
        for _, same_result in groupby(runs, key=lambda r: r["result_line"]):
            batch = list(same_result)
            for row in batch:
                if row["status"] == "failed":
                    states[row["line"]] = ("succeeded" if successes.after(row) else
                                           "retried" if all_starts.after(row) else "unseen")
            for row in batch:
                all_starts.add(row)
                if row["status"] == "completed":
                    successes.add(row)
    return states


def starts_after(run, previous):
    if run.get("start_ms") is not None and previous.get("end_ms") is not None:
        return run["start_ms"] >= previous["end_ms"]
    return run.get("start_line", 0) > previous["result_line"]


def longest_failure_streak(groups):
    """Find consecutive confirmed, non-overlapping failures of one exact command."""
    best = None
    for runs in groups.values():
        first = previous = None
        count = 0
        for run in reversed(runs):
            if run["status"] != "failed":
                first = previous = None
                continue
            if previous and run["result_line"] > previous["result_line"] and starts_after(run, previous):
                count += 1
            else:
                first, count = run, 1
            previous = run
            if count >= 2 and (best is None or (count, run["result_line"]) > (best["count"], best["last"]["result_line"])):
                best = {"count": count, "first": first, "last": run}
    return best


def retry_page(group, line, offset=0):
    origin = next((r for r in group if r["line"] == line and r["status"] == "failed"), None)
    if origin is None:
        return None
    entries = []
    latest = first_success = None
    count = successes = excluded = 0
    for run in group:
        if run["result_line"] <= origin["result_line"]:
            break
        if not starts_after(run, origin):
            excluded += 1
            continue
        if latest is None:
            latest = run
        if run["status"] == "completed":
            successes += 1
            first_success = run
        if offset <= count < offset + PAGE_SIZE:
            entries.append(run)
        count += 1
    return {"kind": "retries", "origin": origin, "count": count, "successes": successes, "excluded": excluded,
            "first_success": first_success, "latest": latest, "entries": entries, "page_size": PAGE_SIZE}
