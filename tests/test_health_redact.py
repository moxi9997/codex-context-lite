import io
import json
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from cclite import __version__
from cclite.cli import main as cli_main
from cclite.health import compute_health
from cclite.live import view_report
from cclite.parser import analyze
from cclite.redact import redact_text
from cclite.report import render_html

FIXTURES = Path(__file__).resolve().parent / "fixtures"


class RedactTests(unittest.TestCase):
    def test_masks_paths_emails_tokens_and_keys_across_platforms(self):
        sample = (
            "mac=/Users/alice/work linux=/home/bob/repo win=C:\\Users\\Carol\\proj "
            "win2=D:/Users/Dave/app mail=dev.user@example.com "
            "auth=Bearer eyJhbGciOiJIUzI1NiJ9.abcdef123456 "
            "key=sk-proj-1234567890abcdef gh=ghp_1234567890abcdef1234 "
            "cfg api_key=my_super_secret_val total_tokens=123456"
        )
        redacted = redact_text(sample)
        self.assertIn("/Users/<user>/work", redacted)
        self.assertIn("/home/<user>/repo", redacted)
        self.assertIn("C:\\Users\\<user>\\proj", redacted)
        self.assertIn("D:/Users/<user>/app", redacted)
        self.assertIn("mail=<redacted-email>", redacted)
        self.assertIn("Bearer <redacted>", redacted)
        self.assertIn("key=<redacted-key>", redacted)
        self.assertIn("gh=<redacted-key>", redacted)
        self.assertIn("api_key=<redacted>", redacted)
        self.assertIn("total_tokens=123456", redacted)
        for secret in ("alice", "bob", "Carol", "Dave", "dev.user@example.com", "sk-proj-", "ghp_", "my_super_secret_val"):
            self.assertNotIn(secret, redacted)


class HealthDoctorTests(unittest.TestCase):
    def test_empty_and_unmeasured_session_does_not_crash(self):
        health = compute_health({}, [], None, None, [], [], [], activity_failures=0)
        self.assertEqual(health["method"], "heuristic")
        self.assertEqual(health["score"], 100)
        self.assertEqual(health["grade"], "A")
        self.assertEqual(len(health["dimensions"]), 5)
        self.assertFalse(health["dimensions"][0]["measured"])
        self.assertIn("/compact", health["smart_compact_cmd"])

    def test_penalizes_window_pressure_cache_drops_residency_failures_and_repeated_reads(self):
        summary = {
            "cache_hit_rate": 0.40,
            "current_input": 92_000,
            "current_window": 100_000,
            "output_speed": {"tokens_per_second": 20.0, "samples": 3},
        }
        requests = [
            {"step": 1, "line": 10, "context_line": 10, "compaction": False, "model": "gpt-5", "window": 100_000,
             "input_tokens": 50_000, "usage": {"cached_input_tokens": 45_000}},
            {"step": 2, "line": 20, "context_line": 20, "compaction": False, "model": "gpt-5", "window": 100_000,
             "input_tokens": 92_000, "usage": {"cached_input_tokens": 10_000}},
        ]
        residency = {
            "top": [{
                "source_index": 3, "line": 12, "tool": "exec", "size_estimate": 22_000,
                "requests": 10, "token_requests_estimate": 220_000,
                "first": {"step": 1, "item_index": 3}, "last": {"step": 2, "item_index": 3},
            }]
        }
        streak = {"count": 4, "first": {"line": 11}, "last": {"line": 19, "anchor": "a1"}}
        activity_rows = [
            {"line": 5, "status": "completed", "files": {"/Users/alice/app/main.py": ["读取"]}},
            {"line": 6, "status": "completed", "files": {"/Users/alice/app/main.py": ["读取"]}},
            {"line": 7, "status": "completed", "files": {"/Users/alice/app/main.py": ["读取"]}},
            {"line": 8, "status": "completed", "files": {"/Users/alice/app/utils.py": ["修改"]}},
        ]
        turns = [{"turn_id": "t1", "user_preview": "修复缓存跌落问题", "ttft_ms": 18_000}]
        health = compute_health(summary, requests, residency, streak, activity_rows, turns, [], activity_failures=6)
        self.assertLess(health["score"], 55)
        self.assertEqual(health["grade"], "D")
        ids = {f["id"] for f in health["findings"]}
        self.assertEqual(ids, {"window_pressure", "cache_drops", "tool_residency", "command_failures", "repeated_reads"})
        self.assertIn("utils.py", health["smart_compact_cmd"])
        self.assertIn("修复缓存跌落问题", health["smart_compact_cmd"])
        self.assertNotIn("/Users/alice", health["smart_compact_cmd"])

    def test_analyze_live_view_cli_doctor_redact_and_html_markers(self):
        report = analyze(FIXTURES / "compaction.jsonl")
        self.assertIn("health", report)
        self.assertEqual(report["health"]["method"], "heuristic")
        self.assertIsNone(view_report(report, "activity")["health"])
        self.assertIsNotNone(view_report(report, "history")["health"])

        buf = io.StringIO()
        with redirect_stdout(buf):
            code = cli_main(["--session", str(FIXTURES / "compaction.jsonl"), "--doctor", "--json"])
        self.assertEqual(code, 0)
        parsed = json.loads(buf.getvalue())
        self.assertEqual(parsed["method"], "heuristic")

        buf = io.StringIO()
        with redirect_stdout(buf):
            code = cli_main(["--session", str(FIXTURES / "compaction.jsonl"), "--doctor", "--md", "--redact"])
        self.assertEqual(code, 0)
        md = buf.getvalue()
        self.assertIn("# codex-context-lite · 会话体检", md)
        self.assertIn("/compact", md)
        self.assertNotIn("/Users/jjianfeng", md)

        html = render_html(report)
        self.assertIn(f'data-version="{__version__}"', html)
        for marker in ('id="healthCard"', 'id="timelineHud"', 'id="shortcutsDialog"', 'id="redactedExportDialog"', 'id="exportMd"'):
            self.assertIn(marker, html)


if __name__ == "__main__":
    unittest.main()
