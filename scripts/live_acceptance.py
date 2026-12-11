#!/usr/bin/env python3
"""Benchmark a real rollout using an isolated copy; never append to its source."""
import argparse
import html
import json
import shutil
import subprocess
import sys
import tempfile
import time
from collections import Counter
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from cclite.insights import ChatMetrics, scan_chat, measured_period
from cclite.live import LiveRollout, fingerprint
from cclite.parser import Analyzer, analyze
from cclite.report import render_html, script_json


def verify_insights_append(source, directory):
    copy = directory / 'metrics-tail.jsonl'
    with source.open('rb') as src:
        total = source.stat().st_size
        src.seek(max(0, total - 65536))
        src.readline()
        split = src.tell() if src.tell() < total else 0
        src.seek(0)
        with copy.open('wb') as out:
            remaining = split
            while remaining:
                chunk = src.read(min(remaining, 1 << 20))
                if not chunk:
                    raise ValueError('snapshot shorter than expected')
                out.write(chunk)
                remaining -= len(chunk)
        metrics = ChatMetrics(copy, False, False)
        metrics.refresh(((copy, None, fingerprint(copy)),))
        before = metrics.tail.bytes_read
        with copy.open('ab') as out:
            shutil.copyfileobj(src, out)
    state = ((copy, None, fingerprint(copy)),)
    assert metrics.tail.can_resume(state)
    start = time.perf_counter()
    updated = metrics.refresh(state)
    seconds = time.perf_counter() - start
    assert updated == scan_chat([(copy, total)], False, False)
    read = metrics.tail.bytes_read - before
    assert read == total - split
    return {'source_bytes':total, 'appended_bytes':total-split, 'parsed_bytes_read':read,
            'elapsed_seconds':seconds, 'matches_full_scan':True}


def expected_comparisons(report):
    """Independent presence counts and metering brackets for the DOM acceptance check."""
    def position(request):
        return min(request['line'], request.get('token_count_line', request['line']))

    def at(line):
        return Counter(i.get('content_ref', i['index']) for i in report['items']
                       if i['line'] <= line and (i['end_line'] is None or line < i['end_line']))

    readings = sorted((r for r in report['requests'] if not r['compaction'] and r['input_tokens'] is not None),
                      key=position)
    events = [e for e in report['events'] if e['kind']=='compaction']
    ordinary = sorted((r for r in report['requests'] if not r['compaction']), key=position)
    previous_pair = None
    checks = []
    for i, event in enumerate(events):
        line = event['line']
        before = next((r for r in reversed(readings) if position(r)<line), None)
        after = next((r for r in readings if position(r)>line), None)
        pair = (before and before['step'], after and after['step'])
        assert pair == (event['before_step'], event['after_step'])
        delta = after['input_tokens'] - before['input_tokens'] if before and after else None
        assert event['delta'] == (delta if previous_pair != pair else None)
        previous_pair = pair
        end = position(after) if after else report['summary']['lines']
        if i+1<len(events):
            end = min(end, events[i+1]['line']-1)
        left, right = at(line-1), at(line)
        counts = {'retained':None, 'removed':None, 'replacement':None,
                  'later':sum(line < item['line'] <= end for item in report['items'])}
        if event['history_available'] and event['prior_history_available']:
            counts.update(retained=sum((left & right).values()), removed=sum((left-right).values()),
                          replacement=sum((right-left).values()))
        elif event['history_available']:
            counts['replacement'] = sum(item['line']==line and item['end_line']!=line for item in report['items'])
        cut = next((e['line'] for e in report['events'] if e['line'] > line and e['kind'] in ('model','compaction')), float('inf'))
        follow = []
        for r in ordinary:
            if not line < position(r) < cut:
                continue
            if not r['model'] or not r['window'] or r['input_tokens'] is None:
                break
            if follow and (r['model'],r['window']) != (follow[0]['model'],follow[0]['window']):
                break
            follow.append(r)
            if Fraction(r['input_tokens']) / Fraction(r['window']) >= Fraction(4,5):
                break
        assert event['trend']['steps'] == [r['step'] for r in follow]
        trend = {'start':follow[0]['step'], 'end':follow[-1]['step'], 'count':len(follow),
                 'reached':follow[-1]['input_tokens'] * 5 >= follow[-1]['window'] * 4} if follow else None
        checks.append(dict(line=line, before=before and before['input_tokens'], after=after and after['input_tokens'],
                           before_step=pair[0], after_step=pair[1], delta=delta, counts=counts, trend=trend))
    return checks


