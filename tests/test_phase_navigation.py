"""Check source coordinates, time bounds and evidence used by the five diagnostics."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from cclite.insights import Insights
from cclite.live import SessionStore, view_report
from cclite.parser import Analyzer
from cclite.residency import tool_residency
from tests.build_fixtures import META, context, event, record, tc, u
from tests.test_activity import completed
from tests.test_live import encoded


class PhaseNavigationTests(unittest.TestCase):
    def test_log_coordinates_and_duplicate_timing_upgrade(self):
        meter = Analyzer(Path("sample.jsonl"))
        def add(line, row):
            meter.line = line
            meter.consume(row)
        add(1, context())
        reason = completed("Reasoning", "same", text="private_reasoning_canary")
        reason["payload"].pop("started_at_ms", None)
        add(3, reason)
        before = meter.snapshot()
        reason["payload"].update(started_at_ms=100, completed_at_ms=150)
        add(4, reason)
        add(5, reason)
        reason["payload"]["turn_id"] = "parallel"
        reason["payload"]["completed_at_ms"] = 90
        add(6, reason)
        add(7, completed("AgentMessage", "visible", text="private_body_canary"))
        view = view_report(meter.snapshot(), "history")
        self.assertIsNone(view["log_rows"][1])
        self.assertEqual(view["log_types"][view["log_rows"][3][0]], "event_msg.item_completed.Reasoning")
        phases = view["phase_intervals"]
        self.assertEqual([(r["lane"], r["line"]) for r in phases], [("reasoning",4),("reasoning",6),("reply",7)])
        self.assertEqual(phases[0]["end_ms"] - phases[0]["start_ms"], 50)
        self.assertIsNone(phases[1]["start_ms"])
        self.assertEqual(before["phase_intervals"][0]["line"], 3)
        for field in ("phase_intervals","log_rows","log_types"):
            self.assertNotIn("canary",json.dumps(view[field]))
            self.assertEqual(view_report(view, "activity")[field], [])

    def test_residency_intervals_are_disjoint_and_keep_origins_separate(self):
        def item(index, line, end, source=None):
            row = dict(index=index, category="tool", line=line, end_line=end, estimate_tokens=25,
                       label="read", slot=None)
            if source is not None:
                row["original_output"] = source
            return row
        items = [item(0,1,4),item(1,2,None),item(2,6,None,0),item(3,6,None,0)]
        requests = [dict(step=n, line=n, compaction=False, input_tokens=100) for n in range(1,10)]
        out = tool_residency(items,requests,[{"line":8,"kind":"compaction","history_available":False}])
        self.assertEqual({r[0]:r[4] for r in out["sources"]}, {0:[[0,3],[5,7]],1:[[1,7]]})
        self.assertEqual(next(r["requests"] for r in out["top"] if r["source_index"] == 0), 5)

    def test_scoped_manual_phase_payload_deduplicates_and_contains_no_arguments(self):
        with TemporaryDirectory() as tmp:
            home = Path(tmp)
            directory = home / "sessions" / "2020" / "01" / "01"
            directory.mkdir(parents=True)
            cmd = ["unknown-runner", "--private-command-arg"]
            first = completed("CommandExecution", "one", command=cmd, exit_code=1)
            first["payload"].update(started_at_ms=1000, completed_at_ms=1100)
            second = completed("CommandExecution", "two", command=cmd, exit_code=0)
            second["payload"].update(started_at_ms=1200, completed_at_ms=1400)
            reply = completed("AgentMessage", "reply", text="private_text")
            reply["payload"].update(started_at_ms=1577880000000, completed_at_ms=1577880001000, content_token_count=0)
            usage = u(100)
            events = [META, context(), first, first, record("rid",value=usage), tc(usage,usage), second, reply, reply]
            path = directory / "rollout-one.jsonl"
            path.write_bytes(encoded([dict(r,timestamp="2020-01-01T12:00:00Z") for r in events]))
            insights = Insights(SessionStore(home))
            report = insights.report()
            session = report["sessions"][0]
            self.assertNotIn("phase_points", session)
            source = session["source_id"]
            rows = insights.report(phase_source=source)["points"]
            self.assertEqual(rows, insights.report(include_phases=True)["sessions"][0]["phase_points"])
            commands = [r for r in rows if r[2] == "command"]
            self.assertEqual([(r[0],r[3],r[5],r[7]) for r in commands], [(3,"命令执行",1,None),(7,"命令执行",0,3)])
            self.assertEqual(len([r for r in rows if r[2]=="request"]),1)
            self.assertEqual([r[3:] for r in rows if r[2]=="reply"],[[0,1000]])
            self.assertNotIn("private",json.dumps(rows))
            self.assertEqual(insights.report(meter_date="2019-01-01",phase_source=source)["points"],[])
            with self.assertRaises(ValueError):
                insights.report(phase_source="unknown")


if __name__ == "__main__":
    unittest.main()
