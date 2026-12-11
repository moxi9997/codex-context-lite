import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from cclite import cli
from cclite.parser import analyze, timestamp, allocate, estimate
from cclite.report import write_html
from tests.build_fixtures import event, context, record, tc, u, META, BASE

FIXTURES = Path(__file__).parent / "fixtures"
PROJECT = Path(__file__).resolve().parents[1]


class ParserTests(unittest.TestCase):
    def test_crlf_half_line_duplicates_and_windows_cwd(self):
        p = FIXTURES / "中文 路径" / "duplicate CRLF.jsonl"
        self.assertIn(b"\r\n", p.read_bytes())
        r = analyze(p)
        self.assertEqual(r["diagnostics"]["bad_lines"], 1)
        self.assertEqual(r["summary"]["turns"], 1)
        self.assertEqual(r["summary"]["turn_context_records"], 2)
        self.assertEqual(r["summary"]["requests"], 1)
        self.assertEqual(r["summary"]["totals"], u())
        self.assertEqual(r["meta"]["cwd"], r"C:\Users\测试 用户\项目")
        self.assertEqual(r["diagnostics"]["duplicate_usage_records"], 1)
        self.assertEqual(r["diagnostics"]["duplicate_token_counts"], 1)
        self.assertEqual(len([i for i in r["items"] if i["category"] == "system"]), 1)
        self.assertEqual(r["tools"][0]["calls"], 1)
        self.assertEqual(r["tools"][0]["outputs"], 1)
        self.assertEqual(r["tools"][0]["total_seconds"], 3)

    def test_empty(self):
        r = analyze(FIXTURES / "empty.jsonl")
        self.assertEqual(r["summary"]["lines"], 0)
        self.assertEqual(r["summary"]["requests"], 0)
        self.assertIsNone(r["summary"]["totals"])
        self.assertIsNone(r["summary"]["current_input"])

    def test_no_token_count(self):
        r = analyze(FIXTURES / "无计量 空会话.jsonl")
        self.assertEqual(r["summary"]["turns"], 1)
        self.assertIsNone(r["summary"]["peak"])
        self.assertTrue(r["turns"][0]["aborted"])
        self.assertIsNone(r["summary"]["cache_hit_rate"])

    def test_record_fallback_deduplicated(self):
        r = analyze(FIXTURES / "records_only.jsonl")
        self.assertEqual(r["summary"]["requests"], 2)
        self.assertEqual(r["summary"]["totals"]["input_tokens"], 300)
        self.assertEqual(r["summary"]["totals_source"], "deduplicated_usage_sum_partial")
        self.assertEqual(r["summary"]["current_input"], 200)

    def test_token_count_only_cumulative_not_summed(self):
        r = analyze(FIXTURES / "token_count_only.jsonl")
        self.assertEqual(r["summary"]["requests"], 2)
        self.assertEqual(r["summary"]["totals"]["input_tokens"], 300)
        self.assertEqual(r["summary"]["current_input"], 200)

    def test_compaction_requests_and_context_reset(self):
        r = analyze(FIXTURES / "compaction.jsonl")
        self.assertEqual(r["summary"]["requests"], 3)
        self.assertEqual(r["summary"]["compaction_requests"], 1)
        self.assertEqual(r["summary"]["compactions"], 1)
        self.assertEqual(r["summary"]["peak"]["input_tokens"], 100)
        self.assertEqual(r["summary"]["totals"]["input_tokens"], 180)
        self.assertEqual(r["diagnostics"]["reset_token_counts"], 1)
        self.assertEqual(sum(r["estimates"]["request_input_sum"]), 180)
        old = next(x for x in r["items"] if x["preview"] == "old context")
        self.assertIsNotNone(old["end_line"])
        active = [x for x in r["items"] if x["end_line"] is None]
        self.assertEqual(len([x for x in active if x["category"] == "system"]), 1)
        self.assertTrue(any(x["preview"] == "retained new context" for x in active))

    def test_parallel_owner_model_abort(self):
        r = analyze(FIXTURES / "parallel.jsonl")
        turns = {t["turn_id"]:t for t in r["turns"]}
        self.assertTrue(turns["a"]["aborted"])
        self.assertFalse(turns["b"]["aborted"])
        self.assertEqual(turns["a"]["tool_calls"], 1)
        self.assertEqual(turns["b"]["tool_calls"], 0)
        a = next(x for x in r["requests"] if x["turn_id"] == "a")
        self.assertEqual(a["model"], "model-a")
        self.assertEqual(a["window"], 1000)

    def test_compaction_group_uses_first_measurement_position_and_counts_delta_once(self):
        report = analyze(FIXTURES / "compaction-comparison.jsonl")
        first, second = (e for e in report["events"] if e["kind"] == "compaction")
        self.assertEqual((first["line"], second["line"]), (11, 14))
        self.assertEqual((first["delta"], second["delta"]), (-370, None))
        for index, e in enumerate([first, second], 1):
            self.assertEqual((e["group_line"], e["group_index"], e["group_size"], e["turn_id"]), (11, index, 2, "a"))
            before, after = [report["requests"][e[key] - 1] for key in ("before_step","after_step")]
            self.assertEqual((before["response_id"], before["context_line"], before["model"], before["window"]),
                             ("late-b", 9, "model-b", 2000))
            self.assertEqual((after["response_id"], after["model"], after["window"]), ("a2", "model-a", 1000))
        self.assertEqual((first["encrypted_summaries"], second["encrypted_summaries"]), (1, 0))
        self.assertNotIn("fixture-ciphertext-never-export", json.dumps(report))
        summary = [i for i in report["items"] if i.get("compaction_summary")]
        self.assertEqual(len(summary), 2)
        self.assertEqual(summary[1]["content_ref"], summary[0]["index"])

    def test_compaction_missing_history_and_missing_metering(self):
        result = self.analyze_events([META, event("compacted", {}), event("compacted", {"replacement_history":[]})])
        first, second = [e for e in result["events"] if e["kind"] == "compaction"]
        self.assertFalse(first["history_available"])
        self.assertTrue(second["history_available"])
        self.assertFalse(second["prior_history_available"])
        self.assertIsNone(first["step"])
        self.assertTrue(all(e["before_step"] is None and e["after_step"] is None and e["delta"] is None
                            for e in [first, second]))

    def test_bad_shapes_and_explicit_skill_only(self):
        r = analyze(FIXTURES / "hostile.jsonl")
        self.assertEqual(r["diagnostics"]["malformed_events"], 4)
        self.assertEqual(r["diagnostics"]["bad_lines"], 1)
        self.assertEqual(len([x for x in r["events"] if x["kind"] == "skill"]), 1)

    def analyze_events(self, events):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "test.jsonl"
            p.write_text("\n".join(json.dumps(e) for e in events), encoding="utf-8")
            return analyze(p)

    def test_identical_request_usage_not_collapsed(self):
        r = self.analyze_events([META,context(),record("r1"),tc(),record("r2"),tc(u(),u(200,80,40,10))])
        self.assertEqual(r["summary"]["requests"], 2)

    def test_item_identity_uses_full_text_and_category(self):
        prefix = "相同的长预览" * 120
        def msg(role, suffix):
            return event("response_item", {"type": "message", "role": role,
                                           "content": [{"text": prefix + suffix}]})
        report = self.analyze_events([META, context(), msg("user", "A"), msg("user", "B"),
                                      msg("user", "A"), msg("assistant", "A")])
        first, changed, repeat, other = report["items"][-4:]
        self.assertEqual(first["preview"], changed["preview"])
        self.assertEqual(repeat["content_ref"], first["index"])
        for item in (first, changed, other):
            self.assertNotIn("content_ref", item)
        self.assertTrue(all("digest" not in row for row in report["items"]))

    def test_output_labels_follow_call_id_across_interleaved_tools(self):
        rows = [{"type": "custom_tool_call", "name": "scan", "call_id": "one", "input": "x"},
                {"type": "function_call", "name": "read", "call_id": "two", "arguments": "{}"},
                {"type": "function_call_output", "call_id": "two", "output": "data"},
                {"type": "custom_tool_call_output", "call_id": "one", "output": "done"},
                {"type": "function_call_output", "call_id": "missing", "output": "orphan"}]
        report = self.analyze_events([META, context()] + [event("response_item", row) for row in rows])
        self.assertEqual([item["label"] for item in report["items"] if item["category"] == "tool"],
                         ["read", "scan", "tool output"])

    def test_far_apart_pair_same_turn(self):
        filler = [event("event_msg", {"type": "item_completed", "turn_id": "t1"})] * 120
        r = self.analyze_events([META, context(), record()] + filler + [tc()])
        self.assertEqual(r["summary"]["requests"], 1)

    def test_missing_total_identical_usage_is_not_deduplicated(self):
        one = tc()
        one["payload"]["info"].pop("total_token_usage")
        r = self.analyze_events([META, context(), one, one])
        self.assertEqual(r["summary"]["requests"], 2)

    def test_malformed_ids_and_model_do_not_crash(self):
        ctx = context(); ctx["payload"]["turn_id"] = []; ctx["payload"]["model"] = 9
        rec = record(); rec["payload"]["response_id"] = []; rec["payload"]["turn_id"] = {}
        r = self.analyze_events([META, ctx, rec])
        self.assertEqual(r["summary"]["requests"], 1)

    def test_record_after_token_count_is_matched(self):
        r = self.analyze_events([META,context(),tc(),record()])
        self.assertEqual(r["summary"]["requests"], 1)

    def test_current_categories_stay_at_the_first_representation_of_one_request(self):
        output = event("response_item", {"type": "function_call_output", "call_id": "c", "output": "长输出" * 1000})
        for first, second in ((record(), tc()), (tc(), record())):
            with self.subTest(first=first["type"]):
                initial = [META, context(), first]
                before = self.analyze_events(initial)
                after = self.analyze_events(initial + [output, second, tc()])
                self.assertEqual(before["estimates"]["current"], after["estimates"]["current"])
                self.assertEqual(after["estimates"]["current"], after["requests"][0]["categories_estimate"])
                self.assertEqual(sum(after["estimates"]["current"]), 100)
                reading = after["summary"]["current_reading"]
                self.assertEqual((reading["line"], reading["step"], reading["pending_items"]), (3, 1, 1))
                self.assertEqual(after["requests"][0].get("context_line", after["requests"][0]["line"]), 3)
                self.assertEqual(after["summary"]["requests"], 1)
                newer = self.analyze_events(initial + [output, second, record("r2", value=u(300)), tc(u(300), u(400))])
                self.assertEqual(newer["summary"]["current_reading"]["pending_items"], 0)
                self.assertGreater(newer["estimates"]["current"][-1], 0)

    def test_model_switch_and_peak_retain_the_window_at_measurement(self):
        before = [META, context(model="first"), tc(u(400), u(400), window=1000)]
        settings = event("event_msg", {"type": "thread_settings_applied", "thread_settings": {"model": "second"}})
        tail = [settings, event("compacted", {"replacement_history": []}), tc(u(400), u(400), window=1000)]
        report = self.analyze_events(before + tail)
        summary, reading = report["summary"], report["summary"]["current_reading"]
        self.assertEqual((reading["model"], reading["pending_model"], reading["pending_compaction"]), ("first", "second", True))
        self.assertEqual((summary["current_input"], summary["current_window"]), (400, 1000))
        newest = self.analyze_events(before + tail + [context("t2", "second"), tc(u(120), u(520), window=500)])
        summary = newest["summary"]
        self.assertEqual((summary["current_input"], summary["current_window"]), (120, 500))
        self.assertEqual((summary["current_reading"]["model"], summary["current_reading"]["step"]), ("second", 2))
        self.assertIsNone(summary["current_reading"]["pending_model"])
        self.assertFalse(summary["current_reading"]["pending_compaction"])
        peak = summary["peak"]
        self.assertEqual((peak["model"], peak["window"], peak["step"], peak["timestamp"]),
                         ("first", 1000, 1, newest["requests"][0]["timestamp"]))

    def test_zero_reset_has_no_request_and_missing_input_has_no_reading(self):
        rows = [META, context(), record(), tc(), tc(u(0, 0, 15, 3), u(100, 40, 35, 8))]
        r = self.analyze_events(rows)
        self.assertEqual((r["summary"]["current_input"], r["summary"]["current_window"]), (0, 1000))
        self.assertIsNone(r["summary"]["current_reading"]["step"])
        self.assertEqual(r["estimates"]["current"], [0] * 7)
        self.assertEqual(r["summary"]["requests"], 1)
        sparse = self.analyze_events([META, context(), record(value={"output_tokens": 20})])
        self.assertIsNone(sparse["summary"]["current_reading"])
        self.assertIsNone(sparse["summary"]["current_input"])

    def test_compaction_after_model_switch_requires_fresh_window(self):
        rows = [META, context("a", "first"), tc(u(400), u(400), window=2000),
                event("compacted", {"replacement_history": []}), context("a", "second"),
                record("after", "a", u(80))]
        result = self.analyze_events(rows)
        before, after = result["requests"]
        self.assertEqual((before["model"], before["window"]), ("first", 2000))
        self.assertEqual((after["model"], after["window"]), ("second", None))
        compression = next(e for e in result["events"] if e["kind"] == "compaction")
        self.assertEqual(compression["delta"], -320)
        result = self.analyze_events(rows + [tc(u(80), u(480), window=500)])
        self.assertEqual(result["requests"][-1]["window"], 500)

    def test_parallel_metering_keeps_owner_window_and_last_actual_model(self):
        b_sample = tc(u(235), u(235), window=2200)
        b_sample["payload"]["turn_id"] = "b"
        rows = [META, context("a", "first"), context("a", "second"), context("a", "first"),
                tc(u(115), u(115), window=1100), context("b", "third"), context("a", "first"),
                b_sample, record("a1", "a", u(90)), context("b", "third"),
                record("a2", "a", u(70)), record("b2", "b", u(53)), record("u", "unknown", u(61))]
        requests = {r["response_id"]: r for r in self.analyze_events(rows)["requests"]}
        for key in ("a1", "a2"):
            self.assertEqual((requests[key]["model"], requests[key]["window"]), ("first", 1100))
        self.assertEqual((requests["b2"]["model"], requests["b2"]["window"]), ("third", 2200))
        self.assertEqual((requests["u"]["model"], requests["u"]["window"]), (None, None))

    def test_partial_record_coverage(self):
        r = self.analyze_events([META,context(),record(),tc(),tc(u(200),u(300))])
        self.assertEqual(r["summary"]["requests"], 2)
        self.assertEqual(r["diagnostics"]["unpaired_token_counts"], 1)

    def test_thread_total_fallback(self):
        rec = record()
        rec["payload"]["thread_token_usage"] = u(700)
        r = self.analyze_events([META,context(),rec])
        self.assertEqual(r["summary"]["totals_source"], "token_usage_record.thread_token_usage")
        self.assertEqual(r["summary"]["totals"]["input_tokens"], 700)

    def test_null_info_unknown_window_invalid_timestamp(self):
        r = self.analyze_events([META,context(),dict(type="event_msg",timestamp="bad",payload={"type":"token_count","info":None}), record()])
        self.assertIsNone(r["summary"]["current_window"])
        self.assertIsNone(timestamp("bad"))
        self.assertIsNotNone(timestamp("2026-01-01T00:00:00Z"))

    def test_allocation_and_unicode_estimate(self):
        self.assertEqual(sum(allocate([1]*7,101)),101)
        self.assertEqual(allocate([0]*7,101),[0]*7)
        self.assertEqual(estimate("你好"),2)


