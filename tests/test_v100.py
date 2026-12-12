import hashlib
import io
import json
import os
import subprocess
import tempfile
import unittest
import zipfile
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from cclite.cli import main as cli_main
from cclite.coldstart import extract_schema_servers, tool_server_name
from cclite.insights import Insights
from cclite.live import SessionStore, view_report
from cclite.parser import analyze
from cclite.report import render_html
from cclite.updater import sync_codex_plugin
from tests.build_fixtures import event, record, tc, u


def _write_jsonl(path, lines):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(line, ensure_ascii=False) for line in lines) + "\n", encoding="utf-8")


class V100FeatureTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="cclite-v100-")
        self.root = Path(self.temp.name)
        self.home = self.root / "home"
        self.cfg = self.root / "config.json"
        self.notes = self.root / "notes.json"
        day = self.home / "sessions" / "2026" / "12" / "13"
        self.main_rollout = day / "rollout-main.jsonl"
        self.sub_rollout = day / "rollout-sub.jsonl"
        self.tmp_rollout = day / "rollout-tmp.jsonl"

        schemas = [
            {"name": "exec_command", "description": "run shell"},
            {"name": "mcp__github__list_prs", "description": "A" * 400},
            {"name": "mcp__unused_heavy__big_tool", "description": "B" * 2400},
        ]
        _write_jsonl(self.main_rollout, [
            {"timestamp": "2026-12-13T02:00:00.000Z", "type": "session_meta",
             "payload": {"id": "thr-main", "session_id": "sess-main", "cwd": "/Users/alice/app",
                         "base_instructions": {"text": "Base prompt " * 80}}},
            event("turn_context", {"turn_id": "t1", "model": "gpt-5", "cwd": "/Users/alice/app", "effort": "high"}, 1),
            event("response_item", {"type": "additional_tools", "tools": schemas}, 1),
            event("response_item", {"type": "function_call", "name": "mcp__github__list_prs", "call_id": "call1", "arguments": "{}"}, 2),
            event("response_item", {"type": "function_call_output", "call_id": "call1", "output": "ok"}, 3),
            record("r1", "t1", u(90_000, 10_000, 2_000, reasoning=1_600)),
            tc(u(90_000, 10_000, 2_000, reasoning=1_600), u(90_000, 10_000, 2_000, reasoning=1_600), 100_000),
            event("event_msg", {"type": "task_complete", "turn_id": "t1"}, 6),
        ])
        _write_jsonl(self.sub_rollout, [
            {"timestamp": "2026-12-13T02:01:00.000Z", "type": "session_meta",
             "payload": {"id": "thr-sub", "session_id": "sess-main", "cwd": "/Users/alice/app",
                         "parent_thread_id": "thr-main", "source": "subagent", "agent_role": "auditor"}},
            event("turn_context", {"turn_id": "st1", "model": "gpt-5-mini", "cwd": "/Users/alice/app"}, 1),
            record("sr1", "st1", u(5_000, 3_000, 200, reasoning=50)),
            tc(u(5_000, 3_000, 200, reasoning=50), u(5_000, 3_000, 200, reasoning=50), 100_000),
        ])
        _write_jsonl(self.tmp_rollout, [
            {"timestamp": "2026-12-13T02:02:00.000Z", "type": "session_meta",
             "payload": {"id": "thr-tmp", "session_id": "sess-tmp", "cwd": "/tmp/scratch-ignored"}},
            event("turn_context", {"turn_id": "xt1", "model": "gpt-5", "cwd": "/tmp/scratch-ignored"}, 1),
            record("xr1", "xt1", u(5_000, 4_000, 100, reasoning=10)),
            tc(u(5_000, 4_000, 100, reasoning=10), u(5_000, 4_000, 100, reasoning=10), 100_000),
        ])

    def tearDown(self):
        self.temp.cleanup()

    def test_cold_start_mcp_and_reasoning_analytics(self):
        self.assertEqual(tool_server_name("mcp__github__list_prs"), "github")
        self.assertEqual(tool_server_name("exec_command"), "builtin")
        srv_map = extract_schema_servers([{"name": "mcp__a__t1", "d": "x" * 100}, {"name": "exec", "d": "y"}])
        self.assertIn("a", srv_map)
        self.assertIn("builtin", srv_map)

        rep = analyze(self.main_rollout)
        cs = rep["cold_start"]
        self.assertEqual(cs["first_step"], 1)
        self.assertEqual(cs["unused_mcp_count"], 1)
        by_srv = {s["server"]: s for s in cs["mcp_servers"]}
        self.assertTrue(by_srv["unused_heavy"]["unused"])
        self.assertFalse(by_srv["github"]["unused"])
        self.assertEqual(by_srv["github"]["calls"], 1)

        rs = rep["reasoning"]
        self.assertTrue(rs["measured"])
        self.assertAlmostEqual(rs["reasoning_ratio"], 0.8, places=3)
        self.assertEqual(rs["efforts"], ["high"])
        self.assertEqual(rs["heavy_turns_count"], 1)

        self.assertIsNone(view_report(rep, "activity")["cold_start"])
        self.assertIsNone(view_report(rep, "activity")["reasoning"])

        html = render_html(rep)
        self.assertIn('id="coldStartCard"', html)
        self.assertIn('id="reasoningCard"', html)

    def test_ignore_workspaces_project_costs_offline_fleet_and_check_cli(self):
        self.cfg.write_text(json.dumps({"ignore_workspaces": ["scratch-ignored"]}), encoding="utf-8")
        env = {"CODEX_HOME": str(self.home), "CODEX_CONTEXT_CONFIG": str(self.cfg), "CODEX_CONTEXT_NOTES": str(self.notes)}
        with mock.patch.dict(os.environ, env):
            ins = Insights(SessionStore(self.home)).report()
            self.assertEqual(len(ins["sessions"]), 1)
            self.assertEqual(ins["projects"][0]["cwd"], "/Users/alice/app")
            self.assertGreater(ins["projects"][0]["ref_cost_usd"], 0)
            self.assertGreater(ins["model_usage"][0]["ref_cost_usd"], 0)

            # Offline HTML auto-embeds subagent fleet
            html_out = self.root / "offline-fleet.html"
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = cli_main(["--session", str(self.main_rollout), "--html", str(html_out)])
            self.assertEqual(code, 0)
            html_text = html_out.read_text(encoding="utf-8")
            self.assertIn("thr-sub", html_text)
            self.assertIn("auditor", html_text)

            # Quality gate CLI `check`: failing thresholds return exit code 2
            buf = io.StringIO()
            with redirect_stdout(buf):
                fail_code = cli_main(["check", "--session", str(self.main_rollout),
                                      "--max-occupancy", "80", "--min-cache", "50",
                                      "--max-reasoning-ratio", "0.70", "--json"])
            self.assertEqual(fail_code, 2)
            res = json.loads(buf.getvalue())
            self.assertFalse(res["ok"])
            self.assertEqual(len(res["checks"]), 3)
            self.assertTrue(all(not c["passed"] for c in res["checks"]))

            # Passing thresholds return exit code 0
            buf = io.StringIO()
            with redirect_stdout(buf):
                pass_code = cli_main(["check", "--session", str(self.main_rollout),
                                      "--max-occupancy", "95", "--max-failures", "0", "--json"])
            self.assertEqual(pass_code, 0)
            self.assertTrue(json.loads(buf.getvalue())["ok"])

    def test_friction_recommendations_and_cross_session_mcp_skills(self):
        friction_rollout = self.home / "sessions" / "2026" / "12" / "13" / "rollout-friction.jsonl"
        schemas = [
            {"name": "mcp__github__list_prs", "description": "A" * 400},
            {"name": "mcp__heavy_unused__dump", "description": "B" * 3000},
        ]
        _write_jsonl(friction_rollout, [
            {"timestamp": "2026-12-13T03:00:00.000Z", "type": "session_meta",
             "payload": {"id": "thr-fric", "session_id": "sess-fric", "cwd": "/Users/alice/app"}},
            event("turn_context", {"turn_id": "f1", "model": "gpt-5", "cwd": "/Users/alice/app", "effort": "high"}, 1),
            event("response_item", {"type": "additional_tools", "tools": schemas}, 1),
            event("response_item", {"type": "message", "role": "user",
                                    "content": [{"type": "input_text", "text": "<skills_instructions>use context-report</skills_instructions>"}]}, 2),
            event("response_item", {"type": "function_call", "name": "exec_command", "call_id": "fc1",
                                    "arguments": json.dumps({"cmd": "cat skills/context-report/SKILL.md"})}, 3),
            event("response_item", {"type": "function_call_output", "call_id": "fc1",
                                    "output": "Exit code: 0\nOutput:\nok"}, 4),
            event("response_item", {"type": "function_call", "name": "exec_command", "call_id": "fc2",
                                    "arguments": json.dumps({"cmd": "rm /etc/hosts"})}, 5),
            event("response_item", {"type": "function_call_output", "call_id": "fc2",
                                    "output": "Exit code: 1\nOutput:\nPermission denied in sandbox"}, 40),
            event("response_item", {"type": "function_call", "name": "mcp__github__list_prs", "call_id": "fc3", "arguments": "{}"}, 41),
            event("response_item", {"type": "function_call_output", "call_id": "fc3", "output": "ok"}, 42),
            record("fr1", "f1", u(90_000, 10_000, 2_000, reasoning=1_600)),
            tc(u(90_000, 10_000, 2_000, reasoning=1_600), u(90_000, 10_000, 2_000, reasoning=1_600), 100_000),
            event("event_msg", {"type": "turn_aborted", "turn_id": "f1"}, 45),
        ])
        rep = analyze(friction_rollout)
        fr = rep["friction"]
        self.assertEqual(fr["aborted_turns"], 1)
        self.assertEqual(fr["sandbox_or_approval_errors"], 1)
        self.assertEqual(fr["long_wait_tools"], 1)
        self.assertGreaterEqual(fr["total_events"], 3)
        self.assertIsNone(view_report(rep, "activity")["friction"])

        finding_ids = {f["id"] for f in rep["health"]["findings"]}
        self.assertIn("sandbox_friction", finding_ids)
        recs = "\n".join(rep["health"]["recommendations"])
        self.assertIn("精简 MCP", recs)
        self.assertIn("调节思考深度", recs)
        self.assertIn("减少审批/长等待摩擦", recs)

        # Doctor CLI text prints optimization playbook
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = cli_main(["doctor", "--session", str(friction_rollout)])
        self.assertEqual(code, 0)
        self.assertIn("省钱与提速建议", buf.getvalue())

        # Cross-session Insights aggregates MCP & Skills
        env = {"CODEX_HOME": str(self.home), "CODEX_CONTEXT_CONFIG": str(self.cfg), "CODEX_CONTEXT_NOTES": str(self.notes)}
        with mock.patch.dict(os.environ, env):
            ins = Insights(SessionStore(self.home)).report()
        by_srv = {m["server"]: m for m in ins["mcp_ranking"]}
        self.assertIn("github", by_srv)
        self.assertEqual(by_srv["github"]["calls"], 2)
        self.assertIn("heavy_unused", by_srv)
        self.assertEqual(by_srv["heavy_unused"]["unused_sessions"], 1)
        skills = ins["skills_summary"]
        self.assertGreaterEqual(skills["injected_sessions"], 1)
        self.assertGreaterEqual(skills["total_injections"], 1)
        read_names = {s["name"] for s in skills["skills_read"]}
        self.assertIn("context-report", read_names)

    def test_sync_codex_plugin_verification_and_cli(self):
        # Build a valid synthetic marketplace ZIP
        buf_zip = io.BytesIO()
        with zipfile.ZipFile(buf_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("codex-context-lite-marketplace/.codex-plugin/plugin.json", json.dumps({"version": "1.0.0"}))
            zf.writestr("codex-context-lite-marketplace/README.txt", "ok")
        zip_bytes = buf_zip.getvalue()
        zip_sha = hashlib.sha256(zip_bytes).hexdigest()

        manifest = {
            "version": "1.0.0",
            "tag": "v1.0.0",
            "repo": "moxi9997/codex-context-lite",
            "macos_zip_url": "https://github.com/moxi9997/codex-context-lite/releases/download/v1.0.0/macos.zip",
            "macos_zip_sha256": zip_sha,
            "windows_zip_url": "https://github.com/moxi9997/codex-context-lite/releases/download/v1.0.0/windows.zip",
            "windows_zip_sha256": zip_sha,
        }
        manifest_bytes = json.dumps(manifest).encode("utf-8")

        def ok_fetcher(url, **_kw):
            if url.endswith("manifest.json"):
                return manifest_bytes
            return zip_bytes

        # 1. Dry-run succeeds
        install_dir = self.root / "install-target"
        dry = sync_codex_plugin(dry_run=True, install_dir=install_dir, fetcher=ok_fetcher)
        self.assertTrue(dry["ok"])
        self.assertTrue(dry["dry_run"])
        self.assertEqual(dry["version"], "1.0.0")

        # 2. Tampered ZIP fails SHA-256 check
        def bad_fetcher(url, **_kw):
            if url.endswith("manifest.json"):
                return manifest_bytes
            return zip_bytes + b"tampered"
        bad = sync_codex_plugin(dry_run=True, install_dir=install_dir, fetcher=bad_fetcher)
        self.assertFalse(bad["ok"])
        self.assertIn("SHA-256", bad["error"])

        # 3. Refuses installing inside CODEX_HOME
        with mock.patch.dict(os.environ, {"CODEX_HOME": str(self.home)}):
            inside = sync_codex_plugin(dry_run=True, install_dir=self.home / "bad-dir", fetcher=ok_fetcher)
        self.assertFalse(inside["ok"])
        self.assertIn("CODEX_HOME", inside["error"])

        # 4. Full sync extracts marketplace & runs codex plugin commands
        cmds = []
        def fake_runner(cmd, **_kw):
            cmds.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, b"ok", b"")

        res = sync_codex_plugin(install_dir=install_dir, fetcher=ok_fetcher, runner=fake_runner)
        self.assertTrue(res["ok"])
        self.assertTrue(res["synced"])
        self.assertTrue((install_dir / "codex-context-lite-marketplace" / ".codex-plugin" / "plugin.json").is_file())
        self.assertEqual(len(cmds), 2)
        self.assertIn("marketplace", cmds[0])
        self.assertIn("codex-context-lite@codex-context-lite-local", cmds[1])

        # 5. CLI `update --sync-codex --dry-run --json` routes to sync_codex_plugin
        with mock.patch("cclite.ops.sync_codex_plugin", return_value=dry) as mocked_sync:
            out = io.StringIO()
            with redirect_stdout(out):
                code = cli_main(["update", "--sync-codex", "--dry-run", "--json"])
            self.assertEqual(code, 0)
            mocked_sync.assert_called_once_with(platform=None, install_dir=None, dry_run=True)
            self.assertTrue(json.loads(out.getvalue())["dry_run"])


if __name__ == "__main__":
    unittest.main()
