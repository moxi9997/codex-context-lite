"""Read-only Codex subagent / multi-agent fleet tree aggregation."""
from collections import defaultdict

from .parser import analyze


def subagent_meta(meta):
    """Extract (parent_thread_id, role, nickname) from Codex session_meta payload."""
    if not isinstance(meta, dict):
        return None, None, None
    parent = meta.get("parent_thread_id")
    role = meta.get("agent_role")
    nickname = meta.get("agent_nickname")
    source = meta.get("source")
    if isinstance(source, dict):
        sub = source.get("subagent")
        if isinstance(sub, str) and not role:
            role = sub
        elif isinstance(sub, dict):
            spawn = sub.get("thread_spawn") if isinstance(sub.get("thread_spawn"), dict) else sub
            if not parent and isinstance(spawn.get("parent_thread_id"), str):
                parent = spawn["parent_thread_id"]
            if not role and isinstance(spawn.get("agent_role"), str):
                role = spawn["agent_role"]
            if not nickname and isinstance(spawn.get("agent_nickname"), str):
                nickname = spawn["agent_nickname"]
    parent = parent if isinstance(parent, str) and parent else None
    role = role if isinstance(role, str) and role else None
    nickname = nickname if isinstance(nickname, str) and nickname else None
    return parent, role, nickname


def _fingerprint(path):
    st = path.stat()
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns


def _summarize_member(row, report, *, depth, is_root, is_self):
    summary = report.get("summary") or {}
    totals = summary.get("totals") or {}
    activity = report.get("activity") or {}
    turns = report.get("turns") or []
    models = [m for t in turns for m in (t.get("models") or ()) if m]
    if not models:
        models = [r.get("model") for r in (report.get("requests") or ()) if r.get("model")]
    prompt = next((t.get("user_preview") for t in turns if t.get("user_preview")), "")
    role = "主线程" if is_root else (row.get("_agent_nickname") or row.get("_agent_role") or "subagent")
    if not is_root and row.get("_agent_nickname") and row.get("_agent_role") and row["_agent_nickname"] != row["_agent_role"]:
        role = f"{row['_agent_nickname']} ({row['_agent_role']})"
    return {
        "source_id": row["source_id"],
        "thread_id": row.get("thread_id") or row.get("session_id"),
        "parent_thread_id": row.get("_parent_thread_id"),
        "is_root": is_root,
        "is_self": is_self,
        "is_subagent": bool(row.get("_subagent")),
        "depth": depth,
        "role": role,
        "title": row.get("title") or (prompt[:80] if prompt else row.get("file") or "未命名子代理"),
        "model": models[-1] if models else None,
        "running": bool(activity.get("running")),
        "turns": summary.get("turns", 0),
        "requests": summary.get("requests", 0),
        "compactions": summary.get("compactions", 0),
        "failures": activity.get("failures", 0),
        "total_tokens": totals.get("total_tokens"),
        "input_tokens": totals.get("input_tokens"),
        "cached_input_tokens": totals.get("cached_input_tokens"),
        "output_tokens": totals.get("output_tokens"),
        "current_input": summary.get("current_input"),
        "current_window": summary.get("current_window"),
        "cache_hit_rate": summary.get("cache_hit_rate"),
        "start": summary.get("start"),
        "last_seen": activity.get("last_activity_at") or summary.get("end"),
        "duration_seconds": summary.get("duration_seconds"),
    }


