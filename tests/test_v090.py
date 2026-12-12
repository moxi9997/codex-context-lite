import io
import json
import os
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from cclite.burn import compute_burn_rate
from cclite.cli import main as cli_main
from cclite.config import estimate_cache_savings_usd, estimate_cost_usd, init_config, load_config
from cclite.insights import Insights
from cclite.live import SessionStore, view_report
from cclite.lookup import ActivitySearch
from cclite.mcp import Server
from cclite.notes import get_session_note, list_noted_sessions, save_session_note
from cclite.parser import analyze
from scripts.build_demo import build_demo
from tests.build_fixtures import context, event, record, tc, u


def _write_jsonl(path, lines):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(line, ensure_ascii=False) for line in lines) + "\n", encoding="utf-8")


class V090FeatureTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="cclite-v090-")
        self.root = Path(self.temp.name)
        self.home = self.root / "codex_home"
        self.cfg_path = self.root / "user_config.json"
        self.notes_path = self.root / "user_notes.json"
        day = self.home / "sessions" / "2026" / "12" / "13"
        self.rollout = day / "rollout-v090.jsonl"
        _write_jsonl(self.rollout, [
            {"timestamp": "2026-12-13T01:00:00.000Z", "type": "session_meta",
             "payload": {"id": "thr-v090", "session_id": "sess-v090", "cwd": "/Users/alice/app"}},
            event("turn_context", {"turn_id": "t1", "model": "gpt-5", "cwd": "/Users/alice/app"}, 1),
            event("response_item", {"type": "message", "role": "user",
                                    "content": [{"type": "input_text", "text": "排查缓存雪崩根因"}]}, 1),
            event("event_msg", {"type": "item_completed", "turn_id": "t1",
                                "item": {"type": "CommandExecution", "id": "c1", "command": "cat app.py",
                                         "cwd": "/Users/alice/app", "status": "completed", "exit_code": 0,
                                         "parsed_cmd": [{"type": "read", "path": "/Users/alice/app/app.py"}]}}, 2),
            event("event_msg", {"type": "item_completed", "turn_id": "t1",
                                "item": {"type": "FileChange", "id": "f1", "status": "completed",
                                         "changes": [{"path": "/Users/alice/app/app.py", "type": "update", "unified_diff": "@@ -1 +1 @@\n-old\n+new"}]}}, 3),
            record("r1", "t1", u(200_000, 180_000, 10_000)),
            tc(u(200_000, 180_000, 10_000), u(200_000, 180_000, 10_000), 400_000),
            event("event_msg", {"type": "task_complete", "turn_id": "t1"}, 6),
        ])

    def tearDown(self):
        self.temp.cleanup()

    def _env(self):
        return {
            "CODEX_HOME": str(self.home),
            "CODEX_CONTEXT_CONFIG": str(self.cfg_path),
            "CODEX_CONTEXT_NOTES": str(self.notes_path),
        }

    def test_config_pricing_and_burn_rate(self):
        res = init_config(self.cfg_path)
        self.assertTrue(res["created"])
        cfg = load_config(self.cfg_path, bypass_cache=True)
        self.assertEqual(cfg["currency"], "USD")
        self.assertIn("custom-model-example", cfg["pricing"])

        # Custom override pricing takes precedence
        c_custom = estimate_cost_usd(1_000_000, 1_000_000, 1_000_000, "custom-model-example", cfg["pricing"])
        self.assertAlmostEqual(c_custom, 1.5 + 0.15 + 8.0, places=4)
        s_custom = estimate_cache_savings_usd(1_000_000, "custom-model-example", cfg["pricing"])
        self.assertAlmostEqual(s_custom, 1.35, places=4)

        now = time.time()
        sessions = [{
            "modified": int(now * 1e9),
            "model": "gpt-5",
            "turns": 4,
            "totals": {"total_tokens": 1_000_000, "input_tokens": 900_000, "cached_input_tokens": 800_000, "output_tokens": 100_000},
        }]
        burn = compute_burn_rate(sessions, window_hours=5, now_sec=now, cfg=cfg)
        self.assertEqual(burn["sessions_count"], 1)
        self.assertGreater(burn["estimated_cost_usd"], 0)
        self.assertGreater(burn["estimated_cache_savings_usd"], 0)
        self.assertGreater(burn["tokens_per_min"], 0)

    def test_independent_notes_store_and_cli_mcp_integration(self):
        saved = save_session_note("thr-v090", starred=True, tags="perf, cache, perf", note="已定位根因", notes_path=self.notes_path)
        self.assertTrue(saved["ok"])
        self.assertEqual(saved["entry"]["tags"], ["perf", "cache"])
        self.assertEqual(get_session_note("thr-v090", self.notes_path)["note"], "已定位根因")
        self.assertEqual(len(list_noted_sessions(starred_only=True, tag="cache", notes_path=self.notes_path)), 1)

        with mock.patch.dict(os.environ, self._env()):
            ins = Insights(SessionStore(self.home)).report()
            self.assertIn("economy", ins)
            self.assertEqual(ins["sessions"][0]["note"]["starred"], True)
            self.assertGreater(ins["economy"]["cost_usd"], 0)

            # User prompt search in ActivitySearch
            searcher = ActivitySearch(SessionStore(self.home))
            hits = searcher.search("缓存雪崩", kind="user")
            self.assertEqual(hits["count"], 1)
            self.assertEqual(hits["entries"][0]["kind"], "提问")
            self.assertEqual(searcher.search("缓存雪崩", kind="command")["count"], 0)

            # File activity inspector summary in parser + excluded from activity-only live view
            rep = analyze(self.rollout)
            self.assertEqual(len(rep["file_activity"]), 1)
            self.assertEqual(rep["file_activity"][0]["name"], "app.py")
            self.assertEqual(rep["file_activity"][0]["reads"], 1)
            self.assertEqual(rep["file_activity"][0]["edits"], 1)
            self.assertEqual(view_report(rep, "activity")["file_activity"], [])

            # CLI subcommands: burn, note, notes, config, search --kind user
            for argv in (
                ["config", "init", "--force", "--json"],
                ["burn", "--hours", "5", "--json"],
                ["note", "thr-v090", "--star", "--tag", "v090", "--text", "CLI note", "--json"],
                ["notes", "--starred", "--json"],
                ["search", "缓存雪崩", "--kind", "user", "--json"],
            ):
                buf = io.StringIO()
                with redirect_stdout(buf):
                    code = cli_main(argv)
                self.assertEqual(code, 0, argv)
                self.assertTrue(json.loads(buf.getvalue()))

            # MCP app-only tools for notes & burn
            server = Server(self.home)
            n_res = server.call("context_note_save", {"session_key": "thr-v090", "starred": True, "tags": "mcp", "note": "via mcp"}, {})["_meta"]["contextLite"]
            self.assertEqual(n_res["kind"], "note_saved")
            l_res = server.call("context_notes_list", {"starred_only": True, "tag": "mcp"}, {})["_meta"]["contextLite"]
            self.assertEqual(len(l_res["entries"]), 1)
            b_res = server.call("context_burn", {"hours": 5}, {})["_meta"]["contextLite"]
            self.assertEqual(b_res["kind"], "burn")

    def test_build_demo_creates_offline_dual_mode_pages(self):
        out = self.root / "demo"
        res = build_demo(out)
        self.assertEqual(res["files"], ["index.html", "session.html", "insights.html"])
        for name in res["files"]:
            self.assertTrue((out / name).is_file())
        self.assertIn("id=\"langToggle\"", (out / "session.html").read_text(encoding="utf-8"))
        self.assertIn("id=\"insightsEconomy\"", (out / "insights.html").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
