import json
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from cclite.comparison import test_runner as identify_runner
from cclite.insights import Insights
from cclite.live import SessionStore, view_report
from cclite.parser import analyze
from tests.build_fixtures import META, event, message
from tests.test_live import encoded


class ExplorationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.day = self.home / "sessions" / "2020" / "05" / "03"
        self.day.mkdir(parents=True)
        self.noon = datetime(2020, 5, 3, 12).astimezone()

    def run_event(self, name, command, result, first, last):
        item = {"type": "CommandExecution", "id": name, "command": command}
        if result is not None:
            item["exit_code"] = result
        else:
            item["status"] = "completed"
        payload = {"type": "item_completed", "turn_id": "t", "item": item}
        if first is not None:
            payload.update(started_at_ms=int(self.noon.timestamp() * 1000) + first,
                           completed_at_ms=int(self.noon.timestamp() * 1000) + last)
        return event("event_msg", payload)

    def write_log(self, key, cwd, events):
        path = self.day / ("rollout-" + key + ".jsonl")
        records = [event("session_meta", dict(META["payload"], id=key, session_id=key, cwd=cwd)),
                   event("turn_context", {"turn_id": "t", "model": "fixture", "cwd": cwd}), *events]
        path.write_bytes(encoded([dict(r, timestamp=self.noon.isoformat()) for r in records], crlf=True))
        return path

    def test_cross_chat_evidence_preserves_command_identity_coverage_and_dates(self):
        command = ["python3", "-m", "unittest", "private_test_target"]
        failed = self.run_event("fail", command, 1, 0, 100)
        parallel = self.run_event("parallel", command, 0, 20, 120)
        recovered = self.run_event("ok", command, 0, 150, 200)
        complete = event("event_msg", {"type":"task_complete", "turn_id":"t", "duration_ms":1200})
        path = self.write_log("a", "/workspace/A", [failed, failed, parallel, recovered, complete])
        self.write_log("b", r"C:\work\B", [self.run_event("unknown", command, None, None, None)])
        store = Insights(SessionStore(self.home))
        results = store.report()
        by_dir = {r["cwd"]: r["task"] for r in results["sessions"]}
        a, b = by_dir["/workspace/A"], by_dir[r"C:\work\B"]
        self.assertEqual(set(a["tests"]), set(b["tests"]))
        self.assertNotIn("private_test_target", json.dumps(results))
        self.assertEqual((a["commands"], a["identified"], a["retries"], a["timed_turns"], a["duration_ms"]), (3, 3, 1, 1, 1200))
        key = next(iter(a["tests"]))
        self.assertEqual((a["tests"][key]["status"], a["tests"][key]["line"]), ("completed", 6))
        self.assertIsNone(b["tests"][key]["status"])
        tomorrow = self.noon + timedelta(days=1)
        new = dict(self.run_event("another", ["python3", "-m", "unittest", "other"], 1, None, None), timestamp=tomorrow.isoformat())
        with path.open("ab") as stream:
            stream.write(encoded([new]))
        today = store.report(meter_date=self.noon.date().isoformat())
        after = store.report(meter_date=tomorrow.date().isoformat())
        self.assertEqual(next(r["task"] for r in today["sessions"] if r["cwd"] == "/workspace/A"), a)
        self.assertNotIn(key, after["sessions"][0]["task"]["tests"])
        self.assertEqual(after["sessions"][0]["task"]["timed_turns"], 0)
        self.assertEqual(len(a["tests"]), 1)

    def test_uncertain_and_overlapping_failures_do_not_make_a_streak(self):
        command = ["pytest", "-q"]
        fail = lambda key, a, b: self.run_event(key, command, 1, a, b)
        rows = [fail("one", 0, 50), fail("overlaps", 10, 60), fail("unplaced", None, None)]
        path = self.write_log("trace", "/project", rows)
        self.assertIsNone(analyze(path)["failure_streak"])
        metrics = Insights(SessionStore(self.home)).report()["sessions"][0]["task"]
        self.assertEqual((metrics["retries"], metrics["uncertain_retries"]), (0, 1))
        rows += [self.run_event("reset", command, 0, 70, 100), fail("begin", 110, 150), fail("end", 150, 190)]
        path = self.write_log("trace", "/project", rows + [message("user", "later")] * 210)
        report = analyze(path)
        streak = report["failure_streak"]
        self.assertEqual((streak["count"], streak["first"]["line"], streak["last"]["line"]), (2, 7, 8))
        anchors = {r["line"]: r["anchor"] for group in ("older_slow_tools", "older_failures", "older_history", "entries")
                   for r in report["activity"][group] if r.get("anchor")}
        for failure in report["failure_points"]:
            self.assertEqual(anchors[failure["line"]], failure["anchor"])
        for span in report["tool_intervals"]:
            self.assertEqual(anchors[span["line"]], span["anchor"])
        self.assertEqual(view_report(report, "activity")["failure_points"], [])
        self.assertIsNone(view_report(report, "activity")["failure_streak"])
        self.assertEqual(view_report(report, "history")["failure_streak"], streak)

    def test_only_direct_test_invocations_are_recognized(self):
        self.assertEqual(identify_runner(["/bin/zsh", "-lc", "python3 -B scripts/selftest.py"]), "selftest.py")
        self.assertEqual(identify_runner([r"C:\Python\py.exe", "-3", "-m", "unittest"]), "unittest")
        self.assertEqual(identify_runner(["./gradlew", "--offline", ":app:testDebugUnitTest"]), "Gradle test")
        for command in ("pytest -q && echo ok", ["pytest", "--collect-only"], ["echo", "pytest"], ["cargo", "build"]):
            self.assertIsNone(identify_runner(command))