class OutputTests(unittest.TestCase):
    def test_html_escaping_offline_and_no_full_base(self):
        r = analyze(FIXTURES / "hostile.jsonl")
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "中文 report.html"
            write_html(r,p)
            text=p.read_text(encoding="utf-8")
            self.assertIn('<meta charset="utf-8">',text)
            self.assertNotIn(BASE,text)
            self.assertNotIn('</script><script>window.PWNED',text)
            self.assertIn('connect-src \'none\'',text)
            self.assertNotIn('src="https:',text)
            self.assertNotIn('href="https:',text)
            self.assertNotIn(b"\r\n",p.read_bytes())
            data=text.split('<script id="reportData" type="application/json">',1)[1].split('</script>',1)[0]
            self.assertEqual(json.loads(data)["summary"]["requests"],1)

    def test_terminal_no_ansi_and_column_width(self):
        r=analyze(FIXTURES / "hostile.jsonl")
        self.assertNotIn('\x1b',cli.terminal(r))
        self.assertEqual(cli.width('中a文'),5)
        self.assertEqual(cli.width('e\u0301'),1)
        rows=cli.table(('字段','Value'), [('中文','x'),('a','aa')]).splitlines()
        self.assertEqual(len({cli.width(x) for x in rows}),1)

    def test_terminal_category_percent_uses_metered_input_and_unknown_is_distinct(self):
        known = cli.terminal(analyze(FIXTURES / "token_count_only.jsonl"))
        self.assertIn("R2 · test-model", known)
        self.assertIn("≈100.0%", known)
        missing = cli.terminal(analyze(FIXTURES / "empty.jsonl"))
        self.assertNotIn("≈0", missing.split("Tool distribution")[0])

    def test_json_cli_utf8_with_spaces(self):
        result=subprocess.run([sys.executable,str(PROJECT/'codex_context_lite.py'),'--session',str(FIXTURES/'中文 路径'/'duplicate CRLF.jsonl'),'--json','--no-color'],capture_output=True,timeout=30)
        self.assertEqual(result.returncode,0,result.stderr)
        text=result.stdout.decode('utf-8')
        self.assertIn('测试 用户',text)
        self.assertNotIn('\x1b',text)
        self.assertEqual(json.loads(text)['summary']['requests'],1)

    def test_open_uses_file_uri_and_default_name(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(cli.webbrowser,'open',return_value=True) as opened, contextlib.redirect_stdout(io.StringIO()):
            out=Path(tmp)/'中文 report.html'
            code=cli.main(['--session',str(FIXTURES/'empty.jsonl'),'--html',str(out),'--open'])
            self.assertEqual(code,0)
            opened.assert_called_once_with(out.resolve().as_uri())

    def test_output_protection_and_windows_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            home=Path(tmp)/'codex home';home.mkdir()
            source=Path(tmp)/'source.jsonl';source.write_text('',encoding='utf-8')
            for out in [home/'report.html',source,Path(tmp)/'bad?.html',Path(tmp)/'CON.html']:
                with self.assertRaises(ValueError):cli.validate_output(out,source,home)
            cli.validate_output(Path(tmp)/'中文 report.html',source,home)

    def test_read_only_input(self):
        source=FIXTURES/'compaction.jsonl'
        before=source.read_bytes();mtime=source.stat().st_mtime_ns
        analyze(source)
        self.assertEqual(source.read_bytes(),before)
        self.assertEqual(source.stat().st_mtime_ns,mtime)

    def test_atomic_html_does_not_mutate_hardlink_target(self):
        with tempfile.TemporaryDirectory() as tmp:
            original=Path(tmp)/'original.txt';original.write_text('preserve',encoding='utf-8')
            target=Path(tmp)/'report.html'
            try:os.link(original,target)
            except OSError:self.skipTest('hardlinks not supported on this filesystem')
            write_html(analyze(FIXTURES/'empty.jsonl'),target)
            self.assertEqual(original.read_text(encoding='utf-8'),'preserve')
            self.assertTrue(target.read_text(encoding='utf-8').startswith('<!doctype html>'))

    def test_home_override_last_and_grouped_id(self):
        with tempfile.TemporaryDirectory() as tmp:
            home=Path(tmp);day=home/'sessions'/'2026'/'01'/'01';day.mkdir(parents=True)
            a=day/'rollout-root.jsonl';b=day/'rollout-branch.jsonl'
            a.write_text(json.dumps(event('session_meta',{'id':'root','session_id':'root'})),encoding='utf-8')
            b.write_text(json.dumps(event('session_meta',{'id':'branch','session_id':'root'})),encoding='utf-8')
            os.utime(a,(100,100));os.utime(b,(200,200))
            with patch.dict(os.environ,{'CODEX_HOME':tmp}):self.assertEqual(cli.codex_home(),home)
            self.assertEqual(cli.select_session(home),b)
            self.assertEqual(cli.select_session(home,'root'),a)
            self.assertEqual(cli.select_session(home,'branch'),b)

    def test_insights_requires_positive_number_of_days(self):
        with contextlib.redirect_stderr(io.StringIO()),self.assertRaises(SystemExit) as cm:
            cli.main(['--days', '0'])
        self.assertEqual(cm.exception.code,2)


class PromptTests(unittest.TestCase):
    def test_windows_command(self):
        p=r'C:\Program Files\中文\codex.cmd'
        self.assertEqual(cli.command_for(p,['debug','prompt-input','hello'],'win32'),['cmd','/c',p,'debug','prompt-input','hello'])
        self.assertEqual(cli.command_for('codex.exe',['x'],'win32'),['codex.exe','x'])

    def test_missing_codex_skips(self):
        with patch.object(cli.shutil,'which',return_value=None):
            self.assertEqual(cli.prompt_input({'meta':{}})['status'],'skipped')

    def test_observed_prompt_input_array_labels(self):
        items=[{'type':'additional_tools','tools':[]},
               {'type':'message','role':'developer','content':[{'text':'You are Codex, local fixture'}]},
               {'type':'message','role':'developer','content':[{'text':'<skills_instructions>fixture</skills_instructions>'}]},
               {'type':'message','role':'user','content':[{'text':'<environment_context>fixture</environment_context>'}]},
               {'type':'message','role':'user','content':[{'text':'hello'}]}]
        proc=subprocess.CompletedProcess([],0,json.dumps(items).encode('utf-8'),b'')
        with patch.object(cli.shutil,'which',return_value='codex'),patch.object(cli.subprocess,'run',return_value=proc):
            result=cli.prompt_input({'meta':{'cwd':str(PROJECT)}})
        self.assertEqual([i['name'] for i in result['items']],['additional_tools','base instructions','skills','environment','user prompt'])

    def test_missing_cwd_skips_without_running(self):
        with patch.object(cli.shutil,'which',return_value='codex'),patch.object(cli.subprocess,'run') as run:
            self.assertEqual(cli.prompt_input({'meta':{'cwd':'missing-dir-does-not-exist'}})['status'],'skipped')
            run.assert_not_called()

    def test_subprocess_isolated_home_correct_cwd_one_call(self):
        with tempfile.TemporaryDirectory() as tmp:
            cwd=Path(tmp)/'中文 project';cwd.mkdir()
            original_home=cli.codex_home()
            def run(command,**kwargs):
                self.assertEqual(command[-3:],['debug','prompt-input','hello'])
                self.assertEqual(kwargs['cwd'],cwd)
                self.assertNotEqual(Path(kwargs['env']['CODEX_HOME']),original_home)
                self.assertEqual(kwargs['timeout'],30)
                self.assertTrue(kwargs['capture_output'])
                self.assertIn('creationflags',kwargs)
                return subprocess.CompletedProcess(command,0,json.dumps({'base_instructions':'test','additional_tools':[],'skills':'fixture','environment':'中文','user_prompt':'hello'}).encode('utf-8'),b'')
            with patch.object(cli.shutil,'which',return_value='codex'),patch.object(cli.subprocess,'run',side_effect=run) as mocked:
                result=cli.prompt_input({'meta':{'cwd':str(cwd)}})
                self.assertEqual(result['status'],'ok')
                self.assertEqual(len(result['items']),5)
                mocked.assert_called_once()

    def test_unsupported_and_timeout_skip(self):
        for outcome in [subprocess.CompletedProcess([],2,b'',b'unknown command'),subprocess.TimeoutExpired('codex',30)]:
            with patch.object(cli.shutil,'which',return_value='codex'),patch.object(cli.subprocess,'run',side_effect=outcome if isinstance(outcome,Exception) else None,return_value=outcome):
                self.assertEqual(cli.prompt_input({'meta':{'cwd':str(PROJECT)}})['status'],'skipped')

    def test_locale_decode_fallback(self):
        with patch.object(cli.locale,'getpreferredencoding',return_value='gbk'):
            self.assertEqual(cli.decode_output('中文'.encode('gbk')),'中文')


if __name__ == '__main__':
    unittest.main()
