import tempfile
import unittest
from pathlib import Path

from cclite.activity import OFFLINE_LIMIT, PAGE_SIZE
from cclite.live import latest_window_crossing
from cclite.mcp import Server
from cclite.parser import analyze
from tests.build_fixtures import META, context, event, message, record, tc, u
from tests.test_live import encoded


def completed(kind, item_id, turn="t1", **fields):
    return event("event_msg", {
        "type": "item_completed", "turn_id": turn,
        "started_at_ms": 1767225600000, "completed_at_ms": 1767225602520,
        "item": {"type": kind, "id": item_id, **fields},
    }, 5)


class ActivityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="context-activity-")
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.path = self.home / "sessions" / "2026" / "01" / "01" / "rollout-feed.jsonl"
        self.path.parent.mkdir(parents=True)

    def write(self, *events):
        self.path.write_bytes(encoded([META, context(), *events], True))

    def test_structured_failures_are_counted_once_and_text_is_not_a_status(self):
        failure = completed("CommandExecution", "failed-command", command=["/bin/zsh", "-lc", "example --check"],
                            exit_code=2, status="failed", duration={"secs": 1, "nanos": 250000000},
                            aggregated_output="sample error\n" * 100)
        self.write(
            message("user", "再试一次"),
            completed("UserMessage", "user-id", content=[{"type": "text", "text": "再试一次"}]),
            event("response_item", {"type": "function_call", "name": "exec", "call_id": "wrap"}, 3),
            failure, failure,
            event("response_item", {"type": "function_call_output", "call_id": "wrap",
                                    "output": {"exit_code": 2}}, 6),
            completed("CommandExecution", "success", exit_code=0, status="completed",
                      aggregated_output="This output contains the word error"),
            completed("CommandExecution", "cancelled", exit_code=-1, status="cancelled"),
            completed("McpToolCall", "mcp-failure", server="example", tool="check",
                      result={"isError": True, "content": [{"type": "text", "text": "可见错误"}]}),
            completed("McpToolCall", "panel-read", server="context-lite", tool="context_snapshot",
                      status="failed", result={"isError": True, "_meta": {"secret": "MUST NOT APPEAR"}}),
            completed("Reasoning", "internal", raw_content=["MUST NOT APPEAR"]),
            tc(),
        )
        activity = analyze(self.path)["activity"]
        rows = activity["entries"]
        self.assertEqual(activity["failures"], 2)
        self.assertEqual(sum(row["kind"] == "user" for row in rows), 1)
        self.assertNotIn("context_snapshot", repr(rows))
        self.assertNotIn("MUST NOT APPEAR", repr(rows))
        command = next(row for row in rows if row["exit_code"] == 2)
        self.assertEqual(command["command"], "example --check")
        self.assertEqual(command["duration_ms"], 1250)
        self.assertLessEqual(len(command["preview"]), 320)

    def test_end_time_replaced_by_activity_while_another_turn_is_open(self):
        start = lambda turn: event("event_msg", {"type": "task_started", "turn_id": turn}, 1)
        finish = lambda turn: event("event_msg", {"type": "task_complete", "turn_id": turn,
                                                "completed_at": 1767225607}, 7)
        self.write(start("a"), start("b"), finish("a"), tc())
        running = analyze(self.path)["activity"]
        self.assertTrue(running["running"])
        self.assertIsNone(running["ended_at"])
        self.assertIsNotNone(running["last_activity_at"])
        self.write(start("a"), start("b"), finish("a"), finish("b"), tc())
        activity = analyze(self.path)["activity"]
        self.assertFalse(activity["running"])
        expected = next(row for row in activity["entries"] if row["label"] == "轮次结束")
        self.assertEqual(activity["ended_at"], expected["timestamp"])
        self.assertEqual(activity["end_kind"], "completed")

    def test_failures_follow_active_turns_and_then_the_last_completed_turn(self):
        def lifecycle(kind, turn):
            return event("event_msg", {"type": kind, "turn_id": turn})
        old = [lifecycle("task_started", "old"), completed("CommandExecution", "past", "old", exit_code=1),
               lifecycle("task_complete", "old")]
        running = old + [lifecycle("task_started", "a"), lifecycle("task_started", "b"),
                         completed("CommandExecution", "again", "a", exit_code=2)]
        self.write(*running)
        activity = analyze(self.path)["activity"]
        self.assertEqual(activity["failure_turns"], ["a", "b"])
        self.assertEqual((activity["turn_failures"], activity["failures"]), (1, 2))
        for tail in ([lifecycle("turn_aborted", "a")], [lifecycle("turn_aborted", "a"), lifecycle("task_complete", "b")]):
            self.write(*(running + tail))
            activity = analyze(self.path)["activity"]
            self.assertEqual(activity["failure_turns"], ["b"])
            self.assertEqual((activity["turn_failures"], activity["failures"]), (0, 2))

    def test_failures_sort_by_result_line_and_offline_preserves_newest_in_each_scope(self):
        def call(id):
            return event("response_item", {"type": "function_call", "call_id": id, "name": id, "turn_id": "t1"})
        def fail(id):
            return event("response_item", {"type": "function_call_output", "call_id": id, "turn_id": "t1",
                                           "output": {"exit_code": 2, "text": id}})
        self.write(call("slow"), call("fast"), fail("fast"), fail("slow"), fail("fast"),
                   context("other"), completed("CommandExecution", "other-failure", "other", exit_code=1),
                   context("t1"), *(message("user", "later") for _ in range(OFFLINE_LIMIT + 2)))
        server = Server(self.home)
        meta = {"threadId": "thread-1"}
        gen = server.call("context_snapshot", {}, meta)["_meta"]["contextLite"]["generation"]
        def failures(kind):
            return server.call("context_activity", {"generation": gen, "kind": kind}, meta)["_meta"]["contextLite"]["entries"]
        scoped, lifetime = failures("turn_failure"), failures("failure")
        self.assertEqual([row["label"] for row in scoped], ["slow", "fast"])
        self.assertEqual(lifetime[0]["turn_id"], "other")
        exported = analyze(self.path)["activity"]
        self.assertEqual((exported["turn_failures"], exported["failures"]), (2, 3))
        self.assertEqual([row["line"] for row in exported["older_failures"]], [lifetime[0]["line"], scoped[0]["line"]])
        self.assertFalse(any(row["status"] == "failed" for row in exported["entries"]))

    def test_command_error_and_changed_files_have_short_visible_subjects(self):
        self.write(completed("CommandExecution", "cmd", command=["/bin/zsh", "-lc", "FLAG=1 '/dir with spaces/tool' check"],
                             aggregated_output="starting\nsuccess\nfatal: synthetic failure\n", exit_code=1),
                   completed("CommandExecution", "win", command=[r"C:\Program Files\工具\test.exe", "arg"], exit_code=0),
                   completed("FileChange", "files", changes={r"C:\项目\一.txt": {}, "/d/two.py": {}, "/d/three.md": {}}))
        files, windows, command = analyze(self.path)["activity"]["entries"]
        self.assertIn("一.txt、two.py 等 3 个文件", files["label"])
        self.assertEqual(windows["label"], "命令执行 · test.exe")
        self.assertEqual(command["label"], "命令执行 · tool")
        self.assertEqual(command["preview"], "fatal: synthetic failure")

    def test_legacy_call_result_updates_row_across_live_polls(self):
        self.write(
            event("response_item", {"type": "function_call", "name": "example", "call_id": "legacy",
                                    "arguments": '{"cmd":"example --legacy"}'}, 3),
            record(), tc(),
        )
        server = Server(self.home)
        meta = {"threadId": "thread-1"}
        first = server.call("context_snapshot", {}, meta)["_meta"]["contextLite"]
        generation = first["generation"]
        args = {"generation": generation, "kind": "tool"}
        entries = server.call("context_activity", args, meta)["_meta"]["contextLite"]["entries"]
        self.assertEqual(entries[0]["command"], "example --legacy")
        with self.path.open("ab") as stream:
            failure = event("response_item", {"type": "function_call_output", "call_id": "legacy",
                            "output": {"exit_code": 1, "text": "fixture error"}}, 6)
            stream.write(encoded([failure, failure]))
        changed = server.call("context_snapshot", {"since": first["revision"]}, meta)["_meta"]["contextLite"]
        self.assertEqual(changed["patch"]["activity"]["failures"], 1)
        self.assertNotEqual(changed["patch"]["activity"]["last_activity_at"],
                            first["report"]["activity"]["last_activity_at"])
        rows = server.call("context_activity", dict(args, kind="failure", query="fixture ERROR"), meta)["_meta"]["contextLite"]["entries"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["line"], entries[0]["line"])

    def test_activity_pagination_filters_full_log_with_private_bounded_results(self):
        self.write(*(completed("CommandExecution", "tool-" + str(i), exit_code=i % 2,
                                command=["fixture-command", str(i)]) for i in range(OFFLINE_LIMIT + 3)))
        server = Server(self.home)
        meta = {"threadId": "thread-1"}
        first = server.call("context_snapshot", {}, meta)["_meta"]["contextLite"]
        self.assertNotIn("entries", first["report"]["activity"])
        args = {"generation": first["generation"], "kind": "tool"}
        response = server.call("context_activity", args, meta)
        page = response["_meta"]["contextLite"]
        older = server.call("context_activity", dict(args, before_line=page["next_before_line"]), meta)["_meta"]["contextLite"]
        self.assertEqual(len(page["entries"]), PAGE_SIZE)
        self.assertGreater(page["entries"][-1]["line"], older["entries"][0]["line"])
        self.assertEqual(page["count"], OFFLINE_LIMIT + 3)
        self.assertNotIn("fixture-command", repr(response["content"]))
        exact = server.call("context_activity", dict(args, query="#3"), meta)["_meta"]["contextLite"]
        self.assertEqual([row["line"] for row in exact["entries"]], [3])
        stale = server.call("context_activity", dict(args, generation="expired"), meta)["_meta"]["contextLite"]
        self.assertEqual(stale["kind"], "activity_stale")
        self.assertEqual(len(analyze(self.path)["activity"]["entries"]), OFFLINE_LIMIT)

    def test_file_history_and_compound_programs_span_the_entire_session(self):
        path = r"C:\项目 dir\子目录\测试.txt"
        read = completed("CommandExecution", "read", command=["cmd", "/c", "rg needle | sort"],
                         cwd=r"C:\项目 dir", parsed_cmd=[{"type":"read", "path":r"子目录\测试.txt", "cmd":"rg needle"},
                         {"type":"unknown", "cmd":"sort"}, {"type":"read", "path":path, "cmd":"rg needle"}],
                         exit_code=0, aggregated_output="结果短预览")
        edit = completed("FileChange", "edit", changes={path: {"type":"update", "unified_diff":"@@ -1 +1 @@\n-a\n+b\n" + "x"*500,
                                                                  "move_path":r"C:\项目 dir\新.txt"}}, status="failed")
        for field in ("started_at_ms", "completed_at_ms"):
            del read["payload"][field]
        self.write(read, read, edit, *(message("user", "later") for _ in range(OFFLINE_LIMIT+2)))
        server = Server(self.home)
        meta = {"threadId":"thread-1"}
        snap = server.call("context_snapshot", {"view":"activity"}, meta)["_meta"]["contextLite"]
        def fetch(**args):
            return server.call("context_activity", dict(generation=snap["generation"], **args), meta)["_meta"]["contextLite"]
        self.assertNotIn("older_history", snap["report"]["activity"])
        self.assertEqual([(r["name"], r["count"]) for r in fetch(group="program")["entries"]], [("rg", 1), ("sort", 1)])
        file_group = fetch(group="file", query="测试")["entries"]
        self.assertEqual(file_group, [{"name":path, "count":2, "failures":1}])
        changes, opened = fetch(kind="tool", group="file", subject=path)["entries"]
        self.assertEqual(changes["files"][path], ["移出"])
        self.assertEqual(opened["files"][path], ["读取"])
        self.assertEqual(opened["result_excerpt"], "结果短预览")
        self.assertEqual(changes["status"], "failed")
        self.assertLessEqual(len(changes["patches"][path]), 320)
        self.assertEqual(fetch(query="#" + str(opened["line"]), anchor=opened["anchor"])["entries"][0], opened)
        self.assertEqual(fetch(group="program", subject="r", kind="tool")["count"], 0)
        log = analyze(self.path)["activity"]
        self.assertIn(opened, log["older_history"])
        all_rows = sum((log[k] for k in ("entries", "older_slow_tools", "older_failures", "older_history")), [])
        self.assertEqual(len({r["line"] for r in all_rows}), len(all_rows))
        self.assertEqual([r for r in all_rows if r["line"] == opened["line"]], [opened])
        insights = server.call("context_insights", {}, {})["_meta"]["contextLite"]
        self.assertEqual(insights["sessions"][0]["programs"]["rg"], {"calls":1, "failed":0, "line":3})
        self.assertEqual(insights["tool_calls"], 0)

    def test_open_baseline_counts_delayed_results_and_survives_echoes(self):
        def call(key):
            return event("response_item", {"type":"function_call", "turn_id":"t1", "call_id":key, "name":"exec",
                                          "arguments":'{"cmd":"example"}'})
        def failed(key):
            return event("response_item", {"type":"function_call_output", "turn_id":"t1", "call_id":key,
                                          "output":{"exit_code":1, "text":"error"}})
        self.write(call("old"), failed("old"), call("pending"), tc(u(50), u(50), 100))
        server, meta = Server(self.home), {"threadId":"thread-1"}
        def api(name, args):
            return server.call(name, args, meta)["_meta"]["contextLite"]
        first = api("context_snapshot", {"view":"activity"})
        baseline = {"opened_generation":first["generation"], "opened_line":first["report"]["summary"]["lines"]}
        self.assertEqual(api("context_snapshot", baseline)["observation"]["failures"], 0)
        with self.path.open("ab") as stream:
            stream.write(encoded([failed("pending"), failed("pending"), tc(u(80), u(130), 100), tc(u(95), u(225), 100)]))
        obs = api("context_snapshot", baseline)["observation"]
        self.assertEqual((obs["failures"], obs["crossing"]["input_tokens"]), (1, 80))
        new = api("context_activity", {"generation":first["generation"], "kind":"failure", "failed_after":baseline["opened_line"]})
        self.assertEqual(new["count"], 1)
        self.assertLessEqual(new["entries"][0]["line"], baseline["opened_line"])
        self.assertGreater(new["entries"][0]["updated_line"], baseline["opened_line"])
        with self.path.open("ab") as stream:
            stream.write(encoded([completed("CommandExecution", "pending", exit_code=1, command=["example"])]))
        echoed = api("context_snapshot", baseline)
        self.assertEqual(echoed["observation"]["failures"], 1)
        self.assertEqual(echoed["report"]["activity"]["failures"], 2)
        self.write(completed("CommandExecution", "other", exit_code=2))
        self.assertNotIn("observation", api("context_snapshot", baseline))

    def test_threshold_needs_comparable_readings_and_rearms_after_a_drop(self):
        def reading(line, size, window=100, model="a", compact=False):
            return dict(line=line, step=line, input_tokens=size, window=window, model=model,
                        compaction=compact, turn_id="t", timestamp=None, response_id=str(line))
        self.assertIsNone(latest_window_crossing([reading(1, 90), reading(2, 95)]))
        self.assertIsNone(latest_window_crossing([reading(1, 70), reading(2, 95, model="b")]))
        self.assertIsNone(latest_window_crossing([reading(1, 70), reading(2, 89, window=105)]))
        self.assertIsNone(latest_window_crossing([reading(1, 70), reading(2, None), reading(3, 85)]))
        self.assertIsNone(latest_window_crossing([reading(1, 70), reading(2, 80, compact=True), reading(3, 85)]))
        self.assertEqual(latest_window_crossing([reading(i, n) for i,n in enumerate((70,80,90,75,83,85), 1)])["step"], 5)

    def test_legacy_patch_paths_and_unconfirmed_outcome(self):
        self.write(event("response_item", {"type":"custom_tool_call", "name":"apply_patch", "call_id":"patch",
                    "input":"*** Begin Patch\r\n*** Update File: 旧.txt\r\n*** Move to: 新.txt\r\n@@\r\n-a\r\n+b\r\n*** End Patch"}))
        row = analyze(self.path)["activity"]["entries"][0]
        self.assertEqual(row["files"][r"C:\Users\测试 用户\项目\新.txt"], ["移入"])
        self.assertIn("+b", row["patches"][r"C:\Users\测试 用户\项目\旧.txt"])
        self.assertIsNone(row["status"])

    def test_mirrored_failure_with_different_ids_does_not_hide_a_later_execution(self):
        def raw(key):
            return [event("response_item", {"type":"function_call", "name":"exec", "call_id":key, "arguments":{"cmd":"git status"}}),
                    event("response_item", {"type":"function_call_output", "call_id":key, "output":{"exit_code":2}})]
        self.write(*raw("first"))
        server, meta = Server(self.home), {"threadId":"thread-1"}
        first = server.call("context_snapshot", {}, meta)["_meta"]["contextLite"]
        baseline = {"opened_line":first["report"]["summary"]["lines"], "opened_generation":first["generation"]}
        with self.path.open("ab") as stream:
            stream.write(encoded([completed("CommandExecution", "internal-id", command=["git","status"], exit_code=2)]))
        mirror = server.call("context_snapshot", baseline, meta)["_meta"]["contextLite"]
        self.assertEqual((mirror["report"]["activity"]["failures"], mirror["observation"]["failures"]), (1, 0))
        with self.path.open("ab") as stream:
            stream.write(encoded(raw("later")))
        later = server.call("context_snapshot", baseline, meta)["_meta"]["contextLite"]
        self.assertEqual((later["report"]["activity"]["failures"], later["observation"]["failures"]), (2, 1))
        args = {"generation":first["generation"], "group":"program", "subject":"git"}
        all_rows = server.call("context_activity", args, meta)["_meta"]["contextLite"]["entries"]
        measured = server.call("context_activity", dict(args, command_records=True), meta)["_meta"]["contextLite"]
        self.assertEqual((len(all_rows), measured["count"]), (2, 1))


if __name__ == "__main__":
    unittest.main()
