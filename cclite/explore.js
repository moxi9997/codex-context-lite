/* Interactive diagnostics shared by the chat panel and the standalone report. */
function coveredMilliseconds(sortedIntervals) {
  let total = 0, until = -Infinity;
  for (const [start, end] of sortedIntervals) {
    total += Math.max(0, end - Math.max(start, until));
    until = Math.max(until, end);
  }
  return total;
}

function createRequestExplorer({getReport, element, svg, number, percent, measuredTime, cacheReading,
  updatedStep, snapshotLine, openRequest, compareCache, openActivity, openResidency, rangeChanged, capacityChanged}) {
  const $ = id => document.getElementById(id);
  const pageSize = 8;
  let selected = null, plot = null, drag = null, skipClick = false;
  let rangePage = 0, capacityPage = 0;

  function link(label, action) {
    const button = element('button', 'diagnostic-link', label);
    button.type = 'button';
    button.onclick = action;
    return button;
  }

  function page(prefix, records, index) {
    const pages = Math.ceil(records.length / pageSize);
    const current = Math.max(0, Math.min(index, pages - 1));
    $(prefix + 'Prev').disabled = current === 0;
    $(prefix + 'Next').disabled = current + 1 >= pages;
    $(prefix + 'Page').textContent = pages ? (current + 1) + ' / ' + pages : '0 项';
    return {index:current, rows:records.slice(current * pageSize, (current + 1) * pageSize)};
  }

  function findings() {
    const report = getReport(), host = $('sessionFindings');
    const focused = host.contains(document.activeElement) ? document.activeElement.id : null;
    host.replaceChildren();
    function add(id, title, value, location, action) {
      const row = element('li'), button = link(location, action);
      button.id = id;
      row.append(element('strong', '', title), element('span', 'meta', value), button);
      host.append(row);
    }
    let previous = null, drop = null;
    for (const r of report.requests.filter(r => !r.compaction).sort((a, b) => snapshotLine(a) - snapshotLine(b))) {
      const hit = cacheReading(r)?.hit;
      if (Number.isFinite(hit) && previous && previous.hit > hit && (!drop || previous.hit - hit > drop.amount)) {
        drop = {from:previous.r, to:r, amount:previous.hit - hit, before:previous.hit, after:hit};
      }
      previous = Number.isFinite(hit) ? {r, hit} : null;
    }
    if (drop) add('findingCache', '相邻请求缓存命中率降幅最大',
      percent(drop.before) + ' → ' + percent(drop.after) + '（下降 ' + (100 * drop.amount).toFixed(1) + ' 个百分点）',
      'R' + drop.from.step + ' → R' + drop.to.step + ' · L' + snapshotLine(drop.to), () => compareCache(drop.from, drop.to));
    const streak = report.failure_streak;
    if (streak) add('findingFailure', '同一命令连续失败', number(streak.count) + ' 次 · L' + streak.first.line + ' 至 L' + streak.last.line,
      '查看 L' + streak.last.line, () => openActivity(streak.last));
    const output = report.tool_residency?.top_repeated || report.tool_residency?.top.find(row => row.requests > 1);
    if (output && output.requests > 1) add('findingResidency', '工具输出驻留',
      number(output.requests) + ' 个请求 · ≈' + number(output.token_requests_estimate) + ' Token·请求（estimate）',
      'L' + output.line + ' · R' + output.first.step, () => openResidency(output.first, 'findingResidency'));
    $('findingEstimate').hidden = !output;
    if (!host.children.length) host.append(element('li', 'meta', '当前记录未发现可定位的缓存降幅、连续失败或跨请求驻留输出。'));
    $(focused)?.focus({preventScroll:true});
  }

  function capacity() {
    if (!$('capacity').open) return;
    const report = getReport(), preset = $('capacityPreset');
    const windows = new Map();
    for (const r of report.requests) {
      if (!Number.isSafeInteger(r.window) || r.window < 1) continue;
      if (!windows.has(r.window)) windows.set(r.window, new Set());
      if (r.model) windows.get(r.window).add(r.model);
    }
    const choices = [...windows].map(([size, models]) => [String(size), number(size) + (models.size ? ' · ' + [...models].join(' / ') : '')]);
    choices.push(['custom', '自定义窗口']);
    if (choices.length !== preset.length || choices.some(([value, label], i) => preset.options[i]?.value !== value || preset.options[i]?.text !== label)) {
      const prior = preset.value;
      preset.replaceChildren(...choices.map(([value, label]) => new Option(label, value)));
      preset.value = choices.some(([value]) => value === prior) ? prior :
        windows.has(report.summary.current_window) ? String(report.summary.current_window) : choices[0][0];
    }
    $('capacityManual').hidden = preset.value !== 'custom';
    const target = preset.value === 'custom' ? $('capacityInput').valueAsNumber : Number(preset.value);
    const valid = Number.isSafeInteger(target) && target > 0;
    $('capacityResult').hidden = !valid;
    capacityChanged();
    if (!valid) { $('capacityCoverage').textContent = '请输入大于零的整数 Token 数。'; return; }
    const records = $('capacityScope').value === 'range' && selected ?
      report.requests.slice(selected.first.step - 1, selected.last.step) : report.requests;
    const ordinary = records.filter(r => !r.compaction);
    const measured = ordinary.filter(r => Number.isFinite(r.input_tokens));
    const overs = measured.filter(r => r.input_tokens > target);
    $('capacityCoverage').textContent = '实测输入覆盖 ' + number(measured.length) + ' / ' + number(ordinary.length) +
      ' 个普通请求 · ' + (measured.length ? number(overs.length) + ' 个超过 ' + number(target) + ' Token' : '缺少输入计量');
    const peaks = $('capacityPeaks');
    peaks.replaceChildren();
    if (overs.length) {
      const largest = overs.reduce((a, b) => a.input_tokens >= b.input_tokens ? a : b);
      peaks.append(link('首次超窗 R' + overs[0].step, () => openRequest(overs[0])),
        link('最大超出 ' + number(largest.input_tokens - target) + ' · R' + largest.step, () => openRequest(largest)));
    }
    const slice = page('capacity', overs, capacityPage);
    capacityPage = slice.index;
    const rows = $('capacityRows');
    rows.replaceChildren();
    for (const r of slice.rows) {
      const tr = element('tr'), location = element('td');
      location.append(link('R' + r.step + ' · L' + snapshotLine(r), () => openRequest(r)));
      tr.append(location, element('td', '', number(r.input_tokens)), element('td', '', '+' + number(r.input_tokens - target)));
      rows.append(tr);
    }
  }

  function rangeMetrics() {
    const report = getReport();
    rangeChanged();
    $('capacityScope').options[1].disabled = !selected;
    $('rangeClear').disabled = !selected;
    $('rangeResults').hidden = !selected;
    if (!selected) {
      $('capacityScope').value = 'all';
      $('rangeCaption').textContent = '横向拖选柱形，或输入首末请求号。';
      return;
    }
    if (!$('rangeAnalysis').open) return;
    const {first, last} = selected;
    const ordinary = report.requests.slice(first.step - 1, last.step).filter(r => !r.compaction);
    const from = Date.parse(first.metered_at || first.timestamp), to = Date.parse(last.metered_at || last.timestamp);
    const hasTime = Number.isFinite(from) && Number.isFinite(to) && to >= from;
    const inLines = line => line >= first.line && line <= last.line;
    const failures = (report.failure_points || []).filter(row => inLines(row.result_line));
    const missingTime = (report.untimed_tool_lines || []).filter(inLines).length;
    const times = [], unplaced = [];
    for (const span of report.tool_intervals || []) {
      if (Number.isFinite(span.start_ms) && Number.isFinite(span.end_ms) && hasTime) {
        const a = Math.max(from, span.start_ms), b = Math.min(to, span.end_ms);
        if (a < b) times.push({span, a, b});
      } else if (inLines(span.line)) unplaced.push(span);
    }
    times.sort((a, b) => a.a - b.a || a.b - b.b);
    const covered = coveredMilliseconds(times.map(({a, b}) => [a, b]));
    $('rangeCaption').textContent = 'R' + first.step + '–R' + last.step + ' · L' + first.line + '–L' + last.line +
      ' · ' + number(ordinary.length) + ' 个普通请求 · 两端计量时间跨度 ' + (hasTime ? measuredTime(to - from) : '未记录或时间倒序');
    const grid = $('rangeMetrics');
    grid.replaceChildren();
    function metric(name, value, note) {
      const cell = element('div');
      cell.append(element('dt', '', name), element('dd', '', value), element('small', '', note));
      grid.append(cell);
    }
    for (const [name, read] of [['输入 Token', r => r.input_tokens], ['未缓存输入', r => cacheReading(r)?.fresh], ['输出 Token', r => r.usage?.output_tokens]]) {
      const values = ordinary.map(read).filter(Number.isFinite);
      metric(name, values.length ? number(values.reduce((a, b) => a + b, 0)) : '—', '覆盖 ' + values.length + ' / ' + ordinary.length + ' 个请求');
    }
    metric('工具占用时长（并行去重）', hasTime && (times.length || !unplaced.length && !missingTime) ? measuredTime(covered) : '—',
      times.length + ' 个相交区间 · ' + (unplaced.length + missingTime) + ' 条无法定位时段');
    const showFailures = $('rangeList').value === 'failures';
    metric('工具失败', number(failures.length), '按失败写入行计数');
    const entries = showFailures ? failures : [...times.map(({span}) => span), ...unplaced];
    const slice = page('range', entries, rangePage);
    rangePage = slice.index;
    const list = $('rangeEntries');
    list.replaceChildren();
    for (const row of slice.rows) list.append(link(row.name + ' · L' + row.line, () => openActivity(row)));
    if (!entries.length) list.append(element('span', 'meta', showFailures ? '选区内未记录工具失败' : '选区内无可查看的工具区间'));
  }

  function band(first, last) {
    const chart = $('timeline');
    chart.querySelector('.range-band')?.remove();
    if (!plot || !first || !last) return;
    const layer = svg('g', {class:'range-band', 'aria-hidden':'true'});
    let left = null;
    for (let i = 0; i <= plot.groups.length; i++) {
      const inside = plot.groups[i]?.members.some(r => r.step >= first && r.step <= last);
      if (inside && left == null) left = i;
      else if (!inside && left != null) {
        layer.append(svg('rect', {x:plot.left + left * plot.stride, y:plot.top, width:(i - left) * plot.stride, height:plot.height}));
        left = null;
      }
    }
    if (layer.childElementCount) chart.append(layer);
  }

  function choose(first, last) {
    const rows = getReport().requests;
    if (!Number.isInteger(first) || !Number.isInteger(last) || !rows[first - 1] || !rows[last - 1]) {
      $('rangeCaption').textContent = '请输入 1 至 ' + number(rows.length) + ' 之间的请求号。' +
        (selected ? '当前选区仍为 R' + selected.first.step + '–R' + selected.last.step + '。' : '');
      return;
    }
    if (first > last) [first, last] = [last, first];
    selected = {first:rows[first - 1], last:rows[last - 1]};
    $('rangeFirst').value = first;
    $('rangeLast').value = last;
    rangePage = capacityPage = 0;
    $('rangeAnalysis').open = true;
    rangeMetrics(); capacity(); band(first, last);
  }

  const chart = $('timeline');
  const groupIndex = x => Math.max(0, Math.min(plot.groups.length - 1, Math.floor((x - chart.getBoundingClientRect().left - plot.left) / plot.stride)));
  function dragBounds(x) {
    const end = groupIndex(x);
    let first = Infinity, last = 0;
    for (const group of plot.groups.slice(Math.min(end, drag.start), Math.max(end, drag.start) + 1)) {
      first = Math.min(first, group.members[0].step);
      last = Math.max(last, group.members[group.members.length - 1].step);
    }
    return [first, last];
  }
  chart.addEventListener('pointerdown', event => {
    skipClick = false;
    if (!event.isPrimary || event.button !== 0 || !plot?.groups.length || event.target.closest('.flag')) return;
    drag = {id:event.pointerId, x:event.clientX, start:groupIndex(event.clientX), active:false};
  });
  chart.addEventListener('pointermove', event => {
    if (drag?.id !== event.pointerId || !plot) return;
    if (!drag.active && Math.abs(event.clientX - drag.x) < 5) return;
    drag.active = true;
    if (event.isTrusted && !chart.hasPointerCapture(event.pointerId)) chart.setPointerCapture(event.pointerId);
    band(...dragBounds(event.clientX));
  });
  chart.addEventListener('pointerup', event => {
    if (drag?.id !== event.pointerId) return;
    if (drag.active && plot) { choose(...dragBounds(event.clientX)); skipClick = true; }
    drag = null;
  });
  const cancelDrag = () => { drag = null; band(selected?.first.step, selected?.last.step); };
  chart.addEventListener('pointercancel', cancelDrag);
  chart.addEventListener('lostpointercapture', cancelDrag);
  chart.addEventListener('pointerleave', () => { if (drag && !drag.active) drag = null; });
  chart.addEventListener('click', event => {
    if (skipClick && event.detail !== 0) { event.stopImmediatePropagation(); skipClick = false; }
  }, true);

  $('rangeApply').onclick = () => choose($('rangeFirst').valueAsNumber, $('rangeLast').valueAsNumber);
  $('rangeClear').onclick = () => {
    selected = null;
    $('rangeFirst').value = $('rangeLast').value = '';
    rangeMetrics(); capacity(); band();
  };
  $('rangeAnalysis').ontoggle = rangeMetrics;
  $('rangeList').onchange = () => { rangePage = 0; rangeMetrics(); };
  $('rangePrev').onclick = () => { rangePage--; rangeMetrics(); };
  $('rangeNext').onclick = () => { rangePage++; rangeMetrics(); };
  $('capacity').ontoggle = capacity;
  for (const id of ['capacityPreset', 'capacityScope', 'capacityInput']) {
    $(id).addEventListener('input', () => { capacityPage = 0; capacity(); });
  }
  $('capacityPrev').onclick = () => { capacityPage--; capacity(); };
  $('capacityNext').onclick = () => { capacityPage++; capacity(); };

  return {
    bounds: () => selected,
    choose, capacity,
    chart(groups, left, stride, top, height) {
      plot = {groups, left, stride, top, height};
      band(selected?.first.step, selected?.last.step);
    },
    update(changed) {
      const rows = getReport().requests;
      if (changed) {
        selected = drag = plot = null;
        rangePage = capacityPage = 0;
        $('rangeFirst').value = $('rangeLast').value = $('capacityInput').value = '';
        $('capacityPreset').replaceChildren();
      } else if (selected && rows.length) {
        const first = rows[updatedStep(selected.first) - 1], last = rows[updatedStep(selected.last) - 1];
        selected = first && last ? {first, last} : null;
        if (selected && ![$('rangeFirst'), $('rangeLast')].includes(document.activeElement)) {
          $('rangeFirst').value = first.step; $('rangeLast').value = last.step;
        }
      }
      $('rangeFirst').max = $('rangeLast').max = rows.length;
      $('rangeApply').disabled = !rows.length;
      rangeMetrics(); capacity();
      if (getReport().view !== 'activity') findings();
    }
  };
}
