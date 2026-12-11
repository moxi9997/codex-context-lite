#!/usr/bin/env python3
"""Exercise the installed plugin through Codex app-server in an isolated home.

Only a disposable ephemeral test thread is initialized; no turn/model generation
is started. This verifies the runtime, not desktop UI.
"""
import argparse
import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from cclite import __version__
from cclite.cli import command_for, decode_output
from tests.build_fixtures import META, context, event, record, tc, timed_reply, u
from tests.test_live import encoded


class Client:
    def __init__(self, executable, env, cwd, stderr):
        self.process = subprocess.Popen(command_for(executable, ['app-server']), env=env, cwd=cwd,
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=stderr,
                                        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        self.inbox = queue.Queue()
        self.serial = 0
        def read():
            for line in self.process.stdout:
                try:
                    self.inbox.put(json.loads(line.decode('utf-8')))
                except ValueError:
                    continue
            self.inbox.put(None)
        self.reader = threading.Thread(target=read, daemon=True)
        self.reader.start()

    def call(self, method, params):
        self.serial += 1
        self.process.stdin.write((json.dumps({'id':self.serial,'method':method,'params':params})+'\n').encode('utf-8'))
        self.process.stdin.flush()
        while True:
            result = self.inbox.get(timeout=30)
            if result is None:
                raise RuntimeError('Codex app-server closed stdout')
            if result.get('id') == self.serial:
                if 'error' in result:
                    raise RuntimeError(str(result['error']))
                return result['result']

    def close(self):
        self.process.stdin.close()
        self.process.terminate()
        try:
            self.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait(timeout=5)
        self.process.stdout.close()
        self.reader.join(timeout=1)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--marketplace',type=Path,default=ROOT/'dist'/'codex-context-lite-marketplace')
    parser.add_argument('--out',type=Path,default=ROOT/'reports'/'native-mcp-check.json')
    args = parser.parse_args()
    executable = shutil.which('codex')
    if not executable:
        print('codex unavailable: skipped runtime test')
        return 0
    with tempfile.TemporaryDirectory(prefix='context-native-mcp-') as tmp:
        base = Path(tmp);home = base/'home';home.mkdir()
        (home/'config.toml').write_text('check_for_update_on_startup = false\n[analytics]\nenabled = false\n[feedback]\nenabled = false\n',encoding='utf-8')
        env = dict(os.environ,CODEX_HOME=str(home),RUST_LOG='codex_mcp=debug,codex_rmcp_client=debug')
        env.pop('OPENAI_API_KEY',None)
        for arguments in (
            ['plugin','marketplace','add',str(args.marketplace.resolve()),'--json'],
            ['plugin','add','codex-context-lite@codex-context-lite-local','--json'],
        ):
            result = subprocess.run(command_for(executable,arguments),cwd=base,env=env,capture_output=True,timeout=30,
                                    creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            if result.returncode:
                raise RuntimeError(decode_output(result.stderr))
        with (base/'stderr.log').open('wb') as stderr:
            client = Client(executable,env,base,stderr)
            try:
                initialized = client.call('initialize',{'clientInfo':{'name':'context-lite-test','version':__version__},
                                                       'capabilities':{'experimentalApi':True}})
                inventory = client.call('mcpServerStatus/list',{'detail':'full'})
                servers = inventory.get('data',[])
                server = next((s for s in servers if 'context-lite' in s.get('name','')),None)
                if not server:
                    raise AssertionError('Installed MCP missing: '+json.dumps(inventory,ensure_ascii=False))
                tools = server.get('tools',{})
                panel = next((t for t in tools.values() if t.get('name')=='context_panel'),None)
                if not panel:
                    raise AssertionError('Panel tool missing: '+json.dumps(server,ensure_ascii=False))
                assert panel['_meta']['openai/ui']['entrypoints']==[{'type':'thread'}]
                assert panel['_meta']['ui']['resourceUri'].startswith('ui://')
                sidebar = next(t for t in tools.values() if t.get('name') == 'context_insights_panel')
                assert sidebar['title'] == '会话汇总'
                assert sidebar['_meta']['openai/ui']['entrypoints'] == [{'type':'global'}]
                icon_themes = sorted(icon['theme'] for icon in sidebar['icons'])
                assert icon_themes == ['dark', 'light']
                assert all(icon['src'].startswith('data:image/svg+xml;base64,') for icon in sidebar['icons'])
                sidebar_uri = sidebar['_meta']['ui']['resourceUri']
                assert {item['uri'] for item in server['resources']} == {panel['_meta']['ui']['resourceUri'], sidebar_uri}
                data_tool = next(t for t in tools.values() if t.get('name')=='context_snapshot')
                assert data_tool['_meta']['ui']['visibility']==['app']
                thread = client.call('thread/start',{'cwd':str(base),'ephemeral':True,
                                                     'approvalPolicy':'never','sandbox':'read-only'})
                tid = thread['thread']['id']
                for uri, control in ((panel['_meta']['ui']['resourceUri'], 'cacheCompare'), (sidebar_uri, 'insightsPeriods')):
                    resource = client.call('mcpServer/resource/read', {'threadId':tid, 'server':server['name'], 'uri':uri})
                    body = resource['contents'][0]['text']
                    assert f'data-version="{__version__}"' in body and f'id="{control}"' in body
                    if uri == panel['_meta']['ui']['resourceUri']:
                        assert all(f'id="{node}"' in body for node in ('timelineSnippet','browserSnippet','snippetFormat',
                                                                       'capacity', 'rangeAnalysis', 'sessionFindings',
                                                                       'phaseTrace', 'cacheIncidents', 'trimOutput', 'findGo'))
                    else:
                        assert 'id="taskCompare"' in body and 'id="phaseConfirm"' in body
                day = home/'sessions'/'2026'/'01'/'01'
                day.mkdir(parents=True,exist_ok=True)
                meta = dict(META,payload=dict(META['payload'],id=tid,session_id=tid))
                path = day/'rollout-native-fixture.jsonl'
                old_schema = [{'name':'old-schema','description':'本地测试' * 120 + ' original end'}]
                path.write_bytes(encoded([meta, context(), event('response_item', {'type':'additional_tools', 'tools':old_schema}),
                                          record(), tc()]))
                title = '本地测试聊天'
                (home/'session_index.jsonl').write_bytes(encoded([{'id':tid,'thread_name':title}]))
                listing = client.call('mcpServer/tool/call',{'threadId':tid,'server':server['name'],
                                                           'tool':'context_sessions','arguments':{}})
                current = listing['_meta']['contextLite']['sessions'][0]
                assert current['is_current'] and current['thread_id'] == tid and current['title'] == title
                assert title not in json.dumps(listing['content'],ensure_ascii=False)
                snapshot = client.call('mcpServer/tool/call',{'threadId':tid,'server':server['name'],
                                                            'tool':'context_snapshot','arguments':{}})
                data = snapshot.get('_meta',{}).get('contextLite')
                if not data:
                    raise AssertionError('MCP UI result metadata missing: '+json.dumps(snapshot,ensure_ascii=False)[:1000])
                if 'binding' not in data:
                    raise AssertionError('Current chat binding missing: '+json.dumps(data,ensure_ascii=False))
                assert data['binding']['selection']=='current_chat'
                assert data['binding']['thread_id']==tid
                assert data['binding']['source_id']==current['source_id']
                assert data['binding']['title']==title
                assert data['report']['summary']['requests']==1
                def panel_call(name, **arguments):
                    result = client.call('mcpServer/tool/call', {'threadId':tid, 'server':server['name'],
                                                                'tool':name, 'arguments':arguments})
                    return result['_meta']['contextLite']
                feed = panel_call('context_snapshot', view='activity')
                assert 'first_page' in feed and not feed['report']['requests'] and not feed['report']['items']
                hist = panel_call('context_snapshot', view='history', since=feed['revision'])
                assert hist['patch']['arrays']['requests']['values'][0]['step'] == 1 and 'items' not in hist['patch']['arrays']
                items = panel_call('context_snapshot', view='browser', since=hist['revision'])
                assert list(items['patch']['arrays']) == ['items']
                replay = panel_call('context_activity', generation=feed['generation'], turn_id='t1')
                assert any(row.get('step') == 1 for row in replay['entries'])
                launch = client.call('mcpServer/tool/call',{'threadId':tid,'server':server['name'],
                                                           'tool':'context_insights_panel','arguments':{}})
                assert launch['_meta']['contextLite'] == {'kind':'ready'}
                overview = client.call('mcpServer/tool/call',{'threadId':tid,'server':server['name'],
                                                            'tool':'context_insights','arguments':{}})
                insights = overview['_meta']['contextLite']
                assert len(insights['sessions']) == 1 and insights['totals'] == data['report']['summary']['totals']
                assert len(insights['projects']) == 1 and insights['projects'][0]['cwd'] == meta['payload']['cwd']
                assert insights['composition'] == {'sessions':1, 'cached_input_tokens':40, 'uncached_input_tokens':60, 'output_tokens':20}
                checked = client.call('mcpServer/tool/call',{'threadId':tid,'server':server['name'],
                                      'tool':'context_insights','arguments':{'since':insights['revision']}})
                assert checked['_meta']['contextLite'] == {'kind':'unchanged', 'revision':insights['revision']}
                assert title not in json.dumps(overview['content'],ensure_ascii=False)
                old_item = next(row for row in data['report']['items'] if row['category']=='tools')
                with path.open('ab') as stream:
                    stream.write(encoded([event('response_item', {'type':'additional_tools','tools':[{'name':'replacement'}]}),
                                          record('r2', value=u(240)), tc(u(240), u(340,80,40,10))]))
                changed = client.call('mcpServer/tool/call', {'threadId':tid, 'server':server['name'],
                                      'tool':'context_snapshot', 'arguments':{'since':data['revision']}})['_meta']['contextLite']
                assert changed['kind']=='patch' and changed['generation']==data['generation']
                suffix = changed['patch']['arrays']['items']
                assert suffix['values'][old_item['index'] - suffix['from']]['end_line'] == 6
                expanded = client.call('mcpServer/tool/call', {'threadId':tid, 'server':server['name'], 'tool':'context_item',
                                       'arguments':{'source_id':current['source_id'], 'index':old_item['index'],
                                                    'generation':data['generation']}})
                assert json.loads(expanded['_meta']['contextLite']['text'])==old_schema
                assert 'original end' not in json.dumps(expanded['content'])
                def snapshot_since(revision):
                    response = client.call('mcpServer/tool/call', {
                        'threadId':tid, 'server':server['name'], 'tool':'context_snapshot',
                        'arguments':{'since':revision}})
                    return response['_meta']['contextLite']

                opaque = 'ciphertext-from-temporary-fixture'
                original = '合成摘要' * 130 + ' original end'
                with path.open('ab') as stream:
                    stream.write(encoded([event('compacted', {'replacement_history':[
                        {'type':'compaction', 'encrypted_content':opaque},
                        {'type':'compaction', 'content':[], 'summary':[{'text':original}]}]})]))
                pending = snapshot_since(changed['revision'])
                first = pending['patch']['events'][-1]
                assert (first['before_input'], first['after_step'], first['encrypted_summaries']) == (240, None, 1)
                assert opaque not in json.dumps(pending)
                summary_item = next(r for r in pending['patch']['arrays']['items']['values'] if r.get('compaction_summary'))
                with path.open('ab') as stream:
                    stream.write(encoded([event('compacted', {'replacement_history':[]}),
                                          record('r3', value=u(80)), tc(u(80), u(420))]))
                measured = snapshot_since(pending['revision'])
                compactions = [e for e in measured['patch']['events'] if e['kind']=='compaction']
                assert [(e['group_size'], e['before_input'], e['after_input'], e['delta']) for e in compactions] == [
                    (2, 240, 80, -160), (2, 240, 80, None)]
                original_response = client.call('mcpServer/tool/call', {
                    'threadId':tid, 'server':server['name'], 'tool':'context_item',
                    'arguments':{'source_id':current['source_id'], 'index':summary_item['index'],
                                 'generation':data['generation']}})
                assert original_response['_meta']['contextLite']['text'] == original
                assert 'original end' not in json.dumps(original_response['content'])
                updated = client.call('mcpServer/tool/call', {
                    'threadId':tid,'server':server['name'],'tool':'context_insights',
                    'arguments':{'since':insights['revision']}})['_meta']['contextLite']
                session = updated['sessions'][0]
                assert session['source_id'] == current['source_id']
                peak = session['peak_occupancy']
                assert (peak['response_id'], peak['step'], peak['input_tokens'], peak['window']) == ('r2',2,240,1000)
                assert session['latest_compaction']['line'] == compactions[-1]['line']
                assert [e['trend'] for e in compactions] == [
                    {'steps':[], 'stop':'compaction'}, {'steps':[3], 'stop':'end'}]
                model = next(row for row in updated['model_usage'] if row['model'] == 'test-model')
                assert (model['requests'], model['uncached_input_tokens'], model['output_tokens']) == (3, 300, 60)
                assert model['peak_occupancy'] == session['peak_occupancy']
                assert model in updated['projects'][0]['model_usage']
                with path.open('ab') as stream:
                    stream.write(encoded([event('event_msg', {'type':'task_started', 'turn_id':'tools'}),
                                          event('response_item', {'type':'function_call', 'name':'fixture-wait',
                                                                  'call_id':'pending', 'turn_id':'tools',
                                                                  'arguments':'read native fixture'})]))
                waiting = snapshot_since(measured['revision'])
                outstanding = waiting['patch']['activity']['pending_tools']
                assert len(outstanding) == 1 and outstanding[0]['label'] == 'fixture-wait'
                with path.open('ab') as stream:
                    stream.write(encoded([event('response_item', {'type':'function_call_output', 'call_id':'pending',
                                                                  'turn_id':'tools', 'output':'native output'})]))
                finished = snapshot_since(waiting['revision'])
                assert not finished['patch']['activity']['pending_tools']
                output_item = next(r for r in finished['patch']['arrays']['items']['values'] if r['category'] == 'tool')
                assert output_item['call_line'] == outstanding[0]['line']
                for index, expected in [(output_item['index'], 'native output'), (output_item['call_index'], 'read native fixture')]:
                    expanded = client.call('mcpServer/tool/call', {'threadId':tid, 'server':server['name'],
                                           'tool':'context_item', 'arguments':{'source_id':current['source_id'],
                                           'index':index, 'generation':data['generation']}})
                    assert expanded['_meta']['contextLite']['text'] == expected
                    assert expected not in json.dumps(expanded['content'])
                with path.open('ab') as stream:
                    message = timed_reply('timed-native', 75, 1767225600000, 1767225601500)
                    stream.write(encoded([message, message]))
                reply = snapshot_since(finished['revision'])['patch']['summary']['output_speed']
                assert (reply['samples'],reply['tokens_per_second'],reply['latest']['content_tokens']) == (1,50,75)
                usage = client.call('mcpServer/tool/call', {
                    'threadId':tid,'server':server['name'],'tool':'context_insights','arguments':{}})['_meta']['contextLite']
                by_model = next(r for r in usage['model_usage'] if r['model']=='test-model')
                assert (by_model['output_speed']['samples'], by_model['output_speed']['tokens_per_second']) == (1,50)
                weeks = client.call('mcpServer/tool/call', {'threadId':tid, 'server':server['name'],
                    'tool':'context_insights','arguments':{'meter_date':reply['latest']['completed_at'][:10]}
                    })['_meta']['contextLite']['comparison']
                assert weeks['current']['requests'] > 0 and weeks['current']['output_speed']['tokens_per_second'] == 50
                assert weeks['previous']['average_uncached'] is None
                search_tool = next(t for t in tools.values() if t.get('name')=='context_search')
                assert search_tool['_meta']['ui']['visibility'] == ['app']
                fixture_path = 'src/中文目录/native-fixture.py'
                with path.open('ab') as stream:
                    stream.write(encoded([event('event_msg', {'type':'item_completed','turn_id':'tools','item':{
                        'type':'FileChange','id':'native-search','duration_ms':250,'changes':{fixture_path:{'type':'update'}}}})]))
                found = client.call('mcpServer/tool/call', {'threadId':tid, 'server':server['name'],
                                    'tool':'context_search','arguments':{'query':'native-fixture.py'}})
                hit, = found['_meta']['contextLite']['entries']
                assert hit['source_id'] == current['source_id'] and fixture_path not in json.dumps(found['content'],ensure_ascii=False)
                located = client.call('mcpServer/tool/call', {'threadId':tid,'server':server['name'],
                                      'tool':'context_activity','arguments':{'source_id':hit['source_id'],
                                      'generation':data['generation'],'query':'#'+str(hit['line']),'anchor':hit['anchor']}})
                assert located['_meta']['contextLite']['entries'][0]['paths'] == [fixture_path]
                current_report = client.call('mcpServer/tool/call', {'threadId':tid, 'server':server['name'],
                                             'tool':'context_snapshot','arguments':{}})['_meta']['contextLite']['report']
                slow = next(s for s in current_report['tool_intervals'] if s['line'] == hit['line'])
                assert slow['anchor'] == hit['anchor'] and slow['duration_ms'] == 250
                generation = data['generation']
                opened = current_report['summary']['lines']
                files = panel_call('context_activity', generation=generation, group='file', query='native-fixture.py')
                location, = files['entries']
                file_history = panel_call('context_activity', generation=generation, group='file', subject=location['name'])
                assert file_history['entries'][0]['anchor'] == hit['anchor']
                with path.open('ab') as stream:
                    stream.write(encoded([event('event_msg', {'type':'item_completed','turn_id':'tools','item':{
                        'type':'CommandExecution','id':'history-failure','command':['fixture-program','--check'],'exit_code':2}})]))
                observed = panel_call('context_snapshot', view='activity', opened_line=opened, opened_generation=generation)
                assert observed['observation']['failures'] == 1
                new_failure, = panel_call('context_activity', kind='failure', generation=generation, failed_after=opened)['entries']
                exact, = panel_call('context_activity', generation=generation, group='program', subject='fixture-program')['entries']
                assert new_failure['line'] == exact['line'] and exact['exit_code'] == 2
                with path.open('ab') as stream:
                    stream.write(encoded([record('ranked-result', 'tools', u(150))]))
                rank_report = panel_call('context_snapshot', view='history')['report']
                point = next(r for r in rank_report['failure_points'] if r['line'] == new_failure['line'])
                evidence, = panel_call('context_activity', generation=generation, query='#' + str(point['line']),
                                       anchor=point['anchor'])['entries']
                assert evidence['anchor'] == point['anchor'] and evidence['exit_code'] == new_failure['exit_code']
                ranked = next(row for row in rank_report['tool_residency']['top'] if row['line'] == output_item['line'])
                assert rank_report['items'] == [] and ranked['last']['item_index'] == output_item['index']
                assert rank_report['requests'][ranked['last']['step']-1]['response_id'] == 'ranked-result'
                assert panel_call('context_item', generation=generation, index=ranked['last']['item_index'])['text'] == 'native output'
                lookup = dict(generation=generation, retry_group=new_failure['retry_group'], retry_line=new_failure['line'])
                assert panel_call('context_activity', **lookup)['count'] == 0
                with path.open('ab') as stream:
                    command = {'type':'CommandExecution', 'id':'history-retry', 'command':['fixture-program','--check']}
                    stream.write(encoded([event('event_msg', {'type':'item_started','turn_id':'tools','item':command}),
                        event('event_msg', {'type':'item_completed','turn_id':'tools','started_at_ms':1767225610000,
                              'completed_at_ms':1767225611000,
                              'item':dict(command, exit_code=0, aggregated_output='native retry result')})]))
                retry = panel_call('context_activity', **lookup)
                assert retry['count'] == retry['successes'] == 1 and retry['first_success'] == retry['latest']
                match, = panel_call('context_activity', query='#' + str(retry['latest']['line']), generation=generation,
                                    anchor=retry['latest']['anchor'])['entries']
                assert match['exit_code'] == 0 and match['result_excerpt'] == 'native retry result'
                with path.open('ab') as stream:
                    stream.write(encoded([event('event_msg', {'type':'item_completed', 'turn_id':'tools',
                        'started_at_ms':1767225612000, 'completed_at_ms':1767225612025,
                        'item':{'type':'Reasoning', 'id':'timed-item'}})]))
                history = panel_call('context_snapshot', source_id=current['source_id'], view='history')['report']
                span = history['phase_intervals'][-1]
                record_type = history['log_rows'][span['line'] - 1][0]
                assert history['log_types'][record_type] == 'event_msg.item_completed.Reasoning'
                assert span['end_ms'] - span['start_ms'] == 25
                phase = panel_call('context_insights', phase_source=current['source_id'])
                assert phase['source_id'] == current['source_id']
                assert any(r[2] == 'command' and r[5] == 0 and r[7] == retry['origin']['result_line'] for r in phase['points'])
                result = {'scope':'temporary CODEX_HOME only','desktop_ui_tested':False,
                          'phase_clock_to_source_verified':True, 'scoped_retry_evidence_verified':True,
                          'snippet_controls_and_offline_template_delivered':True,
                          'failed_command_to_later_result_verified':True,
                          'ranked_tool_output_to_snapshot_verified':True,
                          'new_failure_to_program_history_verified':True, 'file_history_to_log_verified':True,
                          'resource_html_version':__version__, 'weekly_comparison_verified':True, 'slow_tool_anchor_verified':True,
                          'runtime':initialized,'server_name':server['name'],'tool_count':len(tools),
                          'thread_entrypoint_preserved':True,'global_entrypoint_preserved':True,
                          'app_only_visibility_preserved':True, 'search_hit_opens_verified_activity':True,
                          'host_thread_id_forwarded':True,'ui_result_meta_preserved':True,
                          'selector_title_and_current_identity_preserved':True,
                          'removed_item_original_verified_after_patch':True,
                          'pending_compaction_filled_and_grouped_once':True,
                          'compaction_summary_original_verified_after_replacement':True,
                          'opaque_summary_excluded':True,
                          'overview_peak_and_latest_compaction_resolve':True,
                          'compaction_trend_endpoints_verified':True, 'per_model_usage_verified':True,
                          'progressive_snapshot_and_turn_replay_verified':True,
                          'pending_tool_lifecycle_verified':True, 'tool_original_call_and_result_verified':True,
                          'appended_reply_speed_and_model_rollup_verified':True,
                          'insights_ui_only_totals_verified':True, 'project_composition_and_revision_verified':True,
                          'resource_uri':panel['_meta']['ui']['resourceUri'],
                          'global_resource_uri':sidebar_uri, 'sidebar_icon_themes':icon_themes,
                          'resources':server.get('resources',[])}
            finally:
                client.close()
                stderr.flush()
                if sys.exc_info()[0]:
                    print((base/'stderr.log').read_text(encoding='utf-8',errors='replace')[-4000:],file=sys.stderr)
        args.out.parent.mkdir(parents=True,exist_ok=True)
        args.out.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
        print(json.dumps(result,ensure_ascii=False,indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
