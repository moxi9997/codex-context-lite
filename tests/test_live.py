import json
import os
import subprocess
import sys
import tempfile
import unittest
from base64 import b64decode
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cclite.live import LiveRollout, SessionStore
from cclite.mcp import Server, RESOURCE, INSIGHTS_RESOURCE
from cclite.parser import analyze
from tests.build_fixtures import META, compaction_comparison_events, context, record, tc, u, message, event

ROOT = Path(__file__).resolve().parents[1]


def encoded(rows, crlf=False):
    sep = b'\r\n' if crlf else b'\n'
    return b''.join(json.dumps(r, ensure_ascii=False).encode('utf-8') + sep for r in rows)


class LiveTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='context-live-')
        self.root = Path(self.temp.name)
        self.home = self.root / '中文 home'
        self.day = self.home / 'sessions' / '2026' / '01' / '01'
        self.day.mkdir(parents=True)
        self.path = self.day / 'rollout-中文 空格.jsonl'
        self.path.write_bytes(encoded([META, context(), message('user', '你好'), record(), tc()], True))

    def tearDown(self):
        self.temp.cleanup()

    def test_snapshot_is_repeatable_then_incremental(self):
        live = LiveRollout(self.path)
        first = live.payload()
        self.assertEqual(first['report']['summary'], analyze(self.path)['summary'])
        self.assertEqual(live.analyzer.snapshot(), live.analyzer.snapshot())
        self.assertEqual(live.payload(first['revision'])['kind'], 'unchanged')
        with self.path.open('ab') as f:
            f.write(encoded([record('r2', value=u(200)), tc(u(200), u(300, 80, 40, 10))]))
        delta = live.payload(first['revision'])
        self.assertEqual(delta['kind'], 'patch')
        self.assertEqual(delta['patch']['summary'], analyze(self.path)['summary'])
        self.assertEqual(delta['patch']['arrays']['requests']['from'], 1)
        self.assertEqual(len(delta['patch']['arrays']['requests']['values']), 1)
        self.assertEqual(first['report']['summary']['requests'], 1)

    def test_split_utf8_and_json_tail_is_not_counted_until_newline(self):
        live = LiveRollout(self.path)
        first = live.payload()
        addition = encoded([message('user', '这是追加中文')])
        at = addition.index('这'.encode()) + 1
        with self.path.open('ab') as f:
            f.write(addition[:at])
        self.assertEqual(live.payload(first['revision'])['kind'], 'unchanged')
        self.assertGreater(live.pending_bytes, 0)
        with self.path.open('ab') as f:
            f.write(addition[at:-1])
        self.assertEqual(live.payload(first['revision'])['kind'], 'unchanged')
        with self.path.open('ab') as f:
            f.write(b'\n')
        live.payload()
        self.assertEqual(live.report['items'][-1]['preview'], '这是追加中文')
        self.assertEqual(live.report['diagnostics'].get('bad_lines', 0), 0)

    def test_unmetered_append_only_changes_pending_items_until_next_request(self):
        live = LiveRollout(self.path)
        before = live.payload()
        with self.path.open('ab') as stream:
            stream.write(encoded([event('response_item', {'type': 'function_call_output', 'call_id': 'x',
                                                           'output': 'new tool text' * 80}), tc()]))
        live.payload(before['revision'])
        self.assertEqual(live.report['estimates']['current'], before['report']['estimates']['current'])
        self.assertEqual(live.report['summary']['current_reading']['pending_items'], 1)
        with self.path.open('ab') as stream:
            stream.write(encoded([record('r2', value=u(240)), tc(u(240), u(340))]))
        live.payload()
        self.assertEqual(live.report['summary']['current_reading']['step'], 2)
        self.assertEqual(live.report['summary']['current_reading']['pending_items'], 0)
        self.assertGreater(live.report['estimates']['current'][-1], 0)

    def test_truncate_and_atomic_replace_reset_generation(self):
        live = LiveRollout(self.path)
        old = live.payload()
        self.path.write_bytes(encoded([META]))
        new = live.payload(old['revision'])
        self.assertEqual(new['kind'], 'reset')
        self.assertNotEqual(new['generation'], old['generation'])
        with self.assertRaises(ValueError):
            live.item_text(0, old['generation'])
        replacement = self.day / 'replacement'
        replacement.write_bytes(encoded([META, context(), record(), tc()]))
        replacement.replace(self.path)
        newest = live.payload(new['revision'])
        self.assertNotEqual(newest['generation'], new['generation'])
        self.assertEqual(newest['report']['summary']['requests'], 1)

    def test_compaction_diff_retires_old_items_and_matches_batch(self):
        live = LiveRollout(self.path)
        first = live.payload()
        comp = event('compacted', {'replacement_history': [{'type':'message', 'role':'user', 'content':[{'text':'retained'}]}]})
        with self.path.open('ab') as f:
            f.write(encoded([comp, record('r2', value=u(40)), tc(u(40), u(140, 80, 40, 10))]))
        update = live.payload(first['revision'])
        rebuilt = dict(first['report'])
        for key, patch in update['patch']['arrays'].items():
            rebuilt[key] = rebuilt[key][:patch['from']] + patch['values']
        batch = analyze(self.path)
        self.assertEqual(rebuilt['items'], batch['items'])
        self.assertEqual(rebuilt['requests'], batch['requests'])

    def test_duplicate_representations_arriving_across_polls(self):
        self.path.write_bytes(encoded([META, context(), tc()]))
        live = LiveRollout(self.path)
        first = live.payload()
        with self.path.open('ab') as f:
            f.write(encoded([record(), record(), tc()]))
        live.payload(first['revision'])
        self.assertEqual(live.report['summary']['requests'], 1)
        self.assertEqual(live.report['summary']['totals']['input_tokens'], 100)

    def test_token_count_only_can_refresh_after_switching_model(self):
        self.path.write_bytes(encoded([META, context(), tc(window=475000)]))
        live = LiveRollout(self.path)
        first = live.payload()
        self.assertEqual(first['report']['summary']['current_window'], 475000)
        with self.path.open('ab') as stream:
            stream.write(encoded([context('t2', 'second-model'), tc(u(90), u(190), window=258400)]))
        delta = live.payload(first['revision'])
        self.assertEqual(delta['kind'], 'patch')
        self.assertEqual(delta['patch']['summary']['requests'], 2)
        self.assertEqual(delta['patch']['summary']['current_window'], 258400)
        self.assertEqual(live.analyzer.snapshot()['summary'], delta['patch']['summary'])

    def test_empty_and_malformed_lines(self):
        self.path.write_bytes(b'')
        live = LiveRollout(self.path)
        self.assertEqual(live.payload()['report']['summary']['requests'], 0)
        with self.path.open('ab') as f:
            f.write(b'\r\nbroken\nnull\n')
            f.write(encoded([META, context(), record()]))
        report = live.payload()['report']
        self.assertEqual(report['summary']['requests'], 1)
        self.assertEqual(report['diagnostics']['bad_lines'], 1)
        self.assertEqual(report['summary']['totals_source'], 'deduplicated_usage_sum_partial')

    def test_lazy_detail_and_generation(self):
        live = LiveRollout(self.path)
        data = live.payload()
        self.assertNotIn(META['payload']['base_instructions']['text'], json.dumps(data, ensure_ascii=False))
        detail = live.item_text(0, data['generation'])
        self.assertEqual(detail['text'], META['payload']['base_instructions']['text'])
        self.assertFalse(detail['truncated'])
        self.assertEqual(data['report']['meta']['cwd'], META['payload']['cwd'])

    def test_pending_compaction_gains_measurement_and_keeps_original_text(self):
        from tests.build_fixtures import compaction_comparison_events
        rows = compaction_comparison_events()
        self.path.write_bytes(encoded(rows[:14], True))
        live = LiveRollout(self.path)
        initial = live.payload()
        events = [e for e in initial['report']['events'] if e['kind']=='compaction']
        self.assertTrue(all(e['after_step'] is None for e in events))
        summary = next(i for i in initial['report']['items'] if i.get('compaction_summary'))
        with self.path.open('ab') as stream:
            stream.write(encoded(rows[14:], True))
        patch = live.payload(initial['revision'])
        self.assertEqual(patch['kind'], 'patch')
        self.assertEqual(patch['generation'], initial['generation'])
        updated = [e for e in patch['patch']['events'] if e['kind']=='compaction']
        self.assertEqual([e['delta'] for e in updated], [-370,None])
        self.assertEqual(updated[0]['after_step'], updated[1]['after_step'])
        self.assertTrue(live.item_text(summary['index'], initial['generation'])['text'].endswith('摘要结尾'))
        self.assertEqual(live.payload()['report']['events'], analyze(self.path)['events'])

    def test_replaced_schema_can_still_be_read_at_its_original_position(self):
        def tools(name):
            return event('response_item', {'type':'additional_tools', 'tools':[{'name': name}]})
        old = '历史工具' * 160
        self.path.write_bytes(encoded([META, context(), tools(old), record(), tc()], True))
        live = LiveRollout(self.path)
        first = live.payload()
        index = next(row['index'] for row in first['report']['items'] if row['category'] == 'tools')
        with self.path.open('ab') as f:
            f.write(encoded([tools(old), tools('new tool'), record('r2', value=u(230))], True))
        changed = live.payload(first['revision'])
        self.assertEqual(changed['kind'], 'patch')
        self.assertEqual(changed['generation'], first['generation'])
        items = live.payload()['report']['items']
        self.assertEqual(items[index]['end_line'], 6)
        self.assertEqual(items[index + 1]['content_ref'], index)
        self.assertEqual(items, analyze(self.path)['items'])
        original = live.item_text(index, first['generation'])
        self.assertEqual(json.loads(original['text']), [{'name': old}])
        self.assertFalse(original['truncated'])

    def test_no_latest_fallback_and_id_grouping(self):
        other = self.day / 'rollout-branch_uuid.jsonl'
        other.write_bytes(self.path.read_bytes())
        os.utime(self.path, (100, 100))
        os.utime(other, (200, 200))
        store = SessionStore(self.home)
        self.assertIsNone(store.select())
        self.assertIsNone(store.select(thread_id='does-not-exist'))
        self.assertEqual(store.select(thread_id='thread-1')[2], 2)
        choices = store.listing()
        self.assertEqual([(row['file'], row['files_in_session']) for row in choices], [(other.name, 2)])

    def test_selector_resolves_current_title_and_keeps_unnamed_history(self):
        branch = self.day / 'rollout-branch.jsonl'
        header = dict(META['payload'], id='branch-1', parent_thread_id='thread-1', source='vscode')
        branch.write_bytes(encoded([event('session_meta', header), context(), record(), tc()]))
        review = self.day / 'rollout-review.jsonl'
        review_header = dict(META['payload'], id='review-1', parent_thread_id='thread-1',
                             source={'subagent': {'other': 'guardian_review'}})
        review.write_bytes(encoded([event('session_meta', review_header), context(), record(), tc()]))
        os.utime(self.path, (100, 100))
        os.utime(branch, (200, 200))
        os.utime(review, (300, 300))
        index = self.home / 'session_index.jsonl'
        entries = encoded([
            {'id': 'thread-1', 'thread_name': '旧标题'},
            {'id': 'thread-1', 'thread_name': '中文 标题'},
            {'id': 'session-1', 'thread_name': '父会话标题'},
            {'id': 'review-1', 'thread_name': 'Guardian review'},
        ], crlf=True) + b'{"id":"branch-1"'
        index.write_bytes(entries)
        server = Server(self.home)
        host = {'threadId': 'thread-1'}
        response = server.call('context_sessions', {}, host)
        current, history = response['_meta']['contextLite']['sessions']
        self.assertEqual((current['thread_id'], current['title'], current['is_current']),
                         ('thread-1', '中文 标题', True))
        self.assertEqual((history['thread_id'], history['title'], history['is_current']), ('branch-1', None, False))
        self.assertEqual(current['cwd'], META['payload']['cwd'])
        self.assertNotIn('_path', current)
        self.assertNotIn('中文 标题', json.dumps(response['content'], ensure_ascii=False))
        selected = server.call('context_snapshot', {}, host)['_meta']['contextLite']['binding']
        self.assertEqual(selected['source_id'], current['source_id'])
        self.assertEqual(selected['title'], current['title'])
        unbound_rows = server.call('context_sessions', {}, {})['_meta']['contextLite']['sessions']
        self.assertEqual(unbound_rows[0]['source_id'], history['source_id'])
        self.assertFalse(any(row['is_current'] for row in unbound_rows))
        review_choices = server.store.listing('review-1')
        self.assertTrue(review_choices[0]['is_current'])
        self.assertEqual(review_choices[0]['thread_id'], 'review-1')
        self.assertEqual(index.read_bytes(), entries)

    def test_paginated_chat_reads_exact_prefix_and_can_expand_its_items(self):
        before = [META, context(), message('user', '前段中文消息'), record(), tc()]
        prefix = encoded(before, crlf=True)
        self.path.write_bytes(prefix + encoded([message('user', '超过边界的旧尾部')], crlf=True))
        paginated = dict(META['payload'], history_base={'thread_id': 'thread-1',
                         'end_ordinal_exclusive': len(before), 'end_byte_offset': len(prefix)})
        continuation = self.day / 'rollout-continuation.jsonl'
        continuation.write_bytes(encoded([event('session_meta', paginated), context('t2'),
            message('user', '后段消息'), record('r2', 't2', u(200)), tc(u(200), u(300, 80, 40, 10))]))
        os.utime(self.path, (300, 300))
        os.utime(continuation, (200, 200))
        host = {'threadId': 'thread-1'}
        server = Server(self.home)
        data = server.call('context_snapshot', {}, host)['_meta']['contextLite']
        report = data['report']
        self.assertEqual(report['source_snapshot']['parts'], 2)
        self.assertEqual(report['summary']['lines'], 10)
        self.assertEqual(report['summary']['totals']['input_tokens'], 300)
        self.assertEqual(report['summary']['requests'], 2)
        self.assertNotIn('超过边界的旧尾部', json.dumps(report, ensure_ascii=False))
        item = next(row for row in report['items'] if row['preview'] == '前段中文消息')
        args = {'generation': data['generation'], 'index': item['index']}
        detail = server.call('context_item', args, host)['_meta']['contextLite']
        self.assertEqual(detail['text'], '前段中文消息')
        older = server.call('context_activity', {'generation': data['generation'], 'before_line': 6}, host)
        self.assertIn('前段中文消息', json.dumps(older['_meta'], ensure_ascii=False))
        insights = server.call('context_insights', {}, host)['_meta']['contextLite']
        self.assertEqual(len(insights['sessions']), 1)
        self.assertEqual(insights['totals'], report['summary']['totals'])
        with continuation.open('ab') as stream:
            stream.write(encoded([message('assistant', '继续运行')]))
        patch = server.call('context_snapshot', {'since': data['revision']}, host)['_meta']['contextLite']
        self.assertEqual(patch['kind'], 'patch')
        self.assertEqual(patch['patch']['summary']['lines'], 11)

    def test_missing_prefix_stays_visible_with_partial_history(self):
        paginated = dict(META['payload'], history_base={'thread_id': 'thread-1',
                         'end_ordinal_exclusive': 20, 'end_byte_offset': 1234})
        self.path.write_bytes(encoded([event('session_meta', paginated), context(), record(), tc()]))
        server = Server(self.home)
        bound = server.call('context_snapshot', {}, {'threadId': 'thread-1'})['_meta']['contextLite']['report']
        self.assertTrue(bound['source_snapshot']['incomplete_history'])
        self.assertEqual(bound['summary']['requests'], 1)
        self.assertTrue(any('无法验证' in warning for warning in bound['warnings']))

    def test_insights_excludes_subagents_and_inherited_fork_baseline(self):
        fork = dict(META['payload'], id='thread-fork', session_id='thread-fork',
                    history_base={'thread_id': 'thread-1', 'end_ordinal_exclusive': 5, 'end_byte_offset': 400})
        (self.day / 'rollout-fork.jsonl').write_bytes(encoded([event('session_meta', fork), context('own-fork'),
            tc(u(20), u(120, 40, 40, 10)), tc(u(50), u(170, 40, 60, 15))]))
        subagent = dict(META['payload'], id='review-agent', source={'subagent': {'other': 'guardian'}})
        (self.day / 'rollout-subagent.jsonl').write_bytes(encoded([event('session_meta', subagent), context(), tc()]))
        os.utime(self.path, (100, 100))
        server = Server(self.home)
        report = server.call('context_insights', {}, {})['_meta']['contextLite']
        self.assertEqual(len(report['sessions']), 2)
        self.assertEqual(report['totals']['input_tokens'], 150)
        self.assertEqual(report['totals']['total_tokens'], 190)
        self.assertEqual(report['partial'], 1)
        today = server.call('context_insights', {'days': 1}, {})['_meta']['contextLite']
        self.assertEqual(len(today['sessions']), 1)
        self.assertEqual(today['totals']['total_tokens'], 70)

    def test_insights_filters_actual_usage_date_and_uses_cumulative_deltas(self):
        noon = datetime.now().astimezone().replace(hour=12, minute=0, second=0, microsecond=0)
        yesterday = noon - timedelta(days=1)

        def timed(row, when):
            return dict(row, timestamp=when.astimezone(timezone.utc).isoformat())

        earlier = u(100, 40, 20, 5)
        later = u(150, 60, 30, 9)
        tool = event('response_item', {'type':'function_call', 'name':'read_fixture', 'call_id':'test'})
        self.path.write_bytes(encoded([
            META, timed(context(), yesterday), timed(tc(earlier, earlier), yesterday),
            timed(context(), noon), timed(tool, noon), timed(record('r2'), noon),
            timed(tc(later, later), noon), timed(tc(later, later), noon),
        ], crlf=True))
        os.utime(self.path, (100, 100))
        server = Server(self.home)

        def report(**scope):
            return server.call('context_insights', scope, {})['_meta']['contextLite']

        self.assertEqual(report(days=1)['sessions'], [])
        recent = report(meter_days=1)
        self.assertEqual(datetime.fromisoformat(recent['sessions'][0]['modified_at']),
                         datetime(1970, 1, 1, 0, 1, 40, tzinfo=timezone.utc))
        self.assertEqual(recent['period']['start'], noon.date().isoformat())
        self.assertEqual(recent['totals'], u(50, 20, 10, 4))
        self.assertEqual(recent['tool_calls'], 1)
        self.assertEqual(recent['sessions'][0]['turns'], 1)
        self.assertEqual(recent['daily'][-1], {'day': noon.date().isoformat(), 'tokens': 60, 'metered': True,
                                              'cached_input_tokens':20, 'uncached_input_tokens':30, 'output_tokens':10})
        self.assertEqual(report(meter_date=yesterday.date().isoformat())['totals'], earlier)
        self.assertEqual(report(meter_days=2)['sessions'][0]['turns'], 1)
        self.assertEqual(report(meter_days=2)['totals'], later)
        self.assertEqual(report()['totals'], later)

    def test_project_and_tool_rankings_do_not_mix_missing_cache_inputs(self):
        stamp = datetime.now(timezone.utc).isoformat()
        def measure(rows):
            return encoded([dict(row, timestamp=stamp) for row in rows], crlf=True)
        def call(name):
            return event('response_item', {'type':'custom_tool_call', 'name':name})
        paths = [r'C:\工作区\项目', '/work/项目']
        second = dict(META['payload'], id='another-thread', session_id='another-session', cwd=paths[1])
        incomplete = u(90, 40, 10, 2)
        del incomplete['cached_input_tokens']
        self.path.write_bytes(measure([event('session_meta', dict(META['payload'], cwd=paths[0])),
                                     context(), call('read'), call('read'), tc(), tc()]))
        (self.day/'rollout-another.jsonl').write_bytes(measure([event('session_meta', second),
            context('t2'), call('read'), call('__proto__'), tc(incomplete, incomplete)]))
        server = Server(self.home)
        for scope in ({}, {'meter_days':1}):
            report = server.call('context_insights', scope, {})['_meta']['contextLite']
            groups = {row['cwd']:row for row in report['projects']}
            self.assertEqual(set(groups), set(paths))
            self.assertEqual(report['totals']['total_tokens'], 220)
            self.assertEqual(report['cache_hit_rate'], .4)
            self.assertEqual(report['uncached_input_tokens'], 60)
            self.assertEqual(report['composition'], {'sessions':1, 'cached_input_tokens':40,
                                                     'uncached_input_tokens':60, 'output_tokens':20})
            self.assertEqual(report['tool_ranking'][0], {'name':'read', 'calls':3, 'sessions':2})
            self.assertEqual(groups[paths[0]]['tool_calls'], 2)
            self.assertIsNone(groups[paths[1]]['composition'])
            self.assertIsNone(groups[paths[1]]['daily'][0]['uncached_input_tokens'])
            self.assertEqual(report['daily'][-1]['output_tokens'], 30)
        empty = server.call('context_insights', {'meter_date':'2000-01-01'}, {})['_meta']['contextLite']
        self.assertEqual(empty['sessions'], [])
        self.assertTrue(all(p['session_count'] == 0 and p['daily'] for p in empty['projects']))
        self.assertIsNone(empty['composition'])

    def test_insights_peak_and_recent_compression_address_the_joined_log(self):
        rows = compaction_comparison_events()
        prefix = encoded(rows[:4], True) + b'\r\n{broken}\r\n' + encoded(rows[4:11], True)
        self.path.write_bytes(prefix + encoded([tc(u(999), u(999), 1000), event('compacted', {})]))
        base = {'thread_id':'thread-1', 'end_ordinal_exclusive':13, 'end_byte_offset':len(prefix)}
        continuation = self.day / 'rollout-continuation.jsonl'
        continuation.write_bytes(encoded([event('session_meta', dict(META['payload'], history_base=base)),
                                          *rows[11:]], True) + b'{"type":"compacted"')
        server = Server(self.home)
        insights = server.call('context_insights', {}, {})['_meta']['contextLite']
        self.assertEqual(insights['session_count'], 1)
        row = insights['sessions'][0]
        detail = server.call('context_snapshot', {'source_id':row['source_id']}, {})['_meta']['contextLite']['report']
        peak = row['peak_occupancy']
        self.assertEqual((peak['input_tokens'], peak['window'], peak['model'], peak['turn_id'], peak['line']),
                         (400, 1000, 'model-a', 'a', 9))
        self.assertEqual(detail['requests'][peak['step']-1]['response_id'], peak['response_id'])
        last = row['latest_compaction']
        self.assertEqual(last['line'], 17)
        self.assertEqual([e['line'] for e in detail['events'] if e['kind']=='compaction'], [13, last['line']])
        self.assertEqual(row['compactions'], 2)
        self.assertEqual((row['known_windows'],row['input_readings']), (3,3))
        self.assertNotIn('摘要结尾', json.dumps(row, ensure_ascii=False))

    def test_insights_uses_the_metering_day_and_ignores_repeated_status(self):
        def dated(event, day):
            return dict(event, timestamp=datetime(2020, 5, day, 12).astimezone().isoformat())
        first = tc(u(800), u(800), 2000)
        second = tc(u(240), u(1040), 250)
        self.path.write_bytes(encoded([META, dated(context('t1','wide'),1), dated(first,1),
            dated(event('compacted', {}),1), dated(context('t1','narrow'),1),
            dated(record('narrow', value=u(240)),1), dated(second,2),
            dated(event('compacted', {}),2), dated(second,3)]))
        server = Server(self.home)
        def read(day=None):
            args = {'meter_date':'2020-05-0' + str(day)} if day else {}
            return server.call('context_insights', args, {})['_meta']['contextLite']['sessions'][0]
        day1, day2, day3 = read(1), read(2), read(3)
        self.assertEqual((day1['peak_occupancy']['input_tokens'], day1['latest_compaction']['line']), (800,4))
        self.assertEqual((day2['peak_occupancy']['response_id'], day2['latest_compaction']['line']), ('narrow',8))
        self.assertEqual(day2['peak_occupancy']['timestamp'][:10], '2020-05-02')
        self.assertIsNone(day3['peak_occupancy'])
        self.assertIsNone(day3['latest_compaction'])
        self.assertEqual(read()['peak_occupancy'], day2['peak_occupancy'])

    def test_insights_known_zero_unknown_and_equal_ratios(self):
        known = event('event_msg', {'type':'task_started', 'turn_id':'t1', 'model_context_window':200})
        values = [META, known, context(), record('zero', value=u(0,0,0,0))]
        self.path.write_bytes(encoded(values))
        overview = Server(self.home)
        def peak():
            return overview.call('context_insights', {}, {})['_meta']['contextLite']['sessions'][0]['peak_occupancy']
        self.assertEqual((peak()['input_tokens'], peak()['window']), (0,200))
        self.path.write_bytes(encoded(values + [record('one', value=u(80)), context('t1','another'),
           tc(u(50),u(50),125), context('t1','no-window'), record('unknown',value=u(9000))]))
        best = peak()
        self.assertEqual((best['step'], best['model'], best['input_tokens'], best['window']), (3,'another',50,125))
        self.path.write_bytes(encoded([META, context(), record(value=u(20))]))
        self.assertIsNone(peak())

    def test_metering_date_with_only_unknown_window_remains_selectable(self):
        rows = [dict(META, timestamp='2020-05-01T12:00:00Z'), dict(context(), timestamp='2020-05-01T12:00:00Z'),
                dict(record(value=u(420)), timestamp=datetime(2020,5,2,12).astimezone().isoformat())]
        self.path.write_bytes(encoded(rows))
        selected = Server(self.home).call('context_insights', {'meter_date':'2020-05-02'}, {})['_meta']['contextLite']
        row = selected['sessions'][0]
        self.assertEqual((row['input_readings'],row['known_windows'],row['peak_occupancy']), (1,0,None))

    def test_insights_revision_tracks_scope_rollout_and_catalog_changes(self):
        server = Server(self.home)
        def report(**args):
            return server.call('context_insights', args, {})['_meta']['contextLite']
        first = report()
        revision = first['revision']
        self.assertEqual(report(since=revision), {'kind':'unchanged', 'revision':revision})
        self.assertNotEqual(report(meter_days=7, since=revision)['revision'], revision)
        self.assertEqual(report(since=revision)['kind'], 'unchanged')
        with self.path.open('ab') as stream:
            stream.write(encoded([tc(u(20), u(120, 45, 30, 6))]))
        appended = report(since=revision)
        self.assertEqual(appended['totals']['total_tokens'], 150)
        self.assertNotEqual(appended['revision'], revision)
        (self.home/'session_index.jsonl').write_bytes(encoded([{'id':'thread-1','thread_name':'新的标题'}]))
        server.store.sessions(force=True)
        renamed = report(since=appended['revision'])
        self.assertEqual(renamed['sessions'][0]['title'], '新的标题')
        self.path.unlink()
        server.store.sessions(force=True)
        deleted = report(since=renamed['revision'])
        self.assertEqual(deleted['sessions'], [])
        self.assertEqual(report(since=deleted['revision'])['kind'], 'unchanged')

    def test_mcp_metadata_and_ui_only_payload(self):
        server = Server(self.home)
        unbound = server.call('context_snapshot', {}, {})['_meta']['contextLite']
        self.assertEqual(unbound['kind'], 'unbound')
        reply = server.call('context_snapshot', {}, {'threadId':'thread-1'})
        self.assertNotIn('SYNTHETIC', json.dumps(reply['content']))
        data = reply['_meta']['contextLite']
        self.assertEqual(data['binding']['selection'], 'current_chat')
        self.assertEqual(data['report']['summary']['requests'], 1)
        self.assertEqual(server.call('context_snapshot', {'since':data['revision']}, {'threadId':'thread-1'})['_meta']['contextLite']['kind'], 'unchanged')
        for tool in server.dispatch({'jsonrpc':'2.0','id':1,'method':'tools/list'})['result']['tools']:
            if tool['name'] != 'context_panel':
                self.assertEqual(tool['_meta']['ui']['visibility'], ['app'])
        resource = server.dispatch({'jsonrpc':'2.0','id':2,'method':'resources/read','params':{'uri':RESOURCE}})['result']['contents'][0]
        self.assertIn('ui/initialize', resource['text'])
        self.assertNotIn('SYNTHETIC', resource['text'])
        self.assertEqual(resource['mimeType'], 'text/html;profile=mcp-app')

    def test_restored_sidebar_entry_opens_without_a_chat_binding(self):
        server = Server(self.home)
        tools = server.dispatch({'jsonrpc':'2.0','id':1,'method':'tools/list'})['result']['tools']
        entry = next(tool for tool in tools if tool['name'] == 'context_insights_panel')
        self.assertEqual(entry['title'], '会话汇总')
        self.assertEqual(entry['_meta']['openai/ui']['entrypoints'], [{'type':'global'}])
        self.assertEqual(entry['_meta']['ui'], {'visibility':['app'], 'resourceUri':INSIGHTS_RESOURCE})
        self.assertEqual({icon['theme'] for icon in entry['icons']}, {'light', 'dark'})
        for icon in entry['icons']:
            prefix, encoded_icon = icon['src'].split(',', 1)
            self.assertEqual(prefix, 'data:image/svg+xml;base64')
            self.assertIn(b'viewBox="0 0 20 20"', b64decode(encoded_icon, validate=True))
        resources = server.dispatch({'jsonrpc':'2.0','id':2,'method':'resources/list'})['result']['resources']
        self.assertEqual([resource['uri'] for resource in resources], [RESOURCE, INSIGHTS_RESOURCE])
        for uri in (INSIGHTS_RESOURCE, 'ui://codex-context-lite/insights-0.4.1.html',
                    'ui://codex-context-lite/insights-0.4.4.html', 'ui://codex-context-lite/insights-0.4.5.html'):
            resource = server.dispatch({'jsonrpc':'2.0','id':3,'method':'resources/read',
                                        'params':{'uri':uri}})['result']['contents'][0]
            self.assertIn('data-entrypoint="global"', resource['text'])
        self.assertEqual(server.call('context_insights_panel', {}, {})['_meta']['contextLite'], {'kind':'ready'})
        self.assertIsNone(server.store.scanned)

    def test_protocol_subprocess_utf8_no_home_writes(self):
        before = {str(p):p.read_bytes() for p in self.home.rglob('*') if p.is_file()}
        requests = [
            {'jsonrpc':'2.0','id':1,'method':'initialize','params':{'protocolVersion':'2025-11-25'}},
            {'jsonrpc':'2.0','method':'notifications/initialized'},
            {'jsonrpc':'2.0','id':2,'method':'tools/call','params':{'name':'context_snapshot','arguments':{},'_meta':{'threadId':'thread-1'}}},
            {'jsonrpc':'2.0','id':3,'method':'tools/call','params':{'name':'context_item','arguments':{'path':'/not/allowed'}}},
        ]
        env = dict(os.environ, CODEX_HOME=str(self.home), PYTHONIOENCODING='cp936')
        proc = subprocess.run([sys.executable, '-B', str(ROOT/'codex_context_mcp.py')], cwd=self.root,
                              input=encoded(requests, True), env=env, capture_output=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        responses = [json.loads(line) for line in proc.stdout.decode('utf-8').splitlines()]
        self.assertEqual([r['id'] for r in responses], [1,2,3])
        self.assertEqual(responses[1]['result']['_meta']['contextLite']['report']['summary']['requests'], 1)
        self.assertTrue(responses[2]['result']['isError'])
        after = {str(p):p.read_bytes() for p in self.home.rglob('*') if p.is_file()}
        self.assertEqual(before, after)


if __name__ == '__main__':
    unittest.main()
