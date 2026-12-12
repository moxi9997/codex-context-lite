import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from cclite.cli import main as cli_main
from cclite.fleet import FleetIndex, subagent_meta
from cclite.live import SessionStore
from cclite.mcp import Server
from tests.build_fixtures import context, event, record, tc, u


def _write_jsonl(path, lines):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(line, ensure_ascii=False) for line in lines) + "\n", encoding="utf-8")


class FleetAndOpsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="cclite-fleet-")
        self.home = Path(self.temp.name) / "home"
        day = self.home / "sessions" / "2026" / "12" / "13"
        root_meta = {"timestamp": "2026-12-13T01:00:00.000Z", "type": "session_meta",
                     "payload": {"id": "root-thread", "session_id": "sess-fleet", "cwd": "/Users/alice/repo"}}
        child_meta = {"timestamp": "2026-12-13T01:01:00.000Z", "type": "session_meta",
                      "payload": {"id": "child-1", "session_id": "sess-fleet", "cwd": "/Users/alice/repo",
                                  "source": {"subagent": {"thread_spawn": {
                                      "parent_thread_id": "root-thread",
                                      "agent_role": "researcher",
                                      "agent_nickname": "Scout",
                                  }}}}}
        grand_meta = {"timestamp": "2026-12-13T01:02:00.000Z", "type": "session_meta",
                      "payload": {"id": "grand-1", "session_id": "sess-fleet", "cwd": "/Users/alice/repo",
                                  "parent_thread_id": "child-1", "source": "subagent", "agent_role": "verifier"}}
        other_meta = {"timestamp": "2026-12-13T01:03:00.000Z", "type": "session_meta",
                      "payload": {"id": "other-thread", "session_id": "sess-other", "cwd": "/Users/alice/other"}}

        self.root_path = day / "rollout-root.jsonl"
        self.child_path = day / "rollout-child.jsonl"
        self.grand_path = day / "rollout-grand.jsonl"
        self.other_path = day / "rollout-other.jsonl"

        _write_jsonl(self.root_path, [
            root_meta,
            context("t1", "gpt-5"),
            event("response_item", {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "优化性能"}]}, 1),
            event("event_msg", {"type": "item_completed", "turn_id": "t1", "item": {"type": "CommandExecution", "id": "c1", "command": "pytest -q", "cwd": "/Users/alice/repo", "status": "failed", "exit_code": 1, "aggregated_output": "AssertionError: boom"}}, 2),
            record("r1", "t1", u(10_000, 8_000, 500)),
            tc(u(10_000, 8_000, 500), u(10_000, 8_000, 500), 100_000),
            event("event_msg", {"type": "task_complete", "turn_id": "t1"}, 6),
        ])
        _write_jsonl(self.child_path, [
            child_meta,
            context("ct1", "gpt-5-mini"),
            event("response_item", {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "扫描热点"}]}, 1),
            record("cr1", "ct1", u(4_000, 2_000, 300)),
            tc(u(4_000, 2_000, 300), u(4_000, 2_000, 300), 100_000),
        ])
        _write_jsonl(self.grand_path, [
            grand_meta,
            context("gt1", "gpt-5-mini"),
            record("gr1", "gt1", u(2_000, 1_000, 100)),
            tc(u(2_000, 1_000, 100), u(2_000, 1_000, 100), 100_000),
            event("event_msg", {"type": "task_complete", "turn_id": "gt1"}, 6),
        ])
        _write_jsonl(self.other_path, [
            other_meta,
            context("ot1", "gpt-5"),
            record("or1", "ot1", u(20_000, 18_000, 1_000)),
            tc(u(20_000, 18_000, 1_000), u(20_000, 18_000, 1_000), 200_000),
            event("event_msg", {"type": "task_complete", "turn_id": "ot1"}, 6),
        ])

    def tearDown(self):
        self.temp.cleanup()

    def _run_cli(self, *args):
        buf = io.StringIO()
        with mock.patch.dict(os.environ, {"CODEX_HOME": str(self.home)}):
            with redirect_stdout(buf):
                code = cli_main(list(args))
        return code, buf.getvalue()

    def test_subagent_meta_and_fleet_tree_from_root_or_child(self):
        self.assertEqual(subagent_meta({"source": {"subagent": {"thread_spawn": {
            "parent_thread_id": "p1", "agent_role": "coder", "agent_nickname": "Ada"}}}}), ("p1", "coder", "Ada"))
        self.assertEqual(subagent_meta({"source": {"subagent": "review"}, "parent_thread_id": "p2"}), ("p2", "review", None))

        store = SessionStore(self.home)
        fleet_idx = FleetIndex(store)
        row_root = next(r for r in store.sessions() if r["thread_id"] == "root-thread")
        row_grand = next(r for r in store.sessions() if r["thread_id"] == "grand-1")

        f_root = fleet_idx.build(row_root)
        self.assertEqual(f_root["member_count"], 3)
        self.assertEqual(f_root["subagent_count"], 2)
        self.assertEqual([m["thread_id"] for m in f_root["members"]], ["root-thread", "child-1", "grand-1"])
        self.assertEqual([m["depth"] for m in f_root["members"]], [0, 1, 2])
        self.assertEqual(f_root["members"][1]["role"], "Scout (researcher)")
        self.assertEqual(f_root["totals"]["total_tokens"], 16_900)
        self.assertEqual(f_root["totals"]["failures"], 1)

        # Building from a grandchild still walks up to root-thread
        f_grand = fleet_idx.build(row_grand)
        self.assertEqual(f_grand["root_thread_id"], "root-thread")
        self.assertTrue(f_grand["members"][2]["is_self"])
        self.assertFalse(f_grand["members"][0]["is_self"])

        # MCP server context_fleet returns the exact same tree
        server = Server(self.home)
        mcp_res = server.call("context_fleet", {}, {"threadId": "root-thread"})["_meta"]["contextLite"]
        self.assertEqual(mcp_res["kind"], "fleet")
        self.assertEqual(mcp_res["subagent_count"], 2)

    def test_operator_cli_subcommands_end_to_end(self):
        code, out = self._run_cli("status", "--session", str(self.root_path), "--json")
        self.assertEqual(code, 0)
        st = json.loads(out)
        self.assertEqual(st["model"], "gpt-5")
        self.assertEqual(st["subagents"], 2)
        self.assertEqual(st["failures"], 1)

        code, out = self._run_cli("status", "--session", str(self.root_path), "--redact")
        self.assertEqual(code, 0)
        self.assertIn("/Users/<user>/repo", out)
        self.assertNotIn("alice", out)

        code, plain = self._run_cli("statusline", "--session", str(self.root_path), "--format", "plain")
        self.assertEqual(code, 0)
        self.assertIn("codex 10.0%", plain)
        self.assertIn("sub:2", plain)

        code, tmux = self._run_cli("statusline", "--session", str(self.root_path), "--format", "tmux")
        self.assertEqual(code, 0)
        self.assertIn("#[fg=green]10.0%#[default]", tmux)

        code, doc = self._run_cli("doctor", "--session", str(self.root_path), "--json")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(doc)["method"], "heuristic")

        code, w = self._run_cli("watch", "--session", str(self.root_path), "--interval", "0.01", "--iterations", "2", "--json")
        self.assertEqual(code, 0)
        frames = [json.loads(line) for line in w.strip().splitlines()]
        self.assertEqual(len(frames), 2)
        self.assertTrue(frames[0]["changed"])
        self.assertFalse(frames[1]["changed"])

        code, srch = self._run_cli("search", "AssertionError", "--json")
        self.assertEqual(code, 0)
        hits = json.loads(srch)
        self.assertEqual(hits["count"], 1)
        self.assertIn("AssertionError", hits["entries"][0]["excerpt"])

        code, flt = self._run_cli("fleet", "--session", str(self.root_path))
        self.assertEqual(code, 0)
        self.assertIn("Scout (researcher)", flt)
        self.assertIn("子代理 2", flt)

        code, cmp_out = self._run_cli("compare", str(self.root_path), str(self.other_path), "--md", "--redact")
        self.assertEqual(code, 0)
        self.assertIn("# codex-context-lite · A/B 对照", cmp_out)
        self.assertNotIn("alice", cmp_out)

        with mock.patch("cclite.ops.check_update", return_value={"ok": True, "current_version": "0.8.0", "latest_version": "0.8.0", "has_update": False}):
            code, upd = self._run_cli("update", "--check", "--json")
        self.assertEqual(code, 0)
        self.assertTrue(json.loads(upd)["ok"])


if __name__ == "__main__":
    unittest.main()
