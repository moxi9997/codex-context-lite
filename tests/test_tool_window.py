import tempfile
import unittest
from pathlib import Path

from cclite.insights import Insights
from cclite.live import LiveRollout, SessionStore
from cclite.parser import analyze
from cclite.residency import tool_residency
from tests.build_fixtures import META, context, event, record, tc, tool_window_events, u
from tests.test_live import encoded


class ToolWindowTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.path = self.home / "sessions" / "2026" / "01" / "01" / "rollout-fixture.jsonl"
        self.path.parent.mkdir(parents=True)

    def save(self, events):
        self.path.write_bytes(encoded(events, crlf=True))

    def test_residency_merges_verified_reinjections_keeps_distinct_calls(self):
        events = tool_window_events()
        # A second simultaneous copy in the replacement must not double-count a request.
        replacement = events[7]["payload"]["replacement_history"]
        replacement.append(dict(replacement[-1]))
        self.save(events)
        report = analyze(self.path)
        ranked = report["tool_residency"]
        self.assertEqual((ranked["outputs"], ranked["measured_requests"]), (3, 5))
        self.assertEqual([r["requests"] for r in ranked["top"]], [5, 3, 3])
        first = ranked["top"][0]
        self.assertEqual(first["token_requests_estimate"], 5 * first["size_estimate"])
        self.assertEqual((first["first"]["step"], first["last"]["step"]), (1, 5))
        last_item = report["items"][first["last"]["item_index"]]
        self.assertEqual((last_item["line"], last_item["original_output"]), (8, first["source_index"]))
        live = LiveRollout(self.path)
        self.assertIsNone(live.payload(view="activity")["report"]["tool_residency"])
        history = live.payload(view="history")["report"]
        self.assertEqual(history["items"], [])
        self.assertEqual(history["tool_residency"], ranked)
        with self.path.open("ab") as stream:
            stream.write(encoded([record("more", "b", u(500))]))
        self.assertEqual(live.payload(view="history")["report"]["tool_residency"]["top"][0]["requests"], 6)

    def test_residency_uses_snapshot_lines_and_stops_at_unknown_history(self):
        def result(index, line, end, size):
            return {"category":"tool", "index":index, "line":line, "end_line":end, "slot":None,
                    "label":"fixture", "estimate_tokens":size}
        def reading(step, line, snapshot, amount=20, compaction=False):
            return {"line":line, "context_line":snapshot, "step":step, "input_tokens":amount, "compaction":compaction}
        items = [result(0, 2, None, 4), result(1, 4, 5, 9), result(2, 8, None, 5)]
        requests = [reading(1, 3, 3), reading(2, 4, 4, compaction=True), reading(3, 6, 5),
                    reading(4, 8, 8, None), reading(5, 9, 8, 0), reading(6, 10, 9), reading(7, 11, 4)]
        rank = tool_residency(items, requests, [{"kind":"compaction", "line":7, "history_available":False}])
        self.assertEqual((rank["measured_requests"], rank["missing_histories"]), (4, 1))
        self.assertEqual([(r["source_index"], r["requests"], r["first"]["step"], r["last"]["step"])
                          for r in rank["top"]], [(0, 3, 1, 3), (1, 1, 7, 7), (2, 1, 6, 6)])
        empty = tool_residency(items, [], [])
        self.assertEqual((empty["measured_requests"], empty["top"]), (0, []))

    def test_residency_caps_the_wire_ranking_and_keeps_full_coverage(self):
        outputs = [event("response_item", {"type":"function_call_output", "call_id":str(i),
                                           "output":"long result" * (i + 1)}) for i in range(12)]
        self.save([META, context(), *outputs, record(), tc()])
        rank = analyze(self.path)["tool_residency"]
        self.assertEqual((rank["outputs"], len(rank["top"])), (12, 8))
        self.assertEqual([row["line"] for row in rank["top"]], list(range(14, 6, -1)))

    def test_trend_reaches_threshold_at_first_ordinary_request(self):
        self.save(tool_window_events())
        report = analyze(self.path)
        e = next(e for e in report["events"] if e["kind"] == "compaction")
        self.assertEqual(e["trend"], {"steps":[2, 3, 4], "stop":"threshold"})
        self.assertEqual([report["requests"][i-1]["input_tokens"] for i in e["trend"]["steps"]], [100, 550, 810])

    def test_trend_stops_at_window_model_missing_meter_and_another_compression(self):
        prefix = tool_window_events()[:10]
        variants = [
            ([context("b", "model-b")], "model"),
            ([record("new", "a", u(900)), tc(u(900), u(1850), 2000)], "window"),
            ([record("partial", "a", {"output_tokens":5})], "missing"),
            ([event("compacted", {"replacement_history":[]})], "compaction"),
        ]
        for tail, reason in variants:
            with self.subTest(reason):
                self.save(prefix + tail)
                ev = next(e for e in analyze(self.path)["events"] if e["kind"] == "compaction")
                self.assertEqual(ev["trend"], {"steps":[2], "stop":reason})
        self.save(prefix[:8])
        live = LiveRollout(self.path)
        first = live.payload()
        self.assertEqual(first["report"]["events"][0]["trend"]["steps"], [])
        with self.path.open("ab") as out:
            out.write(encoded(prefix[8:]))
        self.assertEqual(live.payload(first["revision"])["patch"]["events"][0]["trend"], {"steps":[2], "stop":"end"})

    def test_parallel_pending_calls_finish_individually_and_abort_removes_only_its_turn(self):
        logs = tool_window_events()
        active_a = event("response_item", {"type":"function_call","call_id":"a","turn_id":"a","name":"left"}, 25)
        finish_b = event("response_item", {"type":"function_call_output","call_id":"pending-a","output":"ok"}, 26)
        orphan = event("event_msg", {"type":"item_completed", "turn_id":"b", "item":{"type":"McpToolCall","id":"unrelated"}})
        self.save(logs + [active_a, orphan])
        live = LiveRollout(self.path)
        live.refresh()
        labels = lambda: [r["label"] for r in live.report["activity"]["pending_tools"]]
        self.assertEqual(len(labels()), 3)
        with self.path.open("ab") as out:
            out.write(encoded([finish_b, finish_b, event("event_msg", {"type":"turn_aborted","turn_id":"a"})]))
        live.refresh()
        self.assertEqual(labels(), ["check-files · fixture"])
        with self.path.open("ab") as out:
            out.write(encoded([event("event_msg", {"type":"task_complete","turn_id":"b"})]))
        live.refresh()
        self.assertFalse(labels())

    def test_aliases_structured_completion_before_raw_and_parallel_reused_ids(self):
        def structured(kind, turn, item):
            return event("event_msg", {"type":kind,"turn_id":turn,"item":{"id":item,"type":"CommandExecution"}})
        def raw(turn, call_id, item_id):
            return event("response_item", {"type":"function_call","turn_id":turn,"id":item_id,"call_id":call_id,"name":turn})
        events = [META, structured("item_started","a","one"), raw("a","shared","one"), raw("b","shared","two"),
                  structured("item_completed","a","one"), structured("item_completed","b","already"),raw("b","late","already")]
        self.save(events)
        self.assertEqual([r["label"] for r in analyze(self.path)["activity"]["pending_tools"]], ["b"])

    def test_visible_output_reinjection_identifies_original_and_matches_complete_text(self):
        self.save(tool_window_events())
        live = LiveRollout(self.path)
        report = live.payload()["report"]
        rows = {row["line"]:row for row in report["items"] if row["category"] == "tool"}
        self.assertEqual([rows[n]["call_line"] for n in (5,8,12,14)], [4,4,11,13])
        self.assertEqual(rows[8]["original_output"], rows[5]["index"])
        self.assertEqual(rows[12]["content_ref"], rows[5]["index"])
        self.assertEqual(rows[12]["preview"], rows[14]["preview"])
        self.assertNotEqual(rows[12]["content_ref"], rows[14].get("content_ref",rows[14]["index"]))
        self.assertEqual(rows[5]["end_line"], 8)
        for n in (8,12,14):
            self.assertIn("fixture", live.item_text(rows[n]["call_index"], live.generation)["text"])
        self.assertTrue(live.item_text(rows[8]["original_output"], live.generation)["text"].endswith("完整 A"))

    def test_unscoped_result_with_two_pending_calls_does_not_claim_either_origin(self):
        def call(turn):
            return event("response_item", {"type":"function_call", "turn_id":turn, "call_id":"shared",
                                          "name":turn, "arguments":turn + " arguments"})
        def output(text, turn=None):
            payload = {"type":"function_call_output", "call_id":"shared", "output":text}
            if turn:
                payload["turn_id"] = turn
            return event("response_item", payload)
        logs = [META, context("a"), call("a"), context("b"), call("b"), output("unspecified")]
        self.save(logs)
        report = analyze(self.path)
        self.assertEqual({r["turn_id"] for r in report["activity"]["pending_tools"]}, {"a", "b"})
        self.assertNotIn("call_index", report["items"][-1])
        self.save(logs + [output("second", "b"), output("different turn", "c")])
        report = analyze(self.path)
        self.assertEqual([r["turn_id"] for r in report["activity"]["pending_tools"]], ["a"])
        self.assertEqual(report["items"][-2]["call_line"], 5)
        self.assertNotIn("call_index", report["items"][-1])

    def test_per_request_model_usage_exact_ids_local_days_and_unknown_fields(self):
        logs = tool_window_events()
        later = record("late","a",{"output_tokens":0})
        later["payload"]["model"] = "served-model"
        later["timestamp"] = "2026-01-04T10:00:00Z"
        unknown = event("token_usage_record",{"response_id":"unowned","usage":{"output_tokens":7}})
        unknown["timestamp"] = later["timestamp"]
        compression = record("internal","a",u(9999))
        self.save(logs + [later, later, unknown, compression,
                          event("compacted", {"compaction_response_id":"internal","replacement_history":[]})])
        insights = Insights(SessionStore(self.home))
        scope = insights.report()
        rows = {r["model"]:r for r in scope["model_usage"]}
        a = rows["model-a"]
        self.assertEqual((a["requests"],a["uncached_input_tokens"],a["output_tokens"],a["peak_occupancy"]["input_tokens"]), (4,530,27,850))
        self.assertEqual((rows["model-b"]["requests"],rows["model-b"]["output_tokens"]), (1,30))
        self.assertEqual((rows[None]["output_tokens"],rows["served-model"]["output_tokens"]), (7,0))
        self.assertIsNone(rows["served-model"]["uncached_input_tokens"])
        self.assertIsNone(rows["served-model"]["peak_occupancy"])
        self.assertEqual(scope["model_usage"], scope["projects"][0]["model_usage"])
        dated = insights.report(meter_date=next(r["timestamp"][:10] for r in analyze(self.path)["requests"] if r["response_id"]=="late"))
        self.assertEqual({r["model"] for r in dated["model_usage"]}, {None, "served-model"})

    def test_unowned_usage_after_overlapping_turns_does_not_inherit_closed_turn_model(self):
        started = lambda turn: event("event_msg", {"type":"task_started", "turn_id":turn, "model_context_window":1000})
        logs = [META, started("a"), context("a", "alpha"), started("b"), context("b", "beta"),
                event("event_msg", {"type":"task_complete", "turn_id":"b"}),
                event("token_usage_record", {"response_id":"x", "usage":u(180)}),
                event("token_usage_record", {"response_id":"y", "usage":u(90), "model":"beta"})]
        self.save(logs)
        summary = Insights(SessionStore(self.home)).report()
        rows = {r["model"]:r for r in summary["model_usage"]}
        self.assertEqual(set(rows), {None, "beta"})
        self.assertEqual((rows[None]["uncached_input_tokens"], rows["beta"]["uncached_input_tokens"]), (140,50))
        self.assertFalse(rows["beta"]["known_windows"])