def expected_cache_comparisons(report):
    def position(r):
        return r.get('context_line', r['line'])

    def largest_changes(left, right):
        # Compare membership at each endpoint and cancel exact copies by multiplicity.
        added, removed = {}, {}
        for item in report['items']:
            end = item['end_line']
            before = item['line'] <= left and (end is None or left < end)
            after = item['line'] <= right and (end is None or right < end)
            if before != after:
                group = added if after else removed
                group.setdefault(item.get('content_ref', item['index']), []).append(item)
        candidates = []
        for key in added.keys() | removed.keys():
            gain, loss = added.get(key, []), removed.get(key, [])
            paired = min(len(gain), len(loss))
            candidates.extend((i, True) for i in gain[paired:])
            candidates.extend((i, False) for i in loss[:len(loss)-paired])
        candidates.sort(key=lambda pair: (-pair[0]['estimate_tokens'], pair[0]['index']))
        return [{'line': i['line'], 'size':i['estimate_tokens'], 'added': added} for i, added in candidates[:3]]

    previous = None
    by_turn, expected = {}, {}
    for r in sorted((r for r in report['requests'] if not r['compaction']), key=position):
        size, cached = r['input_tokens'], r['usage']['cached_input_tokens']
        if size is None or cached is None or not 0 <= cached <= size:
            continue
        turn = r['turn_id']
        if size >= 10000 and cached * 2 < size:
            a = by_turn.get(turn, previous)
            expected[r['step']] = None if a is None else {
                'step':a['step'], 'relation':('轮次未记录' if not turn or not a['turn_id'] else
                                             '同轮' if turn == a['turn_id'] else '跨轮'),
                'cached':[a['usage']['cached_input_tokens'], cached],
                'changes':largest_changes(position(a), position(r))}
        if turn:
            by_turn[turn] = r
        previous = r
    return expected


def insight_locations(path, report):
    metrics = scan_chat([(path, path.stat().st_size)], False, False)
    events = [e for e in report['events'] if e['kind'] == 'compaction']
    ordinary = [r for r in report['requests'] if not r['compaction'] and r['input_tokens'] is not None and r['window']]
    def when(r):
        return (r.get('metered_at', r['timestamp']) or '')[:10]
    def order(r):
        return (Fraction(r['input_tokens']) / Fraction(r['window']), r.get('token_count_line', r['line']))
    checks = []
    for day in [None, *sorted(metrics['daily'])]:
        view = measured_period(metrics['daily'], day, day) if day else metrics
        expected = max((r for r in ordinary if day is None or when(r) == day), key=order, default=None)
        recent = next((e for e in reversed(events) if day is None or (e['timestamp'] or '')[:10] == day), None)
        peak, last = view['peak_occupancy'], view['latest_compaction']
        assert (peak and peak['step']) == (expected and expected['step'])
        assert (last and last['line']) == (recent and recent['line'])
        selected = [r for r in report['requests'] if not r['compaction'] and (not day or when(r)==day)]
        by_model = view['model_usage']
        assert {name for name, row in by_model.items() if row['requests']} == {r['model'] for r in selected}
        if day is None:
            speeds = [row['output_speed'] for row in by_model.values() if row.get('output_speed')]
            for key in ('samples', 'content_tokens', 'duration_ms'):
                assert sum(speed[key] for speed in speeds) == report['summary']['output_speed'][key]
        for model, subtotal in by_model.items():
            group = [r for r in selected if r['model']==model]
            valid = [r['usage'] for r in group if r['usage']['input_tokens'] is not None and
                     r['usage']['cached_input_tokens'] is not None and r['usage']['cached_input_tokens'] <= r['usage']['input_tokens']]
            outputs = [r['usage']['output_tokens'] for r in group if r['usage']['output_tokens'] is not None]
            assert subtotal['requests']==len(group) and subtotal['output_readings']==len(outputs)
            assert subtotal['uncached_readings']==len(valid)
            assert subtotal['uncached_input_tokens']==(sum(r['input_tokens']-r['cached_input_tokens'] for r in valid) if valid else None)
            assert subtotal['output_tokens']==(sum(outputs) if outputs else None)
            measured = [r for r in group if r['window'] and r['input_tokens'] is not None]
            top = max(measured,key=order,default=None)
            assert (subtotal['peak_occupancy'] or {}).get('step')==(top and top['step'])
        checks.append({'day':day, 'occupancy':peak, 'compaction':last, 'model_requests':len(selected), 'models':len(by_model)})
    return checks