class FleetIndex:
    """Fingerprint-cached fleet discovery over SessionStore rollouts."""

    def __init__(self, store):
        self.store = store
        self._cache = {}

    def _report_for(self, row, known_reports):
        sid = row["source_id"]
        if sid in known_reports:
            return known_reports[sid]
        path = row["_path"]
        fp = _fingerprint(path)
        cached = self._cache.get(path)
        if cached and cached[0] == fp:
            return cached[1]
        rep = analyze(path)
        self._cache[path] = (fp, rep)
        if len(self._cache) > 128:
            self._cache.pop(next(iter(self._cache)))
        return rep

    def build(self, anchor_row, *, anchor_report=None):
        rows = self.store.sessions()
        # Deduplicate rows per thread/chat key keeping the newest continuation
        by_tid = {}
        for row in rows:
            tid = row.get("thread_id") or row.get("session_id")
            if not tid:
                continue
            prior = by_tid.get(tid)
            if prior is None or row["modified"] > prior["modified"]:
                by_tid[tid] = row

        anchor_tid = anchor_row.get("thread_id") or anchor_row.get("session_id")
        if anchor_tid and anchor_tid not in by_tid:
            by_tid[anchor_tid] = anchor_row

        # Walk up parent_thread_id to find fleet root
        root_row = by_tid.get(anchor_tid, anchor_row)
        visited_up = {root_row.get("thread_id") or root_row.get("session_id")}
        while root_row.get("_parent_thread_id"):
            parent_tid = root_row["_parent_thread_id"]
            if parent_tid in visited_up or parent_tid not in by_tid:
                break
            visited_up.add(parent_tid)
            root_row = by_tid[parent_tid]

        root_tid = root_row.get("thread_id") or root_row.get("session_id")
        root_sid = root_row.get("session_id")

        # Build parent -> children adjacency list
        children = defaultdict(list)
        attached = {root_tid}
        for tid, row in by_tid.items():
            if tid == root_tid:
                continue
            parent = row.get("_parent_thread_id")
            if parent and parent in by_tid:
                children[parent].append(row)
            elif row.get("_subagent") and root_sid and row.get("session_id") == root_sid:
                children[root_tid].append(row)

        for child_list in children.values():
            child_list.sort(key=lambda r: (r["modified"], r["source_id"]))

        # Traverse DFS from root to build ordered tree (avoiding cycles)
        ordered = []
        seen = set()

        def walk(node, depth):
            tid = node.get("thread_id") or node.get("session_id")
            if not tid or tid in seen:
                return
            seen.add(tid)
            ordered.append((node, depth))
            for child in children.get(tid, ()):
                walk(child, depth + 1)

        walk(root_row, 0)

        # Ensure anchor is present even if orphaned
        if anchor_tid and anchor_tid not in seen:
            ordered.append((anchor_row, 1))

        known = {anchor_row["source_id"]: anchor_report} if anchor_report is not None else {}
        members = []
        tot_tokens = tot_in = tot_cached = tot_out = tot_req = tot_fail = running_cnt = metered_cnt = 0
        for node, depth in ordered:
            try:
                rep = self._report_for(node, known)
            except OSError:
                continue
            item = _summarize_member(
                node,
                rep,
                depth=depth,
                is_root=(node["source_id"] == root_row["source_id"]),
                is_self=(node["source_id"] == anchor_row["source_id"]),
            )
            members.append(item)
            tot_req += item["requests"]
            tot_fail += item["failures"]
            if item["running"]:
                running_cnt += 1
            if item["total_tokens"] is not None:
                metered_cnt += 1
                tot_tokens += item["total_tokens"]
            if item["input_tokens"] is not None:
                tot_in += item["input_tokens"]
            if item["cached_input_tokens"] is not None:
                tot_cached += item["cached_input_tokens"]
            if item["output_tokens"] is not None:
                tot_out += item["output_tokens"]

        subagents = sum(1 for m in members if not m["is_root"])
        return {
            "kind": "fleet",
            "root_source_id": root_row["source_id"],
            "root_thread_id": root_tid,
            "current_source_id": anchor_row["source_id"],
            "member_count": len(members),
            "subagent_count": subagents,
            "running_count": running_cnt,
            "metered_members": metered_cnt,
            "totals": {
                "total_tokens": tot_tokens if metered_cnt else None,
                "input_tokens": tot_in if metered_cnt else None,
                "cached_input_tokens": tot_cached if metered_cnt else None,
                "output_tokens": tot_out if metered_cnt else None,
                "requests": tot_req,
                "failures": tot_fail,
            },
            "members": members,
        }
