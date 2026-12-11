import json
import random
import tempfile
import unittest
from pathlib import Path

from cclite.cli import terminal
from cclite.mcp import Server
from cclite.parser import analyze
from cclite.retries import PAGE_SIZE, retry_page, retry_states
from tests.build_fixtures import META, command_retry_events, context, event, message
from tests.test_live import encoded


class RetryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.path = self.home / "sessions" / "2026" / "01" / "01" / "rollout-retries.jsonl"
        self.path.parent.mkdir(parents=True)
        self.server = Server(self.home)

    def call(self, tool, **args):
        return self.server.call(tool, args, {"threadId":"thread-1"})["_meta"]["contextLite"]

    def test_cli_offline_and_native_exact_command_and_chronology(self):
        self.path.write_bytes(encoded(command_retry_events() + [message("user", "later")] * 205, crlf=True))
        report = analyze(self.path)
        source = next(r for bucket in ("older_history", "older_failures", "older_slow_tools")
                      for r in report["activity"][bucket] if r["line"] == 3)
        group = report["activity"]["retry_groups"][source["retry_group"]]
        expected = retry_page(group, 3)
        self.assertEqual([r["line"] for r in expected["entries"]], [12, 11, 10, 9])
        self.assertEqual([r["status"] for r in expected["entries"]], ["failed", "interrupted", "completed", "failed"])
        self.assertEqual((expected["count"], expected["successes"], expected["excluded"]), (4, 1, 2))
        self.assertEqual(expected["first_success"]["line"], 10)
        self.assertEqual(expected["latest"]["exit_code"], 4)
        self.assertEqual(retry_page(group, 12)["count"], 0)
        self.assertIn("失败与重试", terminal(report))
        snap = self.call("context_snapshot", view="activity")
        self.assertNotIn("retry_groups", snap["report"]["activity"])
        origin = next(r for r in self.call("context_activity", generation=snap["generation"], kind="failure")["entries"]
                      if r["line"] == 3)
        args = dict(generation=snap["generation"], retry_group=origin["retry_group"], retry_line=3)
        self.assertEqual(self.call("context_activity", **args), expected)
        for state, lines in (("succeeded", [9, 3]), ("unseen", [12]), ("retried", [])):
            result = self.call("context_activity", generation=snap["generation"], kind="failure", retry_state=state)
            self.assertEqual([r["line"] for r in result["entries"]], lines)
        for r in expected["entries"]:
            item, = self.call("context_activity", generation=snap["generation"], query="#" + str(r["line"]), anchor=r["anchor"])["entries"]
            self.assertEqual(r["exit_code"], item["exit_code"])
        self.assertEqual(self.call("context_activity", **dict(args, retry_group="wrong"))["kind"], "activity_stale")
        self.assertEqual(self.call("context_activity", **dict(args, generation="stale"))["kind"], "activity_stale")

    def test_legacy_long_commands_late_results_missing_fields_and_pagination(self):
        cmd = "probe " + "x" * 10000

        def call(key, command=cmd, name="exec_command", **args):
            return event("response_item", {"type":"function_call", "name":name, "call_id":key,
                         "arguments":json.dumps(dict(cmd=command, **args))})

        def output(key, code=None):
            return event("response_item", {"type":"function_call_output", "call_id":key,
                         "output":{"exit_code":code, "text":"visible"}})

        rows = [META, context(), call("a"), call("already-started"), output("a", 2), output("already-started", 0),
                call("other", cmd + "y"), output("other", 0), call("environment", login=False), output("environment", 0),
                call("unrelated", name="lookup"), output("unrelated", 0), call("unknown"), output("unknown"),
                call("later")]
        self.path.write_bytes(encoded(rows, True))
        snap = self.call("context_snapshot", view="activity")
        first, = self.call("context_activity", kind="failure", generation=snap["generation"])["entries"]
        args = dict(generation=snap["generation"], retry_group=first["retry_group"], retry_line=first["line"])
        page = self.call("context_activity", **args)
        self.assertEqual((page["count"], page["successes"], page["excluded"], page["latest"]["status"]), (1, 0, 1, None))
        self.assertEqual(first["retry_state"], "retried")
        with self.path.open("ab") as f:
            f.write(encoded([output("later", 0), output("later", 0)] +
                            [e for i in range(PAGE_SIZE) for e in (call(str(i)), output(str(i), 0))]))
            f.write(b'{"partial":')
        page = self.call("context_activity", **args)
        self.assertEqual((page["count"], page["successes"], page["first_success"]["result_line"]), (PAGE_SIZE + 2, PAGE_SIZE + 1, 16))
        self.assertEqual(len(page["entries"]), PAGE_SIZE)
        self.assertEqual([r["line"] for r in self.call("context_activity", **args, offset=PAGE_SIZE)["entries"]], [15, 13])
        self.path.write_bytes(encoded([META, context(), message("user", "replacement")]))
        self.assertEqual(self.call("context_activity", **args)["kind"], "activity_stale")

    def test_start_event_without_clocks_and_missing_cwd(self):
        def mark(key, typ, status=None):
            return event("event_msg", {"type":typ, "turn_id":"t1", "item":{"type":"CommandExecution", "id":key,
                         "command":["probe"], "status":status}})
        rows = [mark("earlier", "item_started"), mark("first", "item_completed", "failed"),
                mark("earlier", "item_completed", "completed"), mark("new", "item_started"), mark("new", "item_completed", "completed")]
        self.path.write_bytes(encoded([META, context(), *rows]))
        group, = analyze(self.path)["activity"]["retry_groups"].values()
        page = retry_page(group, 4)
        self.assertEqual((page["count"], page["successes"], page["latest"]["line"], page["excluded"]), (1, 0, 7, 1))
        self.path.write_bytes(encoded(rows))
        activity = analyze(self.path)["activity"]
        self.assertEqual(activity["retry_groups"], {})
        self.assertFalse(any("retry_group" in r for r in activity["entries"]))

    def test_recorded_start_supplies_missing_command_and_working_directory(self):
        workdir = r"D:\子项目\工作区"
        def start(key, cwd):
            return event("event_msg", {"type":"item_started", "turn_id":"t1", "item":{"type":"CommandExecution",
                         "id":key, "command":["probe", "args with spaces"], "cwd":cwd}})
        def finish(key, code):
            return event("event_msg", {"type":"item_completed", "turn_id":"t1", "item":{"type":"CommandExecution",
                         "id":key, "exit_code":code}})
        self.path.write_bytes(encoded([META, context(), start("bad", workdir), finish("bad", 1),
                                      start("other", "/different"), finish("other", 0), start("retry", workdir)]))
        snap = self.call("context_snapshot", view="activity")
        pending, = snap["report"]["activity"]["pending_tools"]
        self.assertFalse(any(key.startswith("_") for key in pending))
        with self.path.open("ab") as f:
            f.write(encoded([finish("retry", 0)]))
        origin, = self.call("context_activity", kind="failure", generation=snap["generation"])["entries"]
        self.assertEqual((origin["retry_cwd"], origin["retry_state"]), (workdir, "succeeded"))
        result = self.call("context_activity", generation=snap["generation"], retry_group=origin["retry_group"], retry_line=4)
        self.assertEqual([r["line"] for r in result["entries"]], [8])

    def test_fast_filter_states_match_the_detailed_query_with_disordered_clocks(self):
        rng = random.Random(126)
        group = []
        for line in range(1, 301):
            run = {"line":line, "result_line":line // 2, "status":rng.choice(("failed", "completed", "interrupted", None))}
            if rng.randrange(3): run["start_line"] = rng.randrange(line)
            if rng.randrange(3): run["start_ms"] = rng.randrange(900)
            if rng.randrange(3): run["end_ms"] = rng.randrange(1100)
            group.append(run)
        group.reverse()
        states = retry_states({"fixture":group})
        for line, state in states.items():
            detail = retry_page(group, line)
            self.assertEqual(state, "succeeded" if detail["successes"] else "retried" if detail["count"] else "unseen")
