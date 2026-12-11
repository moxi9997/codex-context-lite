import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cclite.cli import insights_text, markdown, terminal
from cclite.insights import Insights
from cclite.live import LiveRollout, SessionStore
from cclite.parser import analyze
from tests.build_fixtures import META, ROOT, context, event, message, timed_reply
from tests.test_live import encoded


class ReplySpeedTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name)
        day = self.home / "sessions" / "2026" / "01" / "01"
        day.mkdir(parents=True)
        self.path = day / "rollout-speed.jsonl"
        self.start = 1767225600000

    def test_content_rate_ignores_tool_and_reasoning_usage_and_weights_by_duration(self):
        report = analyze(ROOT / "output-speed.jsonl")
        speed = report["summary"]["output_speed"]
        self.assertEqual((speed["samples"], speed["content_tokens"], speed["duration_ms"]), (2, 300, 5000))
        self.assertEqual((speed["tokens_per_second"], speed["latest"]["tokens_per_second"]), (60, 50))
        self.assertEqual(report["summary"]["totals"]["output_tokens"], 20)
        rows = report["activity"]["entries"]
        self.assertEqual([r["output_speed"]["tokens_per_second"] for r in rows if "output_speed" in r], [50, 100])
        self.assertIn("60.0 tok/s", terminal(report))
        self.assertIn("50.0 tok/s", markdown(report))

    def test_missing_invalid_and_zero_metering_are_distinct(self):
        start = self.start
        rows = [META, context(), message("assistant","unmetered text")]
        for i, params in enumerate([(None,start,start+10), (-1,start,start+10), (True,start,start+10),
                                    (8.5,start,start+10), (8,start,None), (8,True,start),
                                    (8,start,start), (8,start,start-1), (8,start,10**100)]):
            rows.append(timed_reply(str(i), *params))
        for kind in ("UserMessage", "Reasoning", "CommandExecution"):
            row = timed_reply(kind, 8888, start, start+100)
            row["payload"]["item"]["type"] = kind
            rows.append(row)
        self.path.write_bytes(encoded(rows))
        speed = analyze(self.path)["summary"]["output_speed"]
        self.assertEqual((speed["samples"], speed["tokens_per_second"], speed["latest"]), (0,None,None))
        empty = timed_reply(None, 0, start, start+1000)
        self.path.write_bytes(encoded(rows + [empty, empty]))
        speed = analyze(self.path)["summary"]["output_speed"]
        self.assertEqual((speed["samples"], speed["tokens_per_second"]), (1,0))

    def test_incremental_completion_replay_and_out_of_order_messages(self):
        start = self.start
        first = timed_reply("same", None, start+1000, start+2000)
        self.path.write_bytes(encoded([META, context(), first]))
        live = LiveRollout(self.path)
        initial = live.payload()
        self.assertIsNone(initial["report"]["summary"]["output_speed"]["latest"])
        update = timed_reply("same", 45, start+1000, start+2000)
        tail = encoded([update], crlf=True)
        with self.path.open("ab") as dest:
            dest.write(tail[:-2])
        partial = live.payload(initial["revision"])
        self.assertIsNone(live.report["summary"]["output_speed"]["latest"])
        with self.path.open("ab") as dest:
            dest.write(tail[-2:] + encoded([update, timed_reply("earlier", 10, start, start+500)]))
        patch = live.payload(partial["revision"])
        speed = patch["patch"]["summary"]["output_speed"]
        self.assertEqual((speed["samples"],speed["latest"]["tokens_per_second"]), (2,45))
        self.assertAlmostEqual(speed["tokens_per_second"], 55/1.5)
        self.assertEqual(speed, analyze(self.path)["summary"]["output_speed"])
        rows = live.analyzer.activity.page(kind="model")["entries"]
        self.assertEqual(len(rows), 2)
        self.assertEqual(next(r["output_speed"]["content_tokens"] for r in rows if r["line"]==3), 45)
        self.assertEqual(live.payload(patch["revision"])["kind"], "unchanged")

    def test_model_and_local_completion_day_follow_each_reply(self):
        local = datetime(2026, 1, 2, 12).astimezone()
        day = int(local.timestamp() * 1000)
        next_day = int((local + timedelta(days=1)).timestamp() * 1000)
        a = timed_reply("shared", 30, day, day+1000, "a")
        b = timed_reply("shared", 60, day, day+2000, "b")
        later = timed_reply("late", 210, next_day, next_day+3000, "a")
        # Appending yesterday's measurement tomorrow still belongs to its completion day.
        a["timestamp"] = (local + timedelta(days=1)).astimezone(timezone.utc).isoformat()
        started = lambda turn: event("event_msg", {"type":"task_started", "turn_id":turn})
        unknown = timed_reply("unassigned", 20, day, day+100, None)
        self.path.write_bytes(encoded([META, started("a"), context("a","alpha"), started("b"), context("b","beta"),
                                       a, b, a, later, unknown]))
        store = Insights(SessionStore(self.home))
        whole = store.report()
        models = {r["model"]:r for r in whole["model_usage"]}
        self.assertEqual(models["alpha"]["output_speed"]["tokens_per_second"], 60)
        self.assertEqual(models["beta"]["output_speed"]["tokens_per_second"], 30)
        self.assertEqual(models[None]["output_speed"]["tokens_per_second"], 200)
        self.assertEqual((models["alpha"]["requests"], models["alpha"]["output_tokens"]), (0,None))
        self.assertEqual(models["alpha"]["output_speed"], next(r for r in whole["projects"][0]["model_usage"] if r["model"]=="alpha")["output_speed"])
        on_day = store.report(meter_date=local.date().isoformat())
        on_day_alpha = next(r for r in on_day["model_usage"] if r["model"]=="alpha")
        self.assertEqual((on_day_alpha["output_speed"]["samples"], on_day_alpha["output_speed"]["tokens_per_second"]), (1,30))
        self.assertIn("60.0 tok/s", insights_text(whole, True))
