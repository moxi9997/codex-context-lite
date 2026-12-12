/* Measured wall time, cache incidents and counterfactual output size share request coordinates. */
function createTimelineDiagnostics({getReport, bounds, number, cacheReading, snapshotLine, element,
  openRequest, compareCache, selectTimeline, prepareCapacity}) {
  const $ = id => document.getElementById(id);
  const lanes = {reasoning:'推理', reply:'正文回复', tool:'工具', compaction:'压缩'};
  const duration = ms => number(ms) + ' ms';
  let tracePage = 0, incidentPage = 0, trimPage = 0, cachedReport, ordinary, cuts, incidents;
  let sourceData, measuredRows, readingPositions, lineOrigin, wallState;

  function button(text, click) {
    const node = element('button', 'diagnostic-link', text);
    node.type = 'button';
    node.onclick = click;
    return node;
  }

  function paginate(prefix, rows, at) {
    const pages = Math.ceil(rows.length / 8);
    const index = Math.max(0, Math.min(pages - 1, at));
    $(prefix + 'Page').textContent = pages ? (index + 1) + ' / ' + pages : '0 项';
    $(prefix + 'Prev').disabled = index === 0;
    $(prefix + 'Next').disabled = index + 1 >= pages;
    return {index, rows:rows.slice(index * 8, index * 8 + 8)};
  }

  function showLine(line, span) {
    const report = getReport(), row = report.log_rows?.[line - 1];
    if (!row) return false;
    const dialog = $('lineDialog'), host = $('lineFields');
    lineOrigin = {node:document.activeElement, top:window.scrollY};
    host.replaceChildren();
    $('lineTitle').textContent = '日志原位 · L' + line;
    function field(label, value) {
      const cell = element('div');
      cell.append(element('dt', '', label), element('dd', '', value));
      host.append(cell);
    }
    const clock = ms => Number.isFinite(ms) ? new Date(ms).toLocaleString('zh-CN', {hour12:false}) + ' (' + ms + ' ms)' : '未记录';
    field('记录类型', report.log_types[row[0]]);
    field('写入时间', clock(row[1]));
    span ??= report.phase_intervals?.find(s => s.line === line) || report.tool_intervals?.find(s => s.line === line);
    if (span) {
      field('起点', clock(span.start_ms)); field('终点', clock(span.end_ms));
      field('时间来源', span.source === 'call_output' ? '调用至输出的记录时间' : '结构化事件');
    }
    for (const r of report.requests) {
      if (r.line === line || r.token_count_line === line || snapshotLine(r) === line) {
        field('请求 R' + r.step, '输入 ' + number(r.input_tokens) + ' / 窗口 ' + number(r.window));
      }
    }
    if (!dialog.open) dialog.showModal();
    $('lineClose').focus();
    return true;
  }
  $('lineClose').onclick = () => $('lineDialog').close();
  $('lineDialog').addEventListener('close', () => {
    if (!lineOrigin) return;
    const {node, top} = lineOrigin;
    lineOrigin = null;
    const source = node?.dataset.traceLine;
    const target = node?.isConnected ? node : source ? $(node.classList.contains('trace-mark') ? 'traceTracks' : 'traceEntries')
      .querySelector('[data-trace-line="' + source + '"]') : null;
    target?.focus({preventScroll:true}); window.scrollTo(0, top);
  });

  function wall() {
    const range = bounds();
    $('rangeTrace').hidden = !range;
    if (!$('phaseTrace').open) return;
    const report = getReport(), select = $('traceTurn');
    if (select.length !== report.turns.length || report.turns.some((t, i) => select.options[i]?.value !== t.turn_id)) {
      const old = select.value;
      select.replaceChildren(...report.turns.map((t, i) => new Option('第 ' + (i + 1) + ' 轮', t.turn_id)));
      select.value = report.turns.some(t => t.turn_id === old) ? old : report.turns.at(-1)?.turn_id || '';
    }
    const perTurn = $('traceScope').value === 'turn', turn = perTurn && report.turns.find(t => t.turn_id === select.value);
    $('traceTurnLabel').hidden = !perTurn;
    const first = range?.first, last = range?.last;
    const a = Date.parse(perTurn ? turn?.start : first?.metered_at || first?.timestamp);
    const b = Date.parse(perTurn ? turn?.end || turn?.last_seen : last?.metered_at || last?.timestamp);
    const view = [report, perTurn, select.value, first?.step, last?.step, $('traceLane').value, tracePage];
    if (wallState && view.every((v,i) => v === wallState[i])) return;
    wallState = view;
    const tracks = $('traceTracks'), entries = $('traceEntries');
    tracks.replaceChildren(); entries.replaceChildren();
    if (!Number.isFinite(a) || !Number.isFinite(b) || b < a) {
      $('traceCoverage').textContent = !perTurn && !range ? '先在时间线上拖选，或在选区分析中输入首末请求号。' : '起止时间缺失或倒序。';
      paginate('trace', [], 0); return;
    }
    const spans = [], unknown = [];
    function include(s, lane) {
      if (perTurn && s.turn_id !== turn.turn_id) return;
      if (!Number.isFinite(s.start_ms) || !Number.isFinite(s.end_ms)) {
        if (perTurn || first.line <= s.line && s.line <= last.line) unknown.push({...s, lane});
        return;
      }
      const start = Math.max(a, s.start_ms), end = Math.min(b, s.end_ms);
      if (end > start || s.start_ms === s.end_ms && a <= s.start_ms && s.start_ms <= b) {
        spans.push({...s, lane, start, end});
      }
    }
    for (const s of report.phase_intervals || []) include(s, s.lane);
    for (const s of report.tool_intervals || []) include(s, 'tool');
    for (const [line, turn_id] of report.untimed_tools || []) include({line, turn_id}, 'tool');
    spans.sort((x,y) => x.start - y.start || x.end - y.end || x.line - y.line);
    const union = group => coveredMilliseconds(group.map(s => [s.start, s.end]));
    const covered = union(spans), elapsed = b - a;
    const scope = perTurn ? select.selectedOptions[0].text + (turn.end ? '' : ' · 截至最近记录') : 'R' + first.step + '–R' + last.step;
    $('traceCoverage').textContent = scope + ' · 跨度 ' + duration(elapsed) + ' · 四轨并集 ' + duration(covered) +
      ' · 未观测 ' + duration(elapsed - covered) + ' · 缺少起止 ' + unknown.length + ' 条';
    for (const [key, label] of Object.entries(lanes)) {
      const group = spans.filter(s => s.lane === key);
      const row = element('div', 'trace-track'), rail = element('div', 'trace-rail');
      row.dataset.lane = key;
      row.append(element('span', '', label), rail, element('small', 'meta', duration(union(group)) + ' · ' + group.length + ' 条'));
      for (const span of group) {
        const mark = button(label + ' L' + span.line, () => showLine(span.line, span));
        mark.className = 'trace-mark'; mark.dataset.traceLine = span.line;
        mark.title = label + ' · L' + span.line + ' · ' + duration(span.end - span.start);
        mark.style.left = (elapsed ? (span.start - a) * 100 / elapsed : 0) + '%';
        mark.style.width = (elapsed ? (span.end - span.start) * 100 / elapsed : 0) + '%';
        // The paged list provides keyboard access, including zero-length or overlapping marks.
        mark.tabIndex = -1; rail.append(mark);
      }
      tracks.append(row);
    }
    const lane = $('traceLane').value;
    const page = paginate('trace', [...spans, ...unknown].filter(s => !lane || s.lane === lane), tracePage);
    tracePage = page.index;
    for (const s of page.rows) {
      const link = button(lanes[s.lane] + ' · L' + s.line + ' · ' +
        (s.start == null ? '起止未记录' : duration(s.end - s.start)) + (s.source === 'call_output' ? ' · 调用至返回' : ''), () => showLine(s.line, s));
      link.dataset.traceLine = s.line; entries.append(link);
    }
  }

  function openWall(turnId) {
    selectTimeline(); $('phaseTrace').open = true;
    $('traceScope').value = turnId ? 'turn' : 'range';
    wall();
    if (turnId) $('traceTurn').value = turnId;
    tracePage = 0; wall(); $('phaseTrace').querySelector('summary').focus();
  }

  function ordered() {
    const report = getReport();
    if (report === cachedReport) return;
    cachedReport = report;
    ordinary = report.requests.filter(r => !r.compaction).sort((a,b) => snapshotLine(a) - snapshotLine(b) || a.step - b.step);
    cuts = report.events.filter(e => e.kind === 'compaction' || e.kind === 'model');
    incidents = null;
  }
  function boundary(a, b) {
    if (!a.model || !b.model || !a.window || !b.window) return '模型或窗口未记录';
    if (a.model !== b.model) return '模型切换';
    if (a.window !== b.window) return '窗口变化';
    const marker = cuts.find(e => snapshotLine(a) < e.line && e.line <= snapshotLine(b) &&
      (e.kind === 'compaction' || !e.turn_id || [a.turn_id,b.turn_id].includes(e.turn_id)));
    return marker ? (marker.kind === 'compaction' ? '压缩' : '模型切换') + ' L' + marker.line : '';
  }

  function incidentTag(prev, next) {
    const cut = boundary(prev, next);
    if (cut) {
      const code = cut.includes('压缩') ? 'compaction' : cut.includes('模型') ? 'model' : cut.includes('窗口') ? 'window' : 'boundary';
      return {code, label: cut};
    }
    const tA = Date.parse(prev.metered_at || prev.timestamp);
    const tB = Date.parse(next.metered_at || next.timestamp);
    if (Number.isFinite(tA) && Number.isFinite(tB) && tB - tA >= 300_000) {
      return {code: 'ttl', label: '间隔 ' + Math.round((tB - tA) / 60_000) + 'm · 疑似过期'};
    }
    const delta = (Number.isFinite(next.input_tokens) && Number.isFinite(prev.input_tokens)) ? next.input_tokens - prev.input_tokens : 0;
    if (delta >= 15_000) {
      return {code: 'injection', label: '单步增量 +' + number(delta)};
    }
    return {code: 'prefix', label: '前缀或顺序变化'};
  }

  function cacheList() {
    if (!$('cacheIncidents').open) return;
    ordered();
    if (!incidents) {
      const pairs = [];
      for (let i = 1; i < ordinary.length; i++) {
        const prev = ordinary[i-1], next = ordinary[i], a = cacheReading(prev), b = cacheReading(next);
        if (a?.hit == null || b?.hit == null) continue;
        pairs.push({prev, next, fresh:b.fresh - a.fresh, hit:a.hit - b.hit, tag:incidentTag(prev, next)});
      }
      incidents = {};
      for (const key of ['fresh', 'hit']) incidents[key] = pairs.filter(row => row[key] > 0)
        .sort((a,b) => b[key] - a[key] || a.next.step - b.next.step);
      incidents.paired = pairs.length;
    }
    const mode = $('incidentSort').value, page = paginate('incident', incidents[mode], incidentPage);
    incidentPage = page.index; $('incidentRows').replaceChildren();
    for (const row of page.rows) {
      const sign = n => (n > 0 ? '+' : '') + number(n);
      const label = 'R' + row.prev.step + ' → R' + row.next.step + ' · 未缓存 ' + sign(row.fresh) +
        ' · 命中率 ' + sign(Number((-row.hit * 100).toFixed(2))) + ' 个百分点';
      const btn = button(label, () => compareCache(row.prev, row.next));
      if (row.tag) {
        const badge = element('span', 'incident-tag', row.tag.label);
        badge.dataset.cause = row.tag.code;
        btn.append(badge);
      }
      $('incidentRows').append(btn);
    }
    $('incidentCoverage').textContent = incidents[mode].length + ' 对符合排序条件 · ' + incidents.paired +
      ' / ' + Math.max(ordinary.length - 1, 0) + ' 对相邻普通请求可核对';
  }

  function compare(a, b) {
    ordered();
    const report = getReport(), lineA = snapshotLine(a), lineB = snapshotLine(b);
    const active = (item, line) => item.line <= line && (item.end_line == null || line < item.end_line);
    const headers = {system:0, tools:1};
    const sequence = line => report.items.filter(item => active(item, line)).sort((x,y) =>
      (headers[x.category] ?? 2) - (headers[y.category] ?? 2) || x.index - y.index);
    const missing = line => {
      const cut = cuts.filter(e => e.kind === 'compaction' && e.line <= line).at(-1);
      return cut ? !cut.history_available : report.source_snapshot.incomplete_history ||
        report.meta?.history_base && !(report.source_snapshot.parts > 1);
    };
    let detail = '可见的重建序列相同';
    if (report.view === 'history' || !report.items.length || missing(lineA) || missing(lineB)) detail = '历史不完整，首个变化未知';
    else {
      const before = sequence(lineA), after = sequence(lineB), id = x => x?.content_ref ?? x?.index;
      let i = 0;
      while (i < before.length && i < after.length && id(before[i]) === id(after[i])) i++;
      const x = before[i], y = after[i], itemLabel = it => it ? it.label + ' L' + it.line : '末尾';
      if (x || y) {
        const changed = !x ? '新增' : !y ? '移除' : before.slice(i+1).some(it => id(it) === id(y)) ?
          (after.slice(i+1).some(it => id(it) === id(x)) ? '顺序变化' : '移除') :
          after.slice(i+1).some(it => id(it) === id(x)) ? '新增' : '替换';
        detail = '第 ' + (i + 1) + ' 项' + changed + ' · ' + itemLabel(x) + ' → ' + itemLabel(y);
      }
    }
    const tag = incidentTag(a, b);
    $('incidentDifference').textContent = '首个可见差异（重建顺序） · ' + detail + (tag ? ' · 可核对线索：' + tag.label : '');
    const at = ordinary.indexOf(b), base = cacheReading(a)?.hit, now = cacheReading(b)?.hit;
    let message = '仅对相邻、有命中率的普通请求核对恢复情况';
    if (at > 0 && ordinary[at-1] === a && base != null && now != null) {
      const cut = boundary(a,b);
      if (cut) message = '基准跨越' + cut + '，无法比较恢复';
      else if (now >= base) message = '当次已达到之前的命中率';
      else {
        message = '截至记录末尾仍未恢复';
        for (let n = at + 1; n < ordinary.length; n++) {
          const next = ordinary[n], reason = boundary(ordinary[n-1], next), hit = cacheReading(next)?.hit;
          if (reason || hit == null) { message = '至 R' + next.step + ' 停止核对 · ' + (reason || '命中计量缺失'); break; }
          if (hit >= base) { message = (n - at) + ' 个可比请求后恢复 · R' + next.step; break; }
        }
      }
    }
    $('incidentRecovery').textContent = '恢复至基准命中率 · ' + message;
  }

  function trim() {
    if (!$('trimOutput').open) return;
    const report = getReport(), data = report.tool_residency, picker = $('trimSource');
    const sources = data?.sources || [];
    if (sourceData !== data) {
      const selected = picker.value;
      const previous = sourceData?.sources || [];
      const samePrefix = previous.length <= sources.length && previous.every((row,i) =>
        [0,1,2,3,5].every(k => row[k] === sources[i][k]));
      if (!samePrefix) picker.replaceChildren();
      for (const [id,line,tool,size,,slot] of sources.slice(samePrefix ? previous.length : 0)) {
        const entry = slot == null ? '' : ' / 项 ' + (slot + 1);
        picker.add(new Option('L' + line + entry + ' · ' + tool + ' · ≈' + number(size), id));
      }
      picker.value = sources.some(s => String(s[0]) === selected) ? selected : String(data?.top[0]?.source_index ?? sources[0]?.[0] ?? '');
      sourceData = data;
    }
    if (measuredRows !== report.requests) {
      measuredRows = report.requests;
      readingPositions = measuredRows.filter(r => !r.compaction && r.input_tokens > 0)
        .sort((a,b) => snapshotLine(a) - snapshotLine(b) || a.step - b.step);
    }
    const source = sources.find(s => String(s[0]) === picker.value), keep = $('trimKeep').valueAsNumber;
    const window = $('capacityPreset').value === 'custom' ? $('capacityInput').valueAsNumber : Number($('capacityPreset').value);
    const list = $('trimLinks'); list.replaceChildren();
    const status = $('trimStatus');
    if (!source || !Number.isSafeInteger(window) || window <= 0 || !Number.isSafeInteger(keep) || keep < 0 || keep > source[3]) {
      status.textContent = !source ? '未找到有可验证驻留范围的输出。' : !Number.isSafeInteger(window) || window <= 0 ?
        '请设置有效的目标窗口。' : '摘要大小须为 0 至 ' + number(source[3]) + ' 的整数。';
      paginate('trim', [], 0); return;
    }
    const range = $('capacityScope').value === 'range' && bounds(), saved = source[3] - keep;
    let coverage = 0, reduction = 0;
    const back = [];
    for (const [start, end] of source[4]) {
      for (let i = start; i < end; i++) {
        const r = readingPositions[i];
        if (!r || range && (r.step < range.first.step || r.step > range.last.step)) continue;
        const after = Math.max(0, r.input_tokens - saved);
        reduction += r.input_tokens - after; coverage++;
        if (r.input_tokens > window && after <= window) back.push([r,after]);
      }
    }
    status.textContent = '目标 ' + number(window) + ' · ' + (range ? '当前选区' : '全会话') + ' · 覆盖 ' + coverage +
      ' 个可验证请求 · 累计减少 ≈' + number(reduction) + ' Token·请求 · ≈' + back.length + ' 个请求回到窗口内' +
      (data.missing_histories ? ' · 缺失替换历史的区间已排除' : '');
    const page = paginate('trim', back, trimPage);
    trimPage = page.index;
    for (const [r, after] of page.rows) list.append(button('R' + r.step + ' · L' + snapshotLine(r) + ' · 实测 ' + number(r.input_tokens) + ' → ≈' + number(after), () => openRequest(r)));
  }
  function canTrim(source) {
    return getReport().tool_residency?.sources?.some(row => row[0] === source);
  }
  function openTrim(source) {
    selectTimeline(); $('capacity').open = true; prepareCapacity();
    $('trimOutput').open = true; trim();
    if (source != null) $('trimSource').value = String(source);
    trimPage = 0; trim(); $('trimOutput').querySelector('summary').focus();
  }
  function refresh(reset) {
    if (reset) {
      if ($('lineDialog').open) { lineOrigin = null; $('lineDialog').close(); }
      tracePage = incidentPage = trimPage = 0; $('trimKeep').value = '0'; $('traceLane').value = '';
      $('trimSource').replaceChildren(); sourceData = null;
    }
    wall(); cacheList(); trim();
  }
  $('rangeTrace').onclick = () => openWall(null);
  $('slowTrace').onclick = () => { if ($('slowTurn').value) openWall($('slowTurn').value); };
  $('phaseTrace').ontoggle = wall;
  for (const id of ['traceScope','traceTurn','traceLane']) $(id).onchange = () => { tracePage = 0; wall(); };
  $('cacheIncidents').ontoggle = cacheList;
  $('incidentSort').onchange = () => { incidentPage = 0; cacheList(); };
  $('trimOutput').ontoggle = () => {
    if ($('trimOutput').open && !$('capacityPreset').length) { $('capacity').open = true; prepareCapacity(); }
    trim();
  };
  $('trimSource').onchange = $('trimKeep').oninput = () => { trimPage = 0; trim(); };
  $('trimTarget').onclick = () => { $('capacity').open = true; $('capacityPreset').focus(); };
  $('tracePrev').onclick = () => { tracePage--; wall(); };
  $('traceNext').onclick = () => { tracePage++; wall(); };
  $('incidentPrev').onclick = () => { incidentPage--; cacheList(); };
  $('incidentNext').onclick = () => { incidentPage++; cacheList(); };
  $('trimPrev').onclick = () => { trimPage--; trim(); };
  $('trimNext').onclick = () => { trimPage++; trim(); };
  return {wall, openWall, cacheList, compare, trim, openTrim, canTrim, showLine, refresh};
}