BROWSER_CHECK = r'''
<script>
(() => {
  const result = {};
  const el = id => document.getElementById(id);
  const layout = () => document.body.getBoundingClientRect();
  try {
    const api = window.ContextReport;
    const patch = JSON.parse(el('benchmarkPatch').textContent);
    if (el('overviewView').hidden || !el('timelineCard').hidden) throw Error('Unexpected default tab');
    layout();
    result.first_layout_ms = Math.round(performance.now());
    result.requests = api.get().requests.length;
    const speed = api.get().summary.output_speed;
    const rate = reading => reading?.duration_ms ? (1000 * reading.content_tokens / reading.duration_ms).toFixed(1) + ' tok/s' : '—';
    const average = Array.from(el('timeRows').children).find(row => row.firstElementChild.textContent === '平均输出速度');
    if (el('activityOutputSpeed').textContent !== rate(speed.latest) ||
        average?.lastElementChild.textContent !== (speed.samples ? rate(speed) + ' · ' + speed.samples.toLocaleString('en-US') + ' 条回复' : '—'))
      throw Error('Displayed output speed or measured reply count differs from the trace');
    result.output_speed = {latest:rate(speed.latest), average:rate(speed), samples:speed.samples};
    el('timelineTab').click();
    if (el('timelineCard').hidden || !el('timeline').querySelector('.bar')) throw Error('Timeline did not open');
    const valid = api.get().requests.filter(r => !r.compaction && r.input_tokens != null && r.window > 0);
    if (valid.length) {
      const highest = valid.reduce((best,r)=>r.input_tokens/r.window>best.input_tokens/best.window?r:best);
      el('timelineOccupancyPeak').click();
      const bar = el('timeline').querySelector('.bar[aria-pressed="true"]');
      if (Number(bar?.dataset.step) !== highest.step || !bar.querySelector('title').textContent.includes((100*highest.input_tokens/highest.window).toFixed(2)+'%'))
        throw Error('Timeline selected an incorrect request/window for the occupancy peak');
      el('timelinePeak').click();
      if (Number(el('timeline').querySelector('.bar[aria-pressed="true"]')?.dataset.step) !== api.get().summary.peak?.step)
        throw Error('Incorrect raw input peak');
      result.timeline_peaks = {input_step:api.get().summary.peak.step, occupancy_step:highest.step};
    }
    // Measure completed navigation at a stable scroll position, independent of animation duration.
    document.documentElement.style.scrollBehavior = 'auto';
    const growth = el('timelineGrowth');
    if (!growth.disabled) {
      const start = performance.now();
      growth.click();
      layout();
      result.locate_comparison_ms = Math.round(performance.now() - start);
      result.pair = el('comparisonPair').textContent;
      result.delta = el('comparisonDelta').textContent;
      const bounds = el('comparisonToolbar').getBoundingClientRect();
      if (el('browserCard').hidden || !result.pair || bounds.bottom <= 0 || bounds.top >= window.innerHeight)
        throw Error('Comparison did not open in the visible browser tab');
    }
    const detail = el('itemRows').querySelector('details');
    if (detail) {
      detail.open = true;
      detail.querySelector('summary').focus({preventScroll:true});
    }
    const before = api.get().items.length;
    const focus = document.activeElement;
    const reading = detail ? detail.querySelector('summary') : el('comparisonToolbar');
    const top = reading.getBoundingClientRect().top;
    const append = performance.now();
    api.applyPatch(patch);
    layout();
    result.append_layout_ms = Math.round(performance.now() - append);
    if (api.get().items.length !== before + 1) throw Error('Append was not applied');
    if (result.pair) {
      result.selection_retained = result.pair === el('comparisonPair').textContent &&
        result.delta === el('comparisonDelta').textContent && el('changedItems').getAttribute('aria-pressed') === 'true';
      result.focus_retained = document.activeElement === focus;
      result.detail_retained = detail ? detail.isConnected && detail.open : null;
      const shift = reading.getBoundingClientRect().top - top;
      result.scroll_retained = Math.abs(shift) <= 1;
      if (!result.selection_retained || !result.focus_retained || result.detail_retained === false || !result.scroll_retained)
        throw Error('Historical comparison moved during append: ' + JSON.stringify({shift, ...result}));
    }
    const comparisons = JSON.parse(el('expectedCompressions').textContent);
    const fmt = value => value == null ? '—' : value.toLocaleString('en-US');
    result.compressions_checked = 0;
    result.trends_reached_80_percent = 0;
    for (const e of comparisons) {
      el('eventsTab').click();
      el('eventRows').querySelector('[data-compaction-line="'+e.line+'"]').click();
      if (el('browserCard').hidden || el('compactionDetail').hidden || el('compactBefore').textContent !== fmt(e.before) ||
          el('compactAfter').textContent !== fmt(e.after) ||
          el('compactDelta').textContent !== (e.delta > 0 ? '+' : '') + fmt(e.delta))
        throw Error('Incorrect measured inputs at L'+e.line);
      for (const [kind, expected] of Object.entries(e.counts)) {
        const button = el('compactKinds').querySelector('[data-kind="'+kind+'"]');
        if (button.querySelector('span').textContent !== fmt(expected)) throw Error('Incorrect '+kind+' count at L'+e.line);
        button.click();
        if (el('itemRows').querySelectorAll('details').length !== Math.min(50,expected || 0))
          throw Error('Incorrect '+kind+' rows at L'+e.line);
      }
      if (e.delta != null && (!result.largest_observed_drop || e.delta < result.largest_observed_drop.delta) && e.delta < 0)
        result.largest_observed_drop = e;
      if (e.trend) {
        if (el('compactTrendPlot').querySelector('polyline')?.points.length !== e.trend.count ||
            !el('compactTrendStart').textContent.includes('R'+e.trend.start+' ·') ||
            (e.trend.count>1 && !el('compactTrendEnd').textContent.includes('R'+e.trend.end+' ·')) ||
            el('compactTrendStatus').textContent.includes('已达 80%') !== e.trend.reached)
          throw Error('Incorrect post-compression trajectory at L'+e.line);
        if (e.trend.reached) result.trends_reached_80_percent++;
        result.last_observed_trend = {line:e.line, ...e.trend};
      }
      result.compressions_checked++;
    }
    const expectedCache = JSON.parse(el('expectedCache').textContent);
    result.cache_pairs = {checked:0, same_turn:0, cross_turn:0, missing_turn:0, no_prior:0};
    el('timelineTab').click();
    el('cacheDiagnostics').open = true;
    el('cacheSort').value = 'low';
    el('cacheSort').dispatchEvent(new Event('change'));
    const seen = new Set();
    do {
      const steps = [...el('cacheRows').querySelectorAll('button')].map(n=>n.textContent);
      for (const label of steps) {
        const e = expectedCache[label.slice(1)];
        if (e === undefined || seen.has(label)) throw Error('Unexpected cache request ' + label);
        seen.add(label);
        [...el('cacheRows').querySelectorAll('button')].find(n=>n.textContent===label).click();
        if (!e) {
          if (!el('cacheCompare').disabled) throw Error('Missing baseline offered for ' + label);
          result.cache_pairs.no_prior++;
          continue;
        }
        el('cacheCompare').focus(); el('cacheCompare').click();
        if (el('cacheComparison').hidden || el('comparisonPair').textContent !== 'R'+e.step+' → '+label ||
            !el('cacheBoundaries').textContent.includes(e.relation) ||
            !el('cacheCompareReadings').textContent.includes('缓存输入 '+fmt(e.cached[0])+' → '+fmt(e.cached[1])))
          throw Error('Wrong cache baseline or meter at ' + label);
        const rows = [...el('cacheTopChanges').querySelectorAll('li:has(strong)')];
        if (rows.length !== e.changes.length || rows.some((row, i) => {
          const item=e.changes[i];
          return !row.querySelector('strong').textContent.startsWith(item.added?'新增':'移除') ||
            !row.querySelector('strong').textContent.endsWith('L'+item.line) ||
            row.querySelector('span').textContent !== '≈'+(item.added?'+':'−')+fmt(item.size)+' Token';
        })) throw Error('Incorrect largest visible changes at ' + label);
        result.cache_pairs[e.relation==='同轮'?'same_turn':e.relation==='跨轮'?'cross_turn':'missing_turn']++;
        el('returnTimeline').click();
        if (document.activeElement!==el('cacheCompare')) throw Error('Lost cache selection at '+label);
      }
      if (el('cacheNext').disabled) break;
      el('cacheNext').click();
    } while (true);
    if (seen.size!==Object.keys(expectedCache).length) throw Error('Incomplete cache replay');
    result.cache_pairs.checked = seen.size;
    const locations = JSON.parse(el('insightLocations').textContent);
    result.insights_ranges_checked = locations.length;
    result.insights_jumps_checked = 0;
    for (const location of locations) {
      if (!location.day) {
        result.model_usage_checked = {ordinary_requests:location.model_requests, models:location.models, scopes:locations.length};
      }
      for (const action of ['occupancy','compaction']) {
        const anchor = location[action];
        if (!anchor) continue;
        if (!api.openInsightTarget(action,anchor)) throw Error('Unresolved Insights target at L'+anchor.line);
        if (action === 'occupancy') {
          if (!el('browserPosition').textContent.startsWith('R'+anchor.step+' ·') ||
              !el('browserReading').textContent.includes(fmt(anchor.input_tokens)+' / '+fmt(anchor.window)))
            throw Error('Unexpected peak request in detail');
          if (!location.day) result.peak_window_occupancy = {step:anchor.step, line:anchor.line, model:anchor.model,
            input:anchor.input_tokens, window:anchor.window, percent:Number((100*anchor.input_tokens/anchor.window).toFixed(2))};
        } else {
          if (el('compactionDetail').hidden || !el('browserPosition').textContent.startsWith('L'+anchor.line+' ·'))
            throw Error('Unexpected latest compression in detail');
          if (!location.day) result.latest_compaction_line = anchor.line;
        }
        result.insights_jumps_checked++;
      }
    }
  } catch (error) { result.error = error.message; }
  const pre = document.createElement('pre');
  pre.id = 'browser-check-results';
  pre.textContent = JSON.stringify(result);
  document.body.append(pre);
})();
</script>
'''


