import tempfile
import unittest
from pathlib import Path

from cclite.live import LiveRollout
from cclite.parser import analyze
from tests.build_fixtures import META, context, event, message, record, tc
from tests.test_live import encoded


def apply_packet(previous, packet):
    patch = packet["patch"]
    report = dict(previous, **{k: v for k, v in patch.items() if k != "arrays"})
    for key, diff in patch["arrays"].items():
        rows = previous[key][:diff["from"]] + diff["values"]
        for index, row in diff.get("changes", []):
            rows[index] = row
        report[key] = rows
    return report


class ProgressiveTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "中文 会话.jsonl"
        self.path.write_bytes(encoded([META, context(), record(), tc()], crlf=True))
        self.live = LiveRollout(self.path)

    def append(self, rows):
        with self.path.open("ab") as stream:
            stream.write(encoded(rows, crlf=True))

    def test_upgrades_deltas_and_replacement(self):
        feed = self.live.payload(view="activity")
        self.assertEqual(feed["report"]["requests"], [])
        self.assertEqual(feed["report"]["items"], [])
        self.assertEqual(feed["report"]["summary"]["requests"], 1)
        history = self.live.payload(feed["revision"], "history")
        self.assertEqual(history["kind"], "patch")
        self.assertNotIn("items", history["patch"]["arrays"])
        hydrated = apply_packet(feed["report"], history)
        self.assertEqual(hydrated, self.live.payload(view="history")["report"])
        browser = self.live.payload(history["revision"], "browser")
        self.assertEqual(set(browser["patch"]["arrays"]), {"items"})
        complete = apply_packet(hydrated, browser)
        self.append([message("user", "新增提问"), record("r2")])
        delta = self.live.payload(browser["revision"], "browser")
        self.assertEqual(apply_packet(complete, delta), self.live.payload(view="browser")["report"])
        self.assertNotIn("tools", delta["patch"])
        self.assertEqual(self.live.payload(delta["revision"], "browser")["kind"], "unchanged")
        self.path.write_bytes(encoded([META, context("replacement")]))
        reset = self.live.payload(delta["revision"], "activity")
        self.assertEqual(reset["kind"], "reset")
        self.assertNotEqual(reset["generation"], feed["generation"])

    def test_hundred_appends_and_filter_aware_unread_counts(self):
        self.append([message("user", "历史提问")])
        original = self.live.payload(view="activity")
        head = original["first_page"]["head_line"]
        self.append([message("assistant", "新活动 " + str(i)) for i in range(100)])
        delta = self.live.payload(original["revision"], "activity")
        self.assertEqual(len(delta["feed_delta"]["lines"]), 40)
        self.assertEqual(self.live.analyzer.activity.page(after_line=head)["newer_count"], 100)
        self.assertEqual(self.live.analyzer.activity.page("user", after_line=head)["newer_count"], 0)
        self.append([message("assistant", "最新")])
        single = self.live.payload(delta["revision"], "activity")
        self.assertEqual(len(single["feed_delta"]["changed"]), 1)

    def test_parallel_replay_without_meter_and_paging(self):
        def turn_message(turn, text):
            row = message("user", text)
            row["payload"]["turn_id"] = turn
            return row
        self.append([event("event_msg", {"type": "task_started", "turn_id": "t1"}),
                     context("other"), event("event_msg", {"type": "task_started", "turn_id": "other"}),
                     turn_message("other", "没有计量的提问"), message("assistant", "归属不明"),
                     event("response_item", {"type":"function_call", "turn_id":"other", "call_id":"a", "name":"cmd"}),
                     event("response_item", {"type":"function_call_output", "call_id":"a", "output":"Process exited with code 2\n失败"}),
                     event("compacted", {"turn_id":"other", "replacement_history":[]}),
                     event("event_msg", {"type":"turn_aborted", "turn_id":"other"})])
        self.append([turn_message("t1", str(i)) for i in range(100)])
        self.live.refresh()
        offline = analyze(self.path)
        for turn in ("t1", "other"):
            rows, cursor = [], 0
            while cursor is not None:
                page = self.live.replay_page(turn, cursor)
                rows.extend(page["entries"])
                cursor = page["next_line"]
            self.assertEqual(rows, offline["turn_replay"][turn])
            self.assertEqual([r["line"] for r in rows], sorted(r["line"] for r in rows))
            self.assertNotIn("归属不明", str(rows))
        other = offline["turn_replay"]["other"]
        self.assertFalse(any(r["kind"] == "request" for r in other))
        self.assertTrue(any("工具结果" in r["label"] for r in other))
        self.assertTrue(any("压缩" in r["label"] for r in other))
        self.assertTrue(any("中止" in r["label"] for r in other))
        self.assertEqual(next(t for t in offline["turns"] if t["turn_id"] == "other")["user_preview"], "没有计量的提问")

    def test_structured_completions_preserve_unmirrored_messages_and_raw_results(self):
        call = {"type":"function_call", "turn_id":"t1", "call_id":"call-x", "name":"demo"}
        result = {"type":"function_call_output", "turn_id":"t1", "call_id":"call-x", "output":"hello"}
        item = {"type":"DynamicToolCall", "id":"item-x", "tool":"demo", "status":"completed"}
        def completed(value):
            return event("event_msg", {"type":"item_completed", "turn_id":"t1", "call_id":"call-x", "item":value})
        self.append([message("assistant", "只在原始记录"), message("assistant", "镜像消息"),
                     completed({"type":"AgentMessage", "id":"m", "content":[{"text":"镜像消息"}]}),
                     event("response_item", call), completed(item), event("response_item", result)])
        rows = analyze(self.path)["turn_replay"]["t1"]
        self.assertEqual([r["detail"] for r in rows if r["kind"] == "model"], ["只在原始记录", "镜像消息"])
        self.assertEqual([r["kind"] for r in rows if "demo" in r["label"]], ["tool", "result"])
        self.assertEqual(next(r["detail"] for r in rows if r["kind"] == "result"), "hello")
