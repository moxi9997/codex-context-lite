import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from cclite import cli
from cclite.parser import analyze
from cclite.report import write_snippet
from cclite.snippet import build_snippet


FIXTURES = Path(__file__).parent / "fixtures"
COMPARISON = FIXTURES / "compaction-comparison.jsonl"


class SnippetTests(unittest.TestCase):
    def test_selected_request_keeps_distinct_snapshot_record_and_meter(self):
        r = analyze(COMPARISON)
        clip = build_snippet(r, target=3, base=1, bounds=(3, 4))
        self.assertEqual((clip["first"], clip["last"], clip["target"], clip["base"]), (3, 4, 3, 1))
        self.assertEqual([row["step"] for row in clip["rows"]], [1, 3, 4])
        a, b, last = clip["rows"]
        self.assertEqual((a["input"], a["window"], b["input"], b["window"]), (400, 1000, 520, 2000))
        self.assertEqual((b["line"], b["snapshot"], b["meter"]), (13, 9, 9))
        self.assertEqual([row["model"] for row in (a,b,last)], [1,2,1])
        self.assertIn([4, 11, 0], clip["events"])

    def test_zero_missing_negative_offsets_and_reversed_comparison(self):
        r = analyze(COMPARISON)
        r["requests"][0].update(timestamp="2026-12-09T01:00:00.123999+08:00", window=None)
        r["requests"][1].update(timestamp="2026-12-08T17:00:01.000Z", model=None)
        r["requests"][2].update(timestamp=None, usage={"cached_input_tokens": 0.0, "reasoning_output_tokens": 1.25})
        clip = build_snippet(r, target=1, base=3, bounds=(2,2))
        a, middle, b = clip["rows"]
        self.assertEqual([row["ms"] for row in clip["rows"]], [-877,0,None])
        self.assertIsNone(a["window"])
        self.assertIsNone(middle["model"])
        self.assertEqual(b["cached"], 0)
        self.assertIsNone(b["output"])
        self.assertIsNone(b["reasoning"])
        self.assertEqual((clip["target"],clip["base"]), (1,3))

    def test_only_allowlisted_fields_survive_anywhere_in_the_file(self):
        report = analyze(COMPARISON)
        secret = "PRIVATE_CANARY_</script>_用户"
        report.update(path=secret, meta={"cwd":secret, "base_instructions":secret},
                      items=[{"text":secret}], activity={"command":secret}, prompt_input={"items":[secret]})
        report["events"].append({"step":3, "line":99, "kind":secret, "description":secret})
        for r in report["requests"]:
            r.update(model=secret, timestamp="2026-01-01T00:00:00Z", response_id=secret, turn_id=secret, window=secret)
            r["usage"].update(output_tokens=secret, reasoning_output_tokens=True, extra=secret)
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "片段 中文.html"
            clip = write_snippet(report,out)
            raw = out.read_bytes()
            self.assertNotIn(b"PRIVATE_CANARY",raw)
            self.assertNotIn(b"2026-01-01",raw)
            self.assertNotIn(b"reportData",raw)
            self.assertNotIn(b"\r",raw)
            payload = raw.decode("utf-8").split('id="snippetData" type="application/json">',1)[1].split('</script>',1)[0]
            self.assertEqual(json.loads(payload), clip)
            def numeric_tree(value):
                if isinstance(value,dict):
                    return all(numeric_tree(v) for v in value.values())
                if isinstance(value,list):
                    return all(numeric_tree(v) for v in value)
                return value is None or type(value) in (int,bool)
            self.assertTrue(numeric_tree(clip))
            self.assertTrue(all(r["window"] is None and r["output"] is None and r["reasoning"] is None for r in clip["rows"]))

    def test_default_bounds_and_anchors(self):
        r = analyze(COMPARISON)
        r["requests"] = [dict(r["requests"][0],step=i) for i in range(1,102)]
        clip = build_snippet(r)
        self.assertEqual((clip["target"],clip["base"],clip["first"],clip["last"]), (101,100,42,101))
        clip = build_snippet(r,target=1)
        self.assertEqual((clip["target"],clip["base"],clip["first"],clip["last"]), (1,None,1,60))
        self.assertEqual(build_snippet(r,bounds=(2,5))["target"],5)

    def test_empty_and_invalid_requests_preserve_existing_output(self):
        fixtures = [(COMPARISON, ["--range","3","1"]), (COMPARISON, ["--range","1","9"]),
                    (COMPARISON, ["--request","0"]), (COMPARISON, ["--request","2","--compare","2"]),
                    (FIXTURES/"empty.jsonl", [])]
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stderr(io.StringIO()):
            out = Path(tmp) / "keep.html"
            out.write_bytes(b"original")
            for fixture, flags in fixtures:
                with self.subTest(flags=flags):
                    self.assertEqual(cli.main(["--session",str(fixture),"--snippet",str(out)] + flags),1)
                    self.assertEqual(out.read_bytes(),b"original")

    def test_cli_unicode_output_and_open(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(cli.webbrowser,"open",return_value=True) as opened:
            out = Path(tmp) / "诊断 片段.html"
            with contextlib.redirect_stdout(io.StringIO()) as printed:
                result = cli.main(["--session",str(COMPARISON),"--snippet",str(out),"--request","3",
                                   "--compare","1","--range","3","4","--open"])
            self.assertEqual(result,0)
            self.assertNotIn("model-a",printed.getvalue())
            opened.assert_called_once_with(out.resolve().as_uri())
            self.assertIn('id="snippetData"',out.read_text(encoding="utf-8"))