def renderer_metrics(browser, directory, report, patch, no_sandbox):
    page = directory / 'benchmark.html'
    appended = dict(report, **{k:v for k,v in patch.items() if k != 'arrays'})
    for name, suffix in patch['arrays'].items():
        appended[name] = report[name][:suffix['from']] + suffix['values']
    appendix = '<script id="benchmarkPatch" type="application/json">' + script_json(patch) + '</script>'
    appendix += '<script id="expectedCompressions" type="application/json">' + script_json(expected_comparisons(appended)) + '</script>'
    appendix += '<script id="expectedCache" type="application/json">' + script_json(expected_cache_comparisons(appended)) + '</script>'
    appendix += '<script id="insightLocations" type="application/json">' + script_json(insight_locations(Path(report['path']), appended)) + '</script>'
    with page.open('w', encoding='utf-8', newline='\n') as stream:
        stream.write(render_html(report).replace('</body>', appendix + BROWSER_CHECK + '</body>'))
    return browser_result(browser, directory, page, no_sandbox)


def browser_result(browser, directory, page, no_sandbox):
    cmd = [str(browser), '--headless', '--disable-background-networking', '--disable-component-update',
           '--disable-sync', '--no-first-run', '--no-default-browser-check', '--host-resolver-rules=MAP * ~NOTFOUND',
           '--user-data-dir=' + str(directory / 'profile'), '--window-size=1000,920', '--dump-dom']
    if no_sandbox:
        cmd.append('--no-sandbox')
    process = subprocess.run(cmd + [page.as_uri()], capture_output=True, timeout=90)
    marker = b'<pre id="browser-check-results">'
    after = process.stdout.partition(marker)[2]
    if process.returncode or not after:
        raise RuntimeError('Chromium did not finish the offline renderer check')
    metrics = json.loads(html.unescape(after.split(b'</pre>', 1)[0].decode('utf-8')))
    if 'error' in metrics:
        raise RuntimeError(metrics['error'])
    return metrics


