/* Shared renderer for the native summary and offline Insights report. */
(() => {
  'use strict';
  const byId = id => document.getElementById(id);
  const number = value => value == null ? '—' : value.toLocaleString('zh-CN');
  const tokenDigits = new Intl.NumberFormat('zh-CN', {maximumFractionDigits: 2});
  const pageSize = 8;
  const dayMilliseconds = 86400000;
  let rootReport, report, openChat, pickDay, loadPhase, saveNoteFn, limit = pageSize;
  let selectedProject, selectedTool = null, listMode = 'sessions', starredOnly = false, displayCurrency = null;
  let editingNoteRow = null, lastAbMd = '';
  let offlineLocation = null;
  let searchLogs, lookupOffset = 0, lookupNext = null, lookupKey = '', lookupEpoch = 0, lookupTimer;
  let pendingHitFocus = null;
  let chosenProgram = null;
  const shellTools = new Set(['exec', 'exec_command', 'shell', 'shell_command']);
  const projectPicker = byId('insightsProject');
  const metricPicker = byId('insightsMetric');
  const search = byId('insightsSearch');
  const chartFocus = new Map();

  function element(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text != null) node.textContent = text;
    return node;
  }

  function displayTokens(value) {
    if (value == null) return '—';
    if (value >= 100_000_000) return tokenDigits.format(value / 100_000_000) + ' 亿';
    if (value >= 1_000_000) return number(Math.round(value / 10_000)) + ' 万';
    if (value >= 10_000) return tokenDigits.format(value / 10_000) + ' 万';
    return number(value);
  }

  function ledger(id, pairs) {
    const list = byId(id);
    list.replaceChildren();
    for (const [label, value, detail] of pairs) {
      list.append(element('dt', detail ? 'insights-detail' : '', label), element('dd', '', number(value)));
    }
  }

  function updateChoices(picker, choices) {
    if (picker.length === choices.length && choices.every(([value, text], i) =>
      picker.options[i].value === value && picker.options[i].text === text)) return;
    const selected = picker.value;
    picker.replaceChildren(...choices.map(([value, text]) => new Option(text, value)));
    if (choices.some(([key]) => key === selected)) picker.value = selected;
  }

  const phaseComparison = createPhaseComparison(element, updateChoices, number);

  function taskComparison() {
    if (!report || !byId('taskCompare').open) return;
    const first = byId('taskA'), second = byId('taskB'), tests = byId('taskTest');
    const choices = report.sessions.map(s => [s.source_id, [s.title, projectLabel(s.cwd), s.model, s.activity_at?.slice(0, 10)].filter(Boolean).join(' · ')]);
    updateChoices(first, [['', '选择基准会话'], ...choices]);
    updateChoices(second, [['', '选择对照会话'], ...choices.filter(([key]) => key !== first.value)]);
    const a = report.sessions.find(s => s.source_id === first.value), b = report.sessions.find(s => s.source_id === second.value);
    byId('taskReadings').hidden = !a || !b;
    phaseComparison.render(a,b,report,loadPhase);
    if (!a || !b) {
      byId('taskScope').textContent = choices.length < 2 ? '所选范围少于两个会话。可切换项目或计量日期。' : '选择执行同一任务的两个不同会话。';
      return;
    }
    const scope = report.period ? report.period.start + ' 至 ' + report.period.end : '所选会话全程';
    byId('taskScope').textContent = scope + ' · 按相同命令和项目内目录核对测试结果' +
      (a.partial || b.partial ? ' · 有会话的历史记录不完整' : '');
    if (byId('taskMode').value === 'phase') {
      byId('taskScope').textContent = scope + ' · 各自按逻辑日志行划定阶段' + (a.partial || b.partial ? ' · 历史不完整' : '');
      return;
    }
    const at = a.task?.tests || {}, bt = b.task?.tests || {};
    const keys = [...new Set([...Object.keys(at), ...Object.keys(bt)])].sort((x, y) => Number(!!(at[y] && bt[y])) - Number(!!(at[x] && bt[x])) ||
      (at[x] || bt[x]).label.localeCompare((at[y] || bt[y]).label) || x.localeCompare(y));
    updateChoices(tests, keys.length ? keys.map(key => [key, (at[key] || bt[key]).label +
      ' · A ' + (at[key] ? 'L' + at[key].line : '未记录') + ' / B ' + (bt[key] ? 'L' + bt[key].line : '未记录')]) : [['', '未记录可识别的测试命令']]);
    tests.disabled = !keys.length;
    const host = byId('taskRows');
    host.replaceChildren();
    const mdLines = [
      '# Codex Context Lite · A/B 对照',
      `- 会话 A：${a.title || a.source_id}`,
      `- 会话 B：${b.title || b.source_id}`,
      '', '| 指标 | 会话 A | 会话 B | B − A |', '| --- | ---: | ---: | ---: |',
    ];
    function metric(label, left, right, format, compare = true, prefer = null) {
      const row = element('tr');
      row.append(element('th', '', label));
      const difference = right.value - left.value;
      const comparable = compare && Number.isFinite(left.value) && Number.isFinite(right.value) &&
        !left.partial && !right.partial && !a.partial && !b.partial;
      const winner = (comparable && prefer && difference !== 0)
        ? ((prefer === 'lower' ? difference < 0 : difference > 0) ? 1 : 0) : -1;
      const texts = [];
      for (const [idx, value] of [left, right].entries()) {
        const txt = value.text ?? (Number.isFinite(value.value) ? format(value.value) : '未记录');
        texts.push(txt);
        const cell = element('td', '', txt);
        if (idx === winner) cell.append(element('span', 'ab-win', '胜出'));
        if (value.note) cell.append(element('small', '', value.note));
        row.append(cell);
      }
      const deltaTxt = comparable ? (difference > 0 ? '+' : '') + format(difference) : '—';
      row.append(element('td', '', deltaTxt));
      mdLines.push(`| ${label} | ${texts[0]} | ${texts[1]} | ${deltaTxt} |`);
      host.append(row);
    }
    function result(test) {
      if (!test) return {text:'未记录'};
      const outcome = {completed:'通过', failed:'失败', interrupted:'中止'}[test.status] || '结果未记录';
      return {text:outcome, note:'L' + test.line + (test.exit_code != null ? ' · 退出码 ' + test.exit_code : '')};
    }
    function measurements(s) {
      const task = s.task || {};
      const models = s.model_usage || [];
      const sum = key => models.reduce((n, m) => n + (m[key] || 0), 0);
      const count = sum('requests'), covered = sum('uncached_readings');
      const speeds = models.map(m => m.output_speed).filter(Boolean);
      const ms = speeds.reduce((n, m) => n + m.duration_ms, 0);
      const tokens = speeds.reduce((n, m) => n + m.content_tokens, 0);
      const samples = speeds.reduce((n, m) => n + m.samples, 0);
      return {
        time:{value:task.timed_turns ? task.duration_ms / 1000 : null, note:(task.timed_turns || 0) + ' / ' + (task.ended_turns || 0) + ' 个已结束轮次', partial:task.timed_turns !== task.ended_turns},
        fresh:{value:covered ? sum('uncached_input_tokens') : null, note:covered + ' / ' + count + ' 个普通请求', partial:covered !== count},
        speed:{value:ms ? 1000 * tokens / ms : null, note:samples + ' 条测速回复'},
        retries:{value:task.identified ? task.retries : null, note:(task.identified || 0) + ' / ' + (task.commands || 0) + ' 条结构化命令可识别' +
          (task.uncertain_retries ? ' · ' + task.uncertain_retries + ' 条先后未明' : ''), partial:task.identified !== task.commands || !!task.uncertain_retries}
      };
    }
    const left = measurements(a), right = measurements(b);
    metric('最近一次测试命令结果', result(at[tests.value]), result(bt[tests.value]), String, false);
    metric('轮次耗时合计', left.time, right.time, v => number(v) + ' 秒', true, 'lower');
    metric('未缓存输入', left.fresh, right.fresh, number, true, 'lower');
    metric('正文输出速度', left.speed, right.speed, v => v.toFixed(1) + ' tok/s', true, 'higher');
    metric('可确认命令重试', left.retries, right.retries, number, true, 'lower');
    lastAbMd = mdLines.join('\n') + '\n';
    byId('taskCopyMd').hidden = false;
  }

  function shortDate(day) {
    return day.slice(5).replace('-', '/');
  }

  function chartPoint(row, className) {
    const point = element(pickDay ? 'button' : 'div', className);
    const range = report.period;
    const label = row.day + ' · ' + metricPicker.selectedOptions[0].textContent + ' · ' +
      (row.metered ? number(row.tokens) + ' Token' : '缺少此项计量');
    point.title = label;
    point.dataset.day = row.day;
    point.classList.toggle('outside-range', Boolean(range && (row.day < range.start || row.day > range.end)));
    if (pickDay) {
      point.type = 'button';
      point.tabIndex = -1;
      point.setAttribute('aria-label', label);
      point.setAttribute('aria-pressed', String(range?.day === row.day));
      point.onclick = () => pickDay(row.day);
    }
    return point;
  }

  function renderTrend(days) {
    const host = byId('insightsBars');
    const activeDay = report.period?.day;
    const index = activeDay ? days.findIndex(row => row.day === activeDay) : -1;
    const end = index === -1 ? days.length : index + 1;
    const recent = days.slice(Math.max(0, end - 7), end);
    const max = Math.max(0, ...recent.map(row => row.tokens));
    const step = Math.max(1, 10 ** Math.floor(Math.log10(max || 1)) / 2);
    const ceiling = Math.max(1, Math.ceil(max / step) * step);
    const scale = byId('insightsTrendScale');
    scale.replaceChildren(...[max ? ceiling : null, max ? ceiling / 2 : null, 0].map(tick =>
      element('span', '', tick == null ? '' : displayTokens(tick))));
    const first = recent[0]?.day;
    const last = recent[recent.length - 1]?.day;
    byId('insightsTrendRange').textContent = first && last ? shortDate(first) + '–' + shortDate(last) : '按计量日';
    host.style.setProperty('--visible-days', Math.max(1, recent.length));
    host.replaceChildren();
    for (const row of recent) {
      const column = chartPoint(row, 'insights-column');
      const plot = element('span', 'insights-plot');
      const bar = element('span', 'insights-bar');
      bar.style.setProperty('--fill', (row.tokens / ceiling * 100) + '%');
      plot.append(bar);
      column.append(element('span', 'meta', row.metered ? displayTokens(row.tokens) : '—'), plot,
        element('span', 'meta', shortDate(row.day)));
      host.append(column);
    }
  }

  function renderCalendar(days) {
    const host = byId('insightsHeat');
    host.replaceChildren();
    byId('insightsDayHint').hidden = !pickDay;
    if (!days.length) return;
    const byDate = new Map(days.map(row => [row.day, row]));
    const today = new Date(days[days.length - 1].day + 'T00:00:00Z');
    const monday = today.getTime() - (today.getUTCDay() + 6) % 7 * dayMilliseconds;
    const weeks = Array.from({length: 8}, (_, index) => monday - (7 - index) * 7 * dayMilliseconds);
    const iso = time => new Date(time).toISOString().slice(0, 10);
    const max = Math.max(1, ...days.map(row => row.tokens));
    host.append(element('span', 'meta', '周'));
    for (const week of weeks) host.append(element('span', 'insights-week meta', shortDate(iso(week))));
    ['一', '二', '三', '四', '五', '六', '日'].forEach((label, weekday) => {
      host.append(element('span', 'insights-week meta', label));
      for (const week of weeks) {
        const row = byDate.get(iso(week + weekday * dayMilliseconds));
        if (!row) {
          const blank = element('span', 'insights-day insights-day-blank');
          blank.setAttribute('aria-hidden', 'true');
          host.append(blank);
          continue;
        }
        const cell = chartPoint(row, 'insights-day');
        if (row.tokens) cell.style.setProperty('--heat', (18 + Math.sqrt(row.tokens / max) * 82) + '%');
        host.append(cell);
      }
    });
  }

  function projectLabel(path) {
    if (typeof path !== 'string' || !path) return '';
    const parts = path.split(/[\\/]/).filter(Boolean);
    return parts[parts.length - 1] || path;
  }

  function dateNavigation(host, weekly) {
    host.addEventListener('focusin', ({target}) => {
      if (!target.matches('button[data-day]')) return;
      const previous = host.querySelector('button[tabindex="0"]');
      if (previous) previous.tabIndex = -1;
      target.tabIndex = 0;
      chartFocus.set(host, target.dataset.day);
    });
    host.addEventListener('keydown', event => {
      const day = event.target.dataset.day;
      if (!day || event.altKey || event.metaKey || event.ctrlKey) return;
      const time = Date.parse(day + 'T00:00:00Z');
      const weekday = new Date(time).getUTCDay();
      const offsets = {ArrowLeft: weekly ? -7 : -1, ArrowRight: weekly ? 7 : 1};
      if (weekly) { offsets.ArrowUp = weekday === 1 ? 0 : -1; offsets.ArrowDown = weekday === 0 ? 0 : 1; }
      let target;
      if (event.key === 'Home' || event.key === 'End') {
        const days = Array.from(host.querySelectorAll('button'), button => button.dataset.day).sort();
        target = event.key === 'Home' ? days[0] : days[days.length - 1];
      } else if (Object.prototype.hasOwnProperty.call(offsets, event.key)) {
        target = new Date(time + offsets[event.key] * dayMilliseconds).toISOString().slice(0, 10);
      } else return;
      event.preventDefault();
      host.querySelector('button[data-day="' + target + '"]')?.focus();
    });
  }

  function renderCharts() {
    const field = metricPicker.value;
    byId('insightsTrends').dataset.metric = field;
    const days = report.daily.map(row => {
      const value = field === 'tokens' ? (row.metered ? row.tokens : null) : row[field];
      return {day:row.day, tokens:value ?? 0, metered:value != null};
    });
    byId('insightsHeatMetric').textContent = metricPicker.selectedOptions[0].textContent + ' · 最近 8 周';
    renderTrend(days);
    renderCalendar(days);
    if (pickDay) {
      for (const host of [byId('insightsBars'), byId('insightsHeat')]) {
        const date = report.period?.day || chartFocus.get(host) || days[days.length - 1]?.day;
        const buttons = Array.from(host.querySelectorAll('button[data-day]'));
        const stop = buttons.find(button => button.dataset.day === date) || buttons[buttons.length - 1];
        if (stop) stop.tabIndex = 0;
      }
    }
  }

  function renderComposition() {
    const host = byId('insightsComposition');
    const split = report.composition;
    host.replaceChildren();
    byId('insightsCompositionCoverage').textContent = (split?.sessions || 0) + ' / ' + report.session_count + ' 个会话的 Token 分项可核对';
    if (!split) {
      host.append(element('p', 'muted', '缺少可核对的输入、缓存或输出计量。'));
      return;
    }
    const bar = element('div', 'insights-composition-bar');
    bar.setAttribute('aria-hidden', 'true');
    host.append(bar);
    const sum = split.cached_input_tokens + split.uncached_input_tokens + split.output_tokens;
    for (const [field, label] of [['cached_input_tokens','缓存输入'], ['uncached_input_tokens','未缓存输入'], ['output_tokens','输出']]) {
      const value = split[field], ratio = sum ? value / sum : 0;
      const part = element('span', 'composition-' + field);
      part.style.width = (ratio * 100) + '%';
      bar.append(part);
      const button = element('button', 'insights-composition-item');
      button.type = 'button';
      button.dataset.metric = field;
      button.title = '查看' + label + '的每日趋势';
      button.setAttribute('aria-label', button.title + '，' + number(value) + ' Token');
      button.setAttribute('aria-pressed', String(metricPicker.value === field));
      button.append(element('i', 'composition-' + field), element('span', '', label),
        element('span', 'meta', sum ? (ratio * 100).toFixed(1) + '%' : '—'), element('strong', '', number(value)));
      button.onclick = () => {
        metricPicker.value = field;
        renderCharts();
        renderComposition();
        metricPicker.focus();
      };
      part.title = label + ' · ' + number(value) + ' Token';
      part.onclick = () => button.click();
      host.append(button);
    }
  }

  function setPaging(remaining, noun) {
    byId('insightsMoreRow').hidden = remaining <= 0;
    if (remaining > 0) byId('insightsMore').textContent = '再显示 ' + Math.min(pageSize, remaining) + ' 个' + noun;
  }

  function sessionControl(source, action = 'session') {
    if (action === 'program') return Array.from(byId('programRows').querySelectorAll('button'))
      .find(node => node.dataset.source === source && node.closest('details')?.dataset.program === chosenProgram);
    if (action === 'period') return Array.from(byId('periodChanges').querySelectorAll('button')).find(node => node.dataset.source === source);
    if (action.startsWith('activity-')) return Array.from(byId('lookupHits').children)
      .find(node => node.dataset.source === source && node.dataset.action === action);
    const row = Array.from(byId('insightsSessions').children).find(node => node.dataset.source === source);
    return row?.querySelector('[data-action="' + action + '"]') || row?.querySelector('button.insights-open') || row;
  }

  function renderPeriods() {
    const comparison = report.comparison;
    byId('insightsPeriods').hidden = !comparison;
    if (!comparison) return;
    const {previous, current, changes} = comparison;
    byId('periodRange').textContent = '截至 ' + current.end + ' · 两个连续 7 天';
    for (const [id, name, week] of [['periodBefore','上期',previous], ['periodNow','本期',current]]) {
      byId(id).textContent = name + ' ' + shortDate(week.start) + '–' + shortDate(week.end);
      byId(id).title = week.start + ' 至 ' + week.end + '（本地日期）';
    }
    const metrics = byId('periodMetrics');
    metrics.replaceChildren();
    const decimal = new Intl.NumberFormat('zh-CN', {maximumFractionDigits:1});
    for (const [label, a, b, unit] of [
      ['普通请求', previous.requests, current.requests, ''],
      ['每次请求未缓存输入', previous.average_uncached, current.average_uncached, ' Token'],
      ['正文输出速度', previous.output_speed.tokens_per_second, current.output_speed.tokens_per_second, ' tok/s']]) {
      const format = v => v == null ? '—' : decimal.format(v) + unit;
      const row = element('tr');
      const th = element('th', '', label);
      th.scope = 'row';
      row.append(th, element('td', '', format(a)), element('td', '', format(b)),
        element('td', '', a == null || b == null ? '—' : (b > a ? '+' : '') + format(b - a)));
      metrics.append(row);
    }
    const coverage = w => w.uncached_readings + '/' + w.requests + ' 个请求含缓存计量，' + w.output_speed.samples + ' 条回复可测速' +
      (w.unmetered_sessions ? '，' + w.unmetered_sessions + ' 个会话有活动日缺少请求计量' : '');
    byId('periodCoverage').textContent = '上期 ' + coverage(previous) + '。本期 ' + coverage(current) + '。';
    const list = byId('periodChanges'), focused = list.contains(document.activeElement) && document.activeElement.dataset.source;
    list.replaceChildren();
    for (const chat of changes) {
      const row = element('li');
      const title = openChat ? sessionAction(chat, 'period', 'diagnostic-link', '打开会话 ' + chat.title) : element('span');
      title.textContent = chat.title;
      if (selectedProject === undefined && chat.cwd) {
        const project = element('small', 'meta', ' · ' + projectLabel(chat.cwd));
        project.title = chat.cwd;
        title.append(project);
      }
      const delta = element('b', '', (chat.delta > 0 ? '+' : '−') + displayTokens(Math.abs(chat.delta)));
      delta.title = number(chat.delta) + ' Token';
      row.append(title, element('span', 'meta', displayTokens(chat.previous) + ' → ' + displayTokens(chat.current) +
        (chat.partial ? ' · 部分计量' : '')), delta);
      list.append(row);
      if (focused === chat.source_id) title.focus({preventScroll:true});
    }
    if (!changes.length) list.append(element('li', 'meta', '两期没有可核对的未缓存输入变化'));
  }

  function sessionAction(row, action, className, detail) {
    const interactive = openChat || action !== 'session';
    const control = element(interactive ? 'button' : 'span', className);
    control.title = detail;
    if (interactive) {
      control.type = 'button';
      control.dataset.source = row.source_id;
      control.dataset.action = action;
      control.setAttribute('aria-label', detail);
      if (openChat) control.onclick = () => openChat(row, action);
      else {
        const expanded = offlineLocation?.source === row.source_id && offlineLocation.action === action;
        control.setAttribute('aria-expanded', String(expanded));
        control.onclick = () => {
          offlineLocation = expanded ? null : {source:row.source_id, action};
          renderSessions();
          sessionControl(row.source_id, action)?.focus({preventScroll:true});
        };
      }
    }
    return control;
  }

  function occupancyCell(row) {
    const cell = element('span', 'insights-occupancy');
    const peak = row.peak_occupancy;
    const ratio = peak ? peak.input_tokens / peak.window : null;
    const percent = peak ? (ratio * 100).toFixed(2).replace(/\.00$/, '') + '%' : '—';
    const coverage = row.input_readings ? row.known_windows + '/' + row.input_readings + ' 次输入计量有窗口' : '';
    const detail = peak ? [row.title, '最高窗口占用 ' + percent, 'R' + peak.step, peak.model,
      number(peak.input_tokens) + ' / ' + number(peak.window) + ' Token', peak.timestamp?.slice(0,19).replace('T',' '), coverage].filter(Boolean).join(' · ') :
      '缺少可核对的输入量或模型窗口';
    const label = peak ? sessionAction(row, 'occupancy', 'insights-jump', detail) : element('span', 'meta');
    label.title = detail;
    label.append(element('span', 'meta insights-mobile-peak', '占用 '), percent);
    cell.append(label);
    if (peak) {
      const rail = element('span', 'insights-occupancy-rail');
      rail.setAttribute('aria-hidden', 'true');
      const fill = element('i');
      fill.style.width = Math.min(100, ratio * 100) + '%';
      rail.append(fill);
      cell.append(rail);
    }
    return cell;
  }

  function offlineReading(row, action) {
    const info = element('div', 'insights-reading');
    const reading = r => ['R' + r.step, r.model || '模型未知', '输入 ' + number(r.input_tokens) + ' / 窗口 ' + number(r.window)].join(' · ');
    if (action === 'occupancy') {
      const peak = row.peak_occupancy;
      info.append(element('strong', '', '最高窗口占用'),
        element('span', '', [reading(peak), 'L' + peak.line, peak.timestamp?.slice(0,19).replace('T',' ')].filter(Boolean).join(' · ')));
    } else {
      const e = row.latest_compaction;
      info.append(element('strong', '', '最近压缩 · L' + e.line),
        element('span', '', '压缩前　' + (e.before ? reading(e.before) : '缺少前次计量')),
        element('span', '', '压缩后　' + (e.after ? reading(e.after) : '等待下一次计量')));
      if (e.group_size > 1) info.append(element('small','meta', '连续 ' + e.group_size + ' 次压缩共用这组计量'));
    }
    return info;
  }

  function renderSessions() {
    if (!report) return;
    const query = search.value.trim().toLocaleLowerCase();
    const matching = selectedTool === null ? report.sessions :
      report.sessions.filter(row => Object.prototype.hasOwnProperty.call(row.tool_counts, selectedTool));
    const starFiltered = starredOnly ? matching.filter(row => row.note?.starred) : matching;
    const rows = starFiltered.filter(row => !query || [row.title, row.cwd, row.model,
      ...(row.model_usage || []).map(m => m.model || '模型未知'),
      ...(row.note?.tags || []).map(t => '#' + t), row.note?.note].some(
      value => typeof value === 'string' && value.toLocaleLowerCase().includes(query)));
    const sort = byId('insightsSort');
    const callSort = sort.querySelector('[value="calls"]');
    if (selectedTool === null && sort.value === 'calls') sort.value = 'activity';
    callSort.hidden = callSort.disabled = selectedTool === null;
    byId('insightsCountType').textContent = selectedTool === null ? '轮次 / 压缩' : '所选工具调用';
    const order = sort.value;
    rows.sort((a, b) => {
      let difference = 0;
      if (order === 'tokens') difference = (b.totals?.total_tokens ?? -1) - (a.totals?.total_tokens ?? -1);
      if (order === 'occupancy') {
        const ratio = row => row.peak_occupancy ? row.peak_occupancy.input_tokens / row.peak_occupancy.window : -1;
        difference = ratio(b) - ratio(a);
      }
      if (order === 'calls') difference = b.tool_counts[selectedTool] - a.tool_counts[selectedTool];
      if (difference) return difference;
      return Date.parse(b.activity_at || b.modified_at) - Date.parse(a.activity_at || a.modified_at);
    });
    const list = byId('insightsSessions');
    const focused = list.contains(document.activeElement) ? document.activeElement.dataset : null;
    list.replaceChildren();
    for (const row of rows.slice(0, limit)) {
      const item = element('article', 'insights-session');
      item.dataset.source = row.source_id;
      item.tabIndex = -1;
      if (openChat) item.onclick = event => {
        if (!event.target.closest('button')) openChat(row, 'session');
      };
      const identity = element('span', 'insights-session-identity');
      const title = element('strong', 'insights-session-title', row.title || '未命名聊天');
      title.title = title.textContent;
      const opener = sessionAction(row, 'session', 'insights-open', title.textContent);
      opener.append(title);
      identity.append(opener);
      const location = element('span', 'meta insights-ellipsis', [projectLabel(row.cwd), row.model].filter(Boolean).join(' · '));
      if (row.cwd) location.title = [row.cwd, row.model].filter(Boolean).join(' · ');
      if (location.textContent) identity.append(location);
      const note = row.note;
      if (note?.starred || note?.tags?.length || note?.note || saveNoteFn) {
        const metaRow = element('div', 'session-note-bar');
        if (saveNoteFn) {
          const starBtn = element('button', 'star-btn' + (note?.starred ? ' is-starred' : ''), note?.starred ? '★' : '☆');
          starBtn.type = 'button';
          starBtn.title = note?.starred ? '取消星标' : '标星此会话';
          starBtn.onclick = async e => {
            e.stopPropagation();
            const key = row.session_key || row.source_id;
            try {
              const res = await saveNoteFn({session_key: key, starred: !note?.starred});
              if (res?.ok) { row.note = res.entry; renderSessions(); }
            } catch {}
          };
          const editBtn = element('button', 'note-edit-btn', note?.note || note?.tags?.length ? '批注' : '+ 批注');
          editBtn.type = 'button';
          editBtn.onclick = e => { e.stopPropagation(); openNoteDialog(row); };
          metaRow.append(starBtn, editBtn);
        } else if (note?.starred) {
          metaRow.append(element('span', 'star-btn is-starred', '★'));
        }
        for (const t of note?.tags || []) metaRow.append(element('span', 'tag-pill', '#' + t));
        if (note?.note) metaRow.append(element('span', 'meta note-preview', note.note.slice(0, 48) + (note.note.length > 48 ? '…' : '')));
        identity.append(metaRow);
      }
      const amount = row.totals?.total_tokens;
      const usage = element('span', 'insights-session-usage');
      const value = element('strong', 'insights-session-value', amount == null ? '暂无计量' : displayTokens(amount));
      if (amount != null) {
        value.title = number(amount) + ' Token';
        value.append(element('span', 'meta insights-mobile-unit', ' Token'));
      }
      usage.append(value);
      if (row.partial) {
        const note = element('span', 'meta', '历史计量不完整');
        note.title = '部分历史用量缺少对应的请求或日期。';
        usage.append(note);
      }
      const turnCounts = number(row.turns) + ' 轮 · ' + number(row.compactions) + ' 次压缩';
      const counts = element('span', 'meta insights-session-counts', selectedTool === null ? turnCounts :
        number(row.tool_counts[selectedTool]) + ' 次调用');
      if (selectedTool !== null) counts.title = selectedTool + ' · ' + turnCounts;
      const countCell = element('span', 'insights-count-cell');
      countCell.append(counts);
      const event = row.latest_compaction;
      if (event) {
        const stamp = event.timestamp?.slice(0, 19).replace('T', ' ');
        const link = sessionAction(row, 'compaction', 'meta insights-jump',
          [title.textContent, '最近压缩', stamp, 'L' + event.line].filter(Boolean).join(' · '));
        link.textContent = openChat ? '最近压缩' : '最近压缩 · L' + event.line;
        countCell.append(link);
      }
      const activity = row.activity_at || row.modified_at;
      const date = element('time', 'meta insights-session-date', activity.slice(0, 10));
      date.dateTime = activity;
      date.title = activity.slice(0, 19).replace('T', ' ');
      if (openChat) {
        opener.setAttribute('aria-label', [title.textContent, location.textContent, value.title || value.textContent,
          row.partial ? '历史计量不完整' : '', counts.textContent, date.textContent].filter(Boolean).join('，'));
      }
      item.append(identity, usage, occupancyCell(row), countCell, date);
      if (!openChat && offlineLocation?.source === row.source_id) item.append(offlineReading(row, offlineLocation.action));
      list.append(item);
    }
    if (!rows.length) list.append(element('p', 'body muted', '没有符合条件的会话'));
    byId('insightsSessionCount').textContent = query || selectedTool !== null ?
      number(rows.length) + ' / ' + number(report.sessions.length) : number(rows.length);
    byId('insightsSessionColumns').hidden = !rows.length;
    byId('insightsToolFilter').hidden = selectedTool === null;
    if (selectedTool !== null) {
      byId('insightsClearTool').textContent = selectedTool + ' ×';
      byId('insightsClearTool').setAttribute('aria-label', '清除工具筛选 ' + selectedTool);
      const measured = rows.map(row => row.totals?.total_tokens).filter(value => value != null);
      const calls = rows.reduce((sum, row) => sum + row.tool_counts[selectedTool], 0);
      const coverage = measured.length < rows.length ? '（' + measured.length + '/' + rows.length + ' 个会话有计量）' : '';
      byId('insightsMatchTotal').textContent = number(calls) + ' 次调用 · 匹配会话处理量 ' +
        (measured.length ? displayTokens(measured.reduce((sum, value) => sum + value, 0)) + ' Token' : '—') + coverage;
    }
    setPaging(rows.length - limit, '会话');
    if (focused?.source) sessionControl(focused.source, focused.action)?.focus({preventScroll:true});
  }

  function renderPrograms() {
    const panel = byId('insightsPrograms');
    const execSelected = listMode === 'sessions' && shellTools.has(selectedTool);
    panel.hidden = listMode !== 'tools' && !execSelected;
    if (panel.hidden || !panel.open) return;
    const host = byId('programRows');
    const opened = new Set(Array.from(host.querySelectorAll('details[open]'), d => d.dataset.program));
    const focused = host.contains(document.activeElement) ? document.activeElement : null;
    const focusedName = focused?.closest('details')?.dataset.program;
    const groups = new Map();
    for (const chat of report.sessions) {
      if (execSelected && !Object.prototype.hasOwnProperty.call(chat.tool_counts, selectedTool)) continue;
      for (const [name, stat] of Object.entries(chat.programs || {})) {
        const group = groups.get(name) || {name, calls:0, failed:0, chats:[]};
        group.calls += stat.calls; group.failed += stat.failed; group.chats.push({chat, stat});
        groups.set(name, group);
      }
    }
    host.replaceChildren();
    for (const group of Array.from(groups.values()).sort((a,b) => b.calls-a.calls || a.name.localeCompare(b.name))) {
      const detail = element('details');
      detail.dataset.program = group.name; detail.open = opened.has(group.name);
      const title = element('summary', '', group.name + ' · ' + number(group.calls) + ' 次' +
        (group.failed ? ' · ' + number(group.failed) + ' 条失败记录' : ''));
      detail.append(title);
      for (const {chat, stat} of group.chats.sort((a,b) => b.stat.calls-a.stat.calls)) {
        const link = element(openChat ? 'button' : 'span', 'history-link path-link',
          (chat.title || '未命名聊天') + ' · ' + stat.calls + ' 次 · ' + stat.failed + ' 条失败 · 最近 #' + stat.line);
        if (openChat) {
          link.type = 'button'; link.dataset.source = chat.source_id;
          link.onclick = () => {
            chosenProgram = group.name;
            openChat(chat, 'program', {name:group.name, range:report.period ?
              {start:report.period.start, end:report.period.end} : {}});
          };
        }
        detail.append(link);
      }
      host.append(detail);
      if (focusedName === group.name) {
        const target = Array.from(detail.querySelectorAll('button')).find(b => b.dataset.source === focused.dataset.source);
        (target || title).focus({preventScroll:true});
      }
    }
    if (!groups.size) host.append(element('p', 'meta', '所选范围暂无含程序名的结构化命令记录'));
  }
  byId('insightsPrograms').ontoggle = () => { if (report) renderPrograms(); };

  function renderRanking() {
    const projects = listMode === 'projects';
    const list = byId('insightsSessions');
    const focused = list.contains(document.activeElement) ? document.activeElement.dataset.rankKey : null;
    const columns = byId('insightsRankColumns');
    columns.replaceChildren(...[projects ? '全部项目' : '工具', '涉及会话', projects ? '处理 Token' : '调用次数']
      .map(label => element('span', '', label)));
    const query = search.value.trim().toLocaleLowerCase();
    const rows = projects ? rootReport.projects.filter(row => row.session_count &&
      (row.cwd || '未记录目录').toLocaleLowerCase().includes(query)) :
      report.tool_ranking.filter(row => row.name.toLocaleLowerCase().includes(query));
    const max = projects ? rows[0]?.totals.total_tokens : rows[0]?.calls;
    list.replaceChildren();
    for (const row of rows.slice(0, limit)) {
      const name = projects ? projectLabel(row.cwd) || '未记录目录' : row.name;
      const value = projects ? row.totals.total_tokens : row.calls;
      const button = element('button', 'insights-rank-row');
      button.type = 'button';
      button.dataset.rankKey = projects ? JSON.stringify(row.cwd) : row.name;
      const nameCell = element('span', 'insights-rank-name');
      nameCell.append(element('strong', 'insights-ellipsis', name));
      if (projects && row.cwd && row.cwd !== name) nameCell.append(element('span', 'meta insights-ellipsis', row.cwd));
      if (projects && row.ref_cost_usd > 0) {
        const econ = rootReport?.economy || {};
        const cur = displayCurrency || econ.currency || 'USD';
        const rate = cur === 'CNY' ? (econ.cny_rate || 7.2) : 1;
        const sym = cur === 'CNY' ? '¥' : '$';
        nameCell.append(element('span', 'meta', '≈ ' + sym + (row.ref_cost_usd * rate).toFixed(2) +
          (row.cache_savings_usd > 0 ? ' · 省 ' + sym + (row.cache_savings_usd * rate).toFixed(2) : '')));
      }
      const measure = element('span', 'insights-rank-value', projects ? displayTokens(value) : number(value));
      const rail = element('span', 'insights-rank-rail');
      const fill = element('i');
      fill.style.width = (max && value != null ? value / max * 100 : 0) + '%';
      rail.append(fill);
      measure.append(rail);
      button.append(nameCell, element('span', 'meta', number(projects ? row.session_count : row.sessions)), measure);
      button.title = (projects ? row.cwd || name : name) + ' · ' + number(value) + (projects ? ' Token' : ' 次调用') + ' · 查看会话';
      button.onclick = () => {
        if (projects) selectProject(row.cwd);
        else {
          selectedTool = row.name;
          if (shellTools.has(row.name)) byId('insightsPrograms').open = true;
          switchList('sessions');
        }
        byId('insightsListModes').querySelector('[data-mode="sessions"]').focus({preventScroll:true});
      };
      list.append(button);
    }
    if (!rows.length) list.append(element('p', 'body muted', projects ? '没有符合条件的项目' : '没有符合条件的工具调用'));
    columns.hidden = !rows.length;
    setPaging(rows.length - limit, projects ? '项目' : '工具');
    if (focused != null) Array.from(list.children).find(node => node.dataset.rankKey === focused)?.focus({preventScroll:true});
  }

  function renderModels() {
    const list = byId('insightsSessions');
    const opened = new Set(Array.from(list.querySelectorAll('details[open]'), d => d.dataset.model));
    const focused = list.contains(document.activeElement) ? document.activeElement.closest('details')?.dataset.model : null;
    const columns = byId('insightsRankColumns');
    const labels = ['模型', '普通请求', '未缓存输入', '输出', '最高窗口占用', '回复输出速度'];
    columns.replaceChildren(...labels.map(label => element('span', '', label)));
    const query = search.value.trim().toLocaleLowerCase();
    const models = (report.model_usage || []).filter(row => (row.model || '模型未知').toLocaleLowerCase().includes(query));
    function cells(el, name, row) {
      el.append(element('strong', 'insights-model-name', name));
      const peak = row.peak_occupancy;
      const pct = peak ? (peak.input_tokens * 100 / peak.window).toFixed(2).replace(/\.00$/, '') + '%' : '—';
      const values = [[number(row.requests), row.requests], [number(row.uncached_input_tokens), row.uncached_readings],
        [number(row.output_tokens), row.output_readings], [pct, row.known_windows]];
      values.forEach(([value, coverage], i) => {
        const cell = element('span', 'insights-model-value');
        cell.append(element('small','meta model-mobile-label',labels[i + 1]), value);
        if (coverage < row.requests) cell.append(element('small','meta', number(coverage) + '/' + number(row.requests) + ' 次有计量'));
        if (i === 3 && peak) cell.title = number(peak.input_tokens) + ' / ' + number(peak.window) + ' Token';
        el.append(cell);
      });
      const speed = row.output_speed;
      const rate = element('span', 'insights-model-value');
      rate.append(element('small','meta model-mobile-label','回复输出速度'), formatOutputSpeed(speed));
      if (speed?.samples) {
        rate.append(element('small','meta', number(speed.samples) + ' 条回复'));
        rate.title = number(speed.content_tokens) + ' 正文 Token / ' + (speed.duration_ms / 1000).toFixed(3) + ' 秒';
      } else rate.title = '没有可测速的回复';
      el.append(rate);
    }
    list.replaceChildren();
    for (const row of models.slice(0, limit)) {
      const detail = element('details', 'insights-model');
      detail.dataset.model = JSON.stringify(row.model);
      const summary = element('summary', 'model-grid');
      cells(summary, row.model || '模型未知', row);
      detail.append(summary);
      const load = () => {
        if (!detail.open || detail.children.length > 1) return;
        for (const session of report.sessions) {
          const share = session.model_usage?.find(m => m.model === row.model);
          if (!share) continue;
          const child = element('div','model-grid model-session');
          cells(child, session.title || '未命名聊天', share);
          detail.append(child);
        }
      };
      detail.ontoggle = load;
      detail.open = opened.has(detail.dataset.model);
      load();
      list.append(detail);
      if (focused === detail.dataset.model) summary.focus({preventScroll:true});
    }
    if (!models.length) list.append(element('p','body muted', '没有匹配的逐请求模型计量'));
    columns.hidden = !models.length;
    setPaging(models.length - limit, '模型');
  }

  function renderList() {
    if (!report) return;
    renderPrograms();
    const sessions = listMode === 'sessions';
    for (const button of byId('insightsListModes').querySelectorAll('button')) {
      button.setAttribute('aria-pressed', String(button.dataset.mode === listMode));
    }
    const lookup = listMode === 'activity';
    byId('lookupPane').hidden = !lookup;
    byId('insightsSessions').hidden = lookup;
    search.placeholder = {sessions:'搜索标题、项目、模型或标签', projects:'搜索项目目录', tools:'搜索工具名称', models:'搜索模型',
      mcp:'搜索 MCP Server 或 Skill 名称', activity:'搜索命令、文件、报错或用户提问'}[listMode];
    search.setAttribute('aria-label', search.placeholder);
    byId('insightsSort').hidden = !sessions;
    byId('insightsStarFilter').hidden = !sessions;
    byId('insightsRankColumns').hidden = sessions || lookup;
    byId('insightsRankColumns').classList.toggle('model-grid', listMode === 'models');
    byId('modelUsageNote').hidden = listMode !== 'models';
    if (lookup) {
      for (const id of ['insightsMoreRow', 'insightsSessionColumns', 'insightsToolFilter']) byId(id).hidden = true;
      queueLookup();
    } else if (sessions) renderSessions();
    else {
      byId('insightsSessionCount').textContent = number(report.sessions.length);
      byId('insightsSessionColumns').hidden = true;
      byId('insightsToolFilter').hidden = true;
      if (listMode === 'models') renderModels();
      else if (listMode === 'mcp') renderMcpSkills();
      else renderRanking();
    }
  }

  function renderMcpSkills() {
    const list = byId('insightsSessions'), columns = byId('insightsRankColumns');
    const query = search.value.trim().toLocaleLowerCase();
    columns.replaceChildren(...['MCP Server / Skill', '涉及会话', '≈ Schema / 调用'].map(label => element('span', '', label)));
    list.replaceChildren();
    const mcps = (report.mcp_ranking || []).filter(m => !query || m.server.toLocaleLowerCase().includes(query));
    const skills = report.skills_summary || {injected_sessions: 0, total_injections: 0, skills_read: []};
    for (const m of mcps) {
      const row = element('div', 'insights-rank-row');
      const nameCell = element('span', 'insights-rank-name');
      nameCell.append(element('strong', 'insights-ellipsis', m.server));
      const sub = m.unused_sessions
        ? '已加载但未调用：' + m.unused_sessions + ' / ' + m.sessions + ' 会话'
        : '活跃 ' + m.active_sessions + ' / ' + m.sessions + ' 会话';
      nameCell.append(element('span', 'meta', sub));
      const metric = element('span', 'insights-rank-value',
        (m.avg_schema_tokens_estimate ? '≈' + number(m.avg_schema_tokens_estimate) + ' tok/会话 · ' : '') + number(m.calls) + ' 次调用');
      row.append(nameCell, element('span', 'meta', number(m.sessions)), metric);
      list.append(row);
    }
    const readSkills = (skills.skills_read || []).filter(s => !query || s.name.toLocaleLowerCase().includes(query));
    if (skills.injected_sessions || readSkills.length) {
      const head = element('div', 'body meta', 'Skills 统计 · ' + number(skills.injected_sessions) + ' 个会话含显式技能目录注入（共 ' + number(skills.total_injections) + ' 次）');
      list.append(head);
      for (const s of readSkills) {
        const row = element('div', 'insights-rank-row');
        const nameCell = element('span', 'insights-rank-name');
        nameCell.append(element('strong', 'insights-ellipsis', 'Skill: ' + s.name));
        row.append(nameCell, element('span', 'meta', number(s.sessions)), element('span', 'insights-rank-value', number(s.reads) + ' 次读取'));
        list.append(row);
      }
    }
    if (!list.childElementCount) list.append(element('p', 'body muted', '所选范围暂无 MCP Server 或显式 Skills 统计记录'));
    columns.hidden = !mcps.length && !readSkills.length;
    setPaging(0, '项');
  }

  function switchList(mode) {
    pendingHitFocus = null;
    lookupEpoch++; clearTimeout(lookupTimer); lookupOffset = 0; lookupKey = '';
    listMode = mode;
    search.value = '';
    limit = pageSize;
    renderList();
  }

  function queueLookup() {
    const query = search.value.trim();
    const kind = byId('lookupKind')?.value || 'all';
    const args = {query, offset:lookupOffset};
    if (kind !== 'all') args.kind = kind;
    if (selectedProject !== undefined) args.project_source_id = report.project_source_id;
    if (report.period) Object.assign(args, {start:report.period.start, end:report.period.end});
    const key = JSON.stringify([args, rootReport.revision]);
    if (key === lookupKey) return;
    lookupKey = key;
    const token = ++lookupEpoch;
    clearTimeout(lookupTimer);
    const hits = byId('lookupHits'), status = byId('lookupStatus');
    hits.replaceChildren();
    byId('lookupPrev').hidden = !lookupOffset;
    byId('lookupNext').hidden = true;
    status.textContent = query ? '正在搜索本机日志…' : '输入命令片段、文件名或错误文本。';
    if (!query) return;
    lookupTimer = setTimeout(async () => {
      try {
        const data = await searchLogs(args);
        if (token !== lookupEpoch || listMode !== 'activity') return;
        if (data.kind !== 'search') throw Error('日志已变化，请刷新。');
        if (lookupOffset && !data.entries.length) { lookupOffset = 0; queueLookup(); return; }
        status.textContent = data.count ? '共 ' + number(data.count) + ' 项 · 第 ' + number(lookupOffset + 1) + '–' + number(lookupOffset + data.entries.length) + ' 项' : '未找到匹配的活动';
        if (data.unreadable) status.textContent += ' · ' + data.unreadable + ' 个日志暂不可读';
        lookupNext = data.next_offset;
        byId('lookupNext').hidden = lookupNext == null;
        for (const hit of data.entries) {
          const button = element('button', 'lookup-hit');
          button.type = 'button';
          button.dataset.source = hit.source_id;
          button.dataset.action = 'activity-' + hit.line;
          button.append(element('strong', '', (hit.title || projectLabel(hit.cwd) || '未命名会话') + ' · #' + hit.line),
            element('small', 'meta', [hit.kind, hit.label, hit.timestamp?.slice(0,19).replace('T',' ')].filter(Boolean).join(' · ')),
            element('code', '', hit.excerpt));
          button.onclick = () => openChat(hit, button.dataset.action, hit);
          hits.append(button);
        }
        if (pendingHitFocus) {
          const {source, action} = pendingHitFocus;
          if (document.activeElement === search) sessionControl(source, action)?.focus({preventScroll:true});
          pendingHitFocus = null;
        }
      } catch (error) {
        if (token === lookupEpoch) { lookupKey = ''; status.textContent = '搜索失败，' + error.message; }
      }
    }, 180);
  }
  byId('lookupPrev').onclick = () => { lookupOffset = Math.max(0, lookupOffset - 20); queueLookup(); };
  byId('lookupNext').onclick = () => { if (lookupNext != null) { lookupOffset = lookupNext; queueLookup(); } };

  function renderKpis() {
    const kpis = byId('insightsKpis');
    const totals = report.totals;
    const cache = report.cache_hit_rate;
    const uncached = report.uncached_input_tokens;
    const suffix = report.period ? '期内' : '累计';
    const restoreFocus = document.activeElement?.id === 'largestSource';
    let largest;
    for (const row of report.sessions) {
      const tokens = row.totals?.total_tokens;
      if (tokens > 0 && (!largest || tokens > largest.totals.total_tokens ||
          (tokens === largest.totals.total_tokens && Date.parse(row.activity_at || row.modified_at) >
          Date.parse(largest.activity_at || largest.modified_at)))) largest = row;
    }
    const cards = [
      ['会话', number(report.sessions.length), report.metered + ' 个有计量' +
        (report.partial ? ' · ' + report.partial + ' 个历史不完整' : '')],
      [suffix + '处理量（Token）', displayTokens(totals.total_tokens), largest ? '' : '含缓存输入', totals.total_tokens],
      ['缓存命中率', cache == null ? '—' : (cache * 100).toFixed(1) + '%',
        report.cache_sessions !== report.session_count ? report.cache_sessions + ' 个会话提供成对计量' :
          uncached == null ? '缓存输入 / 输入' : '未缓存输入 ' + displayTokens(uncached)],
      ['工具调用', number(report.tool_calls), report.compactions ? number(report.compactions) + ' 次压缩' : ''],
    ];
    kpis.replaceChildren();
    for (const [label, value, detail, exact] of cards) {
      const card = element('article', 'card body insights-kpi');
      const main = element('strong', 'big', value);
      if (exact != null) main.title = number(exact) + ' tokens（含缓存输入）';
      card.append(element('span', 'meta', label), main);
      if (detail) card.append(element('span', 'meta', detail));
      if (exact != null && largest && totals.total_tokens > 0) {
        const share = (largest.totals.total_tokens / totals.total_tokens * 100).toFixed(1) + '%';
        const title = largest.title || '未命名聊天';
        const source = element('button', 'insights-source', '最大来源 · ' + (projectLabel(largest.cwd) || title) + ' · ' + share);
        source.id = 'largestSource';
        source.type = 'button';
        source.title = [title, largest.cwd, number(largest.totals.total_tokens) + ' Token，占所选范围已计量处理量的 ' + share]
          .filter(Boolean).join(' · ');
        source.setAttribute('aria-label', '查看用量最大的会话，' + source.title);
        source.onclick = () => {
          if (openChat) { openChat(largest, 'largest'); return; }
          selectedTool = null;
          byId('insightsSort').value = 'tokens';
          switchList('sessions');
          const row = Array.from(byId('insightsSessions').children).find(item => item.dataset.source === largest.source_id);
          row?.focus({preventScroll:true});
          row?.scrollIntoView({block:'nearest'});
        };
        card.append(source);
      }
      kpis.append(card);
    }
    if (restoreFocus) byId('largestSource')?.focus({preventScroll:true});
  }

  function selectProject(cwd) {
    selectedProject = cwd;
    selectedTool = null;
    if (listMode !== 'activity') { listMode = 'sessions'; search.value = ''; }
    lookupOffset = 0;
    limit = pageSize;
    paint();
  }

  function setProjectOptions() {
    const counts = new Map();
    for (const {cwd} of rootReport.projects) {
      const name = projectLabel(cwd);
      counts.set(name, (counts.get(name) || 0) + 1);
    }
    const options = [['全部项目', '']];
    for (const {cwd} of rootReport.projects) {
      const name = projectLabel(cwd);
      options.push([!name ? '未记录目录' : counts.get(name) > 1 ? cwd : name, JSON.stringify(cwd)]);
    }
    // Preserve the native select while the panel refreshes in the background.
    if (options.length !== projectPicker.length || options.some(([label, value], i) =>
      projectPicker.options[i]?.value !== value || projectPicker.options[i].text !== label)) {
      projectPicker.replaceChildren(...options.map(([label, value]) => new Option(label, value)));
    }
    projectPicker.value = selectedProject === undefined ? '' : JSON.stringify(selectedProject);
    projectPicker.title = selectedProject ?? projectPicker.selectedOptions[0]?.text ?? '';
  }

  function paint() {
    if (!rootReport) return;
    const project = rootReport.projects.find(row => row.cwd === selectedProject);
    if (project) {
      const series = new Map(project.daily.map(row => [row.day, row]));
      report = {...rootReport, ...project, sessions:rootReport.sessions.filter(row => row.cwd === selectedProject),
        daily:rootReport.daily.map(row => series.get(row.day) || {day:row.day, tokens:0, metered:false})};
    } else {
      if (selectedProject !== undefined) selectedTool = null;
      selectedProject = undefined;
      report = rootReport;
    }
    setProjectOptions();
    const focusedChart = document.activeElement?.closest('#insightsBars, #insightsHeat');
    const focusedDay = focusedChart ? document.activeElement.dataset.day : null;
    const focusedPart = document.activeElement?.closest('.insights-composition-item')?.dataset.metric;
    renderKpis();
    renderEconomy();
    const totals = report.totals;
    ledger('insightsTokens', [['输入', totals.input_tokens], ['其中已缓存', totals.cached_input_tokens, true],
      ['输出', totals.output_tokens], ['其中推理', totals.reasoning_output_tokens, true]]);
    byId('insightsMetered').textContent = report.metered + ' / ' + report.session_count + ' 个会话含计量';
    renderComposition();
    renderCharts();
    renderPeriods();
    taskComparison();
    if (focusedDay) Array.from(focusedChart.querySelectorAll('button')).find(button =>
      button.dataset.day === focusedDay)?.focus({preventScroll:true});
    if (focusedPart) Array.from(byId('insightsComposition').querySelectorAll('button')).find(button =>
      button.dataset.metric === focusedPart)?.focus({preventScroll:true});
    renderList();
    const range = report.period;
    let scope = selectedProject === undefined ? '全部本地会话 · 会话全程累计' : '所选项目 · 会话全程累计';
    if (range) {
      scope = (range.start === range.end ? range.start : range.start + ' 至 ' + range.end) + ' · 按计量日期';
    } else if (report.days) {
      scope = '最近 ' + report.days + ' 天修改过的会话 · 会话全程累计';
    }
    byId('insightsScope').textContent = scope;
    const notes = ['处理量含缓存输入', '趋势图按本地日期显示可确认的增量，缺少计量显示为 —'];
    if (report.partial) notes.push(report.partial + ' 个会话的计量历史不完整');
    if (report.unreadable) notes.push('全部项目有 ' + report.unreadable + ' 个日志暂不可读');
    byId('insightsNotes').textContent = notes.join(' · ');
  }

  function renderEconomy() {
    const card = byId('insightsEconomy'), econ = rootReport?.economy;
    if (!card || !econ) { if (card) card.hidden = true; return; }
    card.hidden = false;
    const cur = displayCurrency || econ.currency || 'USD';
    const rate = cur === 'CNY' ? (econ.cny_rate || 7.2) : 1;
    const sym = cur === 'CNY' ? '¥' : '$';
    const money = usd => usd == null ? '—' : sym + (usd * rate).toFixed(2);
    const activeSessions = report.sessions || [];
    const costUsd = selectedProject === undefined ? econ.cost_usd :
      activeSessions.reduce((a, s) => a + (s.ref_cost_usd || 0), 0);
    const savingsUsd = selectedProject === undefined ? econ.cache_savings_usd :
      activeSessions.reduce((a, s) => a + (s.cache_savings_usd || 0), 0);
    const gross = costUsd + savingsUsd;
    const savePct = gross > 0 ? (100 * savingsUsd / gross).toFixed(1) + '%' : '—';
    const burn = econ.burn_rate || {};
    byId('economyCurrency').textContent = cur === 'CNY' ? '¥ CNY' : '$ USD';
    const grid = byId('economyMetrics');
    grid.replaceChildren();
    for (const [label, val, sub] of [
      ['参考消费（估算）', money(costUsd), econ.metered_sessions + ' 个含计量会话'],
      ['缓存命中省钱', money(savingsUsd), '较无缓存节省 ' + savePct],
      [burn.window_hours + 'h 滚动燃尽速率', money(burn.usd_per_hour) + '/h', number(burn.tokens_per_min) + ' tok/min · 活跃 ' + number(burn.sessions_count) + ' 会话'],
      ['8h 工作日预测', money(burn.projected_workday_usd), burn.hours_to_budget_cap === 0 ? '已达日预算上限' : burn.hours_to_budget_cap != null ? '距日预算约 ' + burn.hours_to_budget_cap + 'h' : '低消耗'],
    ]) {
      const box = element('div', 'economy-cell');
      box.append(element('span', 'meta', label), element('strong', '', val), element('small', 'meta', sub));
      grid.append(box);
    }
    const bud = byId('economyBudget');
    const cap = econ.budget_cap_usd || 15;
    const pct = cap > 0 ? Math.min(100, 100 * costUsd / cap) : 0;
    const rawPct = cap > 0 ? (100 * costUsd / cap).toFixed(1) : '0.0';
    const level = Number(rawPct) >= 90 ? 'bad' : Number(rawPct) >= 65 ? 'warn' : 'good';
    const scopeName = {today: '当日', d7: '7 天', d30: '30 天'}[econ.budget_key] || '周期';
    bud.replaceChildren();
    const head = element('div', 'health-dim-head');
    head.append(element('span', 'meta', scopeName + '预算守护（~/.codex-context-lite.json 可配）'),
      element('strong', '', money(costUsd) + ' / ' + money(cap) + ' (' + rawPct + '%)'));
    const bar = element('div', 'health-dim-bar');
    const fill = element('div', 'health-dim-fill');
    fill.style.width = pct.toFixed(1) + '%'; fill.dataset.level = level;
    bar.append(fill);
    bud.append(head, bar);
  }

  function openNoteDialog(row) {
    editingNoteRow = row;
    const dlg = byId('noteDialog');
    byId('noteSessionLabel').textContent = (row.title || '未命名聊天') + ' · ' + (row.session_key || row.source_id);
    byId('noteStarInput').checked = !!row.note?.starred;
    byId('noteTagsInput').value = (row.note?.tags || []).join(', ');
    byId('noteTextInput').value = row.note?.note || '';
    byId('noteDialogStatus').textContent = '';
    if (!dlg.open) dlg.showModal();
    byId('noteTagsInput').focus();
  }

  function render(data, open, filterDay, lookup, phaseLoader, noteSaver) {
    if (JSON.stringify(rootReport?.period) !== JSON.stringify(data.period)) lookupOffset = 0;
    rootReport = data;
    openChat = open;
    pickDay = filterDay;
    searchLogs = lookup;
    loadPhase = phaseLoader;
    saveNoteFn = noteSaver;
    byId('lookupMode').hidden = !lookup;
    paint();
  }

  function resetList() {
    pendingHitFocus = null;
    limit = pageSize;
    lookupOffset = 0;
    renderList();
  }
  search.oninput = resetList;
  byId('taskCompare').ontoggle = taskComparison;
  for (const id of ['taskA', 'taskB', 'taskTest', 'taskMode']) byId(id).onchange = taskComparison;
  dateNavigation(byId('insightsBars'), false);
  dateNavigation(byId('insightsHeat'), true);
  projectPicker.onchange = () => selectProject(projectPicker.value === '' ? undefined : JSON.parse(projectPicker.value));
  metricPicker.onchange = () => { if (report) { renderCharts(); renderComposition(); } };
  byId('insightsListModes').onclick = event => {
    const button = event.target.closest('button[data-mode]');
    if (button && button.dataset.mode !== listMode) switchList(button.dataset.mode);
  };
  byId('insightsClearTool').onclick = () => {
    selectedTool = null;
    resetList();
    search.focus();
  };
  byId('insightsSort').onchange = resetList;
  byId('lookupKind')?.addEventListener('change', () => { lookupOffset = 0; lookupKey = ''; queueLookup(); });
  byId('insightsStarFilter')?.addEventListener('click', () => {
    starredOnly = !starredOnly;
    const btn = byId('insightsStarFilter');
    btn.setAttribute('aria-pressed', String(starredOnly));
    resetList();
  });
  byId('economyCurrency')?.addEventListener('click', () => {
    const cur = displayCurrency || rootReport?.economy?.currency || 'USD';
    displayCurrency = cur === 'CNY' ? 'USD' : 'CNY';
    renderEconomy();
    if (listMode === 'projects' || listMode === 'models') renderList();
  });
  byId('taskCopyMd')?.addEventListener('click', async () => {
    if (!lastAbMd) return;
    const btn = byId('taskCopyMd');
    try {
      await navigator.clipboard.writeText(lastAbMd);
      btn.textContent = '✓ 已复制'; btn.classList.add('copied-ok');
      setTimeout(() => { btn.textContent = '复制对比 Markdown'; btn.classList.remove('copied-ok'); }, 1800);
    } catch {}
  });
  byId('noteCloseBtn')?.addEventListener('click', () => byId('noteDialog')?.close());
  byId('noteSaveBtn')?.addEventListener('click', async () => {
    if (!editingNoteRow || !saveNoteFn) return;
    const btn = byId('noteSaveBtn'); btn.disabled = true;
    try {
      const res = await saveNoteFn({
        session_key: editingNoteRow.session_key || editingNoteRow.source_id,
        starred: byId('noteStarInput').checked,
        tags: byId('noteTagsInput').value,
        note: byId('noteTextInput').value,
      });
      if (res?.ok) {
        editingNoteRow.note = res.entry;
        byId('noteDialog').close();
        renderSessions();
      } else byId('noteDialogStatus').textContent = '保存失败。';
    } catch (e) {
      byId('noteDialogStatus').textContent = '保存失败：' + e.message;
    } finally { btn.disabled = false; }
  });
  byId('insightsMore').onclick = () => {
    const nextRow = limit;
    limit += pageSize;
    renderList();
    const next = byId('insightsSessions').children[nextRow];
    if (listMode === 'models') next?.querySelector('summary')?.focus();
    else if (openChat || listMode !== 'sessions') next?.focus();
  };
  window.ContextInsights = {render, sessionControl, get: () => report, restoreHitFocus(source, action) { pendingHitFocus = {source, action}; }};
  const data = JSON.parse(byId('reportData').textContent);
  if (data.kind === 'insights') {
    document.body.dataset.insights = 'true';
    byId('reportHeading').textContent = '会话汇总';
    byId('insightsView').hidden = false;
    byId('theme').onclick = () => {
      const root = document.documentElement;
      root.dataset.theme = root.dataset.theme === 'dark' ? 'light' : 'dark';
    };
    render(data);
  }
})();
