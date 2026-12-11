import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from cclite.activity import activity_anchor
from cclite.insights import Insights
from cclite.mcp import Server
from cclite.parser import analyze
from tests.build_fixtures import META, context, event, message, record, tc, timed_reply, u
from tests.test_live import encoded


def completed(kind, key, start=None, end=None, turn="t1", **fields):
    return event("event_msg", {"type": "item_completed", "turn_id": turn, "started_at_ms": start,
                 "completed_at_ms": end, "item": dict(fields, type=kind, id=key)})


class DiagnosticsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name) / "中文 home"
        day = self.home / "sessions" / "2026" / "01" / "01"
        day.mkdir(parents=True)
        self.path = day / "rollout-test.jsonl"
        self.server = Server(self.home)

    def append(self, *records):
        with self.path.open("ab") as stream:
            stream.write(encoded(records, crlf=True))

    def data(self, name, **kwargs):
        return self.server.call(name, kwargs, {})["_meta"]["contextLite"]

    def test_real_tool_endpoints_parallel_unknowns_and_weighted_turn_speed(self):
        tool = completed("CommandExecution", "x", 100, 800, command=["alpha"])
        self.append(META, context(), tool, tool, completed("CommandExecution", "y", 400, 1200, command=["beta"]),
                    completed("FileChange", "not-timed"), completed("McpToolCall", "elapsed-only", duration_ms=500),
                    context("b", "next"), completed("CommandExecution", "x", 500, 600, turn="b"),
                    timed_reply("reply", 100, 1000, 2000), timed_reply("reply2", 40, 2000, 3000))
        report = analyze(self.path)
        spans = report["tool_intervals"]
        self.assertEqual([(s["start_ms"], s["end_ms"]) for s in spans], [(100,800),(400,1200),(None,None),(500,600)])
        self.assertEqual([s["duration_ms"] for s in spans], [700,800,500,100])
        self.assertEqual(report["turns"][0]["output_speed"]["tokens_per_second"], 70)
        self.assertNotIn("output_speed", report["turns"][1])

    def test_only_ranked_old_tool_records_are_exported_and_anchors_match_native(self):
        tools = [completed("CommandExecution", str(i), 100, 200 + i, command=["中文", str(i)],
                           exit_code=3 if i == 7 else 0, aggregated_output="synthetic-error") for i in range(8)]
        self.append(META, context(), *tools,
                    *(completed("AgentMessage", str(i), content=[{"text":"fixture"}]) for i in range(220)))
        raw = analyze(self.path)
        activity = raw["activity"]
        entries = activity["entries"] + activity["older_failures"] + activity["older_slow_tools"]
        self.assertEqual(len(entries), len({r["line"] for r in entries}))
        exported = {r["line"]: r for r in entries if r.get("anchor")}
        self.assertEqual(set(exported), {s["line"] for s in raw["tool_intervals"][-5:]})
        binding = self.data("context_snapshot", source_id=self.data("context_sessions")["sessions"][0]["source_id"])
        for span in raw["tool_intervals"][-5:]:
            args = dict(source_id=binding["binding"]["source_id"], generation=binding["generation"],
                        query="#" + str(span["line"]), anchor=span["anchor"])
            row = self.data("context_activity", **args)["entries"][0]
            offline = exported[span["line"]]
            self.assertEqual((row["command"], row["exit_code"], row["preview"]),
                             (offline["command"], offline["exit_code"], offline["preview"]))
            self.assertEqual(offline["anchor"], span["anchor"])
            self.assertEqual(self.data("context_activity", **dict(args, anchor="0"*32))["kind"], "activity_stale")
        for field, value in (("exit_code", 1), ("duration_ms", 999), ("end_ms", 300)):
            self.assertNotEqual(activity_anchor({"line":3}), activity_anchor({"line":3, field:value}))

    def test_two_calendar_weeks_include_baseline_only_chats_and_weight_reply_speed(self):
        def moment(day):
            return datetime(2025, 12, day, 12).astimezone()
        def dated(e, day):
            return dict(e, timestamp=moment(day).isoformat())
        def speed(key, day, tokens, ms):
            end = int(moment(day).timestamp() * 1000)
            return dated(timed_reply(key, tokens, end-ms, end), day)
        self.append(META, dated(context(), 7), dated(record("old", value=u(300,100)), 7),
                    speed("slow", 7, 60, 3000), dated(record("one", value=u(100,25)), 14),
                    dated(tc(u(100,25)), 14), dated(record("one", value=u(100,25)), 14),
                    dated(record("two", value=u(50,50)), 20), speed("a", 20, 60, 3000), speed("b", 20, 100, 1000),
                    dated(record("outside", value=u(500,0)), 21))
        alternate = event("session_meta", dict(META["payload"], id="history", session_id="history", cwd="另一个项目"))
        self.path.with_name("rollout-old.jsonl").write_bytes(encoded([alternate, dated(context(), 13),
                    dated(record("only-before", value=u(80,30)), 13)]))
        report = self.server.insights.report(meter_date="2025-12-20")
        periods = report["comparison"]
        current, prior = periods["current"], periods["previous"]
        self.assertEqual((current["start"], prior["start"], prior["end"]), ("2025-12-14", "2025-12-07", "2025-12-13"))
        self.assertEqual((current["requests"], current["uncached_readings"], current["average_uncached"]), (2,2,37.5))
        self.assertEqual((prior["requests"], prior["average_uncached"]), (2,125))
        self.assertEqual((current["output_speed"]["samples"], current["output_speed"]["tokens_per_second"]), (2,40))
        self.assertEqual(prior["output_speed"]["tokens_per_second"], 20)
        self.assertEqual([r["delta"] for r in periods["changes"]], [-125, -50])
        history = next(p for p in report["projects"] if p["cwd"] == "另一个项目")
        self.assertEqual((history["session_count"], history["comparison"]["previous"]["requests"]), (0,1))
        self.assertIsNone(history["comparison"]["current"]["average_uncached"])
        self.assertIsNone(history["comparison"]["current"]["output_speed"]["tokens_per_second"])

    def test_two_week_cache_denominator_skips_missing_readings_and_keeps_measured_zero(self):
        def dated(e, day):
            return dict(e, timestamp=datetime(2025, 12, day, 12).astimezone().isoformat())
        self.append(META, dated(context(), 10), dated(record("zero", value=u(50,50)), 20),
                    dated(record("unknown", value={"input_tokens":100}), 20))
        pair = self.server.insights.report(meter_date="2025-12-20")["comparison"]
        self.assertEqual((pair["current"]["requests"], pair["current"]["uncached_readings"], pair["current"]["average_uncached"]), (2,1,0))
        self.assertEqual(pair["previous"]["unmetered_sessions"], 1)
        self.assertIsNone(pair["previous"]["average_uncached"])
        self.assertEqual(pair["changes"], [])

    def test_only_new_bytes_read_late_pairing_and_rollbacks_equal_full_scan(self):
        self.append(META, context(), message("user", "a" * 150000), tc())
        store = self.server.insights
        first = store.report()
        key = first["sessions"][0]["source_id"]
        cache = store.cache[key]
        old_size = self.path.stat().st_size
        self.append(record(), tc(), event("compacted", {"compaction_response_id":"r2","replacement_history":[]}),
                    record("r2", value=u(3, 1)), tc(u(3,1), u(3,1)))
        opened = Path.open
        bytes_read = []
        class Reader:
            def __init__(self, stream):
                self.stream = stream
            def __enter__(self):
                return self
            def __exit__(self, *args):
                self.stream.close()
            def seek(self, offset):
                return self.stream.seek(offset)
            def read(self, count):
                value = self.stream.read(count)
                bytes_read.append(len(value))
                return value
            def readline(self, count):
                value = self.stream.readline(count)
                bytes_read.append(len(value))
                return value
        def counted(path, mode="r", *args, **kwargs):
            stream = opened(path, mode, *args, **kwargs)
            return Reader(stream) if mode == "rb" and path == self.path.resolve() else stream
        with patch.object(Path, "open", counted):
            update = store.report()
        self.assertIs(store.cache[key], cache)
        self.assertEqual(sum(bytes_read), self.path.stat().st_size - old_size + 512)
        self.assertEqual(update, Insights(store.store).report())
        self.assertEqual(store.report(meter_date="2026-01-01"), Insights(store.store).report(meter_date="2026-01-01"))
        self.assertEqual(update["model_usage"][0]["requests"], 1)
        self.assertEqual(update["sessions"][0]["latest_compaction"]["line"], 7)
        line = encoded([record("later", value=u(200))], crlf=True)
        with self.path.open("ab") as stream:
            stream.write(line[:-1])
        store.report()
        self.assertEqual(cache.tail.offset, self.path.stat().st_size - len(line) + 1)
        with self.path.open("ab") as stream:
            stream.write(line[-1:])
        self.assertEqual(store.report(), Insights(store.store).report())
        other = self.path.with_suffix(".tmp")
        other.write_bytes(encoded([META, context(), record("other", value=u(600)), tc(u(600), u(600))]))
        os.replace(other, self.path)
        self.assertEqual(store.report(), Insights(store.store).report())
        self.assertIsNot(store.cache[key], cache)

    def test_verified_prefix_changes_between_polls(self):
        prefix = encoded([META, context(), tc()])
        self.path.write_bytes(prefix)
        base = {"thread_id":META["payload"]["id"], "end_ordinal_exclusive":3, "end_byte_offset":len(prefix)}
        child = self.path.with_name("rollout-child.jsonl")
        child.write_bytes(encoded([event("session_meta", dict(META["payload"], history_base=base)), record("new")]))
        a = self.server.insights.report()
        self.assertFalse(a["sessions"][0]["partial"])
        self.path.write_bytes(b"x" * len(prefix))
        b = self.server.insights.report()
        self.assertTrue(b["sessions"][0]["partial"])
        self.assertIsNone(b["sessions"][0]["totals"])

    def test_search_paths_commands_errors_and_verified_line(self):
        path = r"C:\Users\中文 空格\project\deep\main.py"
        self.append(META, context(), message("user", "NEVER_INCLUDE_PROMPT"),
                    completed("FileChange", "f", changes={path:{"type":"update","move_path":"src/moved.py","content":"NEVER_INCLUDE_DIFF"}}),
                    completed("CommandExecution", "c", command=["fixture", "a" * 600, "long-command-match"],
                              stderr="failure details", exit_code=1),
                    completed("CommandExecution", "c2", command=["other"], aggregated_output="NEVER_INCLUDE_STDOUT"))
        hits = self.data("context_search", query="MAIN.py")
        hit = hits["entries"][0]
        self.assertEqual((hit["kind"], hit["line"], hit["excerpt"]), ("文件", 4, path))
        for query, kind in (("long-command-match","命令"),("failure details","报错"),("moved.py","文件")):
            self.assertEqual(self.data("context_search", query=query)["entries"][0]["kind"], kind)
        self.assertEqual(self.data("context_search", query="NEVER_INCLUDE")["count"], 0)
        self.assertEqual(self.data("context_search", query="main.py", start="2026-04-01")["count"], 0)
        snap = self.data("context_snapshot", source_id=hit["source_id"])
        args = dict(source_id=hit["source_id"], generation=snap["generation"], query="#4", anchor=hit["anchor"])
        self.assertEqual(self.data("context_activity", **args)["entries"][0]["paths"][0], path)
        replacement = self.path.with_suffix(".new")
        replacement.write_bytes(encoded([META, context(), message("user","other"),
                                          completed("FileChange","changed",changes={"other.py":{}})]))
        os.replace(replacement, self.path)
        args["generation"] = self.data("context_snapshot", source_id=hit["source_id"])["generation"]
        self.assertEqual(self.data("context_activity", **args)["kind"], "activity_stale")
        self.assertEqual(self.data("context_search", query="main.py")["count"], 0)

    def test_scoped_paginated_search_is_lazy_and_reuses_unchanged_logs(self):
        self.append(META, context(), *(completed("CommandExecution", str(i), command=["fixture", str(i)]) for i in range(23)))
        p = self.path.with_name("rollout-two.jsonl")
        p.write_bytes(encoded([event("session_meta", dict(META["payload"], id="other", session_id="other", cwd="elsewhere")),
                               completed("CommandExecution", "z", command=["fixture", "second"])]))
        r = self.data("context_insights")
        self.assertFalse(self.server.search.logs)
        source = next(proj["project_source_id"] for proj in r["projects"] if proj["cwd"] != "elsewhere")
        args = dict(query="fixture", project_source_id=source)
        first = self.data("context_search", **args)
        other = self.data("context_search", offset=first["next_offset"], **args)
        self.assertEqual(first["count"], 23)
        self.assertEqual(len({h["line"] for h in first["entries"] + other["entries"]}), 23)
        index = self.server.search.logs[source]
        before = index.tail.bytes_read
        self.assertEqual(self.data("context_search", query="fixture")["count"], 24)
        self.assertEqual(index.tail.bytes_read, before)
        self.append(completed("CommandExecution", "latest", command=["fixture", "next"]))
        self.assertEqual(self.data("context_search", **args)["count"], 24)
        self.assertEqual(index.tail.bytes_read, self.path.stat().st_size)