def feed_layout(browser, directory, snapshot, first_page, no_sandbox):
    page = directory / 'feed.html'
    empty = Analyzer(Path('unbound')).snapshot()
    empty["source_snapshot"] = {"bytes": 0}
    payload = script_json(dict(report=snapshot, page=first_page))
    test = """<script id="feedPayload" type="application/json">""" + payload + """</script><script>
    const t = performance.now(), data = JSON.parse(document.getElementById('feedPayload').textContent);
    ContextActivity.useLive(async () => data.page);
    ContextActivity.seedPage(data.page);
    ContextReport.update(data.report);
    document.getElementById('activityRows').getBoundingClientRect();
    const pre = document.createElement('pre'); pre.id = 'browser-check-results';
    pre.textContent = JSON.stringify({ms: Math.round(performance.now()-t), rows: document.querySelectorAll('#activityRows .activity-card').length});
    document.body.append(pre);</script>"""
    page.write_text(render_html(empty).replace('</body>', test + '</body>'), encoding='utf-8')
    result = browser_result(browser, directory, page, no_sandbox)
    assert result['rows'] == len(first_page['entries'])
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--session',type=Path,required=True)
    parser.add_argument('--out',type=Path,default=ROOT/'reports'/'live-acceptance.json')
    parser.add_argument('--browser', type=Path, help='Also time the shared renderer with a local Chromium executable')
    parser.add_argument('--no-sandbox', action='store_true', help='For restricted local test environments only')
    args = parser.parse_args()
    original = args.session.stat()
    with tempfile.TemporaryDirectory(prefix='context-live-accept-') as tmp:
        directory = Path(tmp).resolve()
        path = directory/'rollout-copy.jsonl'
        shutil.copyfile(args.session,path)
        live = LiveRollout(path)
        started = time.perf_counter();feed = live.payload(view="activity");initial_seconds = time.perf_counter()-started
        first = live.payload()
        history = live.payload(feed['revision'], "history")
        browser_view = live.payload(history['revision'], "browser")
        assert not feed['report']['requests'] and 'items' not in history['patch']['arrays']
        summary = first['report']['summary']
        assert summary == analyze(path)['summary']
        started = time.perf_counter();unchanged = live.payload(first['revision']);unchanged_seconds = time.perf_counter()-started
        assert unchanged['kind'] == 'unchanged'
        addition = {'timestamp':'2026-12-06T10:00:00Z','type':'response_item',
                    'payload':{'type':'message','role':'user','content':[{'text':'Synthetic append only in temporary benchmark copy.'}]}}
        with path.open('a',encoding='utf-8',newline='\n') as stream:
            stream.write(json.dumps(addition)+'\n')
        started = time.perf_counter();feed_patch = live.payload(feed['revision'], "activity");append_seconds = time.perf_counter()-started
        patch = live.payload(first['revision'])
        item_patch = live.payload(browser_view['revision'], "browser")
        assert patch['kind']=='patch'
        assert patch['patch']['arrays']['requests']['values']==[]
        assert len(patch['patch']['arrays']['items']['values'])==1
        result = {'summary':summary,'initial_seconds':initial_seconds,'unchanged_seconds':unchanged_seconds,
                  'append_seconds':append_seconds,'unchanged_bytes':len(json.dumps(unchanged).encode('utf-8')),
                  'initial_payload_bytes':len(json.dumps(first,ensure_ascii=False).encode('utf-8')),
                  'append_payload_bytes':len(json.dumps(patch,ensure_ascii=False).encode('utf-8')),
                  'batch_summary_matches':True}
        def size(packet):
            return len(json.dumps(packet, ensure_ascii=False).encode('utf-8'))
        result['native_views'] = {'first_feed_bytes':size(feed), 'rows':len(feed['first_page']['entries']),
                                  'history_upgrade_bytes':size(history), 'browser_upgrade_bytes':size(browser_view),
                                  'feed_append_bytes':size(feed_patch), 'browser_append_bytes':size(item_patch),
                                  'unchanged_feed_bytes':size(live.payload(feed_patch['revision'], "activity"))}
        result['insights_append'] = verify_insights_append(args.session, directory)
        if args.browser:
            result['browser'] = renderer_metrics(args.browser, directory, first['report'], patch['patch'], args.no_sandbox)
            for name, data in (('full', first), ('feed', feed)):
                result['native_views'][name + '_parse_layout'] = feed_layout(args.browser, directory, data['report'], feed['first_page'], args.no_sandbox)
        final = args.session.stat()
        result['source_modified'] = (final.st_size, final.st_mtime_ns) != (original.st_size, original.st_mtime_ns)
        if result['source_modified']:
            raise RuntimeError('Source size or modification time changed during benchmark')
        args.out.parent.mkdir(parents=True,exist_ok=True)
        args.out.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
        print(json.dumps(result,ensure_ascii=False,indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
