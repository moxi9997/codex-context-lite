/* Shared renderer for the offline report and Codex MCP Apps. */
(() => {
  'use strict';

  const $ = id => document.getElementById(id);
  const reportTabs = Array.from(document.querySelectorAll('.report-tabs [role="tab"]'));
  const setText = (id, value) => { $(id).textContent = value; };
  const number = value => value == null ? '—' : value.toLocaleString('en-US');
  const compact = value => {
    if (value == null) return '—';
    for (const [scale, unit] of [[1e9, 'B'], [1e6, 'M'], [1e3, 'k']]) {
      if (Math.abs(value) >= scale) return (value / scale).toFixed(1).replace(/\.0$/, '') + unit;
    }
    return number(Math.round(value));
  };
  const percent = ratio => ratio == null ? '—' : (ratio * 100).toFixed(1) + '%';
  const seconds = value => value == null ? '—' : value.toFixed(2);
  const signed = (value, format = number) => (value > 0 ? '+' : '') + format(value);
  const sum = values => values.reduce((total, value) => total + value, 0);

  const EVENT = {
    compaction: {name: '压缩', color: '#ef4444', symbol: 'C'},
    model: {name: '模型切换', color: '#8b5cf6', symbol: 'M'},
    abort: {name: '中止', color: '#df781b', symbol: '!'},
    skill: {name: '技能注入', color: '#f59e0b', symbol: 'S'},
    settings: {name: '聊天设置', color: '#64748b'},
  };

  let report = JSON.parse($('reportData').textContent);
  let selectedStep = null;
  let comparisonStep = null;
  const ITEM_PAGE_SIZE = 50;
  let residencyOrigin = null;
  let timelineOrigin = null;
  let cachePage = 0, cacheRequest = null;
  let comparingCache = false, slowOrigin = null;
  let changesOnly = false;
  let cachedView = null;
  let compactionLine = null;
  let compactionKind = 'retained';
  let cachedCompaction = null;
  let hoveredStep = null;
  let category = 'system';
  let itemPage = 0;
  let sourceFile = null;
  let expandInPanel = null;
  let loadReplay = null, replayTurn = null, replayCursor = 0, replaySerial = 0;
  let replayOrigin = 0;
  let pendingFocus = null;
  let mode = 'step';
  let delta = false;
  let occupancyAxis = false;
  let adaptive = true;
  let showOverview = true;
  let start = 0;
  let groups = [];
  let eventsByStep = new Map();
  let overviewPlot = null;

  function element(tag, className, value) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (value != null) node.textContent = value;
    return node;
  }

  function svg(tag, attributes = {}, value) {
    const node = document.createElementNS('http://www.w3.org/2000/svg', tag);
    for (const [key, attr] of Object.entries(attributes)) node.setAttribute(key, attr);
    if (value != null) node.textContent = value;
    return node;
  }

  function dot(color) {
    const node = element('i', 'dot');
    node.style.background = color;
    node.setAttribute('aria-hidden', 'true');
    return node;
  }

  function statRow(host, label, value, title) {
    const row = element('div', 'statrow');
    row.append(element('span', '', label), element('b', '', value));
    if (title) row.title = title;
    host.append(row);
  }

  function emptyRow(host, count, value) {
    const row = element('tr');
    const cell = element('td', 'empty', value);
    cell.colSpan = count;
    row.append(cell);
    host.append(row);
  }

  function duration(value) {
    if (value == null) return '—';
    if (value < 60) return Math.round(value) + 's';
    const [days, hours, minutes] = [Math.floor(value / 86400), Math.floor(value % 86400 / 3600), Math.floor(value % 3600 / 60)];
    return days ? days + 'd ' + hours + 'h' : hours ? hours + 'h ' + minutes + 'm' : minutes + 'm';
  }

  function shortTime(timestamp, withSeconds = false) {
    return timestamp ? timestamp.slice(5, withSeconds ? 19 : 16).replace('T', ' ') : '—';
  }

  function measureTurnCoverage() {
    const first = Date.parse(report.summary.start);
    const last = Date.parse(report.summary.end);
    if (!(last > first)) return null;
    const intervals = report.turns.filter(turn => turn.start && turn.end)
      .map(turn => [Math.max(first, Date.parse(turn.start)), Math.min(last, Date.parse(turn.end))])
      .filter(([begin, end]) => end > begin).sort((a, b) => a[0] - b[0]);
    if (!intervals.length) return null;
    return coveredMilliseconds(intervals) / (last - first);
  }

  function stack(barId, legendId, values, total, options = {}) {
    const bar = $(barId);
    const legend = $(legendId);
    bar.replaceChildren();
    legend.replaceChildren();

    function addSegment(label, color, amount, {estimate = false, className = '', action} = {}) {
      const amountText = amount == null ? '—' : (estimate ? '≈' : '') + number(amount);
      const part = total > 0 && amount != null ? amount / total : null;
      const title = label + ' · ' + amountText + (estimate ? ' tokens estimate' : ' tokens');
      if (part > 0) {
        const segment = element('div', 'segment ' + className);
        segment.style.width = 100 * part + '%';
        if (!className) segment.style.background = color;
        segment.title = title;
        bar.append(segment);
      }
      if (className === 'free') return;
      const denominator = options.usedInput ?? total;
      const share = denominator > 0 && amount != null ? amount / denominator : null;
      const item = element(action ? 'button' : 'div', 'legend-row');
      item.title = title;
      if (action) item.onclick = action;
      const value = element('span', 'val', amountText);
      if (share != null) value.append(element('span', 'pct', ' · ' + (estimate ? '≈' : '') + percent(share)));
      item.append(dot(color), element('span', 'name', label), value);
      legend.append(item);
    }

    report.categories.forEach((entry, index) => {
      const canBrowse = options.step || (options.liveFallback && entry.key === 'tool');
      const action = canBrowse ? () => {
        category = entry.key;
        if (category === 'tool') {
          $('itemSort').value = 'large';
          $('itemSearch').value = '';
        }
        if (options.step) pickStep(options.step, true);
        else $('live').click();
        selectTab($('browserTab'), $('browserTitle'));
      } : undefined;
      addSegment(entry.key === 'tool' ? '工具结果' : entry.name, entry.color, options.unknown ? null : values[index] || 0, {estimate: true, action});
    });
    if (options.uncategorized > 0) {
      addSegment('未分类计量', '#a2a8b5', options.uncategorized, {className: 'unknown'});
    }
    if (options.free != null) {
      addSegment('剩余窗口', '#a2a8b5', options.free, {className: 'free'});
    }
    if (!bar.childElementCount) bar.append(element('span', 'stack-empty small', '暂无上下文计量'));
  }

  function renderSessionTitle() {
    const info = report.summary;
    const meta = report.meta;

    const workspace = typeof meta.cwd === 'string' ? meta.cwd.split(/[\\/]+/).filter(Boolean).pop() : '';
    const last = report.requests[report.requests.length - 1];
    const identity = typeof meta.session_id === 'string' ? meta.session_id : typeof meta.id === 'string' ? meta.id : '';
    const label = [workspace || (identity ? '会话 ' + identity.slice(-8) : '会话'),
                   info.current_reading?.pending_model || info.current_reading?.model || last?.model, number(info.turns) + ' 轮'].filter(Boolean);
    setText('sessionTitle', label.join(' · '));
    $('sessionTitle').title = [typeof meta.cwd === 'string' ? meta.cwd : '', identity].filter(Boolean).join('\n');
  }
  function renderSummary() {
    const info = report.summary;
    const meta = report.meta;
    for (const id of ['kpis', 'tokenRows', 'officialBar', 'timeRows', 'timeAxis', 'timeBar']) $(id).replaceChildren();
    renderSessionTitle();
    for (const [key, value] of [['轮次', info.turns], ['请求', info.requests], ['计量轮次', info.metered_turns],
                                ['工具调用', info.tool_calls], ['压缩', info.compactions], ['轮次记录', info.turn_context_records]]) {
      const metric = element('div', 'k');
      metric.append(element('div', 'label', key), element('div', 'value', number(value)));
      $('kpis').append(metric);
    }
    setText('countNote', number(info.response_ids) + ' 个 response_id · ' + number(info.compaction_requests) + ' 次压缩请求');
    $('countNote').title = number(info.lines) + ' 行日志';

    setText('officialTag', info.totals_source === 'token_count.info.total_token_usage' ? '官方累计' : '日志计量');
    setText('total', compact(info.totals?.total_tokens));
    setText('tokenCache', '缓存命中率 ' + percent(info.cache_hit_rate));
    $('total').title = number(info.totals?.total_tokens) + ' tokens';
    const measured = info.totals || {};
    for (const [label, key, scope] of [['Input', 'input_tokens'], ['Output', 'output_tokens'],
        ['Cached', 'cached_input_tokens', 'input 子集'], ['Reasoning', 'reasoning_output_tokens', 'output 子集']]) {
      const cell = element('div', 'token-number');
      cell.append(element('span', '', label), element('b', '', compact(measured[key])));
      cell.title = label + ' ' + number(measured[key]) + (scope ? ' · ' + scope : '');
      $('tokenRows').append(cell);
    }
    const input = measured.input_tokens || 0;
    const output = measured.output_tokens || 0;
    if (input + output) {
      for (const [label, value] of [['Input', input], ['Output', output]]) {
        const segment = element('span');
        segment.style.width = 100 * value / (input + output) + '%';
        segment.title = label + ' ' + number(value);
        $('officialBar').append(segment);
      }
    }
    const estimates = report.estimates;
    stack('categoryStack', 'categoryLegend', estimates.request_input_sum, sum(estimates.request_input_sum));

    setText('sessionDuration', duration(info.duration_seconds));
    const coverage = measureTurnCoverage();
    if (coverage != null) {
      const segment = element('span');
      segment.style.width = percent(coverage);
      $('timeBar').append(segment);
    }
    $('timeBar').title = coverage == null ? '没有可计算的完整轮次' : '已结束轮次覆盖 ' + percent(coverage) + ' 的记录跨度，并行区间只计一次';
    for (const value of [info.start, info.end]) {
      const time = element('time', '', shortTime(value));
      if (value) { time.dateTime = value; time.title = value; }
      $('timeAxis').append(time);
    }
    const ttft = report.turns.map(turn => turn.ttft_ms).filter(value => value != null);
    statRow($('timeRows'), '平均 TTFT', ttft.length ? seconds(sum(ttft) / ttft.length / 1000) + 's' : '—', ttft.length + ' 个样本');
    const speed = info.output_speed;
    statRow($('timeRows'), '平均输出速度', speed?.samples ? formatOutputSpeed(speed) + ' · ' + number(speed.samples) + ' 条回复' : '—',
      speed?.samples ? number(speed.content_tokens) + ' 正文 Token / ' + (speed.duration_ms / 1000).toFixed(3) + ' 秒' : '缺少可测速的模型回复');
    const current = info.current_input;
    const window = info.current_window;
    const reading = info.current_reading;
    const free = current != null && window ? Math.max(0, window - current) : null;
    setText('currentPct', percent(current != null && window ? current / window : null));
    setText('currentExact', number(current) + ' / ' + number(window));
    setText('currentSource', reading ? [reading.step ? 'R' + reading.step : '窗口重置', reading.model,
      reading.timestamp && shortTime(reading.timestamp, true)].filter(Boolean).join(' · ') : '等待首次计量');
    $('currentSource').title = reading ? [reading.timestamp, '日志行 ' + number(reading.line)].filter(Boolean).join(' · ') : '';
    setText('windowRemaining', free != null ? '剩余 ' + number(free) + ' · 占窗口 ' + percent(free / window) :
      window ? '窗口 ' + number(window) : '窗口未记录');
    stack('currentStack', 'currentLegend', estimates.current, Math.max(current || 0, window || 0), {
      step: reading?.step, liveFallback:true, usedInput: current, unknown: current == null, free,
      uncategorized: Math.max(0, (current || 0) - sum(estimates.current)),
    });
    const pending = [];
    if (reading?.pending_items) pending.push('新增 ' + number(reading.pending_items) + ' 个可见条目');
    if (reading?.pending_model) pending.push('切换至 ' + reading.pending_model);
    if (reading?.pending_compaction) pending.push('发生压缩');
    $('pendingContext').hidden = !pending.length;
    setText('pendingContext', pending.length ? '上次计量后' + pending.join('、') + '，等待下一次计量。' : '');
    const peak = info.peak;
    $('contextPeak').hidden = !peak;
    if (peak) {
      setText('peakReading', [number(peak.input_tokens) + ' / ' + number(peak.window), peak.model,
        peak.timestamp && shortTime(peak.timestamp, true)].filter(Boolean).join(' · '));
      $('peakReading').title = peak.timestamp || '';
      const button = $('locatePeak');
      button.disabled = !peak.step;
      button.textContent = peak.step ? '历史峰值 · R' + peak.step : '历史峰值';
      button.onclick = peak.step ? () => openTimelineStep(peak.step) : null;
    }
  }

  const measuredTime = ms => Number.isFinite(ms) ? (ms / 1000).toLocaleString('zh-CN', {maximumFractionDigits:2}) + ' 秒' : '—';

  function renderSlowTurns(reset = false) {
    if ($('slowTurns').hidden) return;
    const key = $('slowSort').value, picker = $('slowTurn');
    const rows = report.turns.map((turn, i) => ({turn, i})).filter(({turn}) => Number.isFinite(turn[key]))
      .sort((a, b) => b.turn[key] - a.turn[key] || a.i - b.i);
    const selected = reset ? '' : picker.value;
    const options = rows.map(({turn, i}, rank) => new Option((rank + 1) + '. 第 ' + (i + 1) + ' 轮 · ' + measuredTime(turn[key]), turn.turn_id));
    if (options.length !== picker.length || options.some((o, i) => o.value !== picker.options[i].value || o.text !== picker.options[i].text)) {
      picker.replaceChildren(...options);
    }
    picker.value = rows.some(({turn}) => turn.turn_id === selected) ? selected : rows[0]?.turn.turn_id || '';
    picker.disabled = !rows.length;
    const times = report.turns.map(t => t.ttft_ms).filter(Number.isFinite).sort((a,b) => a-b);
    const percentile = p => measuredTime(times[Math.ceil(p * times.length) - 1]);
    setText('ttftDistribution', 'TTFT · ' + times.length + ' 轮 · P50 ' + percentile(.5) + ' · P90 ' + percentile(.9));
    const turn = rows.find(({turn}) => turn.turn_id === picker.value)?.turn;
    const plot = $('toolWaterfall');
    plot.replaceChildren();
    $('toolTimeAxis').hidden = true;
    const focusedTool = $('longestTools').contains(document.activeElement) && document.activeElement.dataset.line;
    $('longestTools').replaceChildren();
    if (!turn) { setText('slowReading', '此会话没有所选耗时的计量。'); plot.hidden = true; return; }
    const spans = (report.tool_intervals || []).filter(s => s.turn_id === turn.turn_id);
    setText('slowReading', [turn.models.join(' → '), '总耗时 ' + measuredTime(turn.duration_ms),
      '首个 Token ' + measuredTime(turn.ttft_ms), '正文输出 ' + formatOutputSpeed(turn.output_speed),
      turn.aborted ? '已中止' : ''].filter(Boolean).join(' · '));
    const timed = spans.filter(s => s.start_ms != null && s.end_ms != null).sort((a,b) => a.start_ms - b.start_ms || a.line - b.line);
    plot.hidden = !timed.length;
    if (timed.length) {
      const lanes = [];
      const begin = Math.min(timed[0].start_ms, Date.parse(turn.start) || timed[0].start_ms);
      const end = timed.reduce((n, s) => Math.max(n, s.end_ms), Date.parse(turn.end) || begin);
      const width = Math.max(end - begin, 1);
      for (const span of timed) {
        let lane = lanes.findIndex(last => last <= span.start_ms);
        if (lane < 0) lane = lanes.length;
        lanes[lane] = span.end_ms;
        const block = element('i');
        block.style.left = Math.min(99.8, 100 * (span.start_ms - begin) / width) + '%';
        block.style.width = (100 * (span.end_ms - span.start_ms) / width) + '%';
        block.style.top = (lane * 10 + 3) + 'px';
        block.title = span.name + ' · L' + span.line + ' · +' + measuredTime(span.start_ms - begin) + ' 至 +' + measuredTime(span.end_ms - begin);
        plot.append(block);
      }
      plot.style.height = (lanes.length * 10 + 6) + 'px';
      plot.setAttribute('aria-label', timed.length + ' 个工具区间，最多并行 ' + lanes.length + ' 个');
      $('toolTimeAxis').hidden = false;
      $('toolTimeAxis').replaceChildren(element('span', '', '0 秒'), element('span', '', timed.length + ' 个区间 · 最多并行 ' + lanes.length + ' 个'),
        element('span', '', measuredTime(end - begin)));
    }
    const gantt = $('turnGantt');
    gantt.replaceChildren();
    const tStart = Date.parse(turn.start);
    const steps = [];
    if (Number.isFinite(turn.ttft_ms) && turn.ttft_ms > 0 && Number.isFinite(tStart)) {
      steps.push({lane: 'ttft', label: '首字等待 TTFT', start: tStart, end: tStart + turn.ttft_ms, line: null});
    }
    for (const s of (report.phase_intervals || [])) {
      if (s.turn_id === turn.turn_id && Number.isFinite(s.start_ms) && Number.isFinite(s.end_ms)) {
        const names = {reasoning: '推理', reply: '正文生成', compaction: '压缩'};
        steps.push({lane: s.lane, label: (names[s.lane] || s.lane) + ' · L' + s.line, start: s.start_ms, end: s.end_ms, line: s.line});
      }
    }
    for (const s of timed) {
      steps.push({lane: 'tool', label: s.name + ' · L' + s.line, start: s.start_ms, end: s.end_ms, line: s.line});
    }
    steps.sort((a, b) => a.start - b.start || a.end - b.end);
    gantt.hidden = !steps.length;
    if (steps.length) {
      const gStart = Math.min(...steps.map(x => x.start), Number.isFinite(tStart) ? tStart : Infinity);
      const gEnd = Math.max(...steps.map(x => x.end), Number.isFinite(Date.parse(turn.end)) ? Date.parse(turn.end) : gStart);
      const gSpan = Math.max(1, gEnd - gStart);
      gantt.append(element('p', 'meta', '本轮步骤瀑布流（共 ' + steps.length + ' 步 · 跨度 ' + measuredTime(gSpan) + '）'));
      for (const st of steps.slice(0, 18)) {
        const row = element('div', 'gantt-row');
        const lbl = st.line ? element('button', 'diagnostic-link gantt-label', st.label) : element('span', 'gantt-label', st.label);
        if (st.line) { lbl.type = 'button'; lbl.onclick = () => diagnostics.showLine(st.line); }
        const track = element('div', 'gantt-track');
        const bar = element('span', 'gantt-bar');
        bar.dataset.lane = st.lane;
        bar.style.left = Math.max(0, Math.min(99, 100 * (st.start - gStart) / gSpan)).toFixed(2) + '%';
        bar.style.width = Math.max(0.8, 100 * Math.max(1, st.end - st.start) / gSpan).toFixed(2) + '%';
        track.append(bar);
        row.append(lbl, track, element('small', 'meta gantt-ms', measuredTime(st.end - st.start)));
        gantt.append(row);
      }
    }
    const longest = [...spans].sort((a,b) => b.duration_ms - a.duration_ms || a.line - b.line).slice(0, 5);
    $('longestTools').append(element('p', '', longest.length ? '耗时最长的工具' : '缺少可定位到本轮的工具耗时。'));
    for (const span of longest) {
      const row = element('div', 'tool-duration');
      const link = element(span.anchor ? 'button' : 'span', 'diagnostic-link', span.name + ' · L' + span.line);
      if (span.anchor) {
        link.type = 'button';
        link.dataset.line = span.line;
        link.title = '在实时流查看这次工具调用';
        link.onclick = () => {
          slowOrigin = {turn:turn.turn_id, sort:key, line:span.line, top:window.scrollY};
          $('returnSlowTurn').hidden = false;
          window.ContextActivity.openLine(span, true);
        };
      }
      row.append(link,
        element('span', '', measuredTime(span.duration_ms) + (span.source === 'call_output' ? '（调用至输出）' : '')));
      $('longestTools').append(row);
      if (focusedTool === link.dataset.line) link.focus({preventScroll:true});
    }
  }
  $('showSlowTurns').onclick = () => {
    const card = $('slowTurns');
    card.hidden = !card.hidden;
    $('showSlowTurns').setAttribute('aria-expanded', String(!card.hidden));
    renderSlowTurns();
    if (!card.hidden) $('slowSort').focus();
  };
  $('slowSort').onchange = () => renderSlowTurns(true);
  $('slowTurn').onchange = () => renderSlowTurns();

  function clearSlowOrigin() {
    slowOrigin = null;
    $('returnSlowTurn').hidden = true;
  }
  $('returnSlowTurn').onclick = () => {
    if (!slowOrigin) return;
    const {turn, sort, line, top} = slowOrigin;
    selectTab($('overviewTab'));
    $('slowSort').value = sort;
    renderSlowTurns();
    $('slowTurn').value = turn;
    renderSlowTurns();
    ($('longestTools').querySelector('[data-line="' + line + '"]') || $('slowTurn')).focus({preventScroll:true});
    window.scrollTo(0, top);
  };

  function axisValue(r) {
    if (!Number.isFinite(r?.input_tokens)) return null;
    if (!occupancyAxis) return r.input_tokens;
    return r.window > 0 ? 100 * r.input_tokens / r.window : null;
  }

  function rebuildGroups() {
    eventsByStep = new Map();
    for (const event of report.events) {
      if (!event.step || !EVENT[event.kind]?.symbol || event.group_index > 1) continue;
      if (!eventsByStep.has(event.step)) eventsByStep.set(event.step, []);
      eventsByStep.get(event.step).push(event);
    }
    if (mode === 'step') {
      groups = report.requests.map(request => ({request, members: [request]}));
    } else {
      const turns = new Map();
      for (const request of report.requests) {
        const key = request.turn_id || 'step-' + request.step;
        if (!turns.has(key)) turns.set(key, {request, members: []});
        const group = turns.get(key);
        group.members.push(request);
        const peak = group.request;
        if (!request.compaction && (peak.compaction || (axisValue(request) ?? -1) > (axisValue(peak) ?? -1))) {
          group.request = request;
        }
      }
      groups = [...turns.values()];
    }
  }

  function windowSize() {
    const value = $('windowSize').value;
    return value === 'all' ? Math.max(1, groups.length) : Number(value);
  }

  function snapshotLine(request) {
    return request.context_line ?? request.line;
  }

  function previousFor(request) {
    if (!request) return null;
    if (compactionLine != null && request.step === selectedStep) return report.requests[comparisonStep - 1] || null;
    const step = request.step === selectedStep && comparisonStep != null ? comparisonStep : request.step - 1;
    return report.requests[step - 1] || null;
  }

  function exportSelection(fromBrowser) {
    const visible = groups.slice(start, start + windowSize());
    if (!visible.length) return;
    let first = report.requests.length, last = 1;
    for (const group of visible) {
      first = Math.min(first, group.members[0].step);
      last = Math.max(last, group.members[group.members.length - 1].step);
    }
    const selection = explorer.bounds();
    if (selection) { first = selection.first.step; last = selection.last.step; }
    const event = selectedCompaction();
    const target = event ? event.after_step || event.before_step :
      selectedStep || (fromBrowser ? report.requests.length : last);
    if (!target) return;
    const base = event ? (event.before_step === target ? null : event.before_step) : previousFor(report.requests[target - 1])?.step;
    window.ContextSnippet.open({report, target, base:base ?? null, eventLine:event?.line}, first, last);
  }
  $('timelineSnippet').onclick = () => exportSelection(false);
  $('browserSnippet').onclick = () => exportSelection(true);

  function drawTimeline() {
    const chart = $('timeline');
    const width = chart.clientWidth;
    const height = chart.clientHeight;
    const limit = windowSize();
    const maxStart = Math.max(0, groups.length - limit);
    start = Math.max(0, Math.min(start, maxStart));
    $('pan').max = maxStart;
    $('pan').value = start;
    $('pan').disabled = maxStart === 0;
    $('panPrev').disabled = start === 0;
    $('panNext').disabled = start === maxStart;
    setText('rangeLabel', groups.length ? (start + 1) + '–' + Math.min(start + limit, groups.length) + ' / ' + number(groups.length) : '0 / 0');
    if (width < 72 || height < 80) return;

    const left = 43, right = 9, top = 44, bottom = 22;
    const plotWidth = width - left - right;
    const plotHeight = height - top - bottom;
    const visible = groups.slice(start, start + limit);
    const values = visible.map(({request}, index) => {
      const current = axisValue(request);
      if (!delta) return current;
      const base = mode === 'step' ? previousFor(request) : groups[start + index - 1]?.request;
      const previous = axisValue(base);
      return current != null && previous != null ? current - previous : null;
    });
    const visibleHigh = values.reduce((maximum, value) => Math.max(maximum, value), 1);
    const measuredWindow = visible.reduce((maximum, {request}) => Math.max(maximum, request.window || 0), report.summary.current_window || 0);
    const high = occupancyAxis ? (delta ? visibleHigh : Math.max(100, visibleHigh)) :
      adaptive ? visibleHigh * 1.08 : Math.max(visibleHigh, measuredWindow);
    const low = delta ? values.reduce((minimum, value) => Math.min(minimum, value), 0) : 0;
    const y = value => top + (high - value) * plotHeight / (high - low);
    const baseline = y(0);
    chart.replaceChildren();
    chart.setAttribute('viewBox', [0, 0, width, height].join(' '));

    for (let grid = 0; grid <= 4; grid++) {
      const value = low + (high - low) * grid / 4;
      chart.append(svg('line', {x1: left, y1: y(value), x2: width - right, y2: y(value), class: 'grid'}),
                   svg('text', {x: left - 5, y: y(value) + 3, 'text-anchor': 'end'},
                     occupancyAxis ? +value.toFixed(1) + (delta ? ' pp' : '%') : compact(value)));
    }
    chart.append(svg('line', {x1: left, y1: baseline, x2: width - right, y2: baseline, class: 'zero'}));
    if (!visible.length) {
      chart.append(svg('text', {x: width / 2, y: height / 2, 'text-anchor': 'middle'}, '暂无可计量请求'));
    }

    const stride = plotWidth / Math.max(1, visible.length);
    const barWidth = Math.max(.25, Math.min(34, stride - (stride > 6 ? 2 : stride > 2 ? 1 : 0)));
    const flags = [];
    const centers = new Map();
    visible.forEach((group, index) => {
      const request = group.request;
      const value = values[index];
      const center = left + (index + .5) * stride;
      centers.set(request.step, center);
      const x = center - barWidth / 2;
      const tip = value == null ? baseline : y(value);
      const yTop = Math.min(tip, baseline);
      const barHeight = Math.abs(tip - baseline);
      const pinned = group.members.some(member => member.step === selectedStep);
      const reference = mode === 'step' && request.step === comparisonStep;
      const compared = mode === 'step' && pinned && comparisonStep != null;
      const node = svg('g', {class: 'bar', 'data-step': request.step, role: 'button',
        'aria-pressed': pinned, tabindex: visible.length <= 240 ? 0 : -1,
        'aria-label': '查看 R' + request.step + ' · input ' + number(request.input_tokens)});
      node.append(svg('title', {}, 'R' + request.step + ' · ' + (request.model || '—')
        + '\nInput ' + number(request.input_tokens) + ' / ' + number(request.window)
        + (request.window > 0 && request.input_tokens != null ? ' · ' + (100 * request.input_tokens / request.window).toFixed(2) + '%' : ' · 占用率缺少计量')
        + '\nCache ' + number(request.usage.cached_input_tokens) + ' · Output ' + number(request.usage.output_tokens)
        + (delta ? '\n' + (occupancyAxis ? '占用率变化 ' : 'Δ input ') +
          (value == null ? '—（缺少可比计量）' : occupancyAxis ? signed(value, n => n.toFixed(2)) + ' 个百分点' : signed(value)) : '') + (compared ? '\n对比起点 R' + comparisonStep : '')
        + (reference ? '\n对比起点' : '') + (request.compaction ? '\n压缩专用请求' : '')
        + '\n' + (request.timestamp || '') + '\n分类 ≈ estimate'));
      node.append(svg('rect', {x: left + index * stride, y: top, width: stride, height: plotHeight, fill: 'transparent', class: 'bar-hit'}));
      if (value == null) {
        node.dataset.missing = 'true';
      } else if (request.compaction || delta || !request.categories_estimate.some(Boolean)) {
        node.append(svg('rect', {x, y: yTop, width: barWidth, height: Math.max(.75, barHeight),
          fill: request.compaction ? '#a2a8b5' : value < 0 ? '#ef4444' : '#14b8a6'}));
      } else {
        let level = baseline;
        request.categories_estimate.forEach((amount, col) => {
          if (!amount) return;
          const height = barHeight * amount / request.input_tokens;
          level -= height;
          node.append(svg('rect', {x, y: level, width: barWidth, height, fill: report.categories[col].color}));
        });
      }
      if (pinned) node.append(svg('rect', {x: x - 1, y: yTop - 1, width: barWidth + 2, height: Math.max(3, barHeight + 2), class: 'picked'}));
      if (reference) node.append(svg('rect', {x: x - 1, y: yTop - 1, width: barWidth + 2, height: Math.max(3, barHeight + 2), class: 'comparison-base'}));
      chart.append(node);
      const events = group.members.flatMap(member => eventsByStep.get(member.step) || [])
        .sort((a, b) => Number(b.kind === 'compaction') - Number(a.kind === 'compaction'));
      for (const [stack, event] of events.slice(0, 3).entries()) {
        const flag = EVENT[event.kind];
        const yy = Math.max(2, yTop - 16 - stack * 13);
        const marker = svg('g', {class: 'flag', 'data-step': event.step, role: 'button',
          'aria-label': flag.name + ' · R' + event.step, tabindex: 0});
        if (event.kind === 'compaction') {
          marker.dataset.compactionLine = event.line;
          marker.setAttribute('aria-label', '查看压缩前后对比 · L' + event.line);
        }
        marker.append(svg('title', {}, flag.name + ' · ' + event.description),
          svg('line', {x1: center, x2: center, y1: yy + 12, y2: yTop, class: 'flag-stem'}),
          svg('rect', {x: center - 6, y: yy, width: 12, height: 12, rx: 3, fill: flag.color}),
          svg('text', {x: center, y: yy + 9, class: 'flag-text', 'text-anchor': 'middle'}, flag.symbol));
        flags.push(marker);
      }
    });
    chart.append(...flags);

    const marks = Math.min(visible.length, Math.max(2, Math.floor(plotWidth / 90)), 7);
    for (let tick = 0; tick < marks; tick++) {
      const position = marks === 1 ? 0 : Math.round(tick * (visible.length - 1) / (marks - 1));
      const first = tick === 0;
      const last = tick === marks - 1 && !first;
      const x = first ? left : last ? width - right : left + position * stride;
      const label = mode === 'step' ? 'R' + visible[position].request.step : 'T' + (start + position + 1);
      chart.append(svg('text', {x, y: height - 5, 'text-anchor': first ? 'start' : last ? 'end' : 'middle'}, label));
    }
    drawOverview(width, left, plotWidth);
    const cross = svg('line', {id: 'timelineCrosshair', x1: 0, x2: 0, y1: top, y2: top + plotHeight, class: 'timeline-crosshair', visibility: 'hidden'});
    chart.append(cross);
    chart._hudMeta = {width, left, top, plotHeight, centers, cross};
    if (!hoveredStep) $('timelineHud').hidden = true;
    explorer.chart(visible, left, stride, top, plotHeight);
  }

  function updateTimelineHud(step) {
    const hud = $('timelineHud'), meta = $('timeline')._hudMeta;
    if (!step || !meta || !meta.centers.has(step)) {
      if (meta?.cross) meta.cross.setAttribute('visibility', 'hidden');
      hud.hidden = true;
      return;
    }
    const req = report.requests[step - 1];
    if (!req) { hud.hidden = true; return; }
    const cx = meta.centers.get(step);
    meta.cross.setAttribute('x1', cx);
    meta.cross.setAttribute('x2', cx);
    meta.cross.setAttribute('visibility', 'visible');
    const cache = cacheReading(req);
    const pct = req.window > 0 && req.input_tokens != null ? (100 * req.input_tokens / req.window).toFixed(1) + '%' : '—';
    hud.replaceChildren(
      element('strong', '', 'R' + req.step + ' · ' + (req.model || '模型未知') + (req.compaction ? ' · 压缩' : '')),
      element('span', '', '输入 ' + number(req.input_tokens) + ' / ' + number(req.window) + ' (' + pct + ')'),
      element('span', '', '缓存命中 ' + (cache?.hit != null ? (100 * cache.hit).toFixed(1) + '%' : '—') +
        (cache?.fresh != null ? ' · 未缓存 ' + number(cache.fresh) : '') +
        (req.usage?.output_tokens != null ? ' · 输出 ' + number(req.usage.output_tokens) : ''))
    );
    hud.hidden = false;
    const flip = cx > meta.width * 0.58;
    hud.style.left = flip ? 'auto' : Math.min(meta.width - 20, cx + 10) + 'px';
    hud.style.right = flip ? Math.max(10, meta.width - cx + 10) + 'px' : 'auto';
  }

  function drawOverview(width, left, plotWidth) {
    const overview = $('overview');
    overview.classList.toggle('hide', !showOverview || !groups.length);
    if (!showOverview || !groups.length) return;
    const height = 37;
    const maximum = groups.reduce((value, group) => Math.max(value, axisValue(group.request) ?? 0), occupancyAxis ? 100 : 1);
    const stride = plotWidth / groups.length;
    const strokes = groups.map(({request}, index) => {
      const x = left + (index + .5) * stride;
      const value = axisValue(request);
      if (value == null) return '';
      const y = height - 4 - value * (height - 8) / maximum;
      return 'M' + x.toFixed(2) + ',' + (height - 4) + 'V' + y.toFixed(2);
    }).join('');
    overview.setAttribute('viewBox', [0, 0, width, height].join(' '));
    overview.replaceChildren(
      svg('rect', {x: left, y: 2, width: plotWidth, height: height - 4, rx: 4, fill: 'var(--soft)', stroke: 'var(--line)'}),
      svg('path', {d: strokes, stroke: '#14b8a6', 'stroke-width': Math.max(.5, Math.min(6, stride - .5)), fill: 'none'}),
      svg('rect', {x: left + start * stride, y: 2, width: Math.min(windowSize(), groups.length) * stride,
        height: height - 4, rx: 3, fill: 'var(--accent)', 'fill-opacity': '.11', stroke: 'var(--accent)'})
    );
    overviewPlot = {left, plotWidth};
  }

  function selectTab(tab, focusTarget) {
    pendingFocus = null;
    if (tab.getAttribute('aria-selected') !== 'true') {
      if (!$('browserCard').hidden && tab !== $('browserTab')) {
        timelineOrigin = null;
        $('returnTimeline').hidden = true;
        residencyOrigin = null;
        $('returnResidency').hidden = true;
      }
      const activityWasHidden = $('activityView').hidden;
      if (!activityWasHidden && tab !== $('activityTab')) clearSlowOrigin();
      for (const button of reportTabs) {
        const active = button === tab;
        $(button.getAttribute('aria-controls')).hidden = !active;
        button.setAttribute('aria-selected', String(active));
        button.tabIndex = active ? 0 : -1;
      }
      if (activityWasHidden !== $('activityView').hidden) window.ContextActivity.visibilityChanged();
      if (tab === $('timelineTab')) drawTimeline();
    }
    document.dispatchEvent(new CustomEvent('context-view', {detail:tab.id}));
    if (focusTarget) {
      if ($(tab.getAttribute('aria-controls')).classList.contains('view-pending')) {
        pendingFocus = {tab, node:focusTarget};
        tab.focus({preventScroll:true});
      } else focusOn(focusTarget);
    }
  }
  function focusOn(target) {
    target.focus({preventScroll:true});
    target.scrollIntoView({block:'nearest', inline:'nearest'});
  }
  document.addEventListener('context-loaded', () => {
    if (!pendingFocus) return;
    const {tab, node} = pendingFocus;
    pendingFocus = null;
    if (tab.getAttribute('aria-selected') === 'true' && document.activeElement === tab) {
      focusOn(node.isConnected ? node : $(tab.getAttribute('aria-controls')));
    }
  });

  function locateStep(step) {
    const at = groups.findIndex(group => group.members.some(request => request.step === step));
    if (at >= 0 && (at < start || at >= start + windowSize())) start = at - Math.floor(windowSize() / 2);
  }

  function pickStep(step, locate = false, base = null, changes = false, cache = false) {
    if (!report.requests[step - 1]) return;
    comparingCache = cache;
    compactionLine = null;
    selectedStep = step;
    comparisonStep = base;
    changesOnly = changes;
    hoveredStep = null;
    itemPage = 0;
    if (locate) locateStep(step);
    drawTimeline();
    renderBrowser();
    renderBrief();
  }

  function openComparison(prior, request, filter = '', cache = false) {
    rememberTimeline();
    if (mode !== 'step') setGrouping('step');
    $('changeCategory').value = filter;
    $('itemSearch').value = '';
    pickStep(request.step, true, prior.step, true, cache);
    selectTab($('browserTab'), $('changedItems'));
  }

  function openTimelineStep(step) {
    pickStep(step, true);
    selectTab($('timelineTab'), $('timelineTab'));
  }

  function rememberTimeline() {
    if ($('timelineCard').hidden) return;
    const focus = document.activeElement;
    timelineOrigin = {mode, delta, adaptive, showOverview, size:$('windowSize').value, start,
      first:groups[start]?.members[0], pinned:report.requests[selectedStep - 1],
      base:report.requests[comparisonStep - 1], changesOnly, top:window.scrollY,
      focus:focus?.id, focusStep:focus?.closest('[data-step]')?.dataset.step};
    $('returnTimeline').hidden = false;
  }

  $('returnTimeline').onclick = () => {
    const origin = timelineOrigin;
    if (!origin) return;
    $('windowSize').value = origin.size;
    setGrouping(origin.mode);
    delta = origin.delta; adaptive = origin.adaptive; showOverview = origin.showOverview;
    for (const [id, on] of [['adaptive', adaptive], ['overviewToggle', showOverview], ['deltaMode', delta], ['totalMode', !delta]]) {
      $(id).setAttribute('aria-pressed', String(on));
    }
    const first = updatedStep(origin.first);
    const at = first ? groups.findIndex(g => g.members.some(r => r.step === first)) : -1;
    start = at >= 0 ? at : origin.start;
    selectedStep = updatedStep(origin.pinned);
    comparisonStep = updatedStep(origin.base);
    changesOnly = !!comparisonStep && origin.changesOnly;
    compactionLine = hoveredStep = null;
    comparingCache = false;
    timelineOrigin = null;
    $('returnTimeline').hidden = true;
    selectTab($('timelineTab'));
    renderBrief(); renderBrowser();
    const focus = (origin.focusStep && $('timeline').querySelector('[data-step="' + origin.focusStep + '"]')) || $(origin.focus) || $('timelineTab');
    focus.focus?.({preventScroll:true});
    window.scrollTo(0, origin.top);
  };

  function cacheReading(r) {
    const input = r?.input_tokens, cached = r?.usage?.cached_input_tokens;
    return Number.isFinite(input) && Number.isFinite(cached) && cached >= 0 && cached <= input ?
      {fresh:input - cached, hit:input ? cached / input : null} : null;
  }

  function earlierCacheReading(readings, at) {
    const turn = readings[at].turn_id;
    let previous = null;
    for (let i = at - 1; i >= 0; i--) {
      const candidate = readings[i];
      if (!cacheReading(candidate)) continue;
      if (turn && candidate.turn_id === turn) return candidate;
      if (!previous) previous = candidate;
    }
    return previous;
  }

  function turnRelation(a, b) {
    return !a.turn_id || !b.turn_id ? '轮次未记录' : a.turn_id === b.turn_id ? '同轮' : '跨轮';
  }

  function inspectCache() {
    if (!$('cacheDiagnostics').open) return;
    const readings = report.requests.filter(r => !r.compaction).sort((a, b) => snapshotLine(a) - snapshotLine(b));
    const low = $('cacheSort').value === 'low';
    const matched = readings.map(r => ({r, value:cacheReading(r)}))
      .filter(({r, value}) => value && (!low || (r.input_tokens >= 10000 && value.hit < .5)))
      .sort((a, b) => b.value.fresh - a.value.fresh || a.r.step - b.r.step);
    const measured = readings.filter(r => cacheReading(r)).length;
    setText('cacheCoverage', (low ? '输入 ≥ 10,000 且命中率 < 50% · ' : '') +
      number(matched.length) + ' 条 · ' + number(measured) + ' / ' + number(readings.length) + ' 个普通请求含缓存计量');
    const pages = Math.max(1, Math.ceil(matched.length / 8));
    cachePage = Math.min(cachePage, pages - 1);
    $('cachePrev').disabled = !cachePage;
    $('cacheNext').disabled = cachePage + 1 >= pages;
    setText('cachePage', (cachePage + 1) + ' / ' + pages);
    const host = $('cacheRows');
    host.replaceChildren();
    for (const {r, value} of matched.slice(cachePage * 8, cachePage * 8 + 8)) {
      const row = element('tr'), cell = element('td'), link = element('button', 'diagnostic-link', 'R' + r.step);
      link.setAttribute('aria-pressed', String(cacheRequest === r));
      link.onclick = () => {
        cacheRequest = r;
        if (mode !== 'step') setGrouping('step');
        pickStep(r.step, true);
        inspectCache();
        $('cacheRows').querySelector('[aria-pressed="true"]')?.focus({preventScroll:true});
      };
      cell.append(link);
      row.append(cell, element('td', '', number(r.input_tokens)), element('td', '', number(value.fresh)), element('td', '', percent(value.hit)));
      host.append(row);
    }
    if (!matched.length) emptyRow(host, 4, '没有符合条件的请求');
    const at = readings.indexOf(cacheRequest);
    $('cacheCompareControls').hidden = at < 0;
    if (at < 0) { setText('cacheNearby', '选择请求可定位柱形并查看相邻计量。'); return; }
    const prior = earlierCacheReading(readings, at);
    const compare = $('cacheCompare');
    compare.disabled = !prior;
    compare.onclick = prior ? () => openComparison(prior, cacheRequest, '', true) : null;
    setText('cacheBaseline', prior ? turnRelation(prior, cacheRequest) + ' · R' + prior.step + ' → R' + cacheRequest.step :
      '此前没有同时记录输入和缓存的普通请求');
    const adjacent = readings.slice(Math.max(0, at - 1), at + 2);
    const nearby = report.events.filter(e => ['model','compaction'].includes(e.kind) && e.line >= snapshotLine(adjacent[0]) && e.line <= snapshotLine(adjacent[adjacent.length - 1]));
    setText('cacheNearby', adjacent.map(r => 'R' + r.step + ' 输入 ' + number(r.input_tokens) + ' / 命中 ' + percent(cacheReading(r)?.hit)).join(' → ') +
      '。相邻计量间' + (nearby.length ? '记录了' + nearby.map(e => EVENT[e.kind].name + ' L' + e.line).join('、') : '未记录模型切换或压缩') + '。');
  }
  $('cacheDiagnostics').ontoggle = inspectCache;
  $('cacheSort').onchange = () => { cachePage = 0; cacheRequest = null; inspectCache(); };
  $('cachePrev').onclick = () => { cachePage--; inspectCache(); };
  $('cacheNext').onclick = () => { cachePage++; inspectCache(); };
  $('compareRequests').onclick = () => {
    const a = $('compareA').valueAsNumber, b = $('compareB').valueAsNumber;
    if (!Number.isInteger(a) || !Number.isInteger(b) || !report.requests[a - 1] || !report.requests[b - 1] || a === b) {
      setText('compareStatus', '请输入两个不同的请求号，范围为 1 至 ' + number(report.requests.length) + '。'); return;
    }
    setText('compareStatus', '');
    openComparison(report.requests[a - 1], report.requests[b - 1]);
  };

  function renderLandmarks() {
    const previous = new Map();
    const cuts = report.events.filter(event => event.kind === 'compaction' || event.kind === 'model');
    const recordedPeak = report.summary.peak;
    let cut = 0, peak = null, peakAtReading = null, pressure = null, growth = null, largest = 0;
    // A response ID can arrive later than its token_count snapshot.
    const readings = [...report.requests].sort((a, b) => snapshotLine(a) - snapshotLine(b));
    for (const request of readings) {
      while (cut < cuts.length && cuts[cut].line <= snapshotLine(request)) {
        const event = cuts[cut++];
        if (event.kind === 'model' && event.turn_id) previous.delete(event.turn_id);
        else previous.clear();
      }
      if (request.compaction) {
        previous.clear();
        continue;
      }
      if (!Number.isFinite(request.input_tokens)) {
        previous.delete(request.turn_id);
        continue;
      }
      if (!peak || request.input_tokens > peak.input_tokens) peak = request;
      if (request.window > 0 && (!pressure || request.input_tokens / request.window > pressure.input_tokens / pressure.window)) pressure = request;
      if (recordedPeak?.input_tokens === request.input_tokens &&
          (recordedPeak.line === request.token_count_line || recordedPeak.line === request.line)) peakAtReading = request;
      if (!request.turn_id) continue;
      const prior = previous.get(request.turn_id);
      if (prior && request.model && request.model === prior.model && request.window > 0 && request.window === prior.window) {
        const increase = request.input_tokens - prior.input_tokens;
        if (increase > largest) {
          growth = {prior, request};
          largest = increase;
        }
      }
      previous.set(request.turn_id, request);
    }
    peak = peakAtReading || peak;
    $('timelineLandmarks').hidden = !peak;
    const peakButton = $('timelinePeak'), growthButton = $('timelineGrowth');
    const occupancy = $('timelineOccupancyPeak');
    occupancy.disabled = !pressure;
    occupancy.textContent = pressure ? '峰值占用 · R' + pressure.step + ' · ' + (100 * pressure.input_tokens / pressure.window).toFixed(2) + '%' : '暂无窗口计量';
    occupancy.title = pressure ? number(pressure.input_tokens) + ' / ' + number(pressure.window) + ' · ' + (pressure.model || '—') : '';
    occupancy.onclick = pressure ? () => { setAxis(true); pickStep(pressure.step, true); } : null;
    if (peak) {
      peakButton.textContent = '峰值输入 · R' + peak.step + ' · ' + compact(peak.input_tokens);
      peakButton.title = '定位 R' + peak.step + '，输入 ' + number(peak.input_tokens) + ' Token';
      peakButton.onclick = () => { setAxis(false); pickStep(peak.step, true); };
    }
    growthButton.disabled = !growth;
    growthButton.textContent = growth ? '轮内最大增长 · R' + growth.prior.step + ' → R' + growth.request.step + ' · +' + compact(largest) : '未观察到轮内增长';
    growthButton.title = growth ? 'R' + growth.prior.step + ' → R' + growth.request.step + '，输入 ' +
      number(growth.prior.input_tokens) + ' → ' + number(growth.request.input_tokens) + ' Token' :
      '需要同一轮、相同模型和窗口中的两个有效输入计量，且输入量上升。';
    growthButton.onclick = growth ? () => openComparison(growth.prior, growth.request) : null;
  }

  function renderBrief() {
    const host = $('brief');
    const unavailable = !report.requests.length || (compactionLine != null && !selectedStep && !comparisonStep);
    $('timelineSnippet').disabled = $('browserSnippet').disabled = unavailable;
    if (compactionLine != null && !selectedStep && !hoveredStep) {
      host.replaceChildren(element('span', 'small', '压缩后等待下一次计量'));
      return;
    }
    const step = hoveredStep || selectedStep || report.requests.length;
    const request = report.requests[step - 1];
    host.replaceChildren();
    if (!request) {
      host.append(element('span', 'small', '暂无请求摘要'));
      return;
    }
    const turn = report.turns.find(item => item.turn_id === request.turn_id);
    const view = report.view === 'history' ? null : contextView(request);
    const before = view ? view.prior : previousFor(request);
    const usage = request.usage;
    const rows = [
      ['User', turn?.user_preview || '此轮没有可见的用户消息', 'user'],
      ['In', 'R' + step + ' · ' + number(request.input_tokens) + ' / ' + number(request.window)
        + (before?.input_tokens != null && request.input_tokens != null ? ' · 相对 R' + before.step + ' Δ ' + signed(request.input_tokens - before.input_tokens) : '')
        + (before && view ? ' · 新增 ' + view.addedIds.size + ' 项 · 移除 ' + (view.changes.length - view.addedIds.size) + ' 项' : ''), 'tool'],
      ['Response', (request.compaction ? '压缩请求 · ' : '') + 'Output ' + number(usage.output_tokens)
        + ' · Cached ' + number(usage.cached_input_tokens) + ' · ' + (request.model || '—'), 'assistant'],
    ];
    for (const [label, value, target] of rows) {
      const cell = element('div', 'val');
      const button = element('button', '', value);
      button.title = label === 'In' && before ? '查看 R' + before.step + ' → R' + step + ' 的变化条目' : '在上下文浏览器查看 R' + step;
      button.onclick = () => {
        if (label === 'In' && before) { openComparison(before, request); return; }
        rememberTimeline();
        category = target;
        pickStep(step, true, selectedStep === step ? comparisonStep : null);
        selectTab($('browserTab'), $('browserTitle'));
      };
      cell.append(button);
      host.append(element('span', 'key', label), cell);
    }
  }

  function pickCategory(key) {
    category = key;
    if (key === 'tool') $('itemSort').value = 'large';
    itemPage = 0;
    renderBrowser();
  }

  function renderResidency() {
    const data = report.tool_residency;
    const host = $('residencyRows');
    const focus = host.contains(document.activeElement) ? document.activeElement.id : '';
    host.replaceChildren();
    $('residencyCard').hidden = !data;
    if (!data) return;
    const coverage = number(data.measured_requests) + ' 个有正输入计量的普通请求 · ' +
      number(data.outputs) + ' 份可定位输出' + (data.outputs > data.top.length ? ' · 前 ' + data.top.length + ' 项' : '');
    setText('residencyCoverage', coverage + (data.missing_histories ? ' · ' + data.missing_histories + ' 次压缩缺少替换历史' : ''));
    for (const row of data.top) {
      const tr = element('tr');
      const name = element('th', '', row.tool);
      name.scope = 'row';
      const location = 'L' + row.line + (row.slot == null ? '' : ' / 重注入第 ' + (row.slot + 1) + ' 项');
      name.append(element('small', '', location + ' · ≈' + number(row.size_estimate) + ' Token'));
      const links = element('div', 'residency-links');
      for (const edge of ['first', 'last']) {
        const same = row.first.step === row.last.step;
        if (same && edge === 'last') continue;
        const label = same ? '查看' : edge === 'first' ? '首次' : '末次';
        const button = element('button', '', label + ' R' + row[edge].step);
        button.type = 'button';
        button.id = 'residency-' + row.source_index + '-' + edge;
        button.setAttribute('aria-label', location + ' · ' + button.textContent + ' 的工具输出');
        button.onclick = () => openResidency(row[edge], button.id);
        links.append(button);
      }
      const actions = element('td');
      const simulate = element('button', 'diagnostic-link', '摘要试算');
      simulate.type = 'button';
      simulate.onclick = () => diagnostics.openTrim(row.source_index);
      actions.append(links, simulate);
      tr.append(name, element('td', 'num', number(row.requests)),
        element('td', 'num', '≈' + number(row.token_requests_estimate)), actions);
      host.append(tr);
    }
    if (!data.top.length) emptyRow(host, 4, data.measured_requests ?
      '这些请求的快照中没有可定位的工具输出' : '需要带输入计量的普通请求才能统计驻留');
    if (focus) ($(focus) || $('residencyTitle')).focus({preventScroll:true});
  }

  function openResidency(point, originId) {
    const request = report.requests[point.step - 1];
    if (!request) return;
    residencyOrigin = {id:originId, item:point.item_index, request, pending:true};
    $('returnResidency').hidden = false;
    $('returnResidency').textContent = originId === 'findingResidency' ? '← 返回诊断线索' : '← 返回驻留排行';
    category = 'tool';
    $('itemSearch').value = $('changeCategory').value = '';
    $('itemSort').value = 'position';
    pickStep(point.step, true);
    selectTab($('browserTab'), $('browserTab'));
    revealResidency();
  }

  function revealResidency() {
    if (!residencyOrigin?.pending || $('browserCard').hidden ||
        report.view === 'history' || report.view === 'activity') return;
    residencyOrigin.pending = false;
    const request = report.requests[selectedStep - 1];
    if (!request || selectedStep !== updatedStep(residencyOrigin.request)) return;
    const entries = contextView(request).grouped.get('tool').items;
    const pos = entries.findIndex(item => item.index === residencyOrigin.item);
    if (pos < 0) {
      setText('sourceStatus', '这份输出的快照已变化，请返回驻留排行重新选择。');
      return;
    }
    itemPage = Math.floor(pos / ITEM_PAGE_SIZE);
    renderBrowser();
    const detail = $('itemRows').querySelector('details[data-index="' + residencyOrigin.item + '"]');
    if (detail) {
      detail.open = true;
      focusOn(detail.querySelector('summary'));
      window.ContextGlow?.(detail);
    }
  }

  function renderHealth() {
    const card = $('healthCard'), h = report.health;
    card.hidden = !h;
    if (!h) return;
    $('healthGrade').textContent = h.grade;
    $('healthGrade').dataset.grade = h.grade;
    $('healthScore').textContent = h.score + ' / 100';
    $('healthLabel').textContent = h.label;
    $('healthNote').textContent = h.note || '启发式体检分，非官方指标';
    const dims = $('healthDims');
    dims.replaceChildren();
    for (const dim of h.dimensions || []) {
      const box = element('div', 'health-dim');
      const head = element('div', 'health-dim-head');
      head.append(element('strong', '', dim.label), element('span', 'meta', dim.score + '/' + dim.max));
      const bar = element('div', 'health-dim-bar');
      const ratio = dim.max > 0 ? dim.score / dim.max : 1;
      const fill = element('div', 'health-dim-fill');
      fill.style.width = Math.max(0, Math.min(100, ratio * 100)).toFixed(1) + '%';
      fill.dataset.level = ratio >= 0.8 ? 'good' : ratio >= 0.5 ? 'warn' : 'bad';
      bar.append(fill);
      box.append(head, bar, element('small', 'meta', dim.detail + (dim.measured ? '' : '（未计量）')));
      dims.append(box);
    }
    const list = $('healthFindings');
    list.replaceChildren();
    const sevText = {high: '高优先级', medium: '需关注', info: '提示'};
    for (const f of h.findings || []) {
      const li = element('li');
      const sev = element('span', 'health-sev', sevText[f.severity] || '提示');
      sev.dataset.severity = f.severity || 'info';
      const head = element('strong', '', f.title);
      head.prepend(sev);
      li.append(head, element('span', 'meta', f.detail));
      if (f.target) {
        const btn = element('button', 'diagnostic-link', f.target.label || '定位');
        btn.type = 'button';
        btn.onclick = () => {
          const t = f.target;
          if (t.kind === 'request' && report.requests[t.step - 1]) {
            rememberTimeline(); pickStep(t.step, true); selectTab($('browserTab'), $('browserTitle'));
            window.ContextGlow?.($('browserCard'));
          } else if (t.kind === 'cache_pair' && report.requests[t.from_step - 1] && report.requests[t.to_step - 1]) {
            openComparison(report.requests[t.from_step - 1], report.requests[t.to_step - 1], '', true);
            window.ContextGlow?.($('cacheComparison'));
          } else if (t.kind === 'residency') {
            openResidency({step: t.step, item_index: t.item_index}, 'healthCard');
          } else if (t.kind === 'activity_line') {
            window.ContextActivity.openLine({line: t.line, anchor: t.anchor});
          } else if (t.kind === 'file_subject' && t.subject) {
            window.ContextActivity.openSubject?.('file', t.subject);
          }
        };
        li.append(btn);
      }
      list.append(li);
    }
    if (!list.childElementCount) list.append(element('li', 'meta', '当前未检测到明显风险项。'));
    const recs = h.recommendations || [];
    const recBox = $('healthRecsBox'), recList = $('healthRecs');
    if (recBox && recList) {
      recList.replaceChildren();
      for (const tip of recs) recList.append(element('li', 'meta', tip));
      recBox.hidden = !recs.length;
    }
    $('healthCompactCmd').textContent = h.smart_compact_cmd || '';
    $('healthCompactBox').hidden = !h.smart_compact_cmd;
  }

  let fleetSelectHandler = null;
  function renderFleet(fleet, onSelect) {
    if (onSelect !== undefined) fleetSelectHandler = onSelect;
    const card = $('fleetCard');
    if (!fleet || !fleet.members?.length || (fleet.subagent_count === 0 && fleet.members.length <= 1)) {
      card.hidden = true;
      return;
    }
    card.hidden = false;
    $('fleetBadge').textContent = '主线程 + ' + number(fleet.subagent_count) + ' 子代理' +
      (fleet.running_count ? ' · ' + fleet.running_count + ' 运行中' : '');
    const t = fleet.totals || {};
    $('fleetTotals').textContent = '编队合计 · Token ' + number(t.total_tokens) +
      ' · 请求 ' + number(t.requests) + ' · 失败 ' + number(t.failures) +
      ' (' + fleet.metered_members + '/' + fleet.member_count + ' 含计量)';
    const cur = fleet.members.find(m => m.is_self);
    const rootBtn = $('fleetReturnRoot');
    rootBtn.hidden = !(fleetSelectHandler && cur && !cur.is_root && fleet.root_source_id);
    rootBtn.onclick = e => {
      e.preventDefault(); e.stopPropagation();
      if (fleetSelectHandler && fleet.root_source_id) fleetSelectHandler(fleet.root_source_id);
    };
    const host = $('fleetMembers');
    host.replaceChildren();
    for (const m of fleet.members) {
      const li = element('li', 'fleet-row' + (m.is_self ? ' is-self' : '') + (m.is_root ? ' is-root' : ''));
      li.style.setProperty('--depth', String(Math.min(4, m.depth || 0)));
      const head = element('div', 'fleet-row-head');
      const role = element('span', 'fleet-role', (m.is_self ? '● ' : '') + m.role);
      const status = element('span', 'fleet-state' + (m.running ? ' is-running' : ''), m.running ? '运行中' : '静默');
      head.append(role, status);
      if (m.model) head.append(element('span', 'meta', m.model));
      const metrics = element('div', 'fleet-row-meta meta',
        number(m.turns) + ' 轮 · ' + number(m.requests) + ' 请求 · Token ' + number(m.total_tokens) +
        (m.failures ? ' · 失败 ' + number(m.failures) : ''));
      const title = element('div', 'fleet-row-title', m.title || m.thread_id || '未命名');
      const info = element('div', 'fleet-row-info');
      info.append(head, title, metrics);
      li.append(info);
      if (fleetSelectHandler && m.source_id && !m.is_self) {
        const btn = element('button', 'diagnostic-link', '切入查看');
        btn.type = 'button';
        btn.onclick = () => fleetSelectHandler(m.source_id);
        li.append(btn);
      }
      host.append(li);
    }
  }

  $('healthCopyCompact').onclick = async () => {
    const cmd = $('healthCompactCmd').textContent;
    if (!cmd) return;
    const btn = $('healthCopyCompact');
    try {
      await navigator.clipboard.writeText(cmd);
      btn.textContent = '✓ 已复制'; btn.classList.add('copied-ok');
      setText('healthCopyStatus', '已复制定制 /compact 指令。');
      setTimeout(() => { btn.textContent = '复制 /compact'; btn.classList.remove('copied-ok'); setText('healthCopyStatus', ''); }, 1800);
    } catch {
      const range = document.createRange();
      range.selectNodeContents($('healthCompactCmd'));
      const sel = window.getSelection();
      sel?.removeAllRanges(); sel?.addRange(range);
      setText('healthCopyStatus', '剪贴板受限，已选中指令，请按 Ctrl/⌘+C 复制。');
    }
  };

  document.addEventListener('context-loaded', revealResidency);
  $('returnResidency').onclick = () => {
    const control = $(residencyOrigin?.id) || $('residencyTitle');
    selectTab($('overviewTab'), control);
  };

  function itemsAt(line, item) {
    return item.line <= line && (item.end_line == null || item.end_line > line);
  }

  const bySize = (a, b) => b.estimate_tokens - a.estimate_tokens || a.index - b.index;

  function matchContent(added, removed, retained = []) {
    const removedByContent = new Map();
    for (const item of removed) {
      const key = item.content_ref ?? item.index;
      if (!removedByContent.has(key)) removedByContent.set(key, []);
      removedByContent.get(key).push(item);
    }
    // Cancel one retired copy per exact, same-category re-injection.
    const changes = [], addedIds = new Set();
    for (const item of added) {
      const copies = removedByContent.get(item.content_ref ?? item.index);
      if (copies?.length) { copies.pop(); retained.push(item); }
      else { changes.push(item); addedIds.add(item.index); }
    }
    for (const copies of removedByContent.values()) for (const item of copies) changes.push(item);
    return {changes: changes.sort(bySize), addedIds, retained};
  }

  function contextView(request) {
    const prior = previousFor(request);
    if (cachedView && cachedView.request === request && cachedView.prior === prior) return cachedView;
    const line = request ? snapshotLine(request) : report.summary.lines;
    const priorLine = prior ? snapshotLine(prior) : 0;
    const lastLine = Math.max(line, priorLine);
    const grouped = new Map(report.categories.map(cat => [cat.key, {items: [], tokens: 0, priorCount: 0, priorTokens: 0}]));
    const added = [], removed = [];
    for (const item of report.items) {
      if (item.line > lastLine) break;
      const group = grouped.get(item.category);
      if (!group) continue;
      const current = itemsAt(line, item);
      if (current) { group.items.push(item); group.tokens += item.estimate_tokens; }
      if (!prior) continue;
      const earlier = itemsAt(priorLine, item);
      if (earlier) { group.priorCount++; group.priorTokens += item.estimate_tokens; }
      if (current === earlier) continue;
      if (current) added.push(item);
      else removed.push(item);
    }
    cachedView = {request, prior, line, grouped, ...matchContent(added, removed)};
    return cachedView;
  }

  function selectedCompaction() {
    if (compactionLine == null) return null;
    return report.events.find(event => event.line === compactionLine && event.kind === 'compaction') || null;
  }

  function bindCompaction(event) {
    selectedStep = event.after_step || null;
    comparisonStep = event.before_step || null;
  }

  function openCompaction(event) {
    rememberTimeline();
    comparingCache = false;
    if (mode !== 'step') setGrouping('step');
    compactionLine = event.line;
    compactionKind = 'retained';
    if (!event.history_available) compactionKind = 'later';
    else if (!event.prior_history_available) compactionKind = 'replacement';
    changesOnly = false;
    hoveredStep = null;
    itemPage = 0;
    $('changeCategory').value = $('itemSearch').value = '';
    bindCompaction(event);
    if (event.step) locateStep(event.step);
    drawTimeline();
    renderBrowser();
    renderBrief();
    selectTab($('browserTab'), $('compactKinds').querySelector('[aria-pressed="true"]'));
  }

  function openInsightTarget(action, target) {
    if (action === 'compaction') {
      const event = report.events.find(e => e.kind === 'compaction' && e.line === target.line &&
        e.timestamp === target.timestamp && e.turn_id === target.turn_id && e.response_id === target.response_id);
      if (!event) return false;
      openCompaction(event);
      return true;
    }
    if (action !== 'occupancy') return false;
    const matches = r => {
      if (!r || r.compaction || r.input_tokens !== target.input_tokens || r.window !== target.window ||
          r.turn_id !== target.turn_id || r.model !== target.model) return false;
      if (target.response_id) return r.response_id === target.response_id;
      const time = r.metered_at === undefined ? r.timestamp : r.metered_at;
      return (r.token_count_line ?? r.line) === target.line && time === target.timestamp;
    };
    const indexed = report.requests[target.step - 1];
    const request = matches(indexed) ? indexed : report.requests.find(matches);
    if (!request) return false;
    if (mode !== 'step') setGrouping('step');
    const amounts = request.categories_estimate;
    category = report.categories[amounts.indexOf(Math.max(...amounts))]?.key || 'system';
    $('itemSearch').value = $('changeCategory').value = '';
    pickStep(request.step, true);
    selectTab($('browserTab'), $('browserTitle'));
    return true;
  }

  function compactionView(event) {
    if (cachedCompaction?.event === event) return cachedCompaction;
    const before = report.requests[event.before_step - 1], after = report.requests[event.after_step - 1];
    const family = report.events.filter(e => e.kind === 'compaction' && e.group_line === event.group_line);
    const nextEvent = family[event.group_index];
    const end = nextEvent ? nextEvent.line - 1 : after ? snapshotLine(after) : report.summary.lines;
    const retained = [], added = [], retired = [], later = [];
    for (const item of report.items) {
      if (item.line > end) break;
      if (item.line > event.line) { later.push(item); continue; }
      if (!event.history_available) continue;
      const wasPresent = itemsAt(event.line - 1, item);
      const isPresent = itemsAt(event.line, item);
      if (isPresent && wasPresent) retained.push(item);
      else if (isPresent) added.push(item);
      else if (wasPresent) retired.push(item);
    }
    const lists = {retained:null, removed:null, replacement:null, later:later.sort(bySize)};
    if (event.history_available && event.prior_history_available) {
      const diff = matchContent(added, retired, retained);
      lists.retained = diff.retained.sort(bySize);
      lists.removed = diff.changes.filter(item => !diff.addedIds.has(item.index));
      lists.replacement = diff.changes.filter(item => diff.addedIds.has(item.index));
    } else if (event.history_available) {
      lists.replacement = added.sort(bySize);
    }
    cachedCompaction = {event, before, after, family, end, lists};
    return cachedCompaction;
  }

  const compactLabels = {retained:'保留', removed:'移除', replacement:'压缩时新增', later:'随后写入'};

  function renderCompactionTrend(event) {
    const trend = event.trend;
    const rows = (trend?.steps || []).map(step => report.requests[step - 1]);
    const first = rows[0], last = rows[rows.length - 1];
    const ratio = r => r.input_tokens / r.window;
    const reasons = {threshold:'已达 80%', end:'截至日志末尾', model:'模型切换', window:'窗口变化',
      compaction:'再次压缩', missing:'后续计量不完整'};
    const note = !first && trend?.stop === 'end' ? '等待压缩后的首次计量' : reasons[trend?.stop] || '暂无可比计量';
    setText('compactTrendStatus', rows.length ? note + (trend.stop === 'threshold' ? '' : ' · 80% 参考线') +
      ' · 相隔 ' + number(rows.length - 1) + ' 次普通请求' : note);
    const plot = $('compactTrendPlot');
    plot.replaceChildren();
    plot.style.display = rows.length ? '' : 'none';
    if (first) {
      const ceiling = rows.reduce((max, r) => Math.max(max, ratio(r)), 1);
      const y = v => 41 - 38 * v / ceiling;
      const x = i => 2 + 476 * i / Math.max(1, rows.length - 1);
      plot.append(svg('line', {x1:0, x2:480, y1:y(.8), y2:y(.8), class:'trend-threshold'}));
      plot.append(svg('polyline', {points:rows.map((r,i) => x(i).toFixed(2) + ',' + y(ratio(r)).toFixed(2)).join(' '), class:'trend-line'}));
      plot.append(svg('circle', {cx:x(rows.length - 1), cy:y(ratio(last)), r:2, class:'trend-point'}));
    }
    for (const [id, prefix, r] of [['compactTrendStart','起点',first],['compactTrendEnd','终点',last]]) {
      const button = $(id);
      button.hidden = !r || (id === 'compactTrendEnd' && r === first);
      if (!r) continue;
      button.textContent = prefix + ' R' + r.step + ' · ' + percent(ratio(r));
      button.title = [r.model, number(r.input_tokens) + ' / ' + number(r.window), r.timestamp].filter(Boolean).join(' · ');
      button.onclick = () => {
        category = 'tool';
        $('itemSort').value = 'large';
        $('itemSearch').value = '';
        pickStep(r.step, true);
        $('browserTitle').focus({preventScroll:true});
      };
    }
    const outputs = $('compactTrendOutputs');
    outputs.hidden = rows.length < 2;
    outputs.onclick = rows.length >= 2 ? () => openComparison(first, last, 'tool') : null;
  }

  function renderCompaction(view) {
    const {event, before, after, family, end, lists} = view;
    for (const [side, request, missing] of [['Before', before, '缺少前次计量'], ['After', after, '等待下一次计量']]) {
      setText('compact' + side, number(request?.input_tokens));
      setText('compact' + side + 'Source', request ?
        'R' + request.step + ' · ' + (request.model || '模型未知') + ' · 窗口 ' + number(request.window) : missing);
    }
    setText('compactDeltaLabel', family.length > 1 ? '整段观测变化' : '观测变化');
    setText('compactDelta', before && after ? signed(after.input_tokens - before.input_tokens) : '—');
    $('compactDelta').title = '前后普通请求的输入差值，包含期间新写入的内容';
    const selector = $('compactGroup');
    selector.hidden = family.length < 2;
    if (!selector.hidden) {
      const signature = family.map(e => e.line).join(',');
      if (signature !== selector.dataset.lines) {
        selector.replaceChildren(...family.map(e => new Option('第 ' + e.group_index + ' 次 · L' + e.line, String(e.line))));
        selector.dataset.lines = signature;
      }
      selector.value = String(event.line);
    }
    const notes = [];
    if (family.length > 1) notes.push('连续 ' + family.length + ' 次压缩共用前后计量');
    if (new Set([before?.turn_id, event.turn_id, after?.turn_id].filter(Boolean)).size > 1) notes.push('计量区间跨轮次');
    if (!event.history_available) notes.push('本次缺少替换历史');
    else if (!event.prior_history_available) notes.push('上次缺少替换历史，本次可查看写入的记录');
    if (event.encrypted_summaries) notes.push(number(event.encrypted_summaries) + ' 条摘要仅有加密记录');
    if (compactionKind === 'later') notes.push(end > event.line ? '记录范围 L' + (event.line + 1) + '–L' + end : '压缩后暂无新记录');
    $('compactNotice').textContent = notes.join(' · ');
    renderCompactionTrend(event);
    for (const button of $('compactKinds').children) {
      const kind = button.dataset.kind;
      const label = kind === 'replacement' && event.history_available && !event.prior_history_available ? '替换历史' : compactLabels[kind];
      button.firstChild.textContent = label + ' ';
      button.querySelector('span').textContent = number(lists[kind]?.length);
      button.setAttribute('aria-pressed', String(compactionKind === kind));
    }
  }

  function renderCacheComparison(request, prior, changes, addedIds) {
    const host = $('cacheComparison');
    host.hidden = !(comparingCache && changesOnly && prior && request);
    if (host.hidden) return;
    const a = cacheReading(prior), b = cacheReading(request);
    const pair = (label, first, second, format = number) => label + ' ' + format(first) + ' → ' + format(second);
    setText('cacheCompareReadings', [pair('缓存输入', prior.usage?.cached_input_tokens, request.usage?.cached_input_tokens),
      pair('未缓存输入', a?.fresh, b?.fresh), pair('命中率', a?.hit, b?.hit, percent)].join(' · '));
    const between = report.events.filter(e => snapshotLine(prior) < e.line && e.line <= snapshotLine(request));
    const modelEvents = between.filter(e => e.kind === 'model' && e.turn_id && [prior.turn_id, request.turn_id].includes(e.turn_id));
    const cuts = between.filter(e => e.kind === 'compaction');
    const markers = [turnRelation(prior, request)];
    if (prior.model && request.model && prior.model !== request.model) markers.push('模型切换');
    else if (modelEvents.length) markers.push('区间内记录模型切换');
    if (!prior.model || !request.model) markers.push('模型记录不全');
    if (!prior.window || !request.window) markers.push('窗口记录不全');
    else if (prior.window !== request.window) markers.push('窗口变化');
    if (cuts.length) markers.push('区间内 ' + cuts.length + ' 次压缩');
    setText('cacheBoundaries', markers.join(' · '));
    diagnostics.compare(prior, request);
    const list = $('cacheTopChanges');
    list.replaceChildren();
    for (const item of changes.slice(0, 3)) {
      const added = addedIds.has(item.index);
      const li = element('li');
      li.append(element('strong', '', (added ? '新增' : '移除') + ' · ' + item.label + ' · L' + item.line),
        element('span', 'meta', '≈' + (added ? '+' : '−') + number(item.estimate_tokens) + ' Token'));
      list.append(li);
    }
    if (!changes.length) list.append(element('li', 'meta', '两次请求间没有可见条目变化'));
  }

  function renderBrowser() {
    const event = selectedCompaction();
    const detailed = changesOnly || !!event;
    const traceRequest = report.requests[selectedStep - 1] || report.requests.at(-1);
    $('requestTrace').hidden = !!event || !traceRequest?.turn_id;
    $('requestTrace').onclick = () => diagnostics.openWall(traceRequest.turn_id);
    $('browserReading').hidden = Boolean(event) || selectedStep == null;
    $('browserCard').dataset.changes = String(detailed);
    $('browserCard').dataset.compaction = String(!!event);
    $('itemSort').hidden = detailed;
    $('changeCategory').hidden = $('changesNote').hidden = !detailed;
    $('compactionDetail').hidden = !event;
    setText('browserTitle', event ? '压缩前后对比' : '上下文浏览器');
    if (event) {
      $('cacheComparison').hidden = true;
      $('comparisonToolbar').hidden = true;
      $('live').setAttribute('aria-pressed','false');
      setText('browserPosition','L' + event.line + ' · ' + shortTime(event.timestamp, true));
      const view = compactionView(event);
      renderCompaction(view);
      renderItems(view.lists[compactionKind] || [], {compaction:view, turn:event.turn_id});
      return;
    }
    const request = report.requests[selectedStep - 1];
    const {prior, line, grouped, changes, addedIds} = contextView(request);
    renderCacheComparison(request, prior, changes, addedIds);
    $('comparisonToolbar').hidden = !prior;
    $('snapshotItems').setAttribute('aria-pressed', String(!changesOnly));
    $('changedItems').setAttribute('aria-pressed', String(changesOnly));
    if (prior) {
      setText('comparisonPair', 'R' + prior.step + ' → R' + request.step);
      setText('comparisonInputs', '输入 ' + number(prior.input_tokens) + ' → ' + number(request.input_tokens));
      const bounds = [snapshotLine(prior), snapshotLine(request)].sort((a,b) => a-b);
      const cuts = report.events.filter(e => e.kind === 'compaction' && bounds[0] < e.line && e.line <= bounds[1]);
      setText('comparisonWindows', 'A ' + (prior.model || '—') + ' / 窗口 ' + number(prior.window) +
        ' → B ' + (request.model || '—') + ' / 窗口 ' + number(request.window) +
        (cuts.length ? ' · 跨 ' + cuts.length + ' 次压缩' : '') +
        (cuts.some(e => !e.history_available) ? ' · 缺少替换历史，条目差异仅覆盖可见记录' : ''));
      setText('comparisonDelta', prior.input_tokens != null && request.input_tokens != null ?
        'Δ ' + signed(request.input_tokens - prior.input_tokens) + ' Token' : '差值未计量');
    }
    const categoryList = $('categories');
    const focusedCategory = categoryList.contains(document.activeElement) ? document.activeElement.dataset.category : null;
    categoryList.replaceChildren();
    $('live').setAttribute('aria-pressed', String(!request));
    setText('browserPosition', request ? 'R' + selectedStep + ' · L' + line : 'Live · 日志末尾');
    const reading = [request?.model];
    if (request?.input_tokens != null) {
      reading.push(number(request.input_tokens) + ' / ' + number(request.window));
      if (request.window) reading.push((request.input_tokens / request.window * 100).toFixed(2).replace(/\.00$/, '') + '%');
    }
    setText('browserReading', reading.filter(Boolean).join(' · '));

    for (const [index, cat] of report.categories.entries()) {
      const group = grouped.get(cat.key);
      const amount = request ? request.categories_estimate[index] : group.tokens;
      const control = element('button', 'category');
      control.dataset.category = cat.key;
      control.setAttribute('aria-pressed', String(cat.key === category));
      control.title = cat.name + ' · ' + number(group.items.length) + ' 项 · ≈' + number(amount) + ' tokens estimate';
      control.append(dot(cat.color), element('span', 'name', cat.key === 'tool' ? '工具结果' : cat.name), element('span', 'count', compact(group.items.length)),
        element('span', 'tokens', '≈' + compact(amount)));
      if (prior) {
        const countChange = group.items.length - group.priorCount;
        const tokenChange = group.tokens - group.priorTokens;
        if (countChange || tokenChange) {
          const badge = element('span', 'diff category-diff' + (tokenChange < 0 || (!tokenChange && countChange < 0) ? ' negative' : ''),
            signed(countChange) + ' 项 · ≈' + signed(tokenChange, compact));
          badge.title = '相对 R' + prior.step + ' 的可见条目估算变化';
          control.append(badge);
        }
      }
      control.onclick = () => pickCategory(cat.key);
      categoryList.append(control);
    }
    if (focusedCategory) Array.from(categoryList.children).find(el => el.dataset.category === focusedCategory)?.focus({preventScroll:true});

    const entries = changesOnly ? changes : grouped.get(category)?.items || [];
    renderItems(entries, {addedIds, turn:request?.turn_id});
  }

  function renderOutputSources(detail, copies) {
    const host = detail.querySelector('.output-sources');
    function show(item) {
      const original = report.items[item.original_output] || item;
      const call = report.items[item.call_index ?? original.call_index];
      const callLine = item.call_line ?? original.call_line;
      const source = ['输出 L' + original.line];
      if (item.source === 'compacted') source.push('压缩历史 L' + item.line + ' · 第 ' + (item.slot + 1) + ' 项');
      host.replaceChildren(element('div', 'meta', source.join(' · ')));
      if (callLine != null) {
        const invocation = element(call ? 'details' : 'div', 'source-call');
        const label = '原调用 L' + callLine + ' · ' + (call?.label || item.label);
        if (call) {
          const pre = element('pre', '', call.preview);
          const full = element('button', '', '读取调用原文');
          full.type = 'button';
          full.onclick = () => expand(call, pre, full);
          invocation.append(element('summary', '', label), pre, full);
        } else invocation.textContent = label;
        host.append(invocation);
      } else host.append(element('span', 'meta', '原调用未记录'));
      const pre = detail.querySelector(':scope > pre');
      const full = detail.querySelector(':scope > button');
      pre.textContent = original.preview + (original.chars > original.preview.length ? '\n…（预览已截断）' : '');
      full.textContent = '读取全文';
      full.disabled = false;
      full.onclick = () => expand(original, pre, full);
      detail.querySelector('.trim-this-output')?.remove();
      if (diagnostics.canTrim(original.index)) {
        const trim = element('button', 'diagnostic-link trim-this-output', '试算这份输出');
        trim.type = 'button'; trim.onclick = () => diagnostics.openTrim(original.index);
        full.after(trim);
      }
    }
    const selected = Number(detail.querySelector('.source-picker')?.value);
    detail.querySelector('.source-picker')?.remove();
    const current = copies.find(item => item.index === selected)
      || copies.find(item => item.index === Number(detail.dataset.index)) || copies[0];
    if (copies.length > 1) {
      const picker = element('select', 'source-picker');
      picker.setAttribute('aria-label', '选择这份工具输出的来源');
      for (const item of copies) {
        picker.add(new Option(item.label + ' · L' + item.line +
          (item.slot == null ? '' : ' / ' + (item.slot + 1)), String(item.index)));
      }
      picker.value = String(current.index);
      picker.onchange = () => show(report.items[Number(picker.value)]);
      host.before(picker);
    }
    show(current);
  }

  function renderItems(entries, {compaction, addedIds, turn}) {
    const detailed = changesOnly || !!compaction;
    const query = $('itemSearch').value.trim().toLowerCase();
    const categoryFilter = detailed ? $('changeCategory').value : '';
    const ranked = !detailed && $('itemSort').value === 'large';
    let historyGap = null;
    if (ranked) {
      const request = report.requests[selectedStep - 1];
      const line = request ? snapshotLine(request) : report.summary.lines;
      for (const e of report.events) {
        if (e.line > line) break;
        if (e.kind === 'compaction') historyGap = e.history_available ? null : e.line;
      }
      if (historyGap) entries = entries.filter(item => item.line > historyGap);
    }
    let candidates = entries.filter(item => (!categoryFilter || item.category === categoryFilter) &&
      (!query || (item.label + ' ' + item.preview).toLowerCase().includes(query)));
    const copiesByContent = new Map();
    if (ranked) {
      const seen = new Set();
      for (const item of entries) {
        const key = item.content_ref ?? item.index;
        if (!copiesByContent.has(key)) copiesByContent.set(key, []);
        copiesByContent.get(key).push(item);
      }
      candidates = candidates.filter(item => {
        const key = item.content_ref ?? item.index;
        if (seen.has(key)) return false;
        seen.add(key);
        return true;
      });
    }
    if (ranked || (!detailed && $('itemSort').value === 'size')) candidates.sort(bySize);
    const size = ITEM_PAGE_SIZE;
    const pages = Math.max(1, Math.ceil(candidates.length / size));
    itemPage = Math.max(0, Math.min(itemPage, pages - 1));
    const host = $('itemRows');
    const focused = host.contains(document.activeElement) ? document.activeElement : null;
    const oldDetails = new Map([...host.querySelectorAll('details[data-index][open], details[data-index]:focus-within')].map(detail => [Number(detail.dataset.index), detail]));
    host.replaceChildren();
    setText('positionHeading', detailed ? '状态 / 行' : '# / 行');
    for (const item of candidates.slice(itemPage * size, (itemPage + 1) * size)) {
      const row = element('tr');
      const added = addedIds?.has(item.index);
      const pos = element('td', 'small item-position', number(item.index + 1));
      if (detailed) {
        let label = added ? '新增' : '移除';
        let style = added ? 'diff' : 'diff negative';
        if (compaction) {
          label = {retained:'保留', removed:'移除', replacement:'重注入', later:'随后写入'}[compactionKind];
          if (compactionKind === 'retained' && item.line === compaction.event.line) label = '原样重注入';
          style = compactionKind === 'removed' ? 'diff negative' : compactionKind === 'retained' ? 'diff neutral' : 'diff';
        }
        pos.replaceChildren(element('span', style, label), element('span', 'change-line', 'L' + item.line));
      }
      pos.title = '日志行 ' + number(item.line);
      const cell = element('td', 'preview');
      const existing = oldDetails.get(item.index);
      const detailMode = detailed ? 'changes' : ranked ? 'grouped' : 'single';
      const detail = existing?.dataset.mode === detailMode ? existing : element('details');
      detail.dataset.mode = detailMode;
      detail.dataset.index = item.index;
      let summary = detail.querySelector('summary');
      if (summary) summary.replaceChildren();
      else {
        summary = element('summary', 'item-summary');
        const info = element('div', 'small item-detail-meta', number(item.chars) + ' 字符 · ≈' + number(item.estimate_tokens) + ' tokens estimate');
        const pre = element('pre', '', item.preview + (item.chars > item.preview.length ? '\n…（预览已截断）' : ''));
        const full = element('button', '', '读取全文');
        full.onclick = () => expand(item, pre, full);
        detail.append(summary, info, pre, full);
      }
      const copies = ranked && copiesByContent.get(item.content_ref ?? item.index);
      if (copies) {
        summary.append(element('span', 'item-origin', (selectedStep ? '本窗口 ' : '日志末尾 ') + number(copies.length) + ' 份 · L' + item.line +
          (item.call_line == null ? '' : ' · 调用 L' + item.call_line)));
      }
      if (item.category === 'tool' && !detailed) {
        const sources = copies || [item];
        if (!detail.querySelector('.output-sources')) detail.querySelector('pre').before(element('div', 'output-sources'));
        const revision = sources.map(copy => copy.index).join(',');
        const show = () => {
          if (detail.open && detail.dataset.copies !== revision) {
            renderOutputSources(detail, sources);
            detail.dataset.copies = revision;
          }
        };
        detail.ontoggle = show;
        show();
      }
      if (detailed) {
        const origin = report.categories.find(entry => entry.key === item.category)?.name || item.category;
        const otherTurn = turn && item.turn_id && item.turn_id !== turn;
        summary.append(element('span', 'item-origin', origin + (item.compaction_summary ? ' · 可见摘要' : '') + (otherTurn ? ' · 其他轮次' : '')));
      } else if (added) summary.append(element('span', 'diff', '+≈' + compact(item.estimate_tokens)));
      summary.append(element('b', '', item.label), document.createTextNode(' · ' + item.preview.replace(/\s+/g, ' ')));
      cell.append(detail);
      row.append(pos, cell, element('td', 'num', '≈' + number(item.estimate_tokens)));
      host.append(row);
    }
    if (!candidates.length) {
      let message = '此分类没有可见条目';
      if (changesOnly) message = entries.length ? '没有匹配的变化条目' : '两次计量之间没有可见条目变化';
      if (compaction) {
        message = entries.length ? '没有匹配的条目' : '这一组没有可见条目';
        if (!compaction.lists[compactionKind]) message = '替换历史不完整，这一组无法核对';
      }
      emptyRow(host, 3, message);
    }
    if (changesOnly) {
      const additions = candidates.filter(item => addedIds.has(item.index)).length;
      setText('itemCount', '新增 ' + number(additions) + ' · 移除 ' + number(candidates.length - additions));
    } else setText('itemCount', compaction && !compaction.lists[compactionKind] ? '数量未知' :
      number(candidates.length) + (ranked ? ' 种内容 · 按单份大小' : ' 项') +
      (historyGap ? ' · L' + historyGap + ' 缺少替换历史，仅列随后写入的条目' : ''));
    setText('itemPage', (itemPage + 1) + ' / ' + pages);
    $('itemsPrev').disabled = itemPage === 0;
    $('itemsNext').disabled = itemPage >= pages - 1;
    if (focused?.isConnected) focused.focus({preventScroll:true});
  }

  async function* fileLines(file) {
    const reader = file.stream().getReader();
    const decoder = new TextDecoder('utf-8');
    let buffer = '';
    try {
      while (true) {
        const {value, done} = await reader.read();
        buffer += done ? decoder.decode() : decoder.decode(value, {stream: true});
        let newline;
        while ((newline = buffer.indexOf('\n')) >= 0) {
          yield buffer.slice(0, newline).replace(/\r$/, '');
          buffer = buffer.slice(newline + 1);
        }
        if (done) {
          if (buffer) yield buffer;
          break;
        }
      }
    } finally {
      await reader.cancel().catch(() => {});
      reader.releaseLock();
    }
  }

  function readable(value) {
    if (typeof value === 'string') return value;
    if (Array.isArray(value)) return value.map(readable).filter(Boolean).join('\n');
    if (value && typeof value === 'object') {
      if (typeof value.text === 'string') return value.text;
      for (const key of ['content', 'summary', 'output']) if (key in value) return readable(value[key]);
    }
    return '';
  }

  async function expand(item, pre, button) {
    if (expandInPanel) return expandInPanel(item, pre, button);
    if (!sourceFile) {
      setText('sourceStatus', '先选择对应原日志，再点击读取全文。');
      $('sourceFile').click();
      return;
    }
    button.disabled = true;
    button.textContent = '读取中…';
    try {
      let position = 0;
      for await (const line of fileLines(sourceFile)) {
        if (++position !== item.line) continue;
        let payload = JSON.parse(line.trim()).payload || {};
        if (item.source === 'compacted') payload = payload.replacement_history?.[item.slot] || {};
        let content = item.source === 'session_meta' ? readable(payload.base_instructions)
          : payload.type === 'compaction' ? readable(payload.content) || readable(payload.summary)
          : payload.type === 'additional_tools' ? JSON.stringify(payload.tools, null, 2)
          : readable(payload.content || payload.output || payload.summary || payload.arguments || payload.input) || JSON.stringify(payload, null, 2);
        if (payload.type === 'message' && payload.role === 'developer' && content.includes('<skills_instructions>')) {
          const offset = content.indexOf('<skills_instructions>');
          const opening = offset + '<skills_instructions>'.length;
          const closing = content.indexOf('</skills_instructions>', opening);
          const skill = content.slice(opening, closing < 0 ? undefined : closing);
          content = item.category === 'skill' ? skill : content.slice(0, offset) + (closing < 0 ? '' : content.slice(closing + '</skills_instructions>'.length));
        }
        pre.textContent = content;
        button.textContent = '全文已读取（仅本机内存）';
        return;
      }
      throw Error('原文件缺少对应行');
    } catch (error) {
      pre.textContent = '读取失败：' + error.message;
      button.textContent = '重试';
      button.disabled = false;
    }
  }

  async function selectFile() {
    const file = $('sourceFile').files[0];
    if (!file) return;
    try {
      let position = 0, meta = null;
      for await (const line of fileLines(file)) {
        try {
          const entry = JSON.parse(line.trim());
          if (entry.type === 'session_meta') { meta = entry.payload; break; }
        } catch {}
        if (++position >= 100) break;
      }
      if (report.meta.id && meta?.id !== report.meta.id) throw Error('thread ID 不匹配');
      if (report.meta.session_id && meta?.session_id !== report.meta.session_id) throw Error('session ID 不匹配');
      if (file.size < report.source_snapshot.bytes) throw Error('文件比报告快照短');
      sourceFile = file;
      setText('sourceStatus', '已选择 ' + file.name);
    } catch (error) {
      sourceFile = null;
      setText('sourceStatus', '未使用所选文件：' + error.message);
    }
  }

  function renderTools() {
    const host = $('toolRows');
    host.replaceChildren();
    for (const tool of report.tools) {
      const row = element('tr');
      for (const [index, value] of [tool.name, number(tool.calls), number(tool.outputs), number(tool.timed_calls),
        seconds(tool.average_seconds), seconds(tool.total_seconds)].entries()) {
        row.append(element('td', index ? 'num' : 'path', value));
      }
      host.append(row);
    }
    if (!report.tools.length) emptyRow(host, 6, '没有工具调用');
  }

  function renderTurns() {
    const query = $('turnSearch').value.trim().toLowerCase();
    const host = $('turnRows');
    host.replaceChildren();
    const firstRequest = new Map();
    for (const request of report.requests) if (!firstRequest.has(request.turn_id)) firstRequest.set(request.turn_id, request.step);
    for (const [index, turn] of report.turns.entries()) {
      if (![turn.turn_id, turn.user_preview, ...turn.models].join(' ').toLowerCase().includes(query)) continue;
      const row = element('tr');
      const id = element('td', 'path event-pos');
      const title = turn.user_preview || '第 ' + (index + 1) + ' 轮';
      const button = element('button', 'replay-link', title);
      button.dataset.turn = turn.turn_id;
      button.title = '按记录顺序回放 · ' + turn.turn_id;
      const step = firstRequest.get(turn.turn_id);
      button.onclick = () => openReplay(turn, title);
      id.append(button);
      const time = element('td', 'path', shortTime(turn.start) + ' → ' + shortTime(turn.end || turn.last_seen));
      time.title = (turn.start || '—') + ' → ' + (turn.end || turn.last_seen || '—');
      const counts = element('td', 'num');
      if (step != null) {
        const jump = element('button', '', number(turn.requests));
        jump.title = '查看本轮首个请求 R' + step;
        jump.onclick = () => openTimelineStep(step);
        counts.append(jump);
      } else counts.append(document.createTextNode(number(turn.requests)));
      counts.append(document.createTextNode(' / ' + number(turn.tool_calls)));
      row.append(id, element('td', 'path', turn.models.join(' → ') || '—'), time,
        element('td', 'num', number(turn.peak_input)), counts,
        element('td', 'nowrap', turn.aborted ? 'aborted' : turn.end ? 'complete' : 'open'));
      host.append(row);
    }
    if (!host.childElementCount) emptyRow(host, 6, '没有匹配的轮次');
  }

  function openReplay(turn, title) {
    replayOrigin = window.scrollY;
    replayTurn = turn.turn_id;
    replayCursor = 0;
    $('turnRows').closest('.table-scroll').hidden = true;
    $('turnSearch').hidden = true;
    $('turnReplay').hidden = false;
    $('replayRows').replaceChildren();
    $('replayTitle').textContent = title;
    $('replayTitle').title = turn.turn_id;
    $('replayRefresh').hidden = true;
    $('replayTitle').focus();
    readReplay();
  }

  async function readReplay() {
    const serial = ++replaySerial;
    const more = $('replayMore');
    more.disabled = true;
    more.hidden = true;
    setText('replayStatus', '正在读取本轮记录…');
    try {
      let page;
      if (loadReplay) page = await loadReplay(replayTurn, replayCursor, report.source_snapshot.generation);
      else {
        const all = report.turn_replay?.[replayTurn] || [];
        const remaining = all.filter(r => r.line > replayCursor);
        let end = Math.min(40, remaining.length);
        while (end < remaining.length && remaining[end].line === remaining[end - 1].line) end++;
        page = {entries:remaining.slice(0, end), count:all.length, next_line:end < remaining.length ? remaining[end - 1].line : null};
      }
      if (serial !== replaySerial) return;
      for (const entry of page.entries) {
        const row = element('li', 'replay-row');
        row.dataset.kind = entry.kind;
        row.append(element('span', 'small', 'L' + entry.line + ' · ' + shortTime(entry.timestamp, true)));
        const info = element('div');
        const r = entry.step && report.requests[entry.step - 1];
        if (r && r.turn_id === replayTurn && snapshotLine(r) === entry.line) {
          const link = element('button', '', entry.label + ' · ' + number(r.input_tokens) + ' 输入 Token');
          link.onclick = () => { openTimelineStep(r.step); $('returnReplay').hidden = false; };
          info.append(link);
        } else info.append(element('strong', '', entry.label));
        if (entry.detail) info.append(element('div', 'replay-detail', entry.detail));
        row.append(info);
        $('replayRows').append(row);
      }
      const count = $('replayRows').childElementCount;
      setText('replayStatus', count ? '已显示 ' + number(count) + ' / ' + number(page.count) + ' 条 · 按日志顺序' : '本轮没有可回放的已记录活动。');
      replayCursor = page.next_line;
      more.hidden = replayCursor == null;
      more.textContent = '继续回放';
    } catch (error) {
      if (serial !== replaySerial) return;
      setText('replayStatus', error.message);
      more.textContent = '重试';
      more.hidden = false;
    } finally {
      if (serial === replaySerial) more.disabled = false;
    }
  }
  function closeReplay(restore) {
    const id = replayTurn;
    replayTurn = null;
    replaySerial++;
    $('returnReplay').hidden = $('turnReplay').hidden = true;
    $('turnRows').closest('.table-scroll').hidden = $('turnSearch').hidden = false;
    $('replayRows').replaceChildren();
    if (restore) {
      [...$('turnRows').querySelectorAll('[data-turn]')].find(button => button.dataset.turn === id)?.focus({preventScroll:true});
      window.scrollTo(0, replayOrigin);
    }
  }
  $('replayClose').onclick = () => closeReplay(true);
  $('replayMore').onclick = readReplay;
  $('replayRefresh').onclick = () => {
    replayCursor = 0;
    $('replayRows').replaceChildren();
    $('replayRefresh').hidden = true;
    readReplay();
  };
  $('returnReplay').onclick = () => selectTab($('overviewTab'), $('replayTitle'));

  function renderEvents() {
    const filter = $('eventFilter').value;
    const host = $('eventRows');
    host.replaceChildren();
    const shown = report.events.filter(event => filter === 'all' || event.kind === filter);
    setText('eventCount', number(shown.length) + (filter === 'all' ? ' 项' : ' / ' + number(report.events.length) + ' 项'));
    for (const event of shown) {
      const type = EVENT[event.kind] || {name: event.kind, color: '#64748b'};
      const row = element('tr');
      const pos = element('td', 'event-pos');
      const button = element('button', '', event.step ? 'R' + event.step : '—');
      if (event.kind === 'compaction') {
        button.textContent = 'L' + event.line + ' · 对比';
        button.dataset.compactionLine = event.line;
        button.title = '查看 L' + event.line + ' 的压缩前后对比';
        button.onclick = () => openCompaction(event);
      } else {
        button.disabled = !event.step;
        button.onclick = () => openTimelineStep(event.step);
      }
      const time = element('div', 'small nowrap', shortTime(event.timestamp));
      time.title = event.timestamp || '';
      pos.append(button, time);
      const typeCell = element('td');
      const name = element('span', 'event-name');
      name.append(dot(type.color), document.createTextNode(type.name));
      typeCell.append(name);
      let description = event.description;
      if (event.kind === 'compaction') {
        description = '相邻计量 ' + number(event.before_input) + ' → ' + number(event.after_input);
        if (!event.after_step) description += ' · 等待下一次计量';
        if (event.group_size > 1) description += ' · 连续压缩 ' + event.group_index + '/' + event.group_size +
          (event.group_index === 1 ? ' · 整段差值' : ' · 差值见 L' + event.group_line);
      }
      row.append(pos, typeCell, element('td', 'path', description), element('td', 'num', signed(event.delta)));
      host.append(row);
    }
    if (!shown.length) emptyRow(host, 4, report.events.length ? '没有匹配的事件' : '还没有上下文事件');
  }

  function renderLimits() {
    const host = $('limitations');
    host.replaceChildren();
    const limits = [
      ...report.warnings, report.estimates.note, report.estimates.method,
      '累计来源 ' + report.summary.totals_source + ' · 当前上下文来源 ' + report.summary.current_source,
      'Cached 计入 input，reasoning 计入 output。压缩专用请求单独计数，对话峰值以 token_count 为准。',
      '压缩前后取日志中相邻的普通请求输入计量，按首次记录位置排序。期间新增输入计入观测变化。连续压缩共用一组计量，整段差值只记一次。',
      '时间条表示已结束轮次在日志跨度内的覆盖率。工具耗时包含调用至输出之间的等待；并行工具耗时可重叠。',
      (report.source_snapshot.parts > 1 ? `同一聊天的 ${report.source_snapshot.parts} 段日志已续接。` : '单文件报告。') +
        '父、子代理和分支分别统计。技能旗标对应显式 skills_instructions。',
      '工作目录 ' + (report.meta.cwd || '—'),
      '日志 ' + report.path + ' · ' + number(report.summary.lines) + ' 行 · ' + number(report.source_snapshot.bytes) + ' bytes',
    ];
    for (const value of limits) host.append(element('p', '', value));
    setText('diagnostics', JSON.stringify(report.diagnostics, null, 2));
    setText('footer', 'Codex Context Lite · ' + document.documentElement.dataset.version + ' · 本地日志');
    $('promptBody').replaceChildren();
    $('promptCard').classList.toggle('hide', !report.prompt_input);
    if (report.prompt_input) {
      $('promptBody').append(element('p', 'muted', report.prompt_input.note));
      for (const item of report.prompt_input.items || []) {
        statRow($('promptBody'), item.name, number(item.chars) + ' 字符 · ≈' + number(item.estimate_tokens) + ' tokens estimate');
      }
    }
  }

  function updatedStep(old) {
    if (!old) return null;
    const matches = request => {
      if (!request) return false;
      if (old.response_id && request.response_id) return old.response_id === request.response_id;
      return request.line === old.line || (request.token_count_line ?? request.line) === (old.token_count_line ?? old.line);
    };
    return matches(report.requests[old.step - 1]) ? old.step : report.requests.find(matches)?.step || null;
  }

  function update(next) {
    const old = report.requests[selectedStep - 1];
    const oldBase = report.requests[comparisonStep - 1];
    const hadData = report.requests.length > 0;
    const atEnd = start >= Math.max(0, groups.length - windowSize());
    const changed = report.path !== next.path || report.source_snapshot.generation !== next.source_snapshot.generation;
    report = next;
    hoveredStep = null;
    cachedView = null;
    cachedCompaction = null;
    if (changed) {
      document.dispatchEvent(new Event('context-source-change'));
      window.ContextSnippet.close();
      closeReplay(false);
      residencyOrigin = null;
      $('returnResidency').hidden = true;
      pendingFocus = null;
      timelineOrigin = cacheRequest = null;
      comparingCache = false;
      clearSlowOrigin();
      cachePage = 0;
      $('returnTimeline').hidden = true;
      $('compareA').value = $('compareB').value = '';
      setText('compareStatus', '');
      compactionLine = null;
      itemPage = 0;
      sourceFile = null;
      $('changeCategory').value = '';
      $('itemSearch').value = '';
      $('itemRows').replaceChildren();
    }
    const activeEvent = selectedCompaction();
    if (activeEvent) bindCompaction(activeEvent);
    else {
      compactionLine = null;
      selectedStep = changed ? null : updatedStep(old);
      comparisonStep = selectedStep ? updatedStep(oldBase) : null;
    }
    if (!comparisonStep) changesOnly = false;
    if (cacheRequest) cacheRequest = report.requests[updatedStep(cacheRequest) - 1] || null;
    const count = report.requests.length, firstComparison = !$('compareA').max;
    for (const id of ['compareA','compareB']) $(id).max = count;
    if ((firstComparison || changed || !hadData) && count >= 2) {
      $('compareA').value = count - 1; $('compareB').value = count;
    }
    $('compareRequests').disabled = count < 2;
    rebuildGroups();
    explorer.update(changed);
    diagnostics.refresh(changed);
    if (changed || !hadData || (atEnd && !selectedStep && !activeEvent)) start = Math.max(0, groups.length - windowSize());
    if (report.view === 'activity') {
      renderSessionTitle();
      window.ContextActivity.update(report, changed);
      return;
    }
    if (replayTurn && loadReplay) $('replayRefresh').hidden = false;
    renderSummary();
    renderHealth();
    if (report.fleet) renderFleet(report.fleet);
    renderColdStart();
    renderReasoning();
    renderResidency();
    renderFileInspector();
    renderSlowTurns(changed);
    inspectCache();
    renderLandmarks();
    if (report.view !== 'history') renderBrowser();
    renderBrief();
    renderEvents();
    renderTools();
    renderTurns();
    renderLimits();
    drawTimeline();
    window.ContextActivity.update(report, changed);
  }

  function setGrouping(next) {
    mode = next;
    hoveredStep = null;
    rebuildGroups();
    start = Math.max(0, groups.length - windowSize());
    for (const kind of ['step', 'turn']) $(kind + 'Mode').setAttribute('aria-pressed', String(mode === kind));
  }

  function toggleMode(next) {
    setGrouping(next);
    if (selectedStep) locateStep(selectedStep);
    drawTimeline();
    renderBrief();
  }

  $('stepMode').onclick = () => toggleMode('step');
  $('turnMode').onclick = () => toggleMode('turn');
  function setAxis(ratio) {
    occupancyAxis = ratio;
    $('occupancyAxis').setAttribute('aria-pressed', String(ratio));
    $('inputAxis').setAttribute('aria-pressed', String(!ratio));
    $('adaptive').disabled = ratio;
    $('adaptive').title = ratio ? '占用率按每次请求的窗口计算，缺少计量处留空' : '按可见范围缩放纵轴，关闭后使用窗口大小';
    rebuildGroups();
    if (selectedStep) locateStep(selectedStep);
    drawTimeline();
  }
  $('inputAxis').onclick = () => setAxis(false);
  $('occupancyAxis').onclick = () => setAxis(true);
  for (const [id, next] of [['deltaMode', true], ['totalMode', false]]) {
    $(id).onclick = () => {
      delta = next;
      $('deltaMode').setAttribute('aria-pressed', String(delta));
      $('totalMode').setAttribute('aria-pressed', String(!delta));
      drawTimeline();
    };
  }
  $('adaptive').onclick = () => {
    adaptive = !adaptive;
    $('adaptive').setAttribute('aria-pressed', String(adaptive));
    drawTimeline();
  };
  $('overviewToggle').onclick = () => {
    showOverview = !showOverview;
    $('overviewToggle').setAttribute('aria-pressed', String(showOverview));
    drawTimeline();
  };
  $('windowSize').onchange = () => {
    if (selectedStep) locateStep(selectedStep);
    else start = groups.length - windowSize();
    drawTimeline();
  };
  $('pan').oninput = () => { start = Number($('pan').value); drawTimeline(); };
  $('panPrev').onclick = () => { start -= windowSize(); drawTimeline(); };
  $('panNext').onclick = () => { start += windowSize(); drawTimeline(); };
  $('timeline').onclick = event => {
    const target = event.target.closest('[data-step]');
    if (target?.dataset.compactionLine) openCompaction(report.events.find(e => e.line === Number(target.dataset.compactionLine) && e.kind === 'compaction'));
    else if (target) {
      rememberTimeline();
      pickStep(Number(target.dataset.step));
      selectTab($('browserTab'), $('browserTitle'));
    }
  };
  $('timeline').onkeydown = event => {
    if (event.key !== 'Enter' && event.key !== ' ') return;
    const target = event.target.closest('[data-step]');
    if (!target) return;
    event.preventDefault();
    target.dispatchEvent(new MouseEvent('click', {bubbles:true}));
  };
  $('timeline').onpointerover = event => {
    const step = Number(event.target.closest('[data-step]')?.dataset.step) || null;
    if (step === hoveredStep) return;
    hoveredStep = step;
    updateTimelineHud(step);
    renderBrief();
  };
  $('timeline').onpointerleave = () => {
    if (hoveredStep) { hoveredStep = null; updateTimelineHud(null); renderBrief(); }
  };
  $('overview').onclick = event => {
    if (!overviewPlot) return;
    const {left, plotWidth} = overviewPlot;
    const x = event.clientX - $('overview').getBoundingClientRect().left;
    start = Math.floor((x - left) / plotWidth * groups.length) - Math.floor(windowSize() / 2);
    drawTimeline();
  };
  $('live').onclick = () => {
    compactionLine = null;
    selectedStep = null;
    comparisonStep = null;
    changesOnly = false;
    hoveredStep = null;
    itemPage = 0;
    start = groups.length - windowSize();
    drawTimeline();
    renderBrowser();
    renderBrief();
  };
  $('chooseSource').onclick = () => $('sourceFile').click();
  $('sourceFile').onchange = selectFile;
  $('compactGroup').onchange = () => {
    const line = Number($('compactGroup').value);
    const event = report.events.find(e => e.kind === 'compaction' && e.line === line);
    if (event) openCompaction(event);
  };
  $('compactKinds').onclick = event => {
    const button = event.target.closest('[data-kind]');
    if (!button) return;
    compactionKind = button.dataset.kind;
    itemPage = 0;
    renderBrowser();
  };
  $('changedItems').onclick = () => {
    if (changesOnly) return;
    const request = report.requests[selectedStep - 1];
    const prior = previousFor(request);
    if (prior) openComparison(prior, request);
  };
  $('snapshotItems').onclick = () => {
    if (!changesOnly) return;
    changesOnly = false;
    itemPage = 0;
    renderBrowser();
  };
  for (const entry of report.categories) $('changeCategory').add(new Option(entry.name, entry.key));
  $('changeCategory').onchange = () => { itemPage = 0; renderBrowser(); };
  $('itemSearch').oninput = () => { itemPage = 0; renderBrowser(); };
  $('itemSort').onchange = () => { itemPage = 0; renderBrowser(); };
  $('itemsPrev').onclick = () => { itemPage--; renderBrowser(); };
  $('itemsNext').onclick = () => { itemPage++; renderBrowser(); };
  $('turnSearch').oninput = renderTurns;
  $('eventFilter').onchange = renderEvents;
  $('theme').onclick = () => {
    const root = document.documentElement;
    root.dataset.theme = root.dataset.theme === 'light' ? 'dark' : 'light';
  };
  reportTabs.forEach((tab, index) => {
    tab.onclick = () => selectTab(tab);
    tab.onkeydown = event => {
      const last = reportTabs.length - 1;
      let next;
      switch (event.key) {
        case 'ArrowLeft': next = reportTabs[index === 0 ? last : index - 1]; break;
        case 'ArrowRight': next = reportTabs[index === last ? 0 : index + 1]; break;
        case 'Home': next = reportTabs[0]; break;
        case 'End': next = reportTabs[last]; break;
        default: return;
      }
      event.preventDefault();
      selectTab(next, next);
    };
  });
  for (const [key, type] of Object.entries(EVENT)) {
    if (!type.symbol) continue;
    const item = element('span', 'event-key');
    item.append(dot(type.color), document.createTextNode(type.name));
    item.dataset.event = key;
    $('eventLegend').append(item);
  }

  function applyPatch({arrays, ...fields}) {
    const next = {...report, ...fields};
    for (const [key, suffix] of Object.entries(arrays)) {
      if (suffix.values.length || suffix.changes?.length || suffix.from !== report[key].length) {
        next[key] = report[key].slice(0, suffix.from).concat(suffix.values);
        for (const [index, row] of suffix.changes || []) next[key][index] = row;
      }
    }
    update(next);
  }

  function navigationState() {
    const tab = reportTabs.find(t => t.getAttribute('aria-selected') === 'true');
    return {tab, step:report.requests[selectedStep - 1], base:report.requests[comparisonStep - 1], category,
      changesOnly, comparingCache, compactionLine, start, itemPage, timelineOrigin, residencyOrigin,
      range:explorer.bounds(), rangeOpen:$('rangeAnalysis').open, wallOpen:$('phaseTrace').open,
      wallScope:$('traceScope').value, wallTurn:$('traceTurn').value, wallLane:$('traceLane').value, activity:tab === $('activityTab') ? window.ContextActivity.navigationState() : null,
      focus:document.activeElement, top:window.scrollY};
  }
  function restoreNavigation(state) {
    if (!state?.tab) return;
    selectTab(state.tab);
    if (state.activity) window.ContextActivity.restoreNavigation(state.activity);
    selectedStep = updatedStep(state.step); comparisonStep = updatedStep(state.base);
    ({category, changesOnly, comparingCache, compactionLine, start, itemPage, timelineOrigin, residencyOrigin} = state);
    $('returnTimeline').hidden = !timelineOrigin; $('returnResidency').hidden = !residencyOrigin;
    const saved = state.range;
    if (saved && explorer.bounds() !== saved) {
      const a = updatedStep(saved.first), b = updatedStep(saved.last);
      if (a && b) explorer.choose(a,b);
    } else if (!saved && explorer.bounds()) $('rangeClear').click();
    $('rangeAnalysis').open = state.rangeOpen; $('phaseTrace').open = state.wallOpen;
    $('traceScope').value = state.wallScope; $('traceTurn').value = state.wallTurn; $('traceLane').value = state.wallLane;
    diagnostics.wall();
    if (report.view !== 'activity') { renderBrowser(); renderBrief(); drawTimeline(); }
    (state.focus?.isConnected ? state.focus : state.tab).focus({preventScroll:true});
    window.scrollTo(0, state.top);
  }
  function bindSplitter(handleId, containerId, cssVar, storageKey, defaultPx, minPx, maxRatio) {
    const handle = $(handleId), box = $(containerId);
    if (!handle || !box) return;
    const applyWidth = px => { box.style.setProperty(cssVar, Math.round(px) + 'px'); };
    try {
      const saved = Number(localStorage.getItem(storageKey));
      if (Number.isFinite(saved) && saved >= minPx) applyWidth(saved);
    } catch {}
    handle.ondblclick = () => {
      box.style.removeProperty(cssVar);
      try { localStorage.removeItem(storageKey); } catch {}
    };
    handle.onpointerdown = e => {
      e.preventDefault();
      handle.setPointerCapture?.(e.pointerId);
      const rect = box.getBoundingClientRect();
      const move = ev => {
        const px = Math.max(minPx, Math.min(rect.width * maxRatio, ev.clientX - rect.left));
        applyWidth(px);
      };
      const up = ev => {
        handle.removeEventListener('pointermove', move);
        handle.removeEventListener('pointerup', up);
        const px = Math.max(minPx, Math.min(rect.width * maxRatio, ev.clientX - rect.left));
        try { localStorage.setItem(storageKey, String(Math.round(px))); } catch {}
      };
      handle.addEventListener('pointermove', move);
      handle.addEventListener('pointerup', up);
    };
  }

  let selectedInspectFile = null;
  function renderDiffPre(text) {
    const pre = element('pre', 'replay-detail diff-view');
    for (const rawLine of String(text).split(/\r?\n/)) {
      const cls = rawLine.startsWith('@@') ? 'diff-line diff-hunk' :
        (rawLine.startsWith('+') && !rawLine.startsWith('+++')) ? 'diff-line diff-add' :
        (rawLine.startsWith('-') && !rawLine.startsWith('---')) ? 'diff-line diff-del' : 'diff-line';
      pre.append(element('span', cls, rawLine));
    }
    return pre;
  }

  function renderColdStart() {
    const card = $('coldStartCard'), cs = report.cold_start;
    if (!card || !cs || (!cs.first_step && !(cs.mcp_servers && cs.mcp_servers.length))) {
      if (card) card.hidden = true;
      return;
    }
    card.hidden = false;
    $('coldStartBadge').textContent = cs.prefix_share_of_r1_pct != null
      ? 'R' + cs.first_step + ' 前缀 ≈' + cs.prefix_share_of_r1_pct + '%'
      : cs.mcp_servers.length + ' 个来源';
    $('coldStartUnused').textContent = cs.unused_mcp_count
      ? cs.unused_mcp_count + ' 个 MCP 未调用（≈' + number(cs.unused_schema_tokens_estimate) + ' tok schema）'
      : (cs.prefix_share_of_window_pct != null ? '占首请求窗口 ≈' + cs.prefix_share_of_window_pct + '%' : '');
    const pref = $('coldStartPrefix');
    pref.replaceChildren();
    const labels = {system: 'System Prompt', tools: 'Tool Schemas', inject: 'Injected Context', skill: 'Skill Injections'};
    for (const [k, label] of Object.entries(labels)) {
      const val = cs.prefix_categories?.[k];
      if (!val) continue;
      pref.append(element('span', 'activity-detail', label + ' ≈' + number(val)));
    }
    const rows = $('coldStartRows');
    rows.replaceChildren();
    for (const srv of cs.mcp_servers || []) {
      const tr = element('tr');
      const state = srv.unused ? '未调用 · 可精简' : srv.is_mcp ? 'MCP 已使用' : '内置工具';
      const badge = element('span', srv.unused ? 'health-sev' : 'meta', state);
      if (srv.unused) badge.dataset.severity = 'medium';
      const tdState = element('td'); tdState.append(badge);
      tr.append(
        element('td', 'path', srv.server),
        element('td', 'num', srv.schema_tools ? number(srv.schema_tools) : '—'),
        element('td', 'num', srv.schema_tokens_estimate ? '≈' + number(srv.schema_tokens_estimate) : '—'),
        element('td', 'num', number(srv.calls)),
        element('td', 'num', number(srv.failures)),
        tdState,
      );
      rows.append(tr);
    }
    if (!rows.childElementCount) emptyRow(rows, 6, '当前会话暂无工具或 MCP schema 记录');
  }

  function renderReasoning() {
    const card = $('reasoningCard'), rs = report.reasoning;
    if (!card || !rs || (!rs.measured && !(rs.turns && rs.turns.length))) {
      if (card) card.hidden = true;
      return;
    }
    card.hidden = false;
    $('reasoningBadge').textContent = rs.measured ? '推理占比 ' + (rs.reasoning_ratio * 100).toFixed(1) + '%' : '暂无推理计量';
    const metaParts = [];
    if (rs.efforts?.length) metaParts.push('Effort: ' + rs.efforts.join(' / '));
    if (rs.heavy_turns_count) metaParts.push(rs.heavy_turns_count + ' 轮重度思考（≥70%）');
    $('reasoningMeta').textContent = metaParts.join(' · ');
    const rows = $('reasoningRows');
    rows.replaceChildren();
    for (const t of (rs.turns || []).slice(0, 30)) {
      const tr = element('tr');
      const ratioTxt = t.reasoning_ratio != null ? (t.reasoning_ratio * 100).toFixed(1) + '%' : '—';
      const ratioCell = element('td', 'num', ratioTxt);
      if (t.heavy_reasoning) {
        const tag = element('span', 'health-sev', '高占比');
        tag.dataset.severity = 'medium';
        ratioCell.append(' ', tag);
      }
      tr.append(
        element('td', 'path', '第 ' + t.index + ' 轮'),
        element('td', 'path', [t.model || '—', t.effort].filter(Boolean).join(' · ')),
        element('td', 'num', number(t.output_tokens)),
        element('td', 'num', number(t.reasoning_tokens)),
        ratioCell,
        element('td', 'num', t.reasoning_ms != null ? measuredTime(t.reasoning_ms) : '—'),
      );
      rows.append(tr);
    }
    if (!rows.childElementCount) emptyRow(rows, 6, '当前会话暂无按轮推理计量');
  }

  function renderFileInspector() {
    const card = $('fileInspectorCard'), files = report.file_activity || [];
    card.hidden = !files.length;
    if (!files.length) return;
    const repeated = files.filter(f => f.reads >= 3).length;
    setText('fileInspectorCount', number(files.length) + ' 个文件' + (repeated ? ' · ' + repeated + ' 个重复读 ≥3×' : ''));
    const q = ($('fileInspectorSearch')?.value || '').trim().toLowerCase();
    const visible = files.filter(f => !q || f.name.toLowerCase().includes(q) || f.path.toLowerCase().includes(q));
    if (!visible.some(f => f.path === selectedInspectFile)) selectedInspectFile = visible[0]?.path || null;
    const list = $('fileInspectorList');
    list.replaceChildren();
    for (const f of visible) {
      const li = element('li');
      const btn = element('button', 'file-pick' + (f.path === selectedInspectFile ? ' is-selected' : ''));
      btn.type = 'button';
      const top = element('div', 'file-pick-top');
      top.append(element('strong', '', f.name));
      if (f.reads >= 3) top.append(element('span', 'health-sev', '重复读 ' + f.reads + '×'));
      const badges = [];
      if (f.reads) badges.push('读 ' + f.reads);
      if (f.edits) badges.push('改 ' + f.edits);
      if (f.writes) badges.push('增 ' + f.writes);
      if (f.deletes) badges.push('删 ' + f.deletes);
      btn.append(top, element('small', 'meta', badges.join(' · ') || '引用 ' + f.total));
      btn.title = f.path;
      btn.onclick = () => { selectedInspectFile = f.path; renderFileInspector(); };
      li.append(btn);
      list.append(li);
    }
    const detail = $('fileInspectorDetail');
    detail.replaceChildren();
    const cur = visible.find(f => f.path === selectedInspectFile);
    if (!cur) { detail.append(element('p', 'meta', '无匹配文件。')); return; }
    detail.append(element('strong', '', cur.name), element('p', 'meta path', cur.path));
    for (const ev of [...cur.events].reverse()) {
      const box = element('div', 'file-ev');
      const head = element('div', 'file-ev-head');
      const jump = element('button', 'diagnostic-link', 'L' + ev.line);
      jump.type = 'button';
      jump.onclick = () => window.ContextActivity.openLine({line: ev.line, anchor: ev.anchor});
      head.append(jump, element('span', 'activity-detail', ev.actions.join(' / ')));
      if (ev.timestamp) head.append(element('small', 'meta', shortTime(ev.timestamp, true)));
      box.append(head);
      if (ev.patch) box.append(renderDiffPre(ev.patch));
      detail.append(box);
    }
  }
  $('fileInspectorSearch')?.addEventListener('input', renderFileInspector);
  bindSplitter('browserSplitter', 'browserSplit', '--browser-split', 'cclite_split_browser', 220, 140, 0.55);
  bindSplitter('fileSplitter', 'fileInspectorSplit', '--file-split', 'cclite_split_file', 250, 160, 0.6);

  window.ContextReport = {navigationState, restoreNavigation, renderFleet,
    jumpRange(a,b) { explorer.choose(a,b); diagnostics.openWall(null); },
    jumpRequest(r) { pickStep(r.step, true); selectTab($('browserTab'), $('browserTitle')); },
    prepareCapacity:() => explorer.capacity(), line:line => diagnostics.showLine(line), update, applyPatch, selectTab, clearSlowOrigin, openInsightTarget, get: () => report,
    setExpand(handler) { expandInPanel = handler; }, setReplay(handler) { loadReplay = handler; }};
  const explorer = createRequestExplorer({getReport:() => report, element, svg, number, percent, measuredTime,
    cacheReading, updatedStep, snapshotLine, openResidency,
    rangeChanged:() => { diagnostics.wall(); diagnostics.trim(); }, capacityChanged:() => diagnostics.trim(),
    openRequest(request) {
      rememberTimeline();
      pickStep(request.step, true);
      selectTab($('browserTab'), $('browserTitle'));
    },
    compareCache:(a, b) => openComparison(a, b, '', true),
    openActivity:row => window.ContextActivity.openLine(row)});
  const diagnostics = createTimelineDiagnostics({getReport:() => report, bounds:explorer.bounds,
    number, cacheReading, snapshotLine, element, prepareCapacity:explorer.capacity, selectTimeline:() => selectTab($('timelineTab')),
    openRequest:r => { rememberTimeline(); pickStep(r.step, true); selectTab($('browserTab'), $('browserTitle')); },
    compareCache:(a,b) => openComparison(a,b,'',true)});
  update(report);
  if (typeof ResizeObserver === 'function') new ResizeObserver(drawTimeline).observe($('timeline'));
  else window.addEventListener('resize', drawTimeline);
  if (!document.documentElement.dataset.entrypoint) {
    // Older offline reports linked directly to cards such as #stats and #eventsCard.
    const openFragment = () => {
      const panel = $(location.hash.slice(1))?.closest('[role="tabpanel"]');
      if (panel) selectTab($(panel.getAttribute('aria-labelledby')));
    };
    if (location.hash) openFragment();
    window.addEventListener('hashchange', openFragment);
  }
})();
